"""The MCP server: the only way the agent can see or touch the shop.

It has no "run any command" tool on purpose. Each tool does one narrow job, checks its
input, and is recorded by the audit log. Seven tools only look. Two make changes.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from audit import AuditLog, AuditMiddleware

# The project the agent looks after. Some incidents show it a copy that has a mistake in it.
ROOT = Path(os.environ.get("ONCALL_REPO") or Path(__file__).parent.parent).resolve()
MAX_CHARS = 8000  # keeps one huge log from filling the model's memory (and our bill)

log = AuditLog(os.environ.get("ONCALL_RUN", "by-hand"))
mcp = MCPServer("oncall-tools", middleware=[AuditMiddleware(log)])

# Any value that isn't in these lists is refused before our code runs.
App = Literal["gateway", "orders", "inventory"]
Service = Literal["gateway", "orders", "inventory", "db"]
Reason = Annotated[str, Field(min_length=5, max_length=500,
                              description="Why you are making this call. Saved in the audit log.")]

LOOK = ToolAnnotations(read_only_hint=True)
CHANGE = ToolAnnotations(read_only_hint=False, destructive_hint=True)


# --- Helpers ---------------------------------------------------------------

def compose(*args, timeout=30):
    """Run docker compose. A list of arguments, never a shell string, so input can't add commands."""
    try:
        done = subprocess.run(["docker", "compose", *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ToolError(f"gave up after {timeout} seconds")
    if done.returncode != 0:
        raise ToolError(tidy(done.stderr.strip() or "the command failed"))
    return done.stdout


def tidy(text, keep="start"):
    """Hide passwords inside URLs, and shorten long output."""
    text = re.sub(r"(://[^:/@\s]+:)[^@\s]+@", r"\1***@", text)
    if len(text) <= MAX_CHARS:
        return text
    note = f"[shortened from {len(text)} characters]"
    return f"{text[:MAX_CHARS]}\n{note}" if keep == "start" else f"{note}\n{text[-MAX_CHARS:]}"


def tidy_settings(settings):
    secret = re.compile("password|secret|token|key", re.IGNORECASE)
    return {name: "***" if secret.search(name) else tidy(str(value))
            for name, value in sorted(settings.items())}


# --- Tools that only look --------------------------------------------------

@mcp.tool(annotations=LOOK)
def list_services(reason: Reason) -> str:
    """List every service, whether it is running, and whether its health check passes."""
    lines = []
    for line in compose("ps", "--all", "--format", "json").splitlines():
        item = json.loads(line)
        lines.append(f"{item['Service']}: {item['State']}, "
                     f"health: {item['Health'] or 'unknown'}, {item['Status']}")
    return "\n".join(lines) or "nothing is running"


@mcp.tool(annotations=LOOK)
def get_logs(service: Service, reason: Reason, contains: str = "", errors_only: bool = False,
             limit: Annotated[int, Field(ge=1, le=100)] = 20) -> str:
    """Read a service's newest log lines, oldest first.

    Use `contains` to follow one request_id through several services.
    """
    lines = compose("logs", "--no-log-prefix", "--no-color", "--tail", "5000", service).splitlines()
    if errors_only:
        lines = [line for line in lines if '"level": "ERROR"' in line or "ERROR:" in line]
    lines = [line for line in lines if contains.lower() in line.lower()]
    return tidy("\n".join(lines[-limit:]), keep="end") or "no matching log lines"


@mcp.tool(annotations=LOOK)
def get_metrics(service: App, reason: Reason) -> str:
    """Count requests by route and status, with average duration, since the service last started."""
    script = "import urllib.request as u; print(u.urlopen('http://localhost:8000/metrics', timeout=5).read().decode())"
    text = compose("exec", "-T", service, "python", "-c", script)

    def values(metric):
        for labels, value in re.findall(rf"^{metric}{{(.*)}} (\S+)$", text, re.MULTILINE):
            yield dict(re.findall(r'(\w+)="([^"]*)"', labels)), float(value)

    lines = [f"{labels['method']} {labels['route']} -> {labels['status']}: {count:.0f} requests"
             for labels, count in values("http_requests_total")]
    seconds = {labels["route"]: total for labels, total in values("http_request_duration_seconds_sum")}
    for labels, count in values("http_request_duration_seconds_count"):
        lines.append(f"{labels['route']}: average {1000 * seconds[labels['route']] / count:.0f} ms")
    return "\n".join(lines) or "no requests yet"


@mcp.tool(annotations=LOOK)
def get_settings(service: App, reason: Reason) -> str:
    """Show a service's settings twice: as it is running now, and as docker-compose.yml says."""
    expected = json.loads(compose("config", "--format", "json"))["services"][service]["environment"]
    running = dict(line.split("=", 1) for line in
                   compose("exec", "-T", service, "printenv").splitlines() if "=" in line)
    running = {name: value for name, value in running.items() if name in expected}
    return json.dumps({"running": tidy_settings(running),
                       "docker-compose.yml": tidy_settings(expected)}, indent=2)


@mcp.tool(annotations=LOOK)
def read_code(service: App, reason: Reason, file: Literal["main.py", "common.py"] = "main.py",
              version: Literal["running", "repo"] = "running") -> str:
    """Read a service's code. Compare "running" with "repo" to see if something else was deployed."""
    if version == "running":
        return tidy(compose("exec", "-T", service, "cat", f"/app/{file}"))
    folder = ROOT / "services"
    return tidy((folder / file if file == "common.py" else folder / service / file).read_text())


@mcp.tool(annotations=LOOK)
def list_database_sessions(reason: Reason) -> str:
    """Show who is connected to the database, what they are running, and who is blocking whom."""
    return query("""
        SELECT pid, usename AS "user", application_name AS app, state, wait_event_type AS waiting_for,
               pg_blocking_pids(pid) AS blocked_by, date_trunc('second', now() - xact_start) AS transaction_age,
               left(regexp_replace(query, '\\s+', ' ', 'g'), 100) AS last_query
        FROM pg_stat_activity
        WHERE datname = 'shop' AND pid <> pg_backend_pid() ORDER BY xact_start""")


@mcp.tool(annotations=LOOK)
def query_database(sql: Annotated[str, Field(max_length=2000)], reason: Reason) -> str:
    """Run a read-only SQL query on the shop database. The result is CSV."""
    return query(sql)


def query(sql):
    # agent_readonly can only read (see db/agent_role.sql), so Postgres itself refuses changes.
    # The comment in front matters: psql runs input that STARTS with a backslash as its own
    # command, and "\!" would open a shell.
    return tidy(compose("exec", "-T", "--user", "nobody", "db", "psql", "--no-psqlrc", "--csv",
                        "-U", "agent_readonly", "-d", "shop", "-c", "/* agent */ " + sql))


# --- Tools that change something -------------------------------------------

@mcp.tool(annotations=CHANGE)
def redeploy_service(service: App, reason: Reason) -> str:
    """Replace a running service with the version and settings from the repo.

    Customers may see errors for a few seconds. It doesn't build new code changes.
    """
    compose("up", "-d", "--no-deps", "--force-recreate", "--wait", service, timeout=90)
    return f"{service} was redeployed and its health check passes"


@mcp.tool(annotations=CHANGE)
def end_database_session(pid: Annotated[int, Field(gt=0)], reason: Reason) -> str:
    """End a database session that has an open transaction but is doing nothing.

    Its unfinished changes are undone. Sessions that are busy working are refused.
    """
    ended = compose("exec", "-T", "db", "psql", "--no-psqlrc", "-U", "shop", "-d", "shop", "-Atc", f"""
        SELECT pg_terminate_backend(pid) FROM pg_stat_activity
        WHERE pid = {pid} AND datname = 'shop' AND state = 'idle in transaction'""").strip()
    if ended != "t":
        raise ToolError(f"refused: {pid} is not an idle session with an open transaction")
    return f"session {pid} was ended and its unfinished changes were undone"


if __name__ == "__main__":
    mcp.run()  # talks over stdin and stdout

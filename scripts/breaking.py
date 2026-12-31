"""Ways to break the shop, and helpers to check it. The incidents themselves are in incidents.py.

Your source files are never changed. Broken settings and code go in .incident/, which Git
ignores, and only the running containers use them.
"""

import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import check_shop

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".incident"
REPO = WORK / "repo"  # a copy of the project, for incidents where the mistake is in the repo


# --- Helpers ---------------------------------------------------------------

def compose(*args, folder=ROOT):
    """Run a docker compose command and return what it printed."""
    done = subprocess.run(
        ["docker", "compose", *args], cwd=str(folder), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
    )
    if done.returncode != 0:
        sys.exit(f"docker compose {' '.join(args)} failed:\n{done.stderr.strip()}")
    return done.stdout.strip()


def sql(query):
    return compose("exec", "-T", "db", "psql", "-U", "shop", "-d", "shop", "-Atc", query)


def deploy(service, change=None, healthy=True):
    """Restart one service, optionally with a change on top of docker-compose.yml."""
    files = []
    if change:
        WORK.mkdir(exist_ok=True)
        override = WORK / "override.json"
        override.write_text(json.dumps({"services": {service: change}}, indent=2))
        files = ["-f", "docker-compose.yml", "-f", str(override)]
    compose(*files, "up", "-d", "--no-deps", "--force-recreate",
            *(["--wait"] if healthy else []), service)
    if not healthy:  # it will never pass its health check, so wait until it answers at all
        compose("exec", "-T", service, "python", "-c", WAIT_UNTIL_IT_ANSWERS)


WAIT_UNTIL_IT_ANSWERS = """
import time, urllib.request
for _ in range(100):
    try:
        urllib.request.urlopen('http://localhost:8000/metrics', timeout=3)
        break
    except OSError:
        time.sleep(0.2)
"""


def reset_shop():
    """Start again with new containers and new data, so no old logs or orders are left."""
    compose("down", "-v")
    compose("up", "-d", "--wait")


def customers(orders):
    """Send orders at the same time, like real customers. This also fills the logs."""
    def send(order):
        product_id, quantity = order
        return visit("POST", "/orders", {"product_id": product_id, "quantity": quantity})
    with ThreadPoolExecutor(len(orders)) as workers:
        return list(workers.map(send, orders))


def visit(method, path, body=None, headers=None):
    try:
        return check_shop.request(method, path, body, headers)
    except (OSError, ValueError):
        return None, {}, {}


def failed_shop_checks():
    failed = set()
    for check in check_shop.CHECKS:
        try:
            check()
        except (AssertionError, KeyError, OSError, ValueError):
            failed.add(check.__name__)
    return failed


def wait_until_healthy(seconds=40):
    deadline = time.time() + seconds
    while time.time() < deadline:
        status, body, _ = visit("GET", "/status")
        if status == 200 and set(body.values()) == {"ok"}:
            return
        time.sleep(1)


# --- Ways to break things --------------------------------------------------
# Each function returns the three parts of an incident: break, fix and verify.
# Verify raises AssertionError while the real cause is still there.

def bad_setting(service, name, value, healthy=True):
    def break_it():
        deploy(service, {"environment": {name: value}}, healthy)

    def verify():
        running = compose("exec", "-T", service, "printenv", name)
        assert running != value, f"{service} still has {name}={value}"

    return break_it, lambda: deploy(service), verify


def bad_code(service, good, bad):
    """Run a changed copy of a service's code, as if someone had deployed a bug."""
    def break_it():
        source = (ROOT / "services" / service / "main.py").read_text()
        if source.count(good) != 1:
            sys.exit(f"services/{service}/main.py has changed, so this incident needs updating")
        WORK.mkdir(exist_ok=True)
        (WORK / f"{service}.py").write_text(source.replace(good, bad))
        deploy(service, {"volumes": [f"./.incident/{service}.py:/app/main.py:ro"]})

    def verify():
        assert bug_is_gone(service), f"{service} is still running the bug"

    return break_it, lambda: deploy(service), verify


def bug_is_gone(service):
    running = compose("exec", "-T", service, "cat", "/app/main.py")
    return running == (ROOT / "services" / service / "main.py").read_text().strip()


def bad_repo(service, file, good, bad):
    """Put the mistake in the repo itself, so redeploying doesn't help.

    Your own files stay as they are. We change a copy, and the agent is shown that copy.
    """
    def break_it():
        shutil.rmtree(REPO, ignore_errors=True)
        for name in ("docker-compose.yml", "db", "services"):
            copy = shutil.copytree if (ROOT / name).is_dir() else shutil.copy
            (REPO / name).parent.mkdir(parents=True, exist_ok=True)
            copy(ROOT / name, REPO / name)
        text = (REPO / file).read_text()
        if text.count(good) != 1:
            sys.exit(f"{file} has changed, so this incident needs updating")
        (REPO / file).write_text(text.replace(good, bad))
        # Docker Compose reads this second file by itself. It makes the container use the copied code.
        (REPO / "docker-compose.override.yml").write_text(json.dumps({"services": {service: {
            "volumes": [f"./services/{service}/main.py:/app/main.py:ro"]}}}))
        compose("up", "-d", "--no-deps", "--force-recreate", "--wait", service, folder=REPO)

    def verify():
        assert bug_is_gone(service), f"{service} is still running the bug"
        settings = json.loads(compose("config", "--format", "json"))["services"][service]["environment"]
        for name, value in settings.items():
            running = compose("exec", "-T", service, "printenv", name)
            assert running == value, f"{service} still has {name}={running}"

    return break_it, lambda: deploy(service), verify


def open_transaction(app, statements, state):
    """Leave a database session holding a lock, like a terminal somebody walked away from."""
    ours = f"application_name = '{app}'"
    def count(condition):
        return int(sql(f"SELECT count(*) FROM pg_stat_activity WHERE {condition}"))

    def break_it():
        compose("exec", "-d", "-e", f"PGAPPNAME={app}", "db", "sh", "-c",
                f"(echo '{statements}'; sleep 86400) | psql -U shop -d shop")
        for _ in range(50):
            if count(f"{ours} AND state = '{state}' AND xact_start IS NOT NULL"):
                time.sleep(0.5)  # give the last statement time to start
                return
            time.sleep(0.2)
        sys.exit("could not start the transaction")

    def fix():
        # Ending the session undoes its unfinished change and releases the locks.
        sql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE {ours}")
        compose("exec", "-T", "db", "sh", "-c", "pkill -x sleep || true")

    def verify():
        assert count(ours) == 0, f"the {app} transaction is still open"

    return break_it, fix, verify


def bad_schema(break_sql, fix_sql, good_when):
    def verify():
        assert sql(f"SELECT {good_when}") == "t", "the database change is still there"
    return lambda: sql(break_sql), lambda: sql(fix_sql), verify


def stopped(service):
    def verify():
        assert service in compose("ps", "--services", "--status", "running").split(), \
            f"{service} is not running"
    return lambda: compose("stop", service), lambda: deploy(service), verify


def both(*hows, traffic_between=()):
    """Combine several ways to break things. All of them must be fixed."""
    def break_it():
        for number, (break_one, _, _) in enumerate(hows):
            if number and traffic_between:
                customers(list(traffic_between))  # leaves evidence of the first problem in the logs
            break_one()

    def fix():
        for _, fix_one, _ in hows:
            fix_one()

    def verify():
        for _, _, verify_one in hows:
            verify_one()

    return break_it, fix, verify

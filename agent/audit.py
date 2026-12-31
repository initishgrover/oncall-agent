"""The audit log: what the agent did, why, and what it saw.

    python agent/audit.py              # show the log called "by-hand"
    python agent/audit.py my-run       # show another one

Each run is a file in audit/ with one JSON object per line. Every line includes a hash
of the line before it, so editing or removing an earlier line breaks the chain.
(Someone who rewrites the whole file can still fake it. Preventing that would need a
copy of the latest hash stored somewhere the agent can't reach.)
"""

import fcntl
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from mcp.server import MethodMiddleware
from mcp.types import CallToolResult

FOLDER = Path(__file__).resolve().parent.parent / "audit"
START = "0" * 64  # stands in for "the previous hash" on the first line


def hash_line(entry):
    """Hash everything in the entry except its own hash."""
    content = {key: value for key, value in entry.items() if key != "hash"}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


class AuditLog:
    def __init__(self, run):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run):
            raise ValueError("a run name can only use letters, numbers, - and _")
        self.path = FOLDER / f"{run}.jsonl"

    def write(self, event, **details):
        FOLDER.mkdir(exist_ok=True)
        with open(self.path, "a+") as file:
            fcntl.flock(file, fcntl.LOCK_EX)  # one writer at a time
            file.seek(0)
            lines = file.read().splitlines()
            entry = {
                "number": len(lines) + 1,
                "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "event": event,
                **details,
                "previous_hash": json.loads(lines[-1])["hash"] if lines else START,
            }
            entry["hash"] = hash_line(entry)
            file.write(json.dumps(entry) + "\n")
        return entry["number"]

    def read(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines()]

    def first_bad_line(self):
        """Return the number of the first line that doesn't fit the chain, or None."""
        previous = START
        for number, entry in enumerate(self.read(), start=1):
            if entry["previous_hash"] != previous or entry["hash"] != hash_line(entry):
                return number
            previous = entry["hash"]
        return None


class AuditMiddleware(MethodMiddleware):
    """Sits in front of every tool, so no tool can run without being recorded.

    The request is written down BEFORE the tool runs. If that fails, the tool doesn't
    run. Refused requests are recorded too, because what an agent tried also matters.
    """

    def __init__(self, log):
        self.log = log

    async def on_call_tool(self, ctx, params, call_next):
        arguments = dict(params.arguments or {})
        reason = arguments.pop("reason", None)
        call = self.log.write("request", tool=params.name, arguments=arguments, reason=reason)
        start = time.perf_counter()
        ok, output = False, "the tool crashed"
        try:
            result = await call_next(ctx, params)
            if isinstance(result, CallToolResult):
                ok = not result.is_error
                output = "\n".join(getattr(part, "text", "") for part in result.content)
            return result
        finally:
            self.log.write("result", request=call, ok=ok, output=output,
                           duration_ms=round((time.perf_counter() - start) * 1000))


def show(run):
    log = AuditLog(run)
    entries = log.read()
    if not entries:
        print(f"nothing recorded for {run}")
        return 1
    for entry in entries:
        if entry["event"] == "request":
            arguments = " ".join(f"{k}={v}" for k, v in entry["arguments"].items())
            print(f"\n{entry['time'][11:19]}  {entry['tool']} {arguments}")
            print(f"          why: {entry['reason']}")
        elif entry["event"] == "alert":
            print(f"\n{entry['time'][11:19]}  ALERT: {entry['text']}")
        elif entry["event"] == "approval":
            print(f"\n{entry['time'][11:19]}  {entry.get('by', 'a person')} said {'YES' if entry['allowed'] else 'NO'}"
                  f" to {entry['tool']}")
        elif entry["event"] == "handoff":
            print(f"\n{entry['time'][11:19]}  THE {entry['by'].upper()} HANDS OVER\n{entry['text']}")
        elif entry["event"] == "report":
            print(f"\n{entry['time'][11:19]}  REPORT ({entry['outcome']}, ${entry['cost_usd']:.4f})\n{entry['text']}")
        else:
            first_line = (entry["output"].strip().splitlines() or ["(empty)"])[0]
            status = "ok" if entry["ok"] else "REFUSED OR FAILED"
            print(f"          {status} in {entry['duration_ms']} ms: {first_line[:100]}")
    bad = log.first_bad_line()
    print(f"\nWARNING: line {bad} was changed after it was written" if bad else
          f"\n{len(entries)} lines, none changed since they were written")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(show(sys.argv[1] if len(sys.argv) > 1 else "by-hand"))

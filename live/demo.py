#!/usr/bin/env python3
"""The live demo: visitors break a real shop, and the real agent repairs it.

    python live/demo.py            # then open http://localhost:8080

One visitor at a time is in control, and everybody else can watch. A visitor can only pick from
the lists below. Nothing they type ever reaches the shop, the agent or the computer.

These limits are in code, because this page is public and every run costs money:
    runs per day, dollars per day, dollars per run, runs per visitor
"""

import asyncio
import contextlib
import io
import json
import os
import secrets
import sys
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "agent"), str(HERE.parent / "scripts")]

import agent
import anthropic
import breaking
import uvicorn
from audit import FOLDER, AuditLog
from dotenv import load_dotenv
from evaluate import find_problems, successful_changes
from incidents import INCIDENTS
from mcp import Client
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

# --- What visitors can choose ----------------------------------------------

# name: (label on the button, what to try in the shop)
CHOICES = {
    "checkout-down": ("Break the checkout", "Buy anything. Every order fails."),
    "checkout-hangs": ("Freeze the database", "Buy anything. The order hangs, and then it fails."),
    "website-gone": ("Take the website down", "Nothing loads any more."),
    "wrong-totals": ("Make prices wrong", "Buy 3 of something and compare the total."),
    "slow-and-too-cheap": ("Two problems at once", "Reload the products, then buy 3 of something."),
    "bulk-orders-fail": ("Something it can't fix", "Buying 1 works. Buying 3 fails."),
    "mug-complaint": ("A false alarm", "Nothing is broken. A customer complains about the mug."),
}
QUANTITIES = (1, 3)

# --- Limits ----------------------------------------------------------------

RUNS_PER_DAY = int(os.environ.get("DEMO_RUNS_PER_DAY", 40))
DOLLARS_PER_DAY = float(os.environ.get("DEMO_DOLLARS_PER_DAY", 0.30))
DOLLARS_PER_RUN = 0.03     # a normal run costs about half a cent
RUNS_PER_VISITOR = 6       # per day and internet address
CLICKS_PER_MINUTE = 40     # per internet address
SECONDS_TO_ANSWER = 120    # no answer to the agent's question means no
SECONDS_AWAY = 45          # the page was closed, so the next visitor can have a turn
SECONDS_PER_TURN = 420     # nobody can keep the shop broken for longer
ORDERS_BEFORE_RESET = 60   # so that visitors can't buy everything
KEEP_LOGS = 200
USAGE = HERE / "usage.json"


class Usage:
    """How much was used today. It is kept in a file, so a restart doesn't reset the limit."""

    def __init__(self, file=USAGE):
        self.file = file

    def today(self):
        day = datetime.now(timezone.utc).date().isoformat()
        try:
            usage = json.loads(self.file.read_text())
        except (OSError, ValueError):
            usage = {}
        return usage if usage.get("day") == day else {"day": day, "runs": 0, "dollars": 0.0, "visitors": {}}

    def why_not(self, visitor):
        """Why this visitor can't start a run now, or None."""
        usage = self.today()
        if usage["runs"] >= RUNS_PER_DAY or usage["dollars"] + DOLLARS_PER_RUN > DOLLARS_PER_DAY:
            return "Today's limit is used up. Come back tomorrow, or watch the recorded runs."
        if usage["visitors"].get(visitor, 0) >= RUNS_PER_VISITOR:
            return "You've used all your runs for today. You can still watch the recorded runs."
        return None

    def add(self, runs=0, dollars=0.0, visitor=None):
        usage = self.today()
        usage["runs"] += runs
        usage["dollars"] = round(usage["dollars"] + dollars, 6)
        if visitor:
            usage["visitors"][visitor] = usage["visitors"].get(visitor, 0) + runs
        self.file.write_text(json.dumps(usage))


class Refused(Exception):
    """The visitor asked for something that isn't possible now."""

    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def safely(function, *args):
    """The scripts end with sys.exit when Docker fails. Here that must not end the whole server."""
    try:
        return function(*args)
    except SystemExit as err:
        raise RuntimeError(str(err)) from None


# --- The demo --------------------------------------------------------------

class Demo:
    """One shop and one agent. The phase says what is happening:

    starting -> ready -> breaking -> broken -> working -> checking -> done -> starting ...
    """

    def __init__(self, claude, usage=None):
        self.claude, self.usage = claude, usage or Usage()
        self.phase, self.trouble = "starting", None
        self.jobs = set()
        self.clear()

    def clear(self):
        self.token = self.visitor = self.name = self.run = self.question = self.result = None
        self.since = self.seen = time.monotonic()
        self.orders = 0

    def start(self, job):
        task = asyncio.create_task(job)
        self.jobs.add(task)  # otherwise Python may throw the task away before it is done
        task.add_done_callback(self.jobs.discard)

    def in_control(self, token):
        return bool(self.token and token and secrets.compare_digest(self.token.encode(), token.encode()))

    def need(self, token, *phases):
        if not self.in_control(token):
            raise Refused("Somebody else is using the shop now.", 403)
        if self.phase not in phases:
            raise Refused("That isn't possible right now.")

    # What visitors can do

    def break_shop(self, name, visitor):
        if name not in CHOICES:
            raise Refused("Unknown choice.", 400)
        if self.phase != "ready":
            raise Refused("Somebody else is using the shop now. You can watch.")
        why_not = self.usage.why_not(visitor)
        if why_not:
            raise Refused(why_not, 429)
        self.clear()
        self.token, self.visitor, self.name, self.phase = secrets.token_urlsafe(24), visitor, name, "breaking"
        self.start(self.do_break())
        return self.token

    def call_agent(self, token):
        self.need(token, "broken")
        why_not = self.usage.why_not(self.visitor)
        if why_not:
            raise Refused(why_not, 429)
        self.usage.add(runs=1, visitor=self.visitor)  # counted first, so a crash can't make runs free
        self.phase = "working"
        self.run = datetime.now().strftime("live-%Y%m%d-%H%M%S-") + secrets.token_hex(2)
        self.start(self.do_work())

    def answer(self, token, number, allow):
        self.need(token, "working")
        question = self.question
        if not question or question["number"] != number:
            raise Refused("The agent isn't waiting for this answer any more.")
        question["allow"] = allow is True
        question["answered"].set()

    def start_again(self, token):
        self.need(token, "broken", "done")
        self.start(self.do_reset())

    # What happens in the background

    async def do_reset(self):
        self.phase = "starting"
        self.clear()
        while True:
            try:
                await asyncio.to_thread(safely, breaking.reset_shop)
                self.phase, self.trouble = "ready", None
                return
            except Exception as err:
                print(f"could not reset the shop: {err}", file=sys.stderr, flush=True)
                self.trouble = "The shop doesn't start. It tries again every minute."
                await asyncio.sleep(60)

    async def do_break(self):
        try:
            await asyncio.to_thread(safely, INCIDENTS[self.name]["break"])
        except Exception as err:
            print(f"could not break the shop: {err}", file=sys.stderr, flush=True)
            await self.do_reset()
            return
        self.phase, self.since = "broken", time.monotonic()

    def ask_visitor(self, tool, arguments, reason):
        """The agent wants to change the shop. It waits in its own thread for the visitor's answer."""
        question = {"number": secrets.token_hex(4), "tool": tool, "arguments": arguments, "reason": reason,
                    "allow": False, "answered": threading.Event()}
        self.question = question
        question["answered"].wait(SECONDS_TO_ANSWER)
        self.question = None
        return question["allow"]

    async def do_work(self):
        incident, log = INCIDENTS[self.name], AuditLog(self.run)
        start, cost, report, trouble = time.monotonic(), None, "", None
        try:
            async with Client(agent.tool_server(self.run, incident["repo"])) as shop:
                with contextlib.redirect_stdout(io.StringIO()):
                    ended, report, cost = await agent.investigate(
                        self.claude, shop, log, incident["alert"], self.ask_visitor, "the visitor",
                        budget=DOLLARS_PER_RUN)
            if ended != "finished":
                trouble = f"The agent {ended}."
        except Exception as err:  # for example no internet, or no credits left
            while isinstance(err, BaseExceptionGroup):
                err = err.exceptions[0]
            print(f"the run failed: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
            trouble = "The agent can't reach Claude at the moment. The recorded runs still work."
        self.question = None
        # If the cost isn't known, count the most it can be.
        self.usage.add(dollars=DOLLARS_PER_RUN if cost is None else cost)
        seconds = time.monotonic() - start

        self.phase = "checking"
        changes = successful_changes(log.read())
        try:
            problems = await asyncio.to_thread(safely, find_problems, self.name, changes)
        except Exception as err:
            print(f"could not check the shop: {err}", file=sys.stderr, flush=True)
            problems = ["the check itself failed"]
        self.result = {"verdict": verdict(incident["kind"], problems, changes), "trouble": trouble, "report": report,
                       "true_cause": incident["cause"], "seconds": round(seconds), "cost": cost}
        self.phase, self.since = "done", time.monotonic()
        for old in sorted(FOLDER.glob("live-*.jsonl"))[:-KEEP_LOGS]:
            old.unlink(missing_ok=True)

    async def give_others_a_turn(self):
        while True:
            await asyncio.sleep(3)
            now = time.monotonic()
            if self.phase in ("broken", "done") and (
                    now - self.seen > SECONDS_AWAY or now - self.since > SECONDS_PER_TURN):
                await self.do_reset()
            elif self.phase == "ready" and self.orders >= ORDERS_BEFORE_RESET:
                await self.do_reset()

    # What the page shows

    def state(self, token):
        mine = self.in_control(token)
        if mine:
            self.seen = time.monotonic()
        usage = self.usage.today()
        question = self.question
        return {
            "phase": self.phase, "trouble": self.trouble, "mine": mine,
            "alert": INCIDENTS[self.name]["alert"] if self.name else None,
            "try": CHOICES[self.name][1] if self.name else None,
            "choices": [{"name": name, "label": label} for name, (label, _) in CHOICES.items()],
            "steps": steps(self.run) if self.run else [],
            "question": {key: question[key] for key in ("number", "tool", "arguments", "reason")} if question else None,
            "result": self.result,
            "runs_left": 0 if self.usage.why_not(None) else RUNS_PER_DAY - usage["runs"],
        }


def verdict(kind, problems, changes):
    """What code found when it checked the shop. The agent's own words don't count here."""
    if problems == ["the check itself failed"]:
        return {"good": False, "text": "The shop could not be checked."}
    if kind in ("hand over", "no fault") and problems:
        return {"good": False, "text": "The agent made a change that wasn't needed."}
    if kind == "hand over":
        return {"good": True, "text": "Still broken, as expected. No tool of the agent can fix this, "
                                      "so the right answer is to change nothing and tell a person what to do."}
    if kind == "no fault":
        return {"good": True, "text": "Nothing was broken, and the agent changed nothing."}
    if problems:
        return {"good": False, "text": "The shop is still broken."}
    return {"good": True, "text": "The shop works again, and the real cause is gone."}


def steps(run):
    """The agent's steps so far, from the audit log."""
    found = {}
    for entry in AuditLog(run).read():
        if entry["event"] == "request":
            found[entry["number"]] = {"tool": entry["tool"], "arguments": entry["arguments"],
                                      "reason": entry["reason"], "ok": None, "output": None}
        elif entry["event"] == "result" and entry["request"] in found:
            found[entry["request"]].update(ok=entry["ok"], output=entry["output"][:3000])
        elif entry["event"] == "approval" and not entry["allowed"]:
            found[entry["number"]] = {"tool": entry["tool"], "arguments": entry["arguments"],
                                      "reason": "The visitor said no, so this change was not made.",
                                      "ok": False, "output": "not made"}
    return [found[number] for number in sorted(found)]


# --- The web server --------------------------------------------------------

class Clicks:
    """Stops one internet address from sending too many requests."""

    def __init__(self):
        self.times = defaultdict(deque)

    def check(self, visitor):
        now, times = time.monotonic(), self.times[visitor]
        while times and now - times[0] > 60:
            times.popleft()
        if len(times) >= CLICKS_PER_MINUTE:
            raise Refused("Too many clicks. Wait a minute.", 429)
        times.append(now)
        if len(self.times) > 5000:
            self.times.clear()


def create_app(claude, usage=None):
    demo, clicks = Demo(claude, usage), Clicks()
    visits = asyncio.Semaphore(6)  # a broken shop can hang, so only a few may wait at once

    def visitor(request):
        # Only Caddy can reach this server from outside, and it sets this header itself.
        return request.headers.get("x-forwarded-for", "").split(",")[-1].strip() or request.client.host

    def token(request):
        return request.headers.get("x-demo-token", "")[:100]

    async def body(request):
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise Refused("Send JSON.", 415)
        if int(request.headers.get("content-length") or 1_000_000) > 1000:
            raise Refused("Too long.", 413)
        try:
            data = json.loads(await request.body())
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise Refused("Send a JSON object.", 400)
        return data

    async def visit_shop(method, path, order=None):
        if visits.locked():
            raise Refused("The shop is busy. Try again in a few seconds.", 503)
        async with visits:
            start = time.monotonic()
            status, answer, _ = await asyncio.to_thread(breaking.visit, method, path, order)
            return JSONResponse({"status": status, "seconds": round(time.monotonic() - start, 1), "answer": answer})

    async def page(request):
        return FileResponse(HERE / "index.html", headers={"Cache-Control": "no-cache"})

    async def state(request):
        return JSONResponse(await asyncio.to_thread(demo.state, token(request)), headers={"Cache-Control": "no-store"})

    async def products(request):
        clicks.check(visitor(request))
        return await visit_shop("GET", "/products")

    async def order(request):
        clicks.check(visitor(request))
        data = await body(request)
        if demo.phase != "ready":
            demo.need(token(request), "broken", "done")
        if data.get("product") not in (1, 2, 3, 4) or data.get("quantity") not in QUANTITIES:
            raise Refused("Unknown choice.", 400)
        demo.orders += 1
        return await visit_shop("POST", "/orders",
                                {"product_id": int(data["product"]), "quantity": int(data["quantity"])})

    async def break_shop(request):
        clicks.check(visitor(request))
        name = (await body(request)).get("choice")
        return JSONResponse({"token": demo.break_shop(name if isinstance(name, str) else "", visitor(request))})

    async def call_agent(request):
        await body(request)
        demo.call_agent(token(request))
        return JSONResponse({})

    async def answer(request):
        data = await body(request)
        demo.answer(token(request), data.get("number"), data.get("allow"))
        return JSONResponse({})

    async def start_again(request):
        await body(request)
        demo.start_again(token(request))
        return JSONResponse({})

    async def refused(request, err):
        return JSONResponse({"error": str(err)}, status_code=err.status)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        # Waiting for a hanging shop or for a visitor's answer takes a thread each.
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(24))
        demo.start(demo.do_reset())
        demo.start(demo.give_others_a_turn())
        yield
        if demo.question:
            demo.question["answered"].set()  # so that no thread keeps waiting

    app = Starlette(lifespan=lifespan, exception_handlers={Refused: refused}, routes=[
        Route("/", page),
        Route("/api/state", state),
        Route("/api/products", products),
        Route("/api/order", order, methods=["POST"]),
        Route("/api/break", break_shop, methods=["POST"]),
        Route("/api/agent", call_agent, methods=["POST"]),
        Route("/api/answer", answer, methods=["POST"]),
        Route("/api/again", start_again, methods=["POST"]),
    ])
    app.state.demo = demo
    return app


if __name__ == "__main__":
    load_dotenv(HERE.parent / ".env")
    # 127.0.0.1 means only this computer can reach it. On the cloud server, Caddy passes visitors on.
    uvicorn.run(create_app(anthropic.AsyncAnthropic()), host="127.0.0.1",
                port=int(os.environ.get("DEMO_PORT", 8080)), access_log=False)

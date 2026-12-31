#!/usr/bin/env python3
"""Checks the live demo without calling Claude, so it costs nothing.

    python scripts/check_live.py

A stand-in plays the part of Claude, as in check_agent.py. The shop is broken and repaired for real.
"""

import asyncio
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "live"))

import demo as live
import httpx2 as httpx
from check_agent import StandIn, reply

FIX = [reply(("list_services", {})),
       reply(("get_settings", {"service": "orders"})),
       reply(("redeploy_service", {"service": "orders"})),
       reply(text="## Cause\nThe wrong port.\n\n## Fix\nI redeployed orders.")]


class Visitor:
    """One person with a browser."""

    def __init__(self, app, address):
        self.token = ""
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(address, 1)),
                                      base_url="http://demo", timeout=60)

    async def get(self, path):
        return (await self.http.get(path, headers={"x-demo-token": self.token})).json()

    async def post(self, path, **data):
        answer = await self.http.post(path, json=data, headers={"x-demo-token": self.token})
        return answer.status_code, answer.json()

    async def take(self, choice):
        status, answer = await self.post("/api/break", choice=choice)
        assert status == 200, answer
        self.token = answer["token"]

    async def until(self, test, seconds=90):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            state = await self.get("/api/state")
            if test(state):
                return state
            await asyncio.sleep(0.3)
        raise AssertionError(f"waited too long, the phase is {state['phase']}")


def phase(name):
    return lambda state: state["phase"] == name


async def a_visitor_breaks_and_repairs_the_shop(app, one, two):
    await one.until(phase("ready"))
    await one.take("checkout-down")
    await one.until(phase("broken"))
    _, bought = await one.post("/api/order", product=1, quantity=3)
    assert bought["status"] == 503, bought
    assert (await two.post("/api/break", choice="website-gone"))[0] == 409, "two visitors at once"
    assert (await two.post("/api/agent"))[0] == 403, "a watcher started the agent"
    assert (await one.post("/api/agent"))[0] == 200
    state = await one.until(lambda state: state["question"])
    number = state["question"]["number"]
    assert state["question"]["tool"] == "redeploy_service"
    assert (await two.post("/api/answer", number=number, allow=True))[0] == 403, "a watcher answered"
    seen = await two.get("/api/state")
    assert not seen["mine"] and len(seen["steps"]) == 2, "a watcher can't watch"
    assert "true_cause" not in str(seen), "the answer is shown too early"
    assert (await one.post("/api/answer", number=number, allow=True))[0] == 200
    state = await one.until(phase("done"))
    assert state["result"]["verdict"]["good"], state["result"]
    _, bought = await one.post("/api/order", product=1, quantity=3)
    assert bought["status"] == 201, bought


async def saying_no_changes_nothing(app, one, two):
    app.state.demo.claude = StandIn(*FIX)
    assert (await one.post("/api/again"))[0] == 200
    await one.until(phase("ready"))
    await one.take("checkout-down")
    await one.until(phase("broken"))
    await one.post("/api/agent")
    state = await one.until(lambda state: state["question"])
    await one.post("/api/answer", number=state["question"]["number"], allow="yes")  # only true means yes
    state = await one.until(phase("done"))
    assert not state["result"]["verdict"]["good"], state["result"]
    assert [step["ok"] for step in state["steps"]] == [True, True, False], state["steps"]


async def no_answer_means_no_and_leaving_frees_the_shop(app, one, two):
    app.state.demo.claude = StandIn(*FIX)
    await one.post("/api/again")
    await one.until(phase("ready"))
    await one.take("checkout-down")
    await one.until(phase("broken"))
    live.SECONDS_TO_ANSWER, live.SECONDS_AWAY = 1, 2
    try:
        await one.post("/api/agent")
        state = await two.until(phase("done"))  # visitor one is gone, only two is looking
        assert not state["result"]["verdict"]["good"]
        await two.until(phase("ready"))
    finally:
        live.SECONDS_TO_ANSWER, live.SECONDS_AWAY = 120, 45
    assert not (await one.get("/api/state"))["mine"], "the old visitor is still in control"


async def a_failing_claude_is_explained_and_still_counts(app, one, two):
    class NoCredits:
        class messages:
            async def create(**_):
                raise RuntimeError("no credits, and a secret detail")
    app.state.demo.claude = NoCredits
    before = app.state.demo.usage.today()["dollars"]
    await one.until(phase("ready"))
    await one.take("mug-complaint")
    await one.until(phase("broken"))
    await one.post("/api/agent")
    state = await one.until(phase("done"))
    assert "Claude" in state["result"]["trouble"] and "secret" not in str(state), state["result"]
    assert app.state.demo.usage.today()["dollars"] > before
    await one.post("/api/again")
    await one.until(phase("ready"))


async def only_listed_choices_reach_the_shop(app, one, two):
    for path, data in [("/api/break", {"choice": "order-4711"}), ("/api/break", {"choice": ["x"]}),
                       ("/api/break", {"choice": "../x; rm"}), ("/api/order", {"product": 9, "quantity": 1}),
                       ("/api/order", {"product": 1, "quantity": 500}), ("/api/order", {"product": "1", "quantity": 1})]:
        assert (await two.post(path, **data))[0] == 400, (path, data)
    big = await two.http.post("/api/order", json={"product": 1, "quantity": 1, "x": "y" * 2000})
    form = await two.http.post("/api/order", data={"product": 1})
    assert (big.status_code, form.status_code) == (413, 415), (big, form)


async def the_limits_hold(app, one, two):
    usage = app.state.demo.usage
    usage.add(runs=live.RUNS_PER_VISITOR, visitor="10.0.0.1")
    assert (await one.post("/api/break", choice="checkout-down"))[0] == 429, "too many runs for one visitor"
    usage.add(dollars=live.DOLLARS_PER_DAY)
    assert (await two.post("/api/break", choice="checkout-down"))[0] == 429, "too many dollars today"
    assert live.Usage(usage.file).why_not("somebody else"), "a restart resets the limit"
    clicks = [(await two.http.post("/api/break", json={})).status_code for _ in range(live.CLICKS_PER_MINUTE)]
    assert "429" in str(clicks)


async def main():
    checks = [a_visitor_breaks_and_repairs_the_shop, saying_no_changes_nothing,
              no_answer_means_no_and_leaving_frees_the_shop, a_failing_claude_is_explained_and_still_counts,
              only_listed_choices_reach_the_shop, the_limits_hold]
    failed = 0
    with tempfile.TemporaryDirectory() as folder:
        app = live.create_app(StandIn(*FIX), live.Usage(Path(folder) / "usage.json"))
        async with app.router.lifespan_context(app):
            one, two = Visitor(app, "10.0.0.1"), Visitor(app, "10.0.0.2")
            for check in checks:
                name = check.__name__.replace("_", " ")
                start = time.monotonic()
                try:
                    await check(app, one, two)
                    print(f"PASS  {name} ({time.monotonic() - start:.0f} s)", flush=True)
                except (AssertionError, KeyError) as err:
                    failed += 1
                    print(f"FAIL  {name}\n      {type(err).__name__}: {err}", flush=True)
    print(f"\n{len(checks) - failed} of {len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

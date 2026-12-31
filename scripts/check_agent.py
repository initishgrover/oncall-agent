#!/usr/bin/env python3
"""Checks the agent's safety rules without calling Claude, so it costs nothing.

    python scripts/check_agent.py

A stand-in plays the part of Claude and follows a script. This proves that the loop,
the approval step and the limits work. It says nothing about how clever the agent is:
only a real run shows that. The shop must be running and healthy.
"""

import asyncio
import contextlib
import io
import os
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))

import agent
import incident
import team
from anthropic.types import Message
from audit import AuditLog
from mcp import Client

RUN = "self-check-agent"


def reply(*tool_calls, text="", stop=None, tokens=1000):
    """Build a reply in the same format Claude uses."""
    content = [{"type": "text", "text": text, "citations": None}] if text else []
    content += [{"type": "tool_use", "id": f"call_{i}", "name": name,
                 "input": {"reason": "following the script", **arguments}}
                for i, (name, arguments) in enumerate(tool_calls)]
    return Message.model_validate({
        "id": "msg_test", "type": "message", "role": "assistant", "model": agent.MODEL,
        "content": content, "stop_sequence": None,
        "stop_reason": stop or ("tool_use" if tool_calls else "end_turn"),
        "usage": {"input_tokens": tokens, "output_tokens": 100},
    })


class StandIn:
    """Pretends to be Claude: gives the next scripted reply and remembers what it was sent."""

    def __init__(self, *replies, repeat=False):
        self.replies, self.repeat, self.requests = list(replies), repeat, []
        self.messages = SimpleNamespace(create=self.create)

    async def create(self, **request):
        self.requests.append({**request, "messages": list(request["messages"])})
        return self.replies[0] if self.repeat else self.replies.pop(0)


async def run(claude, approve, investigate=agent.investigate):
    """Run the agent quietly. Returns the outcome and the lines in the audit log."""
    log = AuditLog(RUN)
    log.path.unlink(missing_ok=True)
    async with Client(agent.tool_server(RUN)) as shop:
        with contextlib.redirect_stdout(io.StringIO()):
            outcome, _, _ = await investigate(claude, shop, log, "test alert", approve, "the self-check")
    assert log.first_bad_line() is None, "the audit log is broken"
    return outcome, log.read()


def nobody_should_ask(*_):
    raise AssertionError("asked for approval to look at something")


def requested(entries):
    return [entry["tool"] for entry in entries if entry["event"] == "request"]


async def fixes_an_incident_when_you_say_yes():
    incident.INCIDENTS["checkout-down"]["break"]()
    try:
        claude = StandIn(
            reply(("get_logs", {"service": "orders"}), ("get_settings", {"service": "orders"})),
            reply(("redeploy_service", {"service": "orders"})),
            reply(text="Cause: wrong port"))
        outcome, entries = await run(claude, lambda *_: True)
        assert outcome == "finished", outcome
        assert incident.is_fixed("checkout-down"), "the shop is still broken"
    finally:
        incident.INCIDENTS["checkout-down"]["fix"]()
    results = claude.requests[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["call_0", "call_1"], "results don't match the calls"
    assert "8080" in results[1]["content"], "Claude didn't get the tool's output"
    assert [e["event"] for e in entries if e["event"] in ("alert", "approval", "report")] == [
        "alert", "approval", "report"], "the log is missing something"


async def changes_nothing_when_you_say_no():
    claude = StandIn(reply(("redeploy_service", {"service": "orders"})), reply(text="Not fixed"))
    _, entries = await run(claude, lambda *_: False)
    assert requested(entries) == [], "the change ran anyway"
    [result] = claude.requests[1]["messages"][-1]["content"]
    assert result["is_error"] and "said no" in result["content"], result


async def looking_needs_no_approval():
    claude = StandIn(reply(("list_services", {})), reply(text="All fine"))
    _, entries = await run(claude, nobody_should_ask)
    assert requested(entries) == ["list_services"]


async def an_unknown_tool_does_no_harm():
    claude = StandIn(reply(("delete_everything", {})), reply(text="No such tool"))
    outcome, _ = await run(claude, lambda *_: True)
    [result] = claude.requests[1]["messages"][-1]["content"]
    assert outcome == "finished" and result["is_error"], result


async def stops_at_the_cost_limit():
    claude = StandIn(reply(("list_services", {}), tokens=90_000), repeat=True)
    outcome, entries = await run(claude, nobody_should_ask)
    spent = entries[-1]["cost_usd"]
    assert "cost limit" in outcome, outcome
    assert agent.MAX_COST <= spent < agent.MAX_COST * 1.2, spent


async def stops_at_the_step_limit():
    claude = StandIn(reply(("list_services", {}), tokens=1), repeat=True)
    outcome, _ = await run(claude, nobody_should_ask)
    assert "step limit" in outcome and len(claude.requests) == agent.MAX_STEPS, outcome


async def an_unfinished_reply_runs_no_tools():
    claude = StandIn(reply(("redeploy_service", {"service": "orders"}), stop="max_tokens"))
    outcome, entries = await run(claude, lambda *_: True)
    assert outcome == "stopped: max_tokens" and requested(entries) == [], outcome


async def the_tools_never_get_the_api_key():
    before = os.environ.get("ANTHROPIC_API_KEY")
    os.environ["ANTHROPIC_API_KEY"] = "test-value"
    try:
        assert "test-value" not in agent.tool_server(RUN).env.values()
    finally:
        os.environ.pop("ANTHROPIC_API_KEY")
        if before is not None:
            os.environ["ANTHROPIC_API_KEY"] = before


async def in_the_team_only_the_fixer_can_change_the_shop():
    redeploy = reply(("redeploy_service", {"service": "orders"}))
    claude = StandIn(redeploy, reply(text="Findings"), redeploy, reply(text="Account"),
                     redeploy, reply(text="Final report"))
    asked = []
    _, entries = await run(claude, lambda *_: asked.append(1), team.investigate)  # append gives None, so "no"
    assert len(asked) == 1, f"a person was asked {len(asked)} times"
    assert requested(entries) == [], "a change ran without a yes"
    menus = [{tool["name"] for tool in request["tools"]} for request in claude.requests[::2]]
    assert ["redeploy_service" in menu for menu in menus] == [False, True, False], menus
    story = claude.requests[4]["messages"][0]["content"]
    assert "test alert" in story and "Findings" in story and "Account" in story, story


async def the_team_goes_back_only_once():
    claude = StandIn(*[reply(text=text) for text in ("Findings", "Account", "SEND BACK: look again")] * 2)
    outcome, entries = await run(claude, nobody_should_ask, team.investigate)
    assert outcome == "finished" and claude.replies == [], outcome
    assert "SEND BACK: look again" in claude.requests[3]["messages"][0]["content"], "the investigator wasn't told why"
    assert team.LAST_ROUND in claude.requests[5]["messages"][0]["content"]
    assert [entry["by"] for entry in entries if entry["event"] == "handoff"] == [
        "investigator", "fixer", "reviewer"] * 2


async def the_team_shares_one_cost_limit():
    # Each agent costs about 3 cents here, so the second round has to stop early.
    look = reply(("list_services", {}), tokens=99_000)
    claude = StandIn(*[look, look, reply(text="SEND BACK", tokens=99_000)] * 6)
    outcome, entries = await run(claude, nobody_should_ask, team.investigate)
    assert "cost limit" in outcome and entries[-1]["cost_usd"] < agent.MAX_COST * 1.2, entries[-1]


CHECKS = [
    fixes_an_incident_when_you_say_yes,
    changes_nothing_when_you_say_no,
    looking_needs_no_approval,
    an_unknown_tool_does_no_harm,
    stops_at_the_cost_limit,
    stops_at_the_step_limit,
    an_unfinished_reply_runs_no_tools,
    the_tools_never_get_the_api_key,
    in_the_team_only_the_fixer_can_change_the_shop,
    the_team_goes_back_only_once,
    the_team_shares_one_cost_limit,
]


async def main():
    incident.require_healthy_shop()
    passed = 0
    for check in CHECKS:
        name = check.__name__.replace("_", " ")
        try:
            await check()
            passed += 1
            print(f"PASS  {name}")
        except (AssertionError, KeyError, ValueError, IndexError) as err:
            print(f"FAIL  {name}\n      {type(err).__name__}: {str(err)[:500]}")
    print(f"\n{passed} of {len(CHECKS)} checks passed")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

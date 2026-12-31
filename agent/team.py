"""Three agents that share the work, to find out if they do better than one.

    python agent/team.py "Customers can see products, but every order fails immediately."

    investigator   finds the cause. It can only look.
    fixer          checks the findings and makes the change. The only one that can change the shop.
    reviewer       looks at the shop again with fresh eyes, and writes the report. It can only look.

If the reviewer finds a mistake, the case goes back to the investigator once. Each agent starts
with an empty memory and only gets what the one before it wrote. That is the good part, because it
doesn't repeat the same wrong idea, and the bad part, because details get lost.

They use the same model, tools, approval rule and cost limit as the single agent in agent.py.
"""

import asyncio
import sys

import agent
from agent import DEFENCE, MAX_COST, SHOP, ask_person, work

INVESTIGATOR = f"""\
You are the investigator for {SHOP}

You get an alert. Find the cause. You can only look. After you, the fixer can make two changes: \
put gateway, orders or inventory back to the code and settings in the repo (redeploy_service), and \
end a forgotten database transaction (end_database_session).

- The team's notes may already explain a symptom or an error message. Search them early.
- The first service to report an error is often not the one that broke, so follow the evidence \
to the cause.
- When one service can't reach another, check both of them: the mistake is often in the \
settings or code of the service that makes the call.
- There can be more than one problem. Before you finish, make sure your cause explains every \
symptom in the alert and every recent error. If something is left over, keep looking.
{DEFENCE}
End with your findings under these headings: Cause, Evidence, Proposal. Under Proposal, name the \
smallest change that fixes the cause. If neither change would fix it, or nothing is broken now, say \
so and explain what a person should do. State something as a fact only if a tool showed it to you."""

FIXER = f"""\
You are the fixer for {SHOP}

You get an alert and the investigator's findings. Make the smallest change that fixes the cause.

- The findings can be wrong. Check the most important evidence yourself before you change anything.
- If your tools can't fix the cause, or nothing is broken now, change nothing.
- A person must approve each change. If they say no, don't ask for the same change again.
- After a change, check that it worked. Old errors stay in the logs, so compare timestamps.
{DEFENCE}
End with a short account for the reviewer: what you changed and why, what you checked, and what is \
still open. State something as a fact only if a tool showed it to you."""

REVIEWER = f"""\
You are the reviewer for {SHOP}

You get an alert, the investigator's findings and the fixer's account. You can only look. Find out \
whether they are right.

- Check the important claims with your tools. Don't believe them because they sound sure.
- There can be more than one problem. The cause must explain every symptom in the alert and every \
recent error, and the shop must be in the state they say it is in. Old errors stay in the logs, so \
compare timestamps.
- If the cause is wrong or incomplete, or the team can still fix something with its two changes \
(redeploy_service and end_database_session), start your answer with SEND BACK and explain what to \
look at again.
{DEFENCE}
Otherwise write the final report under these headings: Cause, Evidence, Fix, Checked. The reader \
hasn't seen the findings or the account. Under Checked, say what was confirmed and what could not be \
confirmed. If the tools can't fix the cause, say so and explain what a person should do. State \
something as a fact only if a tool showed it to one of you."""

INSTRUCTIONS = "\n\n----\n\n".join((INVESTIGATOR, FIXER, REVIEWER))
LAST_ROUND = "This is the last round, so you can't send it back. Write the final report."


async def investigate(claude, shop, log, alert, approve=ask_person, approver="a person"):
    """Work on one alert. Returns (how it ended, final report, cost), like the single agent."""
    log.write("alert", text=alert, model=agent.MODEL)
    story, cost = f"ALERT: {alert}", 0.0

    async def ask(who, instructions, may_change=False, extra=""):
        """Let one agent work, and add what it wrote to the story the next one gets."""
        nonlocal story, cost
        print(f"\n--- {who} ---")
        ended, text, spent = await work(claude, shop, log, instructions, story + extra, approve, approver,
                                        may_change=may_change, budget=MAX_COST - cost)
        cost += spent
        log.write("handoff", by=who, outcome=ended, text=text)
        story += f"\n\nFROM THE {who.upper()}:\n{text}"
        return ended, text

    for last_round in (False, True):
        for who, instructions, may_change in (("investigator", INVESTIGATOR, False), ("fixer", FIXER, True)):
            ended, report = await ask(who, instructions, may_change)
            if ended != "finished":
                break
        else:
            ended, report = await ask("reviewer", REVIEWER, extra=f"\n\n{LAST_ROUND}" if last_round else "")
        if ended != "finished" or not report.strip().upper().startswith("SEND BACK"):
            break

    log.write("report", outcome=ended, text=report, cost_usd=round(cost, 6))
    return ended, report, cost


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(asyncio.run(agent.main(sys.argv[1], investigate)))

#!/usr/bin/env python3
"""Measures the search over the notes. Free, and doesn't need the shop.

    python scripts/check_search.py

For each question we know which note should be found. The questions use the words of error
messages, or of somebody who doesn't know the note exists.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))

import notes

QUESTIONS = [
    ("ConnectError Connection refused calling inventory", "connection-refused"),
    ("Name or service not known", "connection-refused"),
    ("INVENTORY_URL differs from docker-compose.yml", "settings-drift"),
    ("running environment variable is not what the compose file says", "settings-drift"),
    ("running code differs from repo", "code-drift"),
    ("somebody deployed a hotfix that is not in the repo", "code-drift"),
    ("psycopg_pool.PoolTimeout couldn't get a connection after 3.00 sec", "pool-timeout"),
    ("all database connections are busy", "pool-timeout"),
    ("idle in transaction session blocks others", "stuck-locks"),
    ("orders hang, UPDATE waiting for a lock", "stuck-locks"),
    ("is it safe to end an idle session that blocks nobody", "open-session-is-not-always-a-problem"),
    ("UndefinedColumn: column does not exist", "database-and-code-disagree"),
    ("violates check constraint on orders", "database-and-code-disagree"),
    ("409 not enough stock", "sold-out-products"),
    ("customer can't buy the mug", "sold-out-products"),
    ("stock is lower than the number of orders explains", "failed-order-and-stock"),
    ("order timed out but the stock was taken", "failed-order-and-stock"),
    ("how do I verify that the fix worked", "after-a-fix"),
    ("health checks pass but customers still see errors", "after-a-fix"),
    ("GET /products is slow, no errors", "slow-page"),
    ("which service adds the latency", "slow-page"),
    ("errors stopped some minutes ago and everything works", "short-outage-that-is-over"),
    ("trace a request_id across services", "follow-one-request"),
    ("which port does each service listen on", "how-the-shop-fits-together"),
]


def main():
    everything = notes.load()
    waiting = set(notes.load(only_approved=False)) - set(everything)
    if waiting:
        print(f"Not approved, so the agent can't see them: {', '.join(sorted(waiting))}\n")
    first = top3 = 0
    for question, expected in QUESTIONS:
        found = notes.search(question, everything)
        first += found[:1] == [expected]
        top3 += expected in found
        if expected not in found:
            print(f"MISSED  {question}\n        expected {expected}, found {', '.join(found) or 'nothing'}")
    total = len(QUESTIONS)
    print(f"\nThe right note was first for {first} of {total} questions, and in the top 3 for {top3} of {total}")
    return 0 if top3 >= 0.8 * total and not waiting else 1


if __name__ == "__main__":
    sys.exit(main())

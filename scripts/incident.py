#!/usr/bin/env python3
"""Breaks the shop in realistic ways, and checks whether it has been fixed.

    python3 scripts/incident.py list
    python3 scripts/incident.py break checkout-down
    python3 scripts/incident.py check checkout-down    # is it fixed?
    python3 scripts/incident.py fix checkout-down      # SPOILER: applies the known fix
    python3 scripts/incident.py test                   # break and fix every incident
    python3 scripts/incident.py test slow-products     # or only some
    python3 scripts/incident.py reset                  # start again with a clean shop

The incidents themselves, and their answers, are in incidents.py.
"""

import sys

from breaking import failed_shop_checks, reset_shop
from incidents import INCIDENTS, problems_left


def is_fixed(name):
    problems = problems_left(name)
    for problem in problems:
        print(f"      {problem}")
    return not problems


def require_healthy_shop():
    failed = failed_shop_checks()
    if failed:
        sys.exit("The shop must be running and healthy first. Failing: " + ", ".join(sorted(failed))
                 + "\nTo reset it: python3 scripts/incident.py reset")


def is_broken_as_designed(name):
    incident = INCIDENTS[name]
    failed = failed_shop_checks()
    if failed != incident["breaks"]:
        print(f"      failed checks: {sorted(failed)}\n      expected: {sorted(incident['breaks'])}")
        return False
    if incident["kind"] == "no fault":
        return True
    try:
        incident["verify"]()
    except (AssertionError, SystemExit):
        return True
    print("      the cause can't be detected")
    return False


def test(names):
    require_healthy_shop()
    passed = 0
    for name in names:
        print(f"\n{name}", flush=True)
        try:
            INCIDENTS[name]["break"]()
            broke = is_broken_as_designed(name)
            print(f"{'PASS' if broke else 'FAIL'}  breaks the shop as designed")
        finally:
            INCIDENTS[name]["fix"]()  # always clean up, even if something above went wrong
        fixed = is_fixed(name)
        print(f"{'PASS' if fixed else 'FAIL'}  known fix repairs it", flush=True)
        passed += broke and fixed
    print(f"\n{passed} of {len(names)} incidents work")
    return 0 if passed == len(names) else 1


def main():
    action, *names = sys.argv[1:] or ["help"]
    if any(name not in INCIDENTS for name in names):
        print("Unknown incident. Try: python3 scripts/incident.py list")
        return 2
    if action == "list" and not names:
        for name, incident in INCIDENTS.items():
            print(f"{name:22}{incident['level']:7}{incident['alert']}")
        return 0
    if action == "reset" and not names:
        print("Resetting the shop and its data...")
        reset_shop()
        return 0
    if action == "test":
        return test(names or list(INCIDENTS))
    if action not in ("break", "check", "fix") or len(names) != 1:
        print(__doc__)
        return 2

    [name] = names
    if action == "break":
        require_healthy_shop()
        print("Breaking the shop...")
        INCIDENTS[name]["break"]()
        print(f"\nALERT: {INCIDENTS[name]['alert']}")
        if INCIDENTS[name]["repo"]:
            print("\nThis one needs the agent to look at a changed copy of the repo, so start it like this:"
                  f"\nONCALL_REPO=.incident/repo python agent/agent.py \"{INCIDENTS[name]['alert']}\"")
        return 0
    if action == "fix":
        INCIDENTS[name]["fix"]()
    fixed = is_fixed(name)
    print("FIXED" if fixed else "NOT FIXED")
    return 0 if fixed else 1


if __name__ == "__main__":
    sys.exit(main())

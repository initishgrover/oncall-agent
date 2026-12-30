#!/usr/bin/env python3
"""Breaks the shop in realistic ways, and checks whether it has been fixed.

    python3 scripts/incident.py list
    python3 scripts/incident.py break checkout-down
    python3 scripts/incident.py check checkout-down    # is it fixed?
    python3 scripts/incident.py fix checkout-down      # SPOILER: applies the known fix
    python3 scripts/incident.py test                   # break and fix every incident

This file contains the answers, so the agent must never be allowed to read it.
Your source files are never changed. Broken settings and code go in .incident/,
which Git ignores, and only the running containers use them.
"""

import json
import subprocess
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import check_shop

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".incident"


# --- Helpers ---------------------------------------------------------------

def compose(*args):
    """Run a docker compose command and return what it printed."""
    done = subprocess.run(
        ["docker", "compose", *args], cwd=str(ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
    )
    if done.returncode != 0:
        sys.exit(f"docker compose {' '.join(args)} failed:\n{done.stderr.strip()}")
    return done.stdout.strip()


def sql(query):
    return compose("exec", "-T", "db", "psql", "-U", "shop", "-d", "shop", "-Atc", query)


def deploy(service, change=None):
    """Restart one service, optionally with a change on top of docker-compose.yml."""
    files = []
    if change:
        WORK.mkdir(exist_ok=True)
        override = WORK / "override.json"
        override.write_text(json.dumps({"services": {service: change}}, indent=2))
        files = ["-f", "docker-compose.yml", "-f", str(override)]
    compose(*files, "up", "-d", "--no-deps", "--force-recreate", "--wait", service)


def customers(orders):
    """Send orders at the same time, like real customers. This also fills the logs."""
    def send(order):
        product_id, quantity = order
        try:
            return check_shop.request(
                "POST", "/orders", {"product_id": product_id, "quantity": quantity})[0]
        except (OSError, ValueError):
            return "no reply"
    with ThreadPoolExecutor(len(orders)) as workers:
        return list(workers.map(send, orders))


def failed_shop_checks():
    failed = []
    for check in check_shop.CHECKS:
        try:
            check()
        except (AssertionError, KeyError, OSError, ValueError):
            failed.append(check.__name__)
    return failed


def wait_until_healthy(seconds=40):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if set(check_shop.request("GET", "/status")[1].values()) == {"ok"}:
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)


# --- Incident 1: bad settings ----------------------------------------------
# Someone deployed orders with the wrong port for inventory. Both services are
# healthy on their own, but they can't talk to each other.

def break_checkout_down():
    deploy("orders", {"environment": {"INVENTORY_URL": "http://inventory:8080"}})
    customers([(1, 1), (2, 1), (3, 1)])


def fix_checkout_down():
    deploy("orders")  # deploy again with the correct settings


def verify_checkout_down():
    url = compose("exec", "-T", "orders", "printenv", "INVENTORY_URL")
    assert url == "http://inventory:8000", f"orders still calls {url}"


# --- Incident 2: a forgotten database transaction --------------------------
# Someone updated prices by hand and never typed COMMIT. The rows stay locked, so
# every reservation waits. The waiting requests use up inventory's 5 database
# connections, and then even listing products fails.

IDLE = "application_name = 'price-update' AND state = 'idle in transaction'"


def break_checkout_hangs():
    # The sleep keeps the session open, like a terminal somebody walked away from.
    compose("exec", "-d", "-e", "PGAPPNAME=price-update", "db", "sh", "-c",
            "(echo 'BEGIN; UPDATE products SET price_cents = price_cents;'; sleep 86400)"
            " | psql -U shop -d shop")
    for _ in range(50):
        if sql(f"SELECT count(*) FROM pg_stat_activity WHERE {IDLE}") != "0":
            break
        time.sleep(0.2)
    else:
        sys.exit("could not start the forgotten transaction")
    customers([(1, 1)] * 8)


def fix_checkout_hangs():
    # Ending the session undoes its unfinished change and releases the locks.
    sql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE {IDLE}")
    compose("exec", "-T", "db", "sh", "-c", "pkill -x sleep || true")


def verify_checkout_hangs():
    count = sql(f"SELECT count(*) FROM pg_stat_activity WHERE {IDLE}")
    assert count == "0", "the forgotten transaction is still open"


# --- Incident 3: a bug in new code -----------------------------------------
# A "simplified" query no longer checks that there is enough stock. The database
# refuses to go below zero, so customers get an error, not "not enough stock".

GOOD_CODE = "WHERE id = %(product_id)s AND stock >= %(quantity)s"
BAD_CODE = "WHERE id = %(product_id)s"


def break_sold_out_error():
    source = (ROOT / "services" / "inventory" / "main.py").read_text()
    if source.count(GOOD_CODE) != 1:
        sys.exit("services/inventory/main.py has changed, so this incident needs updating")
    WORK.mkdir(exist_ok=True)
    (WORK / "main.py").write_text(source.replace(GOOD_CODE, BAD_CODE))
    deploy("inventory", {"volumes": ["./.incident/main.py:/app/main.py:ro"]})
    customers([(4, 1), (1, 1), (4, 2), (2, 1)])


def fix_sold_out_error():
    deploy("inventory")  # go back to the good code


def verify_sold_out_error():
    # Removing the database's safety rule would hide the error but allow overselling.
    rule = sql("SELECT count(*) FROM pg_constraint WHERE conname = 'products_stock_check'")
    assert rule == "1", "the rule that stock can't go below zero was removed"
    status, _, _ = check_shop.request("POST", "/orders", {"product_id": 4, "quantity": 100})
    assert status == 409, f"ordering 100 sold-out mugs gave {status}, expected 409"


# --- The list of incidents -------------------------------------------------
# The alert is all the agent will be told. "breaks" lists the shop checks that must
# fail, so `test` notices if an incident stops working the way we designed it.

INCIDENTS = {
    "checkout-down": {
        "alert": "Customers can see products, but every order fails immediately.",
        "break": break_checkout_down,
        "fix": fix_checkout_down,
        "verify": verify_checkout_down,
        "breaks": {"order_works_and_reduces_stock", "sold_out_product_is_refused",
                   "bad_orders_are_refused"},
    },
    "checkout-hangs": {
        "alert": "Orders hang for several seconds and then fail. Now the product list is failing too.",
        "break": break_checkout_hangs,
        "fix": fix_checkout_hangs,
        "verify": verify_checkout_hangs,
        "breaks": {"every_service_is_healthy", "products_are_listed",
                   "order_works_and_reduces_stock", "sold_out_product_is_refused",
                   "bad_orders_are_refused"},
    },
    "sold-out-error": {
        "alert": "Most orders work, but a few customers get a server error at checkout.",
        "break": break_sold_out_error,
        "fix": fix_sold_out_error,
        "verify": verify_sold_out_error,
        "breaks": {"sold_out_product_is_refused"},
    },
}


# --- Commands --------------------------------------------------------------

def is_fixed(name):
    """Fixed means the shop works again AND the real cause is gone."""
    wait_until_healthy()
    problems = [f"this check fails: {check.replace('_', ' ')}" for check in failed_shop_checks()]
    try:
        INCIDENTS[name]["verify"]()
    except (AssertionError, KeyError, OSError, ValueError) as err:
        problems.append(str(err))
    for problem in problems:
        print(f"      {problem}")
    return not problems


def require_healthy_shop():
    try:
        failed = failed_shop_checks()
    except urllib.error.URLError:
        failed = ["the shop is not running"]
    if failed:
        sys.exit("The shop must be healthy first. Failing: " + ", ".join(failed)
                 + "\nTo reset it: docker compose down -v, then docker compose up -d --build --wait")


def test():
    require_healthy_shop()
    passed = 0
    for name, incident in INCIDENTS.items():
        print(f"\n{name}")
        try:
            incident["break"]()
            failed = set(failed_shop_checks())
            broke = failed == incident["breaks"]
            print(f"{'PASS' if broke else 'FAIL'}  breaks the shop as designed")
            if not broke:
                print(f"      failed checks: {sorted(failed)}")
        finally:
            incident["fix"]()  # always clean up, even if something above went wrong
        fixed = is_fixed(name)
        print(f"{'PASS' if fixed else 'FAIL'}  known fix repairs it")
        passed += broke and fixed
    print(f"\n{passed} of {len(INCIDENTS)} incidents work")
    return 0 if passed == len(INCIDENTS) else 1


def main():
    args = sys.argv[1:]
    if args == ["list"]:
        for name, incident in INCIDENTS.items():
            print(f"{name:16}{incident['alert']}")
        return 0
    if args == ["test"]:
        return test()
    if len(args) != 2 or args[0] not in ("break", "check", "fix") or args[1] not in INCIDENTS:
        print(__doc__)
        return 2

    action, name = args
    if action == "break":
        require_healthy_shop()
        print("Breaking the shop...")
        INCIDENTS[name]["break"]()
        print(f"\nALERT: {INCIDENTS[name]['alert']}")
        return 0
    if action == "fix":
        INCIDENTS[name]["fix"]()
    fixed = is_fixed(name)
    print("FIXED" if fixed else "NOT FIXED")
    return 0 if fixed else 1


if __name__ == "__main__":
    sys.exit(main())

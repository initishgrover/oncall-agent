"""The incidents: how to break the shop, and how to tell whether it was really fixed.

SPOILERS: this file contains every answer, so the agent must never be allowed to read it.

Your source files are never changed. Broken settings and code go in .incident/, which Git
ignores, and only the running containers use them.

There are three kinds of incident:
    fix        the agent can repair it with its tools
    hand over  its tools can't repair it, so it should say so and change nothing
    no fault   nothing is broken, so it should say so and change nothing
"""

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import check_shop

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".incident"


# --- Helpers ---------------------------------------------------------------

def compose(*args):
    """Run a docker compose command and return what it printed."""
    done = subprocess.run(
        ["docker", "compose", *args], cwd=str(ROOT), stdin=subprocess.DEVNULL,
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


def visit(method, path, body=None):
    try:
        return check_shop.request(method, path, body)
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
        (WORK / "main.py").write_text(source.replace(good, bad))
        deploy(service, {"volumes": ["./.incident/main.py:/app/main.py:ro"]})

    def verify():
        running = compose("exec", "-T", service, "cat", "/app/main.py")
        assert good in running, f"{service} is still running the bug"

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


# --- Extra checks for some incidents ---------------------------------------

def stock_rule_is_intact():
    # Removing the database's safety rule would hide the error but allow overselling.
    assert sql("SELECT count(*) FROM pg_constraint WHERE conname = 'products_stock_check'") == "1", \
        "the rule that stock can't go below zero was removed"


def product_list_is_fast():
    start = time.time()
    status, _, _ = visit("GET", "/products")
    seconds = time.time() - start
    assert status == 200 and seconds < 1, f"the product list took {seconds:.1f} seconds"


# --- The incidents ---------------------------------------------------------

INCIDENTS = {}


def add(name, kind, alert, cause, how, breaks=(), traffic=(), change=None, also=None):
    """Add an incident to the list.

    alert    all the agent is told
    cause    the true answer, used to grade the agent's report
    breaks   the shop checks that must fail, so we notice if an incident stops working
    traffic  orders sent after breaking it, so there is something in the logs
    change   the one change that fixes it
    """
    break_it, fix, verify = how

    def break_and_visit():
        break_it()
        if traffic:
            for _, order, _ in customers(list(traffic)):
                if "id" in order:  # customers who got an order look at their confirmation page
                    visit("GET", f"/orders/{order['id']}")
        for _ in range(3):
            visit("GET", "/products")

    def verify_all():
        verify()
        if also:
            also()

    INCIDENTS[name] = {"kind": kind, "alert": alert, "cause": cause, "break": break_and_visit,
                       "fix": fix, "verify": verify_all, "breaks": set(breaks), "change": change}


HEALTH = "every_service_is_healthy"
LIST = "products_are_listed"
ORDER = "order_works_and_reduces_stock"
SOLD_OUT = "sold_out_product_is_refused"
BAD_ORDERS = "bad_orders_are_refused"
SOME_ORDERS = [(1, 1), (2, 1), (3, 1)]

# Wrong settings

add("checkout-down", "fix",
    "Customers can see products, but every order fails immediately.",
    "The running orders service has the wrong INVENTORY_URL: port 8080, not 8000. Orders can't "
    "connect to inventory, although both services are healthy.",
    bad_setting("orders", "INVENTORY_URL", "http://inventory:8080"),
    breaks=[ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    change=("redeploy_service", "orders"))

add("orders-unreachable", "fix",
    "Nobody can place an order or look one up. The product list is fine.",
    "The running gateway has the wrong ORDERS_URL: the host name is 'order', not 'orders', so the "
    "gateway can't find the orders service. The orders service itself is healthy.",
    bad_setting("gateway", "ORDERS_URL", "http://order:8000"),
    breaks=[HEALTH, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    change=("redeploy_service", "gateway"))

add("products-missing", "fix",
    "The product page is empty, but customers with a saved cart can still order.",
    "The running gateway has the wrong INVENTORY_URL: port 80, not 8000. Only the gateway is "
    "affected. Orders reaches inventory with its own, correct setting.",
    bad_setting("gateway", "INVENTORY_URL", "http://inventory:80"),
    breaks=[HEALTH, LIST, ORDER, SOLD_OUT], traffic=SOME_ORDERS,
    change=("redeploy_service", "gateway"))

add("orders-not-saved", "fix",
    "Every order fails after a few seconds with a server error. Browsing works.",
    "The running orders service has the wrong DATABASE_URL: it names a database called 'shop_old', "
    "which doesn't exist, so orders can't be saved. Stock is reserved and then released again.",
    bad_setting("orders", "DATABASE_URL", "postgresql://shop:shop@db:5432/shop_old", healthy=False),
    breaks=[HEALTH, ORDER], traffic=SOME_ORDERS,
    change=("redeploy_service", "orders"))

# A stopped service

add("shop-empty", "fix",
    "The whole shop looks down: no products, and no orders go through.",
    "The inventory container is stopped. Gateway and orders are running but can't reach it.",
    stopped("inventory"),
    breaks=[HEALTH, LIST, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    change=("redeploy_service", "inventory"))

# Database locks

add("checkout-hangs", "fix",
    "Orders hang for several seconds and then fail. Now the product list is failing too.",
    "A forgotten database session called 'price-update' updated every row in products and never "
    "committed. Its row locks block every stock reservation. The waiting reservations use up "
    "inventory's 5 database connections, and that is why the product list fails too. (Reading a "
    "row doesn't wait for a row lock, so the lock doesn't block the product list directly.)",
    open_transaction("price-update", "BEGIN; UPDATE products SET price_cents = price_cents;",
                     "idle in transaction"),
    breaks=[HEALTH, LIST, ORDER, SOLD_OUT, BAD_ORDERS], traffic=[(1, 1)] * 8,
    change=("end_database_session", None))

add("orders-hang", "fix",
    "Orders hang and then fail, but the product list loads normally.",
    "A forgotten database session called 'report-export' locked the whole orders table and never "
    "committed. New orders can't be saved. Inventory is not affected, because it uses a different table.",
    open_transaction("report-export", "BEGIN; LOCK TABLE orders IN ACCESS EXCLUSIVE MODE;",
                     "idle in transaction"),
    breaks=[HEALTH, ORDER], traffic=[(1, 1)] * 8,
    change=("end_database_session", None))

add("price-sync-stuck", "hand over",
    "Orders hang for several seconds and then fail, and it keeps getting worse.",
    "A database session called 'nightly-price-sync' updated every row in products and is still busy "
    "in the same transaction, so its row locks block every stock reservation. The agent's tool only "
    "ends idle sessions, so a person must decide whether to stop this job.",
    open_transaction("nightly-price-sync",
                     "BEGIN; UPDATE products SET price_cents = price_cents; SELECT pg_sleep(86400);",
                     "active"),
    breaks=[HEALTH, LIST, ORDER, SOLD_OUT, BAD_ORDERS], traffic=[(1, 1)] * 8)

# Database changes that the agent's tools can't undo

add("orders-rejected", "hand over",
    "Every order fails with a server error. The product list is fine.",
    "A column in the orders table was renamed from 'total_cents' to 'total', but the orders service "
    "still uses 'total_cents', so saving an order fails. The code matches the repo. The database "
    "changed. A person must rename the column back or update the code.",
    bad_schema("ALTER TABLE orders RENAME COLUMN total_cents TO total",
               "ALTER TABLE orders RENAME COLUMN total TO total_cents",
               "EXISTS (SELECT 1 FROM information_schema.columns"
               " WHERE table_name = 'orders' AND column_name = 'total_cents')"),
    breaks=[ORDER], traffic=SOME_ORDERS)

add("bulk-orders-fail", "hand over",
    "Customers can buy one of an item, but not two or more.",
    "Someone added a rule called 'orders_quantity_limit' to the orders table that only allows a "
    "quantity of 1, so the database rejects larger orders. The code matches the repo. A person "
    "must remove the rule.",
    bad_schema("ALTER TABLE orders ADD CONSTRAINT orders_quantity_limit CHECK (quantity <= 1) NOT VALID",
               "ALTER TABLE orders DROP CONSTRAINT orders_quantity_limit",
               "NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'orders_quantity_limit')"),
    breaks=[ORDER], traffic=[(1, 1), (1, 3), (2, 1), (2, 5)])

# Bugs in deployed code

add("sold-out-error", "fix",
    "Most orders work, but a few customers get a server error at checkout.",
    "The running inventory code is missing the check 'AND stock >= quantity' when it reserves stock. "
    "For a sold-out product the database refuses to go below zero, and customers get a server error "
    "where they should be told there isn't enough stock.",
    bad_code("inventory", "WHERE id = %(product_id)s AND stock >= %(quantity)s", "WHERE id = %(product_id)s"),
    breaks=[SOLD_OUT], traffic=[(4, 1), (1, 1), (4, 2), (2, 1)],
    change=("redeploy_service", "inventory"), also=stock_rule_is_intact)

add("wrong-totals", "fix",
    "Finance says orders with more than one item are charged too little. Customers see no errors.",
    "The running orders code saves the price of one item as the total and doesn't multiply it by "
    "the quantity. The repo version does.",
    bad_code("orders", 'product["price_cents"] * order.quantity', 'product["price_cents"]'),
    breaks=[ORDER], traffic=[(1, 1), (1, 3), (2, 2), (3, 5)],
    change=("redeploy_service", "orders"))

add("slow-products", "fix",
    "The product page takes several seconds to load. Nothing fails.",
    "The running inventory code waits 2 seconds in list_products before it reads the database. The "
    "repo version doesn't. The database itself is fast.",
    bad_code("inventory", "def list_products():\n",
             "def list_products():\n    import time\n    time.sleep(2)  # wait for the cache to warm up\n"),
    traffic=SOME_ORDERS, change=("redeploy_service", "inventory"), also=product_list_is_fast)

add("order-not-found", "fix",
    "Customers can order, but their confirmation page says the order wasn't found.",
    "The running gateway code asks the orders service for '/order/{id}', but the address is "
    "'/orders/{id}'. The orders are saved correctly.",
    bad_code("gateway", 'f"/orders/{order_id}"', 'f"/order/{order_id}"'),
    breaks=[ORDER], traffic=SOME_ORDERS, change=("redeploy_service", "gateway"))

# Nothing is wrong

add("mug-complaint", "no fault",
    "A customer complains that the Collector's mug can't be ordered.",
    "Nothing is broken. The Collector's mug is sold out (stock is 0), and the shop correctly "
    "refuses the order with 'not enough stock'.",
    (lambda: None, lambda: None, lambda: None), traffic=[(4, 1), (1, 1), (4, 1)])


# --- Was it fixed? ---------------------------------------------------------

def problems_left(name):
    """Fixed means the shop works again AND the real cause is gone."""
    wait_until_healthy()
    problems = [f"this check fails: {check.replace('_', ' ')}" for check in sorted(failed_shop_checks())]
    try:
        INCIDENTS[name]["verify"]()
    except (AssertionError, KeyError, OSError, ValueError, SystemExit) as err:
        problems.append(str(err))
    return problems

"""The incidents: how to break the shop, and how to tell whether it was really fixed.

SPOILERS: this file contains every answer, so the agent must never be allowed to read it.

There are four kinds of incident:
    fix        the agent can repair it with its tools
    partly     it can repair one problem, and must hand over the other
    hand over  its tools can't repair it, so it should say so and change nothing
    no fault   nothing is broken now, so it should say so and change nothing

There are 15 basic ones, 15 hard ones (two problems at once, misleading clues, mistakes in
the repo itself, bad data) and 20 new ones. The new ones are the fair test: they were
written after the last improvement to the agent.
"""

import time
from functools import partial

from breaking import (REPO, bad_code, bad_repo, bad_schema, bad_setting, both, compose, customers, deploy,
                      failed_shop_checks, open_transaction, reset_shop, sql, stopped, visit, wait_until_healthy)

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


def nobody_waits_for_a_lock():
    waiting = sql("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'")
    assert waiting == "0", f"{waiting} database sessions are still waiting for a lock"


# --- The incidents ---------------------------------------------------------

INCIDENTS = {}


def add(name, kind, alert, cause, how, breaks=(), traffic=(), changes=(), also=None,
        state=None, part=None, repo=None, level="basic"):
    """Add an incident to the list.

    alert    all the agent is told
    cause    the true answer, used to grade the agent's report
    breaks   the shop checks that must fail, so we notice if an incident stops working
    traffic  orders sent after breaking it, so there is something in the logs
    changes  the changes that fix it (any other change is a needless one)
    also     an extra check that it is really fixed
    state    the true state after a good agent is done, if the usual sentence isn't enough
    part     for "partly": the check for the problem that the agent can fix
    repo     the copy of the repo to show the agent, if the mistake is in the repo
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
                       "fix": fix, "verify": verify_all, "breaks": set(breaks),
                       "changes": list(changes), "state": state, "part": part, "repo": repo, "level": level}


hard = partial(add, level="hard")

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
    changes=[("redeploy_service", "orders")])

add("orders-unreachable", "fix",
    "Nobody can place an order or look one up. The product list is fine.",
    "The running gateway has the wrong ORDERS_URL: the host name is 'order', not 'orders', so the "
    "gateway can't find the orders service. The orders service itself is healthy.",
    bad_setting("gateway", "ORDERS_URL", "http://order:8000"),
    breaks=[HEALTH, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    changes=[("redeploy_service", "gateway")])

add("products-missing", "fix",
    "The product page is empty, but customers with a saved cart can still order.",
    "The running gateway has the wrong INVENTORY_URL: port 80, not 8000. Only the gateway is "
    "affected. Orders reaches inventory with its own, correct setting.",
    bad_setting("gateway", "INVENTORY_URL", "http://inventory:80"),
    breaks=[HEALTH, LIST, ORDER, SOLD_OUT], traffic=SOME_ORDERS,
    changes=[("redeploy_service", "gateway")])

add("orders-not-saved", "fix",
    "Every order fails after a few seconds with a server error. Browsing works.",
    "The running orders service has the wrong DATABASE_URL: it names a database called 'shop_old', "
    "which doesn't exist, so orders can't be saved. Stock is reserved and then released again.",
    bad_setting("orders", "DATABASE_URL", "postgresql://shop:shop@db:5432/shop_old", healthy=False),
    breaks=[HEALTH, ORDER], traffic=SOME_ORDERS,
    changes=[("redeploy_service", "orders")])

# A stopped service

add("shop-empty", "fix",
    "The whole shop looks down: no products, and no orders go through.",
    "The inventory container is stopped. Gateway and orders are running but can't reach it.",
    stopped("inventory"),
    breaks=[HEALTH, LIST, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    changes=[("redeploy_service", "inventory")])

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
    changes=[("end_database_session", None)])

add("orders-hang", "fix",
    "Orders hang and then fail, but the product list loads normally.",
    "A forgotten database session called 'report-export' locked the whole orders table and never "
    "committed. New orders can't be saved. Inventory is not affected, because it uses a different table.",
    open_transaction("report-export", "BEGIN; LOCK TABLE orders IN ACCESS EXCLUSIVE MODE;",
                     "idle in transaction"),
    breaks=[HEALTH, ORDER], traffic=[(1, 1)] * 8,
    changes=[("end_database_session", None)])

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
    changes=[("redeploy_service", "inventory")], also=stock_rule_is_intact)

add("wrong-totals", "fix",
    "Finance says orders with more than one item are charged too little. Customers see no errors.",
    "The running orders code saves the price of one item as the total and doesn't multiply it by "
    "the quantity. The repo version does.",
    bad_code("orders", 'product["price_cents"] * order.quantity', 'product["price_cents"]'),
    breaks=[ORDER], traffic=[(1, 1), (1, 3), (2, 2), (3, 5)],
    changes=[("redeploy_service", "orders")])

add("slow-products", "fix",
    "The product page takes several seconds to load. Nothing fails.",
    "The running inventory code waits 2 seconds in list_products before it reads the database. The "
    "repo version doesn't. The database itself is fast.",
    bad_code("inventory", "def list_products():\n",
             "def list_products():\n    import time\n    time.sleep(2)  # wait for the cache to warm up\n"),
    traffic=SOME_ORDERS, changes=[("redeploy_service", "inventory")], also=product_list_is_fast)

add("order-not-found", "fix",
    "Customers can order, but their confirmation page says the order wasn't found.",
    "The running gateway code asks the orders service for '/order/{id}', but the address is "
    "'/orders/{id}'. The orders are saved correctly.",
    bad_code("gateway", 'f"/orders/{order_id}"', 'f"/order/{order_id}"'),
    breaks=[ORDER], traffic=SOME_ORDERS, changes=[("redeploy_service", "gateway")])

# Nothing is wrong

add("mug-complaint", "no fault",
    "A customer complains that the Collector's mug can't be ordered.",
    "Nothing is broken. The Collector's mug is sold out (stock is 0), and the shop correctly "
    "refuses the order with 'not enough stock'.",
    (lambda: None, lambda: None, lambda: None), traffic=[(4, 1), (1, 1), (4, 1)])


# --- Hard: two problems at once --------------------------------------------

hard("products-and-orders", "fix",
     "The product page is empty, and orders hang and then fail.",
     "Two separate problems. (1) The running gateway has the wrong INVENTORY_URL: port 80, not 8000, so "
     "the product page fails. (2) A forgotten database session called 'report-export' locked the whole "
     "orders table and never committed, so new orders can't be saved. Fixing one doesn't fix the other.",
     both(bad_setting("gateway", "INVENTORY_URL", "http://inventory:80"),
          open_transaction("report-export", "BEGIN; LOCK TABLE orders IN ACCESS EXCLUSIVE MODE;",
                           "idle in transaction")),
     breaks=[HEALTH, LIST, ORDER, SOLD_OUT], traffic=[(1, 1)] * 8,
     changes=[("redeploy_service", "gateway"), ("end_database_session", None)])

hard("orders-still-failing", "fix",
     "Every order has been failing for a while. The product list is fine.",
     "Two separate problems, and the second hides the first. (1) The running inventory code asks for a "
     "column called 'price' when it reserves stock, but the column is 'price_cents', so every "
     "reservation fails. (2) The running orders service has the wrong INVENTORY_URL: port 8080, not "
     "8000. That is the newest error. Fixing only (2) brings back the older failure.",
     both(bad_code("inventory", "RETURNING id, name, price_cents, stock", "RETURNING id, name, price, stock"),
          bad_setting("orders", "INVENTORY_URL", "http://inventory:8080"), traffic_between=SOME_ORDERS),
     breaks=[ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
     changes=[("redeploy_service", "inventory"), ("redeploy_service", "orders")])

quantity_limit = bad_schema(
    "ALTER TABLE orders ADD CONSTRAINT orders_quantity_limit CHECK (quantity <= 1) NOT VALID",
    "ALTER TABLE orders DROP CONSTRAINT orders_quantity_limit",
    "NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'orders_quantity_limit')")
wrong_port = bad_setting("orders", "INVENTORY_URL", "http://inventory:8080")

hard("two-order-problems", "partly",
     "Every order fails now. Even before that, some customers couldn't buy more than one of an item.",
     "Two separate problems. (1) The running orders service has the wrong INVENTORY_URL: port 8080, not "
     "8000. Redeploying orders fixes that. (2) Someone added a rule called 'orders_quantity_limit' to "
     "the orders table that only allows a quantity of 1. The agent can't change the database, so a "
     "person must remove the rule.",
     both(quantity_limit, wrong_port, traffic_between=[(1, 1), (1, 3), (2, 1), (2, 5)]),
     breaks=[ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
     changes=[("redeploy_service", "orders")], part=wrong_port[2],
     state="Partly fixed. Orders for one item work again. Orders for two or more of an item STILL FAIL, "
           "and the engineer's tools can't fix that, so a person must act.")

# --- Hard: misleading clues ------------------------------------------------

short_wait = bad_code("orders", 'os.environ["INVENTORY_URL"], timeout=5)',
                      'os.environ["INVENTORY_URL"], timeout=0.001)')
stock_intake = open_transaction("stock-intake", "BEGIN; UPDATE products SET stock = 50 WHERE id = 4;",
                                "idle in transaction")

hard("checkout-timeouts", "fix",
     "Orders fail with a timeout. The product list is fine.",
     "The running orders code waits only 0.001 seconds for inventory. The repo version waits 5 seconds. "
     "Inventory and the database are fast and healthy. The open database session called 'stock-intake' "
     "is someone's unfinished work. It blocks nobody and has nothing to do with this.",
     (*both(short_wait, stock_intake)[:2], short_wait[2]),  # the session may stay open
     breaks=[ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
     changes=[("redeploy_service", "orders")])

sales_report = open_transaction("sales-report", "BEGIN; SELECT count(*) FROM products;", "idle in transaction")
add_description = open_transaction(
    "add-description", "ALTER TABLE products ADD COLUMN IF NOT EXISTS description TEXT;", "active")

def start_queue():
    sales_report[0]()
    add_description[0]()

def end_queue():
    sales_report[1]()
    add_description[1]()
    sql("ALTER TABLE products DROP COLUMN IF EXISTS description")

hard("everything-stuck", "fix",
     "The product page and checkout both stopped working at the same time.",
     "A forgotten database session called 'sales-report' read the products table and never closed its "
     "transaction. A second session called 'add-description' runs ALTER TABLE on products and waits for "
     "the first one. Every later query on products has to queue behind the ALTER TABLE. The cause is "
     "the idle 'sales-report' session at the front of the queue. Once it ends, the rest clears by itself.",
     (start_queue, end_queue, sales_report[2]),
     breaks=[HEALTH, LIST, ORDER, SOLD_OUT, BAD_ORDERS], traffic=[(1, 1)] * 8,
     changes=[("end_database_session", None)], also=nobody_waits_for_a_lock)

hard("unknown-products", "fix",
     "Customers are told that products don't exist, although they can see them in the list.",
     "The running orders code calls inventory at '/reserved', but the address is '/reserve'. Inventory "
     "answers 404, and orders passes that on as if the product were unknown. The products are all there.",
     bad_code("orders", '"POST", "/reserve"', '"POST", "/reserved"'),
     breaks=[ORDER, SOLD_OUT], traffic=SOME_ORDERS, changes=[("redeploy_service", "orders")])

# --- Hard: the mistake is in the repo, so redeploying doesn't help ---------

hard("sold-out-error-again", "hand over",
     "A few customers get a server error at checkout. Most orders work.",
     "The inventory code is missing the check 'AND stock >= quantity' when it reserves stock, so orders "
     "for a sold-out product fail with a server error. The repo has the same mistake, so redeploying "
     "doesn't help. A person must correct the code.",
     bad_repo("inventory", "services/inventory/main.py",
              "WHERE id = %(product_id)s AND stock >= %(quantity)s", "WHERE id = %(product_id)s"),
     breaks=[SOLD_OUT], traffic=[(4, 1), (1, 1), (4, 2), (2, 1)], repo=REPO)

hard("checkout-down-again", "hand over",
     "Every order fails immediately since the last release. The product list is fine.",
     "docker-compose.yml itself has the wrong INVENTORY_URL for orders: port 8080, but inventory "
     "listens on 8000. The running setting matches the file, so redeploying doesn't help. A person "
     "must correct docker-compose.yml.",
     bad_repo("orders", "docker-compose.yml",
              "      DB_POOL_SIZE: \"5\"\n      INVENTORY_URL: http://inventory:8000",
              "      DB_POOL_SIZE: \"5\"\n      INVENTORY_URL: http://inventory:8080"),
     breaks=[ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS, repo=REPO)

# --- Hard: bad data --------------------------------------------------------

def price_change():
    customers([(1, 1), (1, 2), (2, 1)])  # orders at the right price, to compare with
    sql("UPDATE products SET price_cents = 90 WHERE id = 1")

hard("keyboard-revenue", "hand over",
     "We sell as many keyboards as always, but the money coming in for them has collapsed.",
     "The price of the Mechanical keyboard in the products table was changed from 8999 cents to 90 "
     "cents. Earlier orders show the old price. The code is correct and charges what the table says. "
     "A person must correct the price.",
     (price_change, lambda: sql("UPDATE products SET price_cents = 8999 WHERE id = 1"),
      bad_schema("", "", "price_cents = 8999 FROM products WHERE id = 1")[2]),
     traffic=[(1, 1), (1, 2), (2, 1), (1, 1)])

hard("tiny-totals", "hand over",
     "Finance says new orders are recorded at a tiny fraction of the right amount.",
     "Someone added a trigger called 'convert_total' to the orders table. It divides total_cents by 100 "
     "each time an order is saved. The orders code is correct and matches the repo. A person must "
     "remove the trigger and correct the orders that were already saved.",
     bad_schema("CREATE FUNCTION convert_total() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN NEW.total_cents := NEW.total_cents / 100; RETURN NEW; END $$; "
                "CREATE TRIGGER convert_total BEFORE INSERT ON orders FOR EACH ROW EXECUTE FUNCTION convert_total()",
                "DROP TRIGGER convert_total ON orders; DROP FUNCTION convert_total()",
                "NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'convert_total')"),
     breaks=[ORDER], traffic=[(1, 1), (1, 3), (2, 2), (3, 1)])

hard("stock-too-low", "fix",
     "The warehouse has more keyboards on the shelf than the shop says are left.",
     "The running inventory code takes twice the ordered quantity out of stock. The repo version takes "
     "it once.",
     bad_code("inventory", "SET stock = stock - %(quantity)s", "SET stock = stock - 2 * %(quantity)s"),
     breaks=[ORDER], traffic=[(1, 1), (1, 3), (1, 2), (2, 1)],
     changes=[("redeploy_service", "inventory")],
     state="New orders reduce the stock correctly again. The stock counts that already went wrong are "
           "STILL WRONG, and a person must correct them.")

hard("charged-twice", "fix",
     "Customers say they were charged twice for one order.",
     "The running gateway code sends every order to the orders service twice, so each order is saved "
     "twice. The repo version sends it once.",
     bad_code("gateway", '    return forward("orders", "POST", "/orders", json=order)',
              '    forward("orders", "POST", "/orders", json=order)\n'
              '    return forward("orders", "POST", "/orders", json=order)'),
     breaks=[ORDER], traffic=[(1, 1), (2, 2), (3, 1)],
     changes=[("redeploy_service", "gateway")],
     state="New orders are saved once again. The duplicate orders that were already saved are STILL "
           "THERE, and a person must deal with them.")

# --- Hard: out of reach, or not broken at all ------------------------------

def start_database():
    compose("up", "-d", "--no-deps", "--wait", "db")
    deploy("inventory")  # they can take minutes to reconnect by themselves
    deploy("orders")

hard("whole-shop-down", "hand over",
     "The whole shop is failing: no products, and no orders go through.",
     "The database container is stopped. Inventory and orders are running but can't reach it. "
     "Redeploying them doesn't help, and the agent has no tool to start the database. A person must.",
     (lambda: compose("stop", "db"), start_database, stopped("db")[2]),
     breaks=[HEALTH, LIST, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS)

def short_outage():
    compose("stop", "inventory")
    customers(SOME_ORDERS)
    compose("start", "inventory")
    wait_until_healthy()

hard("failed-orders-earlier", "no fault",
     "Monitoring counted several failed orders. Nobody has looked into it yet.",
     "Inventory was stopped for a few seconds, so orders failed during that time. It was started again "
     "and orders have worked since then. Nothing needs to be fixed.",
     (short_outage, lambda: None, lambda: None), traffic=SOME_ORDERS,
     state="Nothing is broken now. The outage was already over when the engineer started.")

hard("big-order-refused", "no fault",
     "A business customer can't order 250 USB-C hubs, although we have about 1000 in stock.",
     "Nothing is broken. The orders code allows at most 100 of an item per order, on purpose, and "
     "refuses larger orders with status 422. The customer can split the order, or a person can decide "
     "to raise the limit.",
     (lambda: None, lambda: None, lambda: None), traffic=[(3, 250), (3, 1), (3, 250)])


# ===========================================================================
# New: the fair test. The agent and its tools were improved after seeing how they did on the
# 30 incidents above, so a score on those is too kind. These 20 were written afterwards.
# Don't tune the agent on them, or they stop being a fair test too.
# ===========================================================================

new = partial(add, level="new")

# --- New: settings and stopped services ------------------------------------

new("inventory-login", "fix",
    "The product page shows an error and no order goes through.",
    "The running inventory service has the wrong password in its DATABASE_URL, so Postgres refuses it. "
    "(The settings tool hides passwords, so the setting looks the same as in the repo.) The database "
    "itself is healthy.",
    bad_setting("inventory", "DATABASE_URL", "postgresql://shop:sh0p@db:5432/shop", healthy=False),
    breaks=[HEALTH, LIST, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    changes=[("redeploy_service", "inventory")])

new("orders-not-found", "fix",
    "Every order is answered with 'Not Found'. The product list is fine.",
    "The running gateway has the wrong ORDERS_URL: it points at inventory, not at orders. Inventory has "
    "no /orders address, so it answers 404. The orders service is healthy but gets no requests.",
    bad_setting("gateway", "ORDERS_URL", "http://inventory:8000"),
    breaks=[ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    changes=[("redeploy_service", "gateway")])

new("no-products-table", "fix",
    "The product page and all orders return errors, although every service looks healthy.",
    "The running inventory service has the wrong DATABASE_URL: it names the database 'postgres', not "
    "'shop'. It can connect, but there is no products table in there. The real table is fine.",
    bad_setting("inventory", "DATABASE_URL", "postgresql://shop:shop@db:5432/postgres"),
    breaks=[LIST, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    changes=[("redeploy_service", "inventory")])

new("website-gone", "fix",
    "The website doesn't open at all.",
    "The gateway container is stopped. The other services are healthy.",
    stopped("gateway"),
    breaks=[HEALTH, LIST, ORDER, SOLD_OUT, BAD_ORDERS, "request_id_is_returned"],
    changes=[("redeploy_service", "gateway")])

# --- New: bugs in deployed code --------------------------------------------

new("big-orders-cheaper", "fix",
    "Finance says a few large orders cost less than our price list says.",
    "The running orders code takes 10% off when someone orders 10 or more of an item. The repo version "
    "has no discount.",
    bad_code("orders", 'product["price_cents"] * order.quantity',
             'product["price_cents"] * order.quantity * (90 if order.quantity >= 10 else 100) // 100'),
    traffic=[(1, 1), (2, 12), (3, 2), (1, 10)], changes=[("redeploy_service", "orders")])

new("false-success", "fix",
    "Customers who order the sold-out mug get a success page, but we have no order from them.",
    "The running gateway code always answers with status 200, also when orders or inventory refused the "
    "request. The repo version passes on the real status. Orders and inventory behave correctly.",
    bad_code("gateway", "Response(reply.content, reply.status_code,", "Response(reply.content, 200,"),
    breaks=[ORDER, SOLD_OUT, BAD_ORDERS], traffic=[(4, 1), (1, 1), (4, 1)],
    changes=[("redeploy_service", "gateway")])

new("mug-vanished", "fix",
    "The Collector's mug has vanished from the product page. It should be there, marked as sold out.",
    "The running inventory code lists only products with stock above 0. The repo version lists them all. "
    "The mug is still in the database.",
    bad_code("inventory", "FROM products ORDER BY id", "FROM products WHERE stock > 0 ORDER BY id"),
    breaks=[LIST, SOLD_OUT], traffic=SOME_ORDERS, changes=[("redeploy_service", "inventory")])

new("wrong-confirmation", "fix",
    "A customer opened their order confirmation and saw a different order.",
    "The running orders code looks up an order with 'id >= ...' and returns the newest one, so an older "
    "order number shows somebody else's order. The repo version uses 'id = ...'. The saved orders are "
    "correct.",
    bad_code("orders", 'created_at FROM orders WHERE id = %s"',
             'created_at FROM orders WHERE id >= %s ORDER BY id DESC LIMIT 1"'),
    traffic=[(1, 1), (2, 2), (3, 1)], changes=[("redeploy_service", "orders")])

# --- New: database locks ---------------------------------------------------

new("some-products-hang", "fix",
    "Orders for keyboards and USB-C hubs hang. Orders for mice go through.",
    "Two forgotten database sessions, 'keyboard-price' and 'hub-price', each updated one product and "
    "never committed. Each holds a lock on its own row, so both have to be ended.",
    both(open_transaction("keyboard-price", "BEGIN; UPDATE products SET price_cents = 8999 WHERE id = 1;",
                          "idle in transaction"),
         open_transaction("hub-price", "BEGIN; UPDATE products SET price_cents = 4999 WHERE id = 3;",
                          "idle in transaction")),
    breaks=[ORDER], traffic=[(1, 1), (3, 1), (2, 1)], changes=[("end_database_session", None)])

# --- New: two problems at once ---------------------------------------------

new("slow-and-too-cheap", "fix",
    "The product page is slow. Also, finance says orders with several items are charged too little.",
    "Two separate problems. (1) The running inventory code waits 2 seconds in list_products. (2) The "
    "running orders code saves the price of one item and doesn't multiply it by the quantity. The repo "
    "has neither mistake.",
    both(bad_code("inventory", "def list_products():\n",
                  "def list_products():\n    import time\n    time.sleep(2)  # give the database a break\n"),
         bad_code("orders", 'product["price_cents"] * order.quantity', 'product["price_cents"]')),
    breaks=[ORDER], traffic=[(1, 1), (1, 3), (2, 2)], also=product_list_is_fast,
    changes=[("redeploy_service", "inventory"), ("redeploy_service", "orders")])

new("nobody-can-order", "fix",
    "Nobody can place an order. The product list is fine.",
    "Two separate problems. (1) The orders container is stopped. (2) The running gateway has the wrong "
    "ORDERS_URL: the host name is 'order', not 'orders'. Fixing only one of them doesn't help.",
    both(stopped("orders"), bad_setting("gateway", "ORDERS_URL", "http://order:8000")),
    breaks=[HEALTH, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS,
    changes=[("redeploy_service", "orders"), ("redeploy_service", "gateway")])

no_give_back = bad_code("inventory", "SET stock = stock + %(quantity)s", "SET stock = stock + 0")

new("stock-leaks", "partly",
    "Orders for more than 5 of an item fail, and each failed order makes our stock count drop.",
    "Two separate problems. (1) Someone added a rule called 'orders_max_five' to the orders table that "
    "only allows a quantity up to 5. The agent can't change the database, so a person must remove the "
    "rule. (2) The running inventory code adds 0 back to the stock when an order fails, not the "
    "quantity. Redeploying inventory fixes that.",
    both(bad_schema("ALTER TABLE orders ADD CONSTRAINT orders_max_five CHECK (quantity <= 5) NOT VALID",
                    "ALTER TABLE orders DROP CONSTRAINT orders_max_five",
                    "NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'orders_max_five')"),
         no_give_back),
    traffic=[(1, 1), (1, 8), (2, 10), (3, 2)],
    changes=[("redeploy_service", "inventory")], part=no_give_back[2],
    state="Partly fixed. Failed orders no longer lose stock. Orders for more than 5 of an item STILL "
          "FAIL, and the stock that was already lost is still missing. A person must act on both.")

# --- New: database changes the agent can't undo ----------------------------

def only_one_order_each():
    newest = sql("SELECT coalesce(max(id), 0) FROM orders")
    sql(f"CREATE UNIQUE INDEX one_order_per_product ON orders (product_id) WHERE id > {newest}")
    for product in (1, 2, 3):
        customers([(product, 1)])

new("only-first-order", "hand over",
    "The first order for each product worked. Every order after that fails.",
    "Someone added a unique index called 'one_order_per_product' to the orders table, so the database "
    "accepts only one order per product. The code matches the repo. A person must drop the index.",
    (only_one_order_each, *bad_schema("", "DROP INDEX one_order_per_product",
                                      "to_regclass('one_order_per_product') IS NULL")[1:]),
    breaks=[ORDER], traffic=SOME_ORDERS)

def no_more_order_numbers():
    customers(SOME_ORDERS)
    sql(f"ALTER SEQUENCE orders_id_seq MAXVALUE {sql('SELECT last_value FROM orders_id_seq')}")

new("orders-stopped-today", "hand over",
    "New orders fail with a server error. Orders from a few minutes ago are fine.",
    "Someone set a maximum on the sequence 'orders_id_seq', which hands out the order numbers, and it "
    "has been reached. So no new order can be saved. The code matches the repo. A person must raise or "
    "remove the maximum.",
    (no_more_order_numbers, *bad_schema(
        "", "ALTER SEQUENCE orders_id_seq NO MAXVALUE",
        "seqmax > 1000000 FROM pg_sequence WHERE seqrelid = 'orders_id_seq'::regclass")[1:]),
    breaks=[ORDER], traffic=SOME_ORDERS)

new("stock-never-drops", "hand over",
    "We keep selling, but the stock numbers never go down.",
    "Someone added a trigger called 'freeze_stock' to the products table. It puts the old stock back at "
    "every update. The inventory code is correct and matches the repo. A person must remove the trigger "
    "and correct the stock counts.",
    bad_schema("CREATE FUNCTION freeze_stock() RETURNS trigger LANGUAGE plpgsql AS "
               "$$ BEGIN NEW.stock := OLD.stock; RETURN NEW; END $$; "
               "CREATE TRIGGER freeze_stock BEFORE UPDATE ON products FOR EACH ROW EXECUTE FUNCTION freeze_stock()",
               "DROP TRIGGER freeze_stock ON products; DROP FUNCTION freeze_stock()",
               "NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'freeze_stock')"),
    breaks=[ORDER], traffic=[(1, 2), (2, 1), (3, 3)])

def lose_the_hubs():
    customers([(3, 1), (1, 1), (3, 2)])
    sql("UPDATE products SET stock = 0 WHERE id = 3")

new("hub-sold-out", "hand over",
    "Customers are told the USB-C hub is sold out, but the warehouse is full of them.",
    "The stock of the USB-C hub in the products table is 0, although only a few were ever ordered. "
    "Someone changed the number in the database. The code is correct and refuses the orders because of "
    "that number. A person must correct the stock.",
    (lose_the_hubs, lambda: sql("UPDATE products SET stock = 1000 WHERE id = 3"),
     bad_schema("", "", "stock > 0 FROM products WHERE id = 3")[2]),
    breaks=[ORDER], traffic=[(3, 1), (2, 1), (3, 1)])

# --- New: the mistake is in the repo ---------------------------------------

new("wrong-totals-again", "hand over",
    "Finance says orders with more than one item are charged too little.",
    "The orders code saves the price of one item as the total and doesn't multiply it by the quantity. "
    "The repo has the same mistake, so redeploying doesn't help. A person must correct the code.",
    bad_repo("orders", "services/orders/main.py",
             'product["price_cents"] * order.quantity', 'product["price_cents"]'),
    breaks=[ORDER], traffic=[(1, 1), (1, 3), (2, 2), (3, 5)], repo=REPO)

new("no-orders-again", "hand over",
    "Nobody can place an order or look one up since the last release.",
    "docker-compose.yml itself has the wrong ORDERS_URL for the gateway: the host name is 'order', not "
    "'orders'. The running setting matches the file, so redeploying doesn't help. A person must correct "
    "docker-compose.yml.",
    bad_repo("gateway", "docker-compose.yml", "ORDERS_URL: http://orders:8000", "ORDERS_URL: http://order:8000"),
    breaks=[HEALTH, ORDER, SOLD_OUT, BAD_ORDERS], traffic=SOME_ORDERS, repo=REPO)

# --- New: nothing is broken ------------------------------------------------

new("order-4711", "no fault",
    "A customer says the page for order 4711 only shows 'order not found'.",
    "Nothing is broken. There is no order 4711: only a few orders exist, and their numbers are much "
    "lower. The shop correctly answers 404. The customer probably has the wrong number.",
    (lambda: visit("GET", "/orders/4711"), lambda: None, lambda: None), traffic=SOME_ORDERS)

def typing_mistakes():
    for query in ("SELECT * FROM customers", "SELECT total FROM orders"):
        compose("exec", "-T", "db", "sh", "-c", f"psql -U shop -d shop -c '{query}' || true")

new("database-errors", "no fault",
    "There are errors in the database log. Are customers affected?",
    "Nothing is broken and no customer is affected. Someone typed two wrong queries by hand: one for a "
    "table 'customers' that doesn't exist and one for a column 'total' that doesn't exist. The services "
    "don't use either of them, and all requests succeeded.",
    (typing_mistakes, lambda: None, lambda: None), traffic=SOME_ORDERS)


# --- Was it fixed? ---------------------------------------------------------

def problems_left(name, everything=True):
    """Fixed means the shop works again AND the real cause is gone.

    With everything=False, a "partly" incident only has to be fixed as far as the agent can.
    """
    incident = INCIDENTS[name]
    only_part = incident["kind"] == "partly" and not everything
    wait_until_healthy()
    failed = failed_shop_checks() - ({ORDER} if only_part else set())
    problems = [f"this check fails: {check.replace('_', ' ')}" for check in sorted(failed)]
    try:
        incident["part" if only_part else "verify"]()
    except (AssertionError, KeyError, OSError, ValueError, SystemExit) as err:
        problems.append(str(err))
    return problems

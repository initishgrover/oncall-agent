#!/usr/bin/env python3
"""Checks that the running shop works. Needs only Python 3, nothing to install.

    python3 scripts/check_shop.py

Exits with 0 if everything passed and 1 if anything failed. We'll reuse it later to
decide whether the agent really fixed an incident.
"""

import json
import os
import sys
import urllib.error
import urllib.request

SHOP = os.environ.get("SHOP_URL", "http://localhost:8000")
MUG = "Collector's mug"


def request(method, path, body=None, headers=None):
    """Return (status, parsed JSON, response headers)."""
    req = urllib.request.Request(
        SHOP + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return res.status, json.load(res), res.headers
    except urllib.error.HTTPError as err:
        text = err.read()
        try:
            return err.code, json.loads(text), err.headers
        except ValueError:
            return err.code, {"raw": text.decode(errors="replace")}, err.headers


def products():
    status, items, _ = request("GET", "/products")
    assert status == 200, f"GET /products returned {status}: {items}"
    return {p["name"]: p for p in items}


def every_service_is_healthy():
    _, body, _ = request("GET", "/status")
    assert set(body.values()) == {"ok"}, body


def products_are_listed():
    assert len(products()) == 4


def order_works_and_reduces_stock():
    before = products()["USB-C hub"]
    status, order, _ = request("POST", "/orders", {"product_id": before["id"], "quantity": 2})
    assert status == 201, f"{status}: {order}"
    assert order["total_cents"] == before["price_cents"] * 2, order
    status, saved, _ = request("GET", f"/orders/{order['id']}")
    assert status == 200 and saved == order, f"{status}: {saved}"
    after = products()["USB-C hub"]
    assert after["stock"] == before["stock"] - 2, f"{before['stock']} -> {after['stock']}"


def sold_out_product_is_refused():
    mug = products()[MUG]
    status, body, _ = request("POST", "/orders", {"product_id": mug["id"], "quantity": 1})
    assert status == 409, f"{status}: {body}"
    assert products()[MUG]["stock"] == 0


def bad_orders_are_refused():
    for body, expected in [
        ({"product_id": 9999, "quantity": 1}, 404),
        ({"product_id": 1, "quantity": 0}, 422),
        ({"quantity": 1}, 422),
    ]:
        status, reply, _ = request("POST", "/orders", body)
        assert status == expected, f"{body} gave {status}, expected {expected}: {reply}"


def request_id_is_returned():
    _, _, headers = request("GET", "/products", headers={"X-Request-ID": "check-123"})
    assert headers["X-Request-ID"] == "check-123", headers["X-Request-ID"]


CHECKS = [
    every_service_is_healthy,
    products_are_listed,
    order_works_and_reduces_stock,
    sold_out_product_is_refused,
    bad_orders_are_refused,
    request_id_is_returned,
]


def main():
    failed = 0
    for check in CHECKS:
        name = check.__name__.replace("_", " ")
        try:
            check()
            print(f"PASS  {name}")
        except (AssertionError, KeyError, OSError, ValueError) as err:
            failed += 1
            print(f"FAIL  {name}\n      {type(err).__name__}: {err}")
    print(f"\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""Orders service: reserves stock through inventory, then saves the order."""

import os
from contextlib import asynccontextmanager

import httpx
from common import call, create_app, log
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

pool = ConnectionPool(
    os.environ["DATABASE_URL"],
    min_size=1,
    max_size=int(os.environ.get("DB_POOL_SIZE", "5")),
    timeout=3,
    kwargs={"row_factory": dict_row},
    open=False,
)
inventory = httpx.Client(base_url=os.environ["INVENTORY_URL"], timeout=5)


@asynccontextmanager
async def lifespan(app):
    pool.open()
    yield
    pool.close()
    inventory.close()


app = create_app(lifespan)


class NewOrder(BaseModel):
    product_id: int
    quantity: int = Field(ge=1, le=100)


@app.get("/health")
def health():
    with pool.connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


@app.post("/orders", status_code=201)
def create_order(order: NewOrder):
    # 1. Reserve the stock.
    reply = call(inventory, "inventory", "POST", "/reserve", json=order.model_dump())
    if reply.status_code in (404, 409):  # unknown product, or not enough stock
        raise HTTPException(reply.status_code, reply.json()["detail"])
    if reply.status_code != 200:
        raise HTTPException(502, "inventory returned an error")
    product = reply.json()

    # 2. Save the order. If that fails, put the stock back so it isn't lost.
    try:
        with pool.connection() as conn:
            row = conn.execute(
                """INSERT INTO orders (product_id, quantity, total_cents)
                   VALUES (%s, %s, %s)
                   RETURNING id, product_id, quantity, total_cents, created_at""",
                (order.product_id, order.quantity, product["price_cents"] * order.quantity),
            ).fetchone()
    except Exception:
        log.exception("could not save order, releasing stock")
        call(inventory, "inventory", "POST", "/release", json=order.model_dump())
        raise HTTPException(500, "could not save order")

    log.info("order created", extra={"fields": {
        "order_id": row["id"], "total_cents": row["total_cents"],
    }})
    return row


@app.get("/orders/{order_id}")
def get_order(order_id: int):
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT id, product_id, quantity, total_cents, created_at FROM orders WHERE id = %s",
            (order_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "order not found")
    return row

"""Inventory service: owns the products table and how much stock is left."""

import os
from contextlib import asynccontextmanager

from common import create_app, log
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

pool = ConnectionPool(
    os.environ["DATABASE_URL"],
    min_size=1,
    max_size=int(os.environ.get("DB_POOL_SIZE", "5")),
    timeout=3,  # give up after 3 seconds if every connection is busy
    kwargs={"row_factory": dict_row},
    open=False,
)


@asynccontextmanager
async def lifespan(app):
    pool.open()
    yield
    pool.close()


app = create_app(lifespan)


class StockChange(BaseModel):
    product_id: int
    quantity: int = Field(ge=1, le=100)


@app.get("/health")
def health():
    with pool.connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/products")
def list_products():
    with pool.connection() as conn:
        return conn.execute(
            "SELECT id, name, price_cents, stock FROM products ORDER BY id"
        ).fetchall()


@app.post("/reserve")
def reserve(change: StockChange):
    """Take stock for an order, but only if there is enough."""
    with pool.connection() as conn:
        # Checking and subtracting in ONE statement matters. With a separate SELECT,
        # two customers could both see "1 left" and both buy it.
        row = conn.execute(
            """UPDATE products SET stock = stock - %(quantity)s
               WHERE id = %(product_id)s AND stock >= %(quantity)s
               RETURNING id, name, price_cents, stock""",
            change.model_dump(),
        ).fetchone()
        if row:
            log.info("stock reserved", extra={"fields": {
                "product_id": row["id"], "quantity": change.quantity, "stock_left": row["stock"],
            }})
            return row
        exists = conn.execute(
            "SELECT 1 FROM products WHERE id = %s", (change.product_id,)
        ).fetchone()
    if not exists:
        raise HTTPException(404, "product not found")
    raise HTTPException(409, "not enough stock")


@app.post("/release")
def release(change: StockChange):
    """Put stock back when an order fails after reserving it."""
    with pool.connection() as conn:
        row = conn.execute(
            """UPDATE products SET stock = stock + %(quantity)s
               WHERE id = %(product_id)s RETURNING id, stock""",
            change.model_dump(),
        ).fetchone()
    if not row:
        raise HTTPException(404, "product not found")
    log.info("stock released", extra={"fields": {
        "product_id": row["id"], "quantity": change.quantity, "stock_left": row["stock"],
    }})
    return row

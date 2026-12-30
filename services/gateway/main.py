"""Gateway: the only service customers can reach. It passes requests to the others."""

import os
from contextlib import asynccontextmanager

import httpx
from common import call, create_app
from fastapi import HTTPException
from fastapi.responses import Response

# Slightly longer than the 5 seconds orders waits for inventory. That way orders
# gets to report the real cause before the gateway gives up on it.
clients = {
    "orders": httpx.Client(base_url=os.environ["ORDERS_URL"], timeout=8),
    "inventory": httpx.Client(base_url=os.environ["INVENTORY_URL"], timeout=8),
}


@asynccontextmanager
async def lifespan(app):
    yield
    for client in clients.values():
        client.close()


app = create_app(lifespan)


def forward(target: str, method: str, path: str, **kwargs) -> Response:
    reply = call(clients[target], target, method, path, **kwargs)
    return Response(reply.content, reply.status_code, media_type="application/json")


@app.get("/health")
def health():
    """Is the gateway itself running?"""
    return {"status": "ok"}


@app.get("/status")
def status():
    """Is the whole shop healthy? Asks every service."""
    result = {"gateway": "ok"}
    for name, client in clients.items():
        try:
            reply = call(client, name, "GET", "/health")
            result[name] = "ok" if reply.status_code == 200 else "unhealthy"
        except HTTPException:
            result[name] = "unreachable"
    return result


@app.get("/products")
def products():
    return forward("inventory", "GET", "/products")


@app.post("/orders")
def create_order(order: dict):
    # The orders service checks the contents, so the rules live in one place.
    return forward("orders", "POST", "/orders", json=order)


@app.get("/orders/{order_id}")
def get_order(order_id: int):
    return forward("orders", "GET", f"/orders/{order_id}")

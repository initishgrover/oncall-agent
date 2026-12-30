"""Code shared by every service: JSON logs, request IDs, metrics and app setup.

The agent we build later will read these logs and metrics to work out what broke,
so every service has to produce them in exactly the same format.
"""

import json
import logging
import os
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

SERVICE = os.environ.get("SERVICE_NAME", "unknown")

# Holds the ID of the request being handled right now. One customer action passes
# through several services, and the shared ID lets us find all of its log lines.
request_id: ContextVar[str] = ContextVar("request_id", default="-")

REQUESTS = Counter(
    "http_requests_total", "Requests handled", ["service", "method", "route", "status"]
)
LATENCY = Histogram(
    "http_request_duration_seconds", "Time to handle a request", ["service", "route"]
)

log = logging.getLogger(SERVICE)


class JsonFormatter(logging.Formatter):
    """Writes each log line as one JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        line = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": SERVICE,
            "request_id": request_id.get(),
            "message": record.getMessage(),
        }
        line.update(getattr(record, "fields", {}))
        if record.exc_info:
            line["traceback"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


def setup_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # Send uvicorn's own messages through our formatter as well.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # httpx logs every call at INFO, which repeats what our middleware records.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def create_app(lifespan=None) -> FastAPI:
    """Build a FastAPI app with logging, metrics and error handling included."""
    setup_logging()
    app = FastAPI(title=SERVICE, lifespan=lifespan)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        # Reuse the caller's request ID, or make one if this is the first service.
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request_id.set(rid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error")
            response = JSONResponse({"detail": "internal error"}, status_code=500)
        seconds = time.perf_counter() - start

        response.headers["X-Request-ID"] = rid
        # Use the route template ("/orders/{order_id}"), not the real path. Otherwise
        # every order ID would create its own metric.
        route = getattr(request.scope.get("route"), "path", "unmatched")
        if route not in ("/health", "/metrics"):
            REQUESTS.labels(SERVICE, request.method, route, response.status_code).inc()
            LATENCY.labels(SERVICE, route).observe(seconds)
            level = logging.ERROR if response.status_code >= 500 else logging.INFO
            log.log(level, "request handled", extra={"fields": {
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round(seconds * 1000, 1),
            }})
        return response

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


def call(client: httpx.Client, target: str, method: str, path: str, **kwargs) -> httpx.Response:
    """Call another service, passing the request ID along.

    If it can't be reached, log the reason and answer 503 (or 504 if it was too slow).
    """
    try:
        return client.request(method, path, headers={"X-Request-ID": request_id.get()}, **kwargs)
    except httpx.TimeoutException as exc:
        log.error("call timed out", extra={"fields": {"target": target, "error": repr(exc)}})
        raise HTTPException(504, f"{target} timed out")
    except httpx.RequestError as exc:
        log.error("call failed", extra={"fields": {"target": target, "error": repr(exc)}})
        raise HTTPException(503, f"{target} unavailable")

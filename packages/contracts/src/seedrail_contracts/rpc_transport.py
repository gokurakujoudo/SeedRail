"""Use authenticated loopback requests without proxy or redirect forwarding."""

import asyncio
import secrets
import sqlite3
from collections.abc import Awaitable, Callable
from uuid import uuid4

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .rpc_messages import ServiceAddress


class ProtocolError(Exception):
    """Report a rejected operation without serializing input values."""

    def __init__(self, code: str, status: int = 409) -> None:
        """Record a public failure code.

        :param code: Stable protocol error.
        :param status: HTTP response status.
        :returns: None.
        """
        self.code = code
        self.status = status
        super().__init__(code)


def verify_peer(request: Request, token: str) -> None:
    """Check a route-specific credential.

    :param request: Incoming local request.
    :param token: Configured peer token.
    :returns: None.
    :raises ProtocolError: The peer is not authorized.
    """
    if not secrets.compare_digest(
        request.headers.get("authorization", "").encode(), ("Bearer " + token).encode()
    ):
        raise ProtocolError("unauthorized", 401)


def make_server() -> FastAPI:
    """Create a service with sanitized error responses.

    :returns: A loopback application without an interactive schema.
    """
    app = FastAPI(openapi_url=None)

    @app.exception_handler(ProtocolError)
    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValueError)
    @app.exception_handler(RuntimeError)
    @app.exception_handler(OSError)
    @app.exception_handler(sqlite3.Error)
    async def report_error(request: Request, error: Exception) -> JSONResponse:
        """Expose request context without leaking a command or token.

        :param request: Rejected call.
        :param error: Local exception.
        :returns: Structured diagnostic.
        """
        if isinstance(error, ProtocolError):
            code, status = error.code, error.status
        elif isinstance(error, (RequestValidationError, ValueError)):
            code, status = "invalid_input", 422
        else:
            code, status = "unavailable", 503
        return JSONResponse(
            {
                "code": code,
                "detail": f"Cannot complete {request.url.path}. Check the service session, request and storage.",
                "retryable": status >= 500,
                "request_id": request.headers.get("x-request-id"),
            },
            status_code=status,
        )

    return app


async def send_message(
    client: httpx.AsyncClient, peer: ServiceAddress, path: str, body: BaseModel | None = None
) -> httpx.Response:
    """Send a single authenticated request to a configured loopback port.

    :param client: Host-owned client with bounded timeouts.
    :param peer: Fixed destination.
    :param path: Internal route with any validated query parameters.
    :param body: Payload for POST, or None for GET.
    :returns: Successful response.
    :raises httpx.HTTPError: Delivery or acknowledgement failed.
    """
    response = await client.request(
        "POST" if body else "GET",
        f"http://127.0.0.1:{peer.port}/v1/{path}",
        content=body.model_dump_json() if body else None,
        headers={
            "Authorization": "Bearer " + peer.token,
            "Content-Type": "application/json",
            "X-Request-ID": uuid4().hex,
        },
    )
    return response.raise_for_status()


async def serve_application(app: FastAPI, port: int, cycle: Callable[[], Awaitable[None]]) -> None:
    """Keep the service loop responsive while waiting for HTTP requests.

    :param app: Authenticated routes.
    :param port: Port reserved by configuration.
    :param cycle: One service iteration.
    :returns: None after graceful shutdown.
    :raises Exception: Startup or a local service operation failed.
    """
    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=port, access_log=False, log_config=None, lifespan="off"
        )
    )
    async with asyncio.TaskGroup() as group:
        task = group.create_task(server.serve())
        while not task.done():
            if server.started:
                await cycle()
            await asyncio.sleep(0.05)

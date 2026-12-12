"""In-process client for the MCP HTTP app. No sockets, no external services."""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from mcptenancy import fixture as fx
from mcptenancy.audit import MemoryAuditSink
from mcptenancy.data import TenantObjects
from mcptenancy.server import build_server
from tests.support import ISSUER_URL, RESOURCE, FakeVerifier

_ids = itertools.count(1)


@dataclass
class Reply:
    status: int
    is_error: bool | None = None
    text: str | None = None
    raw: str = ""


@dataclass
class Env:
    client: httpx.AsyncClient
    verifier: FakeVerifier
    store: Any
    audit: MemoryAuditSink

    async def read(self, token: str | None, tenant_id: str, object_id: str) -> Reply:
        headers = {"Accept": "application/json, text/event-stream"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        body = {
            "jsonrpc": "2.0",
            "id": next(_ids),
            "method": "tools/call",
            "params": {"name": "read_object", "arguments": {"tenant_id": tenant_id, "object_id": object_id}},
        }
        r = await self.client.post("/mcp", headers=headers, json=body)
        if r.status_code != 200:
            return Reply(r.status_code, raw=r.text)
        result = r.json()["result"]
        text = result["content"][0]["text"] if result.get("content") else None
        return Reply(200, result["isError"], text, r.text)


@asynccontextmanager
async def running(*, store=None, trusted_issuers=(fx.TRUSTED_ISSUER,)) -> AsyncIterator[Env]:
    verifier = FakeVerifier()
    store = store or fx.make_store()
    audit = MemoryAuditSink()
    server = build_server(
        token_verifier=verifier,
        store=store,
        objects=TenantObjects(fx.OBJECTS),
        audit=audit,
        trusted_issuers=trusted_issuers,
        issuer_url=ISSUER_URL,
        resource_url=RESOURCE,
    )
    app = server.streamable_http_app(stateless_http=True, json_response=True)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            yield Env(client, verifier, store, audit)

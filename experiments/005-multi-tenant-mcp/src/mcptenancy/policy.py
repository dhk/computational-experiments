"""Application-owned authorization: who may do what in which tenant.

Authentication (the SDK verifier) says who the caller is. This module decides
what that caller may do. The tenant named in a request is untrusted input until
``authorize`` has allowed it, and only an allowed decision can produce a
``TenantScope``, the capability the data layer requires.
"""

from __future__ import annotations

import time
from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol

from mcp.server.mcpserver.exceptions import ToolError

from mcptenancy.audit import AuditEvent, AuditSink


@dataclass(frozen=True, slots=True)
class Principal:
    """A caller, keyed by (issuer, subject). A subject is unique only per issuer."""

    issuer: str
    subject: str


class MembershipStore(Protocol):
    """Source of truth for membership. Read on every request, never cached here."""

    async def permissions(self, principal: Principal, tenant_id: str) -> frozenset[str]:
        """Permissions the principal holds in the tenant; empty if not a member."""
        ...


class TenantScope:
    """Proof that one principal was authorized for one operation in one tenant.

    Only ``authorize`` constructs it. Data access takes a scope, never a bare
    tenant id, so a handler cannot reach tenant data without a decision.
    """

    __slots__ = ("_tenant_id", "_principal", "_operation")

    def __init__(self, tenant_id: str, principal: Principal, operation: str, *, _token: object) -> None:
        if _token is not _MINT:
            raise TypeError("TenantScope can only be issued by authorize()")
        self._tenant_id = tenant_id
        self._principal = principal
        self._operation = operation

    @property
    def tenant_id(self) -> str:
        return self._tenant_id

    @property
    def principal(self) -> Principal:
        return self._principal

    @property
    def operation(self) -> str:
        return self._operation


_MINT = object()


class AccessDenied(ToolError):
    """The request is not authorized. The message is safe to return to the caller.

    A ToolError, so the SDK returns it as an anticipated tool failure (isError) rather
    than logging a crash.
    """

    def __init__(self) -> None:
        # One generic message for every denial reason, so a caller cannot probe
        # which tenants or objects exist. The reason goes to the audit event only.
        super().__init__("access denied")


async def authorize(
    *,
    principal: Principal | None,
    tenant_id: str | None,
    operation: str,
    trusted_issuers: Collection[str],
    store: MembershipStore,
    audit: AuditSink,
) -> TenantScope:
    """Allow or deny one operation, and record the decision. Fails closed.

    Any missing input, untrusted issuer, store error or missing permission is a
    denial. Exactly one audit event is emitted per call.
    """
    reason = "ok"
    scope: TenantScope | None = None
    try:
        if principal is None:
            reason = "unauthenticated"
        elif not tenant_id:
            reason = "no_tenant"
        elif principal.issuer not in trusted_issuers:
            reason = "untrusted_issuer"
        else:
            held = await store.permissions(principal, tenant_id)
            if operation in held:
                scope = TenantScope(tenant_id, principal, operation, _token=_MINT)
            else:
                reason = "not_permitted"
    except Exception:  # noqa: BLE001 - any failure to decide must deny
        reason = "store_error"
        scope = None
    audit.emit(
        AuditEvent(
            timestamp=time.time(),
            issuer=principal.issuer if principal else None,
            subject=principal.subject if principal else None,
            tenant_id=tenant_id,
            operation=operation,
            decision="allow" if scope else "deny",
            reason=reason,
        )
    )
    if scope is None:
        raise AccessDenied
    return scope

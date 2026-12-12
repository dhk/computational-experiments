"""In-memory membership store with grant and revoke, for the synthetic fixture."""

from __future__ import annotations

from mcptenancy.policy import Principal


class InMemoryMembershipStore:
    def __init__(self) -> None:
        self._grants: dict[tuple[Principal, str], frozenset[str]] = {}
        self.available = True  # flip to False to simulate an outage

    def grant(self, principal: Principal, tenant_id: str, permissions: set[str] | frozenset[str]) -> None:
        self._grants[(principal, tenant_id)] = frozenset(permissions)

    def revoke(self, principal: Principal, tenant_id: str) -> None:
        self._grants.pop((principal, tenant_id), None)

    async def permissions(self, principal: Principal, tenant_id: str) -> frozenset[str]:
        if not self.available:
            raise ConnectionError("membership store unavailable")
        return self._grants.get((principal, tenant_id), frozenset())

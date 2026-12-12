"""Tenant-scoped data access. The only way in is a ``TenantScope``."""

from __future__ import annotations

from collections.abc import Mapping

from mcptenancy.policy import AccessDenied, TenantScope

READ_OPERATION = "objects:read"


class ObjectNotFound(Exception):
    pass


class TenantObjects:
    """Read-only objects, partitioned by tenant. Local ids may repeat across tenants."""

    def __init__(self, objects: Mapping[str, Mapping[str, str]]) -> None:
        self._objects = {t: dict(o) for t, o in objects.items()}

    def read(self, scope: TenantScope, object_id: str) -> str:
        """Return an object from the scope's tenant only, if the scope authorizes reading."""
        if scope.operation != READ_OPERATION:
            raise AccessDenied
        try:
            return self._objects[scope.tenant_id][object_id]
        except KeyError:
            raise ObjectNotFound from None

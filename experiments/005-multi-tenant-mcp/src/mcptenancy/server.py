"""MCP server wiring: official SDK transport and bearer auth + application policy."""

from __future__ import annotations

import os
from collections.abc import Collection

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer

from mcptenancy.audit import AuditSink
from mcptenancy.data import READ_OPERATION, ObjectNotFound, TenantObjects
from mcptenancy.policy import AccessDenied, MembershipStore, Principal, authorize

ALLOW_TEST_VERIFIER_ENV = "MCPTENANCY_ALLOW_TEST_VERIFIER"


# Verifier classes approved for real deployments. Empty until the real JWT verifier
# lands (milestone 2); anything not listed is refused unless the test flag is set.
REGISTERED_VERIFIER_TYPES: set[type] = set()


def principal_from_token() -> Principal | None:
    """The authenticated principal for the current request, or None.

    Built only from the verified access token: (issuer claim, subject). Never from
    headers, tool arguments or session ids.
    """
    token = get_access_token()
    if token is None or not token.subject:
        return None
    issuer = (token.claims or {}).get("iss")
    if not isinstance(issuer, str) or not issuer:
        return None
    return Principal(issuer, token.subject)


def build_server(
    *,
    token_verifier: TokenVerifier,
    store: MembershipStore,
    objects: TenantObjects,
    audit: AuditSink,
    trusted_issuers: Collection[str],
    issuer_url: str,
    resource_url: str,
) -> MCPServer:
    """Build the server. Authorization runs on every tool call.

    The verifier must set ``AccessToken.resource`` from a checked audience; the SDK
    then rejects tokens issued for another resource (advisory GHSA-w4fh-qvv9-3v23).
    Any verifier whose type is not in ``REGISTERED_VERIFIER_TYPES`` is refused unless
    the environment explicitly allows it, which a deployment must never do.
    """
    if type(token_verifier) not in REGISTERED_VERIFIER_TYPES and os.environ.get(ALLOW_TEST_VERIFIER_ENV) != "1":
        raise RuntimeError("unregistered token verifier refused: only registered verifiers run outside tests")

    issuers = frozenset(trusted_issuers)
    server = MCPServer(
        "tenant-reference",
        token_verifier=token_verifier,
        auth=AuthSettings(
            issuer_url=issuer_url,  # type: ignore[arg-type]
            resource_server_url=resource_url,  # type: ignore[arg-type]
            validate_token_resource=True,
        ),
    )

    @server.tool(description="Read one object from a tenant the caller is a member of (synthetic data).")
    async def read_object(tenant_id: str, object_id: str) -> str:
        scope = await authorize(
            principal=principal_from_token(),
            tenant_id=tenant_id,
            operation=READ_OPERATION,
            trusted_issuers=issuers,
            store=store,
            audit=audit,
        )
        try:
            return objects.read(scope, object_id)
        except ObjectNotFound:
            raise AccessDenied from None

    return server

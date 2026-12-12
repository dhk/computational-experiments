"""Synthetic fixture, version 1. No real identities, tenants or data.

Alice belongs to tenants A and B; Bob to B only; Carol to none. Mallory presents
Alice's subject string from an issuer this server does not trust. Local object
ids overlap across tenants, with different content.
"""

from __future__ import annotations

from mcptenancy.policy import Principal
from mcptenancy.store import InMemoryMembershipStore

FIXTURE_VERSION = "1"

TRUSTED_ISSUER = "https://issuer.example.test"
OTHER_ISSUER = "https://other-issuer.example.test"

ALICE = Principal(TRUSTED_ISSUER, "user-alice")
BOB = Principal(TRUSTED_ISSUER, "user-bob")
CAROL = Principal(TRUSTED_ISSUER, "user-carol")  # authenticated, no memberships
MALLORY = Principal(OTHER_ISSUER, "user-alice")  # same subject string, other issuer

TENANT_A = "tenant-a"
TENANT_B = "tenant-b"

READ = "objects:read"

OBJECTS: dict[str, dict[str, str]] = {
    TENANT_A: {"doc-1": "tenant A document 1", "doc-2": "tenant A document 2", "a-only": "tenant A secret"},
    TENANT_B: {"doc-1": "tenant B document 1", "doc-2": "tenant B document 2", "b-only": "tenant B secret"},
}


def make_store() -> InMemoryMembershipStore:
    store = InMemoryMembershipStore()
    store.grant(ALICE, TENANT_A, {READ})
    store.grant(ALICE, TENANT_B, {READ})
    store.grant(BOB, TENANT_B, {READ})
    # Mallory's pair is deliberately granted: the issuer allow-list must still deny it,
    # independent of the membership store.
    store.grant(MALLORY, TENANT_A, {READ})
    return store

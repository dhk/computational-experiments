"""Structural guarantees: scope capability, fake-auth containment."""

from __future__ import annotations

import pathlib

import pytest

from mcptenancy import fixture as fx
from mcptenancy.audit import MemoryAuditSink
from mcptenancy.data import TenantObjects
from mcptenancy.policy import AccessDenied, TenantScope, authorize
from mcptenancy.server import ALLOW_TEST_VERIFIER_ENV, build_server, principal_from_token
from tests.support import ISSUER_URL, RESOURCE, FakeVerifier

SRC = pathlib.Path(__file__).parent.parent / "src" / "mcptenancy"


def test_tenant_scope_cannot_be_constructed_outside_authorize():
    with pytest.raises(TypeError):
        TenantScope(fx.TENANT_A, fx.ALICE, fx.READ, _token=object())


def test_data_layer_rejects_a_bare_tenant_id():
    objects = TenantObjects(fx.OBJECTS)
    with pytest.raises(AttributeError):
        objects.read(fx.TENANT_A, "doc-1")  # type: ignore[arg-type]


async def test_authorize_denies_without_a_principal_and_audits_it():
    audit = MemoryAuditSink()
    with pytest.raises(AccessDenied):
        await authorize(principal=None, tenant_id=fx.TENANT_A, operation=fx.READ,
                        trusted_issuers={fx.TRUSTED_ISSUER}, store=fx.make_store(), audit=audit)
    assert audit.events[0].decision == "deny" and audit.events[0].reason == "unauthenticated"


def test_no_principal_outside_a_request():
    assert principal_from_token() is None


def test_fake_verifier_is_not_in_the_shipped_package():
    shipped = "\n".join(p.read_text() for p in SRC.rglob("*.py"))
    assert "FakeVerifier" not in shipped
    assert "test_only = True" not in shipped


def test_test_only_verifier_refused_unless_explicitly_allowed(monkeypatch):
    monkeypatch.delenv(ALLOW_TEST_VERIFIER_ENV, raising=False)
    with pytest.raises(RuntimeError, match="test-only"):
        build_server(token_verifier=FakeVerifier(), store=fx.make_store(), objects=TenantObjects(fx.OBJECTS),
                     audit=MemoryAuditSink(), trusted_issuers=[fx.TRUSTED_ISSUER],
                     issuer_url=ISSUER_URL, resource_url=RESOURCE)

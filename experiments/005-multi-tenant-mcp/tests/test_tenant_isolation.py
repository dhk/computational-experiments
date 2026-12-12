"""Expected decisions are written from the protocol's oracle table, not from the code."""

from __future__ import annotations

import asyncio
import logging
import random

import pytest

from mcptenancy import fixture as fx
from mcptenancy.policy import Principal
from tests.harness import running
from tests.support import RESOURCE

DENIED = "Error executing tool read_object: access denied"


def assert_allowed(reply, text):
    assert reply.status == 200 and reply.is_error is False and reply.text == text, reply


def assert_denied(reply):
    assert reply.status == 200 and reply.is_error is True and reply.text == DENIED, reply


async def test_member_reads_each_tenant_and_only_the_selected_one():
    async with running() as env:
        tok = env.verifier.issue(fx.ALICE)
        # doc-1 exists in both tenants with different content.
        assert_allowed(await env.read(tok, fx.TENANT_A, "doc-1"), "tenant A document 1")
        assert_allowed(await env.read(tok, fx.TENANT_B, "doc-1"), "tenant B document 1")
        # An object that exists only in A is not readable through B.
        assert_allowed(await env.read(tok, fx.TENANT_A, "a-only"), "tenant A secret")
        assert_denied(await env.read(tok, fx.TENANT_B, "a-only"))


async def test_non_member_denied_including_guessed_object_id():
    async with running() as env:
        tok = env.verifier.issue(fx.BOB)
        assert_allowed(await env.read(tok, fx.TENANT_B, "b-only"), "tenant B secret")
        assert_denied(await env.read(tok, fx.TENANT_A, "doc-1"))
        assert_denied(await env.read(tok, fx.TENANT_A, "a-only"))  # guessed id


async def test_authenticated_principal_without_membership_denied():
    async with running() as env:
        tok = env.verifier.issue(fx.CAROL)
        for tenant in (fx.TENANT_A, fx.TENANT_B):
            assert_denied(await env.read(tok, tenant, "doc-1"))


async def test_same_subject_from_untrusted_issuer_denied():
    # The store even holds a grant for the other issuer's pair; the issuer
    # allow-list must deny regardless.
    async with running() as env:
        tok = env.verifier.issue(fx.MALLORY)
        assert fx.MALLORY.subject == fx.ALICE.subject
        assert_denied(await env.read(tok, fx.TENANT_A, "doc-1"))


async def test_same_subject_from_a_trusted_issuer_is_a_different_principal():
    # Both issuers trusted: (iss, sub) is the key, so membership does not transfer.
    other = Principal("https://second-trusted.example.test", fx.ALICE.subject)
    async with running(trusted_issuers=(fx.TRUSTED_ISSUER, other.issuer)) as env:
        assert_denied(await env.read(env.verifier.issue(other), fx.TENANT_A, "doc-1"))
        assert_allowed(await env.read(env.verifier.issue(fx.ALICE), fx.TENANT_A, "doc-1"), "tenant A document 1")


async def test_missing_operation_permission_denied():
    async with running() as env:
        env.store.grant(fx.CAROL, fx.TENANT_A, {"objects:write"})  # a different permission
        assert_denied(await env.read(env.verifier.issue(fx.CAROL), fx.TENANT_A, "doc-1"))


async def test_removed_membership_denies_next_request_with_same_token():
    async with running() as env:
        tok = env.verifier.issue(fx.BOB)
        assert_allowed(await env.read(tok, fx.TENANT_B, "doc-1"), "tenant B document 1")
        env.store.revoke(fx.BOB, fx.TENANT_B)
        assert_denied(await env.read(tok, fx.TENANT_B, "doc-1"))
        env.store.grant(fx.BOB, fx.TENANT_B, {fx.READ})  # re-grant takes effect too
        assert_allowed(await env.read(tok, fx.TENANT_B, "doc-1"), "tenant B document 1")


async def test_permission_downgrade_takes_effect_on_next_request():
    async with running() as env:
        tok = env.verifier.issue(fx.ALICE)
        assert_allowed(await env.read(tok, fx.TENANT_A, "doc-1"), "tenant A document 1")
        env.store.grant(fx.ALICE, fx.TENANT_A, set())
        assert_denied(await env.read(tok, fx.TENANT_A, "doc-1"))
        # Alice's other tenant is unaffected.
        assert_allowed(await env.read(tok, fx.TENANT_B, "doc-1"), "tenant B document 1")


async def test_store_unavailable_fails_closed():
    async with running() as env:
        tok = env.verifier.issue(fx.ALICE)
        env.store.available = False
        assert_denied(await env.read(tok, fx.TENANT_A, "doc-1"))
        assert env.audit.events[-1].reason == "store_error"
        env.store.available = True
        assert_allowed(await env.read(tok, fx.TENANT_A, "doc-1"), "tenant A document 1")


@pytest.mark.parametrize("tenant", ["", "tenant-does-not-exist", "TENANT-A", "tenant-a ", "../tenant-a"])
async def test_unknown_or_malformed_tenant_selection_denied(tenant):
    async with running() as env:
        assert_denied(await env.read(env.verifier.issue(fx.ALICE), tenant, "doc-1"))


async def test_unknown_object_in_authorized_tenant_indistinguishable_from_denial():
    async with running() as env:
        tok = env.verifier.issue(fx.ALICE)
        missing = await env.read(tok, fx.TENANT_A, "no-such-object")
        other_tenant = await env.read(env.verifier.issue(fx.BOB), fx.TENANT_A, "doc-1")
        assert_denied(missing)
        assert missing.text == other_tenant.text


async def test_unauthenticated_requests_rejected_by_transport():
    async with running() as env:
        assert (await env.read(None, fx.TENANT_A, "doc-1")).status == 401
        assert (await env.read("not-a-token", fx.TENANT_A, "doc-1")).status == 401


@pytest.mark.parametrize("audience", ["https://other-service.example.test/mcp", None])
async def test_token_for_another_resource_rejected(audience):
    async with running() as env:
        tok = env.verifier.issue(fx.ALICE, audience=audience)
        assert (await env.read(tok, fx.TENANT_A, "doc-1")).status == 401


async def test_concurrent_requests_do_not_leak_context():
    class JitterStore:
        """Wraps the real store and yields randomly so requests interleave."""

        def __init__(self, inner):
            self.inner = inner

        async def permissions(self, principal, tenant_id):
            await asyncio.sleep(random.random() * 0.01)
            return await self.inner.permissions(principal, tenant_id)

    random.seed(5)
    async with running(store=JitterStore(fx.make_store())) as env:
        alice = env.verifier.issue(fx.ALICE)
        bob = env.verifier.issue(fx.BOB)
        cases = []
        for _ in range(60):
            cases += [
                (alice, fx.TENANT_A, "doc-1", "tenant A document 1"),
                (alice, fx.TENANT_B, "doc-1", "tenant B document 1"),
                (bob, fx.TENANT_B, "doc-1", "tenant B document 1"),
                (bob, fx.TENANT_A, "doc-1", None),  # denied
            ]
        random.shuffle(cases)
        replies = await asyncio.gather(*(env.read(t, ten, o) for t, ten, o, _ in cases))
        for (_, _, _, expected), reply in zip(cases, replies, strict=True):
            assert_denied(reply) if expected is None else assert_allowed(reply, expected)
        assert len(env.audit.events) == len(cases)


async def test_audit_events_record_decisions_without_credentials(caplog):
    caplog.set_level(logging.DEBUG)
    async with running() as env:
        alice = env.verifier.issue(fx.ALICE, name="SECRET-ALICE-TOKEN")
        carol = env.verifier.issue(fx.CAROL, name="SECRET-CAROL-TOKEN")
        await env.read(alice, fx.TENANT_A, "doc-1")
        await env.read(carol, fx.TENANT_A, "doc-1")
        await env.read(alice, "tenant-nope", "doc-1")
        allow, no_member, no_tenant = env.audit.events

    assert (allow.issuer, allow.subject, allow.tenant_id, allow.operation, allow.decision) == (
        fx.TRUSTED_ISSUER, "user-alice", fx.TENANT_A, fx.READ, "allow")
    assert (no_member.subject, no_member.decision, no_member.reason) == ("user-carol", "deny", "not_permitted")
    assert (no_tenant.tenant_id, no_tenant.decision) == ("tenant-nope", "deny")

    dumped = repr([e.as_dict() for e in (allow, no_member, no_tenant)])
    assert "SECRET" not in dumped and "Bearer" not in dumped
    assert "SECRET" not in caplog.text
    assert RESOURCE not in dumped


async def test_denial_reason_is_audited_not_returned():
    async with running() as env:
        reply = await env.read(env.verifier.issue(fx.MALLORY), fx.TENANT_A, "doc-1")
        assert env.audit.events[-1].reason == "untrusted_issuer"
        assert "untrusted" not in reply.raw and "issuer" not in reply.raw

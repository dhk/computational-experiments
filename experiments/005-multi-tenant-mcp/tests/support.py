"""Test-only helpers. Not part of the installed package: the fake verifier must
never ship, so it lives here and not under src/."""

from __future__ import annotations

from dataclasses import dataclass, field

from mcp.server.auth.provider import AccessToken

from mcptenancy.policy import Principal

RESOURCE = "https://mcp.example.test/mcp"
ISSUER_URL = "https://issuer.example.test"


@dataclass
class FakeVerifier:
    """Maps opaque test strings to principals. Performs no cryptography."""

    test_only = True
    tokens: dict[str, tuple[Principal, str | None]] = field(default_factory=dict)  # token -> (principal, audience)

    def issue(self, principal: Principal, *, audience: str | None = RESOURCE, name: str | None = None) -> str:
        token = name or f"test-token-{len(self.tokens)}"
        self.tokens[token] = (principal, audience)
        return token

    async def verify_token(self, token: str) -> AccessToken | None:
        found = self.tokens.get(token)
        if found is None:
            return None
        principal, audience = found
        return AccessToken(
            token=token,
            client_id="test-client",
            scopes=[],
            expires_at=None,
            resource=audience,
            subject=principal.subject,
            claims={"iss": principal.issuer},
        )

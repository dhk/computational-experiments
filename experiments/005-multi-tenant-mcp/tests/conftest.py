import pytest

from mcptenancy.server import ALLOW_TEST_VERIFIER_ENV


@pytest.fixture(autouse=True)
def _allow_test_verifier(monkeypatch):
    monkeypatch.setenv(ALLOW_TEST_VERIFIER_ENV, "1")

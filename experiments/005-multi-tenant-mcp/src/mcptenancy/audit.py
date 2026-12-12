"""Audit events: who, where, what and the decision. Never credentials."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class AuditEvent:
    timestamp: float
    issuer: str | None
    subject: str | None
    tenant_id: str | None
    operation: str
    decision: str  # "allow" | "deny"
    reason: str  # short code; for denials, the cause. Not returned to callers.

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class AuditSink(Protocol):
    def emit(self, event: AuditEvent) -> None: ...


class MemoryAuditSink:
    """Keeps events in memory, for tests and local runs."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def emit(self, event: AuditEvent) -> None:
        self.events.append(event)

"""Allowed state transitions for manual gift fulfillment."""
from enum import StrEnum

class RequestStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    DELIVERED = "delivered"

TRANSITIONS = {
    RequestStatus.PENDING: {RequestStatus.APPROVED, RequestStatus.REJECTED},
    RequestStatus.APPROVED: {RequestStatus.DELIVERED},
    RequestStatus.REJECTED: set(),
    RequestStatus.DELIVERED: set(),
}

def can_transition(current: str, target: str) -> bool:
    try:
        return RequestStatus(target) in TRANSITIONS[RequestStatus(current)]
    except (ValueError, KeyError):
        return False

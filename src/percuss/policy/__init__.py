"""Pluggable deepening policies for post-failure exploration & narrowing (D21)."""

from percuss.policy.base import DeepenContext, DeepenDecision, DeepeningPolicy
from percuss.policy.builtins import (
    AIDecidesPolicy,
    FixedDepthPolicy,
    NeverDeepenPolicy,
    create_policy,
)

__all__ = [
    "AIDecidesPolicy",
    "DeepenContext",
    "DeepenDecision",
    "DeepeningPolicy",
    "FixedDepthPolicy",
    "NeverDeepenPolicy",
    "create_policy",
]

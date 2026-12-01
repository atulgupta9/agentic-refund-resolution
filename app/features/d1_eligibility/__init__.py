"""D1 eligibility rules (plan §3, tasks D1-01 and D1-02). Pure code, no LLM."""

from app.features.d1_eligibility.evaluate import EligibilityDecision, EvalInput, evaluate
from app.features.d1_eligibility.policy_rules import DEFAULT_POLICY_SET, PolicySet

__all__ = ["EligibilityDecision", "EvalInput", "evaluate", "DEFAULT_POLICY_SET", "PolicySet"]

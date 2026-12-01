"""The policy set D1 uses right now. C5's activate endpoint calls set_active_policy().

Swapping it takes effect on the next evaluate() call, with no restart (curveball hot-swap).
"""

from __future__ import annotations

import threading

from app.features.d1_eligibility.policy_rules import DEFAULT_POLICY_SET, PolicySet

_lock = threading.Lock()
_active: PolicySet = DEFAULT_POLICY_SET


def get_active_policy() -> PolicySet:
    with _lock:
        return _active


def set_active_policy(policy: PolicySet) -> None:
    global _active
    with _lock:
        _active = policy


def reset_active_policy() -> None:
    set_active_policy(DEFAULT_POLICY_SET)

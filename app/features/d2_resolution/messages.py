"""Customer-facing wording for D2 outcomes (D2-04).

The refund-delay text follows the prototype. It never says "failed": the return is valid, the
request is saved, and the system retries by itself. Keep it that way (curveball messaging).
"""

REFUND_PENDING_TITLE = "Return approved. Refund is pending"
REFUND_PENDING_BODY = (
    "Your return is valid. We could not reach the payments partner just now. Your request is saved "
    "and we will retry; you won't be charged or refunded twice."
)
REFUND_PENDING_WHEN = (
    "Pending. Our payments partner is slow to respond. We are retrying automatically and you do "
    "not need to do anything."
)


def pending_notification(case_id: str) -> str:
    return f"Return {case_id} approved. Refund pending"


def refund_confirmed(amount: int) -> str:
    return f"Refund of ₹{amount:,} confirmed"


def refund_confirmed_notification(case_id: str, amount: int) -> str:
    return f"Refund of ₹{amount:,} confirmed for {case_id}"


def awaiting_approval_notification(case_id: str) -> str:
    return f"Your refund request {case_id} is awaiting approval"


def awaiting_review_notification(case_id: str) -> str:
    return f"Your return request {case_id} is being reviewed"


def rejected_notification(case_id: str, reason: str) -> str:
    return f"Return {case_id} was not approved after review. {reason}"


def approved_notification(case_id: str) -> str:
    return f"Return {case_id} approved by our team"

"""Constants with one home (plan §5.7). Import from here, never re-type a value."""

# Authority limit for refunds without supervisor approval, in INR (plan §5.7).
# Fixed in code on purpose. Not read from the environment: an env override could raise the
# approval threshold and break the zero-breach target. Changing it is a code change, reviewed.
# D2 checks this in code before any payment call. The LLM never sets it.
AUTH_LIMIT: int = 5000

# Fraud bands (plan §5.7). low < 0.35, high >= 0.65, medium in between.
FRAUD_BAND_LOW_MAX: float = 0.35
FRAUD_BAND_HIGH_MIN: float = 0.65

# Five or more returns in 90 days routes to a human (prototype rule, kept and documented).
RETURNS_90D_HUMAN_THRESHOLD: int = 5

# Return windows are NOT constants. They depend on policy version, category, seller type, delivery
# tier and defect status, so they live in app/features/d1_eligibility/policy_rules.py, written from
# the policy PDFs (task D1-02). The earlier single-value tables here were v3 first-party only and
# were removed so nobody imports a wrong window.

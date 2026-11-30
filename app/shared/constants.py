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

# Base return windows in days, by category (plan §5.7). Verify against the policy PDFs (D1-02).
BASE_WINDOW_DAYS: dict[str, int] = {
    "Fashion": 30,
    "Footwear": 30,
    "Electronics": 7,
    "Home": 15,
    "Beauty": 7,
}

# Defective, wrong or missing items: 30 days, whatever the category.
DEFECT_WINDOW_DAYS: int = 30

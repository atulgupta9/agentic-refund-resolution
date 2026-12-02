"""Typed return reason codes (C2-01). The same eight labels as `reason_label_gt` in returns.csv.

D1 reads three of them as defect reasons (policy_rules.DEFECT_REASONS); D3 grades restock from
`defective_damaged`. The descriptions go into the intake prompt.
"""

from __future__ import annotations

REASON_CODES: dict[str, str] = {
    "size_fit": "wrong size or fit: too small, too big, too loose, uncomfortable fit",
    "defective_damaged": "broken, faulty, not working, stopped working, leaking, cracked, or damaged "
                         "in transit",
    "not_as_described": "differs from the listing: colour, specs, material or quality not as shown, "
                        "looks used",
    "changed_mind": "customer no longer wants it: bought by mistake, better price elsewhere, "
                    "does not suit, not their style",
    "wrong_item": "a different product, colour or model was sent than the one ordered",
    "late_delivery": "arrived too late or took too long, so no longer needed",
    "item_missing": "the product was not in the parcel, or the box was empty",
    "other": "a return request that gives no clear reason",
}

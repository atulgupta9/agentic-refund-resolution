"""D3 restock grade: what the warehouse should do with a returned item.

Grades are the WMS's three: resell, refurbish, liquidate. The prototype only had resell and
refurbish. The rule below is an ASSUMPTION to confirm against the case-study brief before the demo
(the brief's wording was not available when this was written). It is pure code, so it is easy to
change in one place.

  liquidate  : cannot go back on the shelf and is not worth repairing (worn or used, opened Beauty,
               or damaged Fashion, Footwear and Beauty)
  refurbish  : damaged or defective Electronics or Home, which can be repaired and resold
  resell     : everything else (unused, tags intact or removed, wrong or missing item)
"""

from __future__ import annotations

from typing import Optional

from app.clients.wms import RestockGrade, WmsClient
from app.shared.case import Actor, Case, Logistics
from app.shared.trace import add_trace

_REPAIRABLE = frozenset({"Electronics", "Home"})


def restock_grade(category: str, reason: str, condition: str) -> RestockGrade:
    damaged = reason == "defective_damaged" or condition == "damaged_in_transit"
    if condition == "used_worn":
        return "liquidate"
    if category == "Beauty" and condition == "opened":
        return "liquidate"
    if damaged:
        return "refurbish" if category in _REPAIRABLE else "liquidate"
    return "resell"


def send_restock_grade(case: Case, wms: WmsClient, category: Optional[str] = None) -> RestockGrade:
    """Send the grade once for this return. The WMS replays an identical grade and refuses a change."""
    cat = category or (case.item.category if case.item else None)
    if not cat:
        raise ValueError("cannot grade a return without the item category")
    grade = restock_grade(cat, case.reason or "", case.condition or "")
    wms.post_restock_grade(case.id, grade, sku=case.item.sku if case.item else None)
    if case.logistics is None:
        case.logistics = Logistics()
    case.logistics.restock_grade = grade
    add_trace(case, Actor.API, "Restock grade to warehouse", f"POST /wms/restock-grades · {grade}")
    return grade

"""O3-04: compare this month's return-reason distribution to the baseline.

    python -m eval.drift_check                 # writes eval/results/drift/report.md
    python -m eval.drift_check --out some/path.md

Data: data_policies_synthetic/data/returns.csv, column reason_label_gt, month from request_date.
"This month" is the latest month in the file; the baseline is every earlier month.

Decision rule (fixed before looking at the data):
* Verdict uses PSI (population stability index) over all reasons:
  PSI < 0.10 stable, 0.10 to 0.25 minor shift (watch), >= 0.25 DRIFT.
* A reason is flagged when its share moved by more than 5 points AND by more than 2 standard
  errors (se = sqrt(p(1-p)/n) with p the baseline share and n this month's count). With ~160 cases
  a month, a 5-point move alone is within noise for the large reasons.
* Chi-square test of homogeneity (baseline vs this month) is reported as a second opinion. It is
  computed here without scipy (scipy is not installed in this venv).

Zero counts: for PSI every bin gets +0.5 before shares are taken, so log(0) never happens.
Always exits 0. Prints DRIFT or NO DRIFT on the first line.
"""

from __future__ import annotations

import argparse
import calendar
import csv
import math
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
RETURNS = ROOT / "data_policies_synthetic" / "data" / "returns.csv"
OUT = ROOT / "eval" / "results" / "drift" / "report.md"

PSI_WATCH = 0.10
PSI_DRIFT = 0.25
SHARE_MOVE = 0.05
Z_MIN = 2.0
SMOOTH = 0.5


def load(path: Path = RETURNS) -> list[tuple[str, str]]:
    """(request_date, reason) for every row."""
    with path.open(encoding="utf-8") as f:
        return [(r["request_date"], r["reason_label_gt"]) for r in csv.DictReader(f)]


def psi(base: Counter, cur: Counter, reasons: list[str]) -> float:
    nb = sum(base[r] + SMOOTH for r in reasons)
    nc = sum(cur[r] + SMOOTH for r in reasons)
    total = 0.0
    for r in reasons:
        b = (base[r] + SMOOTH) / nb
        c = (cur[r] + SMOOTH) / nc
        total += (c - b) * math.log(c / b)
    return total


def _gammq(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x) (series / continued fraction, Numerical Recipes)."""
    if x <= 0:
        return 1.0
    gln = math.lgamma(a)
    if x < a + 1:
        ap, s, d = a, 1.0 / a, 1.0 / a
        for _ in range(500):
            ap += 1
            d *= x / ap
            s += d
            if abs(d) < abs(s) * 1e-14:
                break
        return 1.0 - s * math.exp(-x + a * math.log(x) - gln)
    b = x + 1 - a
    c = 1 / 1e-300
    d = 1 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-14:
            break
    return math.exp(-x + a * math.log(x) - gln) * h


def chi_square(base: Counter, cur: Counter, reasons: list[str]) -> tuple[float, int, float]:
    """Chi-square test of homogeneity on the 2 x K table. Returns (statistic, dof, p-value)."""
    nb, nc = sum(base.values()), sum(cur.values())
    n = nb + nc
    stat = 0.0
    cols = [r for r in reasons if base[r] + cur[r] > 0]
    for r in cols:
        col = base[r] + cur[r]
        for obs, row in ((base[r], nb), (cur[r], nc)):
            exp = row * col / n
            stat += (obs - exp) ** 2 / exp
    dof = len(cols) - 1
    return stat, dof, _gammq(dof / 2, stat / 2)


def analyse(rows: list[tuple[str, str]]) -> dict:
    months = sorted({d[:7] for d, _ in rows})
    this_month = months[-1]
    base = Counter(r for d, r in rows if d[:7] < this_month)
    cur = Counter(r for d, r in rows if d[:7] == this_month)
    reasons = sorted(set(base) | set(cur), key=lambda r: -(base[r] + cur[r]))
    nb, nc = sum(base.values()), sum(cur.values())

    table = []
    for r in reasons:
        pb, pc = base[r] / nb, cur[r] / nc
        se = math.sqrt(pb * (1 - pb) / nc) if 0 < pb < 1 else float("nan")
        z = (pc - pb) / se if se and not math.isnan(se) else float("nan")
        flagged = abs(pc - pb) > SHARE_MOVE and not math.isnan(z) and abs(z) > Z_MIN
        table.append({"reason": r, "base_n": base[r], "base_share": pb, "cur_n": cur[r], "cur_share": pc,
                      "delta": pc - pb, "z": z, "flagged": flagged})

    p = psi(base, cur, reasons)
    stat, dof, pval = chi_square(base, cur, reasons)
    last_day = max(d for d, _ in rows if d[:7] == this_month)
    y, m = int(this_month[:4]), int(this_month[5:])
    month_end = date(y, m, calendar.monthrange(y, m)[1]).isoformat()
    verdict = "DRIFT" if p >= PSI_DRIFT else "NO DRIFT"
    band = "drift" if p >= PSI_DRIFT else ("minor shift, watch" if p >= PSI_WATCH else "stable")
    return {
        "this_month": this_month,
        "baseline": f"{months[0]} to {months[-2]}" if len(months) > 1 else "(none)",
        "baseline_months": len(months) - 1,
        "n_base": nb,
        "n_cur": nc,
        "last_day": last_day,
        "partial": last_day < month_end,
        "table": table,
        "psi": p,
        "psi_band": band,
        "chi2": stat,
        "dof": dof,
        "p_value": pval,
        "verdict": verdict,
    }


def report_md(a: dict) -> str:
    lines = [
        "# Drift check: return reasons (O3-04)",
        "",
        f"**Verdict: {a['verdict']}.** PSI {a['psi']:.3f} ({a['psi_band']}); "
        f"chi-square {a['chi2']:.1f} on {a['dof']} dof, p = {a['p_value']:.3g}.",
        "",
        f"- This month: {a['this_month']}, {a['n_cur']} returns"
        + (f" (partial month: data ends {a['last_day']})" if a["partial"] else "") + ".",
        f"- Baseline: {a['baseline']} ({a['baseline_months']} months), {a['n_base']} returns.",
        "- Source: `data_policies_synthetic/data/returns.csv`, column `reason_label_gt` (labelled reason, not the LLM intake).",
        "- Generated by `python -m eval.drift_check`.",
        "",
        "## Rule (fixed before looking at the data)",
        "",
        f"- PSI < {PSI_WATCH} stable; {PSI_WATCH} to {PSI_DRIFT} minor shift (watch); >= {PSI_DRIFT} DRIFT. The verdict uses PSI only.",
        f"- A reason is flagged when its share moved more than {SHARE_MOVE * 100:.0f} points and more than {Z_MIN:g} standard errors "
        "(se from the baseline share and this month's count).",
        f"- PSI adds {SMOOTH} to every count so an empty bin does not give log(0).",
        "- Chi-square test of homogeneity is a second opinion, computed in plain Python (scipy is not installed).",
        "",
        "## Reason shares",
        "",
        "| Reason | Baseline n | Baseline share | This month n | This month share | Change (points) | z | Flag |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for t in a["table"]:
        z = "n/a" if math.isnan(t["z"]) else f"{t['z']:+.2f}"
        lines.append(
            f"| {t['reason']} | {t['base_n']} | {t['base_share']:.1%} | {t['cur_n']} | {t['cur_share']:.1%} | "
            f"{t['delta'] * 100:+.1f} | {z} | {'MOVED' if t['flagged'] else ''} |"
        )
    flagged = [t["reason"] for t in a["table"] if t["flagged"]]
    lines += [
        "",
        "## Notes",
        "",
        f"- Flagged reasons: {', '.join(flagged) if flagged else 'none'}.",
        "- Small reasons (a few cases a month) move a lot in share terms by chance; the z column shows how far each move is from noise.",
        "- The baseline mixes every earlier month, including last year's festive season. A seasonal shift in November can show up here without any change in the product or the customers.",
        "- The data is synthetic. This shows the check works; it says nothing about real CartNova customers.",
        "",
    ]
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Return-reason drift check (O3-04)")
    ap.add_argument("--data", type=Path, default=RETURNS)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    a = analyse(load(args.data))
    print(f"{a['verdict']}: PSI {a['psi']:.3f} ({a['psi_band']}), chi-square {a['chi2']:.1f} dof {a['dof']} "
          f"p={a['p_value']:.3g}; {a['this_month']} (n={a['n_cur']}) vs {a['baseline']} (n={a['n_base']})")
    for t in a["table"]:
        mark = "  MOVED" if t["flagged"] else ""
        print(f"  {t['reason']:<18} {t['base_share']:6.1%} -> {t['cur_share']:6.1%} ({t['delta'] * 100:+5.1f} pts){mark}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report_md(a), encoding="utf-8")
    print(f"report: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

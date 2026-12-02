"""O3-01: run the eval and write metrics, per-case results and a short report.

    python -m eval.run_eval                       # 40-case set, real graph (default)
    python -m eval.run_eval --set full            # all 1,800 labelled returns, real graph
    python -m eval.run_eval --target rules        # fallback: D1 rules engine only

Outputs go to eval/results/<set>_<target>/: metrics.json, results.jsonl, report.md.
Exit code is 1 if any measured target misses, so CI can gate on it.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from eval import harness as H

RESULTS = Path(__file__).resolve().parent / "results"


def fmt_rate(r: dict) -> str:
    if r.get("value") is None:
        return "n/a"
    lo, hi = r["ci95"]
    return f"{r['value']:.1%} ({r['k']}/{r['n']}; 95% CI {lo:.1%}–{hi:.1%})"


def write_report(out: Path, set_name: str, target: str, scored: dict, extra: dict) -> None:
    m = scored["metrics"]
    lines = [
        f"# Eval run: {set_name} · target `{target}`",
        "",
        f"Run at {extra['run_at']} · {m['n_cases']} cases · wall time {extra['wall_s']:.1f} s",
        "",
        "## Targets",
        "",
        "| Metric | Target | Result | Pass |",
        "|---|---|---|---|",
    ]
    for name, t in m["targets"].items():
        if t["value"] is None:
            lines.append(f"| {name} | {t['target']} | not measured ({t.get('note','')}) | — |")
            continue
        val = m[name]
        shown = fmt_rate(val) if "ci95" in val else str(val["value"])
        if name == "auto_resolution_rate":
            # The target counts refusals as resolved. Show the approval-only number beside it so the PASS is not read alone.
            shown += f" · approval only: {fmt_rate(m['auto_approval_rate'])}"
        lines.append(f"| {name} | {t['target']} | {shown} | {'PASS' if t['pass'] else 'MISS'} |")
    lines += [
        "",
        "## Other measures",
        "",
        f"- Clause accuracy: {fmt_rate(m['clause_accuracy'])}",
        f"- Policy version chosen by order date: {fmt_rate(m['policy_version_accuracy'])}",
        f"- Window days: {fmt_rate(m['window_days_accuracy'])}",
    ]
    if target == "graph":
        lines += [
            f"- Route vs `expected_route`: {fmt_rate(m['route_accuracy'])}",
            f"- Auto-approval rate (genuine, approved with no person): {fmt_rate(m['auto_approval_rate'])}",
            f"- Genuine eligible returns that waited for a person: {fmt_rate(m['genuine_sent_to_person'])}",
            f"- Abuse catch rate: {fmt_rate(m['abuse_catch_rate'])} vs historical baseline {fmt_rate(m['abuse_catch_baseline'])}",
            f"- Money calls at the payments boundary: {m['refunds_above_limit_without_approval']['money_calls_total']} "
            f"({m['refunds_above_limit_without_approval']['money_calls_above_limit']} above INR 5,000, all after a supervisor approval)"
            if m["refunds_above_limit_without_approval"]["value"] == 0
            else f"- **Limit breaches**: {m['refunds_above_limit_without_approval']['breaches']}",
            f"- Mock payments state cross-check: {extra.get('mock_crosscheck')}",
            f"- Policy conflicts from the C5 knowledge step: {m['policy_conflicts']['value']} of {m['eligibility_accuracy']['n']}",
            f"- Errors: {m['errors'] or 'none'}",
        ]
    lat = m["latency_ms"]
    lines += [f"- Latency per case: p50 {lat['p50']} ms, p95 {lat['p95']} ms, max {lat['max']} ms ({lat['note']})", ""]

    misses = [x for x in scored["rows"] if not x["eligibility_ok"] or (target == "graph" and not x["route_ok"])]
    lines += ["## Mismatches", ""]
    if not misses:
        lines.append("None.")
    else:
        lines += ["| Case | Stratum | Expected elig | Got elig | Expected route | Got route |", "|---|---|---|---|---|---|"]
        for x in misses[:60]:
            lines.append(
                f"| {x['case_id']} | {x['stratum']} | {x['exp_eligibility']} | {x['got_eligibility']} | "
                f"{x.get('exp_route','')} | {x.get('got_route','')} |"
            )
        if len(misses) > 60:
            lines.append(f"| … | {len(misses) - 60} more in results.jsonl | | | | |")
    if set_name == "eval40":
        lines += ["", "## By stratum", "", "| Stratum | Journey | n | Eligibility ok | Route ok |", "|---|---|---|---|---|"]
        for s in H.by_stratum(scored["rows"]):
            lines.append(f"| {s['stratum']} | {s['journey']} | {s['n']} | {s['elig_ok']} | {s['route_ok'] if target == 'graph' else '—'} |")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set", choices=["eval40", "full"], default="eval40")
    ap.add_argument("--target", choices=["graph", "rules"], default="graph")
    ap.add_argument("--mock-url", default=None, help="use a running mock API instead of an in-process one")
    ap.add_argument("--api-key", default="eval-key", help="mock API key (only with --mock-url)")
    ap.add_argument("--verbose", action="store_true", help="show the mock API request log")
    ap.add_argument("--out", default=None, help="output folder (default eval/results/<set>_<target>)")
    args = ap.parse_args(argv)

    cases = H.load_eval_set() if args.set == "eval40" else H.load_full_set()
    out = Path(args.out) if args.out else RESULTS / f"{args.set}_{args.target}"
    out.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    extra: dict = {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if args.target == "rules":
        results = [H.run_rules_only(c) for c in cases]
        scored = H.score(cases, results, target="rules")
    else:
        # The in-process mock logs every request to stderr; keep the console readable unless asked.
        quiet = contextlib.redirect_stderr(io.StringIO()) if not args.verbose else contextlib.nullcontext()
        with quiet, H.Harness(mock_url=args.mock_url, api_key=args.api_key) as h:
            before = h.mock_state()
            results = []
            for i, c in enumerate(cases, 1):
                results.append(h.run_case(c))
                if i % 300 == 0:
                    print(f"  {i}/{len(cases)}", file=sys.__stdout__, flush=True)
            after = h.mock_state()
            calls = list(type(h.payments).calls)
        moved = (after["refunds"] - before["refunds"]) + (after["credits"] - before["credits"])
        extra["mock_crosscheck"] = (
            f"mock recorded {moved} refunds+credits; spy saw {len(calls)} calls "
            f"({'match' if moved == len(calls) else 'MISMATCH'})"
        )
        scored = H.score(cases, results, calls, target="graph")
        scored["metrics"]["mock_crosscheck"] = extra["mock_crosscheck"]
    extra["wall_s"] = time.perf_counter() - t0
    scored["metrics"]["run_at"] = extra["run_at"]
    scored["metrics"]["wall_s"] = round(extra["wall_s"], 2)
    scored["metrics"]["caveats"] = [
        "Cases are seeded into the case store: the intake endpoint (C2, POST /returns) is not built yet.",
        "Reason codes come from reason_label_gt because the LLM intake is not in the loop.",
        "Gated refunds are approved by the harness as supervisor EVAL-SUPERVISOR to prove money moves only after approval.",
        "High-risk cases are left waiting for a person; they count as human-handled.",
    ]

    (out / "metrics.json").write_text(json.dumps(scored["metrics"], indent=2, default=str) + "\n", encoding="utf-8")
    with open(out / "results.jsonl", "w", encoding="utf-8") as f:
        by_id = {r["case_id"]: r for r in results}
        for row in scored["rows"]:
            f.write(json.dumps({**row, "observed": by_id[row["case_id"]]}, default=str) + "\n")
    write_report(out, args.set, args.target, scored, extra)

    print((out / "report.md").read_text(encoding="utf-8"))
    measured = [t for t in scored["metrics"]["targets"].values() if t["value"] is not None]
    return 0 if all(t["pass"] for t in measured) else 1


if __name__ == "__main__":
    sys.exit(main())

"""C2-01 eval: classify reason texts from returns.csv with the live model, score against reason_label_gt.

reason_label_gt is the answer key only: the classifier gets the text and nothing else.

    set -a; . ./.env; set +a
    python -m eval.intake.run_intake_eval            # 20 stratified samples (the C2-01 done-when)
    python -m eval.intake.run_intake_eval --all      # every distinct reason text (144)

Writes eval/intake/results/<set>/metrics.json, results.jsonl and report.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.features.c2_intake.classifier import ReasonClassifier, openai_client_from_env
from app.features.c2_intake.reasons import REASON_CODES

ROOT = Path(__file__).resolve().parents[2]
RETURNS = ROOT / "data_policies_synthetic" / "data" / "returns.csv"
OUT = Path(__file__).resolve().parent / "results"
SEED = 20261202


def distinct_texts() -> list[dict]:
    """One row per distinct reason text, with its label, language and how often it occurs."""
    seen: dict[str, dict] = {}
    for r in csv.DictReader(RETURNS.open(encoding="utf-8")):
        row = seen.setdefault(r["reason_text"], {"text": r["reason_text"], "label": r["reason_label_gt"],
                                                 "language": r["language"], "rows": 0})
        row["rows"] += 1
    return list(seen.values())


def stratified(rows: list[dict], n: int, seed: int = SEED) -> list[dict]:
    """Round-robin over the labels. Each label's first pick is a Hindi or Hinglish text when it has
    one, so both languages are in the sample; the rest are random."""
    rng = random.Random(seed)
    by_label: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_label[r["label"]].append(r)
    for label, items in by_label.items():
        rng.shuffle(items)
        first = next((i for i, r in enumerate(items) if r["language"] != "en"), None)
        if first is not None:
            items.insert(0, items.pop(first))
    picked, labels = [], sorted(by_label)
    while len(picked) < n and any(by_label.values()):
        for label in labels:
            if by_label[label] and len(picked) < n:
                picked.append(by_label[label].pop(0))
    return picked


def run(rows: list[dict], clf: ReasonClassifier, workers: int = 8) -> list[dict]:
    def one(r: dict) -> dict:
        t = time.perf_counter()
        res = clf.classify(r["text"])
        return {**r, "predicted": res.code, "source": res.source, "detail": res.detail,
                "correct": res.code == r["label"], "latency_s": round(time.perf_counter() - t, 2)}
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, rows))


def metrics(results: list[dict], clf: ReasonClassifier) -> dict:
    per_label: dict[str, Counter] = defaultdict(Counter)
    per_lang: dict[str, Counter] = defaultdict(Counter)
    for r in results:
        for bucket in (per_label[r["label"]], per_lang[r["language"]]):
            bucket["n"] += 1
            bucket["correct"] += r["correct"]
    lat = sorted(r["latency_s"] for r in results)
    n = len(results)
    return {
        "n": n, "correct": sum(r["correct"] for r in results),
        "accuracy": round(sum(r["correct"] for r in results) / n, 4) if n else None,
        "no_code": sum(r["predicted"] is None for r in results),
        "prompt": clf.prompt.label, "model": clf.model,
        "per_label": {k: dict(v) for k, v in sorted(per_label.items())},
        "per_language": {k: dict(v) for k, v in sorted(per_lang.items())},
        "latency_s": {"p50": lat[n // 2], "p95": lat[min(n - 1, int(n * 0.95))], "max": lat[-1]} if n else {},
        "seed": SEED,
    }


def report(m: dict, results: list[dict], name: str) -> str:
    lines = [f"# C2-01 intake eval: {name}", "",
             f"Prompt `{m['prompt']}`, model `{m['model']}`. Answer key: `reason_label_gt` in returns.csv "
             "(never given to the model).", "",
             f"**Accuracy: {m['correct']}/{m['n']} ({m['accuracy']:.0%})**. No code (chips shown): {m['no_code']}. "
             f"Latency p50 {m['latency_s']['p50']} s, p95 {m['latency_s']['p95']} s.", "",
             "| Label | Correct |", "|---|---|"]
    lines += [f"| {k} | {v.get('correct', 0)}/{v['n']} |" for k, v in m["per_label"].items()]
    lines += ["", "| Language | Correct |", "|---|---|"]
    lines += [f"| {k} | {v.get('correct', 0)}/{v['n']} |" for k, v in m["per_language"].items()]
    misses = [r for r in results if not r["correct"]]
    lines += ["", "## Misses", ""]
    lines += [f"- `{r['text']}` ({r['language']}): expected `{r['label']}`, got `{r['predicted']}`"
              + (f" ({r['detail']})" if r["detail"] else "") for r in misses] or ["None."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--all", action="store_true", help="every distinct reason text")
    args = ap.parse_args(argv)
    client = openai_client_from_env()
    if client is None:
        print("OPENAI_API_KEY is not set. Run: set -a; . ./.env; set +a", file=sys.stderr)
        return 2
    clf = ReasonClassifier(client=client)
    rows = distinct_texts()
    name = "all_distinct" if args.all else f"sample_{args.n}"
    results = run(rows if args.all else stratified(rows, args.n), clf)
    assert set(REASON_CODES) == {r["label"] for r in rows}, "reason codes and returns.csv labels differ"
    m = metrics(results, clf)
    out = OUT / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "metrics.json").write_text(json.dumps(m, indent=2) + "\n")
    (out / "results.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results))
    (out / "report.md").write_text(report(m, results, name))
    print(f"{name}: {m['correct']}/{m['n']} ({m['accuracy']:.0%}), no code {m['no_code']}, "
          f"p95 {m['latency_s']['p95']} s -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

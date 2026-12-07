"""Run the graph-vs-brief eval.

python evals/run.py --dry-run      build every context, estimate cost, no API calls
python evals/run.py --trials 3     run; raw answers go next to the graph database,
                                   the summary to evals/results.md
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from gtm_graph.evaluation import (
    ANSWER_SCHEMA,
    Case,
    Condition,
    Context,
    brief_context,
    graph_context,
    load_cases,
    score,
    system_prompt,
    user_prompt,
)
from gtm_graph.research import _PRICES, RESEARCH_MODEL
from gtm_graph.store import Store, default_db_path

REPO = Path(__file__).resolve().parent.parent
MODEL = RESEARCH_MODEL  # the same model for both conditions


def build_contexts(cases: list[Case]) -> dict[tuple[str, Condition], Context]:
    db = default_db_path()
    runs = sorted((db.parent / "runs").glob("*.json"))
    vendor = REPO / "data" / "demo_vendor_enrichment.csv"
    store = Store(db)
    try:
        out: dict[tuple[str, Condition], Context] = {}
        for case in cases:
            out[(case.id, "graph")] = graph_context(store, case)
            out[(case.id, "brief")] = brief_context(runs, vendor, case.company)
        return out
    finally:
        store.close()


def ask(client: Any, system: str, case: Case, context: Context) -> dict[str, Any]:
    response = client.messages.create(
        model=MODEL,
        max_tokens=8000,
        system=system,
        messages=[{"role": "user", "content": user_prompt(case, context)}],
        # Reason before committing to a play; see the note on ANSWER_SCHEMA.
        thinking={"type": "adaptive"},
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": ANSWER_SCHEMA},
        },
    )
    if response.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"stop_reason {response.stop_reason}")
    text = next(b.text for b in response.content if b.type == "text")
    price_in, price_out = _PRICES[MODEL]
    usage = response.usage
    return {
        "answer": json.loads(text),
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cost": (usage.input_tokens * price_in + usage.output_tokens * price_out)
        / 1_000_000,
    }


def summarize(rows: list[dict[str, Any]], cases: list[Case], trials: int) -> str:
    def pct(n: int, d: int) -> str:
        return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "n/a"

    lines = [
        "# Eval results: graph vs plain brief",
        "",
        f"Model: {MODEL}, {trials} trials per case per condition, "
        f"{len(cases)} cases. Run {datetime.now(UTC):%Y-%m-%d %H:%M} UTC.",
        "",
        "| Measure | Graph | Brief |",
        "|---|---|---|",
    ]
    by = {c: [r for r in rows if r["condition"] == c] for c in ("graph", "brief")}

    def measure(name: str, key: str) -> None:
        cells = []
        for c in ("graph", "brief"):
            vals = [r["score"][key] for r in by[c] if r.get("score")]
            vals = [v for v in vals if v is not None]
            cells.append(pct(sum(vals), len(vals)))
        lines.append(f"| {name} | {cells[0]} | {cells[1]} |")

    for c in ("graph", "brief"):
        for r in by[c]:
            if r.get("score"):
                r["score"]["correct"] = all(
                    r["score"][k] is not False
                    for k in ("play_ok", "icps_ok", "review_ok")
                )
                r["score"]["citations_valid"] = not r["score"]["invalid_citations"]
    measure("Fully correct answers", "correct")
    measure("Right play", "play_ok")
    measure("Right ICPs", "icps_ok")
    measure("Right review flag", "review_ok")
    measure("Cited the triggering source", "evidence_ok")
    measure("All citations resolve", "citations_valid")
    cells = []
    for c in ("graph", "brief"):
        done = [r for r in by[c] if r.get("score")]
        errors = len(by[c]) - len(done)
        tokens = sum(r["input_tokens"] for r in done) / max(len(done), 1)
        cost = sum(r["cost"] for r in done)
        cells.append(f"{tokens:,.0f} in / ${cost:.2f} / {errors} errors")
    lines.append(f"| Avg input tokens / cost / errors | {cells[0]} | {cells[1]} |")

    lines += ["", "## Per case (fully correct out of trials)", ""]
    lines += ["| Case | Graph | Brief | Expected |", "|---|---|---|---|"]
    for case in cases:
        cells = []
        for c in ("graph", "brief"):
            mine = [r for r in by[c] if r["case"] == case.id and r.get("score")]
            cells.append(f"{sum(r['score']['correct'] for r in mine)}/{len(mine)}")
        exp = ", ".join(f"{k}={v}" for k, v in case.expect.items())
        lines.append(f"| {case.id} | {cells[0]} | {cells[1]} | {exp} |")

    lines += ["", "## Misses", ""]
    for r in rows:
        s = r.get("score")
        if s and (not s["correct"] or s["invalid_citations"]):
            a = r["answer"]
            lines.append(
                f"- **{r['case']} / {r['condition']}**: play={a['play']}, "
                f"icps={a['icps']}, review={a['needs_human_review']}"
                + (
                    f", invalid citations {list(s['invalid_citations'])}"
                    if s["invalid_citations"]
                    else ""
                )
                + f". {' '.join(a['answer'].split())[:300]}"
            )
        elif not s:
            lines.append(f"- **{r['case']} / {r['condition']}**: error {r['error']}")
    return "\n".join(lines) + "\n"


def main() -> int:
    load_dotenv(REPO / ".env")
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", default=None, help="comma-separated case ids")
    parser.add_argument("--out", default="results.md", help="summary file name")
    args = parser.parse_args()

    cases = load_cases(REPO / "evals" / "cases.jsonl")
    if args.only:
        cases = [c for c in cases if c.id in args.only.split(",")]
    contexts = build_contexts(cases)
    system = system_prompt((REPO / "strategy.toml").read_text(encoding="utf-8"))
    if args.dry_run:
        price_in, price_out = _PRICES[MODEL]
        chars = sum(len(system) + len(c.text) for c in contexts.values())
        tokens = chars / 3.5
        est = args.trials * (tokens * price_in + len(contexts) * 600 * price_out)
        for (cid, cond), ctx in contexts.items():
            print(
                f"{cid:24} {cond:5} {len(ctx.text):7,} chars, {len(ctx.valid)} citable"
            )
        print(f"estimated cost for {args.trials} trials: ${est / 1_000_000:.2f}")
        return 0

    import anthropic

    client = anthropic.Anthropic(max_retries=3)
    jobs = [
        (case, cond, t)
        for case in cases
        for cond in ("graph", "brief")
        for t in range(args.trials)
    ]

    def run(job: tuple[Case, Condition, int]) -> dict[str, Any]:
        case, cond, trial = job
        ctx = contexts[(case.id, cond)]
        row: dict[str, Any] = {"case": case.id, "condition": cond, "trial": trial}
        try:
            row.update(ask(client, system, case, ctx))
            row["score"] = score(case, row["answer"], ctx).__dict__
            row["score"]["invalid_citations"] = list(row["score"]["invalid_citations"])
        except Exception as exc:  # record and keep going
            row["error"] = f"{type(exc).__name__}: {exc}"
        return row

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(run, jobs))

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    raw = default_db_path().parent / "evals" / f"eval-{stamp}.jsonl"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    report = summarize(rows, cases, args.trials)
    (REPO / "evals" / args.out).write_text(report, encoding="utf-8")
    print(report)
    print(f"raw answers: {raw}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

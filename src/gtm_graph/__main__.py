"""Command line: python -m gtm_graph <command>.

strategy               load strategy.toml into the graph
ingest COMPANY [...]   research companies and write their facts
vendor CSV NAME        load a vendor enrichment file
show COMPANY           print an account's facts, including superseded ones
replay                 re-extract each company's latest saved run (no web search)
rearbitrate            re-apply the current conflict rule to all stored history
fit COMPANY            ICP fit, criterion by criterion, with fact ids
next COMPANY           next-best action: triggered plays, near misses, review flags
outcome COMPANY PLAY success|failure [--icp ICP] [--note TEXT]
                       record what happened when a play was run
"""

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from gtm_graph.store import GraphError, Store, default_db_path, node_id
from gtm_graph.strategy import StrategyError, load_strategy, sync_strategy

REPO_ROOT = Path(__file__).resolve().parents[2]


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="gtm_graph")
    parser.add_argument("--db", type=Path, default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("strategy")
    ing = sub.add_parser("ingest")
    ing.add_argument("companies", nargs="+")
    ven = sub.add_parser("vendor")
    ven.add_argument("csv", type=Path)
    ven.add_argument("name")
    show = sub.add_parser("show")
    show.add_argument("company")
    sub.add_parser("replay")
    sub.add_parser("rearbitrate")
    sub.add_parser("fit").add_argument("company")
    sub.add_parser("next").add_argument("company")
    rec = sub.add_parser("outcome")
    rec.add_argument("company")
    rec.add_argument("play")
    rec.add_argument("result", choices=["success", "failure"])
    rec.add_argument("--icp", default=None)
    rec.add_argument("--note", default=None)
    args = parser.parse_args(argv)

    db = args.db or default_db_path()
    # Saved runs live next to whichever database is in use; otherwise --db X
    # would save runs beside the default graph and replay the wrong ones.
    runs_dir = db.parent / "runs"
    store = Store(db)
    print(f"graph: {db}")
    try:
        if args.cmd == "strategy":
            path = REPO_ROOT / "strategy.toml"
            sync_strategy(store, load_strategy(path), "strategy.toml")
            print("strategy loaded")
        elif args.cmd == "rearbitrate":
            from gtm_graph.arbitration import rearbitrate

            with store.transaction():
                for node in store.nodes_of_type("account"):
                    back, out = rearbitrate(store, node.id)
                    print(f"{node.id}: {back} reconsidered, {len(out)} superseded")
        elif args.cmd == "replay":
            from gtm_graph.ingest import latest_runs, replay_run
            from gtm_graph.research import AnthropicResearcher

            researcher = AnthropicResearcher()
            for slug, run in latest_runs(runs_dir).items():
                try:
                    r = replay_run(store, run, researcher, runs_dir=runs_dir)
                except Exception as exc:  # report and keep going: one bad file
                    print(f"FAILED {run.name}: {type(exc).__name__}: {exc}")
                    continue
                print(
                    f"{slug} (from {run.name}): {len(r.written)} written, "
                    f"{len(r.dropped)} dropped, {len(r.superseded)} superseded"
                )
                for d in r.dropped:
                    print(f"  dropped {d}")
            print(f"approx cost: ${researcher.cost_usd:.3f}")
        elif args.cmd == "ingest":
            from gtm_graph.ingest import ingest_company
            from gtm_graph.research import AnthropicResearcher

            researcher = AnthropicResearcher()
            for company in args.companies:
                try:
                    r = ingest_company(store, company, researcher, runs_dir=runs_dir)
                except Exception as exc:  # report and keep going: one bad company
                    print(f"FAILED {company!r}: {type(exc).__name__}: {exc}")
                    continue
                print(
                    f"{r.account_id}: {r.sources} sources, {len(r.written)} facts "
                    f"written, {len(r.dropped)} dropped, "
                    f"{len(r.superseded)} superseded"
                )
                for d in r.dropped:
                    print(f"  dropped {d}")
                for n in r.notes:
                    print(f"  note {n}")
            print(
                f"approx cost: ${researcher.cost_usd:.3f} "
                f"({researcher.searches} web searches)"
            )
        elif args.cmd == "vendor":
            from gtm_graph.vendor import load_vendor_file

            v = load_vendor_file(store, args.csv, args.name)
            print(
                f"{len(v.written)} written, {len(v.dropped)} dropped, "
                f"{len(v.superseded)} superseded by arbitration"
            )
            for d in v.dropped:
                print(f"  dropped {d}")
        elif args.cmd == "fit":
            from gtm_graph.reasoning import match_icps

            result = match_icps(store, node_id("account", args.company))
            for icp_fit in result.icps:
                print(f"{icp_fit.icp_id}: {icp_fit.status}")
                for c in icp_fit.criteria:
                    print(f"  {c.status:8} {c.name}: {c.detail}  {list(c.fact_ids)}")
            for line in result.needs_review:
                print(f"REVIEW {line}")
        elif args.cmd == "next":
            from gtm_graph.reasoning import next_best_action

            nba = next_best_action(store, node_id("account", args.company))
            for item in nba.recommendations:
                print(f"{item.play_id} (weight {item.weight}): {item.action}")
                print(f"  because {item.evidence}  {list(item.fact_ids)}")
                for o in item.options:
                    extra = f"; {'; '.join(o.constraints)}" if o.constraints else ""
                    print(
                        f"  as {o.icp_id}: {o.fit}, {o.successes}/{o.attempts} "
                        f"successes{', CONTESTED' if o.contested else ''}{extra}"
                    )
                for constraint in item.constraints:
                    print(f"  constraint: {constraint}")
                for ask in item.confirm_first:
                    print(f"  confirm first: {ask}")
            for m in nba.near_misses:
                print(f"near miss {m.play_id}: {m.gap}")
            for line in nba.needs_review:
                print(f"REVIEW {line}")
            if nba.note:
                print(nba.note)
        elif args.cmd == "outcome":
            from gtm_graph.reasoning import record_outcome

            oid = record_outcome(
                store,
                node_id("account", args.company),
                node_id("play", args.play),
                args.result,
                icp_id=node_id("icp", args.icp) if args.icp else None,
                note=args.note,
            )
            print(f"recorded outcome {oid}")
        elif args.cmd == "show":
            acct = node_id("account", args.company)
            for f in store.facts_for(acct, include_superseded=True):
                p = f.provenance
                mark = "  " if f.status == "active" else "x "
                print(
                    f"{mark}{f.id} {f.predicate} = {f.value!r}  "
                    f"[{p.source_kind}, conf {p.confidence}, "
                    f"published {p.published_on or '?'}] {p.source_url}"
                )
                if f.status_reason:
                    print(f"      superseded: {f.status_reason}")
    except (GraphError, StrategyError) as exc:
        # A refused write, an unknown id or a broken strategy.toml: say why,
        # without a traceback. A strategy error is raised before any write.
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

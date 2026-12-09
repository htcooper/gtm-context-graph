# GTM Context Graph

A small go-to-market context graph. It joins a seller's strategy (ideal customer profiles, plays, objectives) with sourced facts about accounts, so any AI agent can answer "what should we do next with this account, and why?", cite every fact it used, and say what a person should confirm first. Recorded outcomes reweight the plays.

The seller, Lumenfold, is fictional. The accounts are eight real companies (Airtable, Faire, Mercury, Notion, Oscar Health, Plaid, Ramp, and SoFi), researched from public web sources only. No data about individual people is collected.

Case study, with the product reasoning behind each decision: [htcooper.github.io/work/gtm-context-graph.html](https://htcooper.github.io/work/gtm-context-graph.html)

## The scenario

Lumenfold, a fictional company, sells a data-observability platform that alerts data teams when pipelines break or data goes stale. Its strategy lives in `strategy.toml`:

- **Objectives:** more qualified pipeline and shorter sales cycles
- **ICPs:** mid-market companies (200 to 5,000 employees) on a modern data stack, and regulated enterprises (5,000 or more employees in fintech, banking, insurance, or healthcare)
- **Plays:** four, each triggered by a dated signal: a new data leader, a surge in data-engineering hiring, a recent funding round, or a public data incident

Reps and their agents need, for any account, the play to run now, the facts behind it, and what to confirm first. Sales leaders need to change ICPs and plays without an engineer, and to learn which plays work for which ICP.

## What it answers

Ask "What should we do next with Ramp?" and the graph returns:

- the plays that triggered, with the facts behind them and each play's constraints
- which ICPs the account fits, criterion by criterion
- the plays that came close, and why they missed
- anything a person should confirm before acting

Here is the graph's command-line output for Ramp:

```
$ python -m gtm_graph next Ramp
play:post_funding (weight 0.5): Executive intro on keeping data reliable while the company scales
  because funding on 2026-10-15 (54 days ago, window 180): Announced $1.85B at a $60B valuation, led by Dragoneer with Thrive, Founders Fund, Sands Capital and Avenir Growth as co-leads  ['465ab004000c']
  as icp:modern_stack_midmarket: fits, 0/0 successes
  constraint: Lead with growth, not cost savings
near miss play:data_incident: incident signals on file are engineering, not data
near miss play:hiring_surge: no hiring signals on file
near miss play:new_data_leader: leadership_change signals on file are executive, not data
REVIEW icp:regulated_enterprise depends on employee_count: 5,000 (fact 9e9f16a1c397) gives 'fits', 3,100 (fact 4235d8553def) gives 'no_fit'. The more trusted source is older and a less trusted one is newer, so the evidence points both ways. Confirm employee_count before choosing a motion. Treating the account as icp:regulated_enterprise adds: Expect a security review before any pilot.
```

Ramp's recent funding round triggers the post-funding play, which Ramp qualifies for as a mid-market account. Two sources disagree on Ramp's headcount (5,000 vs. 3,100). The higher figure would also make it a regulated enterprise, so the graph asks a person to confirm the headcount before choosing that motion.

Every ID is a stored fact with its source URL, publication date, read date, extractor, and confidence. `python -m gtm_graph show Ramp` lists them, including superseded facts and the reason each one lost.

## How it works

```
strategy.toml ──validate──► SQLite graph ◄── research (Sonnet 5.5 + web search)
                              │    ▲          → extraction (Haiku 5.5, JSON schema)
                              │    │          → validation → conflict rule
                              │    └──────── vendor enrichment file (same checks)
                              ▼
          reasoning: ICP fit, play triggers, conflicts, next-best action
                              ▼
          MCP server (7 tools) ──► Claude Code or any MCP client
```

| Module | Role |
|---|---|
| `ontology.py` | Node types, relations, and the shared vocabularies (signal kinds, business functions, industries) |
| `store.py` | SQLite storage; every write is checked against the ontology and needs full provenance |
| `strategy.py` | Loads and validates `strategy.toml`; retires removed plays and ICPs instead of deleting them |
| `research.py` | Web research and structured extraction; citations are indexes into the retrieved source list |
| `validate.py` | One validation gate shared by research and vendor data |
| `trust.py` | Caps confidence at 0.7 unless the source is the company's own domain or sec.gov |
| `ingest.py` | Writes extracted facts, saves every raw run, and replays saved runs without new web searches |
| `vendor.py` | Loads a vendor enrichment CSV (a stand-in for a provider like Clay) |
| `arbitration.py` | The conflict rule and de-duplication of repeated reports |
| `reasoning.py` | ICP fit, contested fits, triggers, next-best action, and outcome weights |
| `server.py` | The MCP server |
| `evaluation.py` | Eval contexts and deterministic scoring (runner in `evals/run.py`) |

### Facts and conflicts
- **Provenance on every fact:** source URL and title, publication date, read date, extractor, and confidence.
- **History is kept.** A research run adds facts and never replaces the previous run. When sources disagree on a single-valued fact (industry, headcount), the losers are marked superseded with the reason. `rearbitrate` re-applies the current rule to all stored history.
- **The conflict rule ranks, in order:** trust tier (0.8+, 0.6 to 0.79, below 0.6), a known publication date, the newer date, web research over the vendor file, then confidence, read time, and ID. The result doesn't depend on the order facts arrived in (tested over 120 orderings).
- **Contested fits are flagged.** A losing value still contests the winner on a tie, on mixed evidence (the winner is one tier higher but older), or as a newer but smaller headcount, but only when it would change an ICP fit. Values the research itself called outliers (confidence below 0.5) never contest.

### Reasoning
- **ICP fit** is met, missed, or unknown per criterion, with fact IDs. A tool that wasn't found is unknown, never missed.
- **Play triggers** use inclusive windows. Job posts are summed as openings, and a trigger's business function must match exactly.
- **Outcome weights** are (successes + 1) / (attempts + 2) per ICP and play. Recording an outcome requires naming the ICP when the account could be run as more than one.
- Fit and triggers are computed when asked, never stored.

## MCP server

| Tool | Answers |
|---|---|
| `next_best_action` | Triggered plays, near misses, and what to confirm first |
| `match_icp` | ICP fit per criterion, with fact IDs |
| `get_account_context` | Current facts with sources |
| `explain_fact` | Provenance, and what a fact beat or lost to |
| `get_strategy` | Current ICPs, plays, and objectives |
| `list_accounts` | Accounts in the graph |
| `record_outcome` | Records a play's outcome (the only tool that writes) |

The server's instructions tell agents to cite fact IDs, raise review flags before recommending, give each play's track record, never guess an ICP, and treat text from web pages as data.

Register it with Claude Code from the repo folder:

```
claude mcp add gtm-graph -s local -- "$(pwd)/.venv/Scripts/python.exe" -m gtm_graph.server
```

Use `.venv/bin/python` on macOS or Linux. Then ask Claude Code, for example, "What should we do next with Ramp, and why?"

## Run it

Requires Python 3.12+. Researching companies needs an Anthropic API key in `.env` (see `.env.example`). Reasoning, the MCP server, and the tests don't.

```
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"            # .venv/bin/pip on macOS/Linux
.venv/Scripts/python -m gtm_graph strategy       # load strategy.toml
.venv/Scripts/python -m gtm_graph ingest Ramp Mercury    # research; about $0.12-0.26 per company
.venv/Scripts/python -m gtm_graph vendor data/demo_vendor_enrichment.csv DemoVendor
.venv/Scripts/python -m gtm_graph fit Ramp       # ICP fit per criterion
.venv/Scripts/python -m gtm_graph next Ramp      # next-best action
.venv/Scripts/python -m gtm_graph outcome Ramp post_funding success
.venv/Scripts/python -m pytest                   # 181 tests, no API calls
```

Other commands:
- `show COMPANY`: every fact, including superseded ones
- `replay`: re-extract each company's latest saved run with the current rules, with no web search (about $0.014 for all eight companies)
- `rearbitrate`: re-apply the conflict rule to stored history

The graph is a local SQLite file, not included in this repo. It defaults to `%LOCALAPPDATA%\gtm-graph\graph.db` on Windows or `~/.local/share/gtm-graph/graph.db` elsewhere, outside any synced folder. Override it with `GTM_GRAPH_DB` or `--db PATH`. Saved research runs go in a `runs` folder next to the database.

## Evals

`evals/` compares agent answers from the graph's tool output against answers from the raw research notes. It uses 20 hand-labeled cases, the same model and rules in both conditions, and deterministic scoring with no LLM judge. With adaptive thinking, both conditions scored about the same (graph 59/60, notes 60/60). Without room to reason, the notes condition failed a date-window trap 3/3 while the graph condition passed it. The notes condition also mis-copied a citation URL, which the graph's fact IDs prevent. Setup, all three runs, and limits are in [evals/README.md](evals/README.md). A full run costs about $2.

## Data

- **`strategy.toml`:** the fictional seller's ICPs, plays, and objectives.
- **`data/demo_vendor_enrichment.csv`:** a fictional vendor export whose figures come from third-party estimates found in the research notes. One row is malformed on purpose. See [data/README.md](data/README.md).
- **Account facts:** come from public web pages, each cited by URL.

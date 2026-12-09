# Eval: graph-grounded answers vs the plain research brief

**Question:** does an agent answer go-to-market questions better from the graph's tool output than from the research notes the graph was built from?

## Setup
- **20 hand-labeled cases** (`cases.jsonl`, each with a rationale tied to the research notes):
  - next-best action for all 8 accounts
  - 4 ICP-fit questions
  - 6 traps, each built on a real detail that invites a wrong "yes": a funding round 201 days old against a 180-day window, a product outage inside the incident window, a co-CEO change offered as a "new data leader," and a Head of Data with no start date
  - 2 "as of an earlier date" questions where a play should fire
- **Two conditions, one difference.** Same model (`claude-sonnet-5-5`), rules, and strategy file. The graph condition gets the three tool results an agent would fetch over MCP (`get_account_context`, `match_icp`, `next_best_action`). The brief condition gets every distinct research note for the company, the numbered source list, and its vendor rows.
- **Deterministic scoring, no LLM judge.** Labels are discrete (a play, a set of ICPs, yes or no on human review), and each citation must resolve to a fact id or a listed URL exactly. A judge would add cost and its own errors without adding information.
- 3 trials per case per condition (120 calls per run).

Run: `python evals/run.py --dry-run` (contexts and a cost estimate), then `python evals/run.py --trials 3`.

## Results

| Run | Change | Graph | Brief | Cost |
|---|---|---|---|---|
| [v1](results-v1-answer-last.md) | play field before the explanation, no thinking | 59/60 | 57/60 | $2.08 |
| [v2](results-v2-refusals.md) | explanation first, told to reason in it | 57/57 | 47/47 | $1.76 |
| [v3](results-v3-thinking.md) | adaptive thinking | 59/60 | 60/60 | $2.00 |

Fully correct answers; v2 excludes 16 refused calls.

## What it shows
1. **With good rules and room to think, the model reading raw notes does as well as the graph on these questions.** The notes are short (about 4,000 characters per company), and the rules spell out the graph's logic in prose. This eval doesn't show a graph beating a well-prompted model on accuracy, and the write-up doesn't claim it.
2. **The graph is more robust to how the agent is set up.** In v1, with no room to reason, the brief condition failed the Mercury funding trap 3/3: the model wrote "201 days... the 180-day window is exceeded... should not run" after it had already filled `play=post_funding`. The graph condition got it right 3/3, because the date math arrived already done. Production agents run with short prompts, small models, and no thinking; that's where computed answers matter.
3. **Citations are where the formats differ.** In v3 the brief condition cited a real Bloomberg source with one character changed (`1-85-billion` became `1.85-billion`), so the link as cited doesn't resolve; this happened in 2 of 3 Ramp trials. Graph citations are 12-character fact ids that the server resolves to the stored URL, so a copying slip shows up as an unknown id rather than a broken link. (v2 had one mistyped fact id, caught the same way.)
4. **Agents sometimes override the graph.** In one v1 trial the model saw the graph's review flag on Ramp and decided review wasn't needed, because the conflict doesn't change the chosen play. In one v3 trial it answered "No" to "should we run New data leader on Ramp?" but filled the play field with the play that *does* apply. Both are reasonable in prose and wrong in the structured field: what an agent writes and what it records can diverge.
5. **Asking for written-out reasoning got refused.** v2 told the model to "work through the rules" in its answer field; the API stopped 16 of 120 calls with `stop_reason: refusal` (13 brief, 3 graph). The likely cause is the API's safeguard against extracting a model's reasoning; the harness logged only the stop reason. Adaptive thinking is the supported way to let the model reason first, and v3 had no refusals.

## Found while labeling (fixed after these runs)
- **Ramp's headcount tie came from extraction, not the sources.** The notes date Forbes's 5,000 to 2026-03-03 and LeadIQ's 3,100 to August 2026; extraction stored both without a date, so the graph saw two undated values and flagged a tie. Extraction now records the date a headcount is "as of" and gives figures the research calls outliers confidence 0.3.
- **The "older value means growth" rule had a gap.** A newer figure that is *smaller* than an older one across a boundary is a disagreement (or layoffs), not growth. With dates extracted, Forbes (0.7, March) beat LeadIQ (0.5, August) on trust tier, which also needed handling. The graph now flags three cases, each only when the values would change an ICP fit: a tie, mixed evidence (the winner is one trust tier higher but older), and a newer, smaller headcount. Values the research called outliers never count. Ramp is now flagged because a newer source puts it under 5,000; no other account is flagged.
- The runs above used the graph as it was before these fixes.

## Limits
- One model, eight accounts, short notes. Long, contradictory notes across dozens of runs would stress the brief condition far more; this eval doesn't test that.
- Labels are mine, written from the notes before the runs; each has a rationale so it can be challenged.

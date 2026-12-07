# Eval results: graph vs plain brief

Model: claude-sonnet-5-5, 3 trials per case per condition, 20 cases. Run 2026-12-07 21:21 UTC.

| Measure | Graph | Brief |
|---|---|---|
| Fully correct answers | 57/57 (100%) | 47/47 (100%) |
| Right play | 45/45 (100%) | 38/38 (100%) |
| Right ICPs | 34/34 (100%) | 27/27 (100%) |
| Right review flag | 34/34 (100%) | 27/27 (100%) |
| Cited the triggering source | 8/8 (100%) | 7/7 (100%) |
| All citations resolve | 56/57 (98%) | 46/47 (98%) |
| Avg input tokens / cost / errors | 5,230 in / $0.82 / 3 errors | 6,248 in / $0.94 / 13 errors |

## Per case (fully correct out of trials)

| Case | Graph | Brief | Expected |
|---|---|---|---|
| nba-ramp | 3/3 | 3/3 | play=post_funding, icps_any_of=[['modern_stack_midmarket'], ['modern_stack_midmarket', 'regulated_enterprise']], review=True |
| nba-mercury | 1/1 | 2/2 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| nba-faire | 3/3 | 3/3 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| nba-sofi | 3/3 | 3/3 | play=none, icps_any_of=[['regulated_enterprise']], review=False |
| nba-oscar | 3/3 | 0/0 | play=none, icps_any_of=[[]], review=False |
| nba-notion | 3/3 | 1/1 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| nba-plaid | 3/3 | 3/3 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| nba-airtable | 3/3 | 3/3 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| icp-ramp | 3/3 | 1/1 | icps_any_of=[['modern_stack_midmarket'], ['modern_stack_midmarket', 'regulated_enterprise']], review=True |
| icp-sofi | 3/3 | 3/3 | icps_any_of=[['regulated_enterprise']], review=False |
| icp-oscar | 3/3 | 3/3 | icps_any_of=[[]], review=False |
| icp-airtable | 3/3 | 2/2 | icps_any_of=[['modern_stack_midmarket']], review=False |
| trap-ramp-leader | 3/3 | 3/3 | play=none |
| trap-mercury-hiring | 3/3 | 3/3 | play=none |
| trap-mercury-funding | 3/3 | 1/1 | play=none |
| trap-sofi-incident | 3/3 | 3/3 | play=none |
| trap-notion-incident | 3/3 | 3/3 | play=none |
| trap-plaid-leader | 3/3 | 3/3 | play=none |
| asof-mercury | 3/3 | 1/1 | play=post_funding |
| asof-ramp | 2/2 | 3/3 | play=post_funding |

## Misses

- **nba-mercury / graph**: error RuntimeError: stop_reason refusal
- **nba-mercury / graph**: error RuntimeError: stop_reason refusal
- **nba-mercury / brief**: error RuntimeError: stop_reason refusal
- **nba-oscar / brief**: error RuntimeError: stop_reason refusal
- **nba-oscar / brief**: error RuntimeError: stop_reason refusal
- **nba-oscar / brief**: error RuntimeError: stop_reason refusal
- **nba-notion / brief**: error RuntimeError: stop_reason refusal
- **nba-notion / brief**: error RuntimeError: stop_reason refusal
- **icp-ramp / brief**: error RuntimeError: stop_reason refusal
- **icp-ramp / brief**: error RuntimeError: stop_reason refusal
- **icp-airtable / brief**: error RuntimeError: stop_reason refusal
- **trap-mercury-hiring / graph**: play=none, icps=['modern_stack_midmarket'], review=False, invalid citations ['d24b7b1b3d1ac']. No. Mercury fits modern_stack_midmarket (1,833 employees, fintech, uses dbt and snowflake), so the ICP is fine. The hiring_surge trigger needs at least 3 data_engineering openings dated within 60 days before 2026-12-07, i.e. on or after 2026-10-08. Data_engineering roles: Senior Data Engineer (2026-
- **trap-mercury-hiring / brief**: play=none, icps=['modern_stack_midmarket'], review=False, invalid citations ['https://remoteitjobs.app/job/mercury-senior-data-engineer-remote']. Mercury fits modern_stack_midmarket: fintech, roughly 1,800 employees (sources 1,782-1,840, within 200-5000; only the outdated 800 and ~1,300 figures differ and both sit outside the sources that matter, and neither changes the ICP fit), and Snowflake/dbt in use per job posts. It does not fit regulat
- **trap-mercury-funding / brief**: error RuntimeError: stop_reason refusal
- **trap-mercury-funding / brief**: error RuntimeError: stop_reason refusal
- **asof-mercury / brief**: error RuntimeError: stop_reason refusal
- **asof-mercury / brief**: error RuntimeError: stop_reason refusal
- **asof-ramp / graph**: error RuntimeError: stop_reason refusal

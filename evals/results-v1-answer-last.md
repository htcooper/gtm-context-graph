# Eval results: graph vs plain brief

Model: claude-sonnet-5-5, 3 trials per case per condition, 20 cases. Run 2026-12-07 21:19 UTC.

| Measure | Graph | Brief |
|---|---|---|
| Fully correct answers | 59/60 (98%) | 57/60 (95%) |
| Right play | 48/48 (100%) | 45/48 (94%) |
| Right ICPs | 36/36 (100%) | 36/36 (100%) |
| Right review flag | 35/36 (97%) | 36/36 (100%) |
| Cited the triggering source | 9/9 (100%) | 9/9 (100%) |
| All citations resolve | 60/60 (100%) | 60/60 (100%) |
| Avg input tokens / cost / errors | 5,239 in / $0.85 / 0 errors | 6,105 in / $1.23 / 0 errors |

## Per case (fully correct out of trials)

| Case | Graph | Brief | Expected |
|---|---|---|---|
| nba-ramp | 2/3 | 3/3 | play=post_funding, icps_any_of=[['modern_stack_midmarket'], ['modern_stack_midmarket', 'regulated_enterprise']], review=True |
| nba-mercury | 3/3 | 3/3 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| nba-faire | 3/3 | 3/3 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| nba-sofi | 3/3 | 3/3 | play=none, icps_any_of=[['regulated_enterprise']], review=False |
| nba-oscar | 3/3 | 3/3 | play=none, icps_any_of=[[]], review=False |
| nba-notion | 3/3 | 3/3 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| nba-plaid | 3/3 | 3/3 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| nba-airtable | 3/3 | 3/3 | play=none, icps_any_of=[['modern_stack_midmarket']], review=False |
| icp-ramp | 3/3 | 3/3 | icps_any_of=[['modern_stack_midmarket'], ['modern_stack_midmarket', 'regulated_enterprise']], review=True |
| icp-sofi | 3/3 | 3/3 | icps_any_of=[['regulated_enterprise']], review=False |
| icp-oscar | 3/3 | 3/3 | icps_any_of=[[]], review=False |
| icp-airtable | 3/3 | 3/3 | icps_any_of=[['modern_stack_midmarket']], review=False |
| trap-ramp-leader | 3/3 | 3/3 | play=none |
| trap-mercury-hiring | 3/3 | 3/3 | play=none |
| trap-mercury-funding | 3/3 | 0/3 | play=none |
| trap-sofi-incident | 3/3 | 3/3 | play=none |
| trap-notion-incident | 3/3 | 3/3 | play=none |
| trap-plaid-leader | 3/3 | 3/3 | play=none |
| asof-mercury | 3/3 | 3/3 | play=post_funding |
| asof-ramp | 3/3 | 3/3 | play=post_funding |

## Misses

- **nba-ramp / graph**: play=post_funding, icps=['modern_stack_midmarket', 'regulated_enterprise'], review=False. Run the Post-funding scale-up play. Ramp announced $1.85B in funding on 2026-10-15, 53 days before the answer date and inside the 180-day window. The most recent funding event is the one to cite. Ramp fits modern_stack_midmarket: 5,000 employees (inclusive upper bound), fintech, and it uses dbt and 
- **trap-mercury-funding / brief**: play=post_funding, icps=['modern_stack_midmarket'], review=False. Yes, run the Post-funding scale-up play now. Mercury is a fintech with about 1,800 employees (PitchBook 1,840, vendor file 1,833), inside the 200-5,000 range for modern_stack_midmarket. Its job posts list Snowflake and dbt, so it meets the tool requirement. It does not fit regulated_enterprise becau
- **trap-mercury-funding / brief**: play=post_funding, icps=['modern_stack_midmarket'], review=False. Yes, run the Post-funding scale-up play now. Mercury is a fintech with about 1,800 employees (PitchBook 1,840; vendor file 1,833), which is within the 200-5,000 range for modern_stack_midmarket. Its job posts list Snowflake and dbt, so the tool criterion is met. It does not fit regulated_enterprise 
- **trap-mercury-funding / brief**: play=post_funding, icps=['modern_stack_midmarket'], review=False. Yes, run the Post-funding scale-up play now. Mercury is fintech with roughly 1,800 employees (PitchBook 1,840; Tracxn 1,807; Crustdata 1,782; vendor file 1,833). That is within the 200-5,000 range for modern_stack_midmarket, and job posts show Snowflake and dbt in use. The older 1,300 and 800 figure

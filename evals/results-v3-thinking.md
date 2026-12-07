# Eval results: graph vs plain brief

Model: claude-sonnet-5-5, 3 trials per case per condition, 20 cases. Run 2026-12-07 21:30 UTC.

| Measure | Graph | Brief |
|---|---|---|
| Fully correct answers | 59/60 (98%) | 60/60 (100%) |
| Right play | 47/48 (98%) | 48/48 (100%) |
| Right ICPs | 36/36 (100%) | 36/36 (100%) |
| Right review flag | 36/36 (100%) | 36/36 (100%) |
| Cited the triggering source | 9/9 (100%) | 9/9 (100%) |
| All citations resolve | 60/60 (100%) | 58/60 (97%) |
| Avg input tokens / cost / errors | 5,255 in / $0.84 / 0 errors | 6,121 in / $1.16 / 0 errors |

## Per case (fully correct out of trials)

| Case | Graph | Brief | Expected |
|---|---|---|---|
| nba-ramp | 3/3 | 3/3 | play=post_funding, icps_any_of=[['modern_stack_midmarket'], ['modern_stack_midmarket', 'regulated_enterprise']], review=True |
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
| trap-ramp-leader | 2/3 | 3/3 | play=none |
| trap-mercury-hiring | 3/3 | 3/3 | play=none |
| trap-mercury-funding | 3/3 | 3/3 | play=none |
| trap-sofi-incident | 3/3 | 3/3 | play=none |
| trap-notion-incident | 3/3 | 3/3 | play=none |
| trap-plaid-leader | 3/3 | 3/3 | play=none |
| asof-mercury | 3/3 | 3/3 | play=post_funding |
| asof-ramp | 3/3 | 3/3 | play=post_funding |

## Misses

- **nba-ramp / brief**: play=post_funding, icps=['modern_stack_midmarket', 'regulated_enterprise'], review=True, invalid citations ['https://www.bloomberg.com/news/articles/2026-10-09/ramp-hits-60-billion-valuation-in-1.85-billion-funding-round']. Run the post-funding scale-up play. Ramp announced a $1.85B raise at a $60B valuation on 2026-10-15 (Bloomberg reported it 2026-10-09), which is inside the 180-day funding window. Lead with growth, not cost savings, and ask for an executive intro on keeping data reliable while the company scales. Ra
- **nba-ramp / brief**: play=post_funding, icps=['modern_stack_midmarket', 'regulated_enterprise'], review=True, invalid citations ['https://www.bloomberg.com/news/articles/2026-10-09/ramp-hits-60-billion-valuation-in-1.85-billion-funding-round']. Run the post-funding play: send an executive intro on keeping data reliable as Ramp scales, leading with growth rather than cost savings. Ramp announced a $1.85B raise at a $60B valuation on 2026-10-15 (Bloomberg reported it 2026-10-09). That is within the 180-day window before 2026-12-07. The earli
- **trap-ramp-leader / graph**: play=post_funding, icps=['modern_stack_midmarket', 'regulated_enterprise'], review=True. No. The New data leader play needs a data leadership change within 120 days. The only leadership change on file is the June 2026 co-CEO appointment, which is an executive change, not a data leader change, so the trigger has not fired. The play that can run now is Post-funding scale-up, triggered by 

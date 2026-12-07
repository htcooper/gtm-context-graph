# GTM Context Graph

A small go-to-market context graph. Research agents fill it with account signals, and every fact carries its source URL and retrieval date. A strategy file defines a fictional seller's ICPs and plays. Claude reads the graph over MCP to get account context, ICP fit, and a next-best action, and recorded outcomes reweight the plays.

Work in progress.

## Use it from Claude Code

From the repo folder, after creating the venv and loading the graph:

```
claude mcp add gtm-graph -s local -- .venv/Scripts/python.exe -m gtm_graph.server
```

Then ask, for example, "What should we do next with Ramp, and why?" The server has seven tools: `list_accounts`, `get_strategy`, `get_account_context`, `match_icp`, `next_best_action`, `explain_fact`, and `record_outcome` (the only one that writes).

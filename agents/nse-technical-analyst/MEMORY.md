# NSE Technical Analyst Memory

## Inputs
- Upstream dependency: `nse-news-digest` latest run artifacts.
- Requires `headlines.json` and `nse_items.json` from digest run.

## Pattern Source
- Technical patterns are loaded from:
  - `patterns/workable_patterns.json`

## Key Constraint
- This agent is deterministic/code-driven (not free-form LLM reasoning) for repeatable daily reports.

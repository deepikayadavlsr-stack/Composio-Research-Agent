# Composio Research Agent

An agent that researches 100 SaaS/dev-tool APIs (the assignment's fixed list of
10 categories × 10 apps) and, for each one, works out: auth method, self-serve
vs. gated access, API surface (REST/GraphQL), whether an MCP server exists, and
a plain-language buildability verdict — with a confidence score attached to
every row. Output is a single self-contained `index.html` report.

## What it does

For each app, the agent sends one targeted query to Composio's hosted web
search tool and gets back a synthesized answer plus source citations. A
sentence-level, negation-aware keyword classifier then reads that answer to
fill in each field — there's no LLM in the classification step, just pattern
matching, which is why it's fast, free per app beyond the search call, and
fully inspectable. A confidence score reflects how cleanly the classifier
could extract auth/access/API-surface/MCP from the text, and results are
checkpointed to disk every 5 apps so a crash never loses more than that.

## Architecture

```
apps_data.py (100 apps, assignment category)
        │
        ▼
research_agent.py
  ├─ build_query()        one query per app
  ├─ Composio search       COMPOSIO_SEARCH_WEB tool (Exa-backed, no auth required)
  ├─ analyze()             sentence-level classifier → auth / access / surface / MCP
  ├─ confidence_score()    how cleanly each field was extracted
  └─ save_results()        checkpoints + finalizes → results.json
        │
        ▼
build_deliverable.py       reads results.json, computes headline/category stats,
                            fills deliverable_template.html
        │
        ▼
index.html                 the report (self-contained, no external deps)
```

`results.json` is the source of truth; `index.html` is always a generated
artifact of it. Don't hand-edit `index.html` — edit `deliverable_template.html`
(static content: prose, the manual spot-check table) or `build_deliverable.py`
(computed content: stats, the matrix rows, the category breakdown) and
regenerate.

## Running it

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create `.env` (see `.env.example`) with a Composio API key that has
**tool-execution** permission, not just read access:

```
COMPOSIO_API_KEY=your_key_here
```

Then:

```powershell
python research_agent.py       # ~2 min for 100 apps, writes/overwrites results.json
python build_deliverable.py    # regenerates index.html from results.json
```

`research_agent.py` is safe to re-run from scratch — it always processes all
100 apps and overwrites `results.json`. It is not incremental/resumable.

## Files

| File | Purpose |
|---|---|
| `apps_data.py` | The 100 apps and their assignment-given category (10 categories × 10 apps) |
| `research_agent.py` | The agent: query building, search, classification, confidence scoring, checkpointing |
| `results.json` | Raw output — one record per app, agent-derived where possible |
| `build_deliverable.py` | Computes headline stats, category breakdown, and the matrix's row data; renders `index.html` |
| `deliverable_template.html` | The report's static HTML/CSS/JS shell, including the hand-authored manual spot-check table |
| `index.html` | The generated report — open directly in a browser, no server needed |
| `test_api_key.py` | Standalone check that `COMPOSIO_API_KEY` has tool-execution rights |
| `main.py` | Empty stub from initial project scaffolding; not used by the pipeline |
| `requirements.txt` | `composio`, `requests`, `python-dotenv` |

## Known limitations

- **2 apps needed manual lookup.** WhatsApp Business and Meta Ads sit on
  Meta/Facebook developer-doc domains that reliably return HTTP 501 from
  Composio's search backend. Both are filled in by hand in `results.json`
  (status `"manual"`, not `"ok"`) and flagged "human-resolved" in the report's
  Matrix. `research_agent.py` bakes in this override (`MANUAL_OVERRIDES`) so a
  future full re-run won't silently lose them back to errors.
- **The Auth column is the primary method, not the exhaustive list.** Real
  APIs are usually multi-path (OAuth2 *and* a personal token *and* key-pair
  auth); the single-label classifier reports whichever the search answer leads
  with. Confirmed by the 10-app manual spot-check below — read every Auth chip
  as "primary," not "only."
- **Category is mapped, not inferred.** It comes straight from the
  assignment's fixed structure in `apps_data.py` (position 1–10 = CRM and
  Sales, 11–20 = Support and Helpdesk, … 91–100 = AI/Research/Media-native),
  not extracted from search results. An earlier version tried to infer it from
  the agent's answer text and got "Unknown" on 44% of apps — mapping it
  directly removed that failure mode entirely.
- **"Gated" and "MCP" verdicts are current-as-of-search-date, not evergreen.**
  Vendor MCP rollouts are moving weekly; verify before a real scoping decision.

## Verification

Two independent checks, both in `index.html`:

1. **Classifier bug hunt** (Section 04) — the first pass classified 95 of 98
   apps as "has an MCP server," which turned out to be a negation bug (the
   classifier matched "MCP" and "official" near each other, blind to phrases
   like "no official MCP server exists"). Fixed twice — the fix itself exposed
   a second, subtler negation gap in the same review. Full before/after
   numbers and two worked examples are in that section.
2. **Manual spot-check** (Section 05) — 10 apps checked by hand against their
   current docs:

   | Result | Count |
   |---|---:|
   | HIT | 1 |
   | PARTIAL | 8 |
   | MISS | 1 |

   The dominant failure mode is reductiveness, not wrongness — 8 of 10 needed
   an auth or API-surface correction because real auth is usually multi-path
   and the classifier flattens it to one label. The one outright MISS was
   Snowflake: the agent reported no MCP server when an official
   Snowflake-managed one exists.

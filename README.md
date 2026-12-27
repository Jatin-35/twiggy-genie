# Twiggy Genie

Order food in plain language, from Twiggy's own chat or from any MCP assistant. Built for India AI Open, Round 2.

- **Live app:** LIVE_URL
- **MCP endpoint:** LIVE_URL/mcp
- **Design and trade-offs:** [ARCHITECTURE.md](ARCHITECTURE.md)

## Get a test token

```bash
curl -X POST LIVE_URL/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

This creates a fresh user and returns `{"token": "..."}`. Send it to `/mcp` as `Authorization: Bearer <token>`.
Diets: `veg`, `jain`, `eggetarian`, `nonveg`. Allergens: `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`.

**Test login for the web app:** use "Create an account" with any email. No email is sent.

## Connect an MCP client

MCP Inspector: run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, enter the `/mcp` URL and add the
`Authorization` header.

Claude Desktop (the "Connect assistant" button in the app fills this in for you):

```json
{"mcpServers": {"twiggy": {"command": "npx",
  "args": ["-y", "mcp-remote", "LIVE_URL/mcp", "--header", "Authorization:${AUTH}"],
  "env": {"AUTH": "Bearer <token>"}}}}
```

## Run locally

Needs Python 3.11.

```bash
python -m venv .venv
.venv/Scripts/activate          # macOS and Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # set LLM_API_KEY, a Sarvam key
uvicorn app.main:app --port 8000
```

Open http://localhost:8000. The dataset is loaded on first start. API docs are at `/docs`.

```bash
pytest                                                     # no LLM key needed
python scripts/run_evals.py --url http://127.0.0.1:8000    # uses the LLM key
```

## Feature status

| Item | Status |
|---|---|
| M1 Auth and profile | Done |
| M2 Commerce API and order simulator | Done |
| M3 MCP server, 8 tools | Done |
| M4 Genie agent | Done |
| M5 Guardrails in code | Done |
| M6 Evals | EVAL_STATUS |
| Genie Guard: safety checks shown on each preview | Done |
| G1 Streaming with tool trace | Done |
| G2 Preference memory | Done, from past orders ("my usual") |
| G3 Live order tracking in chat | Done, over SSE |
| Bonus: voice in and out | Done in Chrome and Edge, uses the browser's speech API |
| Bonus: Hinglish | Done |
| Bonus: time-of-day suggestions | Done |
| Bonus: group orders, weather | Not built |

## Eval results

EVAL_RESULTS

## AI usage log

- **Claude Code (Claude Opus 5.6)** wrote most of the code, tests and docs in this repo, from my direction.
- I chose the Python stack and gave the direction.
- **At runtime** Genie uses `sarvam-105b` from Sarvam Token Factory.

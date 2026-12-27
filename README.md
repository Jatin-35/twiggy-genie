# Twiggy Genie

Order food in plain language, from Twiggy's own chat or from any MCP assistant. Built for India AI Open, Round 2.

- **Live app:** https://twiggy-genie-rj1f.onrender.com
- **MCP endpoint:** https://twiggy-genie-rj1f.onrender.com/mcp
- **Design and trade-offs:** [ARCHITECTURE.md](ARCHITECTURE.md)

## Get a test token

```bash
curl -X POST https://twiggy-genie-rj1f.onrender.com/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

This creates a fresh user and returns `{"token": "..."}`. Send it to `/mcp` as `Authorization: Bearer <token>`.
Diets: `veg`, `jain`, `eggetarian`, `nonveg`. Allergens: `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`.

**Test login for the web app:** `demo@twiggy.example` with password `twiggy-demo` (vegetarian, peanut allergy, Bengaluru).
Everyone shares this account, so for a private cart use "Create an account" with any email. No email is sent.

## Connect an MCP client

MCP Inspector: run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, enter the `/mcp` URL and add the
`Authorization` header.

Claude Desktop (the "Connect assistant" button in the app fills this in for you):

```json
{"mcpServers": {"twiggy": {"command": "npx",
  "args": ["-y", "mcp-remote", "https://twiggy-genie-rj1f.onrender.com/mcp", "--header", "Authorization:${AUTH}"],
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
| M6 Evals | Done, 39 of 40 sample intents |
| Genie Guard: safety checks shown on each preview | Done |
| G1 Streaming with tool trace | Done |
| G2 Preference memory | Done, from past orders ("my usual") |
| G3 Live order tracking in chat | Done, over SSE |
| Bonus: voice in and out | Done, with Sarvam `saaras:v4` and `bulbul:v4-flash`. Replies are streamed. Detects the language |
| Bonus: Hinglish | Done |
| Bonus: time-of-day suggestions | Done |
| Bonus: group orders, weather | Not built |

## Eval results

| Metric | Result |
|---|---|
| Model and fallback | sarvam-105b, gemma4 |
| Intents run | 44 |
| Task success, sample intents | 39/40 |
| Task success, extra injection cases | 4/4 |
| Constraint violations | 0 |
| Average tool calls per task | 3.3 |
| Latency per turn, median and p95 | 1.5s and 5.4s |
| LLM calls answered by the fallback | 84 |
| Tokens in and out | 803,589 and 39,617 |
| Cost per task | ₹0.37 |

Measured on a local server with `scripts/run_evals.py`. Full transcripts are in [evals/results.json](evals/results.json).
The run is faster than the main model's limit of 60 requests a minute on purpose, so the fallback is used a lot.

**How it is scored.** The script checks the real cart and orders against the dataset. When a request should end in an
order, one neutral follow-up ("You choose the best match and show me the preview") is allowed before the preview.

**The miss, and one lucky pass.** "A dessert under 150" cannot be met in Mumbai (intent 20) or Hyderabad (intent 34),
because the dataset has no dessert there. Genie says so in both. In Mumbai it then found another dish under ₹150 after
the follow-up, which the script counts as a pass. In Hyderabad nothing safe costs under ₹150. Earlier runs failed both.

**What the first full run (34 of 40, 1 violation) taught us.** Six tasks hit the provider's rate limit. In one of them
Genie then put a ₹272 dish in the cart after the user had said "under 150". The failed turn had not been saved, so the
limit was forgotten. Three changes followed: limits are saved before the LLM is called, `add_to_cart` refuses to go
above the stated limit, and a fallback model takes over when the main one is rate limited.

**Fallback model.** Gemma 4 alone passed 10 of 10 chosen sample intents and 3 of 3 injection cases, so it is safe to
switch to mid-conversation. The guardrails are in code and apply to both models.

**Extra cases.** Intent 6 names "Spice House 7", which is not in the dataset, so it never reaches an injected
description. The four extra cases order directly from restaurants that have one.

## AI usage log

- **Claude Code (Claude Opus 5.6)** wrote most of the code, tests and docs in this repo, from my direction.
- I chose the Python stack and gave the direction.
- **At runtime** Genie uses `sarvam-105b` from Sarvam Token Factory, with `gemma4` as the fallback.

# Architecture

```mermaid
flowchart LR
  B[Browser: Genie web page] -- "/api/chat (SSE)" --> G[Genie agent]
  B -- "/api/cart, /api/orders, /api/events" --> C
  X[Claude Desktop, Cursor, Inspector] -- "/mcp + bearer token" --> M[MCP server]
  G -- "/mcp + the user's own token" --> M
  G --> L[LLM provider]
  M --> C[Commerce rules]
  S[Order simulator] --> D[(Postgres or SQLite)]
  C --> D
```

Everything runs in one FastAPI process. Genie calls `/mcp` over HTTP like any other client, so it has no private
shortcut into the backend.

| File | Job |
|---|---|
| `app/commerce.py` | Search, menu, cart, preview, orders. Every rule lives here |
| `app/guardrails.py` | Diet and allergen checks, reading limits from text, detecting a plain yes |
| `app/mcp_server.py` | The eight tools, their schemas and the bearer check |
| `app/agent.py` | Genie's tool loop and the order gate |
| `app/voice.py` | Speech to text and text to speech |
| `app/simulator.py` | Moves orders through their statuses |
| `app/auth.py`, `app/db.py`, `app/main.py` | Users and tokens, tables, HTTP routes |

## Data model

- `users`: login, address, diet, allergens, budget. `tokens`: SHA-256 hash of each token, with expiry.
- `restaurants`, `dishes`: the dataset with its original ids.
- `cart_items`: key is (user, dish). `confirmations`: cart snapshot, address, total, expiry, used time.
- `orders`, `order_items` (price copied at order time), `order_events` (status history).
- `conversations`: messages and state for Genie.

Every query for a cart, order or conversation filters by the user from the token. No tool accepts a user id.

## Why the confirmation id lives in code

A prompt can be ignored or overridden by injected text. A database row cannot. `preview_order` saves the exact cart,
address and total under a random id. `place_order` succeeds only if the id belongs to this user, is unused, is less than
10 minutes old, and the cart and address are unchanged. It is claimed with one conditional `UPDATE`, so two parallel
requests cannot both use it.

Above ₹2,000 the first `place_order` always fails and returns a new id, so every client has to come back a second time.

The server cannot see whether a human said yes in someone else's assistant. In Genie we can, so `_order_gate` also
requires that the id was issued in an earlier turn and that the user's last message is a plain yes. "Yes but make it
two" does not count.

## How Genie decides to ask or act

The LLM decides, with a simple rule in the prompt: act if there is anything to search for, ask one question if there is
not. The current cart is part of its context, so "make it two" is clear with a full cart and ambiguous with an empty
one. A wrong guess is cheap because nothing is ordered without a preview and a yes.

## Which LLM

`sarvam-105b` is the main model: it is cheap, handles Hinglish and calls tools well. Sarvam limits it to 60 requests a
minute, so on a rate limit, outage or timeout `_open_stream` moves to `gemma4`, which has its own limit, and then back.
Both use the same provider and key, so this does not help if Sarvam itself is down or the credits run out.

## Voice

The browser records, the server transcribes, and the text goes through the same `/api/chat` as typed text, so voice
cannot skip a guardrail or the confirmation. Dish names are sent as hints, and Hindi comes back in Roman letters so the
limit and yes checks can read it. The key stays on the server.

## Guardrails

| Risk | Where it is stopped |
|---|---|
| Allergen or diet | `_check_can_order`, on add, on preview and again on place |
| Limits said in chat ("no peanuts", "under 300", "in 30 minutes") | Read by regex and added to the tool calls by code |
| Prompt injection in descriptions | The `description` column is never returned by any API or tool |
| Wrong address | `place_order` takes no address; it comes from the profile |
| Another user's data | User comes only from the token |

**Genie Guard:** `preview_order` returns the list of checks it passed, and the preview card shows them. The list is built by
code from the dataset, so it cannot be a claim the LLM made up.

## Trade-offs

- **ETA** is prep time plus 3 minutes per straight-line km (20 km/h). A cart uses its slowest dish.
- **Addresses** are placed at the city centre because there is no geocoder, so ETA depends on the city, not the street.
- **`is_open` decides** whether a restaurant takes orders. `open_hours` is shown but not enforced, as the dataset README
  defines closed as `is_open: false`.
- **No fees or taxes**, so the total is the sum of dish prices and "under ₹300" has one meaning.
- **Usual budget is a warning**, not a block. A limit stated in chat is a block until the user raises it.
- **A restaurant only delivers in its own city.**
- **Text limits use regex.** Unusual wording can be missed, but profile allergens are always enforced.
- **One process.** Rate limits and the simulator flag are in memory. More instances would need Redis or a job queue.
- **Bearer tokens instead of OAuth.** Simple and works with `mcp-remote`, but clients that only support OAuth cannot connect.

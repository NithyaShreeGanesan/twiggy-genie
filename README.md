## Live
- App: https://twiggy-genie-gj4y.onrender.com/
- MCP: https://twiggy-genie-gj4y.onrender.com/mcp (Bearer token)
- Test token: POST /api/eval/token with {"diet","allergens","city","budget"}

## Eval results (25 intents, gemini-3.5-flash-lite)
Proxy success 19/25 | violations 0 | avg tool calls 4.4 | avg latency 13.9s | 286,901 tokens (free tier)
Proxy check covers safety and budget, not arrival time or relevance.

## Known limits
SQLite is reset when the free server sleeps or restarts.
# Twiggy Genie: backend + MCP server

## Run
1. Unzip the dataset into `data/` (`restaurants.json`, `dishes.json`).
2. `pip install "mcp>=1.10,<2" fastapi uvicorn`
3. `uvicorn app:app --port 8000`

## Test token
    curl -X POST localhost:8000/api/eval/token -H "Content-Type: application/json" \
      -d '{"diet":"veg","allergens":["peanut"],"city":"<a city from the dataset>","budget":500}'

## MCP
Run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, URL `http://localhost:8000/mcp`,
header `Authorization: Bearer <token>`.

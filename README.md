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

# Architecture
Browser -> /api/chat (SSE) -> Genie -> /mcp (bearer token) -> rules -> SQLite + dataset

- Guardrails run in the tools, so every MCP client gets them.
- Restaurant descriptions are never returned to a model.
- place_order needs an unexpired, single-use id tied to the user and exact cart.
- Genie's LLM has no place_order tool; code places the order after the user says yes.
- Limits: chat memory is lost on restart; order status is time-based (1 stage per minute);
  external MCP clients set confirm_high_value themselves.

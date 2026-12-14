# AGENTS.md

## Cursor Cloud specific instructions

This is a monorepo of 10 independent lab projects for the Cloud.ru AI Agents platform. Each lab is self-contained with its own virtual environment and dependencies.

### Architecture overview

| Lab | Language | Package Manager | Run Command |
|-----|----------|----------------|-------------|
| lab1-mcp-finance-lab | Python 3.12 | uv | `uv run python src/server.py` (from lab1 root) |
| lab2-adk-agent | Python 3.12 | uv | `uv run python src/start_a2a.py` (requires `LLM_API_KEY`) |
| lab3-langchain-agent | Python 3.12 | uv | `uv run python src/start_a2a.py` (requires `LLM_API_KEY`) |
| lab4-smolagents-agent | Python 3.12 | uv | `uv run python src/start_a2a.py` (requires `LLM_API_KEY`) |
| lab5-crewai-agent | Python 3.12 | uv | `uv run python src/start_a2a.py` (requires `LLM_API_KEY`) |
| lab6-strands-agent | Python 3.12 | uv | `uv run python src/start_a2a.py` (requires `LLM_API_KEY`) |
| lab7-mattermost-bot-for-agents | Python 3.10+ | uv | `uv run python bot.py` (requires `MATTERMOST_URL`, `MATTERMOST_TOKEN`, `A2A_BASE_URL`) |
| lab8-telegram-bot-for-agents | Python 3.12 | uv | `uv run python main.py` (requires `TELEGRAM_BOT_TOKEN`) |
| lab9-mcp-finance-go | Go 1.21 | go modules | `go run ./cmd/server` |
| lab10-a2a-a2ui-renderer | TypeScript/React | npm | `npm start` (Node 18 required) |

### Key caveats

- **Node version**: `lab10` requires Node 18 (`source ~/.nvm/nvm.sh && nvm use 18`).
- **npm install flag**: `lab10` requires `npm install --legacy-peer-deps`.
- **LLM_MODEL format**: Agents normalize `LLM_MODEL` automatically (`ChatOpenAI` in `lab3` strips `hosted_vllm/` if present; `litellm`-backed agents in `lab2` and `lab4`–`lab6` prepend `hosted_vllm/` if absent).
- **Platform env contract**:
  - MCP: `MCP_SERVERS_JSON` (Streamable HTTP `/mcp`, default-deny `allowed_tools`) + `MCP_<ID>_API_KEY` or `MCP_<ID>_SERVICE_ACCOUNT_KEY_ID`/`_SECRET`.
  - LLM: `LLM_MODEL`, `LLM_API_BASE`, `LLM_API_KEY`, `LLM_AUTH_SCHEME` (`Bearer` or `Api-Key`), `LLM_TEMPERATURE`, `LLM_MAX_TOKENS`, `LLM_HEADERS_JSON`.
  - Runtime & probes: `PORT=8000`, `AGENT_URL` (fallback `URL_AGENT`), `/health/live` and `/health/ready`, non-root `uid=10001` with `HOME=/tmp`.
  - Observability: `ENABLE_OTEL`, `OTEL_ENDPOINT`, `OTEL_ENDPOINT_API_KEY`, `OTEL_AUTH_SCHEME`, `OTEL_PROJECT_NAME` / `EVOLUTION_PROJECT_ID`, `ENTITY_ID`.

### Running the full stack locally

1. Start `lab1` MCP server (or `lab9` Go MCP server) on port `8000`:
   `cd lab1-mcp-finance-lab && uv run python src/server.py`
2. Start an agent (e.g. `lab2` or `lab3`) on port `10003`:
   `cd lab3-langchain-agent && MCP_SERVERS_JSON='[{"name":"mcp-finance","id":"mcp-finance","url":"http://localhost:8000/mcp","allowed_tools":["loan_schedule_annuity"]}]' PORT=10003 uv run python src/start_a2a.py`
3. Start `lab10` frontend:
   `cd lab10-a2a-a2ui-renderer && npm start` (port `3000`, point Server URL to agent)

### Testing

- **lab1**: `PYTHONPATH=src uv run pytest test/` — 18/18 pass
- **lab2–lab8**: `python -m unittest discover -s test -v` inside each lab's environment/container
- **lab9**: `go test ./...` — all pass
- **lab10**: `npx react-scripts build` — succeeds

# AGENTS.md

See [CLAUDE.md](CLAUDE.md) for the conventions that apply to this repo.

Key rule: **use `uv` for ALL Python work** (install/run/test) — never bare
`python`, `pip`, or `venv`. Run the site-manager MCP server with:

```bash
uv run --project mcp_site_manager python -m mcp_site_manager
```

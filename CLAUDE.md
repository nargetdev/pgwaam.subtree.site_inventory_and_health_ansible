# CLAUDE.md — conventions for this repo

## Use `uv` for ALL Python work

Installing, running, testing — always go through [`uv`](https://docs.astral.sh/uv/).
**Never invoke bare `python`, `pip`, or `venv` directly.** Bare `python` will not
see this repo's dependencies and fails with `ModuleNotFoundError` (e.g. `No module
named 'mcp'`). `uv` resolves and provisions the right environment automatically.

### Run the site-manager MCP server

From the repo root (verified working):

```bash
uv run --project mcp_site_manager python -m mcp_site_manager   # stdio transport
```

`mcp_site_manager/` ships a `pyproject.toml` and a committed `uv.lock`, so
`uv run --project mcp_site_manager …` builds/syncs the locked environment before
running. Use `uv sync --project mcp_site_manager` if you want to provision it
without starting the server.

### Ad-hoc dependencies

Need a package for a one-off script? Don't `pip install` — pull it in inline:

```bash
uv run --with PKG python ...        # e.g. uv run --with rosbags python scripts/validate_ros2_image.py ...
```

### The daemon repo (`pi_runtime`)

The Pi-side daemon repo `pi_runtime` ships its own `uv.lock`. Use `uv run` /
`uv sync` there too — same convention, end to end.

## The system `ansible` CLI on the control node is broken

The control node's system-wide `ansible` cannot import its own package
(`ModuleNotFoundError: No module named 'ansible'`). **Do not rely on the bare
`ansible` / `ansible-playbook` / `ansible-inventory` on `PATH`.** Run all Ansible
tooling through a `uv`-managed environment that provides `ansible-core>=2.16`, and
point the MCP server's `PGWAAM_ANSIBLE_PLAYBOOK_BIN` / `PGWAAM_ANSIBLE_INVENTORY_BIN`
at that environment's binaries.

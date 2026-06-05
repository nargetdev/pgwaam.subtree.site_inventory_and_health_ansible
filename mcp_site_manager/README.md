# mcp_site_manager — site-manager control-plane MCP server

A [Model Context Protocol](https://modelcontextprotocol.io) server that fronts
this pgwaam Ansible repo, so a **site-manager agent** can drive provisioning,
healthchecks, and firmware by calling the *same* playbooks an operator runs from
the CLI. Built on the official MCP Python SDK (`mcp`, i.e. FastMCP from
`mcp.server.fastmcp`); stdio transport; every tool returns a structured JSON
result (`rc`, `ok`, per-host `counts`, a `stdout_tail`).

Each tool maps **1:1** onto a Make target / playbook, so behaviour through MCP
matches the proven CLI. Real end-to-end validation output is in
[`../docs/site-manager-mcp.md`](../docs/site-manager-mcp.md).

## Tools

### READ (safe — no mutation)
| Tool | Wraps | Notes |
| --- | --- | --- |
| `list_inventory()` | `ansible-inventory --list` | groups → hosts, counts |
| `describe_host(name)` | inventory hostvars | vars + group membership |
| `reachability(target=None)` | `reachability.yml` | optional `--limit <host/group>`; full sweep if omitted |
| `heartbeat_status(duration=20)` | `validate_heartbeat.yml` | MQTT GREEN/RED per provisioned Pi |
| `ros2_image_status(duration=15, require='frames')` | `validate_ros2_image.yml` | rmw_zenoh Image per camera Pi |
| `dependency_graph()` | `ansible-inventory --graph` | the `make graph` view |

### PROVISION (mutating — **default dry-run**)
| Tool | Wraps | Scope |
| --- | --- | --- |
| `provision_daemon(hosts, apply=False)` | `deploy_daemon.yml --limit <hosts>` | must be `raspberry_pi` members |
| `restart_daemon(hosts, apply=False)` | `restart_daemon.yml --limit <hosts>` | must be `raspberry_pi` members |

`apply=False` (the default) runs `ansible-playbook --check --diff` and returns
the dry-run plan. `apply=True` executes for real.

### FIRMWARE (mutating — **double-gated; greenfield**)
| Tool | Wraps | Scope |
| --- | --- | --- |
| `flash_firmware(device, image_ref, apply=False, confirm=None)` | `flash_firmware.yml` | single `esp32_camera` device |

The flash **mechanism is derived from the device's groups**:
- `xiao_eyes` (wifi XIAOs) → **OTA HTTP** (multipart POST to `http://<ip>/update`).
- `esp32_eth` (wired ESP32-S3 boards) → **esptool over USB**, delegated to a
  flash-host Pi that has the board cabled (`esptool_flash_host`, a not-yet-known
  site fact — the playbook asserts on it before any real flash).

No firmware was reflashed building this; only dry-run plans were exercised.

## Safety model (enforced in code — see `safety.py` / `inventory.py`)

1. **Default dry-run.** Every mutating tool defaults to `apply=False` →
   `--check --diff`. Only an explicit `apply=True` can change anything.
2. **Playbook allowlist.** Tools may only run the playbooks in
   `safety.ALLOWLIST`. There is no code path that runs an arbitrary playbook
   name or a raw shell command; the resolved path is also asserted to live
   inside `playbooks/`.
3. **Inventory-scoped `--limit`, never the whole fleet.** Targets are validated
   against the live inventory; fleet-wide tokens (`all`, `*`, `ungrouped`) are
   refused; provision targets must be members of `raspberry_pi`.
4. **Firmware double-gate.** `flash_firmware(apply=True)` additionally requires
   (a) a **single** in-scope `esp32_camera` device (never a group / the fleet),
   and (b) a `confirm` token equal to exactly `"FLASH <device>"`. The playbook
   re-asserts the same token as defence in depth.

Refused requests return a structured error envelope (`{"ok": false, "error":
..., "error_type": ...}`) — they never silently widen scope. See the validation
doc for live examples of all four refusals.

## Run it

> **Use `uv` for everything** (install/run/test) — never bare `python`/`pip`.
> See the repo-root [`CLAUDE.md`](../CLAUDE.md). Bare `python -m mcp_site_manager`
> fails with `ModuleNotFoundError: No module named 'mcp'`.

```bash
# needs python>=3.10 with `mcp`, plus a working `ansible-core>=2.16`
# uv builds/syncs the locked env (mcp_site_manager/uv.lock) automatically:
uv run --project mcp_site_manager python -m mcp_site_manager   # stdio transport
# or, via the repo Makefile (also uv-backed):
make mcp-site-manager
```

### Configuration (environment)
| Env var | Purpose | Default |
| --- | --- | --- |
| `PGWAAM_SITE_REPO` | the Ansible repo root | auto-detected (walks up to `ansible.cfg` + `inventory/hosts.yml`) |
| `PGWAAM_ANSIBLE_PLAYBOOK_BIN` | `ansible-playbook` to use | `ansible-playbook` on PATH |
| `PGWAAM_ANSIBLE_INVENTORY_BIN` | `ansible-inventory` to use | `ansible-inventory` on PATH |
| `PGWAAM_ANSIBLE_PYTHONPATH` | extra `PYTHONPATH` for Ansible subprocesses only | unset |
| `PGWAAM_ANSIBLE_TIMEOUT` | per-invocation timeout (s) | `180` |

`PGWAAM_ANSIBLE_PYTHONPATH` is for hosts where `ansible-core` lives in an
out-of-tree site-packages: it is prepended to the **Ansible subprocess**
environment only, so it never pollutes the server interpreter's own imports.

## MCP client config — connecting the site-manager agent

Any MCP client that speaks stdio can launch it. Example (Claude Desktop /
`mcp.json`-style `mcpServers` block):

```json
{
  "mcpServers": {
    "pgwaam-site-manager": {
      "command": "uv",
      "args": ["run", "--project", "mcp_site_manager", "python", "-m", "mcp_site_manager"],
      "cwd": "/path/to/pgwaam.subtree.site_inventory_and_health_ansible",
      "env": {
        "PGWAAM_SITE_REPO": "/path/to/pgwaam.subtree.site_inventory_and_health_ansible",
        "PGWAAM_ANSIBLE_PLAYBOOK_BIN": "/path/to/venv/bin/ansible-playbook",
        "PGWAAM_ANSIBLE_INVENTORY_BIN": "/path/to/venv/bin/ansible-inventory"
      }
    }
  }
}
```

Claude Code CLI equivalent:

```bash
claude mcp add pgwaam-site-manager \
  --env PGWAAM_SITE_REPO=/path/to/repo \
  -- uv run --project /path/to/repo/mcp_site_manager python -m mcp_site_manager
```

### Suggested agent operating procedure
1. Orient: `list_inventory`, `dependency_graph`, `describe_host`.
2. Check health: `reachability`, `heartbeat_status`, `ros2_image_status`.
3. **Plan before you change:** call a provision/firmware tool with `apply=False`,
   read the dry-run plan, and only then re-call with `apply=True` (and, for
   firmware, the exact `confirm` token).

## Validation harness

[`smoke_client.py`](smoke_client.py) is a self-contained stdio client that spawns
the server, lists tools, and exercises the read/provision/firmware/safety paths.
Run `uv run --project mcp_site_manager python -m mcp_site_manager.smoke_client`; its captured output is the source
of [`../docs/site-manager-mcp.md`](../docs/site-manager-mcp.md).

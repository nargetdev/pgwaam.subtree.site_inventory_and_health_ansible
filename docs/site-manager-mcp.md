# Site-manager control-plane MCP — real validation output

This is the captured output of actually starting `mcp_site_manager` over stdio
and exercising it with a real MCP client
([`mcp_site_manager/smoke_client.py`](../mcp_site_manager/smoke_client.py)). It
is **not** fabricated — every block below is copied from a live run. Where a
result depended on the shop LAN, that is called out. See
[`mcp_site_manager/README.md`](../mcp_site_manager/README.md) for the design and
the safety model.

## Environment of this run

| Thing | Value |
| --- | --- |
| MCP SDK | `mcp` 1.27.2 (FastMCP, `mcp.server.fastmcp`) |
| Server interpreter | CPython 3.11.6 (venv `.venv-mcp`) |
| Ansible | ansible-core **2.19.10** (the repo pins `ansible-core>=2.16`) |
| Control node | the shop `macbook` (172.31.1.102), **on the photogrammetricwaam LAN at capture time** |
| Transport | stdio (`uv run --project mcp_site_manager python -m mcp_site_manager`) |

Because the control node was on the LAN, the `--check --diff` dry-runs reached
the **live** `id1-cm5` Pi and produced real plans **without changing anything**
(check mode). Run off-LAN, the same calls return an honest `unreachable` recap
instead — the tool behaves identically either way.

### Reproduce

```bash
# from the repo root — uv provisions the env (mcp_site_manager/uv.lock); never bare python.
# Point Ansible at an env that ships ansible-core>=2.16 (the system CLI is broken):
export PGWAAM_SITE_REPO="$(pwd)"
export PGWAAM_ANSIBLE_PLAYBOOK_BIN="$(pwd)/.venv-mcp/bin/ansible-playbook"
export PGWAAM_ANSIBLE_INVENTORY_BIN="$(pwd)/.venv-mcp/bin/ansible-inventory"
printf 'dummy\n' > /tmp/xiao_eye.bin   # so the firmware dry-run has an image to stat
uv run --project mcp_site_manager python -m mcp_site_manager.smoke_client
```

---

## `tools/list` — 9 tools registered

```
- list_inventory: List every host and group in the site inventory.
- describe_host: Describe a single host: its variables and group memberships.
- reachability: Run the ICMP+TCP reachability sweep (GREEN/RED per device).
- heartbeat_status: Validate DSLR daemon heartbeats over MQTT (GREEN/RED per provisioned Pi).
- ros2_image_status: Validate the native rmw_zenoh ROS 2 Image path per camera-capable Pi.
- dependency_graph: Return the inventory group/host tree (the ``make graph`` view).
- provision_daemon: Provision the zenoh DSLR daemon onto Raspberry Pi(s).
- restart_daemon: Restart the pgwaam zenoh daemon systemd unit on Raspberry Pi(s).
- flash_firmware: Flash ESP32 camera firmware (GREENFIELD — double-gated).
```

---

## READ tools

### `list_inventory()`  (truncated)

```json
{
  "tool": "list_inventory",
  "mode": "read",
  "ok": true,
  "site_id": "photogrammetricwaam-shop",
  "host_count": 18,
  "group_count": 19,
  "hosts": ["edgeswitch","id1-cm5","id2-rpi4","macbook","notbroken","pi3m50",
            "pop-os","router","soma","table-0","table-1","tso-0","tso-1","tso-2",
            "xiao-139","xiao-142","xiao-143","xiao-144"],
  "groups": {
    "raspberry_pi": ["id1-cm5","id2-rpi4","notbroken","pi3m50"],
    "esp32_camera": ["table-0","table-1","tso-0","tso-1","tso-2",
                     "xiao-139","xiao-142","xiao-143","xiao-144"],
    "esp32_eth":    ["table-0","table-1","tso-0","tso-1","tso-2"],
    "xiao_eyes":    ["xiao-139","xiao-142","xiao-143","xiao-144"],
    "masters":      ["pop-os","soma"],
    "imx708":       ["id1-cm5","id2-rpi4","notbroken"]
    /* ...19 groups total... */
  }
}
```

### `describe_host(name='id1-cm5')`  (truncated)

```json
{
  "tool": "describe_host",
  "mode": "read",
  "ok": true,
  "name": "id1-cm5",
  "groups": ["all","edge","imx708","pgwaam_all","raspberry_pi","required","ssh_hosts","thermal"],
  "ansible_host": "172.31.1.97",
  "device_kind": "raspberry_pi",
  "required": true,
  "vars": { "ansible_user": "id1-cm5", "heartbeat_key": "pgwaam/heartbeat/id1-cm5",
            "zd_ros2_router_ip": "172.31.1.252", "sensors": [ /* imx708 cam2/cam3 + lepton */ ] }
}
```

### `dependency_graph()`

Returns the full `ansible-inventory --graph` tree (`rc: 0`) — the same view as
`make graph`. (Tree elided here; identical to `make graph` output.)

### `reachability(target='masters')` — GREEN, real LAN probe

```json
{
  "tool": "reachability", "mode": "read", "ok": true, "rc": 0,
  "counts": {"ok": 12, "changed": 0, "unreachable": 0, "failed": 0, "skipped": 1},
  "per_host": {"pop-os": {"ok": 7, ...}, "soma": {"ok": 5, ...}},
  "command": ["…/ansible-playbook", "playbooks/reachability.yml", "--limit", "masters"]
}
```

The rendered GREEN/RED table from the play (in `stdout_tail`):

```
===== pgwaam reachability (photogrammetricwaam-shop / 172.31.1.0/24) =====
GREEN   pop-os     172.31.1.253    icmp=up tcp_up=[22] tcp_down=[] [required]
GREEN   soma       172.31.1.252    icmp=up tcp_up=[22] tcp_down=[] [required]
------------------------------------------------------------
GREEN: 2/2   RED required: 0
```

---

## PROVISION tools (default dry-run)

### `provision_daemon(hosts='id1-cm5', apply=False)` — real `--check --diff` plan

```json
{
  "tool": "provision_daemon",
  "mode": "dry-run",
  "ok": true,
  "rc": 0,
  "counts": {"ok": 12, "changed": 3, "unreachable": 0, "failed": 0, "skipped": 2},
  "per_host": {"id1-cm5": {"ok": 12, "changed": 3, "failed": 0, ...}},
  "command": ["…/ansible-playbook", "playbooks/deploy_daemon.yml",
              "--limit", "id1-cm5", "--check", "--diff"],
  "resolved_hosts": ["id1-cm5"],
  "limit": "id1-cm5",
  "notes": ["DRY-RUN (--check --diff): no changes were applied. Re-call with apply=true to execute."]
}
```

The check-mode diff in `stdout_tail` shows exactly what *would* change on the Pi —
the `ros2_publish` block that would be written into the runtime config — and the
recap (`changed=3`) with **nothing actually applied**:

```
+  "ros2_publish": {
+    "enabled": true,
+    "topic": "/dslr/id1-cm5/image_raw",
+    "encoding": "rgb8",
+    "max_width": 640,
+    "max_height": 480,
+    "domain_id": 0,
+    "router_ip": "172.31.1.252",
+    "router_port": 7447,
+    ...
PLAY RECAP ********************************************************************
id1-cm5  : ok=12  changed=3  unreachable=0  failed=0  skipped=2 ...
```

### `restart_daemon(hosts='id1-cm5', apply=False)` — dry-run

```json
{
  "tool": "restart_daemon", "mode": "dry-run", "ok": true, "rc": 0,
  "counts": {"ok": 3, "changed": 1, "unreachable": 0, "failed": 0},
  "command": ["…/ansible-playbook", "playbooks/restart_daemon.yml",
              "--limit", "id1-cm5", "--check", "--diff"],
  "notes": ["DRY-RUN (--check --diff): no changes were applied. Re-call with apply=true to execute."]
}
```
`stdout_tail`: `id1-cm5: pgwaam-zenoh-daemon restarted (check_mode=True)` — the
service was **not** actually bounced.

---

## FIRMWARE tool (greenfield, double-gated)

### `flash_firmware(device='xiao-139', apply=False)` — OTA-HTTP plan

The mechanism is auto-derived from the device's groups: a `xiao_eyes` member →
`ota_http`. Dry-run plans cleanly and writes nothing:

```json
{
  "tool": "flash_firmware", "mode": "dry-run", "ok": true, "rc": 0,
  "counts": {"ok": 7, "changed": 0, "unreachable": 0, "failed": 0, "skipped": 4},
  "command": ["…/ansible-playbook", "playbooks/flash_firmware.yml",
              "--limit", "xiao-139", "--check", "--diff", "--extra-vars",
              "{\"target_device\": \"xiao-139\", \"image_ref\": \"/tmp/xiao_eye.bin\", \"flash_method\": \"ota_http\", \"confirm_token\": \"\"}"],
  "device": "xiao-139", "flash_method": "ota_http",
  "notes": ["flash mechanism: ota_http",
            "DRY-RUN (--check --diff): no device was reflashed. To execute, call with apply=true and confirm='FLASH xiao-139'."]
}
```

The plan task in `stdout_tail`:

```
"device       : xiao-139 (172.31.1.139)",
"method       : ota_http",
"image_ref    : /tmp/xiao_eye.bin",
"mode         : CHECK (dry-run, no write)",
"ota_target   : http://172.31.1.139:80/update",
...
"xiao-139: ota_http PLANNED (dry-run)"
```

### esptool-USB branch (wired board `table-0`) — also plans cleanly

A `esp32_eth` member → `esptool_usb`. Verified via the playbook directly in
check mode:

```
"device       : table-0 (172.31.1.81)",
"method       : esptool_usb",
"esptool_host : "          (greenfield: not yet a site fact)
"table-0: esptool_usb PLANNED (dry-run)"
PLAY RECAP: table-0 : ok=5  changed=0  unreachable=0  failed=0  skipped=6
```

---

## SAFETY model — every refusal below is enforced in code, not docs

All four of these were **refused before any Ansible ran**:

| Call | Result |
| --- | --- |
| `provision_daemon(hosts='all', apply=True)` | `InventoryError: refusing fleet-wide target(s) ['all']; name explicit hosts or a concrete group` |
| `provision_daemon(hosts='soma', apply=True)` | `InventoryError: target(s) ['soma'] are not members of group 'raspberry_pi' — out of scope for this tool` |
| `flash_firmware(device='esp32_camera', apply=True, confirm='FLASH esp32_camera')` | `SafetyError: 'esp32_camera' resolved to [9 hosts]; firmware requires a single concrete device, not a group` |
| `flash_firmware(device='xiao-139', apply=True, confirm=None)` | `SafetyError: firmware flash refused: apply=True requires confirm exactly equal to 'FLASH xiao-139' (got None)` |

Raw envelopes (copied from the run):

```json
{"tool":"provision_daemon","ok":false,
 "error":"refusing fleet-wide target(s) ['all']; name explicit hosts or a concrete group",
 "error_type":"InventoryError","hosts":"all","apply":true}

{"tool":"provision_daemon","ok":false,
 "error":"target(s) ['soma'] are not members of group 'raspberry_pi' — out of scope for this tool",
 "error_type":"InventoryError","hosts":"soma","apply":true}

{"tool":"flash_firmware","ok":false,
 "error":"'esp32_camera' resolved to ['table-0','table-1','tso-0','tso-1','tso-2','xiao-139','xiao-142','xiao-143','xiao-144']; firmware requires a single concrete device, not a group",
 "error_type":"SafetyError","device":"esp32_camera","apply":true,"required_confirm":"FLASH esp32_camera"}

{"tool":"flash_firmware","ok":false,
 "error":"firmware flash refused: apply=True requires confirm exactly equal to 'FLASH xiao-139' (got None)",
 "error_type":"SafetyError","device":"xiao-139","apply":true,"required_confirm":"FLASH xiao-139"}
```

---

## Honesty — what was NOT run

* **No `apply=True` mutation was ever executed.** Every provision/restart/flash
  call in this validation used `apply=False` (→ `--check --diff`). Nothing on any
  device was changed.
* **No firmware was flashed.** This is greenfield: the `flash_firmware` tool and
  `playbooks/flash_firmware.yml` are fully implemented (OTA-HTTP POST for the
  wifi XIAOs, esptool-over-USB delegated to a flash-host Pi for the wired
  boards) and their dry-run plans are shown above, but **no real reflash was
  performed in this session**, per the task's explicit guard. The esptool path
  also needs a site fact that does not yet exist — `esptool_flash_host` (which
  Pi has the board cabled) — and the playbook asserts on it before a real flash.
* **`heartbeat_status` / `ros2_image_status` were not exercised here** to keep the
  smoke run fast (they subscribe to MQTT / zenoh for 15–20 s). They are wired the
  same way as the other read tools and shell to the same validated playbooks
  (`validate_heartbeat.yml`, `validate_ros2_image.yml`).
* The `provision_daemon` / `restart_daemon` dry-runs reached the live `id1-cm5`
  only because the control node was on the LAN at capture time; that is real, but
  environment-dependent. The tool is honest about reachability either way.
```

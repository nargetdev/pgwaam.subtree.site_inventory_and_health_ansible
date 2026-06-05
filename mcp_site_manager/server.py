"""The site-manager control-plane MCP server.

Each tool maps 1:1 onto a Make target / playbook in the pgwaam Ansible repo so
the behaviour an agent gets through MCP matches the proven CLI exactly. Read
tools are safe; provision tools default to a dry-run (``--check --diff``); the
firmware tool is double-gated. All of that is enforced in code (see
``safety.py`` / ``inventory.py``), not just documented.

Transport is stdio; run with ``python -m mcp_site_manager``.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from .ansible_runner import AnsibleResult, run_ansible
from .config import ServerConfig, load_config
from .inventory import (
    Inventory,
    InventoryError,
    load_inventory,
    normalize_targets,
    validate_targets,
)
from .safety import (
    SafetyError,
    check_firmware_gate,
    firmware_confirm_token,
    get_playbook,
    playbook_path,
)

# Resolved once at import; pure env/path resolution, no side effects on devices.
CFG: ServerConfig = load_config()

mcp = FastMCP(
    "pgwaam-site-manager",
    instructions=(
        "Control-plane for the photogrammetricwaam shop. Read tools "
        "(list_inventory, describe_host, reachability, heartbeat_status, "
        "ros2_image_status, dependency_graph) are side-effect free. Mutating "
        "tools (provision_daemon, restart_daemon, flash_firmware) DEFAULT TO A "
        "DRY-RUN: call them with apply=false first to see the plan, then "
        "apply=true to execute. flash_firmware additionally needs a confirm "
        "token and a single in-scope esp32_camera device."
    ),
)


# ---------------------------------------------------------------------------
# Result envelopes — every tool returns a JSON-serialisable dict.
# ---------------------------------------------------------------------------
def _playbook_rel(pb_path: Path) -> str:
    try:
        return str(pb_path.relative_to(CFG.repo_root))
    except ValueError:
        return str(pb_path)


def _ansible_envelope(
    tool: str,
    mode: str,
    result: AnsibleResult,
    **extra: Any,
) -> dict:
    """Wrap an AnsibleResult with tool-level metadata."""
    env: dict[str, Any] = {
        "tool": tool,
        "mode": mode,  # read | dry-run | apply
        "ok": result.ok,
        "rc": result.rc,
        "timed_out": result.timed_out,
        "counts": result.counts,
        "per_host": result.per_host,
        "command": result.command,
        "stdout_tail": result.stdout_tail,
        "stderr_tail": result.stderr_tail,
        "notes": result.notes,
    }
    env.update(extra)
    return env


def _error(tool: str, exc: Exception, **extra: Any) -> dict:
    """Uniform error envelope for refused / failed requests."""
    env = {
        "tool": tool,
        "ok": False,
        "error": str(exc),
        "error_type": type(exc).__name__,
    }
    env.update(extra)
    return env


def _build_playbook_argv(
    pb_path: Path,
    *,
    limit: str | None = None,
    apply: bool,
    extra_vars: dict[str, Any] | None = None,
) -> list[str]:
    """Construct an ``ansible-playbook`` argv.

    ``apply=False`` => append ``--check --diff`` (Ansible no-op planning mode).
    """
    argv = [CFG.ansible_playbook, _playbook_rel(pb_path)]
    if limit:
        argv += ["--limit", limit]
    if not apply:
        argv += ["--check", "--diff"]
    if extra_vars:
        argv += ["--extra-vars", json.dumps(extra_vars)]
    return argv


# ===========================================================================
# READ TOOLS (safe, no mutation)
# ===========================================================================
@mcp.tool()
def list_inventory() -> dict:
    """List every host and group in the site inventory.

    Returns the group->hosts map, the flat host list, and counts. Backed by
    ``ansible-inventory --list`` (the exact view a playbook sees).
    """
    try:
        inv = load_inventory(CFG)
    except InventoryError as exc:
        return _error("list_inventory", exc)
    return {
        "tool": "list_inventory",
        "mode": "read",
        "ok": True,
        "site_id": inv.hostvars.get(inv.hosts[0], {}).get("site_id")
        if inv.hosts
        else None,
        "host_count": len(inv.hosts),
        "group_count": len(inv.group_names),
        "hosts": inv.hosts,
        "groups": {g: inv.members_of(g) for g in inv.group_names},
    }


@mcp.tool()
def describe_host(name: str) -> dict:
    """Describe a single host: its variables and group memberships.

    ``name`` must be a host in the inventory.
    """
    try:
        inv = load_inventory(CFG)
        if not inv.is_host(name):
            raise InventoryError(
                f"'{name}' is not a known host; see list_inventory()"
            )
    except InventoryError as exc:
        return _error("describe_host", exc, name=name)

    hostvars = inv.hostvars.get(name, {})
    return {
        "tool": "describe_host",
        "mode": "read",
        "ok": True,
        "name": name,
        "groups": inv.groups_of(name),
        "ansible_host": hostvars.get("ansible_host"),
        "device_kind": hostvars.get("device_kind") or hostvars.get("device_role"),
        "required": hostvars.get("required"),
        "vars": hostvars,
    }


@mcp.tool()
def reachability(target: str | None = None) -> dict:
    """Run the ICMP+TCP reachability sweep (GREEN/RED per device).

    ``target`` optionally limits the sweep to a host or group (``--limit``); omit
    it to probe the whole inventory. Read-only (runs from the control node).
    """
    pb = playbook_path(CFG, "reachability")
    limit: str | None = None
    if target:
        try:
            inv = load_inventory(CFG)
            if not (inv.is_host(target) or inv.is_group(target)):
                raise InventoryError(
                    f"'{target}' is not a known host or group"
                )
            limit = target
        except InventoryError as exc:
            return _error("reachability", exc, target=target)

    argv = _build_playbook_argv(pb, limit=limit, apply=True)  # read-only play
    result = run_ansible(CFG, argv)
    return _ansible_envelope("reachability", "read", result, target=target)


@mcp.tool()
def heartbeat_status(duration: int = 20) -> dict:
    """Validate DSLR daemon heartbeats over MQTT (GREEN/RED per provisioned Pi).

    ``duration`` is how long (seconds) to subscribe before scoring. Read-only.
    """
    pb = playbook_path(CFG, "validate_heartbeat")
    argv = _build_playbook_argv(
        pb, apply=True, extra_vars={"duration": int(duration)}
    )
    result = run_ansible(CFG, argv, timeout_s=int(duration) + 60)
    return _ansible_envelope("heartbeat_status", "read", result, duration=duration)


@mcp.tool()
def ros2_image_status(duration: int = 15, require: str = "frames") -> dict:
    """Validate the native rmw_zenoh ROS 2 Image path per camera-capable Pi.

    ``require='frames'`` (default) marks a quiet topic RED; ``require='discovery'``
    accepts a merely-declared publisher as GREEN. Read-only (plain-zenoh subscribe).
    """
    if require not in ("frames", "discovery"):
        return _error(
            "ros2_image_status",
            ValueError("require must be 'frames' or 'discovery'"),
        )
    pb = playbook_path(CFG, "validate_ros2_image")
    argv = _build_playbook_argv(
        pb,
        apply=True,
        extra_vars={"duration": int(duration), "require": require},
    )
    result = run_ansible(CFG, argv, timeout_s=int(duration) + 60)
    return _ansible_envelope(
        "ros2_image_status", "read", result, duration=duration, require=require
    )


@mcp.tool()
def dependency_graph() -> dict:
    """Return the inventory group/host tree (the ``make graph`` view).

    Backed by ``ansible-inventory --graph``. Read-only.
    """
    try:
        proc = subprocess.run(
            [CFG.ansible_inventory, "--graph"],
            cwd=str(CFG.repo_root),
            env=CFG.subprocess_env,
            capture_output=True,
            text=True,
            timeout=CFG.default_timeout_s,
            check=False,
        )
    except FileNotFoundError as exc:
        return _error("dependency_graph", exc)
    return {
        "tool": "dependency_graph",
        "mode": "read",
        "ok": proc.returncode == 0,
        "rc": proc.returncode,
        "command": [CFG.ansible_inventory, "--graph"],
        "graph": proc.stdout,
        "stderr_tail": proc.stderr[-2000:],
    }


# ===========================================================================
# PROVISION TOOLS (mutating; default dry-run)
# ===========================================================================
def _provision_like(
    tool: str,
    playbook_key: str,
    hosts: str | list[str],
    apply: bool,
    extra_vars: dict[str, Any] | None = None,
) -> dict:
    """Shared body for deploy/restart: validate scope, build argv, run."""
    pb_meta = get_playbook(playbook_key)
    try:
        inv = load_inventory(CFG)
        targets = normalize_targets(hosts)
        resolved = validate_targets(
            inv, targets, within_group=pb_meta.scope_group
        )
    except (InventoryError, SafetyError) as exc:
        return _error(tool, exc, hosts=hosts, apply=apply)

    pb = playbook_path(CFG, playbook_key)
    limit = ":".join(targets)  # Ansible accepts host1:host2 limit patterns
    argv = _build_playbook_argv(
        pb, limit=limit, apply=apply, extra_vars=extra_vars
    )
    result = run_ansible(CFG, argv)
    mode = "apply" if apply else "dry-run"
    notes = list(result.notes)
    if not apply:
        notes.append(
            "DRY-RUN (--check --diff): no changes were applied. Re-call with "
            "apply=true to execute."
        )
    result.notes = notes
    return _ansible_envelope(
        tool,
        mode,
        result,
        requested=hosts,
        resolved_hosts=resolved,
        limit=limit,
    )


@mcp.tool()
def provision_daemon(hosts: str | list[str], apply: bool = False) -> dict:
    """Provision the zenoh DSLR daemon onto Raspberry Pi(s).

    Maps to ``deploy_daemon.yml --limit <hosts>``. ``hosts`` is a host name, a
    group name, or a list — every target MUST be a member of the
    ``raspberry_pi`` group. DEFAULTS TO A DRY-RUN: ``apply=false`` runs
    ``--check --diff`` and returns the plan; ``apply=true`` executes for real.
    """
    return _provision_like("provision_daemon", "deploy_daemon", hosts, apply)


@mcp.tool()
def restart_daemon(hosts: str | list[str], apply: bool = False) -> dict:
    """Restart the pgwaam zenoh daemon systemd unit on Raspberry Pi(s).

    Maps to ``restart_daemon.yml --limit <hosts>`` (scoped to ``raspberry_pi``).
    DEFAULTS TO A DRY-RUN; pass ``apply=true`` to actually restart the service.
    """
    return _provision_like("restart_daemon", "restart_daemon", hosts, apply)


# ===========================================================================
# FIRMWARE TOOL (mutating; double-gated; greenfield)
# ===========================================================================
def _firmware_method(inv: Inventory, device: str) -> str:
    """Pick the flash mechanism from the device's inventory groups.

    Wired XIAO/eth boards (``esp32_eth``) flash via esptool over a host Pi's USB;
    the wifi XIAO eyes (``xiao_eyes``) flash via OTA HTTP. Both are members of
    ``esp32_camera``.
    """
    groups = set(inv.groups_of(device))
    if "xiao_eyes" in groups:
        return "ota_http"
    if "esp32_eth" in groups:
        return "esptool_usb"
    # Unknown esp32 sub-kind: default to the safest (OTA, no physical access).
    return "ota_http"


@mcp.tool()
def flash_firmware(
    device: str,
    image_ref: str,
    apply: bool = False,
    confirm: str | None = None,
) -> dict:
    """Flash ESP32 camera firmware (GREENFIELD — double-gated).

    ``device`` MUST be a single host in the ``esp32_camera`` group (never a
    group, never the fleet). ``image_ref`` is the firmware artifact (path/URL).

    Safety: DEFAULTS TO A DRY-RUN. ``apply=false`` returns the plan via
    ``--check --diff`` and changes nothing. ``apply=true`` additionally requires
    ``confirm`` to equal exactly ``"FLASH <device>"`` and a single in-scope
    device. The mechanism (esptool-over-USB for wired boards, OTA HTTP for the
    wifi XIAOs) is derived from the device's groups.
    """
    tool = "flash_firmware"
    try:
        inv = load_inventory(CFG)
        targets = normalize_targets(device)
        if len(targets) != 1:
            raise SafetyError(
                f"firmware flash takes exactly one device, got {targets}"
            )
        # Single device, must be inside esp32_camera (rejects groups & fleet).
        resolved = validate_targets(
            inv, targets, within_group="esp32_camera"
        )
        if len(resolved) != 1:
            raise SafetyError(
                f"'{device}' resolved to {resolved}; firmware requires a single "
                "concrete device, not a group"
            )
        dev = resolved[0]
        check_firmware_gate(dev, apply=apply, confirm=confirm)
    except (InventoryError, SafetyError) as exc:
        return _error(
            tool,
            exc,
            device=device,
            apply=apply,
            required_confirm=firmware_confirm_token(
                normalize_targets(device)[0]
            )
            if normalize_targets(device)
            else None,
        )

    method = _firmware_method(inv, dev)
    pb = playbook_path(CFG, "flash_firmware")
    extra_vars = {
        "target_device": dev,
        "image_ref": image_ref,
        "flash_method": method,
        # The playbook also asserts this token (defence in depth).
        "confirm_token": confirm or "",
    }
    argv = _build_playbook_argv(pb, limit=dev, apply=apply, extra_vars=extra_vars)
    result = run_ansible(CFG, argv)
    mode = "apply" if apply else "dry-run"
    notes = list(result.notes)
    notes.append(f"flash mechanism: {method}")
    if not apply:
        notes.append(
            "DRY-RUN (--check --diff): no device was reflashed. To execute, "
            f"call with apply=true and confirm={firmware_confirm_token(dev)!r}."
        )
    result.notes = notes
    return _ansible_envelope(
        tool,
        mode,
        result,
        device=dev,
        image_ref=image_ref,
        flash_method=method,
    )


def get_server() -> FastMCP:
    """Accessor for the configured FastMCP instance (used by __main__)."""
    return mcp

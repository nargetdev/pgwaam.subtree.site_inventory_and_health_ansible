#!/usr/bin/env python3
"""Generate an Ansible inventory from the pgwaam edge-devices.toml.

The TOML at ``edge-devices.toml`` is the single source of truth for the
photogrammetric-WAAM shop. It lives (with real MACs) in ``$PGWAAM_STATE_DIR``
and ships redacted as a gitignored template under ``inventory_prior/``.

IPs are *derived*, never hardcoded:

    lan_ip = "<first three octets of subnet>.<octet>"

so a device on ``172.31.1.0/24`` with ``octet = 96`` resolves to
``172.31.1.96``. This script performs that derivation and emits a static
YAML inventory (``inventory/hosts.yml``) plus matching ``group_vars`` so the
generated artifact is fully reproducible from the TOML.

Usage:
    generate_inventory.py [--toml PATH] [--out PATH]

Resolution order for the TOML (first that exists wins):
    1. --toml argument
    2. $PGWAAM_STATE_DIR/edge-devices.toml
    3. ~/pgwaam.state/edge-devices.toml         (default state dir)
    4. inventory_prior/edge-devices.toml        (redacted template)
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import sys
from pathlib import Path

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    sys.exit("error: Python 3.11+ (tomllib) required to read the TOML")

REPO_ROOT = Path(__file__).resolve().parent.parent


def find_toml(explicit: str | None) -> Path:
    """Return the first existing candidate TOML path."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    state_dir = os.environ.get("PGWAAM_STATE_DIR")
    if state_dir:
        candidates.append(Path(state_dir).expanduser() / "edge-devices.toml")
    candidates.append(Path("~/pgwaam.state/edge-devices.toml").expanduser())
    candidates.append(REPO_ROOT / "inventory_prior" / "edge-devices.toml")
    for c in candidates:
        if c.is_file():
            return c
    sys.exit(
        "error: could not find edge-devices.toml; tried:\n  "
        + "\n  ".join(str(c) for c in candidates)
    )


def derive_ip(subnet: str, octet: int) -> str:
    """Derive a host IP as <first three octets of subnet>.<octet>."""
    net = ipaddress.ip_network(subnet, strict=False)
    base = str(net.network_address).rsplit(".", 1)[0]
    return f"{base}.{octet}"


# Map a device "role" (special) or "kind" (edge) to a coarse role bucket and
# the set of role-based groups it should join.
ROLE_GROUPS = {
    "subnet_router": "routers",
    "managed_switch": "switches",
    "dev_workstation": "dev",
    "arch_ros_master": "masters",
    "system76_ros_master": "masters",
}


def reachability_ports(*, ssh_user: str | None, kind: str, sensors: list[dict]) -> list[int]:
    """Decide which TCP ports prove a device is 'up' for the basic check.

    - SSH-capable hosts  -> 22 (also covered by the ansible ping module)
    - ESP32 cameras      -> 81 (MJPEG http server)
    - other (headless Pi without ssh) -> its sensor stream ports
    """
    if ssh_user:
        return [22]
    if kind == "esp32_camera":
        return [81]
    ports = sorted({s["port"] for s in sensors if "port" in s})
    return ports


def build(data: dict) -> dict:
    subnet = data["network"]["subnet"]
    site_id = data.get("site_id", "pgwaam")

    hosts: dict[str, dict] = {}
    # group name -> set of host names
    groups: dict[str, set[str]] = {}

    def add(group: str, host: str) -> None:
        groups.setdefault(group, set()).add(host)

    # ---- special machines (infra / masters / dev) ----------------------
    for sp in data.get("special", []):
        name = sp["name"]
        role = sp["role"]
        ssh_user = sp.get("ssh_user")
        hv: dict = {
            "ansible_host": derive_ip(subnet, sp["octet"]),
            "octet": sp["octet"],
            "device_role": role,
            "device_class": "special",
            "required": True,
            "reachability_tcp_ports": reachability_ports(
                ssh_user=ssh_user, kind=role, sensors=[]
            ),
        }
        if ssh_user:
            hv["ansible_user"] = ssh_user
        if sp.get("secret"):
            hv["credential_ref"] = sp["secret"]
        if "intended_octet" in sp:
            hv["intended_octet"] = sp["intended_octet"]
        hosts[name] = hv
        add("special", name)
        if role in ROLE_GROUPS:
            add(ROLE_GROUPS[role], name)
        # network-device roles get a marker for connection plugin choice
        if role in ("subnet_router", "managed_switch"):
            add("network_devices", name)

    # ---- network services hosted on a master ---------------------------
    services_by_host: dict[str, list[dict]] = {}
    for svc in data.get("service", []):
        services_by_host.setdefault(svc["host"], []).append(
            {
                "service_id": svc["service_id"],
                "kind": svc["kind"],
                "label": svc.get("label", svc["service_id"]),
                "port": svc.get("port"),
                "endpoint_path": svc.get("endpoint_path"),
                "required": svc.get("required", False),
            }
        )
    for host, svcs in services_by_host.items():
        if host in hosts:
            hosts[host]["services"] = svcs

    # ---- edge devices --------------------------------------------------
    for edge in data.get("edge", []):
        name = edge["name"]
        kind = edge["kind"]
        ssh_user = edge.get("ssh_user")
        sensors = [dict(s) for s in edge.get("sensors", [])]
        # `ansible_host` in the TOML overrides the derived <subnet>.<octet> IP.
        # Used when a device is reached by a name rather than its lease IP
        # (e.g. imx-96 answers as notbroken.local, not its derived .96 address).
        host_override = edge.get("ansible_host")
        hv = {
            "ansible_host": host_override or derive_ip(subnet, edge["octet"]),
            "octet": edge["octet"],
            "device_kind": kind,
            "device_class": "edge",
            "required": edge.get("required", False),
            "heartbeat_key": edge.get("heartbeat_key"),
            "reachability_tcp_ports": reachability_ports(
                ssh_user=ssh_user, kind=kind, sensors=sensors
            ),
        }
        if ssh_user:
            hv["ansible_user"] = ssh_user
        if "heartbeat_transport" in edge:
            hv["heartbeat_transport"] = edge["heartbeat_transport"]
        if sensors:
            hv["sensors"] = sensors
        hosts[name] = hv

        add("edge", name)
        # by kind
        add(kind, name)  # raspberry_pi / esp32_camera
        # logical sensor groups (imx708, thermal, xiao_eyes, esp32_eth, ...)
        for s in sensors:
            g = s.get("group")
            if g:
                add(g, name)

    # ---- required / optional distinction -------------------------------
    for name, hv in hosts.items():
        add("required" if hv.get("required") else "optional", name)
        # SSH-reachable vs probe-only
        if "ansible_user" in hv:
            add("ssh_hosts", name)
        else:
            add("probe_hosts", name)

    return {
        "site_id": site_id,
        "subnet": subnet,
        "hosts": hosts,
        "groups": {g: sorted(members) for g, members in groups.items()},
    }


def to_yaml(model: dict) -> str:
    """Render the inventory model as YAML without external deps."""
    import json

    lines: list[str] = []
    lines.append("---")
    lines.append("# GENERATED by scripts/generate_inventory.py — DO NOT EDIT BY HAND.")
    lines.append(f"# Source of truth: edge-devices.toml  (site_id={model['site_id']})")
    lines.append(f"# IPs derived as <subnet first three octets>.<octet>; subnet={model['subnet']}.")
    lines.append("# Regenerate with:  make inventory   (or python scripts/generate_inventory.py)")
    lines.append("all:")
    lines.append("  vars:")
    lines.append(f"    site_id: {model['site_id']}")
    lines.append(f"    subnet: {model['subnet']}")
    lines.append("  children:")

    def emit_value(val, indent: int) -> list[str]:
        pad = " " * indent
        out: list[str] = []
        if isinstance(val, dict):
            for k, v in val.items():
                if isinstance(v, dict) and not v:
                    out.append(f"{pad}{k}: {{}}")
                elif isinstance(v, list) and not v:
                    out.append(f"{pad}{k}: []")
                elif isinstance(v, (dict, list)):
                    out.append(f"{pad}{k}:")
                    out.extend(emit_value(v, indent + 2))
                else:
                    out.append(f"{pad}{k}: {scalar(v)}")
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, dict):
                    rendered = emit_value(item, indent + 2)
                    # turn first line into a "- " list item
                    first = rendered[0].lstrip()
                    out.append(f"{pad}- {first}")
                    out.extend(rendered[1:])
                else:
                    out.append(f"{pad}- {scalar(item)}")
        return out

    def scalar(v) -> str:
        if v is None:
            return "null"
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return str(v)
        s = str(v)
        # quote anything that could confuse the YAML parser
        if s == "" or any(c in s for c in ":#{}[],&*!|>'\"%@`") or s[0] in "-? ":
            return json.dumps(s)
        return s

    # one Ansible group per logical group; hosts listed with no vars here.
    for group, members in model["groups"].items():
        lines.append(f"    {group}:")
        lines.append("      hosts:")
        for m in members:
            lines.append(f"        {m}: {{}}")

    # an explicit catch-all group carrying the full host vars
    lines.append("    pgwaam_all:")
    lines.append("      hosts:")
    for name, hv in sorted(model["hosts"].items()):
        lines.append(f"        {name}:")
        lines.extend(emit_value(hv, 10))

    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--toml", help="path to edge-devices.toml")
    ap.add_argument(
        "--out",
        default=str(REPO_ROOT / "inventory" / "hosts.yml"),
        help="output inventory path (default: inventory/hosts.yml)",
    )
    args = ap.parse_args()

    toml_path = find_toml(args.toml)
    with toml_path.open("rb") as fh:
        data = tomllib.load(fh)

    model = build(data)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(to_yaml(model))

    n_hosts = len(model["hosts"])
    n_groups = len(model["groups"])
    print(f"wrote {out_path} from {toml_path}")
    print(f"  {n_hosts} hosts, {n_groups} groups, subnet {model['subnet']}")


if __name__ == "__main__":
    main()

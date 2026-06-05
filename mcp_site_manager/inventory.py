"""Inventory access + target validation.

The server reads the inventory through ``ansible-inventory --list`` (the same
view Ansible itself uses), so the MCP layer can never drift from what a playbook
would actually target. This module both *exposes* the inventory (for the read
tools) and *validates* targets (for the safety layer): resolving a host/group
name, listing a group's members, and refusing patterns that would fan out to the
whole fleet.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass

from .config import ServerConfig

# Inventory keys that are not real groups (ansible-inventory --list internals).
_NON_GROUP_KEYS = {"_meta"}

# Patterns we refuse as a mutation target: they implicitly mean "everything".
_FLEET_WIDE_TOKENS = {"all", "*", "ungrouped"}


class InventoryError(ValueError):
    """Raised when a requested target can't be resolved or is disallowed."""


@dataclass
class Inventory:
    """A snapshot of ``ansible-inventory --list`` with convenient lookups."""

    raw: dict
    hostvars: dict[str, dict]
    groups: dict[str, list[str]]  # group -> sorted member hostnames

    @property
    def hosts(self) -> list[str]:
        return sorted(self.hostvars.keys())

    @property
    def group_names(self) -> list[str]:
        return sorted(self.groups.keys())

    def is_host(self, name: str) -> bool:
        return name in self.hostvars

    def is_group(self, name: str) -> bool:
        return name in self.groups

    def groups_of(self, host: str) -> list[str]:
        """Every group that directly lists ``host`` as a member."""
        return sorted(g for g, members in self.groups.items() if host in members)

    def members_of(self, group: str) -> list[str]:
        return sorted(self.groups.get(group, []))

    def resolve(self, target: str) -> list[str]:
        """Expand a single host or group name to its concrete host list.

        Raises :class:`InventoryError` for unknown names. Does NOT accept commas
        or Ansible pattern syntax — callers split/validate multi-target input.
        """
        if self.is_host(target):
            return [target]
        if self.is_group(target):
            members = self.members_of(target)
            if not members:
                raise InventoryError(f"group '{target}' has no hosts")
            return members
        raise InventoryError(
            f"'{target}' is not a known host or group in the inventory"
        )


def _children_hosts(raw: dict, group: str, seen: set[str]) -> set[str]:
    """Recursively collect hosts under a group (its hosts + child groups)."""
    if group in seen:
        return set()
    seen.add(group)
    node = raw.get(group, {})
    hosts: set[str] = set(node.get("hosts", []))
    for child in node.get("children", []):
        hosts |= _children_hosts(raw, child, seen)
    return hosts


def load_inventory(cfg: ServerConfig) -> Inventory:
    """Load the live inventory via ``ansible-inventory --list``."""
    proc = subprocess.run(
        [cfg.ansible_inventory, "--list"],
        cwd=str(cfg.repo_root),
        env=cfg.subprocess_env,
        capture_output=True,
        text=True,
        timeout=cfg.default_timeout_s,
        check=False,
    )
    if proc.returncode != 0:
        raise InventoryError(
            f"ansible-inventory --list failed (rc={proc.returncode}): "
            f"{proc.stderr.strip()[-500:]}"
        )
    raw = json.loads(proc.stdout)

    hostvars = dict(raw.get("_meta", {}).get("hostvars", {}))
    groups: dict[str, list[str]] = {}
    for key, node in raw.items():
        if key in _NON_GROUP_KEYS or not isinstance(node, dict):
            continue
        members = _children_hosts(raw, key, set())
        groups[key] = sorted(members)

    return Inventory(raw=raw, hostvars=hostvars, groups=groups)


def normalize_targets(value: str | list[str]) -> list[str]:
    """Turn a tool's ``hosts`` argument into a clean list of target tokens.

    Accepts a single string (optionally comma/space separated) or a list. Strips
    blanks and de-duplicates while preserving order.
    """
    if isinstance(value, str):
        tokens = [t for t in value.replace(",", " ").split() if t]
    else:
        tokens = [t.strip() for t in value if t and t.strip()]
    seen: set[str] = set()
    ordered: list[str] = []
    for tok in tokens:
        if tok not in seen:
            seen.add(tok)
            ordered.append(tok)
    return ordered


def validate_targets(
    inv: Inventory,
    targets: list[str],
    *,
    within_group: str | None = None,
) -> list[str]:
    """Validate a set of mutation targets and return resolved host names.

    * rejects empty input and fleet-wide tokens (``all`` / ``*``);
    * requires every token to be a known host or group;
    * when ``within_group`` is given, requires every resolved host to be a
      member of that group (so e.g. provisioning can never touch a non-Pi).

    Returns the sorted, de-duplicated concrete host list the targets expand to.
    """
    if not targets:
        raise InventoryError("no target specified (refusing an empty --limit)")

    lowered = {t.lower() for t in targets}
    bad = lowered & _FLEET_WIDE_TOKENS
    if bad:
        raise InventoryError(
            f"refusing fleet-wide target(s) {sorted(bad)}; name explicit hosts "
            "or a concrete group"
        )

    resolved: set[str] = set()
    for tok in targets:
        resolved.update(inv.resolve(tok))

    if within_group is not None:
        allowed = set(inv.members_of(within_group))
        outside = sorted(resolved - allowed)
        if outside:
            raise InventoryError(
                f"target(s) {outside} are not members of group "
                f"'{within_group}' — out of scope for this tool"
            )

    return sorted(resolved)

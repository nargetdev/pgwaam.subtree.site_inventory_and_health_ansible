"""Runtime configuration for the site-manager MCP server.

Everything the server needs to shell out to Ansible is resolved here exactly
once, so the tool layer stays free of environment guesswork:

* ``repo_root``           - the Ansible repo this server fronts (holds
                            ``ansible.cfg`` + ``inventory/hosts.yml``).
* ``ansible_playbook`` /  - the binaries we invoke. Overridable for odd installs.
  ``ansible_inventory``
* ``subprocess_env``      - the environment handed to every Ansible subprocess.
                            Inherits the parent env (so a site that needs a
                            ``PYTHONPATH`` to find ansible-core just exports it
                            before launching the server) and can be augmented
                            via ``PGWAAM_ANSIBLE_PYTHONPATH``.

No mutable global state: a single frozen :class:`ServerConfig` is built at
startup and threaded through the tools.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

# Environment variables that tune the server without code changes.
ENV_REPO_ROOT = "PGWAAM_SITE_REPO"
ENV_ANSIBLE_PLAYBOOK = "PGWAAM_ANSIBLE_PLAYBOOK_BIN"
ENV_ANSIBLE_INVENTORY = "PGWAAM_ANSIBLE_INVENTORY_BIN"
ENV_EXTRA_PYTHONPATH = "PGWAAM_ANSIBLE_PYTHONPATH"
# Hard ceiling (seconds) on any single Ansible invocation, overridable per call.
ENV_DEFAULT_TIMEOUT = "PGWAAM_ANSIBLE_TIMEOUT"

_DEFAULT_TIMEOUT_S = 180


def _find_repo_root() -> Path:
    """Locate the Ansible repo root.

    Preference order: explicit ``PGWAAM_SITE_REPO`` env, then walk up from this
    file looking for the ``ansible.cfg`` + ``inventory/hosts.yml`` pair that
    uniquely identifies this repo.
    """
    env = os.environ.get(ENV_REPO_ROOT)
    if env:
        root = Path(env).expanduser().resolve()
        if not (root / "ansible.cfg").is_file():
            raise FileNotFoundError(
                f"{ENV_REPO_ROOT}={root} does not contain an ansible.cfg"
            )
        return root

    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "ansible.cfg").is_file() and (
            parent / "inventory" / "hosts.yml"
        ).is_file():
            return parent
    raise FileNotFoundError(
        "Could not locate the pgwaam Ansible repo root (no ansible.cfg + "
        "inventory/hosts.yml found above this package). Set "
        f"{ENV_REPO_ROOT} explicitly."
    )


def _resolve_bin(env_var: str, default: str) -> str:
    """Resolve an executable name, honouring an env override."""
    override = os.environ.get(env_var)
    candidate = override or default
    found = shutil.which(candidate)
    # Return the resolved absolute path when we can find it; otherwise return the
    # name as-is so the failure surfaces clearly at call time (not at import).
    return found or candidate


@dataclass(frozen=True)
class ServerConfig:
    """Immutable, fully-resolved server configuration."""

    repo_root: Path
    ansible_playbook: str
    ansible_inventory: str
    default_timeout_s: int
    subprocess_env: dict[str, str] = field(default_factory=dict)

    @property
    def inventory_file(self) -> Path:
        return self.repo_root / "inventory" / "hosts.yml"

    @property
    def playbooks_dir(self) -> Path:
        return self.repo_root / "playbooks"


def load_config() -> ServerConfig:
    """Build the :class:`ServerConfig` from the environment, once, at startup."""
    repo_root = _find_repo_root()

    env = dict(os.environ)
    # Let a site point Ansible's interpreter at an out-of-tree site-packages
    # (e.g. a user install) without polluting the rest of the environment.
    extra_pp = os.environ.get(ENV_EXTRA_PYTHONPATH)
    if extra_pp:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{extra_pp}{os.pathsep}{existing}" if existing else extra_pp
        )

    try:
        timeout = int(os.environ.get(ENV_DEFAULT_TIMEOUT, _DEFAULT_TIMEOUT_S))
    except ValueError:
        timeout = _DEFAULT_TIMEOUT_S

    return ServerConfig(
        repo_root=repo_root,
        ansible_playbook=_resolve_bin(ENV_ANSIBLE_PLAYBOOK, "ansible-playbook"),
        ansible_inventory=_resolve_bin(ENV_ANSIBLE_INVENTORY, "ansible-inventory"),
        default_timeout_s=timeout,
        subprocess_env=env,
    )

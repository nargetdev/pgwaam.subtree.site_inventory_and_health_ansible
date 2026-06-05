"""The safety model, enforced in code.

Three hard rules live here, independent of any docstring or prompt:

1. **Playbook allowlist.** Only the named playbooks below may ever run. Tools
   reference a playbook by its logical key; an unknown key raises. There is no
   code path that runs an arbitrary playbook name or a raw shell command.

2. **Default dry-run.** Mutating tools pass ``apply=False`` by default; that
   maps to ``--check --diff`` (Ansible's no-op planning mode). Only an explicit
   ``apply=True`` removes ``--check`` and lets a play change anything.

3. **Firmware double-gate.** Flashing additionally requires a confirm token that
   must equal a value derived from the device name, AND a single in-scope device
   (never a group, never the whole fleet).

The allowlist maps a key -> the playbook file plus the inventory group the play
is *written against*, so the inventory layer can refuse out-of-scope targets.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import ServerConfig


@dataclass(frozen=True)
class Playbook:
    """An allowlisted playbook and the group its play targets."""

    key: str
    filename: str
    # The `hosts:` group the play is written against; targets must fall within it
    # for mutating plays. None => the play self-selects (e.g. localhost runners).
    scope_group: str | None
    mutating: bool
    description: str


# ---------------------------------------------------------------------------
# THE ALLOWLIST. Nothing outside this dict can be executed by the server.
# ---------------------------------------------------------------------------
ALLOWLIST: dict[str, Playbook] = {
    "reachability": Playbook(
        key="reachability",
        filename="reachability.yml",
        scope_group=None,  # connection: local sweep; read-only
        mutating=False,
        description="ICMP + TCP reachability sweep (GREEN/RED per device)",
    ),
    "ssh_ping": Playbook(
        key="ssh_ping",
        filename="ssh_ping.yml",
        scope_group=None,
        mutating=False,
        description="SSH-level liveness for shell-capable hosts",
    ),
    "validate_heartbeat": Playbook(
        key="validate_heartbeat",
        filename="validate_heartbeat.yml",
        scope_group=None,  # localhost runner; subscribes to MQTT
        mutating=False,
        description="Subscribe to MQTT, score each provisioned Pi's heartbeat",
    ),
    "validate_ros2_image": Playbook(
        key="validate_ros2_image",
        filename="validate_ros2_image.yml",
        scope_group=None,  # localhost runner; plain-zenoh subscribe
        mutating=False,
        description="Validate the native rmw_zenoh ROS 2 Image path per camera Pi",
    ),
    "deploy_daemon": Playbook(
        key="deploy_daemon",
        filename="deploy_daemon.yml",
        scope_group="raspberry_pi",
        mutating=True,
        description="Install + enable the zenoh DSLR daemon on the Pis",
    ),
    "restart_daemon": Playbook(
        key="restart_daemon",
        filename="restart_daemon.yml",
        scope_group="raspberry_pi",
        mutating=True,
        description="Restart the pgwaam zenoh daemon systemd unit on the Pis",
    ),
    "run_imx708_pub": Playbook(
        key="run_imx708_pub",
        filename="run_imx708_pub.yml",
        scope_group="imx708",
        mutating=True,  # ships a script + launches a process on the Pi
        description="Publish LIVE IMX708 rgb8 frames over rmw_zenoh",
    ),
    "flash_firmware": Playbook(
        key="flash_firmware",
        filename="flash_firmware.yml",
        scope_group="esp32_camera",
        mutating=True,
        description="GREENFIELD ESP32 firmware flash (esptool USB / OTA HTTP)",
    ),
}


class SafetyError(ValueError):
    """Raised when a request violates the safety model."""


def get_playbook(key: str) -> Playbook:
    pb = ALLOWLIST.get(key)
    if pb is None:
        raise SafetyError(
            f"playbook '{key}' is not on the allowlist; allowed: "
            f"{sorted(ALLOWLIST)}"
        )
    return pb


def playbook_path(cfg: ServerConfig, key: str) -> Path:
    """Resolve an allowlisted key to its on-disk path, asserting it exists."""
    pb = get_playbook(key)
    path = (cfg.playbooks_dir / pb.filename).resolve()
    # Defence in depth: the resolved path must stay inside playbooks/ (no
    # traversal via a doctored filename) and must actually exist.
    if cfg.playbooks_dir.resolve() not in path.parents:
        raise SafetyError(f"playbook path escapes playbooks/: {path}")
    if not path.is_file():
        raise SafetyError(f"allowlisted playbook missing on disk: {path}")
    return path


def firmware_confirm_token(device: str) -> str:
    """The exact confirm string ``flash_firmware(apply=True)`` demands.

    Deterministic and device-bound so a token minted for one device can never
    authorise flashing another.
    """
    return f"FLASH {device}"


def check_firmware_gate(
    device: str,
    *,
    apply: bool,
    confirm: str | None,
) -> None:
    """Enforce the firmware double-gate for an apply=True flash.

    The single-device / in-group scoping is enforced separately by the inventory
    layer (``validate_targets(..., within_group='esp32_camera')`` on a single
    token). This guards the confirm token.
    """
    if not apply:
        return
    expected = firmware_confirm_token(device)
    if confirm != expected:
        raise SafetyError(
            "firmware flash refused: apply=True requires confirm exactly equal "
            f"to {expected!r} (got {confirm!r})"
        )

"""Thin, honest wrapper around ``ansible-playbook`` / ``ansible-inventory``.

The single job of this module is to run an Ansible command and turn its output
into a structured, JSON-serialisable result: the return code, parsed PLAY RECAP
counts (per host and aggregated), and a tail of stdout/stderr. It never decides
*which* command to run — the safety/allowlist layer does that and hands us a
fully-formed argv.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import ServerConfig

# PLAY RECAP line, e.g.:
#   id1-cm5   : ok=5    changed=3    unreachable=0    failed=0    skipped=1 ...
_RECAP_RE = re.compile(
    r"^(?P<host>\S+)\s*:\s*"
    r"ok=(?P<ok>\d+)\s+"
    r"changed=(?P<changed>\d+)\s+"
    r"unreachable=(?P<unreachable>\d+)\s+"
    r"failed=(?P<failed>\d+)\s+"
    r"skipped=(?P<skipped>\d+)\s+"
    r"rescued=(?P<rescued>\d+)\s+"
    r"ignored=(?P<ignored>\d+)"
)

_COUNT_KEYS = (
    "ok",
    "changed",
    "unreachable",
    "failed",
    "skipped",
    "rescued",
    "ignored",
)

# How many trailing lines of each stream we surface back to the agent.
_TAIL_LINES = 40


@dataclass
class AnsibleResult:
    """Structured outcome of one Ansible invocation."""

    command: list[str]
    rc: int
    ok: bool
    timed_out: bool
    counts: dict[str, int]
    per_host: dict[str, dict[str, int]]
    stdout_tail: str
    stderr_tail: str
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _tail(text: str, lines: int = _TAIL_LINES) -> str:
    parts = text.splitlines()
    return "\n".join(parts[-lines:])


def parse_recap(stdout: str) -> dict[str, dict[str, int]]:
    """Extract the per-host counts from a PLAY RECAP block."""
    per_host: dict[str, dict[str, int]] = {}
    in_recap = False
    for line in stdout.splitlines():
        if line.startswith("PLAY RECAP"):
            in_recap = True
            continue
        if not in_recap:
            continue
        match = _RECAP_RE.match(line.strip())
        if match:
            per_host[match.group("host")] = {
                key: int(match.group(key)) for key in _COUNT_KEYS
            }
    return per_host


def aggregate(per_host: dict[str, dict[str, int]]) -> dict[str, int]:
    """Sum per-host counts into a single totals dict."""
    totals = {key: 0 for key in _COUNT_KEYS}
    for counts in per_host.values():
        for key in _COUNT_KEYS:
            totals[key] += counts.get(key, 0)
    return totals


def run_ansible(
    cfg: ServerConfig,
    argv: list[str],
    *,
    timeout_s: int | None = None,
    parse: bool = True,
) -> AnsibleResult:
    """Run an Ansible argv from the repo root and structure the result.

    ``argv`` is the full command (e.g. ``["ansible-playbook", ...]``). The cwd is
    pinned to ``repo_root`` so ``ansible.cfg`` and the relative inventory resolve.
    """
    timeout = timeout_s or cfg.default_timeout_s
    notes: list[str] = []
    timed_out = False

    try:
        proc = subprocess.run(
            argv,
            cwd=str(cfg.repo_root),
            env=cfg.subprocess_env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        rc = proc.returncode
        stdout, stderr = proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = 124
        stdout = exc.stdout or ""
        stderr = (exc.stderr or "") + f"\n[mcp_site_manager] timed out after {timeout}s"
        if isinstance(stdout, bytes):
            stdout = stdout.decode(errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode(errors="replace")
        notes.append(f"command timed out after {timeout}s")
    except FileNotFoundError as exc:
        return AnsibleResult(
            command=argv,
            rc=127,
            ok=False,
            timed_out=False,
            counts={key: 0 for key in _COUNT_KEYS},
            per_host={},
            stdout_tail="",
            stderr_tail=f"executable not found: {exc}",
            notes=[
                "ansible binary not found on PATH — install ansible-core or set "
                "PGWAAM_ANSIBLE_PLAYBOOK_BIN / PGWAAM_ANSIBLE_PYTHONPATH",
            ],
        )

    per_host = parse_recap(stdout) if parse else {}
    counts = aggregate(per_host)
    # "ok" means: the process succeeded AND no host reported a failure/unreachable.
    overall_ok = (
        rc == 0
        and not timed_out
        and counts["failed"] == 0
        and counts["unreachable"] == 0
    )

    return AnsibleResult(
        command=argv,
        rc=rc,
        ok=overall_ok,
        timed_out=timed_out,
        counts=counts,
        per_host=per_host,
        stdout_tail=_tail(stdout),
        stderr_tail=_tail(stderr),
        notes=notes,
    )


def relpath(cfg: ServerConfig, path: Path) -> str:
    """Best-effort repo-relative path for human-readable command echoes."""
    try:
        return str(path.relative_to(cfg.repo_root))
    except ValueError:
        return str(path)

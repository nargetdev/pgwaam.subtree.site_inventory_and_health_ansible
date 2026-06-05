"""mcp_site_manager — a control-plane MCP server fronting the pgwaam Ansible repo.

Exposes the repo's proven playbooks (reachability, heartbeat/ros2-image
validation, daemon provisioning, IMX708 publish, and a greenfield firmware
flash) as MCP tools with a code-enforced safety model: read tools are
side-effect free, mutating tools default to a dry-run, and firmware is
double-gated. See ``server.py`` for the tools and ``safety.py`` for the model.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]

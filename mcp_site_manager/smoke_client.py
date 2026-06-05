"""A tiny stdio MCP client that exercises the site-manager server end-to-end.

It spawns ``python -m mcp_site_manager`` over stdio, lists the tools, and calls a
representative slice — ``list_inventory``, ``describe_host``, ``dependency_graph``,
``reachability`` (limited), and a ``provision_daemon`` DRY-RUN — printing the
structured JSON each returns. Used to capture real validation output for
docs/site-manager-mcp.md.

Run (from the repo root, with the server's venv):

    PGWAAM_ANSIBLE_PYTHONPATH=/path/to/ansible/site-packages \
      python -m mcp_site_manager.smoke_client
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _print_header(title: str) -> None:
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}", flush=True)


def _dump(result) -> None:
    """Pretty-print a CallToolResult's structured/text content."""
    structured = getattr(result, "structuredContent", None)
    if structured:
        print(json.dumps(structured, indent=2, default=str), flush=True)
        return
    for block in result.content:
        text = getattr(block, "text", None)
        if text is not None:
            print(text, flush=True)


async def main() -> int:
    # Re-launch the server with the SAME interpreter running this client, so the
    # mcp package is guaranteed importable. The ansible PYTHONPATH is passed via
    # PGWAAM_ANSIBLE_PYTHONPATH (used only for ansible subprocesses, not here).
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_site_manager"],
        env=dict(os.environ),
        cwd=os.environ.get("PGWAAM_SITE_REPO") or os.getcwd(),
    )

    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            _print_header("tools/list")
            tools = await session.list_tools()
            for tool in tools.tools:
                first_line = (tool.description or "").strip().splitlines()
                summary = first_line[0] if first_line else ""
                print(f"- {tool.name}: {summary}", flush=True)

            _print_header("list_inventory()")
            _dump(await session.call_tool("list_inventory", {}))

            _print_header("describe_host(name='id1-cm5')")
            _dump(await session.call_tool("describe_host", {"name": "id1-cm5"}))

            _print_header("dependency_graph()")
            _dump(await session.call_tool("dependency_graph", {}))

            _print_header("reachability(target='masters')")
            _dump(await session.call_tool("reachability", {"target": "masters"}))

            _print_header("provision_daemon(hosts='id1-cm5', apply=False)  [DRY-RUN]")
            _dump(
                await session.call_tool(
                    "provision_daemon", {"hosts": "id1-cm5", "apply": False}
                )
            )

            _print_header(
                "restart_daemon(hosts='id1-cm5', apply=False)  [DRY-RUN]"
            )
            _dump(
                await session.call_tool(
                    "restart_daemon", {"hosts": "id1-cm5", "apply": False}
                )
            )

            _print_header(
                "flash_firmware(device='xiao-139', ota_http, apply=False)  [DRY-RUN plan]"
            )
            _dump(
                await session.call_tool(
                    "flash_firmware",
                    {
                        "device": "xiao-139",
                        "image_ref": os.environ.get(
                            "PGWAAM_SMOKE_FW_IMAGE", "/tmp/xiao_eye.bin"
                        ),
                        "apply": False,
                    },
                )
            )

            # ---- safety model: every one of these MUST be refused -----------
            _print_header(
                "SAFETY: provision_daemon(hosts='all', apply=True)  [refuse: fleet-wide]"
            )
            _dump(
                await session.call_tool(
                    "provision_daemon", {"hosts": "all", "apply": True}
                )
            )

            _print_header(
                "SAFETY: provision_daemon(hosts='soma', apply=True)  [refuse: not a Pi]"
            )
            _dump(
                await session.call_tool(
                    "provision_daemon", {"hosts": "soma", "apply": True}
                )
            )

            _print_header(
                "SAFETY: flash_firmware(device='esp32_camera', apply=True)  [refuse: group]"
            )
            _dump(
                await session.call_tool(
                    "flash_firmware",
                    {
                        "device": "esp32_camera",
                        "image_ref": "/tmp/fw.bin",
                        "apply": True,
                        "confirm": "FLASH esp32_camera",
                    },
                )
            )

            _print_header(
                "SAFETY: flash_firmware(device='xiao-139', apply=True, confirm=None)  "
                "[refuse: missing confirm token]"
            )
            _dump(
                await session.call_tool(
                    "flash_firmware",
                    {
                        "device": "xiao-139",
                        "image_ref": "/tmp/fw.bin",
                        "apply": True,
                    },
                )
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

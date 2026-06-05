"""Entry point: ``python -m mcp_site_manager`` runs the server over stdio."""

from __future__ import annotations

from .server import get_server


def main() -> None:
    """Run the FastMCP server on the stdio transport."""
    get_server().run(transport="stdio")


if __name__ == "__main__":
    main()

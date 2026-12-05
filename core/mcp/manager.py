"""MCP Manager - Handles multiple MCP server connections."""

from __future__ import annotations

import logging
from typing import Any

from .client import MCPClient
from .adapter import adapt_tools

logger = logging.getLogger(__name__)


class MCPManager:
    """Manages multiple MCP server connections."""

    def __init__(self) -> None:
        self._servers: dict[str, dict] = {}
        self._clients: dict[str, MCPClient] = {}
        self._tools: list = []

    def add_server(
        self,
        name: str,
        command: list[str],
        env: dict[str, str] | None = None,
    ) -> None:
        """Register an MCP server configuration."""
        self._servers[name] = {
            "command": command,
            "env": env or {},
        }
        logger.info("Added MCP server: %s", name)

    def remove_server(self, name: str) -> bool:
        """Remove a server configuration."""
        if name in self._servers:
            del self._servers[name]
            logger.info("Removed MCP server: %s", name)
            return True
        return False

    async def connect_all(self) -> dict[str, bool]:
        """Connect to all configured servers."""
        results = {}
        for name, config in self._servers.items():
            try:
                client = MCPClient(config["command"], config["env"])
                await client.connect()
                await client.list_tools()
                self._clients[name] = client
                results[name] = True
                logger.info("Connected to MCP server: %s", name)
            except Exception as e:
                logger.error("Failed to connect to %s: %s", name, e)
                results[name] = False
        return results

    async def disconnect_all(self) -> None:
        """Disconnect from all servers."""
        for name, client in self._clients.items():
            try:
                await client.disconnect()
            except Exception as e:
                logger.warning("Error disconnecting %s: %s", name, e)
        self._clients.clear()

    async def get_all_tools(self) -> list:
        """Get tools from all connected servers."""
        all_tools = []
        for name, client in self._clients.items():
            try:
                tools = client.get_tools()
                all_tools.extend(tools)
            except Exception as e:
                logger.warning("Failed to get tools from %s: %s", name, e)
        return all_tools

    async def get_adapted_plugins(self) -> list:
        """Get all tools adapted as Assistant plugins."""
        all_mcp_tools = []
        for name, client in self._clients.items():
            try:
                tools = await client.list_tools()
                for tool in tools:
                    tool["_server"] = name
                all_mcp_tools.extend(tools)
            except Exception as e:
                logger.warning("Failed to get tools from %s: %s", name, e)

        if not all_mcp_tools:
            return []

        # Use first client for adaptation
        first_client = next(iter(self._clients.values()))
        return adapt_tools(all_mcp_tools, first_client)

    @property
    def servers(self) -> dict:
        return self._servers.copy()

    @property
    def clients(self) -> dict:
        return self._clients.copy()
"""Adapter to convert MCP tools to Assistant plugin interface."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from plugins.base_plugin import BasePlugin, PluginResult

if TYPE_CHECKING:
    from .client import MCPClient


def create_mcp_tool_plugin(tool_name: str, tool_desc: str, tool_params: dict, tool_required: list, client: MCPClient) -> type:
    """Dynamically create a plugin class for an MCP tool."""
    
    class MCPToolPlugin(BasePlugin):
        name = tool_name
        description = tool_desc
        triggers = (tool_name.replace("_", " "),)
        priority = 50

        def __init__(self) -> None:
            self._tool_name = tool_name
            self._client = client
            super().__init__()

        def match_score(self, query: str) -> int:
            if self._tool_name.replace("_", " ") in query.lower():
                return len(self._tool_name)
            return 0

        def execute(self, query: str) -> PluginResult:
            # For sync interface, use the sync wrapper
            import asyncio
            try:
                loop = asyncio.get_event_loop()
            except RuntimeError:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)

            return loop.run_until_complete(self._execute_async(query))

        async def _execute_async(self, query: str) -> PluginResult:
            try:
                # For now, return a message indicating the tool exists
                # Full argument extraction would use LLM
                result = await self._client.call_tool(self._tool_name, {})

                content = self._extract_content(result)
                return PluginResult(self.name, True, content)

            except Exception as e:
                return PluginResult(self.name, False, f"MCP tool error: {e}")

        def _extract_content(self, result: dict) -> str:
            content = result.get("content", [])
            if isinstance(content, list):
                texts = [c.get("text", "") for c in content if c.get("type") == "text"]
                return "\n".join(texts)
            return str(content)

    return MCPToolPlugin


def adapt_tool(tool: dict, client: MCPClient) -> BasePlugin:
    """Create a plugin adapter for a single MCP tool."""
    plugin_class = create_mcp_tool_plugin(
        tool["name"],
        tool.get("description", ""),
        tool.get("inputSchema", {}).get("properties", {}),
        tool.get("inputSchema", {}).get("required", []),
        client
    )
    return plugin_class()


def adapt_tools(tools: list[dict], client: MCPClient) -> list[BasePlugin]:
    """Adapt multiple MCP tools to plugins."""
    return [adapt_tool(t, client) for t in tools]


class MCPTool:
    """MCP Tool representation for plugin adaptation."""

    def __init__(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any] | None = None,
        required: list[str] | None = None,
    ) -> None:
        self.name = name
        self.description = description
        self.parameters = parameters or {}
        self.required = required or []

    def matches(self, query: str) -> bool:
        """Simple keyword matching."""
        keywords = self.name.replace("_", " ").split()
        query_lower = query.lower()
        return any(kw.lower() in query_lower for kw in keywords)
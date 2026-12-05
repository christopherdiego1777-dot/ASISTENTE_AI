"""MCP (Model Context Protocol) Client for ASISTENTE_AI."""

from __future__ import annotations

from .adapter import MCPTool, adapt_tool, adapt_tools
from .client import MCPClient
from .manager import MCPManager

__all__ = ["MCPClient", "MCPManager", "MCPTool", "adapt_tool", "adapt_tools"]
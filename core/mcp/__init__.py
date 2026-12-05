"""MCP (Model Context Protocol) Client for ASISTENTE_AI."""

from __future__ import annotations

from .client import MCPClient
from .manager import MCPManager
from .adapter import adapt_tool, adapt_tools, MCPTool

__all__ = ["MCPClient", "MCPManager", "MCPTool", "adapt_tool", "adapt_tools"]
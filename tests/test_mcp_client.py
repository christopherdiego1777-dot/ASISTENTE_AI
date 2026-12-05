"""Unit tests for MCP (Model Context Protocol) Client."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class MockAsyncIterator:
    """Mock async iterator for test responses."""

    def __init__(self, items: list[bytes]):
        self._items = items
        self._index = 0

    def __aiter__(self) -> "MockAsyncIterator":
        return self

    async def __anext__(self) -> bytes:
        if self._index >= len(self._items):
            raise StopAsyncIteration
        item = self._items[self._index]
        self._index += 1
        return item


def create_test_reader(responses: list[bytes]):
    """Create a test reader that yields responses."""
    return MockAsyncIterator(responses)


class TestMCPClient:
    """Tests for MCP Client."""

    @pytest.fixture
    def mock_responses_initialize(self) -> list[bytes]:
        """Responses for initialize handshake only."""
        return [
            b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}}}}\n'
        ]

    @pytest.fixture
    def mock_responses_tools(self) -> list[bytes]:
        """Responses for initialize + tools/list (ids 1, 2)."""
        return [
            b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}}}}\n',
            b'{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"read_file","description":"Read a file","inputSchema":{"type":"object","properties":{"path":{"type":"string"}}}}]}}\n'
        ]

    @pytest.fixture
    def mock_responses_call(self) -> list[bytes]:
        """Responses for initialize + tools/list + tools/call (ids 1, 2, 3)."""
        return [
            b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}}}}\n',
            b'{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"read_file","description":"Read a file","inputSchema":{"type":"object","properties":{"path":{"type":"string"}}}}]}}\n',
            b'{"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"File content"}]}}\n'
        ]

    @pytest.fixture
    def mock_responses_error(self) -> list[bytes]:
        """Responses for initialize + tools/list + tools/call error (ids 1, 2, 3)."""
        return [
            b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}}}}\n',
            b'{"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"read_file","description":"Read a file","inputSchema":{"type":"object","properties":{"path":{"type":"string"}}}}]}}\n',
            b'{"jsonrpc":"2.0","id":3,"error":{"code":-32600,"message":"File not found"}}\n'
        ]

    @pytest.fixture
    def client(self, mock_responses_initialize):
        """Create MCP client with test reader."""
        from core.mcp.client import MCPClient
        test_reader = create_test_reader(mock_responses_initialize)
        client = MCPClient(command=["python", "-m", "mcp_server"])
        # Store test reader for connect
        client._test_reader_for_test = create_test_reader(mock_responses_initialize)
        yield client

    @pytest.mark.asyncio
    async def test_initialize_handshake(self, client, mock_responses_initialize):
        """Client performs initialize handshake on connect."""
        test_reader = create_test_reader(mock_responses_initialize)
        await client.connect(test_reader=test_reader)

        # Verify client is initialized
        assert client._initialized is True

    @pytest.mark.asyncio
    async def test_list_tools(self, mock_responses_tools):
        """List available tools from server."""
        from core.mcp.client import MCPClient

        test_reader = create_test_reader(mock_responses_tools)
        client = MCPClient(command=["python", "-m", "mcp_server"])
        await client.connect(test_reader=test_reader)
        tools = await client.list_tools()

        assert len(tools) == 1
        assert tools[0]["name"] == "read_file"

    @pytest.mark.asyncio
    async def test_call_tool(self, mock_responses_call):
        """Call a tool and get result."""
        from core.mcp.client import MCPClient
    
        test_reader = create_test_reader(mock_responses_call)
        client = MCPClient(command=["python", "-m", "mcp_server"])
        await client.connect(test_reader=test_reader)
        await client.list_tools()  # Consume tools/list response
        result = await client.call_tool("read_file", {"path": "/test.txt"})
    
        assert result["content"][0]["text"] == "File content"

    @pytest.mark.asyncio
    async def test_call_tool_error(self, mock_responses_error):
        """Handle tool call errors."""
        from core.mcp.client import MCPClient
    
        test_reader = create_test_reader(mock_responses_error)
        client = MCPClient(command=["python", "-m", "mcp_server"])
        await client.connect(test_reader=test_reader)
        await client.list_tools()  # Consume tools/list response
    
        with pytest.raises(Exception, match="File not found"):
            await client.call_tool("read_file", {"path": "/nonexistent.txt"})

    @pytest.mark.asyncio
    async def test_disconnect(self, client, mock_responses_initialize):
        """Clean disconnect."""
        test_reader = create_test_reader(mock_responses_initialize)
        await client.connect(test_reader=test_reader)
        await client.disconnect()

        assert client._initialized is False


class TestMCPToolAdapter:
    """Tests for adapting MCP tools to Assistant plugin interface."""

    def test_mcp_tool_creation(self):
        """Test MCPTool dataclass."""
        from core.mcp.adapter import MCPTool

        tool = MCPTool(
            name="read_file",
            description="Read a file",
            parameters={"path": {"type": "string"}},
            required=["path"],
        )

        assert tool.name == "read_file"
        assert tool.description == "Read a file"
        assert "path" in tool.parameters
        assert "path" in tool.required
        assert tool.matches("read file") is True
        assert tool.matches("unrelated") is False

    def test_adapt_multiple_tools(self):
        """Test MCPTool list creation."""
        from core.mcp.adapter import MCPTool

        tools = [
            MCPTool(name="tool1", description="Tool 1", parameters={}),
            MCPTool(name="tool2", description="Tool 2", parameters={}),
        ]

        assert len(tools) == 2
        assert tools[0].name == "tool1"
        assert tools[1].name == "tool2"


class TestMCPManager:
    """Tests for MCP connection manager."""

    def test_add_server(self):
        """Add MCP server configuration."""
        from core.mcp.manager import MCPManager
        manager = MCPManager()
        manager.add_server("filesystem", command=["npx", "-y", "@modelcontextprotocol/server-filesystem", "/tmp"])
        assert "filesystem" in manager.servers

    def test_remove_server(self):
        """Remove MCP server."""
        from core.mcp.manager import MCPManager
        manager = MCPManager()
        manager.add_server("test", command=["echo"])
        manager.remove_server("test")
        assert "test" not in manager.servers

    @pytest.mark.asyncio
    async def test_connect_all(self):
        """Connect to all configured servers."""
        from core.mcp.manager import MCPManager
        from core.mcp.client import MCPClient

        manager = MCPManager()

        with patch("core.mcp.manager.MCPClient") as mock_client_class:
            mock_client = AsyncMock(spec=MCPClient)
            mock_client.connect = AsyncMock()
            mock_client.list_tools = AsyncMock(return_value=[])
            mock_client_class.return_value = mock_client

            manager.add_server("test", command=["echo"])
            results = await manager.connect_all()

            assert results["test"] is True
            assert "test" in manager.clients
            mock_client.connect.assert_called_once()


class TestMCPIntegration:
    """Integration tests with Assistant."""

    @pytest.mark.asyncio
    async def test_assistant_uses_mcp_tool(self):
        """Assistant can call MCP tools through plugin interface."""
        # This will be implemented after MCP client works
        pass
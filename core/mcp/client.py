"""MCP Client - JSON-RPC over stdio transport."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class MCPTool:
    """Represents an MCP tool adapted for the Assistant."""
    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)

    def matches(self, query: str) -> bool:
        """Simple keyword matching for tool routing."""
        keywords = self.name.replace("_", " ").split()
        query_lower = query.lower()
        return any(kw.lower() in query_lower for kw in keywords)


class MCPClient:
    """MCP Client using JSON-RPC 2.0 over stdio."""

    def __init__(self, command: list[str], env: dict[str, str] | None = None) -> None:
        self._command = command
        self._env = env or {}
        self._process: asyncio.subprocess.Process | None = None
        self._request_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._reader_task: asyncio.Task | None = None
        self._tools: list[dict] = []
        self._initialized = False

    async def connect(self, *, test_reader: Any = None) -> None:
        """Start MCP server process and perform handshake."""
        logger.info("Starting MCP server: %s", " ".join(self._command))

        if test_reader is not None:
            # Test mode: use provided reader
            self._test_reader = test_reader
            self._process = None
        else:
            self._process = await asyncio.create_subprocess_exec(
                *self._command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={**self._env, "PYTHONUNBUFFERED": "1"},
            )

        # Start reading responses
        self._reader_task = asyncio.create_task(self._read_loop())

        # Perform initialize handshake
        await self._initialize()

    async def _initialize(self) -> None:
        """Perform MCP initialize handshake."""
        response = await self._send_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "clientInfo": {"name": "asistente-ai", "version": "0.2.0"},
        })

        logger.debug("MCP initialized: %s", response.get("result", {}))
        self._initialized = True

        # Send initialized notification
        await self._send_notification("notifications/initialized", {})

    async def list_tools(self) -> list[dict]:
        """Get available tools from server."""
        if not self._initialized:
            await self.connect()

        response = await self._send_request("tools/list", {})
        self._tools = response.get("result", {}).get("tools", [])
        return self._tools

    async def call_tool(self, name: str, arguments: dict) -> dict:
        """Call a tool on the MCP server."""
        if not self._initialized:
            await self.connect()

        response = await self._send_request("tools/call", {
            "name": name,
            "arguments": arguments,
        })

        result = response.get("result")
        if "error" in response:
            raise MCPError(response["error"].get("message", "Unknown error"))
        return result

    async def disconnect(self) -> None:
        """Cleanly disconnect from MCP server."""
        if self._reader_task:
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader_task

        if self._process:
            self._process.terminate()
            await self._process.wait()
            self._process = None

        self._initialized = False
        logger.info("MCP client disconnected")

    async def __aenter__(self) -> MCPClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.disconnect()

    # ==================== Internal Methods ====================

    async def _send_request(self, method: str, params: dict) -> dict:
        """Send JSON-RPC request and wait for response."""
        self._request_id += 1
        request_id = self._request_id

        request = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        }

        # Test mode: read directly from test reader
        if hasattr(self, "_test_reader") and self._test_reader is not None:
            await self._write(request)  # Simulate write
            # Read next response from test reader
            try:
                line = await self._test_reader.__anext__()
                line = line.decode().strip() if isinstance(line, bytes) else line.strip()
                if line:
                    message = json.loads(line)
                    return message
            except StopAsyncIteration:
                raise MCPError("No more test responses") from None
            except json.JSONDecodeError:
                raise MCPError("Invalid JSON in test response") from None

        future: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending[request_id] = future

        await self._write(request)

        try:
            return await asyncio.wait_for(future, timeout=30.0)
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            raise MCPError(f"Request timeout: {method}") from None

    async def _send_notification(self, method: str, params: dict) -> None:
        """Send JSON-RPC notification (no response expected)."""
        notification = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        }
        await self._write(notification)

    async def _write(self, message: dict) -> None:
        """Write message to stdin."""
        if hasattr(self, "_test_reader") and self._test_reader is not None:
            # Test mode: we don't actually write, just simulate
            return

        if not self._process or not self._process.stdin:
            raise MCPError("Not connected")

        data = json.dumps(message) + "\n"
        self._process.stdin.write(data.encode())
        await self._process.stdin.drain()

    async def _read_loop(self) -> None:
        """Read responses from stdout."""
        reader = getattr(self, "_test_reader", None) or (self._process.stdout if self._process else None)
        
        if reader is None:
            return

        try:
            async for line in reader:
                line = line.decode().strip() if isinstance(line, bytes) else line.strip()
                if not line:
                    continue

                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("Invalid JSON from MCP server: %s", line[:100])
                    continue

                # Handle response
                if "id" in message and message["id"] in self._pending:
                    future = self._pending.pop(message["id"])
                    if not future.done():
                        future.set_result(message)

                # Handle notifications
                elif "method" in message and message["method"].startswith("notifications/"):
                    logger.debug("MCP notification: %s", message["method"])
        except asyncio.CancelledError:
            logger.debug("Read loop cancelled")
            raise
        except Exception as e:
            logger.error("Read loop error: %s", e)

    # ==================== Tool Helpers ====================

    def get_tools(self) -> list[MCPTool]:
        """Get tools adapted for Assistant."""
        return [
            MCPTool(
                name=t["name"],
                description=t.get("description", ""),
                parameters=t.get("inputSchema", {}).get("properties", {}),
                required=t.get("inputSchema", {}).get("required", []),
            )
            for t in self._tools
        ]


class MCPError(Exception):
    """MCP Client error."""
    pass
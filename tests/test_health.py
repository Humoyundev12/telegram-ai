"""Tests for the lightweight HTTP health check server."""

from __future__ import annotations

import asyncio
import pytest
from jarvis.health import start_health_server


@pytest.mark.asyncio
async def test_health_server_returns_200_ok() -> None:
    server = await start_health_server(port=0, host="127.0.0.1")
    try:
        sockets = server.sockets
        assert sockets
        port = sockets[0].getsockname()[1]

        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\n\r\n")
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(4096), timeout=3.0)
        writer.close()
        await writer.wait_closed()

        response_text = raw.decode("utf-8")
        assert "HTTP/1.1 200 OK" in response_text
        assert '"status": "ok"' in response_text
    finally:
        server.close()
        await server.wait_closed()

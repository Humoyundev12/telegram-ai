"""Lightweight asyncio HTTP health server for cloud platforms (Render, etc.)."""

from __future__ import annotations

import asyncio
import json
import logging

logger = logging.getLogger("jarvis.health")


async def start_health_server(port: int, host: str = "0.0.0.0") -> asyncio.AbstractServer:
    """Start a minimal HTTP/1.1 server responding 200 OK on `/` and `/healthz`."""

    async def _handle_client(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            await asyncio.wait_for(reader.read(1024), timeout=5.0)
            body = json.dumps({"status": "ok", "service": "jarvis-telegram-bot"}).encode("utf-8")
            response = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                b"Connection: close\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
                + body
            )
            writer.write(response)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    server = await asyncio.start_server(_handle_client, host=host, port=port)
    logger.info("Health check server listening on %s:%s", host, port)
    return server

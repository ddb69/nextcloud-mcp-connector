"""Read-only, authenticated end-to-end check using the locked MCP SDK."""

import json
import sys
from urllib.parse import urlsplit

import anyio
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def verify(client):
    tools = {tool.name for tool in (await client.list_tools()).tools}
    if not {"files_list", "deck_browse", "deck_manage", "deck_create_card"} <= tools:
        raise ValueError("tool list incomplete")
    for name, args, key in (
        ("files_list", {"path": "/", "limit": 1}, "items"),
        ("deck_browse", {"level": "boards", "limit": 1}, "results"),
    ):
        result = await client.call_tool(name, args)
        if result.is_error:
            raise ValueError("tool error")
        data = json.loads(result.content[0].text)
        if not isinstance(data[key], list) or data["count"] != len(data[key]):
            raise ValueError("bad response")


async def probe():
    config = json.loads(await anyio.to_thread.run_sync(sys.stdin.readline))
    url = config["url"]
    if (
        urlsplit(url).scheme != "https"
        or not config["authorization"].startswith("Basic ")
        or url != "https://cloud.tharra.com/exapps/mcp_connector/mcp"
    ):
        raise ValueError("invalid probe config")
    async with httpx2.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as http:
        challenge = await http.post(
            url,
            headers={"Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "check", "version": "1"},
                },
            },
        )
        if challenge.status_code not in (401, 403):
            raise ValueError("authentication required")
        http.headers["Authorization"] = config["authorization"]
        async with Client(streamable_http_client(url, http_client=http)) as client:
            await verify(client)


if __name__ == "__main__":
    try:
        anyio.run(probe)
    except Exception:
        sys.exit("MCP probe failed")

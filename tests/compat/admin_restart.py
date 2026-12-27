"""Run inside the connector image with no network. Stub the HTTP peers and socket bind."""

import asyncio
import json
import os
from unittest.mock import patch

import httpx

from mcp_connector import config, entry_exapp
from mcp_connector.errors import ToolError
from mcp_connector.nextcloud import NcClients
from mcp_connector.nextcloud.credentials import Credentials
from mcp_connector.tools import deck

assert os.environ["NC_MCP_REQUIRE_ADMIN_CONFIG"] == "1"
policy = os.environ["TEST_POLICY"]
base = "http://nc.test"
card = {"id": 101, "stackId": 11, "title": "Fixture", "archived": False, "done": None}
attempts = 0


def answer(request: httpx.Request) -> httpx.Response:
    global attempts
    path = request.url.path
    if path.endswith("/config/get-values"):
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("fixture boot")
        data = {"deck_manage": policy, "deck_delete": "off"}
    elif path.endswith("/cloud/capabilities"):
        data = {"capabilities": {"deck": {"version": "1.18.3", "canCreateBoards": True}}}
    elif path.endswith("/cards/101"):
        assert policy == "on"
        if request.method == "PUT":
            card.update(json.loads(request.content))
        else:
            assert request.method == "GET"
        return httpx.Response(200, json=card)
    else:
        raise AssertionError(path)
    return httpx.Response(
        200, json={"ocs": {"meta": {"status": "ok", "statuscode": 200}, "data": data}}
    )


async def verify() -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        clients = NcClients(client, Credentials(base, "fixture", "fixture"))
        try:
            await deck.manage(clients, "update_card", "2", "11", "101", done=True)
        except ToolError as error:
            assert policy == "off"
            if "disabled" not in error.message:
                raise
            assert card["done"] is None
        else:
            assert policy == "on"
            read = await client.get(
                base + "/index.php/apps/deck/api/v1.0/boards/2/stacks/11/cards/101"
            )
            assert read.json()["done"]
            assert not read.json()["archived"]
            assert read.json()["stackId"] == 11


os.environ.update(
    APP_ID="mcp_connector",
    APP_VERSION="1",
    APP_SECRET="fixture",
    NEXTCLOUD_URL=base,
    APP_PORT="8765",
    NC_MCP_PUBLIC_URL="https://fixture.test",
    APP_PERSISTENT_STORAGE="/nc_app_mcp_connector_data",
)
with (
    patch.object(
        entry_exapp,
        "_startup_client",
        return_value=httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    ),
    patch.object(entry_exapp.uvicorn, "run") as serve,
):
    entry_exapp.main()
    serve.assert_called_once()
assert attempts == 2
assert not config.deck_delete_enabled()
asyncio.run(verify())
print("Deck fixture passed", policy)

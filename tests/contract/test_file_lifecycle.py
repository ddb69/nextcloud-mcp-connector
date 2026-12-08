"""Exercise the file lifecycle through the registered MCP tools and a WebDAV transport."""

import base64
import json
from html import escape

import httpx
import pytest
from mcp import Client
from mcp.types import TextContent

from mcp_connector import config, deps
from mcp_connector.nextcloud import NcClients
from mcp_connector.nextcloud.credentials import Credentials
from mcp_connector.server import mcp

PATH = "/Documents/clubs.csv"
HOME = "/cloud/remote.php/dav/files/alice"


@pytest.mark.anyio
async def test_csv_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    data: bytes | None = None
    version = 0
    race: bytes | None = None
    denied = False

    def etag() -> str:
        return f'"{version}"'

    def resource(path: str, props: str) -> str:
        return (
            f"<d:response><d:href>{HOME}{path}</d:href><d:propstat>"
            f"<d:prop>{props}</d:prop><d:status>HTTP/1.1 200 OK</d:status>"
            "</d:propstat></d:response>"
        )

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal data, version, race, denied
        assert request.headers["Authorization"] == (
            "Basic " + base64.b64encode(b"alice@example.test:fixture").decode()
        )
        method = request.method
        if method != "SEARCH":
            assert request.url.path.startswith(HOME + "/")
        if method == "PUT":
            if denied:
                return httpx.Response(403)
            if race is not None:
                data, race = race, None
                version += 1
            if request.headers.get("If-None-Match") == "*":
                if data is not None:
                    return httpx.Response(412)
                status = 201
            else:
                if data is None or request.headers.get("If-Match") != etag():
                    return httpx.Response(412)
                status = 204
            data = request.content
            version += 1
            return httpx.Response(status, headers={"ETag": etag()})
        if data is None:
            return httpx.Response(404)
        if method == "GET":
            assert request.headers.get("If-Match") == etag()
            headers = {"ETag": etag()}
            window = request.headers.get("Range")
            if not window:
                return httpx.Response(200, headers=headers, content=data)
            start, end = map(int, window.removeprefix("bytes=").split("-"))
            headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
            return httpx.Response(206, headers=headers, content=data[start : end + 1])
        entry = resource(
            PATH,
            "<d:displayname>clubs.csv</d:displayname><d:getcontenttype>text/csv</d:getcontenttype>"
            f"<d:getcontentlength>{len(data)}</d:getcontentlength>"
            f"<d:getetag>{escape(etag())}</d:getetag><oc:fileid>42</oc:fileid>",
        )
        if method == "SEARCH":
            assert b"<d:href>/files/alice</d:href>" in request.content
            assert b"%clubs%" in request.content or b"<d:literal>42</d:literal>" in request.content
        else:
            assert method == "PROPFIND"
            if request.headers["Depth"] == "1":
                entry += resource("/Documents", "<d:resourcetype><d:collection/></d:resourcetype>")
        return httpx.Response(
            207,
            text='<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
            + entry
            + "</d:multistatus>",
        )

    monkeypatch.delenv(config.ENV_FILES_UPDATE, raising=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        clients = NcClients(
            http,
            Credentials(
                "http://nc.test/cloud", "alice@example.test", "fixture", account_id="alice"
            ),
        )
        monkeypatch.setattr(deps, "resolve_clients", lambda ctx: clients)
        async with Client(mcp, raise_exceptions=False) as client:

            async def call(tool: str, **kwargs):
                result = await client.call_tool(tool, kwargs)
                assert not result.is_error, result.content
                block = result.content[0]
                assert isinstance(block, TextContent)
                payload = json.loads(block.text)
                if tool == "files_read":
                    assert result.structured_content == payload
                return payload

            monkeypatch.setenv(config.ENV_FILES_UPDATE, "on")
            missing = await client.call_tool(
                "files_update", {"path": PATH, "content": "missing", "expected_etag": etag()}
            )
            assert missing.is_error
            assert "not found" in str(missing.content)
            assert data is None
            invalid = await client.call_tool(
                "files_update",
                {"path": "/Documents/../outside.csv", "content": "", "expected_etag": etag()},
            )
            assert invalid.is_error
            assert "outside" in str(invalid.content)
            monkeypatch.delenv(config.ENV_FILES_UPDATE)
            original = "name,city\r\nRuderverein,Köln\r\n"
            await call("files_upload", path=PATH, content="\ufeff" + original)
            listed = await call("files_list", path="/Documents")
            file_id = listed["items"][0]["id"]
            assert file_id == "file:42"
            assert (await call("files_search", query="clubs"))["items"][0]["id"] == file_id
            first = await call("files_read", path=PATH)
            assert first["content"] == original
            assert await call("fetch", id=file_id) == {
                "id": file_id,
                "title": "clubs.csv",
                "text": original,
                "url": "http://nc.test/cloud/index.php/f/42",
                "metadata": {
                    "kind": "file",
                    "path": PATH,
                    "etag": first["etag"],
                    "content_type": "text/csv",
                },
            }

            offset = 0
            combined = ""
            while True:
                page = await call(
                    "files_read", path=PATH, offset=offset, max_bytes=1, expected_etag=first["etag"]
                )
                combined += page["content"]
                if not page["truncated"]:
                    break
                assert page["next_offset"] > offset
                offset = page["next_offset"]
            assert combined == original
            attempt = {
                "path": PATH,
                "content": original + "SK,Fürth\n",
                "expected_etag": first["etag"],
            }
            result = await client.call_tool("files_update", attempt)
            assert result.is_error
            assert "disabled" in str(result.content)
            monkeypatch.setenv(config.ENV_FILES_UPDATE, "on")
            replaced = await call("files_update", **attempt)
            assert (await call("files_read", path=PATH))["content"] == attempt["content"]

            extra = "TC,München\n"
            appended = await call(
                "files_update",
                path=PATH,
                content=extra,
                mode="append",
                expected_etag=replaced["etag"],
            )
            expected = attempt["content"] + extra
            assert (await call("files_read", path=PATH))["content"] == expected
            result = await client.call_tool("files_update", attempt)
            assert result.is_error
            assert "version" in str(result.content)
            result = await client.call_tool("files_upload", {"path": PATH, "content": "duplicate"})
            assert result.is_error
            assert data == expected.encode()
            denied = True
            result = await client.call_tool(
                "files_update", {**attempt, "expected_etag": appended["etag"]}
            )
            assert result.is_error
            assert "permission" in str(result.content)
            denied = False
            race = b"concurrent write"
            result = await client.call_tool(
                "files_update", {**attempt, "expected_etag": appended["etag"], "mode": "append"}
            )
            assert result.is_error
            assert "version" in str(result.content)
            assert data == b"concurrent write"
            result = await client.call_tool(
                "files_read", {"path": PATH, "offset": 1000, "expected_etag": appended["etag"]}
            )
            assert result.is_error
            assert "version" in str(result.content)

"""File tools: finding, browsing and reading text files, and creating new ones.

Three guards protect the model's context window and the user's data (threat T-01-13):
the path guard runs before any request, the mimetype check refuses binary content instead
of shipping base64, and the size cap turns a large file into a marked slice with a
``next_offset`` instead of a multi-megabyte answer.

The two list tools add a fourth: every answer that had to stop early says so with
``truncated`` and hands out a cursor handle, so a folder with ten thousand entries costs
one page, not one context window (threat T-01-34).

``upload`` creates files. The separately enabled ``update`` requires a matching ETag.
"""

import codecs
import re
from pathlib import PurePosixPath
from typing import Any

from .. import config, ids, paging
from ..errors import ToolError
from ..nextcloud import NcClients
from ..nextcloud.clients import dav

DEFAULT_MAX_BYTES = 512 * 1024
HARD_MAX_BYTES = 2 * 1024 * 1024

DEFAULT_SEARCH_LIMIT = 25
#: Nextcloud's own default cap for a search without an explicit limit. Going past it would
#: only make an answer longer, not more useful.
MAX_SEARCH_LIMIT = 100

DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 200

#: Ceiling for the number of hits fetched to serve one page. WebDAV SEARCH knows a limit
#: but no offset, so a later page is served by asking for more results and slicing. This
#: keeps that trick from turning into an unbounded request on page four hundred.
MAX_SEARCH_FETCH = 500

#: One sentence against a whole class of wrong model statements (pitfall 5). It rides on
#: every answer, not only on the empty ones: a short hit list is exactly the situation in
#: which a model concludes "the document does not exist".
SEARCH_NOTE = "matched on names only; contents are not indexed"

#: Appended to the note when the answer stopped at :data:`MAX_SEARCH_FETCH`. Without it a
#: capped answer would be indistinguishable from a complete one (WR-02).
SEARCH_CAP_NOTE = f"result window capped at {MAX_SEARCH_FETCH} hits; narrow the folder or the term"

_QUERY_HINT = (
    "Give part of a file or folder name, for example 'budget'. "
    "Words that only appear inside a document are not indexed."
)

_TEXT_TYPES = frozenset(
    {
        "application/json",
        "application/xml",
        "application/yaml",
        "application/x-yaml",
        "application/javascript",
        "application/sql",
        "application/x-sql",
        "application/csv",
    }
)
_TEXT_SUFFIXES = ("+json", "+xml", "+yaml")

_SLICE_HINT = (
    "Large files are served in slices. Read from offset 0 and continue at the "
    "next_offset and pass etag as expected_etag until truncated is no longer set."
)

DEFAULT_CONTENT_TYPE = "text/markdown"

# type/subtype with the token characters of RFC 9110. No parameters, no whitespace, and
# above all no control characters that could split the request header.
_CONTENT_TYPE_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+/[A-Za-z0-9!#$%&'*+.^_`|~-]+$")

_FILE_TARGET_HINT = (
    "Give the full path of the new file, for example /Docs/meeting-notes.md. "
    "This tool writes files; it does not create folders."
)


async def search(
    clients: NcClients,
    query: str,
    folder: str = "/",
    limit: int = DEFAULT_SEARCH_LIMIT,
    cursor: str | None = None,
) -> dict[str, Any]:
    """Search file and folder names below ``folder`` and return a compact hit list.

    The hits keep the order Nextcloud returns them in. That is deliberate: a later page is
    fetched by asking the server for more results and skipping the ones already seen, and
    re-sorting a partial result would make page two repeat entries from page one.

    A limit outside the range is capped instead of refused. The model asked a legitimate
    question with an unhelpful number, and an error would only cost a round trip.
    """
    term = (query or "").strip()
    if not term:
        raise ToolError(message="The search term is empty.", hint=_QUERY_HINT)

    target_folder = dav.safe_path(folder)
    capped = min(max(limit, 1), MAX_SEARCH_LIMIT)

    offset = 0
    if cursor:
        state = paging.decode_cursor(cursor)
        paging.check_scope(state, "q", term, "search")
        paging.check_scope(state, "f", target_folder, "search")
        offset = paging.read_offset(state)

    scope = dav.search_scope(clients.creds, target_folder)
    # One more than the window, so "there is more" is an observation and not a guess.
    fetch = min(offset + capped + 1, MAX_SEARCH_FETCH)
    hits = await dav.search(clients.client, clients.creds, scope, term, fetch)

    window = hits[offset : offset + capped]
    result: dict[str, Any] = {
        "query": term,
        "folder": target_folder,
        "count": len(window),
        "items": [_as_item(hit) for hit in window],
        "note": SEARCH_NOTE,
    }
    if len(hits) > offset + capped:
        result["truncated"] = True
        result["next"] = paging.encode_cursor({"o": offset + capped, "q": term, "f": target_folder})
    elif offset + capped + 1 > MAX_SEARCH_FETCH and len(hits) == MAX_SEARCH_FETCH:
        # The sentinel row could not be requested: the fetch was clamped at the ceiling
        # and the server filled it completely, so more hits may exist. No cursor here,
        # because a later page cannot be served past the ceiling (WR-02).
        result["truncated"] = True
        result["note"] = f"{SEARCH_NOTE}; {SEARCH_CAP_NOTE}"
    return result


async def list_dir(
    clients: NcClients,
    path: str = "/",
    limit: int = DEFAULT_LIST_LIMIT,
    cursor: str | None = None,
) -> dict[str, Any]:
    """List the direct children of one folder, folders first and then names.

    The order is fixed here rather than left to the server, because the pages of a listing
    are cut out of it: an unstable order would silently drop or repeat entries between two
    pages.
    """
    target = dav.safe_path(path)
    capped = min(max(limit, 1), MAX_LIST_LIMIT)

    offset = 0
    if cursor:
        state = paging.decode_cursor(cursor)
        paging.check_scope(state, "p", target, "listing")
        offset = paging.read_offset(state)

    itself, children = await dav.propfind_children(clients.client, clients.creds, target)
    if not itself["is_collection"]:
        raise ToolError(
            message=f"{target} is a file, not a folder.",
            hint="Use files_read to read a file, or list the folder that contains it.",
        )

    children.sort(key=lambda entry: (not entry["is_collection"], entry["name"].casefold()))
    window = children[offset : offset + capped]

    result: dict[str, Any] = {
        "path": target,
        "count": len(window),
        "items": [_as_item(child) for child in window],
    }
    if len(children) > offset + capped:
        result["truncated"] = True
        result["next"] = paging.encode_cursor({"o": offset + capped, "p": target})
    return result


def _as_item(entry: dict[str, Any]) -> dict[str, Any]:
    """Project one DAV entry onto the answer shape, without the fields it does not have.

    Every key is paid for in every hit of every answer, so an empty mimetype (folders have
    none) is left out instead of shipped as an empty string.
    """
    item: dict[str, Any] = {
        "path": entry["path"],
        "name": entry["name"],
        "kind": "folder" if entry["is_collection"] else "file",
        "size": entry["size"],
    }
    if entry["content_type"]:
        item["content_type"] = entry["content_type"]
    if entry["last_modified"]:
        item["modified"] = entry["last_modified"]
    if entry["fileid"]:
        item["id"] = ids.encode_file(entry["fileid"])
    return item


async def read(
    clients: NcClients,
    path: str,
    offset: int = 0,
    max_bytes: int = DEFAULT_MAX_BYTES,
    expected_etag: str = "",
) -> dict:
    """Read a text file and return stable fields: path, content, size, content_type.

    ``truncated`` is true when the answer stops before the end of the file; only then is
    ``next_offset`` present, so the caller never has to guess whether it saw everything.
    """
    if offset < 0:
        raise ToolError(
            message=f"offset must not be negative (got {offset}).",
            hint="Start at offset 0 and follow the next_offset from each answer.",
        )
    if max_bytes < 1 or max_bytes > HARD_MAX_BYTES:
        raise ToolError(
            message=f"max_bytes must be between 1 and {HARD_MAX_BYTES} bytes (got {max_bytes}).",
            hint=_SLICE_HINT,
        )

    target = dav.safe_path(path)
    info = await dav.stat(clients.client, clients.creds, target)

    if info["is_collection"]:
        raise ToolError(
            message=f"{target} is a folder, not a file.",
            hint="Use files_list to see what is inside a folder.",
        )

    content_type = info["content_type"] or "application/octet-stream"
    if not _is_text_file(content_type, target):
        raise ToolError(
            message=f"{target} is {content_type} and not text.",
            hint="This tool returns text only. Share a link to the file instead.",
        )

    if offset and not expected_etag:
        raise ToolError(message="A continued read needs expected_etag.", hint=_SLICE_HINT)
    etag = dav.require_etag(info["etag"])
    if expected_etag and expected_etag != etag:
        raise dav.version_conflict()
    size = info["size"]
    if offset > 0 and offset >= size:
        raise ToolError(
            message=f"offset {offset} is at or past the end of {target} ({size} bytes).",
            hint="Read from a smaller offset, or stop: the file has no more content.",
        )

    remaining = size - offset
    limit = min(max_bytes, remaining)
    ranged = offset > 0 or remaining > max_bytes
    data = await dav.get_range(
        clients.client,
        clients.creds,
        target,
        offset=offset,
        limit=limit if ranged else None,
        expected_etag=etag,
        expected_size=size,
    )
    content, used = _decode(data, target, final=len(data) == remaining)
    if not used and remaining:
        # A tiny window can end inside its first code point.
        data = await dav.get_range(
            clients.client,
            clients.creds,
            target,
            offset=offset,
            limit=min(4, remaining),
            expected_etag=etag,
            expected_size=size,
        )
        content, _ = _decode(data, target, final=len(data) == remaining)
        content = content[0]
        used = len(content.encode("utf-8"))
    if offset == 0:
        content = content.removeprefix("\ufeff")
    result: dict = {
        "path": target,
        "content": content,
        "size": size,
        "content_type": content_type,
        "etag": etag,
        "truncated": offset + used < size,
    }
    if result["truncated"]:
        result["next_offset"] = offset + used
    return result


async def upload(
    clients: NcClients,
    path: str,
    content: str,
    content_type: str = DEFAULT_CONTENT_TYPE,
) -> dict:
    """Create a new text file and return path, etag and ``created``.

    There is no overwrite mode and no force flag, by design (D-03, TOOL-09). If something
    already exists at the target, Nextcloud refuses the request and the caller gets a
    conflict it can act on: pick another name.
    """
    if (path or "").strip().endswith("/"):
        raise ToolError(
            message=f"{path!r} names a folder, not a file.",
            hint=_FILE_TARGET_HINT,
        )

    target = dav.safe_path(path)
    if target == "/":
        raise ToolError(
            message="The upload target is the root folder, not a file.",
            hint=_FILE_TARGET_HINT,
        )

    if not _CONTENT_TYPE_RE.match(content_type or ""):
        raise ToolError(
            message=f"{content_type!r} is not a plain mimetype.",
            hint=f"Use a bare type/subtype such as {DEFAULT_CONTENT_TYPE} or text/plain.",
        )

    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError:
        raise ToolError(
            message="The content is not valid UTF-8 text.",
            hint="Send plain text; this tool does not upload binary content.",
        ) from None

    return await dav.put_new_file(clients.client, clients.creds, target, data, content_type)


def _is_text(content_type: str) -> bool:
    base = content_type.split(";", 1)[0].strip().lower()
    return (
        base.startswith("text/")
        or base in _TEXT_TYPES
        or any(base.endswith(suffix) for suffix in _TEXT_SUFFIXES)
    )


def _decode(data: bytes, path: str, *, final: bool) -> tuple[str, int]:
    """Decode a slice strictly; buffer only a partial character at a non-final boundary."""
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        content = decoder.decode(data, final=final)
    except UnicodeDecodeError:
        raise ToolError(
            message=f"{path} is not valid UTF-8 text.",
            hint="Save the file as UTF-8, then read it again from offset 0.",
        ) from None
    return content, len(data) - len(decoder.getstate()[0])


def _is_text_file(content_type: str, path: str) -> bool:
    base = content_type.split(";", 1)[0].strip().lower()
    suffix = PurePosixPath(path).suffix.lower()
    return _is_text(content_type) or (
        base == "application/octet-stream"
        and suffix
        in {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".sql"}
    )


async def update(
    clients: NcClients,
    path: str,
    content: str,
    expected_etag: str,
    mode: str = "replace",
) -> dict:
    """Replace or append UTF-8 bytes under a server-enforced version condition."""
    if not config.files_update_enabled():
        raise ToolError(
            message="Updating existing files is disabled by the administrator.",
            hint=f"Ask the administrator to enable {config.ENV_FILES_UPDATE}.",
        )
    if not path.startswith("/") or path.rstrip().endswith("/") or mode not in {"replace", "append"}:
        raise ToolError(
            message="An absolute file path and mode replace or append are required.",
            hint="Use the path from files_list and specify replace or append.",
        )
    target = dav.safe_path(path)
    etag = dav.require_etag(expected_etag)
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError:
        raise ToolError(message="The new content is not UTF-8.", hint="Send plain text.") from None

    info = await dav.stat(clients.client, clients.creds, target)
    content_type = info["content_type"] or "application/octet-stream"
    if info["is_collection"] or not _is_text_file(content_type, target):
        raise ToolError(
            message="The target must be an existing text file.",
            hint="Choose a text file returned by files_list.",
        )
    if info["etag"] != etag:
        raise dav.version_conflict()
    if mode == "append":
        if info["size"] + len(data) > HARD_MAX_BYTES:
            raise ToolError(
                message="The combined file is too large for append.",
                hint="Append in the Nextcloud editor or use a file of at most 2 MiB.",
            )
        existing = await dav.get_range(
            clients.client, clients.creds, target, expected_etag=etag, expected_size=info["size"]
        )
        _decode(existing, target, final=True)
        data = existing + data
    base_type = content_type.split(";", 1)[0].strip()
    if not _CONTENT_TYPE_RE.fullmatch(base_type):
        base_type = "application/octet-stream"
    return await dav.put_existing_file(clients.client, clients.creds, target, data, base_type, etag)

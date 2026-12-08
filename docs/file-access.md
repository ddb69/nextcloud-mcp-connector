# Text file access

Use `files_list` to obtain the exact path and the `file:<id>` accepted by
`fetch`. `files_search` searches names under the supplied folder. Use a
substring of the filename, starting at `/` when the folder is unknown.
The OpenAI `search` tool uses Nextcloud's unified search providers.

`files_read` returns text, MIME type, size in bytes and the quoted `etag`.
Give that ETag unchanged to `files_update` or to a continued read. If a
download fails or the ETag changes, begin again at offset zero. Reads
strip the first UTF-8 BOM and preserve line endings. Large files can be
paged. A malformed UTF-8 sequence or an inconsistent download is a tool error.

`files_update` supports `replace` and `append`. Append preserves all
existing bytes, including a BOM and line endings, and adds the supplied bytes
verbatim. Include any required line separator in the new text. The total
size for append is limited to 2 MiB. Downloads and writes use the caller's
Nextcloud permissions. An update sends a single strong `If-Match` token on
the PUT. A version conflict requires a fresh read and review before retry.
Creation uses a separate PUT protected by `If-None-Match: *`. File deletion,
moves and sharing changes are unavailable.

The opt-in switch defaults to off. In ExApp use the administrator checkbox
and restart the connector. In standalone OAuth, HTTP or stdio set the
process environment variable `NC_MCP_FILES_UPDATE=on` and restart. Audit
records can contain the tool name, outcome and allowed argument names.
The file content and ETag are excluded from the audit allowlist.

## Troubleshooting and deployment

The previous reader did not verify the download length against the DAV file
metadata. It could also discard invalid trailing UTF-8 and provided no
version check across requests. DAV response paths under a configured
Nextcloud installation prefix could be discarded during path extraction.
These are reproducible source defects. Verify the deployed connector
version, Nextcloud URL, DAV response, OAuth identity and MCP error status
when diagnosing a particular deployment.

Build and validate the versioned connector following
[the release workflow](../.github/workflows/release.yml) and
[the store runbook](store-submission.md). Before enabling writes, verify
conditional PUTs, including a stale ETag and a missing target, on isolated
files in a staging instance with the production proxy configuration.
After deploying, check the MCP handshake version and tool listing.
Refresh the ChatGPT connection if it still shows the previous tool schema.
Reconnect the same MCP URL and authorize again if refreshing does not
reload the tool list. The OpenAI search and fetch names and inputs are unchanged.

# Public MCP tools

The HTTP, OAuth, ExApp and stdio entrypoints share the server registrations.
The registration modules under src/mcp_connector/server expose the parameter
types, defaults, enum choices and annotations via tools/list. Each tool resolves
clients for the connected identity. Service modules call the corresponding
Nextcloud APIs. No additional permission is granted by listing a tool.
See [Deck](deck-management.md) for filters, payloads and result fields.

- `calendar_list_events(start, end, calendar, timezone, limit)`
- `calendar_create_event(summary, start, end, calendar, location, description, all_day, timezone)`
- `search(query)`
- `fetch(id)` reads a Deck card directly, without search. Use `fetch(id="card:123")`
  to locate an active card on accessible boards or pass the full ID from
  `deck_browse` (e.g. `card:2:11:123`) for one direct card request. The result
  includes the canonical ID, title, URL and full Markdown in `text`. If a card
  literally quotes a connector truncation marker, use `metadata.description`
  for the original instead. Only `text` filters those reserved markers.
  No description length limit or pagination is applied by the connector.
- `contacts_search(query, limit)`
- `prepare_context(query, detail)`
- [`deck_browse` parameters including the active-card selector](deck-examples.json)
- `deck_create_card(board_id, stack_id, title, description, duedate)`
- `deck_manage(action, board_id, values)`
- `files_search(query, folder, limit, cursor)`
- `files_list(path, limit, cursor)`
- `files_read(path, offset, max_bytes, expected_etag)`
- `files_upload(path, content)`
- `files_update(path, content, expected_etag, mode)`
- `mail_browse(level, account_id, mailbox_id, filter, limit, cursor)`
- `notes_search(query, limit)`
- `notes_read(note_id)`
- `notes_create(title, content, category)`
- `unified_search(query, limit, providers)`
- `tables_browse(level, table_id, limit, cursor)`
- `tables_create_row(table_id, values)`
- `talk_browse(level, token, limit, cursor)`
- `talk_send(token, message)`

## Local verification

Use Python 3.13, uv and the committed lockfile. From the repository root run

```bash
uv sync --frozen
uv run python -m compileall -q src scripts deploy tests
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run vulture src scripts vulture_whitelist.py
uv run python -m pytest tests/unit tests/contract
uv run python scripts/check_tool_budget.py
uv run python -m pytest -m matrix
bash -n deploy/gate.sh
docker compose -f compose.test.yml config -q
docker build -t nc-mcp-check:local .
```

For integration use only the disposable local Compose environments in the CI workflow.
The integration suite creates test data, including completion and reopening.
Never point it at a live instance. Delivery unit tests simulate failed activation,
failed rollback, malformed digests, configuration drift, tool errors and reporting.
Perform an isolated host rehearsal before [activation](connector-operations.md).

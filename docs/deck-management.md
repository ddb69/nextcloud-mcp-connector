# Deck management

All writes below require the existing administrator opt-in `NC_MCP_DECK_MANAGE`.
`delete_card` and `delete_stack` additionally require `NC_MCP_DECK_DELETE`.
Nextcloud still checks the connected user's permissions. No board sharing or access rules change.

In an ExApp the saved administrator setting `deck_manage` wins over the environment.
A listed tool does not prove that its switch is on. Check the effective startup
switches and the [managed upgrade procedure](connector-operations.md#required-appapi-configuration-on-managed-upgrades).
Verify completion on a disposable test card by reading its `done` timestamp back.
Only the completion state should change. The card must stay in the same stack.

Use `deck_browse` to obtain actual board, stack and card IDs. The examples use placeholder IDs.
The `values` argument is a JSON-encoded object.

| Action | Example values | Behavior |
|---|---|---|
| `update_card` | `{"stack_id":"11","card_id":"101","color":"#2d73be"}` | Sets the card color. Six hex digits, optional `#`. |
| `update_card` | `{"stack_id":"11","card_id":"101","color":""}` | Removes the color. Omit `color` to preserve it. |
| `reorder_card` | `{"stack_id":"11","card_id":"101","order":0}` | Moves a card to the top of its existing stack. |
| `move_card` | `{"stack_id":"11","card_id":"101","target_stack_id":"12","order":2}` | Moves to another stack at the requested position. Without `order`, retains append behavior. |
| `create_stack` | `{"title":"Review","order":3}` | Creates a stack at the given position. |
| `update_stack` | `{"stack_id":"11","title":"Review","order":3}` | Renames/reorders a stack; omitted title/order remain unchanged. |
| `delete_stack` | `{"stack_id":"11","expected_title":"Empty"}` | Soft-deletes only an empty stack; refuses active or cards put aside and mismatched titles. |
| `assign_label` | `{"stack_id":"11","card_id":"101","label_id":"7"}` | Assigns an existing label, avoiding duplicate assignment. |
| `remove_label` | `{"stack_id":"11","card_id":"101","label_id":"7"}` | Removes an existing label; an already absent label is unchanged. |
| `set_card_colors` | `{"cards":[{"stack_id":"11","card_id":"101","color":"ffffff"}]}` | Applies 1-25 color-only updates in the specified board. |

Positions are nonnegative integers; zero is the top position. Deck handles the reorder operation.
Card updates preserve the existing stack, date, position, labels, assignees and other fields unless
that action explicitly changes them. Stack deletion checks both active cards and cards put aside;
it does not offer a cascade-delete option.

## Batches and verification

`set_card_colors` validates every entry before it starts writing and rejects duplicate card IDs.
Each entry must contain exactly `stack_id`, `card_id` and `color`. Errors from Nextcloud during
execution are reported per card, together with `updated` and `failed` counts. Completed entries
are not rolled back; retry only failed entries. A transport-level interruption can still interrupt
the batch, so read the cards again before retrying an interrupted call.

`deck_browse(level="cards", board_id="2")` now returns color, position and whether a card is put aside as well.
An additional browse flag selects the cards put aside (including per-stack counts). Deleted cards
remain excluded. This supports end-of-run verification without changing cards or using the browser.

Publish/redeploy the connector and refresh its tool schema in the MCP client before using new
actions. Adding a color to the JSON argument of an older deployed connector does not set it.

## Completion, dates and paging

The registration layer validates the MCP shape. The tools check capabilities and
administrator switches. The authenticated Deck client reads API v1.0 boards, stacks
and cards and uses Deck's web update route for edits. Verify this contract again
on upgrades. Field names were checked read-only on Nextcloud 35.0.0, Deck 1.19.0.
See [CardService](https://github.com/nextcloud/deck/blob/v1.19.0/lib/Service/CardService.php)
and [CardController](https://github.com/nextcloud/deck/blob/v1.19.0/lib/Controller/CardController.php).

`deck_manage(action="update_card", board_id="2", values='{"stack_id":"11","card_id":"101","done":true}')`
sets a UTC timestamp. Use false to reopen. Repeating the same status retains its time.
A missing done field means unknown, prevents status filtering and blocks completion
writes. The separate Deck done endpoint can move a card automatically. The connector
uses the current card and the regular update endpoint, then rereads the card for
status or deadline changes and returns Deck's object (raw done timestamp or null).
An error after PUT can mean the server applied the change. Reread before retrying.
This API has no atomic compare-and-swap here. Avoid concurrent edits.

The stack name, completion and active-card status are independent. Deck can change done
on crossing an automatic completion column. The connector refuses such moves.
Use level stacks to see is_done_column if supported. A stack merely named Erledigt
has no special meaning. Use the [separate actions](deck-examples.json) to put cards aside or restore them.
Cards put aside may be read-only. Editing never restores them automatically.

For update_card supply duedate as ISO 8601, e.g. 2027-07-14T16:30:00+02:00.
An empty string clears it. Omission preserves it. deck_create_card accepts an
optional initial deadline. Local timestamps and date-only values use Europe/Berlin,
with midnight for a date. Include an explicit offset for DST gaps and folds.
Use whole seconds because Deck may truncate fractions.

deck_browse returns level, count, results and when truncated, truncated=true plus
next_offset. Pass next_offset as offset with the same arguments. Default limit 50,
range 1–200. Offsets refer to live results, so changes can shift pages.
Cards include canonical card:board:stack:card ID, title, stack, URL, color, order,
active-card selection flag, done (boolean or null), optional done_at and duedate. No descriptions
are returned by this search. See [both selections](deck-examples.json) for active cards and cards put aside.
Use board_id="*" for accessible active boards. It scans in board order until a
lookahead match is found. Deck sends an entire stack collection per board.
Errors propagate instead of silently omitting results.

Set level="cards", board_id and optionally stack_id. Pass filters as a JSON
**string** with any combination of the following keys. All conditions must match.

| Goal | JSON inside filters |
| --- | --- |
| Open (also for a specific Erledigt stack) | `{"done":false}` |
| Open and overdue | `{"done":false,"due":"overdue"}` |
| Due today in Berlin | `{"due":"today"}` |
| Due in July, inclusive start, exclusive end | `{"since":"2027-07-01","until":"2027-08-01"}` |
| Completed and active | `{"done":true}` |
| Open without date | `{"done":false,"due":"none"}` |
| Has date, label ID, user UID, title or description substring (case-insensitive) | `{"due":"any","label":"7","user":"alex","text":"release"}` |

Overdue compares the deadline with the current instant. It does not imply open.
Date filters do not change the default selection of active cards.

After deployment a workspace admin should refresh the existing custom MCP app's
tool list in workspace app settings, review the changed schemas and permissions,
then try a fresh chat with a read-only filtered query. Keep the existing endpoint
and grants. Reconnect only for stale credentials or if refresh is unavailable
and the schema stays stale. See [OpenAI app administration](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt).

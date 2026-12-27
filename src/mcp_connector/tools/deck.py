"""Deck navigation, creation and opt-in management."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from .. import config, ids
from ..errors import ToolError
from ..nextcloud import NcClients, capabilities
from ..nextcloud.clients import deck as deck_client

APP = "deck"

#: The three navigation levels of ``deck_browse``, in the order a model walks them.
LEVELS = ("boards", "stacks", "cards")

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

_LEVEL_HINT = f"Use one of: {', '.join(LEVELS)}."
_BOARD_HINT = "Call deck_browse with level=boards first; it lists the board ids."


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    done: bool | None = None
    label: str = ""
    user: str = ""
    text: str = ""
    due: Literal["today", "overdue", "none", "any"] | None = None
    since: str = ""
    until: str = ""

    def predicate(self) -> Callable[[dict[str, Any]], bool]:
        lower = deck_client.instant(self.since) if self.since else None
        upper = deck_client.instant(self.until) if self.until else None
        if (lower and upper and lower >= upper) or (self.due == "none" and (lower or upper)):
            raise ToolError(message="Conflicting due range.", hint="Use since < until or due=none.")
        now = datetime.now(UTC)
        today = now.astimezone(deck_client.BERLIN).date()

        def matches(card: dict[str, Any]) -> bool:
            if self.done is not None:
                if "done" not in card:
                    raise ToolError(message="Deck omitted done.", hint="Check Deck version.")
                if bool(card["done"]) != self.done:
                    return False
            if self.label and not any(
                str(item.get("id")) == self.label for item in card.get("labels") or []
            ):
                return False
            if self.user and not any(
                (item.get("participant") or {}).get("uid") == self.user and item.get("type", 0) == 0
                for item in card.get("assignedUsers") or []
            ):
                return False
            if self.text and not any(
                self.text.casefold() in str(card.get(key) or "").casefold()
                for key in ("title", "description")
            ):
                return False
            if not (lower or upper or self.due):
                return True
            if not card.get("duedate"):
                return self.due == "none"
            due = deck_client.instant(card["duedate"])
            return (
                self.due != "none"
                and (not lower or due >= lower)
                and (not upper or due < upper)
                and (self.due != "today" or due.astimezone(deck_client.BERLIN).date() == today)
                and (self.due != "overdue" or due < now)
            )

        return matches


async def browse(
    clients: NcClients,
    level: str = "boards",
    board_id: str | None = None,
    stack_id: str | None = None,
    limit: int = DEFAULT_LIMIT,
    archived: bool = False,
    filters: str = "{}",
    offset: int = 0,
) -> dict[str, Any]:
    """Walk the user's Deck: boards, the stacks of a board, or its cards."""
    if level not in LEVELS:
        raise ToolError(message=f"{level!r} is not a Deck level.", hint=_LEVEL_HINT)
    capped = min(max(limit, 1), MAX_LIMIT)

    try:
        criteria = Filters.model_validate_json(filters)
    except ValidationError:
        raise ToolError(
            message="Invalid Deck filters.", hint="Check JSON keys and types in deck_browse."
        ) from None
    if offset < 0 or (level != "cards" and criteria.model_fields_set):
        raise ToolError(
            message="Invalid offset or filter level.", hint="Use offset >= 0 and filter cards only."
        )
    matches = criteria.predicate()
    await capabilities.require_app(clients, APP)

    if level == "boards":
        return _envelope(level, await _boards(clients), capped, offset)

    board = (board_id or "").strip()
    if not board:
        raise ToolError(
            message=f"level={level!r} needs a board_id.",
            hint=_BOARD_HINT,
        )

    across = level == "cards" and board == "*"
    boards = [str(b["id"]) for b in await _boards(clients)] if across else [board]
    results = []
    for current in boards:
        stacks = await deck_client.get_stacks(
            clients.client, clients.creds, current, archived=archived
        )
        if level == "stacks":
            return _envelope(level, [_stack(stack) for stack in stacks], capped, offset)
        if across and stack_id and not any(str(row.get("id")) == stack_id for row in stacks):
            continue
        results.extend(
            _cards(
                clients,
                current,
                stacks,
                (stack_id or "").strip(),
                archived=archived,
                matches=matches,
            )
        )
        if len(results) > offset + capped:
            break
    return _envelope(level, results, capped, offset)


async def create_card(
    clients: NcClients,
    board_id: str,
    stack_id: str,
    title: str,
    description: str | None = None,
    duedate: str | None = None,
) -> dict[str, Any]:
    """Create one card in an existing stack and return its canonical long id."""
    caps = await capabilities.require_app(clients, APP)

    # Validated here and not only in the client: an unusable title or date must not cost
    # the permission round trip below either.
    wanted = deck_client.check_title(title)
    if duedate:
        duedate = deck_client.check_duedate(duedate)

    board = (board_id or "").strip()
    stack = (stack_id or "").strip()
    if not board or not stack:
        raise ToolError(
            message="A new card needs a board_id and a stack_id.",
            hint="Call deck_browse with level=stacks for the board to get both ids.",
        )

    if not caps.can_create_boards:
        await _require_write_permission(clients, board)

    card = await deck_client.create_card(
        clients.client,
        clients.creds,
        board,
        stack,
        title=wanted,
        description=description or None,
        duedate=duedate or None,
    )

    card_id = card.get("id")
    if card_id in (None, ""):
        raise ToolError(
            message="Nextcloud created the card but reported no id.",
            hint="Look for the card in the Deck app; it was probably created.",
        )

    result: dict[str, Any] = {
        "id": ids.encode_card(board, card.get("stackId") or stack, card_id),
        "title": str(card.get("title") or wanted),
        "url": deck_client.web_url(clients.creds, card_id),
    }
    if card.get("duedate"):
        result["duedate"] = card["duedate"]
    return result


MANAGE_ACTIONS = (
    "update_card",
    "move_card",
    "reorder_card",
    "archive_card",
    "unarchive_card",
    "set_card_colors",
    "create_stack",
    "update_stack",
    "delete_stack",
    "create_label",
    "assign_label",
    "remove_label",
    "delete_card",
)


async def manage(
    clients: NcClients,
    action: str,
    board_id: str,
    stack_id: str = "",
    card_id: str = "",
    *,
    title: str = "",
    description: str | None = None,
    duedate: str | None = None,
    done: bool | None = None,
    target_stack_id: str = "",
    label_id: str = "",
    color: str | None = None,
    expected_title: str = "",
    order: int | None = None,
    cards: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Perform one explicitly enabled Deck management action."""
    if not config.deck_manage_enabled():
        raise ToolError(
            message="Deck management is disabled by the administrator.",
            hint=f"Enable {config.ENV_DECK_MANAGE} and restart the connector.",
        )
    if action not in MANAGE_ACTIONS:
        raise ToolError(
            message=f"{action!r} is not a Deck management action.",
            hint=f"Use one of: {', '.join(MANAGE_ACTIONS)}.",
        )
    await capabilities.require_app(clients, APP)
    if not board_id.strip():
        raise ToolError(message="Deck management needs a board_id.", hint=_BOARD_HINT)

    if order is not None:
        deck_client.check_order(order)

    if action == "set_card_colors":
        return await _set_card_colors(clients, board_id, cards)

    if action == "create_stack":
        return await deck_client.create_stack(
            clients.client,
            clients.creds,
            board_id,
            title=title,
            order=order if order is not None else deck_client.DEFAULT_CARD_ORDER,
        )
    if action == "create_label":
        return await deck_client.create_label(
            clients.client, clients.creds, board_id, title=title, color=color or ""
        )

    if action in {"update_stack", "delete_stack"}:
        if not stack_id.strip():
            raise ToolError(message="This action needs a stack_id.", hint=_BOARD_HINT)
        if action == "update_stack":
            return await deck_client.update_stack(
                clients.client, clients.creds, board_id, stack_id, title=title or None, order=order
            )
        if not config.deck_delete_enabled():
            raise ToolError(
                message="Deck deletion is disabled by the administrator.",
                hint=f"Enable {config.ENV_DECK_DELETE} and restart the connector.",
            )
        deleted = await deck_client.delete_empty_stack(
            clients.client, clients.creds, board_id, stack_id, expected_title=expected_title
        )
        return {"deleted": True, "stack_id": stack_id, "title": expected_title, "server": deleted}

    if not stack_id.strip() or not card_id.strip():
        raise ToolError(
            message=f"{action} needs stack_id and card_id.",
            hint="Use deck_browse with level=cards to get the canonical ids.",
        )
    if action == "update_card":
        return await deck_client.update_card(
            clients.client,
            clients.creds,
            board_id,
            stack_id,
            card_id,
            title=title or None,
            description=description,
            duedate=duedate,
            done=done,
            color=color,
        )
    if action in {"move_card", "reorder_card"}:
        if action == "reorder_card" and order is None:
            raise ToolError(message="reorder_card needs order.", hint="Use 0 for the top position.")
        return await deck_client.move_card(
            clients.client,
            clients.creds,
            board_id,
            stack_id,
            card_id,
            target_stack_id=stack_id if action == "reorder_card" else target_stack_id,
            order=order if order is not None else deck_client.DEFAULT_CARD_ORDER,
        )
    if action in {"archive_card", "unarchive_card"}:
        return await deck_client.set_card_archived(
            clients.client,
            clients.creds,
            board_id,
            stack_id,
            card_id,
            archived=action == "archive_card",
        )
    if action in {"assign_label", "remove_label"}:
        return await deck_client.set_card_label(
            clients.client,
            clients.creds,
            board_id,
            stack_id,
            card_id,
            label_id=label_id,
            assigned=action == "assign_label",
        )

    if not config.deck_delete_enabled():
        raise ToolError(
            message="Deck deletion is disabled by the administrator.",
            hint=f"Enable {config.ENV_DECK_DELETE} and restart the connector.",
        )
    current = await deck_client.get_card(clients.client, clients.creds, board_id, stack_id, card_id)
    actual_title = str(current.get("title") or "")
    if not expected_title or expected_title != actual_title:
        raise ToolError(
            message=(
                f"Deletion confirmation does not match card {card_id}, whose current title "
                f"is {actual_title!r}."
            ),
            hint="Repeat the call with expected_title set to that exact current title.",
        )
    deleted = await deck_client.delete_card(
        clients.client, clients.creds, board_id, stack_id, card_id
    )
    return {
        "deleted": True,
        "id": ids.encode_card(board_id, stack_id, card_id),
        "title": actual_title,
        "server": deleted,
    }


async def _set_card_colors(
    clients: NcClients, board_id: str, cards: list[dict[str, Any]] | None
) -> dict[str, Any]:
    """Validate the whole bounded batch before writes; report server failures per card."""
    if not isinstance(cards, list) or not 1 <= len(cards) <= 25:
        raise ToolError(
            message="cards must contain 1 to 25 color updates.",
            hint="Each entry needs stack_id, card_id and color.",
        )
    seen: set[str] = set()
    normalized = []
    for item in cards:
        if not isinstance(item, dict) or set(item) != {"stack_id", "card_id", "color"}:
            raise ToolError(
                message="Each color entry needs exactly stack_id, card_id and color.",
                hint="Other card fields are not changed by this action.",
            )
        stack, card = str(item["stack_id"]), str(item["card_id"])
        if (
            not stack
            or not card
            or any(c not in "0123456789" for c in stack + card)
            or card in seen
        ):
            raise ToolError(
                message="Invalid or duplicate card id in color batch.",
                hint="Use canonical ids and list each card only once.",
            )
        deck_client.check_card_color(item["color"])
        seen.add(card)
        normalized.append((stack, card, item["color"]))
    results = []
    for stack, card, color in normalized:
        try:
            updated = await deck_client.update_card(
                clients.client, clients.creds, board_id, stack, card, color=color
            )
            results.append({"card_id": card, "ok": True, "color": updated.get("color")})
        except ToolError as exc:
            results.append({"card_id": card, "ok": False, "error": exc.message})
    return {
        "results": results,
        "updated": sum(item["ok"] for item in results),
        "failed": sum(not item["ok"] for item in results),
    }


async def _boards(clients: NcClients) -> list[dict[str, Any]]:
    """Board ids and titles, plus whether the user may write to them at all."""
    boards = await deck_client.get_boards(clients.client, clients.creds)
    return [
        {
            "id": board.get("id"),
            "title": str(board.get("title") or ""),
            "can_edit": _can_edit(board),
        }
        for board in boards
        if not board.get("archived") and not board.get("deletedAt")
    ]


def _stack(stack: dict[str, Any]) -> dict[str, Any]:
    """The navigation level: how many cards, not which ones."""
    cards = stack.get("cards")
    return {
        "id": stack.get("id"),
        "title": str(stack.get("title") or ""),
        **({"is_done_column": bool(stack["isDoneColumn"])} if "isDoneColumn" in stack else {}),
        "cards": len(cards) if isinstance(cards, list) else 0,
        "order": stack.get("order"),
    }


def _cards(
    clients: NcClients,
    board: str,
    stacks: list[dict[str, Any]],
    stack_filter: str,
    matches: Callable[[dict[str, Any]], bool],
    *,
    archived: bool = False,
) -> list[dict[str, Any]]:
    """Flatten the cards Deck already sent, optionally narrowed to one stack."""
    if stack_filter:
        known = [str(stack.get("id")) for stack in stacks]
        if stack_filter not in known:
            raise ToolError(
                message=f"Board {board} has no stack {stack_filter}.",
                hint=f"Stacks of this board: {', '.join(known) or 'none'}.",
            )
        stacks = [stack for stack in stacks if str(stack.get("id")) == stack_filter]

    results: list[dict[str, Any]] = []
    for stack in stacks:
        cards = stack.get("cards")
        if not isinstance(cards, list):
            continue
        for card in cards:
            if (
                not isinstance(card, dict)
                or card.get("deletedAt")
                or bool(card.get("archived", archived)) != archived
                or not matches(card)
            ):
                continue
            card_id = card.get("id")
            # A card without an id or without a stack cannot be addressed again later, and
            # a guessed id resolves to a different card, so it is skipped instead.
            owning_stack = card.get("stackId") or stack.get("id")
            if card_id in (None, "") or owning_stack in (None, ""):
                continue
            entry: dict[str, Any] = {
                "id": ids.encode_card(board, str(owning_stack), str(card_id)),
                "title": str(card.get("title") or ""),
                "stack": str(stack.get("title") or ""),
                "url": deck_client.web_url(clients.creds, card_id),
                "color": card.get("color"),
                "order": card.get("order"),
                "archived": bool(card.get("archived", archived)),
                "done": bool(card["done"]) if "done" in card else None,
            }
            if card.get("done"):
                entry["done_at"] = card["done"]
            if card.get("duedate"):
                entry["duedate"] = card["duedate"]
            results.append(entry)
    return results


async def _require_write_permission(clients: NcClients, board: str) -> None:
    """Refuse a card the instance would refuse anyway, and say which board it was.

    ``canCreateBoards`` is false on instances that restrict board creation to a group.
    That says nothing about a board the user already has an edit permission on, so the
    board list decides, and only a board that really is read-only ends the call here.
    """
    boards = await deck_client.get_boards(clients.client, clients.creds)
    match = next((item for item in boards if str(item.get("id")) == board), None)
    if match is not None and _can_edit(match):
        return

    known = "This Nextcloud does not allow this account to create boards"
    if match is None:
        raise ToolError(
            message=f"Board {board} is not among the boards this account may use.",
            hint=f"{known}. Call deck_browse with level=boards to see the available boards.",
        )
    raise ToolError(
        message=f"No permission to add a card to board {board} ({match.get('title')}).",
        hint=(
            f"{known} and this board is read-only for it. Ask its owner in Nextcloud for "
            "an edit permission, or pick a board that deck_browse reports with can_edit."
        ),
    )


def _can_edit(board: dict[str, Any]) -> bool:
    permissions = board.get("permissions")
    permissions = permissions if isinstance(permissions, dict) else {}
    return bool(permissions.get("PERMISSION_EDIT"))


def _envelope(
    level: str, results: list[dict[str, Any]], limit: int, offset: int = 0
) -> dict[str, Any]:
    """One answer shape for all three levels, truncation named instead of silent."""
    kept = results[offset : offset + limit]
    answer: dict[str, Any] = {"level": level, "count": len(kept), "results": kept}
    if len(results) > offset + len(kept):
        answer["next_offset"] = offset + len(kept)
        answer["truncated"] = True
    return answer

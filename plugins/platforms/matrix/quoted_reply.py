"""Resolve the single Matrix event named by an intentional reply."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from agent.message_sanitization import strip_internal_markup
from gateway.platforms.event import MessageEvent, MessageType
from . import adapter_gallery, adapter_media
from .voice_mention import has_voice_marker

if TYPE_CHECKING:
    from plugins.platforms.matrix.adapter import MatrixAdapter


logger = logging.getLogger(__name__)

# Reply fallback prefix: "> <@alice:example.org> quoted\n> more\n\nactual reply".
_MATRIX_REPLY_FALLBACK_PILL_RE = re.compile(r"^> (?:\* )?<(@[^:<>\s]+:[^<>\s]+)>[ \t]*(.*)$")
_MATRIX_HTML_REPLY_RE = re.compile(r"<mx-reply(?:\s[^>]*)?>.*?</mx-reply\s*>", re.IGNORECASE | re.DOTALL)
_QUOTE_LOOKUP_TIMEOUT_SECONDS = 10


# Replace only the delimiter; lookaheads leave nested quote-like prose visible to this pass.
_QUOTE_DELIMITER_RE = re.compile(
    r"\[(?=Replying to|quoted message unavailable:[^\r\n]*\]|"
    r"[a-z]+ '[^\r\n]+?': (?:attachment [1-9][0-9]* of this message|unavailable, [^\r\n]+?)\])"
    r'|"(?=\][ \t]*(?:[\n\r\v\f\x85\u2028\u2029]|\Z))',
)
# Do not increase the UTF-8 byte length of a basename passed to the cache.
_DESCRIPTOR_FILENAME_TRANSLATION = str.maketrans({
    "[": "(", "]": ")", "'": "`", '"': "`", "\u2028": " ", "\u2029": " ",
})


def _escape_quote_prose(text: str | None) -> str | None:
    if text is None:
        return None
    return _QUOTE_DELIMITER_RE.sub(
        lambda match: "［" if match[0] == "[" else "”", strip_internal_markup(text)
    )


def _quote_display_name(name: str | None) -> str | None:
    if name is None:
        return None
    one_line = " ".join(name.splitlines())
    return "".join(char for char in one_line if not unicodedata.category(char).startswith("C"))


def _extract_reply_fallback(body: str) -> tuple[str | None, str | None]:
    """Return the generated quote text and the first-line sender's MXID."""
    first_line, _, continuation = body.partition("\n")
    pill_match = _MATRIX_REPLY_FALLBACK_PILL_RE.match(first_line)
    if not pill_match:
        return None, None
    author_id, first_quoted_line = pill_match.groups()
    quoted_lines = [first_quoted_line]
    for line in continuation.split("\n"):
        if not line.startswith("> "):
            break
        quoted_lines.append(line[2:])
    quoted_text = "\n".join(quoted_lines).strip() or None
    return quoted_text, author_id


def split_reply_fallback(body: str) -> tuple[str, str]:
    """Split a generated reply fallback from the user's text; leave typed blockquotes alone.

    The first line must carry a sender pill. The split is lossless so mention stripping can
    rewrite the reply text without touching that pill.
    """
    if not _MATRIX_REPLY_FALLBACK_PILL_RE.match(body.partition("\n")[0]):
        return "", body
    lines = body.split("\n")
    idx = 0
    while idx < len(lines) and (lines[idx].startswith("> ") or lines[idx] == ">"):
        idx += 1
    if idx < len(lines) and lines[idx] == "":
        idx += 1  # the blank line separating the quote from the reply belongs to the quote
    head = "\n".join(lines[:idx])
    return (head, "") if idx >= len(lines) else (head + "\n", "\n".join(lines[idx:]))


def mention_text(body: str, content: dict, bot_user_id: str | None) -> tuple[str, str | None]:
    """Exclude the generated quote from mention checks, except its bot-author pill (#111233)."""
    formatted_body = content.get("formatted_body")
    relates_to = content.get("m.relates_to")
    if not isinstance(relates_to, dict) or not relates_to.get("m.in_reply_to"):
        return body, formatted_body
    quote_block, body = split_reply_fallback(body)
    pill = _MATRIX_REPLY_FALLBACK_PILL_RE.match(quote_block.partition("\n")[0])
    if pill and bot_user_id and pill.group(1).lower() == bot_user_id.lower():
        body = f"{bot_user_id} {body}"
    if isinstance(formatted_body, str):
        formatted_body = _MATRIX_HTML_REPLY_RE.sub("", formatted_body)
    return body, formatted_body


@dataclass(frozen=True)
class QuotedReply:
    event_id: str
    author_id: str | None = None
    author_name: str | None = None
    is_own: bool = False
    text: str | None = None
    content: dict[str, Any] | None = None
    unavailable: str | None = None


def quoted_event_id(relates_to: dict) -> str | None:
    if relates_to.get("rel_type") == "m.thread" and relates_to.get("is_falling_back") is True:
        return None
    pointer = relates_to.get("m.in_reply_to")
    event_id = pointer.get("event_id") if isinstance(pointer, dict) else None
    return event_id if isinstance(event_id, str) and event_id else None


def _redacted(event: dict) -> bool:
    return "redacted_because" in (event.get("unsigned") or {})


async def _message_content(client, event: dict, room_id: str) -> dict:
    if event["type"] == "m.room.message":
        content = event["content"]
        if not isinstance(content, dict):
            raise ValueError("Invalid Matrix message content")
        return content
    if event["type"] != "m.room.encrypted":
        raise ValueError("Not a Matrix message")
    from mautrix.errors import DecryptionError
    from mautrix.types import Event

    if client.crypto is None:
        raise DecryptionError("Matrix crypto is unavailable")
    encrypted = Event.deserialize({**event, "room_id": room_id})
    decrypted = await client.crypto.decrypt_megolm_event(encrypted)
    if str(decrypted.type) != "m.room.message" or decrypted.sender != event["sender"]:
        raise ValueError("Decrypted event does not match the Matrix message")
    return decrypted.content.serialize()


async def _fetch_quote(client, room_id: str, event_id: str) -> tuple[str | None, dict | None]:
    from mautrix.api import Method, Path

    # Mautrix 0.21.1 drops unsigned m.relations during typed event deserialization.
    event = await client.api.request(
        Method.GET, Path.v3.rooms[room_id].event[event_id], retry_count=0, metrics_method="getEvent",
    )
    if event.get("room_id", room_id) != room_id or event.get("event_id") != event_id:
        raise ValueError("Matrix event does not match the quoted pointer")
    if _redacted(event):
        return event.get("sender"), None
    content = await _message_content(client, event, room_id)
    edit = (event.get("unsigned") or {}).get("m.relations", {}).get("m.replace")
    if isinstance(edit, dict) and not _redacted(edit) and (
        edit.get("sender") == event["sender"] and edit.get("type") == event["type"]
        and edit.get("room_id", room_id) == room_id
    ):
        try:
            new_content = (await _message_content(client, edit, room_id)).get("m.new_content")
        except Exception as exc:  # health: allow BLE001 -- malformed or undecryptable edits keep the original; no payloads in logs
            logger.debug("Matrix quote edit unreadable (%s)", type(exc).__name__)
            new_content = None
        if isinstance(new_content, dict) and isinstance(new_content.get("msgtype"), str):
            content = new_content
    return event["sender"], content


def _lookup_failure(exc: Exception) -> tuple[str, bool]:
    """Return the fixed reason and whether an inline preview may be retained."""
    from mautrix.errors import DecryptionError, MatrixConnectionError, MatrixRequestError

    if isinstance(exc, TimeoutError):
        return "timed out", True
    if isinstance(exc, DecryptionError):
        return "could not be decrypted", True
    if isinstance(exc, MatrixRequestError):
        errcode, status = exc.errcode, exc.http_status
        if status in {401, 403} or errcode in {
            "M_FORBIDDEN", "M_GUEST_ACCESS_FORBIDDEN", "M_UNAUTHORIZED", "M_MISSING_TOKEN", "M_UNKNOWN_TOKEN",
        }:
            return "no access", False
        if status == 404 or errcode == "M_NOT_FOUND":
            return "not found", False
        return "lookup failed", status == 429 or errcode == "M_LIMIT_EXCEEDED" or 500 <= status < 600
    return "lookup failed", isinstance(exc, (ConnectionError, MatrixConnectionError))


async def _extract_reply_context(
    adapter: MatrixAdapter, room_id: str, event_id: str, quote_block: str,
) -> QuotedReply:
    text, author_id = _extract_reply_fallback(quote_block)
    content = author_name = unavailable = None
    try:
        async with asyncio.timeout(_QUOTE_LOOKUP_TIMEOUT_SECONDS):
            if adapter._client is None:
                unavailable = "lookup failed"
            else:
                try:
                    fetched_author, content = await _fetch_quote(adapter._client, room_id, event_id)
                except Exception as exc:  # health: allow BLE001 -- invalid or unreadable events must not drop the reply
                    unavailable, keep_fallback = _lookup_failure(exc)
                    if not keep_fallback:
                        text = author_id = None
                    logger.debug("Matrix quote lookup failed (%s)", type(exc).__name__)
                else:
                    if content is None:
                        return QuotedReply(event_id, unavailable="deleted")
                    author_id = fetched_author
                    body, relates_to = content.get("body"), content.get("m.relates_to")
                    text = body if isinstance(body, str) else None
                    if text and isinstance(relates_to, dict) and relates_to.get("m.in_reply_to"):
                        text = split_reply_fallback(text)[1]
            if author_id:
                author_name = await adapter._get_display_name(room_id, author_id)
    except TimeoutError:
        if content is None and unavailable is None:
            unavailable = "timed out"
        logger.debug("Matrix quote lookup deadline expired")
    if author_id and not author_name:
        author_name = author_id.lstrip("@").split(":", 1)[0]
    return QuotedReply(event_id, author_id, _quote_display_name(author_name),
                       bool(author_id and adapter._is_self_sender(author_id)), text, content, unavailable)


_ATTACHMENT_DESCRIPTORS = {"m.image": "image", "m.audio": "audio", "m.video": "video", "m.file": "file"}


def _attachment_descriptor(item: object, msgtype: object) -> str:
    if msgtype == "m.audio" and isinstance(item, dict) and has_voice_marker(item):
        return "voice"
    return _ATTACHMENT_DESCRIPTORS.get(msgtype, "file") if isinstance(msgtype, str) else "file"


def _quote_failure_reason(reason: str, max_media_bytes: int) -> str:
    return {
        "no media URL": "invalid URL",
        "not a Matrix media URL": "invalid URL",
        "missing decryption keys": "could not be decrypted",
        "not a valid image": "download failed",
        adapter_gallery.gallery_size_reason(max_media_bytes): "too large",
    }.get(reason, reason)


async def _attach_quoted_items(
    adapter: MatrixAdapter, event: MessageEvent, quote_id: str, raw_items: list,
    parsed: list[adapter_gallery.GalleryItem | adapter_gallery.GallerySkip], *, gallery: bool,
) -> list[str]:
    entries = {entry.position: entry for entry in parsed}
    urls = list(event.media_urls or [])
    types = list(event.media_types or [])
    filenames = list(event.media_filenames)
    descriptions, kinds = [], []
    for position, raw in enumerate(raw_items, 1):
        itemtype = raw.get("itemtype") if isinstance(raw, dict) else None
        descriptor = _attachment_descriptor(raw, itemtype)
        entry = entries[position]
        filename = (entry.filename or descriptor).translate(_DESCRIPTOR_FILENAME_TRANSLATION)
        result = (await adapter_gallery.fetch_media_item(adapter, quote_id, replace(entry, filename=filename))
                  if isinstance(entry, adapter_gallery.GalleryItem) else entry)
        if isinstance(result, adapter_gallery.GallerySkip):
            reason = _quote_failure_reason(result.reason, adapter._max_media_bytes)
            descriptions.append(f"[{descriptor} '{filename}': unavailable, {reason}]")
            continue
        urls.append(result)
        types.append(entry.mimetype)
        filenames.append(filename)
        kinds.append(entry.kind)
        descriptions.append(f"[{descriptor} '{filename}': attachment {len(urls)} of this message]")
    if kinds:
        event.media_urls = urls
        event.media_types = types
        event.media_filenames = filenames
        if event.message_type == MessageType.TEXT:
            kind = adapter_gallery.gallery_message_type(kinds) if gallery else kinds[0]
            if kind != MessageType.VOICE:
                event.message_type = kind
    return descriptions


async def _attach_quoted_media(
    adapter: MatrixAdapter, event: MessageEvent, quote: QuotedReply,
) -> tuple[str | None, list[str]]:
    content = quote.content or {}
    msgtype = content.get("msgtype")
    if not isinstance(msgtype, str):
        return quote.text, []
    if msgtype in adapter_gallery.GALLERY_MSGTYPES:
        parsed = adapter_gallery.parse_gallery(content, max_media_bytes=adapter._max_media_bytes)
        if not parsed.total:
            return quote.text, [adapter_gallery.missing_items_note(0, [], 0)]
        descriptions = await _attach_quoted_items(
            adapter, event, quote.event_id, content["itemtypes"][:adapter_gallery.MAX_GALLERY_ITEMS],
            [*parsed.items, *parsed.skipped], gallery=True,
        )
        if parsed.over_limit:
            count = parsed.over_limit
            items = "item" if count == 1 else "items"
            verb = "was" if count == 1 else "were"
            descriptions.append(f"[Gallery: {count} {items} beyond the {adapter_gallery.MAX_GALLERY_ITEMS}-item "
                                f"gallery limit {verb} not loaded]")
        return quote.text, descriptions
    if msgtype not in _ATTACHMENT_DESCRIPTORS:
        return quote.text, []
    raw = {**content, "itemtype": msgtype, "body": quote.text}
    entry = adapter_gallery.parse_media_item(raw, 1, adapter._max_media_bytes)
    descriptions = await _attach_quoted_items(adapter, event, quote.event_id, [raw], [entry], gallery=False)
    caption = quote.text if quote.text != adapter_media.media_filename(raw) else None
    return caption, descriptions


async def apply_quoted_reply(
    adapter: MatrixAdapter, event: MessageEvent, room_id: str, event_id: str, quote_block: str,
) -> None:
    quote = await _extract_reply_context(adapter, room_id, event_id, quote_block)
    event.reply_to_message_id = quote.event_id
    event.reply_to_author_id = quote.author_id
    event.reply_to_author_name = _escape_quote_prose(quote.author_name)
    event.reply_to_is_own_message = quote.is_own
    prose, notes = await _attach_quoted_media(adapter, event, quote)
    if quote.author_name and not quote.is_own and (prose or notes):
        prose = f"{quote.author_name}: {prose}" if prose else f"{quote.author_name}:"
    if quote.unavailable:
        notes.append(f"[quoted message unavailable: {quote.unavailable}]")
    # Generated descriptors start on a new line, so a partial descriptor in prose cannot
    # capture their closing delimiters. Escape the complete author/caption pair before that join.
    event.reply_to_text = "\n".join(filter(None, (_escape_quote_prose(prose), *notes))) or None

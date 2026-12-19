"""Resolve the single Matrix event named by an intentional reply."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from gateway.platforms.event import MessageEvent, MessageType, clean_attachment_filename
from plugins.platforms.matrix import adapter_media
from plugins.platforms.matrix.media_download import MatrixMediaTooLarge

if TYPE_CHECKING:
    from plugins.platforms.matrix.adapter import MatrixAdapter


logger = logging.getLogger(__name__)

# Reply fallback prefix: "> <@alice:example.org> quoted\n> more\n\nactual reply".
_MATRIX_REPLY_FALLBACK_PILL_RE = re.compile(r"^> (?:\* )?<(@[^:<>\s]+:[^<>\s]+)>[ \t]*(.*)$")
_MATRIX_HTML_REPLY_RE = re.compile(r"<mx-reply(?:\s[^>]*)?>.*?</mx-reply\s*>", re.IGNORECASE | re.DOTALL)
_MATRIX_MEDIA_URL_RE = re.compile(r"mxc://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?/[A-Za-z0-9_-]+")
_QUOTE_LOOKUP_TIMEOUT_SECONDS = 10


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
        raise DecryptionError("Decrypted event does not match the Matrix message")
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


def _lookup_failure_reason(exc: Exception) -> str:
    from mautrix.errors import DecryptionError, MatrixRequestError

    if isinstance(exc, TimeoutError):
        return "timed out"
    if isinstance(exc, DecryptionError):
        return "could not be decrypted"
    if isinstance(exc, MatrixRequestError):
        errcode = getattr(exc, "errcode", None)
        if errcode in {"M_FORBIDDEN", "M_GUEST_ACCESS_FORBIDDEN", "M_UNAUTHORIZED"}:
            return "no access"
        if errcode == "M_NOT_FOUND":
            return "not found"
    return "lookup failed"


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
                    unavailable = _lookup_failure_reason(exc)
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
    return QuotedReply(event_id, author_id, author_name, bool(author_id and adapter._is_self_sender(author_id)),
                       text, content, unavailable)


async def _download_quoted_image(
    adapter: MatrixAdapter, quote: QuotedReply, filename: str, mimetype: str,
) -> tuple[str | None, str | None]:
    from mautrix.errors import DecryptionError

    content = quote.content or {}
    encrypted_file = content.get("file")
    encrypted_file = encrypted_file if isinstance(encrypted_file, dict) else None
    url = encrypted_file.get("url") if encrypted_file is not None else content.get("url")
    if not isinstance(url, str) or not _MATRIX_MEDIA_URL_RE.fullmatch(url):
        return None, "invalid URL"
    info = content.get("info")
    try:
        size = int(info.get("size") or 0) if isinstance(info, dict) else 0
    except (ValueError, TypeError, OverflowError):
        size = 0
    if size > adapter._max_media_bytes:
        return None, "too large"
    if encrypted_file is not None and adapter_media.encrypted_file_keys(encrypted_file) is None:
        return None, "could not be decrypted"
    try:
        path = await adapter._download_and_cache_media(
            url, quote.event_id, encrypted_file, MessageType.PHOTO, mimetype, False, filename,
        )
    except MatrixMediaTooLarge:
        return None, "too large"
    except DecryptionError:
        return None, "could not be decrypted"
    except Exception as exc:  # health: allow BLE001 -- transport or cache failures must not drop the reply
        logger.debug("Matrix quote image unavailable (%s)", type(exc).__name__)
        return None, "download failed"
    return (path, None) if path else (None, "download failed")


async def _attach_quoted_image(adapter: MatrixAdapter, event: MessageEvent, quote: QuotedReply) -> str | None:
    content = quote.content or {}
    if content.get("msgtype") != "m.image":
        return quote.text
    raw_filename = adapter_media.media_filename(content)
    filename = clean_attachment_filename(raw_filename) or "image"
    caption = quote.text if quote.text != raw_filename else None
    info = content.get("info")
    mimetype = info.get("mimetype") if isinstance(info, dict) else None
    mimetype = mimetype if isinstance(mimetype, str) and mimetype.startswith("image/") else "image/png"
    path, reason = await _download_quoted_image(adapter, quote, filename, mimetype)
    if path is None:
        description = f"[image '{filename}': unavailable, {reason}]"
        return f"{caption}\n{description}" if caption else description
    own_urls = event.media_urls or []
    position = len(own_urls) + 1
    event.media_urls = [*own_urls, path]
    event.media_types = [*(event.media_types or []), mimetype]
    event.media_filenames = [*event.media_filenames, filename]
    if event.message_type == MessageType.TEXT:
        event.message_type = MessageType.PHOTO
    description = f"[image '{filename}': attachment {position} of this message]"
    return f"{caption}\n{description}" if caption else description


async def apply_quoted_reply(
    adapter: MatrixAdapter, event: MessageEvent, room_id: str, event_id: str, quote_block: str,
) -> None:
    quote = await _extract_reply_context(adapter, room_id, event_id, quote_block)
    event.reply_to_message_id = quote.event_id
    event.reply_to_author_id = quote.author_id
    event.reply_to_author_name = quote.author_name
    event.reply_to_is_own_message = quote.is_own
    text = await _attach_quoted_image(adapter, event, quote)
    if text:
        event.reply_to_text = f"{quote.author_name}: {text}" if quote.author_name and not quote.is_own else text
    if quote.unavailable:
        notice = f"[quoted message unavailable: {quote.unavailable}]"
        event.reply_to_text = f"{event.reply_to_text}\n{notice}" if event.reply_to_text else notice

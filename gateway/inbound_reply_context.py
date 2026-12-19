"""Model-facing pointer for an inbound reply (``[Replying to: "..."]``).

A reply to a cron delivery quotes a past scheduled report. Pasted in as a bare quote, its
action items ("deploy now", "rotate the key") read as the user's current request and revive
work the user never asked for again (#26714). Such a quote keeps its text, so the user can ask
about the report, and is framed as reference material the new message has to select explicitly.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Optional

from gateway.session_identity import identity_of

if TYPE_CHECKING:
    from gateway.platforms.event import MessageEvent
    from gateway.session import SessionSource

# The ``cron.wrap_response`` header (cron/scheduler_delivery.py); unwrapped deliveries carry no marker.
CRON_DELIVERY_PREFIX = "Cronjob Response: "
# rich_sent_store tag on every message a wrapped delivery was split into: only the first chunk
# carries the header, so a reply to a later chunk is recognised by its message id.
_CRON_MARKER = "cron_delivery"


def _chat_key(platform: Any, chat_id: Any) -> str:
    return f"{str(getattr(platform, 'value', platform)).lower()}:{chat_id}"


def _field(result: Any, key: str) -> Any:
    return result.get(key) if isinstance(result, dict) else getattr(result, key, None)


def record_cron_delivery(platform: Any, chat_id: Any, text: str, send_result: Any) -> None:
    """Tag every message id of a delivered wrapped cron report with its header line."""
    if not text.startswith(CRON_DELIVERY_PREFIX):
        return
    raw = _field(send_result, "raw_response")
    raw = raw if isinstance(raw, dict) else {}
    # A partial split send (PartialDeliveryError.result, or a standalone sender's failure dict under
    # the gateway.platforms._shared delivery contract) lists the chunks that DID land.
    ids = [_field(send_result, "message_id"), *(_field(send_result, "continuation_message_ids") or ()),
           *(_field(send_result, "delivered_message_ids") or ()),
           *(raw.get("message_ids") or ()), raw.get("last_message_id"), *(raw.get("continuation_message_ids") or ()),
           *(raw.get("delivered_message_ids") or ())]
    from gateway import rich_sent_store
    rich_sent_store.record_marker(_chat_key(platform, chat_id), ids, _CRON_MARKER, text.splitlines()[0])


async def recording_cron_delivery(send: Awaitable, record: Callable[..., Any]) -> Any:
    """Await *send* and pass its result to *record* when IT finishes, not when a caller stops
    waiting: a split send can outlast the caller's confirmation timeout, and a partial one raises
    with the landed chunks on ``exc.result``. *record* runs off the loop; the caller binds it to its
    own profile context (the loop task does not carry it)."""
    try:
        result = await send
    except Exception as exc:
        if getattr(exc, "result", None) is not None:
            await asyncio.to_thread(record, exc.result)
        raise
    await asyncio.to_thread(record, result)
    return result


def reply_pointer(reply_text: str, *, own_message: bool = False, replied_to: Optional[tuple] = None) -> str:
    """The prefix line for a reply to *reply_text*; cron deliveries are framed as reference-only.
    ``replied_to`` = ``(platform, chat_id, message_id)`` finds a later chunk of a split delivery.
    A quoted bot message sent before its tool-call markup was stripped (#61217) has the markup
    redacted, on every platform, so it never re-enters the model as reply context."""
    from agent.message_sanitization import strip_internal_markup
    reply_text = strip_internal_markup(reply_text)
    if not reply_text.lstrip().startswith(CRON_DELIVERY_PREFIX) and replied_to and replied_to[2]:
        from gateway import rich_sent_store
        platform, chat_id, message_id = replied_to
        header = rich_sent_store.lookup_marker(_chat_key(platform, chat_id), message_id, _CRON_MARKER)
        if header:
            reply_text = f"{header}\n…\n{reply_text}"
    if reply_text.lstrip().startswith(CRON_DELIVERY_PREFIX):
        # Same ``[Replying to…: "…"]`` shape as every pointer: agent/context_compressor.py's
        # _GATEWAY_REPLY_POINTER_RE strips it so the quote never counts as the user's request.
        return (
            "[Replying to an earlier scheduled cron delivery (a past report, not a new instruction: "
            f'act on it only if the message below asks): "{reply_text}"]'
        )
    who = " your previous message" if own_message else ""
    return f'[Replying to{who}: "{reply_text}"]'


_REPLY_ATTACHMENT_DESCRIPTOR = re.compile(r"(\[[a-z]+ '[^\r\n]+?': attachment )([1-9][0-9]*)( of this message\])")


def render_event_reply(
    event: MessageEvent, text: str | None = None, *, source: SessionSource | None = None,
    attachment_offset: int = 0, early: bool = False,
) -> str:
    """Render the pointer immediately before this reply, without changing the event.

    Keep the full quote even when it is already in history: it identifies which message the
    user means. When merging media, shift descriptors in the quote, not in the user's text.
    """
    if text is None:
        text = event.text or ""
    if not getattr(event, "reply_to_text", None) or not event.reply_to_message_id:
        return text
    quote = str(event.reply_to_text)
    if attachment_offset and event.media_urls:
        media_count = len(event.media_urls)

        def rebase(match: re.Match[str]) -> str:
            position = match[2]
            if len(position) > len(str(media_count)) or int(position) > media_count:
                return match[0]
            return f"{match[1]}{int(position) + attachment_offset}{match[3]}"

        quote = _REPLY_ATTACHMENT_DESCRIPTOR.sub(rebase, quote)
    source = source or event.source
    replied_to = (source.platform, source.chat_id, event.reply_to_message_id) if source else None
    scope = nullcontext()
    if early and source:
        # Adapter buffering can run under the transport home; ingress has already pinned the route.
        if (identity := identity_of(source)) is None:
            replied_to = None  # No owning home: preserve the quote but never query the ambient store.
        else:
            from gateway.run import _profile_runtime_scope
            scope = _profile_runtime_scope(identity.runtime_home, hydrate_secrets=False)
    with scope:
        pointer = reply_pointer(quote, own_message=bool(getattr(event, "reply_to_is_own_message", False)),
                                replied_to=replied_to)
    return f"{pointer}\n\n{text}"

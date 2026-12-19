"""Tests for reply-to pointer injection in _prepare_inbound_message_text.

The `[Replying to: "..."]` prefix is a *disambiguation pointer*, not
deduplication. It must always be injected when the user explicitly replies
to a prior message — even when the quoted text already exists somewhere
in the conversation history. History can contain the same or similar text
multiple times, and without an explicit pointer the agent has to guess
which prior message the user is referencing.
"""
import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from gateway.config import GatewayConfig, Platform, PlatformConfig
from gateway.platforms.base import BasePlatformAdapter, _reply_anchor_for_event, merge_pending_message_event
from gateway.platforms.event import MessageEvent
from gateway.run import GatewayRunner
from gateway.session import SessionSource
from plugins.platforms.telegram.adapter import TelegramAdapter


def _make_runner() -> GatewayRunner:
    runner = object.__new__(GatewayRunner)
    runner.config = GatewayConfig(
        platforms={Platform.TELEGRAM: PlatformConfig(enabled=True, token="fake")},
    )
    runner.adapters = {}
    runner._model = "openai/gpt-4.1-mini"
    runner._base_url = None
    return runner


def _source() -> SessionSource:
    return SessionSource(
        platform=Platform.TELEGRAM,
        chat_id="123",
        chat_name="DM",
        chat_type="private",
        user_name="Alice",
    )


@pytest.mark.asyncio
async def test_reply_prefix_injected_when_text_absent_from_history():
    runner = _make_runner()
    source = _source()
    event = MessageEvent(
        text="What's the best time to go?",
        source=source,
        reply_to_message_id="42",
        reply_to_text="Japan is great for culture, food, and efficiency.",
    )

    result = await runner._prepare_inbound_message_text(
        event=event,
        source=source,
        history=[{"role": "user", "content": "unrelated"}],
    )

    assert result is not None
    assert result.startswith(
        '[Replying to: "Japan is great for culture, food, and efficiency."]'
    )
    assert result.endswith("What's the best time to go?")


@pytest.mark.asyncio
async def test_telegram_long_reply_reaches_prompt_without_losing_later_items():
    """The native reply already has the full message; preparation must not trim it."""
    from gateway.platforms.event import MessageType
    from tests.gateway.test_telegram_reply_quote import _make_adapter, _make_message

    quoted = "\n".join(
        f"{index}. {company}: " + "Evidence from the supplied list. " * 12
        for index, company in enumerate(
            ["GoCar", "Urban Drive", "DubCar", "GRPS", "Halucar"], 1
        )
    )
    event = _make_adapter()._build_message_event(
        _make_message(text="Review all five companies.", reply_to_text=quoted),
        MessageType.TEXT,
    )
    history = [{"role": "user", "content": "Previous request"}]
    result = await _make_runner()._prepare_inbound_message_text(
        event=event, source=event.source, history=history,
    )
    assert result is not None
    assert quoted in result
    assert result.endswith("Review all five companies.")
    assert history == [{"role": "user", "content": "Previous request"}]


@pytest.mark.asyncio
async def test_quoted_reply_references_stay_literal_while_typed_ones_expand(tmp_path, monkeypatch):
    """The replied-to author's ``@file:`` is quoted text, not the replier's request: no local read.
    The same reference typed in the new message still expands (positive control)."""
    import threading

    payload = tmp_path / "notes.txt"
    payload.write_text("LOCAL-FILE-MARKER", encoding="utf-8")
    monkeypatch.setenv("TERMINAL_CWD", str(tmp_path))
    runner = _make_runner()
    runner._session_model_overrides = {}
    runner._agent_cache, runner._agent_cache_lock = {}, threading.Lock()
    runner._resolve_session_agent_runtime = lambda **kw: ("openai/gpt-4.1-mini", {"base_url": None, "api_key": ""})
    source = _source()

    quoted = ("x " * 300) + f"\nsee @file:{payload.name} for details"
    quoted_ref = MessageEvent(text="what does this say?", source=source, reply_to_message_id="7", reply_to_text=quoted)
    result = await runner._prepare_inbound_message_text(event=quoted_ref, source=source, history=[])
    assert quoted in result
    assert "LOCAL-FILE-MARKER" not in result

    typed_ref = MessageEvent(text=f"read @file:{payload.name}", source=source, reply_to_message_id="7", reply_to_text="short")
    result = await runner._prepare_inbound_message_text(event=typed_ref, source=source, history=[])
    assert result.startswith('[Replying to: "short"]')
    assert "LOCAL-FILE-MARKER" in result


@pytest.mark.asyncio
async def test_reply_prefix_still_injected_when_text_in_history():
    """Regression test: the pointer must survive even when the quoted text
    already appears in history. Previously a `found_in_history` guard
    silently dropped the prefix, leaving the agent to guess which prior
    message the user was referencing."""
    runner = _make_runner()
    source = _source()
    quoted = "Japan is great for culture, food, and efficiency."
    event = MessageEvent(
        text="What's the best time to go?",
        source=source,
        reply_to_message_id="42",
        reply_to_text=quoted,
    )

    history = [
        {"role": "user", "content": "I'm thinking of going to Japan or Italy."},
        {
            "role": "assistant",
            "content": (
                f"{quoted} Italy is better if you prefer a relaxed pace."
            ),
        },
        {"role": "user", "content": "How long should I stay?"},
        {"role": "assistant", "content": "For Japan, 10-14 days is ideal."},
    ]

    result = await runner._prepare_inbound_message_text(
        event=event,
        source=source,
        history=history,
    )

    assert result is not None
    assert result.startswith(f'[Replying to: "{quoted}"]')
    assert result.endswith("What's the best time to go?")




@pytest.mark.asyncio
async def test_reply_to_a_cron_delivery_is_framed_as_a_past_report():
    """A quoted cron delivery keeps its text but is marked reference-only, so its stale action
    items do not read as the user's live request (#26714). Ordinary replies are unchanged."""
    runner = _make_runner()
    source = _source()
    quoted = "Cronjob Response: nightly-ops\n(job_id: abc)\n-------------\n\nDeploy prod now."
    event = MessageEvent(text="ignore that, help me debug login", source=source,
                         reply_to_message_id="42", reply_to_text=quoted)

    result = await runner._prepare_inbound_message_text(event=event, source=source, history=[])

    assert result.startswith("[Replying to an earlier scheduled cron delivery (a past report, "
                             "not a new instruction")
    assert f': "{quoted}"]' in result
    assert result.endswith("ignore that, help me debug login")


def test_compaction_keeps_the_request_not_a_long_quoted_cron_report():
    """The cron pointer is stripped like every reply pointer, so a long quoted report never
    stands in for (and truncates away) the user's actual request in the compaction snapshot."""
    from agent.context_compressor import ContextCompressor, _authored_request_text

    source = _source()
    request = "Ignore that report and help me debug the login page."
    event = MessageEvent(text=request, source=source, reply_to_message_id="42",
                         reply_to_text="Cronjob Response: nightly-ops\n-------------\n\n" + "Deploy prod now. " * 120)
    row = GatewayRunner._prepend_inbound_reply_context(event, source, request)

    assert _authored_request_text(row) == request
    snapshot = ContextCompressor._latest_user_task_snapshot([{"role": "user", "content": row}])
    assert request in (snapshot or "")


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["batch", "pending_text", "pending_media"])
@pytest.mark.parametrize("quoted", [True, False])
async def test_merged_reply_keeps_each_pointer_beside_its_own_text(path, quoted):
    source = _source()
    opener = MessageEvent(text="first reply", source=source)
    incoming = MessageEvent(text="second reply", source=source)
    if quoted:
        opener.reply_to_text, opener.reply_to_message_id = "first quote", "1"
        incoming.reply_to_text, incoming.reply_to_message_id = "second quote", "2"

    if path == "batch":
        adapter = object.__new__(TelegramAdapter)
        adapter._drop_unresolved = lambda event: False
        adapter._text_batch_key = lambda event: "chat"
        adapter._pending_text_batches = {}
        adapter._pending_text_batch_tasks = {}
        adapter._flush_text_batch = AsyncMock()
        adapter.handle_message = AsyncMock()
        BasePlatformAdapter._enqueue_text_event(adapter, opener)
        first_task = adapter._pending_text_batch_tasks["chat"]
        BasePlatformAdapter._enqueue_text_event(adapter, incoming)
        await asyncio.gather(first_task, *adapter._pending_text_batch_tasks.values(), return_exceptions=True)
        await adapter._flush_text_batch_now("chat")
        merged = adapter.handle_message.call_args.args[0]
    else:
        if path == "pending_media":
            incoming.media_urls = ["/tmp/reply.jpg"]
        pending = {"chat": opener}
        merge_pending_message_event(pending, "chat", incoming, merge_text=True)
        merged = pending["chat"]

    separator = "\n\n" if path == "pending_media" else "\n"
    first = '[Replying to: "first quote"]\n\nfirst reply' if quoted else "first reply"
    second = '[Replying to: "second quote"]\n\nsecond reply' if quoted else "second reply"
    assert GatewayRunner._prepend_inbound_reply_context(merged, source, merged.text) == first + separator + second


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["batch", "pending_media"])
async def test_merged_reply_rebases_only_exact_quote_attachment_descriptors(path):
    source = _source()
    descriptor = "[image 'reply.jpg': attachment 1 of this message]"
    near_match = "[image 'reply.jpg': attachment 1 of another message]"
    opener = MessageEvent(text="first reply", source=source, media_urls=["one", "two"])
    incoming = MessageEvent(text=descriptor, source=source, media_urls=["three"],
                            reply_to_message_id="2", reply_to_text=f"Alice: {descriptor}\n{near_match}")
    if path == "batch":
        adapter = object.__new__(TelegramAdapter)
        adapter._drop_unresolved = lambda event: False
        adapter._text_batch_key = lambda event: "chat"
        adapter._pending_text_batches = {"chat": opener}
        adapter._pending_text_batch_tasks = {}
        adapter._flush_text_batch = AsyncMock()
        BasePlatformAdapter._enqueue_text_event(adapter, incoming)
        await adapter._pending_text_batch_tasks["chat"]
    else:
        merge_pending_message_event({"chat": opener}, "chat", incoming)

    separator = "\n" if path == "batch" else "\n\n"
    shifted = "[image 'reply.jpg': attachment 3 of this message]"
    assert opener.text == f'first reply{separator}[Replying to: "Alice: {shifted}\n{near_match}"]\n\n{descriptor}'
    assert opener.media_urls == ["one", "two", "three"]
    assert incoming.reply_to_text == f"Alice: {descriptor}\n{near_match}"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["automatic", "redirect", "priority", "priority_queue", "command", "command_queue"])
async def test_busy_reply_renders_one_pointer_without_mutating_event(path):
    runner = _make_runner()
    source = _source()
    text = "/steer second reply" if path.startswith("command") else "second reply"
    event = MessageEvent(text=text, source=source, reply_to_message_id="2", reply_to_text="second quote")
    agent = SimpleNamespace(redirect=Mock(return_value=True), steer=Mock(return_value=path != "priority_queue"),
                            _supports_active_turn_redirect=True)
    runner._profile_scope_for_source = lambda source: nullcontext()
    runner._steer_running_agent = lambda running_agent, payload: running_agent.steer(payload)
    runner._fold_into_running_turn = Mock(return_value=None)
    runner._queue_or_replace_pending_event = Mock()
    runner._agent_has_active_subagents = Mock(return_value=False)
    runner._session_has_compression_in_flight = AsyncMock(return_value=False)
    if path.startswith("command"):
        runner._peek_session_state = lambda key: SimpleNamespace(
            turn=SimpleNamespace(agent=agent if path == "command" else None))
        runner._delivery_adapter_for = Mock(return_value=object())
        runner._queue_command_turn = AsyncMock(return_value=True)
        await runner._busy_steer_command(event, "chat", source)
    elif path.startswith("priority"):
        runner._hm_busy_steer(event, agent, "chat")
    else:
        await runner._resolve_busy_steer_or_redirect(event, "chat", "interrupt" if path == "redirect" else "steer", agent)

    expected = '[Replying to: "second quote"]\n\nsecond reply'
    if path == "command_queue":
        queued = runner._queue_command_turn.call_args.args[2]
    elif path == "priority_queue":
        queued = runner._queue_or_replace_pending_event.call_args.args[1]
    else:
        queued = None
    if path != "command_queue":
        payload = (agent.redirect if path == "redirect" else agent.steer).call_args.args[0]
        assert payload.endswith("\n\n" + expected)
        assert payload.count("[Replying to:") == 1
    if queued is not None:
        queued_text = "second reply" if path == "command_queue" else expected
        assert GatewayRunner._prepend_inbound_reply_context(queued, source, queued.text) == queued_text
    assert event.text == text
    assert event.reply_to_text == "second quote"


def test_telegram_pending_merge_uses_routed_cron_marker(monkeypatch, tmp_path):
    from gateway.rich_sent_store import record_marker
    from gateway.run import _profile_runtime_scope
    from gateway.session_identity import resolve_identity

    transport, runtime = tmp_path / "transport", tmp_path / "runtime"
    transport.mkdir()
    runtime.mkdir()
    source = _source()
    source.profile = "team"
    runner = _make_runner()
    runner.config.multiplex_profiles = True
    runner._primary_profile_name = "default"
    monkeypatch.setattr(runner, "_transport_owner", lambda source: None)
    monkeypatch.setattr(runner, "_resolve_profile_home_for_source", lambda source: runtime)
    resolve_identity(source, runner=runner, primary_home=transport)
    for home, label in ((transport, "transport"), (runtime, "runtime")):
        with _profile_runtime_scope(home, hydrate_secrets=False):
            record_marker(f"telegram:{source.chat_id}", ["42"], "cron_delivery", f"Cronjob Response: {label}")

    opener = MessageEvent(text="first", source=source)
    reply = MessageEvent(text="second", source=source, reply_to_message_id="42", reply_to_text="report continuation")
    with _profile_runtime_scope(transport, hydrate_secrets=False):
        merge_pending_message_event({"chat": opener}, "chat", reply, merge_text=True)

    assert opener.text.startswith("first\n[Replying to an earlier scheduled cron delivery")
    assert opener.text.endswith('Cronjob Response: runtime\n…\nreport continuation"]\n\nsecond')
    assert "Cronjob Response: transport" not in opener.text


@pytest.mark.asyncio
async def test_queued_feishu_steer_keeps_command_delivery_anchor():
    runner = _make_runner()
    source = SessionSource(platform=Platform.FEISHU, chat_id="chat", thread_id="thread")
    event = MessageEvent(text="/steer next", source=source, message_id="command",
                         reply_to_message_id="older", reply_to_text="older quote")
    runner._peek_session_state = lambda key: None
    runner._delivery_adapter_for = Mock(return_value=object())
    runner._queue_command_turn = AsyncMock(return_value=True)
    await runner._busy_steer_command(event, "chat", source)
    queued = runner._queue_command_turn.await_args.args[2]
    assert _reply_anchor_for_event(queued) == "command"
    assert queued.text == "next" and queued.reply_to_message_id is None

"""Tests for OpenAI Responses / Codex citation rendering and streaming marker suppression."""

from __future__ import annotations

from types import SimpleNamespace

from agent.codex_responses_adapter import _normalize_codex_response
from agent.codex_runtime import _consume_codex_event_stream
from agent.responses_citations import StreamingCitationFilter, render_responses_citations


def test_render_replaces_raw_marker_with_url_citation_links():
    marker = "\ue200cite\ue202turn223824view0\ue202turn192012search2\ue201"
    text = f"上海有 16 个行政区。 {marker}"
    start = text.index(marker)
    end = start + len(marker)
    annotations = [
        {
            "type": "url_citation",
            "start_index": start,
            "end_index": end,
            "title": "DataV [Map]",
            "url": "https://datav.example.com/shanghai (map)",
        },
        {
            "type": "url_citation",
            "start_index": start,
            "end_index": end,
            "title": "",
            "url": "https://www.metro.example.com/line2",
        },
        # Duplicate URL on same span should be deduplicated
        {
            "type": "url_citation",
            "start_index": start,
            "end_index": end,
            "title": "Duplicate",
            "url": "https://datav.example.com/shanghai (map)",
        },
    ]

    rendered = render_responses_citations(text, annotations)
    assert "\ue200" not in rendered
    assert "\ue201" not in rendered
    assert "\ue202" not in rendered
    assert rendered == (
        "上海有 16 个行政区。 "
        "([DataV \\[Map\\]](https://datav.example.com/shanghai%20%28map%29), "
        "[metro.example.com](https://www.metro.example.com/line2))"
    )


def test_render_strips_unmapped_raw_markers_and_cleans_whitespace():
    text = (
        "先认清浦西市中心。 \ue200cite\ue202turn223824view0\ue202turn192012search2\ue201\n"
        "- 浦东新区 \ue200cite\ue202turn192012search0\ue201 在东侧。\n"
        "结尾。 \ue200filecite\ue202turn0file0\ue202L8-L13\ue201"
    )

    rendered = render_responses_citations(text, [])
    assert rendered == "先认清浦西市中心。\n- 浦东新区 在东侧。\n结尾。"


def test_render_preserves_existing_markdown_link_and_appends_on_plain_prose():
    already_linked = "See ([Wikipedia](https://en.wikipedia.org/wiki/Shanghai))."
    ann_existing = [
        {
            "type": "url_citation",
            "start_index": 4,
            "end_index": len(already_linked) - 1,
            "title": "Wikipedia",
            "url": "https://en.wikipedia.org/wiki/Shanghai",
        }
    ]
    assert render_responses_citations(already_linked, ann_existing) == already_linked

    prose = "Shanghai has 16 districts."
    ann_prose = [
        SimpleNamespace(
            type="url_citation",
            start_index=0,
            end_index=len(prose),
            title="Shanghai Gov",
            url="https://shanghai.example.org/districts",
        )
    ]
    assert (
        render_responses_citations(prose, ann_prose)
        == "Shanghai has 16 districts. ([Shanghai Gov](https://shanghai.example.org/districts))"
    )


def test_render_ignores_non_http_and_out_of_bounds_annotations():
    marker = "\ue200cite\ue202turn0search0\ue201"
    text = f"Hello {marker}"
    start = text.index(marker)
    annotations = [
        {"type": "url_citation", "start_index": start, "end_index": len(text), "title": "XSS", "url": "javascript:alert(1)"},
        {"type": "url_citation", "start_index": 0, "end_index": 999, "title": "OOB", "url": "https://example.com"},
    ]
    assert render_responses_citations(text, annotations) == "Hello"


def test_streaming_citation_filter_handles_split_markers_and_passthrough():
    flt = StreamingCitationFilter()
    deltas = [
        "浦西中心 ",
        "\ue200",
        "cite",
        "\ue202turn223824view0",
        "\ue202turn192012search2\ue201",
        "\n下一行",
        "\ue200cite\ue202turn_truncated",
    ]
    emitted = [flt.feed(d) for d in deltas]
    emitted.append(flt.flush())
    joined = "".join(emitted)
    assert joined == "浦西中心 \n下一行"
    assert "\ue200" not in joined


def test_streaming_and_final_normalization_with_annotation_added_events():
    marker = "\ue200cite\ue202turn223824view0\ue201"
    full_text = f"虹桥机场在市区西边。 {marker}"
    start = full_text.index(marker)
    end = start + len(marker)

    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": {"type": "message", "id": "msg_1", "role": "assistant"}},
        {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_1", "delta": "虹桥机场在市区西边。 \ue200ci"},
        {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_1", "delta": "te\ue202turn223824view0\ue201"},
        {
            "type": "response.output_text.annotation.added",
            "output_index": 0,
            "content_index": 0,
            "item_id": "msg_1",
            "annotation_index": 0,
            "annotation": {
                "type": "url_citation",
                "start_index": start,
                "end_index": end,
                "title": "Hongqiao Airport",
                "url": "https://airport.example.com/sha",
            },
        },
        # Done item omits annotations — assembler must attach the streamed annotation
        {
            "type": "response.output_item.done",
            "output_index": 0,
            "item": {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": full_text}],
            },
        },
        {"type": "response.completed", "response": {"id": "resp_1", "status": "completed"}},
    ]

    streamed: list[str] = []
    response = _consume_codex_event_stream(iter(events), model="gpt-6.2-sol", on_text_delta=streamed.append)
    preview = "".join(streamed)
    assert "\ue200" not in preview
    assert "turn223824view0" not in preview
    assert preview.startswith("虹桥机场在市区西边。")

    assistant, finish_reason = _normalize_codex_response(response)
    assert finish_reason == "stop"
    assert assistant.content == "虹桥机场在市区西边。 ([Hongqiao Airport](https://airport.example.com/sha))"
    assert "\ue200" not in assistant.content
    # Replay sidecar retains original raw model output for prompt-cache hits
    assert assistant.codex_message_items[0]["content"][0]["text"] == full_text


def test_streaming_synthesized_message_without_item_done_renders_annotations():
    marker = "\ue200cite\ue202turn0search0\ue201"
    full_text = f"Answer {marker}"
    start = full_text.index(marker)
    end = start + len(marker)

    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": {"type": "message", "id": "msg_1", "role": "assistant"}},
        {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_1", "delta": full_text},
        {
            "type": "response.output_text.annotation.added",
            "output_index": 0,
            "content_index": 0,
            "item_id": "msg_1",
            "annotation_index": 0,
            "annotation": {
                "type": "url_citation",
                "start_index": start,
                "end_index": end,
                "title": "Source",
                "url": "https://example.com/doc",
            },
        },
        {"type": "response.completed", "response": {"id": "resp_2", "status": "completed"}},
    ]

    streamed: list[str] = []
    response = _consume_codex_event_stream(iter(events), model="gpt-6.2-sol", on_text_delta=streamed.append)
    assert "".join(streamed).strip() == "Answer"
    assistant, _ = _normalize_codex_response(response)
    assert assistant.content == "Answer ([Source](https://example.com/doc))"


def test_streaming_without_annotations_strips_raw_markers_everywhere():
    marker = "\ue200cite\ue202turn223824view0\ue202turn192012search2\ue201"
    full_text = f"订房看橙色范围。 {marker}"
    events = [
        {"type": "response.output_item.added", "output_index": 0, "item": {"type": "message", "id": "msg_1", "role": "assistant"}},
        {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_1", "delta": full_text},
        {
            "type": "response.output_item.done",
            "output_index": 0,
            "item": {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": full_text}],
            },
        },
        {"type": "response.completed", "response": {"id": "resp_3", "status": "completed"}},
    ]

    streamed: list[str] = []
    response = _consume_codex_event_stream(iter(events), model="gpt-6.2-sol", on_text_delta=streamed.append)
    assert "\ue200" not in "".join(streamed)
    assistant, _ = _normalize_codex_response(response)
    assert assistant.content == "订房看橙色范围。"

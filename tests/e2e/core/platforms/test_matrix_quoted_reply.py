"""Drive Matrix quoted replies through the real gateway and a recording vision model."""

import base64
import threading
from pathlib import Path

import pytest

from tests.e2e.core.platforms._drv_matrix import MatrixDriver
from tests.e2e.core.platforms._helpers import Director, GatewayUnderTest
from tests.fakes.fake_llm_provider import FakeLLMServer, Text
from tests.fakes.platforms._standin import wait_until

pytestmark = [pytest.mark.platforms("linux"), pytest.mark.spawns_gateway_lookalike]
pytest.importorskip("mautrix", reason="requires the matrix extra")

FIRST_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aQ9sAAAAASUVORK5CYII="
SECOND_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


def _last_user(request: dict) -> tuple[str, list[str]]:
    last_user = next(message for message in reversed(request["messages"]) if message["role"] == "user")
    content = last_user["content"]
    if isinstance(content, str):
        return content, []
    return ("\n".join(part["text"] for part in content if part["type"] == "text"),
            [part["image_url"]["url"] for part in content if part["type"] == "image_url"])


def test_matrix_quoted_reply_model_turns(tmp_path: Path) -> None:
    driver = MatrixDriver()
    director = Director()
    tokens = ("image-thread", "image-timeline", "edited", "ordinary", "document", "gallery", "deleted", "busy-next")
    for token in tokens:
        director.script(token, Text(f"completed {token}"))
    busy_answer = Text("completed busy-hold")
    director.script("busy-hold", busy_answer)
    release_busy = threading.Event()

    def respond(record):
        answer = director(record)
        if answer is busy_answer:
            assert release_busy.wait(60), "busy Matrix turn was not released"
        return answer

    driver.start()
    try:
        with FakeLLMServer(respond) as llm:
            config = driver.gateway_config()
            config["agent"] = {"image_input_mode": "native"}
            config["model"] = {"supports_vision": True}
            config["display"] = {"busy_input_mode": "queue"}
            config["thread_sessions_per_user"] = True
            gateway = GatewayUnderTest(tmp_path, llm_base_url=llm.base_url, config=config,
                                       env=driver.gateway_env(), ready=driver.connected)
            try:
                driver.arm_readiness()
                gateway.start(timeout=120)
                _exercise_replies(driver, director, gateway)
                _exercise_busy_replies(driver, director, gateway, release_busy)
            finally:
                release_busy.set()
                gateway.stop()
    finally:
        driver.stop()


def _exercise_replies(driver: MatrixDriver, director: Director, gateway: GatewayUnderTest) -> None:
    server = driver.standin
    room = driver.room_id

    def user_turn(token, body, relation, *, root=None, fallback=""):
        server.post_content(room, driver.user_id, {
            "msgtype": "m.text", "body": f"{fallback}[in:{token}] {body}", "m.relates_to": relation,
        })
        wait_until(lambda: any(f"completed {token}" in event["content"]["body"]
                               for event in server.bot_messages(room, thread_root=root)),
                   f"Matrix reply for {token}", timeout=120,
                   on_timeout=lambda: gateway.tail() + "\n" + driver.describe())
        assert director.turns[token] == 1
        return _last_user(director.requests[token][-1])

    root = server.post(room, driver.bot_id, "Thread about camera angles")
    first_url = server.put_media(base64.b64decode(FIRST_PNG), media_id="first")
    second_url = server.put_media(base64.b64decode(SECOND_PNG), media_id="second")
    for thread in (root, None):
        thread_relation = {"rel_type": "m.thread", "event_id": thread} if thread else {}
        event_ids = []
        for name, url in (("first.png", first_url), ("second.png", second_url)):
            event_ids.append(server.post_content(room, driver.bot_id, {
                "msgtype": "m.image", "body": name, "url": url, "info": {"mimetype": "image/png"},
                "m.relates_to": thread_relation,
            }))
        token = "image-thread" if thread else "image-timeline"
        start = server.checkpoint()
        text, images = user_turn(token, "我想拍这个机位", {
            **thread_relation, "m.in_reply_to": {"event_id": event_ids[0]},
        }, root=thread)
        assert images == [f"data:image/png;base64,{FIRST_PNG}"]
        assert '[Replying to your previous message: "[image \'first.png\': attachment 1 of this message]"]' in text
        assert "我想拍这个机位" in text and "second.png" not in text
        calls = server.calls_after(start)
        assert [(call.params["room_id"], call.params["event_id"])
                for call in calls if call.method == "event"] == [(room, event_ids[0])]
        assert [call.params["media_id"] for call in calls if call.method == "media_download"] == ["first"]
        if thread:
            _check_ordinary_thread_turn(server, user_turn, thread, event_ids[1])

    original = server.post(room, driver.bot_id, "Partial answer")
    server.post_content(room, driver.bot_id, {
        "msgtype": "m.text", "body": "* Bring a wide-angle lens",
        "m.new_content": {"msgtype": "m.text", "body": "Bring a wide-angle lens"},
        "m.relates_to": {"rel_type": "m.replace", "event_id": original},
    })
    start = server.checkpoint()
    text, images = user_turn("edited", "Why?", {"m.in_reply_to": {"event_id": original}})
    assert '[Replying to your previous message: "Bring a wide-angle lens"]' in text
    assert "Partial answer" not in text and "Why?" in text and not images
    assert [call.params["event_id"] for call in server.calls_after(start) if call.method == "event"] == [original]
    _check_media_and_deleted_quotes(driver, user_turn, first_url)


def _check_ordinary_thread_turn(server, user_turn, root, latest_image) -> None:
    start = server.checkpoint()
    text, images = user_turn("ordinary", "Keep going", {
        "rel_type": "m.thread", "event_id": root, "is_falling_back": True,
        "m.in_reply_to": {"event_id": latest_image},
    }, root=root)
    assert "Keep going" in text and "[Replying to" not in text and not images
    assert not [call for call in server.calls_after(start) if call.method in {"event", "media_download"}]


def _check_media_and_deleted_quotes(driver, user_turn, first_url) -> None:
    server, room = driver.standin, driver.room_id
    doc_url = server.put_media(b"Tripod height: 120 cm\n", media_id="tripod")
    doc = {"msgtype": "m.file", "body": "tripod.txt", "url": doc_url, "info": {"mimetype": "text/plain"}}
    original = server.post_content(room, driver.bot_id, doc)
    start = server.checkpoint()
    text, images = user_turn("document", "How tall is the tripod?", {"m.in_reply_to": {"event_id": original}})
    assert '[Replying to your previous message: "[file \'tripod.txt\': attachment 1 of this message]"]' in text
    assert "tripod.txt" in text.split("\n\n", 1)[1] and not images
    assert [call.params["media_id"] for call in server.calls_after(start) if call.method == "media_download"] == [
        "tripod"
    ]

    picture = {"msgtype": "m.image", "body": "first.png", "url": first_url, "info": {"mimetype": "image/png"}}
    gallery = server.post_content(room, driver.bot_id, {
        "msgtype": "m.gallery", "body": "Camera kit",
        "itemtypes": [{**item, "itemtype": item["msgtype"]} for item in (doc, picture)],
    })
    start = server.checkpoint()
    text, images = user_turn("gallery", "Compare the items", {"m.in_reply_to": {"event_id": gallery}})
    assert ('[Replying to your previous message: "Camera kit\n[file \'tripod.txt\': attachment 1 of this message]\n'
            '[image \'first.png\': attachment 2 of this message]"]') in text
    assert text.count("Camera kit") == 1
    assert images == [f"data:image/png;base64,{FIRST_PNG}"]
    assert [call.params["media_id"] for call in server.calls_after(start) if call.method == "media_download"] == [
        "tripod", "first"
    ]

    deleted = server.post_content(room, driver.bot_id, {**picture, "body": "deleted photo"})
    server.redact(room, deleted)
    start = server.checkpoint()
    text, images = user_turn("deleted", "What was this?", {"m.in_reply_to": {"event_id": deleted}},
                             fallback=f"> <{driver.bot_id}> stale deleted photo\n\n")
    assert '[Replying to: "[quoted message unavailable: deleted]"]' in text
    assert "What was this?" in text and "deleted photo" not in text and not images
    assert not [call for call in server.calls_after(start) if call.method == "media_download"]


def _exercise_busy_replies(driver, director, gateway, release_busy) -> None:
    server, room = driver.standin, driver.room_id
    root = server.post(room, driver.bot_id, "Busy quote thread")
    first = server.post(room, driver.bot_id, "First quoted text", thread_root=root)
    second = server.post(room, driver.bot_id, "Second quoted text", thread_root=root)
    server.post(room, driver.user_id, "[in:busy-hold] Keep working", thread_root=root)
    def diagnostics():
        return gateway.tail() + "\n" + driver.describe()

    wait_until(lambda: director.turns.get("busy-hold") == 1, "blocked model request", on_timeout=diagnostics)
    start = server.checkpoint()
    server.post_batch(room, driver.user_id, [
        {"msgtype": "m.text", "body": f"[in:busy-next] {body}", "m.relates_to": {
            "rel_type": "m.thread", "event_id": root, "m.in_reply_to": {"event_id": quote},
        }} for quote, body in ((first, "Follow up on the first"), (second, "Follow up on the second"))
    ])
    wait_until(lambda: {call.params["event_id"] for call in server.calls_after(start) if call.method == "event"}
                       == {first, second}, "both quotes fetched during the held turn", on_timeout=diagnostics)
    # The next sync dispatches /status after the reply handlers. On a serial adapter
    # the command is also a barrier for committing the held busy-input burst.
    server.post(room, driver.user_id, "/status", thread_root=root)
    wait_until(lambda: any("Agent Running:** Yes" in event["content"]["body"]
                           for event in server.bot_messages(room, thread_root=root)),
               "status delivered while model is blocked", on_timeout=diagnostics)
    assert director.turns.get("busy-next", 0) == 0
    release_busy.set()
    wait_until(lambda: any("completed busy-next" in event["content"]["body"]
                           for event in server.bot_messages(room, thread_root=root)),
               "Matrix reply to the queued follow-up", timeout=120, on_timeout=diagnostics)
    assert director.turns["busy-next"] == 1
    text, images = _last_user(director.requests["busy-next"][0])
    assert not images
    for quote, body in (("First quoted text", "Follow up on the first"),
                        ("Second quoted text", "Follow up on the second")):
        assert text.count(f'[Replying to your previous message: "{quote}"]\n\n[in:busy-next] {body}') == 1

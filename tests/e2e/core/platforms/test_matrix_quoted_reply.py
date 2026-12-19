"""Drive Matrix quoted replies through the real gateway and a recording vision model."""

import base64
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
    tokens = ("image-thread", "image-timeline", "edited", "ordinary")
    for token in tokens:
        director.script(token, Text(f"completed {token}"))
    driver.start()
    try:
        with FakeLLMServer(director) as llm:
            config = driver.gateway_config()
            config["agent"] = {"image_input_mode": "native"}
            config["model"] = {"supports_vision": True}
            gateway = GatewayUnderTest(tmp_path, llm_base_url=llm.base_url, config=config,
                                       env=driver.gateway_env(), ready=driver.connected)
            try:
                driver.arm_readiness()
                gateway.start(timeout=120)
                _exercise_replies(driver, director, gateway)
            finally:
                gateway.stop()
    finally:
        driver.stop()


def _exercise_replies(driver: MatrixDriver, director: Director, gateway: GatewayUnderTest) -> None:
    server = driver.standin
    room = driver.room_id

    def user_turn(token, body, relation, *, root=None):
        server.post_content(room, driver.user_id, {
            "msgtype": "m.text", "body": f"[in:{token}] {body}", "m.relates_to": relation,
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


def _check_ordinary_thread_turn(server, user_turn, root, latest_image) -> None:
    start = server.checkpoint()
    text, images = user_turn("ordinary", "Keep going", {
        "rel_type": "m.thread", "event_id": root, "is_falling_back": True,
        "m.in_reply_to": {"event_id": latest_image},
    }, root=root)
    assert "Keep going" in text and "[Replying to" not in text and not images
    assert not [call for call in server.calls_after(start) if call.method in {"event", "media_download"}]

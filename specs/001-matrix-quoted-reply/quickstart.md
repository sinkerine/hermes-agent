# Quickstart: Validate Matrix Quoted Replies

## Prerequisites

Use the Nix development shell and an isolated `HERMES_HOME`. Tests use the local Matrix stand-in and a fake
model with `model.supports_vision: true`.

## Confirm the reported client's payload first

In a test thread, use the app from the screenshot to quote the latest image, then send an ordinary message.
View both events' source and compare `m.relates_to`. Expected: the quote has `is_falling_back` false or
absent, and the ordinary message has it `true` or has no `m.in_reply_to`.

## Automated checks

```bash
scripts/run_tests.sh tests/plugins/platforms/matrix/test_quoted_reply.py
scripts/run_tests.sh tests/plugins/platforms/matrix tests/gateway/test_matrix.py \
  tests/gateway/test_matrix_message_event_metadata.py tests/gateway/test_reply_to_injection.py
scripts/run_tests.sh tests/e2e/core/platforms/test_matrix_quoted_reply.py
python scripts/check
```

## Scenarios

| ID | Scenario | Expected | Covers |
|----|----------|----------|--------|
| Q1 | Quote the first of two images, in a thread and in the timeline | Model receives only that image as the quote | US1 |
| Q2 | Pointer-only text quote; same quote with inline fallback | Text and author appear once | US2 |
| Q3 | Quote a streamed, edited assistant answer | Final content, marked as its own | US2 |
| Q4 | Ordinary thread message after an image | No quote, no media, no event request | US3 |
| Q5 | Quote voice, audio file, document, video and gallery | Normal handling and order for each | US4 |
| Q6 | Deleted, forbidden, undecryptable and hanging lookup | One turn; unavailable note; 10 s deadline | US5 |
| Q7 | Quote with failed or oversized media | Caption and name kept; attachment marked unavailable | US5 |
| Q8 | Unauthorized or unmentioned sender quotes an image | No event request or download | FR-012 |
| Q9 | Encrypted original with an encrypted edit | Latest decrypted content | FR-014 |
| Q10 | Two quoted replies batched, queued and steered | Each quote stays beside its own reply | Edge case |
| Q11 | `/status` sent as a quoted reply | Command runs unchanged; no event request | FR-015 |

Q1-Q3, Q5-Q7, Q9 and Q10 must fail on the base. Q4, Q8 and Q11 guard existing behavior.

## Manual acceptance

Repeat the screenshot: quote an image the assistant sent in a thread and write "我想拍这个机位". The answer must
refer to that image without asking for it again.

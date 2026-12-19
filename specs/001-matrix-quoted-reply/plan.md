# Implementation Plan: Matrix Quoted Reply Context

**Branch**: `speckit-init` | **Date**: 2026-12-19 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/001-matrix-quoted-reply/spec.md`

## Summary

After a Matrix reply passes the existing gates, fetch the quoted event by ID, decrypt it if needed,
apply its latest edit, and cache its media. Deliver it through the existing `MessageEvent` reply and
media fields, so the gateway's `[Replying to ...]` pointer and media enrichment do the rest. Skip
pointers marked `is_falling_back`. Also keep a quote when its message is batched, merged or steered.

## Technical Context

**Language/Version**: Python, importable on 3.11

**Primary Dependencies**: existing `mautrix[encryption]==0.21.1`; no new dependency

**Storage**: existing media cache only; no new persistence

**Testing**: `scripts/run_tests.sh`; Matrix stand-in in `tests/fakes/platforms/matrix_standin.py`

**Target Platform**: Hermes messaging gateway with the Matrix extra (Linux)

**Project Type**: bundled platform plugin plus a small shared gateway fix

**Performance Goals**: no homeserver request for messages without a deliberate quote; one event request
per quote, plus media downloads and an uncached display-name lookup

**Constraints**: lookup, decryption and name resolution share a 10 s deadline; media keeps
`MATRIX_MAX_MEDIA_BYTES` and the 60-item gallery cap; `adapter.py` (2,982 lines) must not grow

**Scale/Scope**: one directly quoted message per reply; no new config key, tool or command

## Constitution Check

| Principle | Before research | After design |
|-----------|-----------------|--------------|
| I. Prompt cache | PASS | PASS: quote goes only into the new user turn; prompt and tools unchanged |
| II. Narrow core | PASS | PASS: Matrix logic stays in the plugin; shared change has existing consumers |
| III. Profiles and portability | PASS | PASS: runs in the existing inbound handler; no environment reads or paths added |
| IV. Code health | PASS | PASS: new topic module; reply parsing moves out of `adapter.py` without shims |
| V. Contract tests | PASS | PASS: behavior tests through the runner, with isolated `HERMES_HOME` |
| VI. Independent roles | PASS | PASS: two non-overlapping lanes, then one integrator |
| VII. Evidence gates | PASS | PASS: each story has a failing-first test in [quickstart.md](quickstart.md) |
| VIII. Human approval | PENDING | PENDING: no implementation until spec, plan and tasks are approved |

## Project Structure

### Documentation (this feature)

```text
specs/001-matrix-quoted-reply/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/reply-context.md
├── checklists/requirements.md
└── tasks.md                     # created by /speckit.tasks
```

### Source Code (repository root)

```text
plugins/platforms/matrix/
├── quoted_reply.py              # NEW: classify, fetch, decrypt, apply edit, describe, attach
├── adapter.py                   # call it from _build_inbound_event; move reply parsing out
└── adapter_gallery.py           # reuse item fetching for quoted media

gateway/
├── inbound_reply_context.py     # shared helper: event text with its own reply pointer
├── platforms/base.py            # _enqueue_text_event, merge_pending_message_event
├── run_busy.py                  # steer and redirect text
└── run_inbound.py               # steer text; reuse helper

tests/
├── plugins/platforms/matrix/test_quoted_reply.py
├── gateway/test_reply_to_injection.py
├── fakes/platforms/matrix_standin.py                  # GET event, bundled edits, redaction
└── e2e/core/platforms/test_matrix_quoted_reply.py

website/docs/user-guide/messaging/matrix.md
```

**Structure Decision**: Lane A owns the Matrix plugin, its unit tests, stand-in and docs. Lane B owns the
gateway files and `test_reply_to_injection.py`. The integrator owns the E2E test.

## Delivery Order

1. Confirm the reported client's payload (research R1). Stop if it is marked as a compatibility pointer.
2. Sequentially: pointer classification and text quotes, then images (the MVP).
3. In parallel: Lane A handles unavailable quotes; Lane B preserves quotes across batching, merging and steering.
4. Integrate, then add the other attachment kinds and documentation.
5. Independent review and final acceptance. [tasks.md](tasks.md) has the exact steps.

## Risks

- **Reported client payload**: not captured. If the app sets `is_falling_back: true` on deliberate thread
  quotes, they cannot be distinguished from ordinary messages, and FR-001 and FR-007 conflict.
- **Ordering**: a slow lookup can let the sender's next message arrive first. Media messages already have
  this property; the 10 s deadline bounds it for text.
- **Shared gateway change**: affects other platforms that supply quotes. Regression tests must show that
  messages without quotes are unchanged.
- **Encrypted history**: a quote sent before the bot had the room key cannot be decrypted and follows the
  unavailable path.

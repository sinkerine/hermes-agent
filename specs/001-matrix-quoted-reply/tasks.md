# Tasks: Matrix Quoted Reply Context

**Input**: Design documents from `specs/001-matrix-quoted-reply/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/reply-context.md, quickstart.md

**Tests**: Required. Write each test first and record its failure on the base. Q1-Q11 refer to quickstart.md.

**Format**: `[ID] [P?] [Story?] Description`. `[P]` marks tasks in a step with more than one lane.

**Shared files**, edited only by the integrator: `tests/fakes/platforms/matrix_standin.py`,
`plugins/platforms/matrix/adapter.py`, `tests/e2e/core/platforms/test_matrix_quoted_reply.py`, and these planning
documents. An executor working alone in a step is the integrator.

## Phase 1: Setup

**Purpose**: Settle the two questions that could change or block the work.

- [X] T001 Owner: capture `m.relates_to` from a deliberate thread quote and an ordinary thread message in the reported app, as described in specs/001-matrix-quoted-reply/quickstart.md. Stop and revise the plan if the deliberate quote has `is_falling_back: true`
  - Closed by the T026 result on 2026-12-19: the owner confirmed quotes work in the real app. The raw `m.relates_to` payload was not captured.
- [X] T002 Owner: approve specs/001-matrix-quoted-reply/spec.md, plan.md and tasks.md, plus the resource cost for running tests/e2e/core/platforms/test_matrix_quoted_reply.py at the end of Phases 5 and 7 and in final acceptance

### Execution

| Step | Lane A |
|------|--------|
| 1 | T001 |
| 2 | T002 |

---

## Phase 2: Foundational

**Purpose**: Quote lookup shared by every story. No story can start before it is done.

- [X] T003 Extend tests/fakes/platforms/matrix_standin.py with `GET /rooms/{room}/event/{event}`, bundled `m.replace` edits, redacted events, forced errors and delays; record each request; cover it in tests/e2e/core/platforms/test_matrix_standin_smoke.py
- [X] T004 Write failing tests in tests/plugins/platforms/matrix/test_quoted_reply.py for pointer classification, room-scoped lookup, text quotes with and without inline fallback, own and other authors, plain and encrypted edits from a matching sender and type, and rejection of mismatched edits (Q2, Q3, Q9; FR-001 to FR-004, FR-008 to FR-010, FR-013, FR-014)
- [X] T005 Create plugins/platforms/matrix/quoted_reply.py with the frozen `QuotedReply` from data-model.md, classification (R1), fetch, decryption and edit handling (R2-R4), and rendering per contracts/reply-context.md; bound lookup, decryption and name resolution by one 10 s deadline. Until T013, any lookup failure falls back to inline text if present
- [X] T006 Call the new module from `_build_inbound_event` in plugins/platforms/matrix/adapter.py after `_resolve_message_context`, and only for non-command replies; move the reply-fallback helpers and `_extract_reply_context` into quoted_reply.py with no shims, keeping adapter.py at or below 2,982 lines

### Execution

| Step | Lane A |
|------|--------|
| 1 | T003 → T004 → T005 → T006 |

---

## Phase 3: User Story 3 - Ordinary thread messages are not quotes (Priority: P1)

**Goal**: Compatibility pointers never add a quote. This precedes US1 so that images are never attached by mistake.

**Independent Test**: Post an image in a thread, then a plain follow-up; no quote, media or event request results.

- [X] T007 [US3] Add tests in tests/plugins/platforms/matrix/test_quoted_reply.py that a compatibility pointer leaves reply fields unset and makes no event request, copied fallback text is still stripped, a deliberate quote of the same latest message works, and unauthorized, unmentioned and slash-command replies make no event request (Q4, Q8, Q11; FR-007, FR-012, FR-015); fix plugins/platforms/matrix/quoted_reply.py as needed

### Execution

| Step | Lane A |
|------|--------|
| 1 | T007 |

---

## Phase 4: User Story 2 - Refer to a quoted text message (Priority: P1)

**Goal**: The model sees the quoted text, its author and the user's words as separate parts.

**Independent Test**: Quote the older of two messages with a pointer only; the model receives the older one.

- [X] T008 [US2] Add gateway-level tests in tests/plugins/platforms/matrix/test_quoted_reply.py that run the built event through `_prepend_inbound_reply_context` and check each text row of contracts/reply-context.md, in threads, the timeline and DMs; check that earlier history is unchanged (Q2, Q3; FR-002, FR-003, FR-009, FR-016); fix plugins/platforms/matrix/quoted_reply.py as needed

### Execution

| Step | Lane A |
|------|--------|
| 1 | T008 |

---

## Phase 5: User Story 1 - Ask about a quoted image (Priority: P1) 🎯 MVP

**Goal**: The reported case works: the model receives the quoted image with the question.

**Independent Test**: Quote the first of two assistant images, in a thread and in the timeline; only the first is attached.

- [X] T009 [US1] Write failing tests in tests/plugins/platforms/matrix/test_quoted_reply.py for plain and encrypted quoted images from the assistant, the user and another member, with and without captions, and for replies that carry their own image; assert own media comes first and positions match the contract (Q1; FR-004, FR-005, FR-014)
- [X] T010 [US1] Attach quoted images in plugins/platforms/matrix/quoted_reply.py through the adapter's existing capped download and cache path, with `media_urls`, `media_types` and `media_filenames` kept aligned and no HTTP URL fallback
- [X] T011 [US1] Write P1 journeys in tests/e2e/core/platforms/test_matrix_quoted_reply.py against the stand-in with a vision-enabled fake model: image quote in and outside a thread, edited assistant answer, and ordinary thread message (Q1-Q4; SC-001 to SC-003, SC-006)
- [X] T012 [US1] Verifier: on frozen source, run the Matrix and gateway suites and `python scripts/check` from quickstart.md, then tests/e2e/core/platforms/test_matrix_quoted_reply.py; check failing-first evidence for T004, T008 and T009

### Execution

| Step | Lane A |
|------|--------|
| 1 | T009 → T010 → T011 |
| 2 | T012 |

**Checkpoint**: MVP. The screenshot scenario works end to end.

---

## Phase 6: User Story 5 - Understand when a quote is unavailable (Priority: P2)

**Goal**: Failures keep the user's message and state what is missing. Quotes also survive merging and steering.

**Independent Test**: Quote a deleted message; one turn runs, with the new text and an unavailable note.

- [X] T013 [P] [US5] Write failing tests, then implement in plugins/platforms/matrix/quoted_reply.py and tests/plugins/platforms/matrix/test_quoted_reply.py: fixed reasons for deleted, forbidden, missing, undecryptable and timed-out messages and for failed or oversized images; keep captions, names and authors; never use inline text to restore a deleted message; exactly one event per reply; no raw errors, URLs or keys in the text (Q6, Q7; FR-011, SC-004, SC-005)
- [X] T014 [P] Write failing tests in tests/gateway/test_reply_to_injection.py that a second quoted message keeps its quote beside its own text when batched, merged as pending, steered and redirected, that no quote appears twice, and that messages without quotes are unchanged (Q10; SC-006)
- [X] T015 [P] Add one helper to gateway/inbound_reply_context.py that renders an event's text with its reply pointer (R8); use it in `_enqueue_text_event` and `merge_pending_message_event` in gateway/platforms/base.py, the steer and redirect paths in gateway/run_busy.py, and the steer and prepend paths in gateway/run_inbound.py
- [X] T016 [US5] Integrate both lanes and rerun tests/plugins/platforms/matrix/test_quoted_reply.py and tests/gateway/test_reply_to_injection.py on the result
- [X] T017 [US5] Verifier: without E2E, run the Matrix and gateway suites from quickstart.md, the other platforms' batching, merge and steer tests, and `python scripts/check` on frozen source

### Execution

| Step | Lane A | Lane B |
|------|--------|--------|
| 1 | T013 | T014 → T015 |
| 2 | T016 | |
| 3 | T017 | |

---

## Phase 7: User Story 4 - Quote other attachments (Priority: P2)

**Goal**: Quoted files, voice messages, videos and galleries behave as if newly sent.

**Independent Test**: Quote one of each kind and check that its content reaches the matching existing handler.

- [X] T018 [US4] Write failing tests in tests/plugins/platforms/matrix/test_quoted_reply.py for voice (transcribed), audio file (not transcribed), document, video, gallery order and 60-item cap, partly failed gallery, and a reply with its own attachment (Q5, Q7; FR-006)
- [X] T019 [US4] Support these kinds in plugins/platforms/matrix/quoted_reply.py, reusing gallery parsing and fetching from plugins/platforms/matrix/adapter_gallery.py; set the message type as decided in research R6
- [X] T020 [US4] Add journeys to tests/e2e/core/platforms/test_matrix_quoted_reply.py for a quoted document and gallery, a deleted quote, and two quoted replies sent while the assistant is busy (Q5, Q6, Q10)
- [X] T021 [US4] Document quoted replies, supported attachments and unavailable quotes in website/docs/user-guide/messaging/matrix.md (FR-017)
- [X] T022 [US4] Verifier: on frozen source, run every command in quickstart.md, including tests/e2e/core/platforms/test_matrix_quoted_reply.py, and check failing-first evidence for T013, T014 and T018

### Execution

| Step | Lane A |
|------|--------|
| 1 | T018 → T019 → T020 → T021 |
| 2 | T022 |

---

## Phase 8: Review and Acceptance

- [X] T023 Reviewer: review the full diff against spec.md, contracts/reply-context.md and the constitution, with attention to access checks, deleted content and the shared gateway change; at most three rounds
- [X] T024 Integrator: fix confirmed Critical and Important findings in the affected files, with a test for each in tests/plugins/platforms/matrix/test_quoted_reply.py or tests/gateway/test_reply_to_injection.py; if there are none, record that
- [X] T025 Verifier: final acceptance on frozen source; run every automated check in specs/001-matrix-quoted-reply/quickstart.md, including E2E
- [X] T026 Owner: repeat the screenshot scenario in the real app, per Manual acceptance in specs/001-matrix-quoted-reply/quickstart.md (SC-002)

### Execution

| Step | Lane A |
|------|--------|
| 1 | T023 |
| 2 | T024 |
| 3 | T025 |
| 4 | T026 |

---

## Dependencies

```text
Setup → Foundational → US3 → US2 → US1 (MVP) → US5 + gateway → US4 → Review
```

The stories share one module and one test file, so they run in sequence. The gateway lane is the only work
with separate paths. US5 precedes US4 so that attachment failures already have a defined result.

## Acceptance Coverage

| Criterion | Tasks | Criterion | Tasks |
|-----------|-------|-----------|-------|
| US1 scenarios 1-4 | T009, T011 | US5 scenarios 1-2 | T013, T018, T020 |
| US2 scenarios 1-4 | T004, T008, T011 | SC-001 | T004, T009, T011 |
| US3 scenarios 1-2 | T007, T011 | SC-002 | T011, T026 |
| US4 scenarios 1-3 | T018, T020 | SC-003 | T007, T011 |
| FR-001 to FR-004 | T004, T008, T009 | SC-004, SC-005 | T013 |
| FR-005, FR-006 | T009, T018 | SC-006 | T011, T014 |
| FR-007, FR-012, FR-015 | T007 | FR-016 | T008 |
| FR-008 to FR-010, FR-013, FR-014 | T004, T009 | FR-017 | T021 |
| FR-011 | T013 | Batching and steering edge case | T014, T020 |

## Implementation Strategy

Deliver Phases 1-5 first; they fix the reported failure. Continue with failures and gateway merging, then the
remaining attachment kinds. Do not release the MVP alone: until Phase 6, a failed lookup is silent.

# Feature Specification: Matrix Quoted Reply Context

**Feature Branch**: `speckit-init` (no separate feature branch created)

**Created**: 2026-12-19

**Status**: Draft

**Input**: User description: "support llm to referring to the quoted reply (both in thread and outside thread) in matrix", with a screenshot of the failure.

## Background

In the reported case, the user was inside a Matrix thread, quoted an image the assistant had sent
earlier (`qsm_1.jpg`), and wrote "我想拍这个机位" ("I want to shoot from this spot"). The assistant
answered that the message had no image and that it could not see which one was quoted.

Today the assistant learns what was quoted only when the sender's Matrix app copies the quoted text
into the reply. Many current apps send only a pointer to the quoted message, so the quote is lost.
Quoted attachments are never passed on in either case.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ask about a quoted image (Priority: P1)

A user quotes an image and asks about it. The assistant sees that image, whoever sent it, and answers
without asking for it again. This works inside a thread and in the main room timeline.

**Why this priority**: This is the reported failure. "This one" has no meaning without the image.

**Independent Test**: Have the assistant send two different images, quote the first with "what is in
this picture?", and confirm the answer describes the first. Repeat in a thread and in the main timeline.

**Acceptance Scenarios**:

1. **Given** a thread where the assistant sent several images, **When** the user quotes one and writes
   "我想拍这个机位", **Then** the assistant receives that image with the question, and no other image
   from the thread is attached as the quoted one.
2. **Given** the same images in the main timeline, **When** the user quotes one there, **Then** the
   result is the same.
3. **Given** an image sent by the user or another room member, **When** the user quotes it, **Then** the
   assistant receives that image and is told who sent it.
4. **Given** an image with a caption, **When** the user quotes it, **Then** the assistant receives both
   the image and the caption.

---

### User Story 2 - Refer to a quoted text message (Priority: P1)

A user quotes an earlier text message and writes a short follow-up such as "explain this". The
assistant knows exactly which message is meant, whichever Matrix app was used.

**Why this priority**: Text is the most common kind of quote and fails for the same reason.

**Independent Test**: Send two unrelated messages, quote the older one with "translate this" from an
app that sends only a pointer, and confirm the older one is translated.

**Acceptance Scenarios**:

1. **Given** a reply that carries only a pointer to the quoted message, **When** it arrives in a thread
   or the main timeline, **Then** the assistant receives the quoted text, its author, and the user's
   new text as clearly separate parts.
2. **Given** a reply from an app that copies the quoted text into the message, **When** it arrives,
   **Then** the quote appears once and the user's new text does not contain the copied part.
3. **Given** a quoted message that was edited, such as a streamed assistant answer, **When** the user
   quotes it, **Then** the assistant receives its latest content.
4. **Given** a quoted message written by the assistant, **When** the user quotes it, **Then** the
   assistant is told that the quoted message is its own.

---

### User Story 3 - Ordinary thread messages are not treated as quotes (Priority: P1)

A user types in a thread without quoting anything. Matrix apps commonly attach a hidden pointer to the
latest thread message for the benefit of older apps. The assistant does not mistake it for a quote.

**Why this priority**: Without this, the fix would add a false quote to almost every thread message,
misleading the assistant and adding cost.

**Independent Test**: Post an image in a thread, then send a plain follow-up in that thread, and
confirm that neither a quote nor the image is added to the follow-up.

**Acceptance Scenarios**:

1. **Given** a thread whose latest message is an image, **When** the user sends an ordinary thread
   message carrying only the compatibility pointer, **Then** no quote or quoted attachment is added.
2. **Given** the same thread, **When** the user deliberately quotes that latest message, **Then** the
   quote and image are added.

---

### User Story 4 - Quote other attachments (Priority: P2)

A user quotes a file, voice message, video or gallery and asks about it. The assistant can use the
quoted attachment as if the user had just sent it.

**Why this priority**: It completes the behavior, but quoted images and text cover the main need.

**Independent Test**: Quote one attachment of each kind and ask a question answerable only from its
content.

**Acceptance Scenarios**:

1. **Given** an earlier document, voice message or video, **When** the user quotes it, **Then** the
   assistant receives it with the same handling as a newly sent attachment of that kind.
2. **Given** an earlier gallery, **When** the user quotes it, **Then** the assistant receives its items
   in their original order, within the existing gallery limit.
3. **Given** a reply that has its own attachment, **When** it quotes another attachment, **Then** the
   assistant receives both and can tell which one was quoted.

---

### User Story 5 - Understand when a quote is unavailable (Priority: P2)

A user quotes a message the assistant cannot read. The assistant still handles the new text, knows a
quote was intended, and can say it was unavailable instead of claiming nothing was quoted.

**Why this priority**: Failures should be rare, but a lost message or misleading answer is worse than
a clear limitation.

**Independent Test**: Quote a deleted message and confirm the new text is answered once and the
assistant knows the quoted content was unavailable.

**Acceptance Scenarios**:

1. **Given** a quoted message that is deleted, inaccessible or cannot be decrypted, **When** the reply
   arrives, **Then** the user's text is processed and the assistant is told the quote is unavailable.
2. **Given** a quoted attachment that cannot be retrieved or exceeds existing limits, **When** the reply
   arrives, **Then** any available caption, file name and author are still provided, and the assistant
   is told the attachment is unavailable.

### Edge Cases

- The quoted message is itself a reply: only the directly quoted message is included, not the chain.
- The quoted message is the thread's first message: a deliberate quote of it is included.
- The quoted message is outside the current thread but in the same room: it is included, and the
  conversation stays in the thread where the reply was sent.
- The pointer refers to a message from another room: its content is not included.
- The quoted message is already in the conversation history: the quote is still included, because it
  identifies which message is meant.
- The quoted message is an image without a caption: its file name is not presented as the author's words.
- The reply is a slash command: the command runs as it does today, and the quote does not change its arguments.
- Several replies arrive while the assistant is busy: each quote stays associated with its own reply.
- The quoted text mentions the assistant: that mention does not count as the user mentioning it.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST identify the message a user deliberately quotes in Matrix, in threads, in
  the main room timeline, and in direct messages.
- **FR-002**: The system MUST provide the quoted message's text or caption to the assistant even when the
  reply carries only a pointer to it.
- **FR-003**: The system MUST identify the quoted message's author and whether it was the assistant.
- **FR-004**: The system MUST keep quoted content distinguishable from the user's new text and attachments.
- **FR-005**: The system MUST provide quoted images to the assistant as viewable images wherever newly
  sent images are supported.
- **FR-006**: The system MUST provide quoted files, voice messages, videos and galleries with the same
  handling, order and limits that apply when they are newly sent.
- **FR-007**: The system MUST NOT treat a thread compatibility pointer as a deliberate quote.
- **FR-008**: The system MUST use the latest available content of an edited quoted message.
- **FR-009**: The system MUST include each quote once and MUST remove any copy of it from the user's new text.
- **FR-010**: The system MUST include only the directly quoted message and MUST NOT follow a chain of quotes.
- **FR-011**: The system MUST process the user's reply exactly once when the quote is unavailable, and
  MUST tell the assistant which part is unavailable.
- **FR-012**: The system MUST NOT retrieve quoted content until the reply has passed the existing sender,
  room and mention checks.
- **FR-013**: The system MUST NOT provide quoted content from a room other than the one containing the reply.
- **FR-014**: The system MUST support quotes in encrypted rooms whenever the assistant can decrypt the
  quoted message, and MUST apply existing attachment safety checks to quoted attachments.
- **FR-015**: Quotes MUST NOT change which conversation handles the reply, whether a mention is required,
  or how a command is interpreted.
- **FR-016**: Quoted content MUST be added only to the turn containing the reply and MUST NOT alter
  earlier conversation content.
- **FR-017**: The Matrix user documentation MUST describe quoted replies, including unavailable quotes.

### Key Entities

- **Reply**: The user's new message, with its own text and attachments, its room and optional thread.
- **Quoted message**: The single earlier message the user deliberately refers to, with its author, latest
  text or caption, attachments and availability.
- **Compatibility pointer**: A reference added by an app to an ordinary thread message. It does not
  express the user's intent to quote.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a test set covering text and image quotes, in and outside threads, from the user, the
  assistant and another member, 100% of readable quotes reach the assistant with the correct content
  and author.
- **SC-002**: The reported scenario succeeds: the assistant uses the quoted image without asking the user
  to resend or identify it.
- **SC-003**: None of the ordinary thread messages in the test set gain a quote or quoted attachment.
- **SC-004**: 100% of replies with unavailable quotes are processed exactly once, with the missing part
  identified to the assistant.
- **SC-005**: An unresponsive quote lookup delays processing of the user's text by no more than 10 seconds,
  excluding attachment downloads, which follow existing limits.
- **SC-006**: Messages without quotes show no change in content, routing or number of responses.

## Assumptions

- Scope is messages received from Matrix. How the assistant quotes messages in its own replies is
  unchanged. Other platforms change in one way only: a quote they already supply is no longer lost when
  its reply is combined with another message or added to a running turn.
- An authorized user who quotes another member's message intends to share it with the assistant, even if
  that member cannot command the assistant. The quoted text is context, not an instruction from its author.
- The assistant can access only messages that the homeserver and room history settings let it read.
- Image understanding depends on the configured model or existing image-description support.
- Quoting the assistant does not replace a required mention. Changing mention rules is out of scope.
- The screenshot establishes the visible failure. The exact message sent by the app was not captured, so
  planning must confirm that it contained a deliberate quote pointer rather than only a compatibility pointer.

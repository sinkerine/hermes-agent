# Research: Matrix Quoted Reply Context

## R1. Telling a quote from a compatibility pointer

- **Decision**: `m.in_reply_to` is a deliberate quote unless `rel_type` is `m.thread` and
  `is_falling_back` is exactly `true`.
- **Rationale**: the Matrix client-server spec says the flag defaults to `false`, and that a thread message
  with it false or absent is a real reply within the thread.
- **Alternatives considered**: treating a pointer to the latest thread message as compatibility. Rejected:
  it would drop deliberate quotes of the latest message (User Story 3, scenario 2).
- **Open verification**: capture `m.relates_to` from the reported app. The screenshot does not show it.

## R2. Getting the quoted content

- **Decision**: call `client.get_event(room_id, event_id)` after `_resolve_message_context` succeeds.
- **Rationale**: current code reads only the inline `> ` fallback, which many clients omit. The request is
  scoped to the room, and the server applies history visibility. Calling after the gates meets FR-012.
- **Alternatives considered**: a local cache of seen events. Rejected: it misses older messages and
  restarts, and adds state. Inline fallback remains the backup when the lookup fails.

## R3. Edited messages

- **Decision**: use `unsigned["m.relations"]["m.replace"]` when present, reading `m.new_content`. Accept
  it only if sender and event type match the original.
- **Rationale**: since Matrix 1.7 servers bundle the latest edit and leave the original content intact.
  Streamed assistant answers are edits, so the original alone may hold only the first words.
- **To verify in the first test**: that mautrix's typed `unsigned` keeps `m.relations`. If it does not,
  read the same endpoint as raw JSON through `client.api.request`.

## R4. Encrypted rooms

- **Decision**: decrypt the original and its bundled edit with `client.crypto.decrypt_megolm_event`.
- **Rationale**: `get_event` in mautrix 0.21.1 returns the event without decrypting it. Missing keys or no
  decryptor means the quote is unavailable.

## R5. Delivering text, author and status

- **Decision**: put everything the model needs about the quote in `reply_to_text`: another author's name,
  text or caption, attachment descriptions, and any unavailable part. Set the existing author fields and
  `reply_to_is_own_message`.
- **Rationale**: the gateway emits a pointer only when `reply_to_text` is non-empty, and does not render
  the author fields. The existing `[Replying to ...]` shape is recognized by the context compressor and
  keeps quote text out of the user's words.
- **Alternatives considered**: appending notes to `event.text`. Rejected: it mixes quote status with user
  text. Changing the shared pointer format: rejected, it alters other platforms and the compressor.

## R6. Media

- **Decision**: reuse the Matrix download, decryption, size and gallery paths. Append quoted media after the
  reply's own media and state its attachment positions in the quote. A text reply adopts the quoted media's
  type, except that it stays `TEXT` for a voice message.
- **Rationale**: ordinary audio files must not be transcribed, while voice messages must. With `TEXT` and an
  audio MIME type, the gateway already transcribes. This matches Telegram's replied-to media behavior.
- **Constraint**: no HTTP URL fallback for quoted media; a failed download is reported as unavailable.

## R7. Commands

- **Decision**: do not fetch quotes for slash commands.
- **Rationale**: commands such as `/stop` must not wait on a lookup, and the spec requires current behavior.

## R8. Batching, merging and steering

- **Decision**: when an event with a quote is merged into another or steered, put its rendered pointer
  directly before its own text. An event that opens a turn keeps using the normal path, so it appears once.
- **Rationale**: `_enqueue_text_event`, `merge_pending_message_event` and the steer paths use only
  `event.text`, so the later message's reply fields are lost.
- **Alternatives considered**: a Matrix-only branch. Rejected: the loss is in shared code and affects every
  platform that supplies quotes.

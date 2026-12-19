# Data Model: Matrix Quoted Reply Context

No persistent data is added.

## QuotedReply (frozen, in-memory)

| Field | Meaning |
|-------|---------|
| `event_id` | Quoted event ID |
| `author_id`, `author_name` | Quoted author; empty when unknown |
| `is_own` | Author is the assistant |
| `text` | Latest text or caption, without nested reply fallback |
| `content` | Latest decrypted content, used to load media |
| `unavailable` | Reason, or empty when the event was read |

## States

```text
no pointer / compatibility pointer / command -> no lookup
deliberate quote -> lookup -> readable -> media loaded | media partly or fully unavailable
                           -> unavailable (redacted, forbidden, missing, undecryptable, timed out)
                              -> fixed notice, with inline fallback only for transient or decryption failures
```

Inline fallback text and author are retained only after a timeout, transport or homeserver error
(5xx), rate limit (HTTP 429 or `M_LIMIT_EXCEEDED`), or a decryption failure. A missing, inaccessible, redacted, or rejected target
(including room/ID mismatch or non-message event) shows only a fixed notice.

## Mapping to MessageEvent

| MessageEvent field | Value |
|--------------------|-------|
| `reply_to_message_id` | `event_id`; unset for a compatibility pointer |
| `reply_to_text` | Rendered quote; see [contract](contracts/reply-context.md) |
| `reply_to_author_id`, `reply_to_author_name` | Quoted author |
| `reply_to_is_own_message` | `is_own` |
| `media_urls`, `media_types`, `media_filenames` | Own media, then quoted media; lists stay aligned |
| `text` | User's new text only |

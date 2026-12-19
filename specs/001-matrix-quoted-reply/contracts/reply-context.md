# Contract: Model-Facing Reply Context

The outer shape is the gateway's existing pointer and does not change.

| Quote | Pointer before the user's text |
|-------|--------------------------------|
| Other author's text | `[Replying to: "Alice: Meet at 8"]` |
| Assistant's text | `[Replying to your previous message: "Meet at 8"]` |
| Assistant's image, no caption | `[Replying to your previous message: "[image 'qsm_1.jpg': attachment 1 of this message]"]` |
| Captioned image | Caption, then the attachment description on a new line |
| Failed attachment | Any caption, then `[image 'qsm_1.jpg': unavailable, download failed]` |
| Unreadable message | `[Replying to: "[quoted message unavailable: deleted]"]` |

## Rules

- Attachment positions are 1-based and count the reply's own attachments first. Only generated
  Matrix descriptors can shift when turns merge. Matrix quote text, captions and author names use
  visible alternate delimiters for lookalike frames and descriptors. The assembled prose is
  escaped before generated notes are added on separate lines. Author names stay on one line,
  and quoted cache filenames, attachment metadata, and descriptors use the same safe basename.
  Filename delimiter substitutions do not increase its UTF-8 byte length.
- Quoted galleries describe the first 60 items in order and report any further items as one count.
- An uncaptioned file name appears only in the attachment description, never as the author's words.
- Reasons are fixed phrases. Raw exceptions, media URLs and keys MUST NOT appear.
- A compatibility pointer, or a message without a pointer, produces no reply context.
- When messages are merged or steered, each quote directly precedes the text of its own reply.

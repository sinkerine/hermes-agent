"""Render OpenAI Responses ``url_citation`` annotations and strip raw internal cite markers.

OpenAI Responses / Codex streams can emit private-use citation tokens such as
``\\ue200cite\\ue202turn223824view0\\ue202turn192012search2\\ue201`` alongside (or without)
``url_citation`` annotations.  This module converts mapped citations into Markdown links
for user-visible text, removes unmapped internal markers without guessing URLs, and
filters raw markers out of live streaming deltas so previews never leak them.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

CITATION_START = "\ue200"
CITATION_STOP = "\ue201"
CITATION_DELIMITER = "\ue202"

_RAW_CITATION_RE = re.compile(r"\ue200(?:cite|filecite)\ue202[^\ue200\ue201]*\ue201")
_CITATION_PREFIXES = (
    f"{CITATION_START}cite{CITATION_DELIMITER}",
    f"{CITATION_START}filecite{CITATION_DELIMITER}",
)
_MAX_STREAM_MARKER_LEN = 512
_TRIM_PRECEDING_SPACE_BEFORE = frozenset("\n\r.,;:!?。，；：！？、）)]")


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        value = obj.get(name, default)
    else:
        value = getattr(obj, name, default)
    return value if value is not None else default


def _is_valid_index(value: Any, upper: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= upper


def _sanitize_markdown_label(title: str, url: str) -> str:
    label = " ".join(title.split()).strip()
    if not label:
        host = (urlparse(url).netloc or "").strip()
        if host.lower().startswith("www."):
            host = host[4:]
        label = host or "source"
    return label.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _sanitize_markdown_url(url: str) -> str:
    return url.strip().replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _format_links(links: list[tuple[str, str]]) -> str:
    rendered = ", ".join(f"[{label}]({url})" for label, url in links)
    return f"({rendered})"


def _strip_raw_citations(text: str) -> str:
    if CITATION_START not in text:
        return text
    matches = list(_RAW_CITATION_RE.finditer(text))
    if not matches:
        return text
    parts: list[str] = []
    cursor = 0
    for match in matches:
        start, end = match.start(), match.end()
        prefix = text[cursor:start]
        next_char = text[end] if end < len(text) else ""
        if prefix and prefix[-1] in (" ", "\t"):
            if not next_char or next_char in _TRIM_PRECEDING_SPACE_BEFORE or next_char in (" ", "\t"):
                prefix = prefix.rstrip(" \t")
        parts.append(prefix)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def render_responses_citations(text: str, annotations: Any = None) -> str:
    """Convert Responses ``url_citation`` annotations into Markdown links and strip raw cite markers."""
    if not isinstance(text, str) or not text:
        return text
    has_annotations = isinstance(annotations, (list, tuple)) and bool(annotations)
    if not has_annotations and CITATION_START not in text:
        return text

    result = text
    if has_annotations:
        grouped: dict[tuple[int, int], list[tuple[str, str]]] = {}
        seen_urls: dict[tuple[int, int], set[str]] = {}
        text_len = len(text)
        for ann in annotations:
            if _field(ann, "type") != "url_citation":
                continue
            raw_url = _field(ann, "url", "")
            if not isinstance(raw_url, str):
                continue
            url = raw_url.strip()
            if not url.startswith(("http://", "https://")):
                continue
            start_idx = _field(ann, "start_index")
            end_idx = _field(ann, "end_index")
            if not (_is_valid_index(start_idx, text_len) and _is_valid_index(end_idx, text_len)):
                continue
            if start_idx > end_idx:
                continue
            span_key = (start_idx, end_idx)
            url_set = seen_urls.setdefault(span_key, set())
            if url in url_set:
                continue
            url_set.add(url)
            raw_title = _field(ann, "title", "")
            title = raw_title if isinstance(raw_title, str) else ""
            grouped.setdefault(span_key, []).append(
                (_sanitize_markdown_label(title, url), _sanitize_markdown_url(url))
            )

        if grouped:
            last_start = len(result)
            for (start_idx, end_idx) in sorted(grouped.keys(), key=lambda s: (s[1], s[0]), reverse=True):
                if end_idx > last_start:
                    continue
                links = grouped[(start_idx, end_idx)]
                span = result[start_idx:end_idx]
                if _RAW_CITATION_RE.search(span):
                    formatted = _format_links(links)
                    replaced = _RAW_CITATION_RE.sub(lambda _m: formatted, span, count=1)
                    replaced = _strip_raw_citations(replaced)
                    result = result[:start_idx] + replaced + result[end_idx:]
                    last_start = start_idx
                    continue

                missing = [(label, url) for label, url in links if url not in span]
                if not missing:
                    last_start = start_idx
                    continue

                formatted = _format_links(missing)
                prev_char = result[end_idx - 1] if end_idx > 0 else ""
                sep = "" if (not prev_char or prev_char.isspace() or prev_char in "([（") else " "
                result = result[:end_idx] + sep + formatted + result[end_idx:]
                last_start = start_idx

    return _strip_raw_citations(result)


def _could_be_citation_prefix(buf: str) -> bool:
    if len(buf) > _MAX_STREAM_MARKER_LEN or "\n" in buf or "\r" in buf:
        return False
    for prefix in _CITATION_PREFIXES:
        if len(buf) < len(prefix):
            if prefix.startswith(buf):
                return True
        elif buf.startswith(prefix):
            return True
    return False


class StreamingCitationFilter:
    """Suppress raw ``\\ue200cite\\ue202...\\ue201`` tokens across incremental streaming deltas."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, delta: str) -> str:
        if not delta:
            return ""
        if not self._buf and CITATION_START not in delta:
            return delta

        data = self._buf + delta
        self._buf = ""
        out: list[str] = []
        pos = 0
        n = len(data)
        while pos < n:
            start = data.find(CITATION_START, pos)
            if start == -1:
                out.append(data[pos:])
                break
            if start > pos:
                out.append(data[pos:start])
            stop = data.find(CITATION_STOP, start + 1)
            if stop != -1:
                token = data[start : stop + 1]
                if not _RAW_CITATION_RE.fullmatch(token):
                    out.append(token)
                pos = stop + 1
                continue
            remainder = data[start:]
            if _could_be_citation_prefix(remainder):
                self._buf = remainder
                break
            out.append(CITATION_START)
            pos = start + 1
        return "".join(out)

    def flush(self) -> str:
        if not self._buf:
            return ""
        pending = self._buf
        self._buf = ""
        if any(pending.startswith(prefix) for prefix in _CITATION_PREFIXES):
            return ""
        return pending

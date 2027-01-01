"""Safe HTML formatting, message splitting and compact Russian formatters."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone

MAX_MESSAGE_LEN = 4096
MAX_RICH_MESSAGE_LEN = 32768
_TAG_RE = re.compile(r"<[^>]+>")
_VOID_TAGS = {"br", "hr", "img", "input", "meta", "link"}


def escape_html(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=False)


def html_bold(value) -> str:
    return f"<b>{escape_html(value)}</b>"


def html_code(value) -> str:
    return f"<code>{escape_html(value)}</code>"


def html_pre(value) -> str:
    return f"<pre>{escape_html(value)}</pre>"


def html_quote(value) -> str:
    return f"<blockquote>{escape_html(value)}</blockquote>"


def strip_html(value) -> str:
    text = _TAG_RE.sub("", str(value or ""))
    return html.unescape(text)


def html_table(headers, rows) -> str:
    """Render a compact HTML table for rich messages / readable fallback."""
    parts = ["<table>"]
    if headers:
        parts.append("<tr>")
        for header in headers:
            parts.append(f"<th>{escape_html(header)}</th>")
        parts.append("</tr>")
    for row in rows or ():
        parts.append("<tr>")
        for cell in row:
            parts.append(f"<td>{escape_html(cell)}</td>")
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


def clip(text, limit: int = 120, ellipsis: str = "…") -> str:
    value = " ".join(str(text if text is not None else "").split())
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 120
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    if limit <= len(ellipsis):
        return value[:limit]
    return value[: limit - len(ellipsis)].rstrip() + ellipsis


def split_message(text, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    """Split plain text into chunks no longer than limit."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = MAX_MESSAGE_LEN
    if limit <= 0:
        limit = MAX_MESSAGE_LEN
    remaining = str(text or "").strip()
    if not remaining:
        return []
    if len(remaining) <= limit:
        return [remaining]
    chunks = []
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = window.rfind("\n")
        if cut < limit // 2:
            space = window.rfind(" ")
            if space > cut:
                cut = space
        if cut <= 0:
            cut = limit
        chunk = remaining[:cut].rstrip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[cut:].lstrip()
        if not remaining:
            break
    if remaining:
        chunks.append(remaining)
    return chunks


def _split_tag(tag: str) -> tuple[bool, bool, str]:
    """Return (is_closing, is_self_closing, name) for an HTML tag string."""
    inner = tag[1:-1].strip()
    closing = inner.startswith("/")
    if closing:
        inner = inner[1:].strip()
    self_closing = inner.endswith("/") or inner.split(" ", 1)[0].lower() in _VOID_TAGS
    name = inner.split(" ", 1)[0].rstrip("/").lower()
    return closing, self_closing, name


def split_html(text, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    """Split light HTML into <= limit chunks while keeping tags balanced.

    If the markup is too irregular or a single token cannot fit, fall back to
    escaped plain text chunks so a response is never lost.
    """
    raw = str(text or "").strip()
    if not raw:
        return []
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = MAX_MESSAGE_LEN
    if limit <= 0:
        limit = MAX_MESSAGE_LEN
    if len(raw) <= limit:
        return [raw]

    tokens = re.findall(r"<[^>]+>|[^<]+", raw)
    chunks: list[str] = []
    current = ""
    open_stack: list[tuple[str, str]] = []

    def close_tags(stack):
        return "".join(f"</{name}>" for _tag, name in reversed(stack))

    def reopen_tags(stack):
        return "".join(tag for tag, _name in stack)

    for token in tokens:
        if token.startswith("<") and token.endswith(">"):
            closing, self_closing, name = _split_tag(token)
            if closing:
                for idx in range(len(open_stack) - 1, -1, -1):
                    if open_stack[idx][1] == name:
                        del open_stack[idx]
                        break
            elif not self_closing:
                open_stack.append((token, name))
            if len(current) + len(token) > limit and current.strip():
                closing_str = close_tags(open_stack[:-1] if not closing else open_stack)
                if not closing and not self_closing:
                    opening_stack = open_stack[:-1]
                elif closing:
                    opening_stack = list(open_stack)
                    # Re-add the tag just closed for the next chunk.
                    opening_stack.append((token.replace("</", "<", 1), name))
                else:
                    opening_stack = list(open_stack)
                chunks.append(current + closing_str)
                current = reopen_tags(opening_stack) + token
            else:
                current += token
            continue

        text_token = token
        while text_token:
            available = limit - len(current) - len(close_tags(open_stack))
            if available <= 0:
                chunks.append(current + close_tags(open_stack))
                current = reopen_tags(open_stack)
                available = limit - len(current) - len(close_tags(open_stack))
                if available <= 0:
                    # Limit is too small for open tags; fall back to plain.
                    return split_message(strip_html(raw), limit)
            if len(text_token) <= available:
                current += text_token
                text_token = ""
            else:
                cut = available
                window = text_token[:cut]
                space = max(window.rfind(" "), window.rfind("\n"))
                if space > cut // 2:
                    cut = space + 1
                # Do not split inside an HTML entity like &amp;
                amp = window.rfind("&")
                if amp != -1 and ";" not in window[amp:]:
                    if amp > cut // 2:
                        cut = amp
                if cut <= 0:
                    cut = available
                current += text_token[:cut]
                chunks.append(current + close_tags(open_stack))
                current = reopen_tags(open_stack)
                text_token = text_token[cut:].lstrip()

    if current.strip() or (current and current not in chunks):
        chunks.append(current + close_tags(open_stack))
    cleaned = [chunk for chunk in chunks if chunk.strip()]
    if not cleaned:
        return split_message(strip_html(raw), limit)
    if any(len(chunk) > limit for chunk in cleaned):
        return split_message(strip_html(raw), limit)
    return cleaned


def format_duration(seconds) -> str:
    """Compact Russian duration: 12с, 5м, 2ч 5м, 3д."""
    try:
        total = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        return "0с"
    if total < 60:
        return f"{total}с"
    minutes, sec = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}м"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        if minutes:
            return f"{hours}ч {minutes}м"
        return f"{hours}ч"
    days, hours = divmod(hours, 24)
    if days < 30:
        if hours:
            return f"{days}д {hours}ч"
        return f"{days}д"
    months, days = divmod(days, 30)
    if days:
        return f"{months}мес {days}д"
    return f"{months}мес"


def format_uptime(seconds) -> str:
    try:
        total = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        return "н/д"
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days:
        return f"{days} д {hours} ч {minutes} мин"
    if hours:
        return f"{hours} ч {minutes} мин"
    return f"{minutes} мин"


def format_bytes(value) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "н/д"
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if abs(number) < 1024 or unit == "ТБ":
            if unit == "Б":
                return f"{int(number)} {unit}"
            return f"{number:.1f} {unit}"
        number /= 1024
    return f"{number:.1f} ТБ"


def progress_bar(percent, width: int = 10, filled: str = "█", empty: str = "░") -> str:
    try:
        pct = max(0.0, min(100.0, float(percent)))
    except (TypeError, ValueError):
        pct = 0.0
    try:
        size = max(1, int(width))
    except (TypeError, ValueError):
        size = 10
    count = int(round(pct / 100.0 * size))
    return filled * count + empty * (size - count)


def format_clock(ts, tz_name: str = "UTC") -> str:
    try:
        value = float(ts)
    except (TypeError, ValueError):
        return "--:--"
    tz = None
    try:
        from ..preferences import timezone_from_name

        tz = timezone_from_name(tz_name)
    except Exception:
        tz = None
    dt = datetime.fromtimestamp(value, tz or timezone.utc)
    return dt.strftime("%H:%M")


def humanize_age(ts, now=None) -> str:
    """Short relative age label: только что, 5м, 2ч, 3д."""
    try:
        value = float(ts)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    now_ts = datetime.now(timezone.utc).timestamp() if now is None else float(now)
    delta = now_ts - value
    if delta < 0:
        delta = 0
    if delta < 60:
        return "только что"
    if delta < 3600:
        return f"{int(delta // 60)}м"
    if delta < 86400:
        return f"{int(delta // 3600)}ч"
    return f"{int(delta // 86400)}д"


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    mod10 = n % 10
    mod100 = n % 100
    if mod10 == 1 and mod100 != 11:
        return one
    if 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        return few
    return many


# ---------------------------------------------------------------------------
# Safe Markdown -> Telegram Rich HTML / standard HTML / plain text
#
# Rich messages accept HTML in ``rich_message.html``.  We never pass model or
# user HTML through: Markdown is parsed here and every text fragment and
# attribute is escaped.  The same parser can emit the much smaller standard
# Telegram HTML subset used by ``sendMessage`` / ``editMessageText``.
# ---------------------------------------------------------------------------

_MARKDOWN_ESCAPABLE = set(r"\`*_{}[]()#+-.!>~|=")
_FENCE_RE = re.compile(
    r"^ {0,3}(`{3,}|~{3,})\s*([A-Za-z0-9_+#.\-]{0,40})\s*$"
)
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_HR_RE = re.compile(r"^ {0,3}([-*_])(?:\s*\1){2,}\s*$")
_QUOTE_RE = re.compile(r"^ {0,3}>\s?")
_LIST_RE = re.compile(r"^ {0,3}([-*+]|\d+[.)])\s+(.*)$")
_TABLE_SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")
_LINK_RE = re.compile(
    r"!?\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)"
)
_SAFE_LANG_RE = re.compile(r"^[A-Za-z0-9_+#.\-]{1,40}$")
_HTML_TOKEN_RE = re.compile(r"<[^>]*>")

_RICH_ALLOWED_TAGS = frozenset(
    {
        "a",
        "b",
        "strong",
        "i",
        "em",
        "u",
        "ins",
        "s",
        "strike",
        "del",
        "code",
        "mark",
        "sub",
        "sup",
        "tg-spoiler",
        "tg-reference",
        "tg-emoji",
        "tg-time",
        "tg-math",
        "tg-math-block",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "pre",
        "footer",
        "hr",
        "ul",
        "ol",
        "li",
        "blockquote",
        "aside",
        "table",
        "tr",
        "th",
        "td",
        "caption",
        "details",
        "summary",
        "cite",
        "br",
        "input",
    }
)
_RICH_VOID_TAGS = frozenset({"br", "hr", "input"})
_RICH_ATTRS = {
    "a": {"href", "name"},
    "ol": {"start", "type", "reversed"},
    "li": {"value"},
    "input": {"type", "checked", "disabled"},
    "blockquote": {"expandable"},
    "details": {"open"},
    "table": {"bordered", "striped", "compact"},
    "th": {"colspan", "rowspan", "align", "valign"},
    "td": {"colspan", "rowspan", "align", "valign"},
    "code": {"class"},
    "tg-emoji": {"emoji-id"},
    "tg-time": {"unix", "format"},
    "tg-reference": {"name"},
}
_RICH_BOOL_ATTRS = frozenset(
    {
        "reversed",
        "checked",
        "disabled",
        "expandable",
        "open",
        "bordered",
        "striped",
        "compact",
    }
)


def _escape_text(text, mode: str) -> str:
    if mode == "plain":
        return str(text)
    return escape_html(text)


def _escape_html_keep_entities(value) -> str:
    # Decode any entities in attacker-controlled text, then escape every
    # literal markup character so only Telegram's basic entities are emitted.
    text = html.unescape(str(value if value is not None else ""))
    return escape_html(text)


def _safe_link_url(url, *, allow_anchor: bool = False) -> bool:
    value = str(url or "").strip()
    if not value:
        return False
    if any(ch.isspace() or ord(ch) < 32 or ch in '"<>`' for ch in value):
        return False
    if allow_anchor and value.startswith("#"):
        return bool(re.fullmatch(r"#[A-Za-z0-9_.:\-]+", value))
    low = value.lower()
    if low.startswith("http://") or low.startswith("https://"):
        scheme = "http://" if low.startswith("http://") else "https://"
        rest = value[len(scheme) :]
        return bool(rest) and not rest.startswith(("/", "?", "#"))
    if low.startswith("mailto:"):
        rest = value[7:]
        return bool(rest) and "@" in rest
    if low.startswith("tel:"):
        rest = value[4:]
        return bool(re.fullmatch(r"\+?[0-9().\- ]{3,}", rest))
    if low.startswith("tg://"):
        return bool(re.fullmatch(r"tg://[A-Za-z0-9_?=&%./+\-]+", value))
    return False


def _find_closing(
    text: str,
    start: int,
    delim: str,
    *,
    word_delim: bool = False,
    opening_at: int = 0,
) -> int:
    n = len(text)
    if word_delim:
        before = text[opening_at - 1] if opening_at > 0 else ""
        if before and (before.isalnum() or before == "_"):
            return -1
    i = start
    while True:
        j = text.find(delim, i)
        if j == -1 or j == start:
            return -1
        backslashes = 0
        k = j - 1
        while k >= 0 and text[k] == "\\":
            backslashes += 1
            k -= 1
        if backslashes % 2 == 1:
            i = j + 1
            continue
        if word_delim:
            after = j + len(delim)
            if after < n and (text[after].isalnum() or text[after] == "_"):
                i = j + 1
                continue
        return j


def _wrap_inline(tag: str, inner: str, mode: str) -> str:
    if mode == "plain" or not inner:
        return inner
    if tag == "mark" and mode == "html":
        return f"<u>{inner}</u>"
    return f"<{tag}>{inner}</{tag}>"


def _render_inline(
    text: str,
    mode: str,
    depth: int = 0,
    allow_links: bool = True,
) -> str:
    if depth > 8:
        return _escape_text(text, mode)
    out: list[str] = []
    i = 0
    n = len(text)
    special = "\\`*_~|[!\n"
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in _MARKDOWN_ESCAPABLE:
            out.append(_escape_text(text[i + 1], mode))
            i += 2
            continue
        if ch == "`":
            run = 1
            while i + run < n and text[i + run] == "`":
                run += 1
            tick = "`" * run
            j = text.find(tick, i + run)
            if j != -1:
                content = text[i + run : j]
                if (
                    content.startswith(" ")
                    and content.endswith(" ")
                    and content.strip()
                ):
                    content = content[1:-1]
                if mode == "plain":
                    out.append(content)
                else:
                    out.append(f"<code>{escape_html(content)}</code>")
                i = j + run
                continue
            out.append(_escape_text(tick, mode))
            i += run
            continue
        if ch in "*_":
            if i + 1 < n and text[i + 1] == ch:
                delim = ch * 2
                j = _find_closing(
                    text,
                    i + 2,
                    delim,
                    word_delim=(ch == "_"),
                    opening_at=i,
                )
                if j != -1:
                    inner = _render_inline(
                        text[i + 2 : j], mode, depth + 1, allow_links
                    )
                    out.append(_wrap_inline("b", inner, mode))
                    i = j + 2
                    continue
            j = _find_closing(
                text,
                i + 1,
                ch,
                word_delim=(ch == "_"),
                opening_at=i,
            )
            if j != -1:
                inner = _render_inline(
                    text[i + 1 : j], mode, depth + 1, allow_links
                )
                out.append(_wrap_inline("i", inner, mode))
                i = j + 1
                continue
            out.append(_escape_text(ch, mode))
            i += 1
            continue
        if ch == "~" and i + 1 < n and text[i + 1] == "~":
            j = _find_closing(text, i + 2, "~~")
            if j != -1:
                inner = _render_inline(
                    text[i + 2 : j], mode, depth + 1, allow_links
                )
                out.append(_wrap_inline("s", inner, mode))
                i = j + 2
                continue
        if ch == "|" and i + 1 < n and text[i + 1] == "|":
            j = _find_closing(text, i + 2, "||")
            if j != -1:
                inner = _render_inline(
                    text[i + 2 : j], mode, depth + 1, allow_links
                )
                out.append(_wrap_inline("tg-spoiler", inner, mode))
                i = j + 2
                continue
        if ch == "=" and i + 1 < n and text[i + 1] == "=":
            j = _find_closing(text, i + 2, "==")
            if j != -1:
                inner = _render_inline(
                    text[i + 2 : j], mode, depth + 1, allow_links
                )
                out.append(_wrap_inline("mark", inner, mode))
                i = j + 2
                continue
        if ch == "[" or (ch == "!" and i + 1 < n and text[i + 1] == "["):
            if allow_links:
                match = _LINK_RE.match(text, i)
                if match:
                    label = match.group(1)
                    url = match.group(2)
                    if _safe_link_url(url):
                        if mode == "plain":
                            shown = label.strip() or url
                            if label.strip() and label.strip() != url:
                                shown = f"{label.strip()} ({url})"
                            out.append(shown)
                        else:
                            if label.strip():
                                inner = _render_inline(
                                    label, mode, depth + 1, False
                                )
                            else:
                                inner = escape_html(url)
                            out.append(
                                '<a href="'
                                + html.escape(url, quote=True)
                                + '">'
                                + inner
                                + "</a>"
                            )
                    else:
                        out.append(_escape_text(match.group(0), mode))
                    i = match.end()
                    continue
            out.append(_escape_text(ch, mode))
            i += 1
            continue
        if ch == "\n":
            out.append("<br>" if mode == "rich" else "\n")
            i += 1
            continue
        start = i
        while i < n and text[i] not in special:
            i += 1
        if i == start:
            out.append(_escape_text(ch, mode))
            i += 1
        else:
            out.append(_escape_text(text[start:i], mode))
    return "".join(out)


def _split_table_row(line: str) -> list[str]:
    raw = str(line or "").strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|") and not raw.endswith("\\|"):
        raw = raw[:-1]
    cells: list[str] = []
    buf: list[str] = []
    escaped = False
    for ch in raw:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == "|":
            cells.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if escaped:
        buf.append("\\")
    cells.append("".join(buf).strip())
    return cells


def _is_table_separator(line: str) -> bool:
    raw = str(line or "").strip()
    if "|" not in raw or "-" not in raw:
        return False
    cells = _split_table_row(raw)
    if not cells:
        return False
    return all(_TABLE_SEP_CELL_RE.match(cell.strip()) for cell in cells)


def _is_block_start(lines: list[str], index: int) -> bool:
    line = lines[index]
    if (
        _FENCE_RE.match(line)
        or _HEADING_RE.match(line)
        or _HR_RE.match(line)
        or _QUOTE_RE.match(line)
        or _LIST_RE.match(line)
    ):
        return True
    if (
        "|" in line
        and index + 1 < len(lines)
        and _is_table_separator(lines[index + 1])
    ):
        return True
    return False


def _parse_blocks(text: str) -> list[tuple]:
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[tuple] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        fence = _FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            lang = fence.group(2) or ""
            i += 1
            code_lines: list[str] = []
            while i < n:
                close = _FENCE_RE.match(lines[i])
                if (
                    close
                    and close.group(1)[0] == marker[0]
                    and len(close.group(1)) >= len(marker)
                    and not close.group(2)
                ):
                    i += 1
                    break
                code_lines.append(lines[i])
                i += 1
            blocks.append(("code", lang, "\n".join(code_lines)))
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            blocks.append(("heading", len(heading.group(1)), heading.group(2)))
            i += 1
            continue
        if _HR_RE.match(line):
            blocks.append(("hr",))
            i += 1
            continue
        if _QUOTE_RE.match(line):
            quote_lines: list[str] = []
            while i < n and _QUOTE_RE.match(lines[i]):
                quote_lines.append(_QUOTE_RE.sub("", lines[i], count=1))
                i += 1
            blocks.append(("quote", "\n".join(quote_lines)))
            continue
        if (
            "|" in line
            and i + 1 < n
            and _is_table_separator(lines[i + 1])
        ):
            headers = _split_table_row(line)
            separator = _split_table_row(lines[i + 1])
            if headers and len(separator) == len(headers):
                rows: list[list[str]] = []
                i += 2
                while i < n and lines[i].strip() and "|" in lines[i]:
                    if _is_block_start(lines, i):
                        break
                    rows.append(_split_table_row(lines[i]))
                    i += 1
                blocks.append(("table", headers, rows))
                continue
        item = _LIST_RE.match(line)
        if item:
            ordered = item.group(1)[0].isdigit()
            start = int(re.match(r"\d+", item.group(1)).group(0)) if ordered else None
            items: list[tuple[bool | None, str]] = []
            while i < n:
                current = _LIST_RE.match(lines[i])
                if not current:
                    break
                if current.group(1)[0].isdigit() != ordered:
                    break
                content = current.group(2)
                task = None
                task_match = re.match(r"^\[([ xX])\]\s+(.*)$", content)
                if task_match and not ordered:
                    task = task_match.group(1).lower() == "x"
                    content = task_match.group(2)
                items.append((task, content))
                i += 1
            blocks.append(("list", ordered, start, items))
            continue
        paragraph = [line.strip()]
        i += 1
        while i < n and lines[i].strip() and not _is_block_start(lines, i):
            paragraph.append(lines[i].strip())
            i += 1
        blocks.append(("paragraph", "\n".join(paragraph)))
    return blocks


def _render_blocks(blocks: list[tuple], mode: str) -> str:
    parts: list[str] = []
    for block in blocks:
        kind = block[0]
        if kind == "heading":
            level = max(1, min(6, int(block[1])))
            raw = block[2]
            if mode == "rich":
                parts.append(
                    f"<h{level}>{_render_inline(raw, mode)}</h{level}>"
                )
            elif mode == "html":
                parts.append(f"<b>{_render_inline(raw, mode)}</b>")
            else:
                parts.append(_render_inline(raw, mode))
        elif kind == "paragraph":
            raw = block[1]
            rendered = _render_inline(raw, mode)
            if mode == "rich":
                parts.append(f"<p>{rendered}</p>")
            else:
                parts.append(rendered)
        elif kind == "code":
            lang = str(block[1] or "").strip()
            code = str(block[2] or "")
            if mode == "plain":
                parts.append(code)
            elif lang and _SAFE_LANG_RE.match(lang):
                parts.append(
                    '<pre><code class="language-'
                    + html.escape(lang, quote=True)
                    + '">'
                    + escape_html(code)
                    + "</code></pre>"
                )
            else:
                parts.append(f"<pre>{escape_html(code)}</pre>")
        elif kind == "hr":
            if mode == "rich":
                parts.append("<hr/>")
            else:
                parts.append("———")
        elif kind == "quote":
            rendered = _render_inline(block[1], mode)
            if mode in ("rich", "html"):
                parts.append(f"<blockquote>{rendered}</blockquote>")
            else:
                parts.append(rendered)
        elif kind == "list":
            ordered = bool(block[1])
            start = block[2] if block[2] is not None else 1
            items = block[3]
            if mode == "rich":
                tag = "ol" if ordered else "ul"
                attrs = ""
                if ordered and start != 1:
                    attrs = f' start="{int(start)}"'
                lis: list[str] = []
                for task, content in items:
                    inner = _render_inline(content, mode)
                    if task is not None:
                        checked = " checked" if task else ""
                        inner = (
                            f'<input type="checkbox"{checked}>' + inner
                        )
                    lis.append(f"<li>{inner}</li>")
                parts.append(
                    f"<{tag}{attrs}>" + "".join(lis) + f"</{tag}>"
                )
            else:
                lines: list[str] = []
                for index, (task, content) in enumerate(items):
                    inner = _render_inline(content, mode)
                    if task is not None:
                        lines.append(("☑ " if task else "☐ ") + inner)
                    elif ordered:
                        lines.append(f"{int(start) + index}. {inner}")
                    else:
                        lines.append("• " + inner)
                parts.append("\n".join(lines))
        elif kind == "table":
            headers = block[1]
            rows = block[2]
            if mode == "rich":
                trs: list[str] = []
                if headers:
                    trs.append(
                        "<tr>"
                        + "".join(
                            f"<th>{_render_inline(cell, mode)}</th>"
                            for cell in headers
                        )
                        + "</tr>"
                    )
                for row in rows:
                    trs.append(
                        "<tr>"
                        + "".join(
                            f"<td>{_render_inline(cell, mode)}</td>"
                            for cell in row
                        )
                        + "</tr>"
                    )
                parts.append("<table>" + "".join(trs) + "</table>")
            else:
                lines = []
                if headers:
                    if mode == "html":
                        lines.append(
                            " | ".join(
                                f"<b>{_render_inline(cell, mode)}</b>"
                                for cell in headers
                            )
                        )
                    else:
                        lines.append(
                            " | ".join(
                                _render_inline(cell, mode)
                                for cell in headers
                            )
                        )
                for row in rows:
                    lines.append(
                        " | ".join(
                            _render_inline(cell, mode) for cell in row
                        )
                    )
                parts.append("\n".join(lines))
    if mode == "rich":
        return "\n".join(part for part in parts if part != "")
    return "\n\n".join(part for part in parts if part != "")


def has_markdown(text) -> bool:
    """Return True when text contains Markdown worth rendering as rich text."""
    raw = str(text if text is not None else "")
    if not raw.strip():
        return False
    if "```" in raw or "~~~" in raw:
        return True
    if re.search(r"(?m)^ {0,3}#{1,6}\s+\S", raw):
        return True
    if re.search(r"(?m)^ {0,3}>\s?", raw):
        return True
    if re.search(r"(?m)^ {0,3}(?:[-*+]|\d+[.)])\s+\S", raw):
        return True
    if re.search(r"(?m)^ {0,3}([-*_])(?:\s*\1){2,}\s*$", raw):
        return True
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for index in range(len(lines) - 1):
        if "|" in lines[index] and _is_table_separator(lines[index + 1]):
            return True
    inline_patterns = (
        r"\*\*[^*\n]+\*\*",
        r"__[^_\n]+__",
        r"`[^`\n]+`",
        r"~~[^~\n]+~~",
        r"\|\|[^|\n]+\|\|",
        r"==[^=\n]+==",
        r"!?\[[^\]\n]*\]\([^)\s]+\)",
        r"(?<![\w*])\*(?!\s)[^*\n]+\*(?![\w*])",
        r"(?<![\w_])_(?!\s)[^_\n]+_(?![\w_])",
    )
    return any(re.search(pattern, raw) for pattern in inline_patterns)


def markdown_to_rich_html(text) -> str:
    """Convert structured Markdown into escaped Telegram Rich HTML."""
    return _render_blocks(_parse_blocks(str(text or "")), "rich").strip()


def markdown_to_telegram_html(text) -> str:
    """Convert Markdown into the standard Telegram HTML subset (4096-safe)."""
    return _render_blocks(_parse_blocks(str(text or "")), "html").strip()


def markdown_to_plain(text) -> str:
    """Convert Markdown into readable plain text without markup."""
    return _render_blocks(_parse_blocks(str(text or "")), "plain").strip()


def _iter_html_tokens(raw: str):
    index = 0
    for match in _HTML_TOKEN_RE.finditer(raw):
        if match.start() > index:
            yield "text", raw[index : match.start()]
        yield "tag", match.group(0)
        index = match.end()
    if index < len(raw):
        yield "text", raw[index:]


def _parse_tag_token(token: str):
    """Parse one simple HTML tag token; return (kind, name, attrs, self_closing)."""
    raw = str(token or "").strip()
    if len(raw) < 3 or not raw.startswith("<") or not raw.endswith(">"):
        return None
    inner = raw[1:-1].strip()
    if not inner:
        return None
    if inner.startswith("!"):
        return None
    closing = inner.startswith("/")
    if closing:
        name = inner[1:].strip().lower()
        if not name or any(ch.isspace() for ch in name):
            return None
        if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
            return None
        return "close", name, [], False
    self_closing = inner.endswith("/")
    if self_closing:
        inner = inner[:-1].rstrip()
    match = re.match(r"^([A-Za-z][A-Za-z0-9-]*)(.*)$", inner, re.S)
    if not match:
        return None
    name = match.group(1).lower()
    attr_text = match.group(2).strip()
    attrs: list[tuple[str, str | None]] = []
    i = 0
    n = len(attr_text)
    while i < n:
        while i < n and attr_text[i].isspace():
            i += 1
        if i >= n:
            break
        name_match = re.match(
            r"([A-Za-z_:][-A-Za-z0-9_:.]*)", attr_text[i:]
        )
        if not name_match:
            return None
        attr_name = name_match.group(1).lower()
        i += len(name_match.group(1))
        while i < n and attr_text[i].isspace():
            i += 1
        value: str | None = None
        if i < n and attr_text[i] == "=":
            i += 1
            while i < n and attr_text[i].isspace():
                i += 1
            if i >= n:
                return None
            if attr_text[i] in "\"'":
                quote = attr_text[i]
                i += 1
                start = i
                while i < n and attr_text[i] != quote:
                    i += 1
                if i >= n:
                    return None
                value = html.unescape(attr_text[start:i])
                i += 1
            else:
                start = i
                while i < n and not attr_text[i].isspace():
                    i += 1
                value = html.unescape(attr_text[start:i])
        attrs.append((attr_name, value))
    return "open", name, attrs, self_closing


def _validate_rich_tag_attrs(name: str, attrs) -> None:
    allowed = _RICH_ATTRS.get(name, set())
    seen: dict[str, str | None] = {}
    for attr, value in attrs:
        if attr not in allowed:
            raise ValueError(f"unsupported attribute {attr!r} on <{name}>")
        if attr in seen:
            raise ValueError(f"duplicate attribute {attr!r} on <{name}>")
        seen[attr] = value
        if attr in _RICH_BOOL_ATTRS:
            if value is not None and value.lower() not in (
                "",
                "true",
                "false",
                attr,
            ):
                raise ValueError(f"bad boolean attribute {attr!r}")
            continue
        if value is None:
            raise ValueError(f"attribute {attr!r} requires a value")
        if attr == "href":
            if not _safe_link_url(value, allow_anchor=True):
                raise ValueError("unsafe href in rich html")
        elif attr == "name":
            if not re.fullmatch(r"[A-Za-z0-9_.:\-]+", value):
                raise ValueError("bad anchor name")
        elif attr == "class":
            if not re.fullmatch(r"language-[A-Za-z0-9_+#.\-]{1,40}", value):
                raise ValueError("bad code language class")
        elif attr in ("start", "value"):
            if not re.fullmatch(r"-?[0-9]+", value):
                raise ValueError("numeric attribute expected")
        elif attr in ("colspan", "rowspan"):
            if not re.fullmatch(r"[0-9]+", value) or int(value) <= 0:
                raise ValueError("positive numeric attribute expected")
        elif attr == "type":
            if name == "input":
                if value.lower() != "checkbox":
                    raise ValueError("only checkbox inputs are supported")
            elif name == "ol":
                if value not in {"a", "A", "i", "I", "1"}:
                    raise ValueError("bad ordered list type")
        elif attr == "align":
            if value not in {"left", "center", "right"}:
                raise ValueError("bad align value")
        elif attr == "valign":
            if value not in {"top", "middle", "bottom"}:
                raise ValueError("bad valign value")
        elif attr == "emoji-id":
            if not re.fullmatch(r"[0-9]+", value):
                raise ValueError("bad emoji id")
        elif attr == "unix":
            if not re.fullmatch(r"[0-9]+", value):
                raise ValueError("bad unix timestamp")
        elif attr == "format":
            if not re.fullmatch(r"(?:r|w?[dD]?[tT]?)", value):
                raise ValueError("bad date-time format")
        else:
            raise ValueError(f"unsupported attribute {attr!r}")
    if name == "input":
        if (seen.get("type") or "").lower() != "checkbox":
            raise ValueError("input must be a checkbox")


def validate_rich_html(html, *, max_len: int = MAX_RICH_MESSAGE_LEN) -> str:
    """Validate Telegram Rich HTML produced by trusted code; return it unchanged."""
    raw = str(html if html is not None else "")
    if not raw.strip():
        raise ValueError("rich html is empty")
    if "\x00" in raw:
        raise ValueError("rich html contains NUL")
    if max_len is not None and len(raw) > int(max_len):
        raise ValueError("rich html exceeds length limit")
    stack: list[str] = []
    for kind, token in _iter_html_tokens(raw):
        if kind == "text":
            if "<" in token or ">" in token:
                raise ValueError("stray angle bracket in rich html text")
            continue
        parsed = _parse_tag_token(token)
        if parsed is None:
            raise ValueError("malformed html tag")
        tag_kind, name, attrs, self_closing = parsed
        if name not in _RICH_ALLOWED_TAGS:
            raise ValueError(f"unsupported rich tag: {name}")
        if tag_kind == "close":
            if self_closing or attrs:
                raise ValueError("malformed closing tag")
            if not stack or stack[-1] != name:
                raise ValueError("unbalanced rich html")
            stack.pop()
            continue
        _validate_rich_tag_attrs(name, attrs)
        if not self_closing and name not in _RICH_VOID_TAGS:
            stack.append(name)
    if stack:
        raise ValueError("unclosed rich tags")
    return raw


def validate_rich_markdown(
    markdown, *, max_len: int = MAX_RICH_MESSAGE_LEN
) -> str:
    """Validate native rich Markdown cannot inject raw HTML or media."""
    raw = str(markdown if markdown is not None else "")
    if not raw.strip():
        raise ValueError("rich markdown is empty")
    if "\x00" in raw:
        raise ValueError("rich markdown contains NUL")
    if max_len is not None and len(raw) > int(max_len):
        raise ValueError("rich markdown exceeds length limit")
    if re.search(r"<[A-Za-z/!]", raw):
        raise ValueError("rich markdown contains raw HTML")
    if "![" in raw:
        raise ValueError("rich markdown contains media")
    if re.search(r"(?i)\b(?:javascript|data|vbscript):", raw):
        raise ValueError("rich markdown contains unsafe link scheme")
    return raw


_STANDARD_HTML_SAME = {
    "b": "b",
    "strong": "b",
    "i": "i",
    "em": "i",
    "u": "u",
    "ins": "u",
    "s": "s",
    "strike": "s",
    "del": "s",
    "code": "code",
    "pre": "pre",
    "blockquote": "blockquote",
    "tg-spoiler": "tg-spoiler",
}


def downgrade_rich_html(source_html) -> str:
    """Convert Rich HTML into safe standard Telegram HTML for fallbacks.

    Rich-only block tags (headings, lists, tables, checkboxes, details, ...)
    are mapped to supported standard tags and text/line breaks, so no
    unsupported rich tag ever leaks into ``parse_mode=HTML``.  Unsupported or
    malicious raw tags are escaped as visible text.
    """
    raw = str(source_html if source_html is not None else "")
    if not raw.strip():
        return ""
    out: list[str] = []
    stack: list[dict] = []

    def find_entry(name: str):
        for index in range(len(stack) - 1, -1, -1):
            if stack[index].get("name") == name:
                return index
        return None

    def pop_to(index: int):
        while len(stack) > index:
            entry = stack.pop()
            close = entry.get("close")
            if close:
                out.append(close)

    tokens = list(_iter_html_tokens(raw))
    for token_index, (kind, token) in enumerate(tokens):
        if kind == "text":
            out.append(_escape_html_keep_entities(token))
            continue
        parsed = _parse_tag_token(token)
        if parsed is None:
            out.append(_escape_html_keep_entities(token))
            continue
        tag_kind, name, attrs, self_closing = parsed
        attr_map = {
            key: value for key, value in attrs if value is not None
        }
        present_attrs = {key for key, _value in attrs}
        if tag_kind == "close":
            index = find_entry(name)
            if index is None:
                if name in (
                    "video",
                    "audio",
                    "tg-document",
                    "tg-map",
                    "tg-collage",
                    "tg-slideshow",
                ):
                    continue
                out.append(_escape_html_keep_entities(token))
            else:
                pop_to(index)
            continue
        if name == "br":
            out.append("\n")
            continue
        if name == "hr":
            out.append("\n———\n")
            continue
        if name == "input":
            if (attr_map.get("type") or "").lower() == "checkbox":
                out.append("☑ " if "checked" in present_attrs else "☐ ")
            continue
        if name == "img":
            alt = attr_map.get("alt")
            if alt:
                out.append(_escape_html_keep_entities(alt))
            continue
        if name in (
            "video",
            "audio",
            "tg-document",
            "tg-map",
            "tg-collage",
            "tg-slideshow",
        ):
            continue
        if name in (
            "figure",
            "figcaption",
            "tg-button",
            "tg-button-row",
            "tg-thinking",
        ):
            stack.append({"name": name, "close": ""})
            continue
        if name in _STANDARD_HTML_SAME:
            if name == "blockquote":
                expandable = " expandable" if "expandable" in attr_map else ""
                out.append(f"<blockquote{expandable}>")
                stack.append(
                    {"name": name, "close": "</blockquote>"}
                )
                continue
            if name == "code":
                language = ""
                if "class" in attr_map and any(
                    entry.get("name") == "pre" for entry in stack
                ):
                    raw_class = str(attr_map.get("class") or "")
                    if re.fullmatch(
                        r"language-[A-Za-z0-9_+#.\-]{1,40}", raw_class
                    ):
                        language = raw_class
                if language:
                    out.append(
                        '<code class="'
                        + html.escape(language, quote=True)
                        + '">'
                    )
                else:
                    out.append("<code>")
                stack.append({"name": name, "close": "</code>"})
                continue
            if name == "pre":
                out.append("<pre>")
                stack.append({"name": name, "close": "</pre>"})
                continue
            standard = _STANDARD_HTML_SAME[name]
            out.append(f"<{standard}>")
            stack.append(
                {"name": name, "close": f"</{standard}>"}
            )
            continue
        if name == "a":
            href = attr_map.get("href")
            if href and _safe_link_url(href, allow_anchor=True):
                out.append(
                    '<a href="'
                    + html.escape(href, quote=True)
                    + '">'
                )
                stack.append({"name": "a", "close": "</a>"})
            else:
                stack.append({"name": "a", "close": ""})
            continue
        if re.fullmatch(r"h[1-6]", name):
            out.append("<b>")
            stack.append({"name": name, "close": "</b>\n"})
            continue
        if name == "p":
            stack.append({"name": "p", "close": "\n"})
            continue
        if name in ("ul", "ol"):
            ordered = name == "ol"
            start = 1
            if ordered:
                try:
                    start = int(attr_map.get("start") or 1)
                except (TypeError, ValueError):
                    start = 1
            stack.append(
                {
                    "name": name,
                    "close": "\n",
                    "ordered": ordered,
                    "count": start - 1 if ordered else 0,
                }
            )
            continue
        if name == "li":
            parent = None
            for entry in reversed(stack):
                if entry.get("name") in ("ul", "ol"):
                    parent = entry
                    break
            if parent and parent.get("ordered"):
                parent["count"] = int(parent.get("count", 0)) + 1
                prefix = f"{parent['count']}. "
            else:
                if parent:
                    parent["count"] = int(parent.get("count", 0)) + 1
                prefix = "• "
            checkbox_item = False
            peek = token_index + 1
            while (
                peek < len(tokens)
                and tokens[peek][0] == "text"
                and not tokens[peek][1].strip()
            ):
                peek += 1
            if peek < len(tokens) and tokens[peek][0] == "tag":
                next_parsed = _parse_tag_token(tokens[peek][1])
                if (
                    next_parsed is not None
                    and next_parsed[0] == "open"
                    and next_parsed[1] == "input"
                ):
                    next_attrs = {
                        key: value
                        for key, value in next_parsed[2]
                        if value is not None
                    }
                    checkbox_item = (
                        (next_attrs.get("type") or "").lower()
                        == "checkbox"
                    )
            out.append("\n" if checkbox_item else "\n" + prefix)
            stack.append({"name": "li", "close": ""})
            continue
        if name == "table":
            stack.append({"name": "table", "close": "\n"})
            continue
        if name == "caption":
            out.append("\n")
            stack.append({"name": "caption", "close": "\n"})
            continue
        if name == "tr":
            out.append("\n")
            stack.append({"name": "tr", "close": "", "cells": 0})
            continue
        if name in ("th", "td"):
            tr_index = find_entry("tr")
            if tr_index is not None:
                entry = stack[tr_index]
                if int(entry.get("cells", 0)) > 0:
                    out.append(" | ")
                entry["cells"] = int(entry.get("cells", 0)) + 1
            stack.append({"name": name, "close": ""})
            continue
        if name == "summary":
            out.append("<b>")
            stack.append({"name": name, "close": "</b>\n"})
            continue
        if name == "details":
            out.append("\n")
            stack.append({"name": name, "close": "\n"})
            continue
        if name in ("aside", "footer"):
            out.append("\n")
            stack.append({"name": name, "close": "\n"})
            continue
        if name == "cite":
            out.append(" — ")
            stack.append({"name": name, "close": ""})
            continue
        if name == "tg-math-block":
            out.append("\n")
            stack.append({"name": name, "close": "\n"})
            continue
        if name in _RICH_ALLOWED_TAGS or name.startswith("tg-"):
            stack.append({"name": name, "close": ""})
            continue
        out.append(_escape_html_keep_entities(token))
    while stack:
        entry = stack.pop()
        close = entry.get("close")
        if close:
            out.append(close)
    return "".join(out).strip()

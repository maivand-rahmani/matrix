"""Fetch a public web page as text.

The agent reads links that other people wrote, so this only ever connects to
public addresses: the checked IP is the one that is dialled, on every redirect.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

MAX_BYTES = 600_000
MAX_REDIRECTS = 4
USER_AGENT = "matrix-alice/2.0 (+personal assistant)"
_PORTS = {"http": 80, "https": 443}
_SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "head"}
_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"}


class FetchError(RuntimeError):
    pass


def public_address(host: str, port: int, resolve=socket.getaddrinfo) -> str:
    """Resolve ``host`` and return one address only if all of them are public."""
    try:
        infos = resolve(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise FetchError(f"адрес не найден: {host}") from exc
    addresses = [info[4][0] for info in infos]
    if not addresses:
        raise FetchError(f"адрес не найден: {host}")
    for address in addresses:
        if not ipaddress.ip_address(address.split("%")[0]).is_global:
            raise FetchError("внутренние адреса открывать нельзя")
    return addresses[0]


class _Text(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.parts: list[str] = []
        self.hidden = 0
        self.link = ""

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self.hidden += 1
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if href and not href.startswith(("#", "javascript:", "mailto:")):
                self.link = urljoin(self.base_url, href)
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self.hidden:
            self.hidden -= 1
        elif tag == "a" and self.link:
            self.parts.append(f" ({self.link})")
            self.link = ""
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_to_text(html: str, base_url: str = "") -> str:
    parser = _Text(base_url)
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def _get_once(url: str, timeout: float):
    parts = urlsplit(url)
    if parts.scheme not in _PORTS or not parts.hostname:
        raise FetchError("открываются только http и https ссылки")
    port = parts.port or _PORTS[parts.scheme]
    if port not in _PORTS.values():
        raise FetchError("нестандартные порты не открываются")
    address = public_address(parts.hostname, port)
    if parts.scheme == "https":
        connection = http.client.HTTPSConnection(parts.hostname, port, timeout=timeout)
        raw = socket.create_connection((address, port), timeout=timeout)
        connection.sock = ssl.create_default_context().wrap_socket(
            raw, server_hostname=parts.hostname
        )
    else:
        connection = http.client.HTTPConnection(parts.hostname, port, timeout=timeout)
        connection.sock = socket.create_connection((address, port), timeout=timeout)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    try:
        connection.request(
            "GET",
            path,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain,*/*"},
        )
        response = connection.getresponse()
        body = response.read(MAX_BYTES)
        headers = {key.lower(): value for key, value in response.getheaders()}
        return response.status, headers, body
    finally:
        connection.close()


def fetch_page(url: str, *, timeout: float = 15.0, max_chars: int = 7000) -> str:
    """Return the readable text of a public page."""
    current = str(url or "").strip()
    for _ in range(MAX_REDIRECTS + 1):
        try:
            status, headers, body = _get_once(current, timeout)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise FetchError(f"страница не открылась: {exc}") from exc
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            current = urljoin(current, headers["location"])
            continue
        if status >= 400:
            raise FetchError(f"сайт ответил {status}")
        kind = headers.get("content-type", "").lower()
        charset = kind.partition("charset=")[2].split(";")[0].strip() or "utf-8"
        try:
            text = body.decode(charset, errors="replace")
        except LookupError:
            text = body.decode("utf-8", errors="replace")
        if "html" in kind or text.lstrip()[:1] == "<":
            text = html_to_text(text, current)
        elif not any(word in kind for word in ("text", "json", "xml")) and kind:
            raise FetchError(f"это не текстовая страница ({kind.split(';')[0]})")
        return text[:max_chars]
    raise FetchError("слишком много перенаправлений")

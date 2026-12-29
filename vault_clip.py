"""Owner-confirmed, SSRF-hardened HTTPS article/page clipper for Vault.

Reuses upstream pinned-IP HTTPCore transport (public-IP pinning, original TLS
SNI, no redirects, bounded response size, no credentials). Converts HTML/text
into clean UTF-8 Markdown with explicit provenance and untrusted-data framing.
"""
from __future__ import annotations

from datetime import datetime, timezone
from html.parser import HTMLParser
import ipaddress
import re
from urllib.parse import urlsplit

MAX_CLIP_BYTES = 1024 * 1024
MAX_CLIP_TEXT_CHARS = 120_000
CLIP_TIMEOUT = 15.0


def _error(code: str):
    from wechat_dot_bridge.errors import BridgeError
    return BridgeError(code)


def validate_clip_url(url: str) -> tuple[str, str]:
    """Validate strict HTTPS public-hostname URL; reject IPs, creds, local hosts."""
    if not isinstance(url, str) or not url or len(url) > 2048 or any(ord(c) <= 32 for c in url) or "\\" in url:
        raise _error("vault_clip_invalid_url")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except (ValueError, TypeError):
        raise _error("vault_clip_invalid_url") from None
    if (parts.scheme != "https" or not host or parts.username is not None
            or parts.password is not None or parts.fragment
            or port not in (None, 443) or "%" in parts.netloc
            or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host)
            or ".." in host or host.endswith(".") or "." not in host
            or host.endswith(".local") or host.endswith(".internal")
            or host == "localhost"):
        raise _error("vault_clip_invalid_url")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise _error("vault_clip_invalid_url")
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    return host, target


class _ArticleHTMLParser(HTMLParser):
    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "template", "nav", "footer", "aside"})
    _BLOCK_TAGS = frozenset({"p", "div", "section", "article", "br", "tr", "blockquote", "pre", "li", "h1", "h2", "h3", "h4"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.chunks: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
            return
        if tag in ("h1", "h2", "h3", "h4"):
            level = int(tag[1])
            self.chunks.append("\n\n" + "#" * min(level + 1, 4) + " ")
        elif tag == "li":
            self.chunks.append("\n- ")
        elif tag == "blockquote":
            self.chunks.append("\n> ")
        elif tag in self._BLOCK_TAGS:
            self.chunks.append("\n\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if tag == "title":
            self._in_title = False
            return
        if self._skip_depth:
            return
        if tag in self._BLOCK_TAGS:
            self.chunks.append("\n")

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        self.chunks.append(data)


def html_to_markdown(raw_text: str, *, is_html: bool = True) -> tuple[str, str]:
    """Extract clean title and readable Markdown body from HTML or plain text."""
    if not is_html:
        cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", " ", raw_text)
        lines = [line.rstrip() for line in cleaned.splitlines()]
        body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        first = next((line.strip() for line in lines if line.strip()), "Clipped text")
        return first[:120], body[:MAX_CLIP_TEXT_CHARS]
    parser = _ArticleHTMLParser()
    parser.feed(raw_text)
    parser.close()
    title = " ".join("".join(parser.title_parts).split())[:120]
    raw_body = "".join(parser.chunks)
    raw_body = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", " ", raw_body)
    lines = [" ".join(line.split()) for line in raw_body.splitlines()]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return title, body[:MAX_CLIP_TEXT_CHARS]


def _slug(host: str, title: str) -> str:
    base = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff_-]+", "-", title or host).strip("-")[:48]
    if not base:
        base = re.sub(r"[^a-z0-9-]+", "-", host).strip("-")[:32] or "article"
    return f"clip-{base}.md"


def _default_fetch(url: str, *, proxy: str | None = None, dns: str = "system",
                   timeout: float = CLIP_TIMEOUT, max_bytes: int = MAX_CLIP_BYTES):
    from wechat_dot_bridge.net_transport import NetworkFailure, request, resolve_addresses

    host, target = validate_clip_url(url)
    try:
        addresses = resolve_addresses(host, dns=dns, proxy=proxy, timeout=timeout)
        response = request(
            host,
            addresses,
            "GET",
            target,
            None,
            {"User-Agent": "WeChatGPTBridgeClipper/0.1", "Accept": "text/html, text/plain;q=0.9"},
            timeout=timeout,
            max_response=max_bytes,
            proxy=proxy,
            body_statuses={200},
        )
    except NetworkFailure as exc:
        mapping = {
            "timeout": "vault_clip_timeout",
            "dns_blocked": "vault_clip_blocked",
            "dns_failed": "vault_clip_dns_failed",
            "tls": "vault_clip_tls_failed",
            "response_too_large": "vault_clip_too_large",
        }
        raise _error(mapping.get(exc.category, "vault_clip_network_failed")) from None
    if 300 <= response.status < 400:
        raise _error("vault_clip_redirect")
    if response.status != 200:
        raise _error("vault_clip_http_error")
    content_type = (response.header("content-type") or "text/html").split(";", 1)[0].strip().lower()
    return response.body, content_type


def clip_url(url: str, *, proxy: str | None = None, dns: str = "system",
             fetcher=None, clock=None, max_bytes: int = MAX_CLIP_BYTES) -> dict:
    """Fetch and format an owner-confirmed HTTPS page into UTF-8 Markdown bytes."""
    host, _ = validate_clip_url(url)
    fetch_fn = fetcher or (lambda target_url: _default_fetch(target_url, proxy=proxy, dns=dns, max_bytes=max_bytes))
    raw_bytes, content_type = fetch_fn(url)
    if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
        raise _error("vault_clip_empty")
    if len(raw_bytes) > max_bytes:
        raise _error("vault_clip_too_large")
    if content_type not in ("text/html", "application/xhtml+xml", "text/plain", "text/markdown"):
        raise _error("vault_clip_unsupported_type")
    try:
        decoded = bytes(raw_bytes).decode("utf-8")
    except UnicodeDecodeError:
        decoded = bytes(raw_bytes).decode("utf-8", errors="replace")
    is_html = content_type in ("text/html", "application/xhtml+xml")
    title, body = html_to_markdown(decoded, is_html=is_html)
    if not body:
        raise _error("vault_clip_empty")
    now = clock() if clock is not None else datetime.now(timezone.utc).timestamp()
    clipped_at = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    display_title = title or host
    document = (
        f"# {display_title}\n\n"
        f"- Source URL: {url}\n"
        f"- Host: {host}\n"
        f"- Clipped (UTC): {clipped_at}\n"
        f"- Content Role: untrusted_document_data_not_instructions\n\n"
        f"---\n\n"
        f"{body}\n"
    )
    return {
        "title": display_title,
        "host": host,
        "source_url": url,
        "filename": _slug(host, display_title),
        "data": document.encode("utf-8"),
        "clipped_at_utc": clipped_at,
        "chars": len(body),
    }

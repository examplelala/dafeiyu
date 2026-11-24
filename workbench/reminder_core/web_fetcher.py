"""Bounded read-only fetching of public HTTP sources."""
import html.parser
import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request

from .settings import now


def public_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("只支持不带凭证的公开 HTTP/HTTPS 来源")
    if parsed.port not in (None, 80, 443):
        raise ValueError("只支持标准网页端口")
    addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(addr[4][0]).is_global for addr in addresses):
        raise ValueError("禁止查询本机、内网或保留地址")
    return url


class Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class PageText(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


class PublicWebFetcher:
    def __init__(self, timeout=25):
        self.timeout = timeout

    def fetch(self, url):
        public_url(url)
        request = urllib.request.Request(url, headers={"User-Agent": "PersonalReminder/1.0 (read-only information check)"})
        opener = urllib.request.build_opener(Redirects())
        with opener.open(request, timeout=self.timeout) as response:
            final = response.geturl()
            public_url(final)
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("来源页面超过 1 MB，未继续读取")
            content_type = response.headers.get_content_type()
            if content_type not in ("text/html", "text/plain", "application/json", "application/xhtml+xml"):
                raise ValueError("来源不是可读取的网页或文本")
            charset = response.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
        if "html" in content_type:
            parser = PageText()
            parser.feed(text)
            text = "\n".join(parser.parts)
        if not text.strip():
            raise ValueError("页面没有可读取正文，可能需要登录或浏览器渲染")
        return {"url": url, "final_url": final, "fetched_at": now(), "text": text[:14000]}

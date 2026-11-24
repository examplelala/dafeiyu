"""Version static files so repeat visits can reuse the browser's local cache."""
import hashlib
import re
import urllib.parse


ASSET_LINK = re.compile(r'((?:src|href)="/)([A-Za-z0-9_.-]+)(")')
ASSET_SUFFIXES = {'.js', '.mjs', '.css', '.png', '.svg', '.ico'}


def version(body):
    return hashlib.sha256(body).hexdigest()[:16]


def version_links(html, directory):
    def replace(match):
        path = directory / match[2]
        if path.suffix not in ASSET_SUFFIXES or not path.is_file():
            return match[0]
        return match[1] + match[2] + '?v=' + version(path.read_bytes()) + match[3]
    return ASSET_LINK.sub(replace, html)


def serve_asset(handler, path, content_type):
    body = path.read_bytes()
    digest = version(body)
    etag = 'W/"' + digest + '"'
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
    cache = 'private, max-age=31536000, immutable' if query.get('v') == [digest] else 'private, max-age=0, must-revalidate'
    headers = {'Cache-Control': cache, 'ETag': etag, 'Vary': 'Accept-Encoding'}
    matches = handler.headers.get('If-None-Match', '').split(',')
    if any(value.strip().removeprefix('W/') in ('*', etag.removeprefix('W/')) for value in matches):
        return handler.reply(304, b'', content_type, headers=headers)
    return handler.reply(200, body, content_type, headers=headers)

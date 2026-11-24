"""Bounded-memory attachment responses, independent of Handler.reply/gzip."""
from email.utils import formatdate, parsedate_to_datetime
import hashlib
import os
import re
import stat
import time
import urllib.parse

from .file_browser import FileError
from .file_types import inline_mime


CHUNK_SIZE = 256 * 1024


def byte_range(value, size):
    """None means a full response; multipart/unknown units are ignored per HTTP."""
    if not value:
        return None
    if not value.startswith('bytes=') or ',' in value:
        return None
    match = re.fullmatch(r'bytes=(\d*)-(\d*)', value)
    if not match or not any(match.groups()) or len(value) > 100:
        return None
    first, last = match.groups()
    if not first:
        count = int(last)
        if count == 0 or size == 0:
            raise FileError(416, '请求的文件范围不可用')
        return max(0, size - count), size - 1
    start, end = int(first), int(last) if last else size - 1
    if start >= size or start > end:
        raise FileError(416, '请求的文件范围不可用')
    return start, min(end, size - 1)


def file_etag(file, info):
    """Windows NTFS USN is a content revision; otherwise use an honest weak tag."""
    revision = None
    if os.name == 'nt':
        import ctypes
        import msvcrt
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        ioctl = kernel.DeviceIoControl
        ioctl.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                          ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        ioctl.restype = ctypes.c_int
        buffer = ctypes.create_string_buffer(4096)
        returned = ctypes.c_uint32()
        # FSCTL_READ_FILE_USN_DATA, no input requests USN_RECORD_V2.
        if ioctl(msvcrt.get_osfhandle(file.fileno()), 0x000900eb, None, 0, buffer, len(buffer), ctypes.byref(returned), None):
            data = buffer.raw[:returned.value]
            version = int.from_bytes(data[4:6], 'little')
            offset = 24 if version == 2 else 40 if version == 3 else None
            if offset is not None and len(data) >= offset + 8:
                revision = int.from_bytes(data[offset:offset + 8], 'little') or None
    identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, revision)
    digest = hashlib.sha256(repr(identity).encode()).hexdigest()[:32]
    # A weak validator MUST NOT be accepted by If-Range. On FAT/exFAT we can still
    # serve explicit Range requests; a versioned resume conservatively restarts.
    return ('' if revision is not None else 'W/') + '"' + digest + '"'


def if_range_matches(value, etag, modified, now):
    if not value:
        return True
    if value.startswith(('"', 'W/')):
        return not etag.startswith('W/') and value == etag
    try:
        timestamp = parsedate_to_datetime(value).timestamp()
        # HTTP dates have one-second precision. Only use sufficiently old dates
        # as validators; recent or malformed dates force a fresh full download.
        return timestamp == int(modified) and int(modified) <= now - 60
    except (ValueError, TypeError, OverflowError):
        return False


def download(handler, library, value, *, head=False, inline=False, slides=False):
    if not library.download_slots.acquire(blocking=False):
        return handler.reply(429, {'error': '已有 3 个文件正在下载，请稍后重试'}, headers={'Retry-After': '3'})
    file = None
    started, sent, outcome, size, actual = False, 0, 'failed', 0, None
    try:
        file, actual = library.slides.open_pdf(value) if slides else library.open_file(value)
        info = os.fstat(file.fileno())
        size = info.st_size
        mime = 'application/pdf' if slides else inline_mime(actual.name) if inline else 'application/octet-stream'
        if not mime:
            raise FileError(415, '此格式不能直接预览，请下载原文件查看')
        if inline and ((mime == 'application/pdf' and size > 100 * 1024 * 1024) or
                       (mime.startswith('image/') and size > 25 * 1024 * 1024)):
            raise FileError(413, '文件过大，请下载原文件查看')
        if not stat.S_ISREG(info.st_mode):
            raise FileError(400, '只支持下载普通文件')
        etag = file_etag(file, info)
        requested = handler.headers.get('Range') if not head else None
        if requested and not if_range_matches(handler.headers.get('If-Range'), etag, info.st_mtime, time.time()):
            requested = None
        try:
            span = byte_range(requested, size)
        except FileError as exc:
            return handler.reply(exc.status, {'error': str(exc)}, headers={'Content-Range': f'bytes */{size}', 'Accept-Ranges': 'bytes'})
        start, end = span if span is not None else (0, size - 1)
        length = max(0, end - start + 1)
        file.seek(start)
        handler.send_response(206 if span is not None else 200)
        handler.send_header('Content-Type', mime)
        handler.send_header('Content-Length', str(length))
        disposition = 'inline' if inline else 'attachment'
        name = actual.with_suffix('.pdf').name if slides else actual.name
        handler.send_header('Content-Disposition', disposition + '; filename="download"; filename*=UTF-8\'\'' + urllib.parse.quote(name, safe=''))
        handler.send_header('Accept-Ranges', 'bytes')
        handler.send_header('ETag', etag)
        handler.send_header('Last-Modified', formatdate(info.st_mtime, usegmt=True))
        handler.send_header('Cache-Control', 'private, no-store, no-transform')
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.send_header('Content-Security-Policy', "default-src 'none'; sandbox")
        handler.send_header('Referrer-Policy', 'no-referrer')
        if span is not None:
            handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        # Once headers may have been written, never append an HTTP/JSON error.
        started = True
        handler.end_headers()
        if head:
            outcome = 'head'
            return
        remaining = length
        while remaining:
            chunk = file.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                raise OSError('file shortened')
            handler.wfile.write(chunk)
            sent += len(chunk)
            remaining -= len(chunk)
        after = os.fstat(file.fileno())
        if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (info.st_size, info.st_mtime_ns, info.st_ctime_ns):
            raise OSError('file changed')
        outcome = 'sent'  # Bytes written to the connection, not proof of client storage.
    except (OSError, FileError, ValueError):
        if started:
            handler.close_connection = True
            outcome = 'interrupted'
        else:
            raise
    finally:
        if file is not None:
            file.close()
        library.download_slots.release()
        if actual is not None and not head:
            try:
                library.audit(actual, size, sent, ('preview-' if inline else '') + outcome)
            except OSError:
                pass

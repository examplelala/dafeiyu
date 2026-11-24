"""File endpoints run after the workbench's host, session and POST token checks."""
import re
import urllib.parse

from .file_browser import FileError
from .file_transfer import download
from .file_preview import preview


def handle(handler, path, body=None, *, head=False):
    library = handler.server.files
    try:
        if body is None:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query, keep_blank_values=True)
            def value(name, default=''):
                values = query.get(name, [default])
                if len(values) != 1:
                    raise FileError(400, '参数不能重复')
                return values[0]
            if path == '/api/files/locations':
                return handler.reply(200, library.locations())
            if path == '/api/files/list':
                try:
                    offset = int(value('offset', '0'))
                except ValueError:
                    raise FileError(400, '分页参数无效')
                return handler.reply(200, library.listing(value('path'), offset))
            if path == '/api/files/download':
                return download(handler, library, value('path'), head=head)
            if path == '/api/files/content':
                return download(handler, library, value('path'), head=head, inline=True)
            if path == '/api/files/slides/content':
                return download(handler, library, value('path'), head=head, inline=True, slides=True)
            if path == '/api/files/preview':
                return handler.reply(200, preview(library, value('path')))
            match = re.fullmatch(r'/api/files/search/([a-f0-9]{32})', path)
            if match:
                return handler.reply(200, library.search_state(match[1]))
        else:
            if path == '/api/files/search' and set(body) == {'path', 'query'}:
                return handler.reply(202, library.start_search(body['path'], body['query']))
            match = re.fullmatch(r'/api/files/search/([a-f0-9]{32})/cancel', path)
            if match and not body:
                return handler.reply(200, library.cancel_search(match[1]))
            raise FileError(400, '文件操作参数无效')
        return handler.reply(404, {'error': '文件接口不存在'})
    except FileError as exc:
        return handler.reply(exc.status, {'error': str(exc)})
    except FileNotFoundError:
        return handler.reply(404, {'error': '文件或目录不存在，可能已被移动或磁盘已断开'})
    except PermissionError:
        return handler.reply(403, {'error': 'Windows 工作台账户没有读取权限，或文件正在被占用'})
    except (OSError, ValueError):
        return handler.reply(409, {'error': '暂时无法读取，请刷新或稍后再试'})

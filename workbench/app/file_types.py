"""File labels and deliberately limited, non-executable preview formats."""
from pathlib import Path

GROUPS = {
    'pdf': ('PDF', {'.pdf'}),
    'word': ('Word', {'.doc', '.docx', '.docm', '.dotx', '.rtf', '.odt'}),
    'slides': ('PPT', {'.ppt', '.pptx', '.pptm', '.ppsx', '.odp', '.slide'}),
    'sheet': ('表格', {'.xls', '.xlsx', '.xlsm', '.csv', '.tsv', '.ods'}),
    'image': ('图片', {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.avif', '.ico', '.svg', '.heic', '.tif', '.tiff'}),
    'video': ('视频', {'.mp4', '.webm', '.mov', '.mkv', '.avi', '.m4v'}),
    'audio': ('音频', {'.mp3', '.m4a', '.wav', '.ogg', '.flac', '.aac'}),
    'archive': ('压缩包', {'.zip', '.7z', '.rar', '.gz', '.tar', '.bz2', '.xz', '.tgz'}),
    'code': ('代码', {'.py', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.html', '.htm', '.css', '.scss', '.json', '.xml', '.yaml', '.yml', '.toml', '.ini', '.sh', '.ps1', '.bat', '.sql', '.c', '.cpp', '.h', '.java', '.go', '.rs', '.vue', '.svelte', '.ipynb'}),
    'text': ('文本', {'.txt', '.md', '.markdown', '.log', '.tex', '.bib'}),
}
RASTER_MIME = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
               '.gif': 'image/gif', '.webp': 'image/webp', '.bmp': 'image/bmp',
               '.avif': 'image/avif', '.ico': 'image/x-icon'}
MEDIA_MIME = {'.mp4': 'video/mp4', '.webm': 'video/webm', '.m4v': 'video/mp4',
              '.mp3': 'audio/mpeg', '.m4a': 'audio/mp4', '.wav': 'audio/wav', '.ogg': 'audio/ogg'}
OFFICE = {'.docx', '.docm', '.dotx', '.pptx', '.pptm', '.ppsx', '.xlsx', '.xlsm'}


def describe(name, directory=False):
    if directory:
        return {'kind': 'folder', 'type_label': '文件夹', 'preview': None}
    suffix = Path(name).suffix.casefold()
    kind, label = next(((kind, label) for kind, (label, suffixes) in GROUPS.items() if suffix in suffixes), ('file', '文件'))
    preview = ('pdf' if suffix == '.pdf' else 'slides' if suffix in {'.ppt', '.pptx', '.pptm', '.ppsx'} else 'image' if suffix in RASTER_MIME else
               'media' if suffix in MEDIA_MIME else 'office' if suffix in OFFICE else
               'text' if kind in ('text', 'code') or suffix in ('.csv', '.tsv', '.svg') else None)
    return {'kind': kind, 'type_label': label, 'preview': preview}


def inline_mime(name):
    suffix = Path(name).suffix.casefold()
    return 'application/pdf' if suffix == '.pdf' else RASTER_MIME.get(suffix) or MEDIA_MIME.get(suffix)

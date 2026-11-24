"""Bounded text/OOXML previews, plus background static slide renditions."""
import os
import codecs
from pathlib import Path
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

from .file_browser import FileError
from .file_types import describe

TEXT_BYTES = 1024 * 1024
TEXT_CHARS = 200000
XML_BYTES = 4 * 1024 * 1024
OFFICE_BYTES = 32 * 1024 * 1024
NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
      'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
      'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
      's': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
      'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}


def decode(data, partial=False):
    encodings = ['utf-16'] if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ['utf-8-sig', 'gb18030']
    for encoding in encodings:
        try:
            text = codecs.getincrementaldecoder(encoding)(errors='strict').decode(data, final=not partial)
            if '\x00' in text:
                raise FileError(415, '此文件包含二进制内容，请下载查看')
            return text, encoding
        except UnicodeError:
            pass
    raise FileError(415, '暂时无法识别文字编码，请下载查看')


class OfficeReader:
    def __init__(self, file):
        self.zip = zipfile.ZipFile(file)
        if len(self.zip.infolist()) > 10000:
            raise FileError(413, '文档结构过大，请下载查看')
        self.bytes = 0

    def xml(self, name):
        info = self.zip.getinfo(name)
        if (info.file_size > XML_BYTES or info.file_size > max(1024, info.compress_size) * 200 or
                self.bytes + info.file_size > 16 * 1024 * 1024):
            raise FileError(413, '文档内容过大，请下载查看')
        self.bytes += info.file_size
        with self.zip.open(info) as source:
            raw = source.read(XML_BYTES + 1)
        if len(raw) > XML_BYTES:
            raise FileError(413, '文档内容过大，请下载查看')
        text, _ = decode(raw)
        if re.search(r'<!\s*(?:DOCTYPE|ENTITY)', text, re.I):
            raise FileError(415, '暂不支持此文档结构，请下载查看')
        return ET.fromstring(text)

    def targets(self, folder, main, tag):
        document = self.xml(f'{folder}/{main}.xml')
        relationships = self.xml(f'{folder}/_rels/{main}.xml.rels')
        mapping = {}
        for item in relationships:
            if item.get('TargetMode') == 'External':
                continue
            target = item.get('Target', '')
            name = posixpath.normpath(target.lstrip('/') if target.startswith('/') else folder + '/' + target)
            if name.startswith(folder + '/') and '..' not in name.split('/'):
                mapping[item.get('Id')] = name
        for item in document.findall(tag, NS):
            name = mapping.get(item.get('{' + NS['r'] + '}id'))
            if name:
                yield item, name

    def text(self, suffix):
        parts, limited, length = [], False, 0
        def add(value):
            nonlocal length, limited
            remaining = TEXT_CHARS - length
            if len(value) > remaining:
                limited = True
            if remaining > 0:
                parts.append(value[:remaining])
                length += min(len(value), remaining) + 1
            return length < TEXT_CHARS
        if suffix in ('.docx', '.docm', '.dotx'):
            document = self.xml('word/document.xml')
            for paragraph in document.findall('.//w:body//w:p', NS):
                value = ''.join(node.text or '' if node.tag == '{' + NS['w'] + '}t' else
                                '\t' if node.tag == '{' + NS['w'] + '}tab' else
                                '\n' if node.tag in ('{' + NS['w'] + '}br', '{' + NS['w'] + '}cr') else ''
                                for node in paragraph.iter())
                if not add(value):
                    limited = True
                    break
        elif suffix in ('.pptx', '.pptm', '.ppsx'):
            for number, (_, name) in enumerate(self.targets('ppt', 'presentation', './/p:sldId'), 1):
                if number > 100:
                    limited = True
                    break
                if not add('—— 第 ' + str(number) + ' 页 ——'):
                    limited = True
                    break
                slide = self.xml(name)
                for paragraph in slide.findall('.//a:p', NS):
                    if not add(''.join(node.text or '' for node in paragraph.findall('.//a:t', NS))):
                        limited = True
                        break
                if limited:
                    break
        else:
            strings = []
            if 'xl/sharedStrings.xml' in self.zip.namelist():
                strings = [''.join(n.text or '' for n in item.findall('.//s:t', NS))
                           for item in self.xml('xl/sharedStrings.xml').findall('s:si', NS)]
            for number, (item, name) in enumerate(self.targets('xl', 'workbook', './/s:sheet'), 1):
                if number > 3:
                    limited = True
                    break
                add('—— 工作表：' + item.get('name', str(number)) + ' ——')
                sheet = self.xml(name)
                for number, row in enumerate(sheet.findall('.//s:sheetData/s:row', NS), 1):
                    if number > 200:
                        limited = True
                        break
                    cells = []
                    for cell in row.findall('s:c', NS)[:30]:
                        value = cell.findtext('s:v', '', NS)
                        if cell.get('t') == 's':
                            value = strings[int(value)] if value.isdigit() and int(value) < len(strings) else ''
                        elif cell.get('t') == 'inlineStr':
                            value = ''.join(n.text or '' for n in cell.findall('.//s:t', NS))
                        cells.append(cell.get('r', '') + ': ' + value)
                    if not add(' | '.join(cells)):
                        limited = True
                        break
                if length >= TEXT_CHARS:
                    break
        return '\n'.join(parts), limited


def preview(library, value):
    if not library.preview_slots.acquire(blocking=False):
        raise FileError(429, '已有文档正在准备预览，请稍后重试')
    try:
        file, path = library.open_file(value)
        with file:
            size = os.fstat(file.fileno()).st_size
            data = {'name': path.name, 'path': str(path), 'size': size, **describe(path.name)}
            kind = data['preview']
            if kind is None:
                raise FileError(415, '此格式暂不支持预览，请下载原文件查看')
            if kind in ('pdf', 'image', 'media'):
                limit = 100 * 1024 * 1024 if kind == 'pdf' else 25 * 1024 * 1024 if kind == 'image' else None
                if limit and size > limit:
                    raise FileError(413, '文件过大，请下载原文件查看')
                return data
            if kind == 'text':
                raw = file.read(TEXT_BYTES + 1)
                text, encoding = decode(raw[:TEXT_BYTES], partial=size > TEXT_BYTES)
                data.update(text=text[:TEXT_CHARS], encoding=encoding,
                            truncated=size > TEXT_BYTES or len(text) > TEXT_CHARS,
                            note='文字预览；Markdown、网页和代码按原文显示。')
            else:
                if size > OFFICE_BYTES:
                    raise FileError(413, '文档过大，请下载原文件查看')
                rendition = None
                if kind == 'slides':
                    rendition = library.slides.request(str(path))
                    data['rendition'] = rendition
                    if rendition['status'] in ('queued', 'running', 'busy', 'ready'):
                        data['note'] = ('上下滚动查看幻灯片；下载按钮保存原文件。' if rendition['status'] == 'ready'
                                        else '正在准备幻灯片预览，首次打开需要转换…')
                        return data
                    # Keep the original text preview available if the renderer fails.
                    if path.suffix.casefold() == '.ppt':
                        data.update(preview='text', text='此演示文稿暂时无法生成版式预览，请下载原文件查看。',
                                    note=rendition.get('message', '版式预览暂不可用'))
                        return data
                    data['preview'] = 'office'
                reader = None
                try:
                    reader = OfficeReader(file)
                    text, limited = reader.text(path.suffix.casefold())
                except (zipfile.BadZipFile, KeyError, ET.ParseError, RuntimeError, ValueError, NotImplementedError):
                    raise FileError(415, '文档已加密、损坏或结构暂不支持，请下载原文件查看')
                finally:
                    if reader:
                        reader.zip.close()
                data.update(text=text, truncated=limited,
                            note='文字预览；不包含图片和完整排版，版式以原文件为准。')
                if rendition:
                    data['note'] = rendition.get('message', '版式预览暂不可用') + '；已显示文字预览。'
            return data
    finally:
        library.preview_slots.release()

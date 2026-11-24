"""Small generated documents shared by preview tests, never production material."""
import base64
from pathlib import Path
import zipfile


def pdf_bytes(pages=2):
    font = 3 + pages * 2
    children = ' '.join(str(3 + index * 2) + ' 0 R' for index in range(pages))
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
               f'<< /Type /Pages /Kids [{children}] /Count {pages} >>'.encode()]
    for index in range(pages):
        width, height = (594, 420) if index % 7 == 4 else (420, 594)
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Resources << /Font << /F1 {font} 0 R >> >> /Contents {4 + index * 2} 0 R >>'.encode())
        stream = f'BT /F1 20 Tf 40 {height - 94} Td (PDF preview page {index + 1}) Tj ET'.encode()
        objects.append(b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream')
    objects.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    result = b'%PDF-1.4\n'
    offsets = [0]
    for number, value in enumerate(objects, 1):
        offsets.append(len(result))
        result += str(number).encode() + b' 0 obj\n' + value + b'\nendobj\n'
    start = len(result)
    result += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    result += b''.join(f'{offset:010} 00000 n \n'.encode() for offset in offsets[1:])
    return result + f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n'.encode() + str(start).encode() + b'\n%%EOF\n'


def zip_document(path, members):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, text in members.items():
            archive.writestr(name, text)


def create(root):
    root = Path(root)
    root.mkdir(exist_ok=True)
    (root / '报告.pdf').write_bytes(pdf_bytes())
    (root / '长文档.pdf').write_bytes(pdf_bytes(80))
    (root / '笔记.md').write_text('# 预览测试\n<script>window.previewInjected=1</script>\n中文正常显示', encoding='utf-8')
    (root / '网页.html').write_text('<script>window.previewInjected=1</script>', encoding='utf-8')
    (root / '矢量图.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>bad()</script></svg>', encoding='utf-8')
    (root / '示意图.png').write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a/UQAAAAASUVORK5CYII='))
    (root / '旧文档.doc').write_bytes(b'legacy office')
    (root / '数据.zip').write_bytes(b'not a preview')
    (root / '.env').write_text('private', encoding='utf-8')
    zip_document(root / '简历.docx', {'word/document.xml': '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>简历正文</w:t><w:tab/><w:t>技术经历</w:t></w:r></w:p><w:p><w:r><w:t>&lt;script&gt;window.previewInjected=1&lt;/script&gt;</w:t></w:r></w:p></w:body></w:document>'})
    zip_document(root / '答辩.pptx', {
        'ppt/presentation.xml': '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId1"/></p:sldIdLst></p:presentation>',
        'ppt/_rels/presentation.xml.rels': '<Relationships><Relationship Id="rId1" Target="slides/slide1.xml"/><Relationship Id="rId2" Target="slides/slide2.xml"/></Relationships>',
        'ppt/slides/slide1.xml': '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>实际第二页</a:t></a:r></a:p></p:sld>',
        'ppt/slides/slide2.xml': '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>实际第一页</a:t></a:r></a:p></p:sld>'})
    zip_document(root / '结果.xlsx', {
        'xl/workbook.xml': '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="实验结果" r:id="rId1"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        'xl/sharedStrings.xml': '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>准确率</t></si></sst>',
        'xl/worksheets/sheet1.xml': '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1"><v>0.92</v></c></row></sheetData></worksheet>'})

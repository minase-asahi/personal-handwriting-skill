"""Read local document text without Word, shell commands, or extraction to disk."""
from pathlib import Path
import io
import re
import zipfile


def _ingest_text(data):
    codecs = ('utf-16',) if data.startswith((b'\xff\xfe',b'\xfe\xff')) else ('utf-8-sig','gb18030')
    for encoding in codecs:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError('无法识别文本编码，请另存为 UTF-8 后再试。')


def _ingest_markdown(text):
    text = re.sub(r'(?m)^ {0,3}(?:#{1,6}|>|[-*+])[ \t]+', '', text)
    text = re.sub(r'\[([^\]\n]+)\]\([^\n)]*\)', r'\1', text)
    return re.sub(r'(\*\*|__|~~|\x60)([^\n]*?)\1', r'\2', text)


def _ingest_word_xml(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries)>4096 or sum(i.file_size for i in entries)>256*1024*1024:
            raise ValueError('Word 文件解压后过大，请拆分文档。')
        for item in entries:
            name = item.filename.replace('\\','/')
            if name.startswith('/') or ':' in name or '..' in name.split('/') or item.flag_bits & 1:
                raise ValueError('Word 包含异常路径或加密条目。')
            if 'vbaproject' in name.lower():
                raise ValueError('请另存为不含宏的 .docx 文档。')
        main = [i for i in entries if i.filename=='word/document.xml']
        if len(main)!=1 or main[0].file_size>16*1024*1024:
            raise ValueError('Word 正文缺失、重复或过大。')
        return archive.read(main[0])


_OFFICE_MATH = ('{http://schemas.openxmlformats.org/officeDocument/2006/math}',
                '{http://purl.oclc.org/ooxml/officeDocument/math}')
_MATH_ERROR = 'Word 中有无法可靠转换的公式，请将该公式改为纯文本后重试。'


def _word_script(text, kind):
    source = '0123456789+-=()'
    target = '⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾' if kind == 'sup' else '₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎'
    if kind == 'sub':
        source += 'kxmn'
        target += 'ₖₓₘₙ'
    text = text.replace('−', '-')
    if all(c in source for c in text):
        return text.translate(str.maketrans(source, target))
    return ('^' if kind == 'sup' else '_') + '(' + text + ')'


def _word_structure(node, w, m, name):
    def field(key):
        parts = node.findall(m + key)
        if len(parts) != 1:
            raise ValueError(_MATH_ERROR)
        value = _word_inline(parts[0], w).strip()
        if not value:
            raise ValueError(_MATH_ERROR)
        return value

    if name == 'f':
        style = node.find(m + 'fPr/' + m + 'type')
        if style is not None and style.get(m + 'val') not in ('bar', 'skw', 'lin'):
            raise ValueError(_MATH_ERROR)
        return '(' + field('num') + ')/(' + field('den') + ')'
    if name == 'rad':
        if any(_word_inline(deg, w).strip() for deg in node.findall(m + 'deg')):
            raise ValueError(_MATH_ERROR)
        return '√(' + field('e') + ')'
    keys = {'sSup': ('sup',), 'sSub': ('sub',), 'sSubSup': ('sub', 'sup')}
    if name not in keys:
        raise ValueError(_MATH_ERROR)
    base = field('e')
    if len(base) > 1 and not base.isdecimal():
        base = '(' + base + ')'
    return base + ''.join(_word_script(field(k), k) for k in keys[name])


def _word_inline(node, w):
    tag = node.tag
    if not isinstance(tag, str):
        return ''
    if tag == w + 't':
        return node.text or ''
    if tag in (w + 'br', w + 'cr', w + 'tab'):
        return '　' if tag == w + 'tab' else '\n'
    if tag in (w + 'rPr', w + 'pPr', w + 'del'):
        return ''
    if tag.startswith(_OFFICE_MATH):
        prefix, name = tag.split('}', 1)
        if name == 't':
            return node.text or ''
        if name.endswith('Pr'):
            return ''
        if name not in ('oMath', 'oMathPara', 'r', 'e', 'sub', 'sup', 'num', 'den', 'deg'):
            return _word_structure(node, w, prefix + '}', name)
    text = ''.join(_word_inline(child, w) for child in node)
    if tag == w + 'r' and text:
        align = node.find(w + 'rPr/' + w + 'vertAlign')
        if align is not None:
            kind = align.get(w + 'val')
            if kind in ('superscript', 'subscript'):
                return _word_script(text, 'sup' if kind == 'superscript' else 'sub')
    return text


def _ingest_word(data):
    from lxml import etree
    try:
        parser = etree.XMLParser(no_network=True,resolve_entities=False,load_dtd=False)
        root = etree.fromstring(_ingest_word_xml(data),parser=parser)
    except (zipfile.BadZipFile, etree.XMLSyntaxError, RuntimeError, OSError) as exc:
        raise ValueError('Word 文件已损坏、加密或格式异常，请另存为 .docx。') from exc
    if root.getroottree().docinfo.doctype:
        raise ValueError('Word 正文包含不可用的 XML 声明。')
    namespace = etree.QName(root).namespace
    if namespace not in ('http://schemas.openxmlformats.org/wordprocessingml/2006/main',
                         'http://purl.oclc.org/ooxml/wordprocessingml/main'):
        raise ValueError('无法识别 Word 正文格式。')
    w = '{'+namespace+'}'
    body = root.find(w+'body')
    if body is None:
        raise ValueError('未找到 Word 正文。')
    def paragraph(node):
        return _word_inline(node, w)
    lines=[]
    for node in body:
        if node.tag==w+'p' or (isinstance(node.tag, str) and node.tag.startswith(_OFFICE_MATH)):
            lines.append(paragraph(node))
        if node.tag==w+'tbl':
            for row in node.findall(w+'tr'):
                cells=(' '.join(map(paragraph,cell.findall(w+'p'))) for cell in row.findall(w+'tc'))
                lines.append('　'.join(cells))
    return '\n'.join(lines)


def _ingest_pdf_module():
    try:
        import pypdf
    except ImportError as exc:
        raise ValueError('读取 PDF 需要 pypdf，也可改用纯文本。') from exc
    return pypdf


def _ingest_pdf_text(text):
    lines = text.replace('\r\n','\n').replace('\r','\n').split('\n')
    output=[]
    for line in lines:
        line=line.rstrip()
        if (line and output and output[-1] and not line[0].isspace()
                and re.search(r'[\u3400-\u9fff，、：；]$',output[-1])
                and re.match(r'[\u3400-\u9fff，、。！？]',line)):
            output[-1]+=line
        else:
            output.append(line)
    return '\n'.join(output).strip('\n')


def _ingest_pdf(data):
    pdf = _ingest_pdf_module()
    if b'%PDF-' not in data[:1024]:
        raise ValueError('无法识别 PDF 文件。')
    try:
        reader=pdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError('PDF 已加密，请先另存为未加密版本。')
        if len(reader.pages)>500:
            raise ValueError('PDF 超过 500 页，请拆分文档。')
        pages=[]
        length=0
        for page in reader.pages:
            text=_ingest_pdf_text(page.extract_text() or '')
            if not text.strip() and page.get_contents() is not None:
                raise ValueError('PDF 含无法读取的扫描页，请先识别文字。')
            if '\ufffd' in text:
                raise ValueError('PDF 存在无法识别的字符，请粘贴正文。')
            length+=len(text)
            if length>50000:
                raise ValueError('正文超过五万字，请分段生成。')
            if text.strip():
                pages.append(text)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('无法提取 PDF 正文，请检查文件或粘贴文字。') from exc
    if not pages:
        raise ValueError('PDF 为空或仅含扫描图片，请先识别文字。')
    return '\n'.join(pages)


def read_document(path: Path) -> str:
    """Return plain text from a supported file, leaving the original untouched."""
    suffix=path.suffix.lower()
    if suffix not in ('.txt','.md','.docx','.pdf'):
        raise ValueError('请使用 TXT、MD、DOCX 或有文字层的 PDF。')
    limit=32*1024*1024
    try:
        if not path.is_file() or path.stat().st_size>limit:
            raise ValueError('文件不存在或超过 32 MB，请检查文件。')
        with path.open('rb') as source:
            data=source.read(limit+1)
    except OSError as exc:
        raise ValueError('无法读取文件，请检查文件位置和访问权限。') from exc
    if len(data)>limit:
        raise ValueError('文件超过 32 MB，请拆分文档。')
    parser={'.pdf':_ingest_pdf,'.docx':_ingest_word}.get(suffix,_ingest_text)
    text=parser(data).replace('\r\n','\n').replace('\r','\n').strip('\n')
    if suffix=='.md':
        text=_ingest_markdown(text)
    if not text.strip() or '\x00' in text:
        raise ValueError('正文为空或不是有效文本。')
    if len(text)>50000:
        raise ValueError('正文超过五万字，请分段生成。')
    return text

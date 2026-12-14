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


# Keep the contents of math and code out of prose transformations. Markdown
# is not a math parser: preserve ambiguous notation instead of guessing.
_INLINE = re.compile(r'\\[([]|\\.|``*|\$\$?')
_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
_PREFIX = re.compile(r'^ {0,3}(#{1,6}|>|[-*+])[ \t]+')
_EMPHASIS = re.compile(r'(?<![A-Za-z0-9_])(\*\*|__|~~)(?=\S)(.{0,511}?\S)\1(?![A-Za-z0-9_])')


def _markdown_prose(line):
    line = re.sub(r'\[([^\[\]]+)\]\([^()]*\)', r'\1', line)
    prefix = _PREFIX.match(line)
    if prefix:
        body = line[prefix.end():]
        # A sign, comparison or product can resemble a list or quotation.
        operand = re.match(r'[\x00\d.([{\\$±√π∞]|\*\*\d|[A-Za-zΑ-ω](?![A-Za-z])', body)
        if prefix[1].startswith('#') or not operand:
            line = body

    def emphasis(match):
        # A spaced exponent like x **2 + y** 2 must retain both operators.
        if match[1] == '**' and match[2][0].isdigit() and re.compile(r'\s+\d').match(line, match.end()):
            return match[0]
        return match[2]

    return _EMPHASIS.sub(emphasis, line)


def _markdown_inline(line):
    protected = []
    parts = []
    pos = 0
    while match := _INLINE.search(line, pos):
        parts.append(line[pos:match.start()])
        start = match[0]
        pos = match.end()
        end = {r'\(': r'\)', r'\[': r'\]'}.get(start, start)
        if start.startswith('\\') and start == end:
            parts.append(start)
            continue
        close = line.find(end, pos)
        # Index the placeholder so removing a link target cannot shift another token.
        parts.append(f'\x00{len(protected)}\x00')
        if close < 0:
            # Preserve the rest of an ambiguous or unfinished expression.
            protected.append(line[match.start():])
            pos = len(line)
            break
        stop = close + len(end)
        protected.append(line[pos:close] if start[0] == '`' else line[match.start():stop])
        pos = stop
    parts.append(line[pos:])
    prose = _markdown_prose(''.join(parts))
    return re.sub(r'\x00(\d+)\x00', lambda m: protected[int(m[1])], prose)


def _ingest_markdown(text):
    if '\x00' in text:
        raise ValueError('正文含不支持的控制符。')
    output = []
    fence = display = None
    for line in text.split('\n'):
        stripped = line.strip()
        marker = _FENCE.match(line)
        if fence:
            if marker and not marker[2].strip() and marker[1].startswith(fence):
                fence = None
            else:
                output.append(line)
        elif display:
            output.append(line)
            if display in line:
                display = None
        elif marker and marker[1] in marker[2]:
            output.append(_markdown_inline(line))
        elif marker:
            fence = marker[1]
            # Only discard an ordinary language tag, never an expression.
            if not re.fullmatch(r'[\w.+#-]*', marker[2].strip()):
                output.append(line)
        elif line.startswith(('    ', '\t')):
            output.append(line)
        elif stripped.startswith(('$$', r'\[')):
            close = '$$' if stripped.startswith('$$') else r'\]'
            display = None if close in stripped[2:] else close
            output.append(line)
        else:
            output.append(_markdown_inline(line))
    return '\n'.join(output)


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
        styles = [i for i in entries if i.filename == 'word/styles.xml']
        if len(styles) > 1 or (styles and styles[0].file_size > 16 * 1024 * 1024):
            raise ValueError('Word 样式重复或过大。')
        return archive.read(main[0]), archive.read(styles[0]) if styles else None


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


def _word_alignment(styles, w):
    """Resolve direct, character, paragraph and default vertical alignment in order."""
    ids, defaults = {}, {}
    base = None

    def value(node, *parts):
        if node is None:
            return None
        child = node.find('/'.join(w + part for part in parts))
        return child.get(w + 'val') if child is not None else None

    if styles is not None:
        base = value(styles, 'docDefaults', 'rPrDefault', 'rPr', 'vertAlign')
        for style in styles.findall(w + 'style'):
            key = style.get(w + 'styleId')
            if not key:
                continue
            ids[key] = (value(style, 'rPr', 'vertAlign'), value(style, 'basedOn'))
            if style.get(w + 'default') in ('1', 'true', 'on'):
                defaults[style.get(w + 'type')] = key

    def inherited(key):
        seen = set()
        while key in ids:
            if key in seen or len(seen) >= 64:
                raise ValueError('Word 样式继承关系异常，请简化样式后重试。')
            seen.add(key)
            align, key = ids[key]
            if align is not None:
                return align
        return None

    def resolve(run):
        # Explicit baseline cancels an inherited superscript or subscript.
        direct = value(run, 'rPr', 'vertAlign')
        if direct is not None:
            return direct
        character = value(run, 'rPr', 'rStyle') or defaults.get('character')
        align = inherited(character)
        if align is not None:
            return align
        paragraph = next(run.iterancestors(w + 'p'), None)
        style = value(paragraph, 'pPr', 'pStyle') or defaults.get('paragraph')
        return inherited(style) or base

    return resolve


def _word_structure(node, w, m, name, align):
    def field(key):
        parts = node.findall(m + key)
        if len(parts) != 1:
            raise ValueError(_MATH_ERROR)
        value = _word_inline(parts[0], w, align).strip()
        if not value:
            raise ValueError(_MATH_ERROR)
        return value

    if name == 'f':
        style = node.find(m + 'fPr/' + m + 'type')
        if style is not None and style.get(m + 'val') not in ('bar', 'skw', 'lin'):
            raise ValueError(_MATH_ERROR)
        return '(' + field('num') + ')/(' + field('den') + ')'
    if name == 'rad':
        if any(_word_inline(deg, w, align).strip() for deg in node.findall(m + 'deg')):
            raise ValueError(_MATH_ERROR)
        return '√(' + field('e') + ')'
    keys = {'sSup': ('sup',), 'sSub': ('sub',), 'sSubSup': ('sub', 'sup')}
    if name not in keys:
        raise ValueError(_MATH_ERROR)
    base = field('e')
    if len(base) > 1 and not base.isdecimal():
        base = '(' + base + ')'
    return base + ''.join(_word_script(field(k), k) for k in keys[name])


def _word_inline(node, w, align):
    tag = node.tag
    if not isinstance(tag, str):
        return ''
    if tag == w + 't':
        return node.text or ''
    if tag in (w + 'br', w + 'cr', w + 'tab'):
        return '　' if tag == w + 'tab' else '\n'
    if tag == w + 'noBreakHyphen':
        return '‑'  # U+2011
    if tag in (w + 'rPr', w + 'pPr', w + 'del', w + 'moveFrom', w + 'sdtPr', w + 'sdtEndPr'):
        return ''
    if tag in (w + 'drawing', w + 'pict', w + 'object', w + 'sym', w + 'altChunk'):
        raise ValueError('Word 正文含图形、嵌入对象或字体符号，请转写为文字后重试。')
    if tag.startswith(_OFFICE_MATH):
        prefix, name = tag.split('}', 1)
        if name == 't':
            return node.text or ''
        if name.endswith('Pr'):
            return ''
        if name not in ('oMath', 'oMathPara', 'r', 'e', 'sub', 'sup', 'num', 'den', 'deg'):
            return _word_structure(node, w, prefix + '}', name, align)
    text = ''.join(_word_inline(child, w, align) for child in node)
    if tag == w + 'r' and text:
        kind = align(node)
        if kind in ('superscript', 'subscript'):
            return _word_script(text, 'sup' if kind == 'superscript' else 'sub')
    return text


def _word_children(node, w):
    """Unwrap visible content at paragraph, table, row and cell boundaries."""
    for child in node:
        if child.tag == w + 'sdt':
            content = child.find(w + 'sdtContent')
            if content is not None:
                yield from _word_children(content, w)
        elif child.tag in (w + 'customXml', w + 'ins', w + 'moveTo'):
            yield from _word_children(child, w)
        elif child.tag not in (w + 'del', w + 'moveFrom'):
            yield child


def _word_blocks(parent, w, align):
    for node in _word_children(parent, w):
        if not isinstance(node.tag, str):
            continue
        if node.tag == w + 'p' or node.tag.startswith(_OFFICE_MATH):
            yield _word_inline(node, w, align)
        elif node.tag == w + 'tbl':
            for row in _word_children(node, w):
                if row.tag == w + 'tr':
                    cells = (' '.join(_word_blocks(cell, w, align))
                             for cell in _word_children(row, w) if cell.tag == w + 'tc')
                    yield '　'.join(cells)
        elif node.tag == w + 'altChunk' or node.find('.//' + w + 't') is not None:
            raise ValueError('Word 中有无法读取的正文块，请转为普通段落后重试。')


def _ingest_word(data):
    from lxml import etree

    def parse(part):
        parser = etree.XMLParser(no_network=True, resolve_entities=False, load_dtd=False)
        node = etree.fromstring(part, parser=parser)
        if node.getroottree().docinfo.doctype:
            raise ValueError('Word 包含不可用的 XML 声明。')
        return node

    try:
        document, style_data = _ingest_word_xml(data)
        root = parse(document)
        styles = parse(style_data) if style_data is not None else None
    except (zipfile.BadZipFile, etree.XMLSyntaxError, RuntimeError, OSError) as exc:
        raise ValueError('Word 文件已损坏、加密或格式异常，请另存为 .docx。') from exc
    namespace = etree.QName(root).namespace
    if namespace not in ('http://schemas.openxmlformats.org/wordprocessingml/2006/main',
                         'http://purl.oclc.org/ooxml/wordprocessingml/main'):
        raise ValueError('无法识别 Word 正文格式。')
    w = '{' + namespace + '}'
    if styles is not None and styles.tag != w + 'styles':
        raise ValueError('无法识别 Word 样式格式。')
    body = root.find(w + 'body')
    if body is None:
        raise ValueError('未找到 Word 正文。')
    return '\n'.join(_word_blocks(body, w, _word_alignment(styles, w)))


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

"""Small, in-memory Word fixtures. No Word installation or user documents needed."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/personal-handwriting/scripts'))
import ingest
import mixed
import render

WORD = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
STRICT = 'http://purl.oclc.org/ooxml/wordprocessingml/main'
MATH = 'http://schemas.openxmlformats.org/officeDocument/2006/math'


def docx(body, styles=None, namespace=WORD, extras=()):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('word/document.xml',
                         f'<w:document xmlns:w="{namespace}" xmlns:m="{MATH}">'
                         f'<w:body>{body}</w:body></w:document>')
        if styles is not None:
            archive.writestr('word/styles.xml', styles)
        for name, content in extras:
            archive.writestr(name, content)
    return data.getvalue()


def paragraph(text):
    return f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'


def control(content):
    return f'<w:sdt><w:sdtPr><w:alias w:val="Label"/></w:sdtPr><w:sdtContent>{content}</w:sdtContent></w:sdt>'


def styled_run(text, style, override=''):
    return (f'<w:r><w:rPr><w:rStyle w:val="{style}"/>{override}</w:rPr>'
            f'<w:t>{text}</w:t></w:r>')


class WordTests(unittest.TestCase):
    def test_nonbreaking_hyphen_in_part_number(self):
        body = '<w:p><w:r><w:t>M12</w:t><w:noBreakHyphen/><w:t>1.5</w:t></w:r></w:p>'
        for ns in (WORD, STRICT):
            with self.subTest(namespace=ns):
                self.assertEqual(ingest._ingest_word(docx(body, namespace=ns)), 'M12‑1.5')

    def test_nonbreaking_part_number_wraps_as_one_unit(self):
        items = [(s, None, 1) for s in 'AB M12‑1.5']
        rows = mixed.wrap_mixed(items, 8)
        self.assertEqual([''.join(i[0] for i in row) for row in rows], ['AB ', 'M12‑1.5'])

    def test_block_controls_keep_order_and_line_breaks(self):
        body = paragraph('A') + control(control(paragraph('12.50 mm') + paragraph('±0.01'))) + paragraph('B')
        self.assertEqual(ingest._ingest_word(docx(body)), 'A\n12.50 mm\n±0.01\nB')

    def test_inline_control_and_wrapped_table_row_and_cell(self):
        inline = '<w:p>' + control('<w:r><w:t>mm</w:t></w:r>') + '</w:p>'
        cells = control('<w:tc>' + control(paragraph('12')) + '</w:tc>') + '<w:tc>' + inline + '</w:tc>'
        body = '<w:tbl>' + control('<w:tr>' + cells + '</w:tr>') + '</w:tbl>'
        self.assertEqual(ingest._ingest_word(docx(body)), '12　mm')

    def test_character_style_inheritance_and_baseline_override(self):
        styles = f"""<w:styles xmlns:w="{WORD}">
          <w:style w:type="character" w:styleId="Raised">
            <w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style>
          <w:style w:type="character" w:styleId="Power">
            <w:basedOn w:val="Raised"/></w:style></w:styles>"""
        body = ('<w:p><w:r><w:t>25 mm</w:t></w:r>' + styled_run('2', 'Power') +
                styled_run('3', 'Power', '<w:vertAlign w:val="baseline"/>') + '</w:p>')
        self.assertEqual(ingest._ingest_word(docx(body, styles)), '25 mm²3')

    def test_paragraph_and_direct_formatting(self):
        styles = f"""<w:styles xmlns:w="{WORD}">
          <w:style w:type="paragraph" w:styleId="Lower">
            <w:rPr><w:vertAlign w:val="subscript"/></w:rPr></w:style></w:styles>"""
        body = """<w:p><w:pPr><w:pStyle w:val="Lower"/></w:pPr>
          <w:r><w:t>3</w:t></w:r>
          <w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:t>2</w:t></w:r></w:p>"""
        self.assertEqual(ingest._ingest_word(docx(body, styles)), '₃²')

    def test_circular_style_fails_clearly(self):
        styles = f'<w:styles xmlns:w="{WORD}"><w:style w:styleId="A"><w:basedOn w:val="A"/></w:style></w:styles>'
        with self.assertRaisesRegex(ValueError, '样式继承'):
            ingest._ingest_word(docx('<w:p>' + styled_run('2', 'A') + '</w:p>', styles))

    def test_math_still_converts_subscripts_and_fractions(self):
        body = """<w:p><m:oMath><m:f>
          <m:num><m:sSub><m:e><m:r><m:t>x</m:t></m:r></m:e>
          <m:sub><m:r><m:t>2</m:t></m:r></m:sub></m:sSub></m:num>
          <m:den><m:r><m:t>3</m:t></m:r></m:den></m:f></m:oMath></w:p>"""
        self.assertEqual(ingest._ingest_word(docx(body)), '(x₂)/(3)')

    def test_unsupported_objects_do_not_disappear_between_text(self):
        for name in ('drawing', 'pict', 'object', 'sym'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, '转写'):
                ingest._ingest_word(docx(paragraph('A') + f'<w:p><w:r><w:{name}/></w:r></w:p>' + paragraph('B')))

    def test_styles_cannot_introduce_a_doctype(self):
        with self.assertRaisesRegex(ValueError, 'XML'):
            ingest._ingest_word(docx(paragraph('A'), f'<!DOCTYPE styles><w:styles xmlns:w="{WORD}"/>'))

    def test_word_with_macros_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '宏'):
            ingest._ingest_word(docx(paragraph('x'), extras=[('word/vbaProject.bin', b'')]))


class DocumentTests(unittest.TestCase):
    def test_utf16_and_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'draft.md'
            source.write_bytes('# 记录\r\n**H₂O** = 1.5'.encode('utf-16'))
            self.assertEqual(render.read_text(source), '记录\nH₂O = 1.5')

    def test_text_pdf(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject as Name

        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=100)
        font = DictionaryObject({Name('/Type'): Name('/Font'), Name('/Subtype'): Name('/Type1'),
                                 Name('/BaseFont'): Name('/Helvetica')})
        fonts = DictionaryObject({Name('/F1'): font})
        page[Name('/Resources')] = DictionaryObject({Name('/Font'): fonts})
        content = DecodedStreamObject()
        content.set_data(b'BT /F1 12 Tf 20 50 Td (12.50 mm) Tj ET')
        page.replace_contents(content)
        stream = io.BytesIO()
        writer.write(stream)
        self.assertEqual(ingest._ingest_pdf(stream.getvalue()), '12.50 mm')

    def test_blank_or_invalid_pdf_fails(self):
        with self.assertRaisesRegex(ValueError, 'PDF'):
            ingest._ingest_pdf(b'plain text')

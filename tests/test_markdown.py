"""Regression tests for mixed Markdown, math and source code."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/personal-handwriting/scripts'))
import ingest


class MarkdownTests(unittest.TestCase):
    def test_preserve_display_math(self):
        for block in ('$$\n- 3 + 2 = -1\n+ 4\n$$',
                      '\\[\n- x ** 2 + y ** 2\n\\]',
                      '$$\n# tensor [i](j)\n**t**\n$$',
                      '$$ - 3\n+ 2 = -1 $$',
                      '$$\n- 3\n- 4'):
            with self.subTest(block=block):
                self.assertEqual(ingest._ingest_markdown('# Math\n'+block), 'Math\n'+block)

    def test_plain_formulas(self):
        for formula in ('- 3 + 2 = -1', '+ 4', ' - x', '+ (a-b)', '- λ', '> 0', '- x+y',
                        'x**2+y**2', 'x ** 2 + y ** 2', 'x **2 + y** 2'):
            with self.subTest(formula=formula):
                self.assertEqual(ingest._ingest_markdown(formula), formula)

    def test_protected_inline(self):
        for data in ('$[x](y) **a**$', '$$[i](t)$$', r'\([a](x) + \alpha\)', r'\[[i](t)\]'):
            with self.subTest(data=data):
                source='**Given** '+data+' [link](file.txt)'
                self.assertEqual(ingest._ingest_markdown(source),'Given '+data+' link')
        self.assertEqual(ingest._ingest_markdown('[$x ** 2 + y ** 2$](https://example.org)'),
                         '$x ** 2 + y ** 2$')
        self.assertEqual(ingest._ingest_markdown('[price](https://example.org/$u$) = $x$'),
                         'price = $x$')

    def test_fences_and_code(self):
        self.assertEqual(ingest._ingest_markdown('```x ** 2 + y ** 2```\n# Next'),
                         'x ** 2 + y ** 2\nNext')
        self.assertIn('x ** 2 + y ** 2', ingest._ingest_markdown('```math x ** 2 + y ** 2'))
        for start,end in (('```math','```'),('~~~~ python','~~~~~')):
            snippet='- 3 + 2 = -1\nx ** 2 + y ** 2\n# comment\n[i](t)\n**bold**'
            self.assertEqual(ingest._ingest_markdown(start+'\n'+snippet+'\n'+end+'\n# Next'),
                             snippet+'\nNext')
        self.assertEqual(ingest._ingest_markdown('code `**x** [i](t)` and ``a`b``'),
                         'code **x** [i](t) and a`b')
        self.assertEqual(ingest._ingest_markdown('    # code [x](t)'), '    # code [x](t)')

    def test_normal_markdown(self):
        source='# Title\n> Quote\n- Item\n* **H₂O** = 1.5\n+ [link](https://example.org)\n__OK__ ~~删掉~~'
        self.assertEqual(ingest._ingest_markdown(source),'Title\nQuote\nItem\nH₂O = 1.5\nlink\nOK 删掉')
        self.assertEqual(ingest._ingest_markdown('这是**重点**。'), '这是重点。')
        self.assertEqual(ingest._ingest_markdown('a **unclosed'), 'a **unclosed')
        self.assertEqual(ingest._ingest_markdown('a [unclosed](abc'), 'a [unclosed](abc')

    def test_escapes_and_incomplete_lines(self):
        self.assertEqual(ingest._ingest_markdown(r'\$9 **only**'), r'\$9 only')
        self.assertEqual(ingest._ingest_markdown('- $x$'), '- $x$')
        self.assertEqual(ingest._ingest_markdown('- **3** + 1'), '- 3 + 1')
        self.assertEqual(ingest._ingest_markdown('cost $[3](x)'), 'cost $[3](x)')
        with self.assertRaisesRegex(ValueError, '控制符'):
            ingest._ingest_markdown('abc\x00')


if __name__ == '__main__':
    unittest.main()

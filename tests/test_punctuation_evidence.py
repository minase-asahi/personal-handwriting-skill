"""Training evidence must follow the exact glyph selected for typesetting."""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/personal-handwriting/scripts'
sys.path.insert(0, str(SCRIPTS))
import fit_mixed
import profiles
import render
import sdt
import typeset


PAIRS = tuple(zip('！（），／：；？～', '!(),/:;?~', strict=True))


class PunctuationEvidence(unittest.TestCase):
    def setUp(self):
        self.glyphs = profiles.standard()
        self.bank = profiles.Bank({}, {'一': sdt.decode([[32, 230, 480, 230]])},
                                  self.glyphs, trained=frozenset())

    def test_fullwidth_pairs_keep_their_own_training_keys(self):
        inks = {wide: self.glyphs[wide][:1] for wide, _ in PAIRS}
        pairs, latin, unusable = fit_mixed._inputs(inks, self.glyphs)
        self.assertEqual({key for key, _ in pairs}, set(inks))
        self.assertEqual((latin, unusable), ([], 0))

    def test_exact_key_takes_priority_in_both_directions(self):
        for wide, narrow in PAIRS:
            for trained, missing in ((wide, narrow), (narrow, wide)):
                with self.subTest(text=wide, trained=trained):
                    bank = replace(self.bank, trained=frozenset(trained))
                    info = render.check(bank, wide + wide + narrow, personal=True)
                    self.assertEqual(info['missing'], missing)
                    self.assertEqual(info['sample_hits'], 2 if trained == wide else 1)
                    self.assertEqual(info['unrenderable'], '')
                    self.assertEqual(info['character_sources'], {'supplement': 3})

    def test_mask_and_evidence_agree_when_only_the_fallback_is_trained(self):
        bank = replace(self.bank, trained=frozenset('!'))
        mark = bank.marks('！')['！'][0]
        self.assertNotEqual(mark.mask, typeset.decode(self.glyphs['!'][0]).mask)
        self.assertEqual(mark.mask, typeset.decode(self.glyphs['！'][0]).mask)
        self.assertEqual(render.check(bank, '！')['sample_hits'], 0)

    def test_absent_wide_glyph_uses_the_narrow_form(self):
        pool = {key: rows for key, rows in self.glyphs.items() if key != '！'}
        bank = replace(self.bank, extra=pool, trained=frozenset('!A8'))
        info = render.check(bank, '！Ａ８', personal=True)
        self.assertEqual((info['missing'], info['sample_hits']), ('', 3))
        self.assertEqual(bank.marks('！')['！'][0].mask, typeset.decode(pool['!'][0]).mask)

    def test_unknown_direct_and_generic_remain_distinct(self):
        legacy = replace(self.bank, trained=None)
        unknown = render.check(legacy, '！！', personal=True)
        self.assertEqual((unknown['unknown_training'], unknown['unknown_characters']), ('！', 2))
        self.assertIsNone(unknown['sample_rate'])
        direct = replace(self.bank, direct={'!': self.glyphs['!']})
        self.assertEqual(render.check(direct, '！', direct_only=True)['sample_hits'], 1)
        generic = replace(self.bank, extra={})
        self.assertEqual(render.check(generic, '！', personal=True)['missing'], '！')

    def test_saved_profile_cli_check_and_render_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            profiles.save(replace(self.bank, trained=frozenset('一！')), folder / 'bank')
            (folder / 'text.txt').write_text('一！！ !', encoding='utf-8')

            def run(action, *args):
                cmd = [sys.executable, '-B', str(SCRIPTS / 'handwriting.py'), action,
                       '--profile', 'bank', '--input', 'text.txt', *args]
                result = subprocess.run(cmd, cwd=folder, capture_output=True, timeout=45)
                self.assertEqual(result.returncode, 2 if action == 'check' else 0, result.stderr)
                return json.loads(result.stdout)

            checked = run('check', '--personal')
            rendered = run('render', '--format', 'note', '--out', 'out')
            self.assertEqual(checked['missing'], '!')
            for info in (checked, rendered):
                self.assertEqual((info['characters'], info['sample_hits'], info['sample_rate']),
                                 (4, 3, 0.75))
            with Image.open(folder / rendered['files'][0]) as page:
                self.assertEqual(page.format, 'PNG')
                page.verify()

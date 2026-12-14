"""CPU training tests use only artificial geometric marks."""
import base64
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'personal-handwriting' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import fit_mixed
import profiles
import typeset


def record(width=48, faint=False):
    image = Image.new('L', (width, 44))
    draw = ImageDraw.Draw(image)
    for x in range(3, width-11, 20):
        draw.line([(x,34), (x+7,8), (x+13,34)], fill=1 if faint else 255, width=4)
    buf = io.BytesIO()
    image.save(buf, 'PNG')
    return {'metrics':[width,44,39,width+4], 'png':base64.b64encode(buf.getvalue()).decode()}


class PublicApi(unittest.TestCase):
    def test_no_non_han_no_torch(self):
        with patch.dict(sys.modules, {'torch':None}):
            extra,words,report = fit_mixed.fit({'一':[record()]}, {}, 'cpu')
        self.assertEqual((extra,words), ({},{}))
        self.assertEqual(report['generated'],0)

    def test_invalid_device(self):
        with self.assertRaises(ValueError):
            fit_mixed.fit({}, {}, 'remote')

    def test_faint_skipped(self):
        import adapt
        inks = {'5':[record(faint=True)],'e':[record(faint=True),record()],'Foo':[record()]}
        usable = adapt.usable_keys(inks)
        self.assertEqual(usable, {'e'})
        extra,words,report = fit_mixed.fit({'5':[record(faint=True)]}, {'5':[record()]}, 'cpu')
        self.assertEqual((extra,words,report['unusable']), ({},{},1))


@unittest.skipUnless(importlib.util.find_spec('torch'), 'optional training environment')
class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import torch
        cls.threads = torch.get_num_threads()
        torch.set_num_threads(2)

    @classmethod
    def tearDownClass(cls):
        import torch
        torch.set_num_threads(cls.threads)

    def test_partial_ink(self):
        standard = profiles.standard()
        inks = {'5':[record()], 'A':[record(22)], 'test':[record(100)], '一':[record(25)]}
        snapshot = profiles.encode(inks)
        extra,words,report = fit_mixed.fit(inks,standard,'cpu')
        self.assertEqual(set(extra),set(standard))
        self.assertEqual(set(words),{'test'})
        self.assertEqual(report['latin_samples'],2)
        self.assertEqual(report['digit_samples'],1)
        self.assertEqual(report['letter_samples'],1)
        self.assertEqual(report['word_samples'],1)
        self.assertEqual(report['paired_keys'],2)
        self.assertEqual(report['words'],1)
        self.assertTrue(all(isinstance(v,int) for v in report.values()))
        self.assertNotIn('test',json.dumps(report))
        self.assertEqual(snapshot,profiles.encode(inks))
        for key,rows in profiles.checked(extra | words).items():
            mark=typeset.decode(rows[0])
            self.assertGreater(mark.mask.getextrema()[1],100)
            self.assertNotIn(rows[0],inks.get(key,[]))
            self.assertNotIn(rows[0],standard.get(key,[]))
        self.assertEqual(words['test'][0]['metrics'],inks['test'][0]['metrics'])

    def test_words_without_pairs(self):
        extra,words,report=fit_mixed.fit({"can't":[record(100)]},profiles.standard(),'cpu')
        self.assertEqual(extra,{})
        self.assertEqual(list(words),["can't"])
        self.assertEqual(report['latin_samples'],1)
        self.assertNotIn(words["can't"][0],[record(100)])

    def test_one_symbol_pair(self):
        generic=profiles.standard()
        subset={k:generic[k] for k in ['+','0','!','。']}
        extra,words,report=fit_mixed.fit({'+':[record(22)]},subset,'cpu')
        self.assertEqual((words,report['paired_samples']),({},1))
        self.assertEqual(set(extra),set(subset))
        for key in extra:
            self.assertEqual(extra[key][0]['metrics'],subset[key][0]['metrics'])


if __name__=='__main__':
    unittest.main()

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
import fit_latin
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
        self.assertIsNone(report['transfer'])
        self.assertIsNone(report['english'])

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

    @unittest.skipUnless(importlib.util.find_spec('cv2'), 'optional OpenCV preprocessing')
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
        latin=report['english']
        self.assertEqual((latin['device'],latin['epochs'],latin['batch'],latin['steps']),('cpu',120,18,120))
        self.assertEqual((latin['seed'],latin['code_shape']),(14781,[12,12,30]))
        self.assertEqual(latin['lr'],[.043,.003])
        self.assertEqual(latin['eta_min'],.00018)
        self.assertLess(latin['loss_end'],latin['loss_start'])
        self.assertEqual(report['transfer']['cv']['samples'],2)
        self.assertEqual(report['transfer']['evaluation']['holdout_keys'],1)
        self.assertNotIn('test',json.dumps(report))
        self.assertEqual(snapshot,profiles.encode(inks))
        for key,rows in profiles.checked(extra | words).items():
            mark=typeset.decode(rows[0])
            self.assertGreater(mark.mask.getextrema()[1],100)
            self.assertNotIn(rows[0],inks.get(key,[]))
            self.assertNotIn(rows[0],standard.get(key,[]))
        self.assertEqual(words['test'][0]['metrics'],inks['test'][0]['metrics'])

    @unittest.skipUnless(importlib.util.find_spec('cv2'), 'optional OpenCV preprocessing')
    def test_words_without_pairs(self):
        extra,words,report=fit_mixed.fit({"can't":[record(100)]},profiles.standard(),'cpu')
        self.assertEqual(extra,{})
        self.assertEqual(list(words),["can't"])
        self.assertEqual(report['latin_samples'],1)
        self.assertIsNone(report['transfer'])
        self.assertEqual(report['english']['samples'],1)
        self.assertNotIn(words["can't"][0],[record(100)])

    def test_one_symbol_pair(self):
        generic=profiles.standard()
        subset={k:generic[k] for k in ['+','0','!','。']}
        extra,words,report=fit_mixed.fit({'+':[record(22)]},subset,'cpu')
        self.assertEqual((words,report['paired_samples']),({},1))
        self.assertEqual(set(extra),set(subset))
        self.assertIsNone(report['english'])
        self.assertIsNone(report['transfer']['cv'])
        self.assertIsNone(report['transfer']['evaluation'])
        self.assertEqual(report['transfer']['final']['steps'],8)
        for key in extra:
            self.assertEqual(extra[key][0]['metrics'],subset[key][0]['metrics'])

    def test_transfer_disjoint_and_full_fit_even_if_cuda_requested(self):
        generic=profiles.standard()
        subset={k:generic[k] for k in '2345678'}
        inks={k:[record(22),record(48)] for k in '234567'}
        extra,words,report=fit_mixed.fit(inks,subset,'cuda')
        self.assertEqual((set(extra),words),(set(subset),{}))
        transfer=report['transfer']
        self.assertEqual((transfer['device'],transfer['seed'],transfer['batch']),('cpu',143,32))
        self.assertEqual(transfer['parameters'],22942)
        self.assertEqual(transfer['epochs'],8)
        self.assertEqual(transfer['final']['samples'],12)
        self.assertEqual(transfer['final']['fit_keys'],6)
        self.assertEqual(transfer['evaluation']['holdout_keys'],2)
        folds=transfer['cv']['folds']
        self.assertEqual(len(folds),5)
        self.assertEqual(sum(f['holdout_keys'] for f in folds),6)
        self.assertTrue(all(f['samples']==2*f['fit_keys'] for f in folds))
        self.assertTrue(0<=transfer['cv']['exported']<=1)
        self.assertTrue(all('keys' not in f for f in folds))

    @unittest.skipUnless(importlib.util.find_spec('cv2'), 'optional OpenCV preprocessing')
    def test_contour_field_and_decoder(self):
        import torch
        field=fit_latin.distance_field(record())
        self.assertEqual(field.shape,(96,240))
        self.assertEqual(float(field.min()),-1.)
        self.assertGreater(float(field.max()),.5)
        self.assertIsNone(fit_latin.distance_field(record(faint=True)))
        net=fit_latin.network(2)
        self.assertEqual(tuple(net.code.shape),(2,12,12,30))
        self.assertEqual(tuple(net(torch.tensor([0])).shape),(1,1,96,240))
        conv=[(m.in_channels,m.out_channels,m.kernel_size[0])
              for m in net.decode if isinstance(m,torch.nn.Conv2d)]
        self.assertEqual(conv,[(12,40,3),(40,96,3),(24,64,3),(16,32,3),(8,1,5)])

    @unittest.skipUnless(importlib.util.find_spec('cv2'), 'optional OpenCV preprocessing')
    def test_unusable_contour_does_not_fail_other_training(self):
        mark=fit_latin.pack(Image.new('L',(27,16),60),[27,16,16,31])
        extra,words,report=fit_mixed.fit({'low':[mark]},profiles.standard(),'cpu')
        self.assertEqual((extra,words,report['latin_samples']),({},{},0))
        self.assertEqual(report['unusable'],1)

    def test_failed_latin_variant_not_counted_as_reconstructed(self):
        generic=profiles.standard()
        standard={k:generic[k] for k in 'AB'}
        inks={'A':[record(22)], 'B':[record(24)]}
        with patch.object(fit_mixed,'_transfer',return_value=(standard,{})), \
             patch.object(fit_latin,'fit',return_value=({'A':[record(34)]},{'samples':1})):
            _,_,report=fit_mixed.fit(inks,standard,'cpu')
        self.assertEqual((report['letter_samples'],report['latin_keys'],report['unusable']),(1,1,1))


if __name__=='__main__':
    unittest.main()

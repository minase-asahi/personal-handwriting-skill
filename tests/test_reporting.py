"""Regression tests for training evidence, supplement scope and text reports."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/personal-handwriting/scripts'
sys.path.insert(0, str(SCRIPTS))
import bootstrap
import generate_sdt as gen
import handwriting
import profiles
import release
import render
import sdt


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.std = profiles.standard()
        paths = sdt.decode([[32, 128, 480, 210]])
        self.bank = profiles.Bank({}, {'木':paths,'林':paths}, self.std)

    def test_personal_tracks_training_without_requiring_raw_ink(self):
        bank = replace(self.bank, trained=frozenset('木8a'))
        profiles.save(bank, self.root/'bank')
        loaded = profiles.read(self.root/'bank')
        self.assertFalse(loaded.direct)
        self.assertEqual(render.check(loaded,'木林8ab',personal=True)['missing'],'林b')
        self.assertEqual(render.check(loaded,'木林8ab',direct_only=True)['missing'],'木林8ab')
        self.assertEqual(render.check(loaded,'木林8ab')['missing'],'')
        raw = json.loads((self.root/'bank/manifest.json').read_bytes())
        raw['trained']='xx'
        (self.root/'bank/manifest.json').write_bytes(profiles.encode(raw))
        with self.assertRaises(ValueError):
            profiles.read(self.root/'bank')
        with self.assertRaises(ValueError):
            profiles.save(replace(bank,trained=frozenset(['SecretWord'])),self.root/'bad')

    def test_legacy_unknown_is_not_a_claim_of_missing_training(self):
        info = render.check(self.bank,'木a',personal=True)
        self.assertEqual(info['unknown_training'],'木a')
        self.assertEqual(info['missing'],'')

    def test_only_whole_word_does_not_confer_letter_coverage(self):
        words = {'Blue':self.std['B']}
        bank = profiles.Bank({},self.bank.generated,{},words=words,trained=frozenset('木'))
        info = render.check(bank, 'Blue zoo 1木')
        self.assertEqual(info['sources'],dict(word_model=1,letter_generic=1,generic=1,sdt=1))
        self.assertEqual(info['characters'],9)
        self.assertEqual(info['character_sources'],dict(word_model=4,generic=4,sdt=1))
        self.assertEqual(info['tokens'],4)
        self.assertEqual(info['sample_hits'],5)
        self.assertEqual(info['sample_rate'],round(5/9,6))
        self.assertEqual(render.check(bank,'Blue',personal=True)['missing'],'Blue')
        self.assertTrue(bank.marks(['zoo'])['zoo'][0].mask.getbbox())

    def test_extra_ink_is_opt_in_and_never_overrides_model(self):
        supplied = {'棨':self.std['A'],'襜':self.std['B'],'木':self.std['C'],'x':self.std['x']}
        bank = replace(self.bank,trained=frozenset('木8'))
        plus = profiles.supplement(bank, supplied, '棨襜')
        self.assertEqual(plus.direct.keys(),{'棨','襜'})
        self.assertFalse(bank.direct)
        self.assertEqual(plus.trained,bank.trained)
        self.assertFalse(render.check(plus,'棨襜木')['missing'])
        for bad in ('木','x','騑',' '):
            with self.assertRaises(ValueError):
                profiles.supplement(bank,supplied,bad)
        profiles.save(plus,self.root/'plus')
        out = release.bundle(self.root/'plus',self.root/'portable',allow_partial=True)
        self.assertEqual(profiles.read(out/'profile').trained,bank.trained)

    def test_build_restricts_supplement_to_requested_unrenderable_keys(self):
        bank = replace(self.bank,trained=frozenset('木8'))
        profiles.save(bank,self.root/'base')
        ink = self.root/'ink.json'
        ink.write_bytes(profiles.encode({'version':1,'glyphs':{'棨':self.std['1'],'木':self.std['2']}}))
        args = handwriting.parser().parse_args(['build','--extend',str(self.root/'base'),'--ink',str(ink),
                                                  '--supplement','棨','--out',str(self.root/'next')])
        self.assertNotIn('error',handwriting.execute(args))
        saved = profiles.read(self.root/'next')
        self.assertEqual(saved.direct.keys(),{'棨'})
        self.assertEqual(saved.trained,bank.trained)
        with self.assertRaises(ValueError):
            profiles.build(self.root/'unsafe',extend=self.root/'base',inks=[ink])

    def test_cross_page_repeat_is_bounded_and_counted(self):
        marks = [row[0] for row in self.std.values()]
        by_png = list({row['png']:row for row in marks}.values())
        old,new = {'A':by_png[:64]}, {'A':by_png[64:66]}
        self.assertEqual(len(profiles.merge(old,new)['A']),64)
        self.assertEqual(len(old['A']),64)
        self.assertIn(new['A'][0],profiles.merge(old,new)['A'])
        for i,d in enumerate((old,new)):
            (self.root/f'{i}.json').write_bytes(profiles.encode({'version':1,'glyphs':d}))
        info = profiles.build(self.root/'merged',inks=sorted(self.root.glob('*.json')))
        self.assertEqual(info['dropped_variants'],2)
        self.assertEqual(info['variants'],64)

    def test_accepted_preprocessing_and_order(self):
        keyed = sorted('木鸟月林',key=lambda c:sha256(('train300|'+c).encode()).digest())
        expected = {}
        for i,c in enumerate('木鸟月林'):
            frame=Image.new('L',(128,128),255)
            ImageDraw.Draw(frame).line((25+i*10,15,100,96),fill=24,width=8)
            frame.save(self.root/(c+'.png'))
            expected[c] = np.asarray(frame.resize((64,64),Image.Resampling.LANCZOS),dtype='float32')/255
            self.assertTrue(np.array_equal(gen.read_gray(self.root/(c+'.png')),expected[c]))
        actual = gen.references(self.root)
        target = np.stack([gen.hairline(expected[c]) for c in keyed])*.88+.12
        self.assertTrue(np.array_equal(actual,target))
        tiles = dict.fromkeys('鸟月木林',np.zeros((64,64),dtype=np.uint8))
        self.assertEqual(gen.targets(tiles,None),''.join(sorted(tiles)))

    def test_managed_training_has_opencv(self):
        self.assertIn('opencv-python-headless==4.13.0.92',bootstrap.TRAINING)
        self.assertIn('cv2',bootstrap.ACCELERATOR)

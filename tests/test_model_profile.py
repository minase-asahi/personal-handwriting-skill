"""Synthetic round-trip and rendering checks for optional model exports."""
from dataclasses import replace
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/personal-handwriting/scripts'
sys.path.insert(0, str(SCRIPTS))
import latin_layout
import pressure
import profiles
import render
import sdt
import typeset


class ModelProfile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / 'profile'
        generated = {'木':sdt.decode([[32, 128, 400, 400, 480, 210]])}
        self.sample = [[[80, 200, 16], [501, 700, 30], [883, 400, 12]]]
        self.words = {'Zoo':profiles.standard()['Z']}
        self.bank = profiles.Bank({}, generated, {}, {'木':self.sample}, self.words)

    def test_roundtrip(self):
        info = profiles.save(self.bank, self.out)
        self.assertEqual(info['pressure'], 1)
        self.assertEqual(info['model_words'], 1)
        self.assertEqual(info['word_variants'], 1)
        loaded = profiles.read(self.out)
        self.assertEqual(loaded, self.bank)
        self.assertEqual(set(loaded.payloads()), {'pressure.json.gz','words.json.gz','sdt.json.gz'})
        self.assertTrue(loaded.marks('木')['木'][0].mask.getbbox())
        self.assertNotEqual(loaded.marks('木')['木'][0].mask, sdt.ModelMark(loaded.generated['木']).mask)
        self.assertEqual(loaded.source('Zoo'), 'word_model')
        self.assertEqual(loaded.source('zoo'), 'letter_generic')
        self.assertEqual(loaded.marks(['Zoo'])['Zoo'][0], typeset.decode(self.words['Zoo'][0]))
        self.assertEqual(len(loaded.marks(['zoo'])['zoo']), 2)
        self.assertEqual(render.audit(loaded, "Zoo zoo 木")[0], ['Zoo',' ','zoo',' ','木'])
        self.assertEqual(render.check(loaded,'Zoo', personal=True)['missing'], 'Zo')
        self.assertEqual(loaded.direct, {})

    def test_pixel_and_layout(self):
        profiles.save(self.bank, self.out)
        text = "Zoo zest it's a zebra.\n木 2 λ"
        images = []
        for bank in (self.bank,profiles.read(self.out)):
            result = render.write(bank,text,self.root/f'out{len(images)}',style='note')
            with Image.open(result['files'][0]) as page:
                images.append(page.convert('RGB').tobytes())
        self.assertEqual(images[0], images[1])
        self.assertEqual(result['sources']['word_model'], 1)
        self.assertEqual(result['sources']['letter_generic'], 3)
        marks = self.bank.marks('az')
        self.assertNotEqual(latin_layout.compose('az',marks,0), latin_layout.compose('az',marks,1))
        for word in ('',None,'a','a2','z'*19,"ab'"):
            with self.assertRaises(ValueError):
                latin_layout.compose(word,marks)
        with self.assertRaises(ValueError):
            latin_layout.compose('zz',{})

    def test_old_bank(self):
        original = profiles.Bank({'Zoo':profiles.standard()['A']}, self.bank.generated, {})
        profiles.save(original,self.out)
        self.assertEqual(profiles.read(self.out),original)
        self.assertEqual(set(original.payloads()),{'ink.json','sdt.json.gz'})
        self.assertNotIn('pressure',original.summary())
        self.assertNotIn('model_words',original.summary())
        self.assertEqual(render.audit(original,"Zoo ax")[0], ['Zoo',' ','a','x'])
        self.assertEqual(replace(self.bank,direct=original.direct).source('Zoo'), 'direct')

    def test_word_modes(self):
        long_word = 'g' * 22
        known = replace(self.bank, words={long_word:profiles.standard()['G']})
        profiles.save(known, self.out)
        loaded = profiles.read(self.out)
        self.assertEqual(render.audit(loaded,long_word)[0], [long_word])
        self.assertEqual(loaded.source(long_word), 'word_model')
        self.assertEqual(len(render.audit(loaded,long_word.upper())[0]), len(long_word))
        letters = replace(self.bank, words={}, extra=profiles.standard())
        self.assertEqual(render.audit(letters, 'Quick')[0], ['Quick'])
        self.assertEqual(letters.source('Quick'), 'letter_model')
        self.assertEqual(render.audit(replace(letters,pressure={}), 'Quick')[0], list('Quick'))
        self.assertEqual(render.audit(replace(letters,extra={}), 'Quick')[0], list('Quick'))

    def test_mixed_variants_roundtrip(self):
        extra = profiles.standard() | {'A':profiles.standard()['A'][:1] * 64}
        profiles.save(replace(self.bank,extra=extra), self.out)
        self.assertEqual(len(profiles.read(self.out).extra['A']),64)

    def test_merge(self):
        profiles.save(self.bank,self.out)
        target = self.root/'merged'
        profiles.build(target,extend=self.out)
        self.assertEqual(profiles.read(target),self.bank)
        profiles.build(self.root/'v2', extend=self.out, trajectories=self.out/'sdt.json.gz')
        replaced = profiles.read(self.root/'v2')
        self.assertEqual(replaced.pressure,{})
        self.assertEqual(replaced.words,self.words)
        self.assertEqual(profiles.read(self.out),self.bank)

    def test_invalid_data(self):
        for value in (None, [], {'禾':self.sample}, {'木':[]}, {'木':[[]]}, {'木':[[[]]]},
                      {'木':[[[80,80,False]]]}, {'木':[[[5,8,15]]]}, {'木':[[[40,40,32]]*241]}):
            with self.assertRaises(ValueError):
                profiles.save(replace(self.bank,pressure=value),self.out)
        for words in ([],{'1':self.words['Zoo']},{'zz':[]},{'zz':[{'metrics':[]}]}):
            with self.assertRaises(ValueError):
                profiles.save(replace(self.bank,words=words),self.out)

    def test_compressed_input(self):
        profiles.save(self.bank,self.out)
        path = self.out/'pressure.json.gz'
        doc = self.out/'manifest.json'
        original = json.loads(doc.read_bytes())
        for blob in (b'invalid', gzip.compress(b'{'*1024),gzip.compress(b'[]')):
            path.write_bytes(blob)
            with self.assertRaises(ValueError):
                profiles.read(self.out)
            files = original['files'] | {path.name:profiles.digest(blob)}
            doc.write_bytes(profiles.encode(original | {'files':files}))
            with self.assertRaises(ValueError):
                profiles.read(self.out)
        with patch.object(profiles,'WORD_LIMIT',10):
            with self.assertRaises(ValueError):
                profiles.save(self.bank,self.root/'large')


if __name__=='__main__':
    unittest.main()

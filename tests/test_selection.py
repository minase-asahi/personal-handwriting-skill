"""Writer-independent regression checks with isolated temporary captures."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1]/'skills'/'personal-handwriting'/'scripts'
sys.path.insert(0, str(SCRIPTS))
import selection


class SelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.labels = {}
        self.pattern = {}
        self.han = ''.join(chr(n) for n in range(0x4e00,0xa000)
                           if chr(n).encode('gb2312',errors='ignore'))[:500]
        self.enterContext(patch.object(selection.typeset, 'load', side_effect=self.labels.__getitem__))
        self.enterContext(patch.object(selection.profiles, 'checked', side_effect=lambda x: x))
        self.enterContext(patch.object(selection.generate_sdt, 'read_sample', side_effect=self.read))

    def read(self, path):
        value = self.pattern[path]
        if value is None:
            raise ValueError('blank crop')
        return np.array([value],dtype=np.float32)

    def page(self, chars, extras=()):
        path = self.root/str(len(self.labels))
        (path/'samples').mkdir(parents=True)
        (path/'ink.json').touch()
        self.labels[path/'ink.json'] = set(chars).union(extras)
        for i, char in enumerate(chars):
            png = path/'samples'/f'{i+1:03}-{ord(char):04X}.png'
            png.touch()
            self.pattern[png] = ord(char)
        return path

    def test_three_splits_round_robin_and_immutable_views(self):
        pages = [self.page(self.han[start:start+200]) for start in (0,200)]
        obj = selection.select(pages)
        self.assertEqual(obj.inks,[p/'ink.json' for p in pages])
        groups = (obj.refs,obj.validation,obj.test)
        self.assertEqual(list(map(len,groups)),[300,24,40])
        self.assertEqual(len(set().union(*groups)),364)
        self.assertEqual(obj.counts['validation_han'],24)
        self.assertEqual(obj.counts['test_han'],40)
        self.assertEqual(sum(p.parent.parent==pages[0] for p in obj.refs.values()),150)
        expected = sorted(obj.refs,key=lambda c:hashlib.sha256(('train300|'+c).encode()).digest())
        self.assertEqual(list(obj.refs),expected)
        obj.refs.clear()
        obj.inks.pop()
        obj.counts.clear()
        self.assertEqual(obj,selection.select(pages))
        self.assertEqual(len(obj.refs),300)

    def test_small_and_sparse_extras(self):
        self.assertEqual(selection.holdout_sizes(0),(0,0))
        self.assertEqual(selection.holdout_sizes(1),(0,1))
        self.assertEqual(selection.holdout_sizes(2),(1,1))
        self.assertEqual(selection.holdout_sizes(8),(3,5))
        self.assertEqual(selection.holdout_sizes(64),(24,40))
        first = self.page(self.han[:150])
        second = self.page(self.han[150:308])
        obj = selection.select([first,second])
        self.assertEqual([len(obj.refs),len(obj.validation),len(obj.test)],[300,3,5])
        small = selection.select([first])
        self.assertEqual(len(small.refs),150)
        self.assertFalse(small.validation or small.test)

    def test_no_duplicate_heldout_pixels_or_keys(self):
        pages = [self.page(self.han[:152]),self.page(self.han[152:304])]
        for p,v in list(self.pattern.items()):
            if v in (ord(self.han[150]),ord(self.han[302])):
                self.pattern[p] = ord(self.han[0])
            if v == ord(self.han[303]):
                self.pattern[p] = ord(self.han[151])
        obj = selection.select(pages)
        self.assertEqual([len(obj.refs),len(obj.validation),len(obj.test)],[300,0,1])
        self.assertNotIn(ord(self.han[0]), {self.pattern[p] for p in obj.test.values()})

    def test_mixed_and_repeated_ink(self):
        page = self.page('水水火㐀山', ['A','3','+','word'])
        self.pattern[next(iter(self.pattern))] = None
        result = selection.select([page])
        self.assertEqual(set(result.refs),set('水火山'))
        self.assertTrue(result.refs['水'].name.startswith('002-'))
        self.assertEqual(result.counts,dict(han=4,digits=1,letters=1,words=1,symbols=1,
                         selected_han=3,reference_limit=300,validation_han=0,test_han=0))
        empty = selection.select([self.page('', ['A'])])
        self.assertEqual(empty.refs,{})
        self.assertEqual(empty.counts['letters'],1)

    def test_bad_filenames_and_records(self):
        for filename in ('bogus.png','001-110000.png','002-5C71.png'):
            folder = self.page('水')
            (folder/'samples'/filename).touch()
            with self.assertRaises(ValueError):
                selection.select([folder])

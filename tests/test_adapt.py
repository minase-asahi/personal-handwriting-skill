"""Synthetic model training contract and both distribution boundaries."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/personal-handwriting/scripts'
sys.path.insert(0, str(SCRIPTS))
import handwriting
import profiles
import publish
import release
import sdt


class Adaptation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.paths = {'禾': sdt.decode([[32, 128, 480, 210]])}
        self.pressure = {'禾': [[[80, 200, 16], [883, 400, 12]]]}
        glyphs = profiles.standard()
        self.ink = {k: glyphs[v] for k, v in [('禾', 'A'), ('4', '4'), ('E', 'E'), ('Elk', 'E')]}
        self.words = {'Elk': glyphs['E']}
        self.bank = profiles.Bank(self.ink, self.paths, {})
        self.refs = {'禾': self.base / 'test.png'}

    def test_cli(self):
        cmd = handwriting.parser()
        self.assertEqual(cmd.parse_args(['onboard']).mode, 'model')
        self.assertEqual(cmd.parse_args(['onboard', '--mode', 'ink']).mode, 'ink')

    def test_training(self):
        import adapt
        han, mixed = Mock(), Mock()
        han.fit.return_value = self.paths, self.pressure, {'train_count': 1}
        mixed.fit.return_value = profiles.standard(), self.words, {'words': 1}
        with patch.dict(sys.modules, fit_han=han, fit_mixed=mixed):
            bank, report = adapt.train(self.bank, self.refs, 'cpu')
            self.assertFalse(bank.direct)
            self.assertEqual(bank.words, self.words)
            self.assertEqual(report['han']['train_count'], 1)
            self.assertEqual(report['mixed']['words'], 1)
            self.assertEqual(report['missing_digits'], '012356789')
            self.assertNotIn('E', report['missing_letters'])
            self.assertIn('e', report['missing_letters'])
            han.fit.assert_called_once_with(self.refs, self.paths, 'cpu')
            mixed.fit.assert_called_once_with(self.ink, profiles.standard(), 'cpu')
            han.fit.return_value = self.paths, {}, {'train_count': 1}
            with self.assertRaises(ValueError):
                adapt.train(self.bank, self.refs, 'cpu')
            han.fit.return_value = self.paths, self.pressure, {'train_count': 0}
            with self.assertRaises(ValueError):
                adapt.train(self.bank, self.refs, 'cpu')

    def test_release_boundaries(self):
        bank = profiles.Bank(self.ink, self.paths, {}, self.pressure, self.words)
        profiles.save(bank, self.base/'input')
        out = self.base/'private'
        folder = release.bundle(self.base/'input', out, allow_partial=True)
        restored = profiles.read(folder/'profile')
        self.assertEqual(restored.pressure, self.pressure)
        self.assertEqual(restored.words.keys(), self.words.keys())
        snapshot = publish._snapshot(out)
        for name in ['pressure', 'words']:
            self.assertIn(publish.PREFIX + 'profile/' + name + '.json.gz', snapshot)
        path = self.base/'generic.zip'
        release.package(path)
        with ZipFile(path) as z:
            self.assertFalse(any('/profile/' in entry for entry in z.namelist()))
            for module in ('adapt', 'fit_han', 'stroke', 'pressure', 'fit_mixed', 'fit_latin', 'latin_layout'):
                self.assertIn('personal-handwriting/scripts/' + module + '.py', z.namelist())

"""Project-local launcher and renderer, using only generated test inputs."""
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

SKILL = Path(__file__).resolve().parents[1] / 'skills/personal-handwriting'
sys.path.insert(0, str(SKILL / 'scripts'))

import desktop
import profiles


class DesktopTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / '排版 & 测试'
        self.root.mkdir()
        self.runtime = self.root / '.runtime'
        self.runtime.mkdir()
        bank = profiles.Bank({'A': profiles.standard()['A']}, {}, {})
        profiles.save(bank, self.root / '个人字库')
        manifest = (self.root/'个人字库'/'manifest.json').read_bytes()
        marker = profiles.encode({'run':'001', 'digest':profiles.digest(manifest)})
        (self.runtime/'current.json').write_bytes(marker)
        (self.runtime/'project.json').write_text('{}')

    def test_refuse_unmanaged_or_replaced_profile(self):
        (self.root/'个人字库').rename(self.root/'first')
        other = profiles.Bank({'B':profiles.standard()['B']}, {}, {})
        profiles.save(other, self.root/'个人字库')
        with self.assertRaises(ValueError):
            desktop.request(self.root, 'T', 'B')
        (self.runtime/'project.json').unlink()
        with self.assertRaises(ValueError):
            desktop.request(self.root, 'T', 'B')
        self.assertFalse((self.root/'手写输出').exists())

    def test_standalone_profile_without_project_records(self):
        (self.runtime/'current.json').unlink()
        (self.runtime/'project.json').unlink()
        count, path = desktop.request(self.root, 'T', 'A')
        self.assertEqual(count, 1)
        self.assertTrue((path/'page-001.png').is_file())

    def test_safe_output_names(self):
        first = desktop.output_path(self.root, Path('课件 01.md'))
        self.assertEqual(first, self.root / '手写输出' / '课件 01')
        self.assertFalse(first.exists())
        first.mkdir()
        alt = desktop.output_path(self.root, Path('课件 01.md'))
        self.assertTrue(alt.name.startswith('课件 01'))
        self.assertFalse(alt.exists())
        for path in (None, Path('CON.txt'), Path('...txt'), Path('a:b?.txt')):
            out = desktop.output_path(self.root, path)
            self.assertEqual(out.parent, first.parent)
            self.assertNotIn(out.name, ('', '.', '..', 'CON'))
            self.assertNotRegex(out.name, r'[:?]')

    def test_invalid_output_container(self):
        occupied = self.root / '手写输出'
        occupied.write_text('keep')
        with self.assertRaises((ValueError, OSError)):
            desktop.output_path(self.root, None)
        self.assertEqual(occupied.read_text(), 'keep')

    def test_render_document_and_text(self):
        file = self.root / '原文 & 1.md'
        file.write_text('# ABC 123', encoding='utf8')
        for kind, value in [('T', 'A\r\nB'), ('F', str(file)), ('F', str(file))]:
            count, path = desktop.request(self.root, kind, value)
            self.assertEqual(count, 1)
            self.assertEqual(path.parent, self.root / '手写输出')
            with Image.open(path / 'page-001.png') as im:
                self.assertEqual(im.format, 'PNG')
                im.verify()
        self.assertEqual(len(list((self.root / '手写输出').iterdir())), 3)
        self.assertEqual(file.read_text('utf8'), '# ABC 123')

    def test_missing_char_and_bad_requests(self):
        for kind, value in [('T', '棨'), ('T', ' \n '), ('T', 'a' * 12001),
                            ('F', '../a.txt'), ('F', '//server/file.txt'), ('?', 'A')]:
            with self.assertRaises(ValueError):
                desktop.request(self.root, kind, value)
        self.assertFalse(list(self.root.rglob('*.png')))

    def test_no_compiler(self):
        with patch.object(desktop, '_compiler', return_value=None):
            info = desktop.install(self.root)
        self.assertFalse(info['available'])
        self.assertIn('reason', info)
        self.assertFalse((self.root/'手写.exe').exists())

    def serve(self, payload):
        with io.TextIOWrapper(io.BytesIO(payload), encoding='utf8') as incoming, \
                io.TextIOWrapper(io.BytesIO(), encoding='utf8') as outgoing, \
                patch.object(desktop, 'HERE', self.runtime/'scripts'), \
                patch.object(sys, 'stdin', incoming), patch.object(sys, 'stdout', outgoing):
            status = desktop.main()
            return status, outgoing.buffer.getvalue().decode('utf8')

    def test_read_write_protocol(self):
        self.assertEqual(self.serve(b'S'), (0, 'OK\t0\t' + self.root.name))
        legacy = self.serve(b'TA 1')[1].split('\t')
        self.assertEqual(len(legacy), 3)
        self.assertEqual(legacy[:2], ['OK', '1'])
        self.assertEqual(self.serve(b'')[0], 2)
        self.assertIn('缺字', self.serve('T龍'.encode())[1])
        with patch.object(profiles, 'read', side_effect=OSError('private path')):
            status, data = self.serve(b'S')
        self.assertEqual(status, 2)
        self.assertNotIn('private path', data)

    def test_window_notifies_generic_characters_without_interrupting_render(self):
        document = self.root / 'sample.txt'
        document.write_text('ABC 123', encoding='utf8')
        for payload, notice in (
            (b't123', '全部 3 个字符使用通用字形'),
            (b'tBC 123', '全部 5 个字符使用通用字形'),
            (b'tA!', '2 个字符中有 1 个使用通用字形'),
            (b'f' + str(document).encode(), '6 个字符中有 5 个使用通用字形'),
            (b'tA', ''),
        ):
            with self.subTest(payload=payload):
                status, reply = self.serve(payload)
                self.assertEqual(status, 0, reply)
                ok, count, leaf, message = reply.split('\t')
                self.assertEqual((ok, count), ('OK', '1'))
                self.assertTrue((self.root/'手写输出'/leaf/'page-001.png').is_file())
                if notice:
                    self.assertIn(notice, message)
                    self.assertIn('Agent', message)
                else:
                    self.assertEqual(message, '')

    def test_existing_desktop_metadata_must_be_consistent(self):
        exe = self.root/'手写.exe'
        python = self.runtime/'python.txt'
        record = self.runtime/'desktop.json'
        for invalid in ('{}', '[]'):
            record.write_text(invalid)
            with self.assertRaises(ValueError):
                desktop._previous(exe, python, record)
            exe.write_bytes(b'existing')
            python.write_text('keep')
            with self.assertRaises(ValueError):
                desktop._previous(exe, python, record)

    def test_never_replaces_unmanaged_file(self):
        exe = self.root / '手写.exe'
        exe.write_bytes(b'existing')
        self.assertFalse(desktop.install(self.root)['available'])
        self.assertEqual(exe.read_bytes(), b'existing')

    def test_worker_returns_missing_char_without_opening_a_window(self):
        for sub in ('scripts', 'assets'):
            shutil.copytree(SKILL / sub, self.runtime / sub)
        worker = self.runtime / 'scripts/desktop.py'
        for payload in (b'', b'A' * 65537, 'T棨'.encode()):
            proc = subprocess.run([sys.executable, '-I', '-B', worker], input=payload,
                                  capture_output=True, cwd=self.root.parent, timeout=30)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertTrue(proc.stdout.startswith(b'ERROR\t'))
        self.assertIn('缺字', proc.stdout.decode())

    @unittest.skipUnless(os.name == 'nt', 'Windows .NET Framework')
    def test_winforms_worker_document_unicode_and_tampered_config(self):
        if desktop._compiler() is None:
            self.skipTest('No local C# compiler')
        for sub in ('scripts', 'assets'):
            shutil.copytree(SKILL / sub, self.runtime / sub)
        exe = self.root / '手写.exe'
        self.assertTrue(desktop.install(self.root)['available'])
        file = self.root / '混合 & 01.txt'
        file.write_text('ABC 123', encoding='utf8')
        result = subprocess.run([exe, '--render-document', file], cwd=self.root.parent,
                                capture_output=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / '手写输出' / file.stem / 'page-001.png').is_file())
        (self.runtime / 'python.txt').write_bytes(b'bad')
        result = subprocess.run([exe, '--self-test'], cwd=self.root.parent,
                                capture_output=True, timeout=25)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(desktop.install(self.root)['available'])
        self.assertEqual((self.runtime / 'python.txt').read_bytes(), b'bad')

    @unittest.skipUnless(os.name == 'nt', 'Windows .NET Framework')
    def test_winforms_launcher_real_worker_no_window(self):
        if desktop._compiler() is None:
            self.skipTest('No local C# compiler')
        for sub in ('scripts', 'assets'):
            shutil.copytree(SKILL / sub, self.runtime / sub)
        exe = self.root / '手写.exe'
        info = desktop.install(self.root)
        self.assertTrue(info['available'], info)
        self.assertEqual(info['path'], str(exe))
        self.assertTrue(desktop.install(self.root)['available'])
        for action in ('--self-test', '--render-stdin'):
            proc = subprocess.run([exe, action], input=b'A 123', capture_output=True,
                                  timeout=40, cwd=self.root.parent)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(list((self.root / '手写输出').rglob('page-001.png'))), 1)
        exe.write_bytes(b'changed')
        self.assertFalse(desktop.install(self.root)['available'])
        self.assertEqual(exe.read_bytes(), b'changed')


if __name__ == '__main__':
    unittest.main()

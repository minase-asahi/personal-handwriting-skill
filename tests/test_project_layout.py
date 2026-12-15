"""Integration checks for the user-facing local project. Synthetic samples only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

SKILL = Path(__file__).resolve().parents[1] / 'skills/personal-handwriting'
sys.path.insert(0, str(SKILL / 'scripts'))
import handwriting
import profiles
import publish
import release
import render
import project_layout as layout


class LayoutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / '字库 project'
        self.runtime = self.root / '.runtime'
        self.runtime.mkdir(parents=True)
        (self.runtime / 'project.json').write_text('{"version":1,"pages":[]}')
        self.live = self.root / '个人字库'
        self.archive = self.root / '历史版本'
        self.enterContext(patch.dict(os.environ, {'HANDWRITING_PROFILE':''}))
        self.installer = self.enterContext(patch('desktop.install', return_value={'available':False, 'reason':'测试环境'}))

    def version(self, num='001', char='A'):
        run = self.runtime / 'runs' / num
        marks = profiles.standard()[char]
        profiles.save(profiles.Bank({char:marks}, {}, {}), run / 'profile')
        return run

    def test_install_and_archive_only_the_previous_version(self):
        info = layout.finish(self.root, self.version())
        self.assertTrue(info['promoted'])
        self.assertFalse(info['desktop']['available'])
        self.assertEqual(list(self.archive.iterdir()), [])
        self.assertIn('原始样本', (self.root / '使用说明.md').read_text(encoding='utf8'))
        self.assertTrue((self.runtime/'assets/base.json.gz').is_file())
        old = self.live / 'manifest.json'
        before = old.read_bytes()
        second = layout.finish(self.root, self.version('002', 'B'))
        self.assertNotEqual(before, old.read_bytes())
        self.assertEqual((self.archive / '001' / 'manifest.json').read_bytes(), before)
        self.assertEqual(Path(second['current_profile']), self.live)
        self.assertTrue((self.runtime/'runs/001/profile/manifest.json').is_file())
        self.assertEqual(layout.current(self.root), self.live)
        with patch('pathlib.Path.cwd', return_value=self.root):
            self.assertEqual(handwriting.current(None), self.live)
            self.assertEqual(handwriting.current(self.archive/'001'), self.archive/'001')

    def test_user_files_are_never_replaced(self):
        (self.root/'使用说明.md').write_bytes(b'notes')
        self.live.mkdir()
        (self.live/'my-data').write_bytes(b'private')
        with self.assertRaises((FileExistsError,ValueError)):
            layout.finish(self.root, self.version())
        self.assertEqual((self.live/'my-data').read_bytes(), b'private')
        self.assertEqual((self.root/'使用说明.md').read_bytes(), b'notes')

    def test_launcher_conflict_has_actionable_fallback(self):
        (self.root/'手写.exe').write_bytes(b'user file')
        result = layout.finish(self.root, self.version())
        self.assertFalse(result['desktop']['available'])
        guide = (self.root/'使用说明.md').read_text(encoding='utf8')
        self.assertIn('请勿运行', guide)
        self.assertIn('bootstrap.py',guide)
        self.assertEqual((self.root/'手写.exe').read_bytes(), b'user file')

    def test_preflight_allows_updated_docs_but_blocks_mismatched_code(self):
        layout.finish(self.root, self.version())
        (self.runtime/'SKILL.md').write_bytes(b'earlier edition')
        layout.preflight(self.root)
        target = self.runtime/'scripts/render.py'
        target.write_bytes(b'changed by user')
        with self.assertRaisesRegex(ValueError, 'render.py'):
            layout.preflight(self.root)
        self.assertEqual(target.read_bytes(),b'changed by user')

    def test_unknown_runtime_module_is_not_loaded(self):
        layout.finish(self.root, self.version())
        (self.runtime/'scripts/other.py').write_bytes(b'user')
        with self.assertRaisesRegex(ValueError,'other.py'):
            layout.preflight(self.root)

    def test_rebuild_refuses_checkout_in_output_or_history(self):
        layout.finish(self.root, self.version())
        second = self.version('002', 'B')
        for folder in (self.archive, self.root / '手写输出'):
            marker = folder / '.git'
            for directory in (False, True):
                with self.subTest(folder=folder.name, directory=directory):
                    if directory:
                        marker.mkdir()
                    else:
                        marker.write_text('gitdir: elsewhere')
                    try:
                        with self.assertRaisesRegex(ValueError, 'Git'):
                            layout.preflight(self.root)
                        with self.assertRaisesRegex(ValueError, 'Git'):
                            layout.finish(self.root, second)
                        self.assertFalse((self.archive / '001').exists())
                        self.assertEqual(set(profiles.read(self.live).direct), {'A'})
                    finally:
                        if directory:
                            marker.rmdir()
                        else:
                            marker.unlink()

    def test_output_checkout_added_after_install_blocks_desktop_and_cli(self):
        import desktop
        layout.finish(self.root, self.version())
        folder = self.root / '手写输出'
        marker = folder / '.git'
        marker.write_text('gitdir: elsewhere')
        with self.assertRaisesRegex(ValueError, 'Git'):
            desktop.request(self.root, 'T', 'A')
        marker.unlink()
        marker.mkdir()
        doc = self.root / 'input.txt'
        doc.write_text('A')
        with patch('pathlib.Path.cwd', return_value=self.root):
            args = handwriting.parser().parse_args(['render', '--input', str(doc)])
            self.assertIn('Git', handwriting.execute(args).get('error', ''))
        self.assertEqual(list(folder.iterdir()), [marker])

    def test_reject_partial_promotion_over_complete(self):
        layout.finish(self.root, self.version())
        run = self.version('002','B')
        original = profiles.Bank.summary
        def sample_summary(bank):
            return dict(original(bank), complete='A' in bank.direct)
        first = profiles.read(self.live)
        candidate = profiles.read(run/'profile')
        old_digest = profiles.digest((self.live/'manifest.json').read_bytes())
        with patch.object(profiles.Bank, 'summary', sample_summary), patch.object(
                layout, '_bank', side_effect=[(candidate,'abc'),(first,old_digest)]):
            result = layout._promote(self.root,run,layout._state(self.root))
        self.assertFalse(result['promoted'])
        self.assertEqual(set(profiles.read(self.live).direct), {'A'})

    def test_active_profile_tampering_cannot_fall_back_or_archive(self):
        layout.finish(self.root, self.version())
        self.assertIsNone(layout.current(self.root.parent))
        (self.live/'manifest.json').write_text('{}')
        with self.assertRaises(ValueError):
            layout.current(self.root)
        with self.assertRaises(ValueError):
            layout.finish(self.root, self.version('002'))
        self.assertFalse(list(self.archive.iterdir()))

    def test_reject_extra_data_and_occupied_history(self):
        layout.finish(self.root, self.version())
        run = self.version('002', 'B')
        (self.live/'notes.txt').write_bytes(b'keep')
        with self.assertRaises(ValueError):
            layout.finish(self.root, run)
        (self.live/'notes.txt').unlink()
        (self.archive/'001').mkdir()
        with self.assertRaises((ValueError, FileExistsError)):
            layout.finish(self.root, run)
        self.assertEqual(set(profiles.read(self.live).direct), {'A'})

    def test_failed_activation_restores_previous_bank(self):
        layout.finish(self.root, self.version())
        run = self.version('002','B')
        original = Path.rename
        def fail_once(path, dest):
            if dest == self.live and path.parent != self.archive:
                raise OSError('simulated full disk')
            return original(path, dest)
        with patch.object(Path, 'rename', fail_once), self.assertRaises(OSError):
            layout.finish(self.root, run)
        self.assertEqual(set(profiles.read(layout.current(self.root)).direct), {'A'})
        self.assertFalse(list(self.archive.iterdir()))

    def test_public_files_match_private_deploy_allowlist(self):
        public = dict(release.public_files())
        self.assertTrue({'scripts/desktop.cs','scripts/desktop.py','scripts/project_layout.py',
                         'scripts/sample_archive.py'} <= public.keys())
        self.assertTrue(all(publish.ALLOWED.fullmatch(k) for k in public))
        self.assertFalse(publish.ALLOWED.fullmatch('scripts/untrusted.cs'))
        self.assertFalse(any(k.endswith('.exe') for k in public))

    def test_normalize_pasted_text(self):
        self.assertEqual(render.normalize_text('A\r\nA\tB'), 'A\nA    B')
        with self.assertRaises(ValueError):
            render.normalize_text('a\x00')

    def test_project_cli_with_archived_photo_render_and_repeat(self):
        project = self.root.parent / '新建文档'
        samples = project / '原始样本'
        samples.mkdir(parents=True)
        photo = samples / '字母.png'
        image = Image.new('L', (80,80), 255)
        ImageDraw.Draw(image).line([(20,65),(40,15),(60,65)],fill=0,width=5)
        image.save(photo)
        def call(*args):
            result = handwriting.execute(handwriting.parser().parse_args(list(args)))
            self.assertNotIn('error', result, result)
            return result
        cmd = ('workspace','--root',str(project))
        item = call(*cmd)['pages'][0]
        self.assertEqual(Path(item['photo']), photo)
        Path(item['spec']).write_text('{"boxes":[{"char":"A","box":[0,0,80,80]}]}')
        call(*cmd,'--capture','1')
        call(*cmd,'--approve','1')
        result = call('onboard','--project',str(project))
        self.assertEqual(result['mode'], 'partial')
        script = project / '.runtime/scripts/handwriting.py'
        self.assertTrue(script.is_file())
        (project / '测试.txt').write_text('AAA', encoding='utf8')
        def launch():
            proc = subprocess.run([sys.executable, '-B', str(script), 'render', '--input','测试.txt'],
                                  cwd=project, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode,0, proc.stderr + proc.stdout)
            return Path(json.loads(proc.stdout)['files'][0])
        first, second = launch(), launch()
        self.assertNotEqual(first, second)
        for path in (first, second):
            self.assertEqual(path.parent.parent, project/'手写输出')
            with Image.open(path) as png:
                png.verify()

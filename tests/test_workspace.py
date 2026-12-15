"""Managed first-run projects use only synthetic photos and an isolated directory."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'personal-handwriting' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import bootstrap
import handwriting
import onboard
import release
import workspace


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'project'
        self.root.mkdir()
        self.local = self.root / '.runtime'
        self.samples = self.root / '原始样本'
        self.photo('a.PNG')
        self.photo('b.jpg')
        self.request = ['onboard', '--project', str(self.root)]

    def photo(self, name):
        im = Image.new('L', (80, 80), 255)
        ImageDraw.Draw(im).line([(15, 20), (40, 65), (65, 20)], fill=0, width=5)
        im.save(self.root / name)

    def command(self, *flags):
        args = handwriting.parser().parse_args(['workspace', '--root', str(self.root), *flags])
        return handwriting.execute(args)

    def capture(self, page='1', char='山'):
        info = self.command()
        spec = Path(info['pages'][int(page) - 1]['spec'])
        self.assertEqual(spec, self.local / 'specs' / f'{int(page):03}.json')
        spec.write_text(json.dumps({'boxes': [{'char': char, 'box': [0, 0, 80, 80]}]}))
        return self.command('--capture', page)['pages'][int(page) - 1]

    def test_inventory_is_top_level_stable_and_not_part_of_release(self):
        (self.root / 'nested').mkdir()
        self.photo('nested/ignore.png')
        (self.root / '手写输出').mkdir()
        self.photo('手写输出/page-001.png')
        pages = self.command()['pages']
        self.assertEqual([p['name'] for p in pages], ['a.PNG', 'b.jpg'])
        for p in pages:
            archived = self.samples / p['name']
            self.assertEqual(Path(p['photo']), archived)
            self.assertEqual(archived.read_bytes(), (self.root / p['name']).read_bytes())
        self.assertTrue((self.local / 'model').is_dir())
        self.assertFalse((self.root / 'local').exists())
        self.assertEqual(self.command()['pages'], pages)
        self.photo('0.webp')
        updated = self.command()['pages']
        self.assertEqual(updated[:2], pages)
        self.assertEqual(updated[2]['status'], 'pending')
        self.assertTrue((self.local / 'project.json').is_file())
        public = dict(release.public_files())
        self.assertIn('scripts/workspace.py', public)
        self.assertFalse(any('project.json' in n or 'specs/' in n for n in public))

    def test_archive_is_authoritative_even_if_root_files_are_taken_away(self):
        info = self.command()
        for page in info['pages']:
            (self.root / page['name']).unlink()
        (self.samples / 'nested').mkdir()
        self.photo('原始样本/nested/ignore.png')
        self.assertEqual(self.command(), info)
        self.capture()
        self.command('--approve', '1')
        self.command('--skip', '2', '--reason', 'unclear')
        args = workspace.prepare(handwriting.parser().parse_args(self.request))
        self.assertEqual(args.project, self.root)
        self.assertEqual(args.runtime, self.local)
        self.assertEqual(args.out, self.local / 'runs' / '001')
        self.assertTrue(self.command()['ready'])
        self.photo('原始样本/补写.png')
        self.assertFalse(self.command()['ready'])

    def test_direct_sample_input_and_explicit_move(self):
        self.samples.mkdir()
        self.photo('原始样本/笔迹.png')
        self.command()
        self.capture()
        self.command('--approve', '1')
        self.photo('追加.png')
        info = self.command('--move-originals')
        self.assertEqual(info['pages'][0]['status'], 'approved')
        self.assertEqual(len(info['pages']), 4)
        for page in info['pages']:
            self.assertFalse((self.root / page['name']).exists())
            self.assertTrue(Path(page['photo']).is_file())
        self.assertEqual(self.command('--move-originals'), info)

    def test_legacy_projects_keep_their_original_runtime(self):
        self.local = self.root / 'local' / 'handwriting'
        self.local.mkdir(parents=True)
        (self.local / 'project.json').write_text('{"version":1,"pages":[]}')
        self.capture()
        self.command('--approve', '1')
        self.command('--skip', '2', '--reason', 'unsupported')
        prepared = workspace.prepare(handwriting.parser().parse_args(self.request))
        self.assertEqual(prepared.out, self.local / 'runs' / '001')
        self.assertEqual(prepared.runtime, self.local / 'runtime')
        self.assertFalse((self.root / '.runtime').exists())
        # Pre-upgrade projects may have no archive, only their original top-level files.
        self.samples.rename(self.root / 'aside')
        top = (self.root / 'b.jpg').stat()
        file = self.local / 'project.json'
        data = json.loads(file.read_bytes())
        data['pages'][1]['stamp'] = [top.st_size, top.st_mtime_ns]
        file.write_text(json.dumps(data))
        self.assertEqual(workspace.prepare(handwriting.parser().parse_args(self.request)).out,
                         prepared.out)
        self.assertFalse(self.samples.exists())
        self.assertTrue(self.command()['ready'])
        (self.root / '.runtime').mkdir()
        (self.root / '.runtime' / 'project.json').write_text('{"version":1,"pages":[]}')
        self.assertIn('error', self.command())

    def test_archive_is_not_a_new_repository_and_empty_input_has_no_side_effects(self):
        (self.root / 'a.PNG').unlink()
        (self.root / 'b.jpg').unlink()
        self.assertIn('error', self.command())
        self.assertFalse(self.local.exists())
        self.assertFalse(self.samples.exists())
        (self.samples / '.git').mkdir(parents=True)
        self.photo('x.jpg')
        self.assertIn('error', self.command('--move-originals'))
        self.assertTrue((self.root / 'x.jpg').is_file())
        self.assertFalse((self.samples / 'x.jpg').exists())

    def test_move_only_after_all_copies_and_project_index_are_verified(self):
        self.assertIn('error', self.command('--move-originals', '--capture', '1'))
        self.assertFalse(self.samples.exists())
        with patch('sample_archive.shutil.copyfileobj', side_effect=OSError('copy failed')):
            self.assertIn('error', self.command('--move-originals'))
        self.assertFalse((self.samples / 'a.PNG').exists())
        self.assertTrue((self.root / 'a.PNG').exists())
        self.command()
        self.photo('c.png')
        with patch.object(workspace, '_save', side_effect=OSError('project is locked')):
            self.assertIn('error', self.command('--move-originals'))
        for name in ('a.PNG', 'b.jpg', 'c.png'):
            self.assertEqual((self.samples / name).read_bytes(), (self.root / name).read_bytes())
        self.assertEqual(len(self.command('--move-originals')['pages']), 3)

    def test_hardlinked_photos_and_foreign_archive_rejected(self):
        self.samples.mkdir()
        self.photo('原始样本/笔迹.png')
        cross = self.root.parent / 'external.png'
        try:
            os.link(self.samples / '笔迹.png', cross)
        except OSError:
            self.skipTest('Filesystem does not support hard links')
        self.assertIn('error', self.command())
        self.assertTrue(cross.is_file())
        self.assertTrue((self.root / 'a.PNG').exists())

    def test_all_pages_accounted_for_before_environment_or_model(self):
        self.assertIn('error', self.command('--approve', '1'))
        self.assertIn('error', self.command('--skip', '2'))
        self.assertIn('error', self.command('--capture', '0'))
        first = self.capture()
        self.assertEqual(first['status'], 'review')
        self.assertTrue(Path(first['review']).is_file())
        with patch.object(bootstrap, 'environment') as install:
            with self.assertRaises(ValueError):
                bootstrap.main(self.request)
            install.assert_not_called()
        self.assertFalse(self.command('--approve', '1')['ready'])
        args = handwriting.parser().parse_args(self.request)
        self.assertIn('error', handwriting.execute(args))
        result = self.command('--skip', '2', '--reason', 'unclear')
        self.assertTrue(result['ready'])
        self.assertEqual(result['pages'][1]['reason'], 'unclear')
        # One usable Han character is enough to proceed to the model stage.
        with patch.object(onboard.resources, 'fetch', side_effect=ValueError('model stage')) as fetch:
            short = handwriting.execute(args)
        fetch.assert_called_once()
        self.assertIn('model stage',short['error'])
        self.assertIn('error', self.command('--skip', '4', '--reason', 'unclear'))

    def test_new_capture_invalidates_approval_and_keeps_previous_review(self):
        old = Path(self.capture()['review'])
        self.command('--approve', '1')
        self.command('--skip', '2', '--reason', 'unrelated')
        new = self.capture(char='水')
        self.assertNotEqual(old, Path(new['review']))
        self.assertTrue(old.is_file())
        self.assertFalse(self.command()['ready'])
        Path(new['review']).write_bytes(b'changed')
        self.assertIn('error', self.command('--approve', '1'))

    def test_changed_ink_or_new_photo_blocks_build(self):
        review = Path(self.capture()['review'])
        self.command('--approve', '1')
        self.command('--skip', '2', '--reason', 'unclear')
        self.photo('new.png')
        args = handwriting.parser().parse_args(self.request)
        self.assertIn('error', handwriting.execute(args))
        self.command('--skip', '3', '--reason', 'unclear')
        (review.parent / 'ink.json').write_text('{}')
        self.assertIn('error', handwriting.execute(args))
        self.assertFalse((self.local / 'runs' / '001').exists())

    def test_photo_change_requires_new_review(self):
        self.capture()
        self.command('--approve', '1')
        (self.root / 'a.PNG').unlink()
        (self.samples / 'a.PNG').write_bytes(b'changed')
        self.assertEqual(self.command()['pages'][0]['status'], 'pending')
        self.assertIn('error', self.command('--approve', '1'))

    def test_conflicting_root_photo_prevents_move_and_old_approval_reuse(self):
        self.capture()
        self.command('--approve', '1')
        self.command('--skip', '2', '--reason', 'unclear')
        original = (self.root / 'a.PNG').read_bytes()
        (self.root / 'a.PNG').write_bytes(b'changed')
        self.assertIn('error', self.command('--move-originals'))
        self.assertIn('error', self.command('--approve', '1'))
        with self.assertRaises(ValueError):
            workspace.prepare(handwriting.parser().parse_args(self.request))
        self.assertEqual((self.samples / 'a.PNG').read_bytes(), original)
        self.assertEqual((self.root / 'a.PNG').read_bytes(), b'changed')
        self.assertTrue((self.root / 'b.jpg').is_file())

    def test_reject_foreign_directory_and_invalid_state(self):
        self.local.mkdir(parents=True)
        original = self.local / 'project.json'
        original.write_text('{"pages":[{"name":"../outside.png"}]}')
        self.assertIn('error', self.command())
        self.assertIn('../outside', original.read_text())

    def test_reject_symlinked_workspace(self):
        outside = self.root / 'other'
        outside.mkdir()
        try:
            (self.root / 'local').symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest('Cannot create directory links on this system')
        self.assertIn('error', self.command())
        self.assertEqual(list(outside.iterdir()), [])

    def test_managed_mode_rejects_output_overrides(self):
        for flag in ('--out', '--runtime', '--capture'):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                bootstrap.main([*self.request, flag, str(self.root)])

    def test_editing_spec_requires_recapture_even_if_next_capture_fails(self):
        page = self.capture()
        self.command('--approve', '1')
        self.command('--skip', '2', '--reason', 'unclear')
        Path(page['spec']).write_text('{}')
        self.assertIn('error', self.command('--capture', '1'))
        self.assertFalse(self.command()['ready'])
        self.assertIn('error', handwriting.execute(handwriting.parser().parse_args(self.request)))

    def test_managed_subfolders_cannot_be_git_worktrees(self):
        for name in ('历史版本', '手写输出', '.runtime', '.runtime/runs'):
            with self.subTest(name=name):
                marker = self.root / name / '.git'
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text('gitdir: elsewhere')
                try:
                    self.assertIn('Git', self.command('--move-originals').get('error', ''))
                    self.assertTrue((self.root / 'a.PNG').is_file())
                    self.assertFalse(self.samples.exists())
                finally:
                    marker.unlink()

    def test_capture_refuses_nested_page_checkout(self):
        self.capture()
        parent = self.local / 'captures' / '001'
        (parent / '.git').mkdir()
        self.assertIn('Git', self.command('--capture', '1').get('error', ''))
        self.assertFalse((parent / 'v002').exists())

    def test_legacy_project_still_checks_project_root(self):
        old = self.root / 'local' / 'handwriting'
        old.mkdir(parents=True)
        (old / 'project.json').write_text('{"version":1,"pages":[]}')
        (self.root / '.git').mkdir()
        self.assertIn('Git', self.command().get('error', ''))
        self.assertFalse(self.samples.exists())

    def test_project_does_not_write_inside_repository(self):
        (self.root / '.git').mkdir()
        self.assertIn('error', self.command())
        self.assertFalse(self.local.exists())

    def test_reject_ancestor_git_checkout_but_allow_nested_source_checkout(self):
        # A linked worktree uses a file, a normal checkout uses a directory.
        marker = self.root.parent / '.git'
        marker.write_text('gitdir: elsewhere')
        self.assertIn('error', self.command('--move-originals'))
        marker.unlink()
        marker.mkdir()
        (marker / 'HEAD').write_text('ref: refs/heads/main')
        self.assertIn('error', self.command())
        self.assertFalse(self.local.exists())
        self.assertFalse(self.samples.exists())
        self.assertTrue((self.root / 'a.PNG').is_file())
        # Codex can leave an empty .git placeholder on a workspace ancestor.
        (marker / 'HEAD').unlink()
        (self.root / 'public' / '.git').mkdir(parents=True)
        self.assertEqual(len(self.command()['pages']), 2)

    def test_no_photos_and_missing_registered_photo(self):
        (self.root / 'b.jpg').unlink()
        self.command()
        (self.root / 'a.PNG').rename(self.root / 'new.png')
        (self.samples / 'a.PNG').unlink()
        self.assertIn('error', self.command())
        (self.root / 'new.png').unlink()
        self.assertIn('error', self.command())

    def test_skipped_pages_cannot_form_a_profile(self):
        self.command('--skip', '1', '--reason', 'unclear')
        self.assertFalse(self.command('--skip', '2', '--reason', 'duplicate')['ready'])
        self.assertIn('error', handwriting.execute(handwriting.parser().parse_args(self.request)))
        self.photo('replacement.png')
        self.assertEqual(len(self.command()['pages']), 3)

    def test_no_path_can_be_injected_by_editing_inventory(self):
        self.command()
        file = self.local / 'project.json'
        doc = json.loads(file.read_bytes())
        doc['pages'][0]['name'] = '../outside.png'
        file.write_text(json.dumps(doc))
        self.assertIn('error', self.command('--capture', '1'))

    def test_reparse_point_is_rejected_without_link_privileges(self):
        import stat
        from types import SimpleNamespace
        import workspace
        meta = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, 'lstat', return_value=meta), self.assertRaises(ValueError):
            workspace._ordinary(self.root, True)

    def test_round_robin_reaches_late_pages_and_preserves_direct_ink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folders = []
            han = ''.join(chr(i) for i in range(0x4e00,0xa000)
                          if chr(i).encode('gb2312',errors='ignore') and chr(i) not in '山川')
            for index, chars in enumerate((han[:170],han[170:340], '山川')):
                folder = root / str(index)
                folders.append(folder)
                (folder / 'samples').mkdir(parents=True)
                (folder / 'ink.json').write_text('{}')
                for j, c in enumerate(chars):
                    (folder / 'samples' / f'{j:03}-{ord(c):04X}.png').touch()
            with patch.object(onboard.typeset, 'load', return_value={}), \
                 patch.object(onboard.profiles, 'checked', return_value={chr(i) for i in range(0x4e00,0xa000)}), \
                 patch.object(onboard.generate_sdt, 'read_sample'):
                inks, refs = onboard.samples(folders, balanced=True)
                plain = onboard.samples(folders)[1]
            self.assertEqual(plain, refs)
            self.assertEqual(len(inks), 3)
            self.assertEqual(len(refs), 300)
            self.assertTrue({'山','川'} <= refs.keys())

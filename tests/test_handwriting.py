"""Offline integration checks. All images use simple geometric test marks."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'skills/personal-handwriting'
CLI = SKILL / 'scripts/handwriting.py'
sys.path.insert(0, str(CLI.parent))
import capture
import handwriting
import project_layout
import profiles
import publish
import release
import render
import sdt


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def cli(self, *args, status=0, isolated=False, configured=None):
        options = ['-S'] if isolated else []
        env = dict(os.environ, HANDWRITING_PROFILE=str(configured or self.tmp / 'absent'))
        env.pop('PYTHONPATH', None)
        result = subprocess.run([sys.executable, '-B', *options, CLI, *args], cwd=self.tmp,
                                env=env, capture_output=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, status, result.stderr + result.stdout)
        self.assertNotIn('Traceback', result.stderr)
        return json.loads(result.stdout)


class CliTests(Workspace):
    def test_doctor_without_pillow(self):
        info = self.cli('doctor', '--runtime', '.', status=2, isolated=True)
        self.assertFalse(info['packages']['PIL'])
        self.assertIn('Pillow', info['error'])
        self.assertTrue(Path(info['requirements']).is_file())
        self.assertFalse(info['checkpoint_present'])

    def test_doctor_without_profile(self):
        info = self.cli('doctor', '--profile', 'absent')
        self.assertIsNone(info['profile'])
        self.assertEqual(info['generic'], 310)

    def test_photo_to_verified_render(self):
        photo = self.tmp / 'marks.png'
        image = Image.new('L', (200, 100), 255)
        pen = ImageDraw.Draw(image)
        pen.rectangle((20, 20, 80, 80), outline=0, width=6)
        pen.line((120, 50, 180, 50), fill=0, width=6)
        image.save(photo)
        spec = self.tmp / 'spec.json'
        spec.write_text('{"rows":["口一"]}', encoding='utf-8')
        info = self.cli('capture', '--photo', photo, '--spec', spec, '--out', 'extracted')
        self.assertEqual(info['samples'], 2)
        self.assertTrue((self.tmp / info['review']).is_file())
        profile = self.cli('build', '--ink', info['ink'], '--out', 'v1')
        self.assertEqual(profile['direct'], 2)
        (self.tmp / 'text.txt').write_text('口一，H₂O。', encoding='utf-8')
        checked = self.cli('check', '--input', 'text.txt', '--profile', 'v1')
        self.assertEqual(checked['sources'], {'direct': 2, 'generic': 5})
        result = self.cli('render', '--input', 'text.txt', '--profile', 'v1', '--out', 'out')
        with Image.open(self.tmp / result['files'][0]) as img:
            self.assertEqual(img.format, 'PNG')
            self.assertLess(img.convert('L').getextrema()[0], 100)
        spec.write_text('{"boxes":[{"char":"口","box":[0,0,100,100]}]}', encoding='utf-8')
        second = capture.capture(photo, spec, self.tmp / 'box')
        self.assertEqual(second['captured'], 1)
        self.cli('build', '--extend', 'v1', '--ink', second['ink'], '--out', 'v2')
        self.assertEqual(profiles.read(self.tmp / 'v1').summary()['direct'], 2)
        self.assertEqual(profiles.read(self.tmp / 'v2').summary()['direct'], 2)


class ProfilePriorityTests(Workspace):
    def setUp(self):
        super().setUp()
        self.other = self.tmp / 'other'
        profiles.save(profiles.Bank({'B': profiles.standard()['B']}, {}, {}), self.other)
        self.runtime = self.tmp / '.runtime'
        self.runtime.mkdir()
        self.enterContext(patch('pathlib.Path.cwd', return_value=self.tmp))
        self.enterContext(patch.dict(os.environ, HANDWRITING_PROFILE=str(self.other)))

    def install_project(self):
        (self.runtime / 'project.json').write_text('{"version":1,"pages":[]}')
        run = self.runtime / 'runs' / '001'
        profiles.save(profiles.Bank({'A': profiles.standard()['A']}, {}, {}), run / 'profile')
        with patch('desktop.install', return_value={'available':False}):
            project_layout.finish(self.tmp, run)

    def test_project_render_ignores_configured_writer_and_respects_explicit_choice(self):
        self.install_project()
        (self.tmp / 'input.txt').write_text('A')
        result = self.cli('render', '--input', 'input.txt', configured=self.other)
        self.assertEqual(result['sources'], {'direct': 1})
        self.assertEqual(Path(result['files'][0]).parent.parent, self.tmp / '手写输出')
        explicit = self.cli('render', '--input', 'input.txt', '--profile', self.other, '--out', 'out')
        self.assertEqual(explicit['sources'], {'generic': 1})

    def test_project_precedes_bundled_and_legacy_profiles_only_in_managed_directory(self):
        legacy = self.tmp / '.agents/skills/personal-handwriting/profile'
        legacy.mkdir(parents=True)
        bundled = self.tmp / 'skill/profile'
        with patch.object(handwriting, 'ROOT', bundled.parent):
            self.assertEqual(handwriting.current(None), self.other)
            bundled.mkdir(parents=True)
            self.assertEqual(handwriting.current(None), bundled)
            self.install_project()
            self.assertEqual(handwriting.current(None), self.tmp / '个人字库')
            self.assertEqual(handwriting.current(self.other), self.other)
        with patch.dict(os.environ, HANDWRITING_PROFILE=''):
            self.assertEqual(handwriting.current(None), self.tmp / '个人字库')

    def test_unfinished_project_cannot_fall_back_to_configured_writer(self):
        (self.runtime / 'project.json').write_text('{"version":1,"pages":[]}')
        with self.assertRaisesRegex(ValueError, '尚未建成'):
            handwriting.current(None)


class BoxedInkTests(Workspace):
    @staticmethod
    def mark(ruled=False):
        image = Image.new('L', (120, 100), 240)
        draw = ImageDraw.Draw(image)
        if ruled:
            for x in range(4, 116, 8):
                y = 79 + x // 32
                draw.rectangle((x, y, x + 2, y + 2), fill=145)
        draw.line((56, 25, 56, 92), fill=15, width=5)
        draw.line((30, 43, 80, 43), fill=15, width=4)
        draw.rectangle((82, 27, 84, 29), fill=145)
        draw.line((30, 59, 40, 59), fill=145)
        return image

    def test_box_removes_dotted_ruling_but_keeps_ink_and_faint_marks(self):
        expected = capture._box_mask(self.mark())
        result = capture._box_mask(self.mark(ruled=True))
        self.assertEqual(result.size, (55, 68))
        self.assertEqual(result.tobytes(), expected.tobytes())
        self.assertGreater(result.getpixel((53, 3)), 0)
        self.assertGreater(result.getpixel((4, 34)), 0)
        self.assertGreater(result.getpixel((26, 57)), 200)

    def test_dots_can_be_blurred_or_dark_handwritten_marks(self):
        for shade in (145, 15):
            image = self.mark()
            draw = ImageDraw.Draw(image)
            for x in (6, 20, 34, 70, 86, 102):
                draw.ellipse((x, 75, x + 5, 83), fill=shade)
            result = capture._box_mask(image)
            if shade == 145:
                self.assertEqual(result.tobytes(), capture._box_mask(self.mark()).tobytes())
            else:
                self.assertEqual(result.width, 102)

    def test_four_faint_handwritten_dots_survive(self):
        image = Image.new('L', (120, 100), 240)
        draw = ImageDraw.Draw(image)
        draw.rectangle((36, 18, 84, 58), outline=15, width=5)
        for x in (19, 43, 67, 91):
            draw.ellipse((x, 74, x + 5, 80), fill=145)
        self.assertEqual(capture._box_mask(image).size, (78, 63))

    def test_boxed_photo_does_not_export_ruling_to_style_samples(self):
        spec = self.tmp / 'boxes.json'
        spec.write_text('{"boxes":[{"char":"十","box":[0,0,120,100]}]}', encoding='utf8')
        for name in ('plain', 'ruled'):
            photo = self.tmp / (name + '.png')
            self.mark(name == 'ruled').save(photo)
            capture.capture(photo, spec, self.tmp / name)
        for relative in ('ink.json', 'samples/001-5341.png'):
            self.assertEqual((self.tmp / 'plain' / relative).read_bytes(),
                             (self.tmp / 'ruled' / relative).read_bytes(), relative)


class RenderTests(Workspace):
    def setUp(self):
        super().setUp()
        self.bank = profiles.Bank({'A': profiles.standard()['A']}, {}, {})

    def test_generic_characters_are_not_counted_as_personal(self):
        self.assertEqual(render.check(self.bank, 'A1山1山')['missing'], '山')
        info = render.check(self.bank, 'A1山1山', personal=True)
        self.assertEqual((info['missing'], info['unrenderable']), ('1山', '山'))

    def test_missing_text_refuses_partial_pages_and_returns_grid(self):
        profiles.save(self.bank, self.tmp / 'v1')
        (self.tmp / 'text.txt').write_text('A山', encoding='utf-8')
        args = ['--profile', 'v1', '--input', 'text.txt']
        info = self.cli('check', *args, '--grid', 'missing', status=2)
        self.assertEqual(info['missing'], '山')
        self.assertTrue(all((self.tmp / name).is_file() for name in info['sheets']))
        self.assertIn('山', self.cli('render', *args, '--out', 'partial', status=2)['error'])
        self.assertFalse((self.tmp / 'partial').exists())

    def test_transparent_render_is_repeatable(self):
        for folder in ('one', 'two'):
            render.write(self.bank, 'A‑12 mm²', self.tmp / folder, transparent=True, seed=7)
        with Image.open(self.tmp / 'one/page-001.png') as a, Image.open(self.tmp / 'two/page-001.png') as b:
            self.assertEqual(a.mode, 'RGBA')
            self.assertEqual(a.getchannel('A').getextrema(), (0, 255))
            self.assertEqual(a.tobytes(), b.tobytes())

    def test_multiple_pages_and_no_overwrite(self):
        out = self.tmp / 'long'
        result = render.write(self.bank, '\n'.join(['A'] * 25), out, style='a4')
        self.assertEqual(len(result['files']), 2)
        for file in result['files']:
            with Image.open(file) as page:
                self.assertEqual(page.size, (2480, 3508))
                self.assertLess(page.convert('L').getextrema()[0], 100)
        with self.assertRaises(FileExistsError):
            render.write(self.bank, 'B', out)

    def test_modified_profile_rejected(self):
        dest = self.tmp / 'v1'
        profiles.save(self.bank, dest)
        with (dest / 'ink.json').open('ab') as output:
            output.write(b' ')
        with self.assertRaisesRegex(ValueError, '校验失败'):
            profiles.read(dest)


class ReleaseTests(Workspace):
    def test_ignore_private_work_and_keep_distributable_assets(self):
        shutil.copy(ROOT / '.gitignore', self.tmp)
        subprocess.run(['git', 'init', '-q'], cwd=self.tmp, check=True)
        private = ['photo.JPG', 'a/page.docx', 'ink.json', 'model/weights.pth', 'local/note.md',
                   'local-refs/data.bin', 'profile/manifest.json', 'sample.webp', 'draft.txt',
                   'handwriting-profiles/current/sdt.json.gz', 'skills/personal-handwriting/local/proof.png',
                   'skills/personal-handwriting/assets/mixed.json.gz', 'samples/001.png']
        public = ['README.md', 'LICENSE', 'skills/personal-handwriting/requirements.txt',
                  'skills/personal-handwriting/references/Elizhng-MIT.txt',
                  'skills/personal-handwriting/assets/base.json.gz']
        paths = '\0'.join(private + public) + '\0'
        result = subprocess.run(['git', '-c', 'core.excludesFile=' + os.devnull,
                                 'check-ignore', '--stdin', '-z'],
                                cwd=self.tmp, input=paths.encode('utf8'),
                                capture_output=True, check=True)
        self.assertEqual(set(result.stdout.decode('utf8').rstrip('\0').split('\0')), set(private))

    def test_public_package_keeps_licenses_and_excludes_user_files(self):
        self.assertEqual((ROOT / 'LICENSE').read_bytes(), (SKILL / 'LICENSE').read_bytes())
        copy = self.tmp / 'skill'
        for member in release.PUBLIC:
            (copy / member).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SKILL / member, copy / member)
        for name in ['profile/ink.json', 'local/sample.jpg', 'personal.txt', 'assets/sdt.json.gz']:
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            (copy / name).write_bytes(b'PRIVATE TEST MARKER')
        path = self.tmp / 'public.zip'
        with patch.object(release, 'ROOT', copy):
            release.package(path)
        with ZipFile(path) as zipped:
            names = {n.removeprefix('personal-handwriting/') for n in zipped.namelist()}
            self.assertEqual(names, set(release.PUBLIC))
            self.assertTrue({'LICENSE', 'references/Elizhng-MIT.txt', 'scripts/sdt_core/LICENSE'} <= names)
            self.assertFalse(any(b'PRIVATE TEST MARKER' in zipped.read(n) for n in zipped.namelist()))

    def test_preview_bank_only_for_local_use(self):
        profile = self.tmp / 'partial'
        profiles.save(profiles.Bank({}, {'一': sdt.decode([[32, 256, 480, 256]])}, {}), profile)
        with patch.object(publish, '_api', side_effect=AssertionError('Unexpected network access')):
            with self.assertRaisesRegex(ValueError, '完整部署'):
                release.deploy(profile, 'example/test')

    def test_offline_plan_and_change_confirmation(self):
        # Fixed dummy segments check the packaging path only, never model quality.
        line = sdt.decode([[32, 256, 480, 256]])
        glyphs = {chr(code): line for code in range(0x4e00, 0xa000)
                  if chr(code).encode('gb2312', errors='ignore')}
        profile = self.tmp / 'full'
        profiles.save(profiles.Bank({}, glyphs, {}), profile)
        with patch.object(publish, '_api', side_effect=AssertionError('Unexpected network access')):
            plan = release.deploy(profile, 'example/test', create=True)
            self.assertFalse(plan['applied'])
            self.assertIn(publish.PREFIX + 'LICENSE', plan['files'])
            self.assertIn(publish.PREFIX + 'profile/sdt.json.gz', plan['files'])
            with self.assertRaisesRegex(ValueError, '预演'):
                release.deploy(profile, 'example/other', create=True, apply=True, confirm=plan['confirm'])

    def test_deployment_requires_owned_private_nonfork(self):
        user = {'type': 'User', 'login': 'example', 'id': 2}
        meta = {'id': 1, 'full_name': 'example/test', 'private': True, 'visibility': 'private',
                'archived': False, 'fork': False, 'default_branch': 'main', 'owner': user}
        self.assertEqual(publish._verify(meta, 'example/test', user), 'main')
        for change in ({'private': False}, {'visibility': 'public'}, {'fork': True},
                       {'owner': dict(user, id=3)}, {'archived': True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                publish._verify(meta | change, 'example/test', user)

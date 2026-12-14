"""Exercise the public workflow with no installed profiles, GPU, network or personal glyphs."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageOps

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills/personal-handwriting/scripts'
sys.path.insert(0, str(SCRIPTS))

import capture
import profiles
import publish
import release
import render
import runtime
import sheets


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.env = dict(os.environ, HOME=str(self.tmp), USERPROFILE=str(self.tmp))
        for key in ('PYTHONPATH', 'HANDWRITING_PROFILE'):
            self.env.pop(key, None)

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, '-B', SCRIPTS/'handwriting.py', *args],
                                cwd=self.tmp, env=self.env, capture_output=True,
                                encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return json.loads(result.stdout)

    def file(self, name, content):
        path = self.tmp / name
        path.write_text(content, encoding='utf-8')
        return path

    def bank(self, name='v1'):
        path = self.tmp/name
        profiles.save(profiles.Bank({'秋':profiles.standard()['B'], '水':profiles.standard()['B']}, {}, {}), path)
        return path

    def test_cold_start_and_rare_characters(self):
        path = self.file('draft.txt', '棨秋，襜秋騑棨。')
        info = self.cli('check', '--input', path, '--grid', 'missing', code=2)
        self.assertTrue(info['blank'])
        self.assertEqual(info['missing'], '棨秋襜騑')
        self.assertEqual(info['handwrite_required'], '棨襜騑')
        self.assertEqual(info['sdt_candidates'], '秋')
        self.assertEqual(info['sources'], {'generic':2, 'missing':6})
        self.assertEqual(json.loads((self.tmp/info['specs'][0]).read_bytes()), {'sheet':'棨秋襜騑'})
        self.assertTrue(all((self.tmp/f).is_file() for f in info['sheets']))
        self.assertEqual(path.read_text(encoding='utf-8'), '棨秋，襜秋騑棨。')
        self.cli('check', '--profile', 'typo', '--input', path, '--grid', 'wrong', code=2)
        self.assertFalse((self.tmp/'wrong').exists())

    def test_generic_only_does_not_pretend_to_be_personal(self):
        path = self.file('sample.txt','A4 A4')
        info = self.cli('render','--input',path,'--out','handwriting',code=2)
        self.assertEqual(info['unrenderable'],'')
        self.assertEqual(info['missing'],'A4')
        self.assertTrue(Path(info['sheets'][0]).exists())
        self.assertFalse((self.tmp/'handwriting').exists())

    def test_migrate_legacy_with_only_ink(self):
        assets = self.tmp/'old'/'assets'
        assets.mkdir(parents=True)
        (assets/'ink.json').write_bytes((self.bank()/'ink.json').read_bytes())
        info = self.cli('build','--from-skill','old','--out','imported')
        self.assertEqual(info['direct'],2)
        self.assertFalse(info['complete'])

    def test_automatic_missing_sheets_are_separate_and_never_overwritten(self):
        draft = self.file('draft.txt','秋水山山。')
        for suffix in ('', '-2'):
            info = self.cli('render','--profile',self.bank('p'+suffix),'--input',draft,'--out','pages',code=2)
            self.assertEqual(info['missing'], '山')
            self.assertEqual(Path(info['sheets'][0]).parent, self.tmp/('pages-missing'+suffix))
        self.assertFalse((self.tmp/'pages').exists())
        info = self.cli('check', '--input',draft,'--blank','--personal','--grid','pages-missing',code=2)
        self.assertEqual(info['missing'], '秋水山。')
        self.assertIn('grid_error',info)

    def test_large_sheet_keeps_every_missing_character_in_report(self):
        chars = ''.join(chr(0x4e00+i) for i in range(505))
        info = render.check(profiles.Bank({}, {}, {}), chars, self.tmp/'large')
        self.assertEqual(info['remaining'], 1)
        self.assertEqual(info['missing'], chars)
        self.assertEqual(len(info['specs']), 3)
        self.assertEqual(''.join(json.loads(Path(p).read_bytes())['sheet'] for p in info['specs']), chars[:504])

    def test_sheet_photo_to_verified_profile_and_original_text(self):
        draft = self.file('input.txt','口一口，口。')
        info = self.cli('check', '--blank','--input',draft,'--grid','paper',code=2)
        photo, spec = self.tmp/info['sheets'][0], self.tmp/info['specs'][0]
        with self.assertRaisesRegex(ValueError,'空白'):
            capture.capture(photo, spec, self.tmp/'blank')
        with Image.open(photo) as img:
            scan = img.convert('RGB')
        pen = ImageDraw.Draw(scan)
        (l,t,r,b),(a,c,d,e) = sheets.cells(2)
        pen.rectangle((l+90,t+90,r-90,b-90), outline='black', width=12)
        pen.line((a+70,(c+e)//2,d-70,(c+e)//2),fill='black',width=13)
        camera = ImageOps.expand(scan, 90, '#b8b8b8').rotate(2.1, fillcolor='#b8b8b8')
        camera.thumbnail((1250,1800))
        path = self.tmp/'photo.jpg'
        camera.save(path,quality=83)
        with self.assertRaisesRegex(ValueError,'页码'):
            capture.capture(path,self.file('wrong.json','{"sheet":"一口"}'),self.tmp/'wrong')
        result = self.cli('capture','--photo',path,'--spec',spec,'--out','verified')
        self.assertEqual(result['captured'],2)
        self.assertTrue((self.tmp/result['review']).is_file())
        self.cli('build','--ink',result['ink'],'--out','v1')
        check = self.cli('check','--profile','v1','--input',draft)
        self.assertEqual(check['missing'],'')
        page = self.cli('render','--profile','v1','--input',draft,'--out','final')
        self.assertEqual(page['sources'], {'direct':4, 'generic':2})
        self.assertTrue((self.tmp/page['files'][0]).is_file())

    def test_pale_ruling_and_skipped_character(self):
        image = Image.new('L', (500, 320), 255)
        draw = ImageDraw.Draw(image)
        for y in (120,220,280):
            draw.line((10,y,490,y),fill=170,width=2)
        for x in (20,150,280):
            draw.rectangle((x,25,x+65,95),outline=0,width=7)
        draw.rectangle((110,82,119,97),fill=0)
        photo = self.tmp/'paper.png'
        image.save(photo)
        result = capture.capture(photo,self.file('row.json','{"rows":["口，口口"]}'),self.tmp/'correct')
        self.assertEqual(result['captured'],4)
        with self.assertRaisesRegex(ValueError,'第 1 行'):
            capture.capture(photo,self.file('bad.json','{"rows":["口，口"]}'),self.tmp/'mismatch')
        self.assertFalse((self.tmp/'mismatch').exists())

    def test_replace_drop_and_rollback(self):
        profile = self.bank()
        original = (profile/'ink.json').read_bytes()
        ink = self.file('new.json',json.dumps({'version':1,'glyphs':{'秋':profiles.standard()['A']}}))
        self.cli('build','--extend',profile,'--ink',ink,'--replace','秋','--remove','水','--out','v2')
        bank = profiles.read(self.tmp/'v2')
        self.assertEqual(bank.direct, profiles.checked({'秋':profiles.standard()['A']},clean=True))
        self.assertEqual(render.check(bank,'秋秋水')['missing'], '水')
        self.assertEqual((profile/'ink.json').read_bytes(),original)
        for args in (['--replace','秋'], ['--replace','山'], ['--remove','秋','--ink',ink],
                     ['--remove','秋','--replace','秋','--ink',ink]):
            self.cli('build','--extend',profile,*args,'--out','invalid',code=2)
            self.assertFalse((self.tmp/'invalid').exists())

    def test_remembered_version_is_explicit_and_fails_closed(self):
        folder = self.bank()
        draft = self.file('text.txt', '秋水。')
        self.assertIsNone(self.cli('doctor')['profile'])
        self.cli('use','--profile','v1')
        self.assertEqual(Path(self.cli('doctor')['profile_path']),folder)
        self.cli('render','--input',draft,'--out','used')
        self.assertTrue(self.cli('check','--blank','--input',draft,code=2)['blank'])
        folder.rename(self.tmp/'moved')
        self.assertIn('use --profile',self.cli('render','--input',draft,'--out','wrong',code=2)['error'])
        self.cli('use','--clear')
        self.assertIsNone(self.cli('doctor')['profile'])
        self.assertTrue((self.tmp/'moved'/'manifest.json').exists())

    def test_partial_bank_requires_opt_in_and_approval_matches_mode(self):
        folder = self.bank()
        with patch.object(publish,'_api',side_effect=AssertionError('network')):
            with self.assertRaisesRegex(ValueError,'allow-partial'):
                release.deploy(folder,'example/test')
            plan = release.deploy(folder,'example/test',allow_partial=True,create=True)
            self.assertFalse(plan['profile']['complete'])
            self.assertFalse(plan['applied'])
            self.assertIn(publish.PREFIX+'profile/ink.json',plan['files'])
            self.assertFalse(any('active.json' in key or 'samples/' in key for key in plan['files']))
            with self.assertRaisesRegex(ValueError,'预演'):
                release.deploy(folder,'example/test',allow_partial=True,apply=True,confirm=plan['confirm'])

    def test_partial_bank_cannot_overwrite_full_remote_bank(self):
        key = publish.PREFIX+'profile/manifest.json'
        new = {key: (self.bank()/'manifest.json').read_bytes()}
        full = b'{"summary":{"complete":true}}'
        response = {'encoding':'base64','content':base64.b64encode(full).decode()}
        with patch.object(publish,'_api',return_value=response):
            with self.assertRaisesRegex(ValueError,'完整字库'):
                publish._protect_full_bank('example/test',{key:publish._git_hash(full)},new)

    def test_optional_runtime_reports_all_blockers_and_validates_copies(self):
        folder = self.tmp/'refs'
        folder.mkdir()
        for n in range(14):
            (folder/f'{n}.png').touch()
        info = self.cli('doctor','--runtime','runtime','--samples',folder)
        self.assertEqual(info['samples'],14)
        self.assertFalse(info['checkpoint_verified'] or info['template_verified'])
        self.assertNotIn('还需 1 张',''.join(info['issues']))
        self.assertGreaterEqual(len(info['issues']),2)
        failed = self.cli('expand','--runtime','runtime','--samples',folder,'--preview','湖',
                          '--out','preview.gz',code=2)
        self.assertIn('diagnostics',failed)
        self.assertFalse((self.tmp/'preview.gz').exists())
        src = self.file('weights.pth','fixture')
        tpl = self.file('source.npz','labels')
        target = self.tmp/'runtime'
        with self.assertRaisesRegex(ValueError,'校验失败'):
            runtime.prepare(target,src,tpl)
        self.assertFalse(target.exists())
        limits = {key:(hashlib.sha256(item.read_bytes()).hexdigest(),100)
                  for key,item in [(runtime.CHECKPOINT,src),('templates.npz',tpl)]}
        with patch.dict(runtime.LIMITS,limits):
            prepared = runtime.prepare(target,src,tpl)
            self.assertEqual(len(prepared['verified']),2)
            self.assertEqual(runtime.prepare(target,src,tpl),prepared)
            stale = target/'model'/'templates.npz'
            stale.write_bytes(b'old')
            with self.assertRaisesRegex(ValueError,'校验失败'):
                runtime.prepare(target,src,tpl)
            self.assertEqual(stale.read_bytes(),b'old')

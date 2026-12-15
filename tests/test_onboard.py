"""Network-free end-to-end tests, with synthetic input and deterministic stand-ins."""
import base64
from hashlib import sha256
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'personal-handwriting' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import bootstrap
import capture
import generate_sdt
import handwriting
import profiles
import publish
import resources as res
import runtime


class Response(BytesIO):
    def __init__(self, data, status=200, **headers):
        super().__init__(data)
        self.status = status
        self.headers = {'Content-Length':str(len(data)), **headers}


class DownloadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.weights = b'official-weights-fixture'
        self.content = b'official-content-fixture'
        bio = BytesIO()
        with ZipFile(bio, 'w') as z:
            z.writestr('chinese/' + res.TEMPLATE, self.content, compress_type=ZIP_DEFLATED)
            z.writestr('nested/ignored-data.bin', b'X' * 500000)
        self.archive = bio.getvalue()
        self.enterContext(patch.object(res, 'WEIGHT_SIZE', len(self.weights)))
        self.enterContext(patch.object(res, 'TEMPLATE_SIZE', len(self.content)))
        self.enterContext(patch.object(res, 'ARCHIVE_SIZE', len(self.archive)))
        self.enterContext(patch.dict(runtime.LIMITS,
                          {name:(sha256(data).hexdigest(), 1000) for name, data in
                           [(res.TEMPLATE,self.content),(runtime.CHECKPOINT,self.weights)]}))
        self.enterContext(patch.object(res.time, 'sleep'))
        self.folder = self.root/'model'
        self.part = self.folder/(runtime.CHECKPOINT+'.part')
        self.github_weights = f"{res.RELEASE}/{runtime.CHECKPOINT}"
        self.github_template = f"{res.RELEASE}/{res.TEMPLATE}"
        self.calls = []

    def get(self, request, timeout):
        span = request.get_header('Range')
        self.calls.append((request.full_url, span))
        if request.full_url == res.ARCHIVE:
            data = self.archive
            self.assertIsNotNone(span)
        elif request.full_url == self.github_template:
            data = self.content
        else:
            self.assertIn(request.full_url, (self.github_weights, res.WEIGHTS))
            data = self.weights
        if span is None:
            return Response(data)
        left, right = re.fullmatch(r'bytes=(\d+)-(\d*)', span).groups()
        a, b = int(left), int(right or len(data)-1)
        return Response(data[a:b+1], 206, **{'Content-Range':f'bytes {a}-{b}/{len(data)}'})

    def test_only_template_and_weights_then_offline_reuse(self):
        with patch.object(res, 'urlopen', self.get):
            info = res.fetch(self.root)
        self.assertLess(info['downloaded_bytes'], len(self.archive))
        self.assertEqual((self.folder/res.TEMPLATE).read_bytes(),self.content)
        self.assertEqual((self.folder/runtime.CHECKPOINT).read_bytes(),self.weights)
        self.assertEqual(len(list(self.folder.iterdir())),2)
        self.assertEqual(self.calls, [(self.github_template, None), (self.github_weights, None)])
        self.assertEqual(info['sources'], {res.TEMPLATE: 'github', runtime.CHECKPOINT: 'github'})
        self.assertEqual(info['downloaded_bytes'], len(self.content) + len(self.weights))
        with patch.object(res,'urlopen',side_effect=AssertionError):
            self.assertEqual(res.fetch(self.root)['cached'],info['verified'])
            (self.folder/res.TEMPLATE).write_bytes(b'bad')
            with self.assertRaisesRegex(ValueError, '校验'):
                res.fetch(self.root)

    def test_resume_and_reject_corrupt_payload(self):
        self.folder.mkdir()
        self.part.write_bytes(self.weights[:4])
        with patch.object(res,'urlopen',self.get):
            res.fetch(self.root)
            self.assertEqual(self.calls[-1], (self.github_weights, 'bytes=4-'))
            self.assertFalse(self.part.exists())
            (self.folder/runtime.CHECKPOINT).unlink()
            self.weights = b'x'*len(self.weights)
            with self.assertRaisesRegex(ValueError, '校验'):
                res.fetch(self.root)
            self.assertFalse(self.part.exists())
            self.assertFalse((self.folder/runtime.CHECKPOINT).exists())

    def test_quota_page_preserves_part(self):
        self.folder.mkdir()
        self.part.write_bytes(self.weights[:3])
        def unavailable(request, timeout):
            if request.full_url == self.github_weights:
                raise res.HTTPError(request.full_url, 404, 'unavailable', {}, None)
            return Response(b'<title>Google Drive - Quota exceeded</title>', **{'Content-Type':'text/html'})
        with patch.object(res, 'urlopen', unavailable):
            with self.assertRaisesRegex(ValueError, '配额'):
                res._checkpoint(self.folder/runtime.CHECKPOINT)
        self.assertEqual(self.part.read_bytes(),self.weights[:3])

    def test_release_missing_uses_verified_originals(self):
        def original(request, timeout):
            if request.full_url.startswith(res.RELEASE):
                raise res.HTTPError(request.full_url, 404, 'not published', {}, None)
            return self.get(request, timeout)
        with patch.object(res, 'urlopen', original):
            info = res.fetch(self.root)
        self.assertEqual(info['sources'], {res.TEMPLATE:'upstream', runtime.CHECKPOINT:'upstream'})
        self.assertIn((res.WEIGHTS, None), self.calls)
        self.assertLess(info['downloaded_bytes'], len(self.archive))

    def test_interrupted_release_resumes_on_original(self):
        def interrupted(request, timeout):
            if request.full_url == self.github_weights:
                return Response(self.weights[:5], **{'Content-Length':str(len(self.weights))})
            return self.get(request, timeout)
        with patch.object(res,'urlopen', interrupted):
            info = res.fetch(self.root)
        self.assertEqual(info['sources'][res.TEMPLATE], 'github')
        self.assertEqual(self.calls[-1], (res.WEIGHTS, 'bytes=5-'))
        self.assertEqual((self.folder/runtime.CHECKPOINT).read_bytes(), self.weights)
        self.assertFalse(self.part.exists())

    def test_corrupt_release_is_discarded_before_fallback(self):
        def corrupt(request, timeout):
            if request.full_url == self.github_weights:
                return Response(b'X' * len(self.weights))
            if request.full_url == self.github_template:
                return Response(b'X' * len(self.content))
            return self.get(request, timeout)
        with patch.object(res,'urlopen', corrupt):
            info = res.fetch(self.root)
        self.assertEqual(info['sources'], {res.TEMPLATE:'upstream',runtime.CHECKPOINT:'upstream'})
        self.assertIn((res.WEIGHTS, None), self.calls)
        self.assertEqual((self.folder/res.TEMPLATE).read_bytes(), self.content)
        self.assertEqual((self.folder/runtime.CHECKPOINT).read_bytes(), self.weights)

    def test_server_ignores_archive_range_no_body_read(self):
        class Whole(Response):
            def read(self,*a):
                raise AssertionError("must not read the entire training archive")
        def ignored(request, timeout):
            if request.full_url == self.github_template:
                raise OSError('release unavailable')
            return Whole(b'')
        with patch.object(res,'urlopen',side_effect=ignored):
            with self.assertRaisesRegex(ValueError, '分段'):
                res.fetch(self.root)

    def test_backend_choice(self):
        with patch.object(sys,'platform','win32'):
            self.assertEqual(bootstrap.backend('auto',(13,0)),'cu130')
            self.assertEqual(bootstrap.backend('auto',(12,8)),'cu126')
            self.assertEqual(bootstrap.backend('auto',(12,6)),'cu126')
            self.assertEqual(bootstrap.backend('auto',None),'cpu')
            self.assertEqual(bootstrap.backend('cpu',(12,8)),'cpu')
            with self.assertRaisesRegex(ValueError,'驱动'):
                bootstrap.backend('cuda',None)


class BuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / 'new'
        self.fetch = self.enterContext(patch.object(res,'fetch',return_value={'verified':['test']}))
        self.api = self.enterContext(patch.object(publish,'_api',side_effect=AssertionError('Network')))
        self.tiles = {chr(i): np.zeros((64,64), dtype='uint8') for i in range(0x4e00,0xa000)
                      if chr(i).encode('gb2312',errors='ignore')}
        self.enterContext(patch.object(generate_sdt, 'templates', return_value=self.tiles))
        def predict(chars, limit):
            result = np.zeros((len(chars), 3, 5))
            result[:, 0, 0] = 1
            result[:, 1, 1] = 1
            result[:, 2, 4] = 1
            return result
        predict.device = 'synthetic'
        self.predictor = self.enterContext(patch.object(generate_sdt, 'predictor',return_value=predict))

    def photo(self, chars, name='capture'):
        img = Image.new('L',(80*len(chars),80),255)
        draw = ImageDraw.Draw(img)
        boxes = []
        for i,c in enumerate(chars):
            x=i*80
            draw.line([(x+20,15),(x+40,60),(x+60,20)],fill=0,width=5)
            boxes.append({'char':c, 'box':[x,0,x+80,80]})
        photo,spec=self.root/(name+'.png'),self.root/(name+'.json')
        img.save(photo)
        spec.write_text(json.dumps({'boxes':boxes}))
        capture.capture(photo,spec,self.root/name)
        return self.root/name

    def build(self,*args):
        argv = ['onboard','--out',str(self.out),*map(str,args)]
        args = handwriting.parser().parse_args(argv)
        args.mode = 'ink'
        return handwriting.execute(args)

    def test_default_model_keeps_only_fitted_outputs(self):
        def simulate(bank, refs, device):
            self.assertEqual(device, 'synthetic')
            self.assertEqual(set(refs), {'山'})
            self.assertEqual(set(bank.direct), set('山a2'))
            pressure = {c: [[[100, 120, 15], [800, 850, 18]]] for c in bank.generated}
            return profiles.Bank({}, bank.generated, profiles.standard(), pressure), {'fitted': True}
        cap = self.photo('山a2')
        args = handwriting.parser().parse_args(['onboard','--out',str(self.out),'--capture',str(cap)])
        with patch('adapt.train', side_effect=simulate):
            report = handwriting.execute(args)
        self.assertEqual(report['training'], {'fitted':True})
        self.assertEqual(report['summary']['direct'], 0)
        self.assertEqual(report['summary']['pressure'], 6763)
        self.assertFalse((self.out/'profile'/'ink.json').exists())
        self.assertTrue(Path(report['proof']['files'][0]).is_file())

    def test_small_set_uses_distinct_valid_samples(self):
        d = self.photo('山川湖海日月星辰春风夏雨松竹山山')
        info = self.build('--capture',d)
        self.assertEqual(info['references'],14)
        self.assertTrue(info['warnings'])
        self.assertTrue(info['summary']['complete'])
        self.assertEqual(info['generation']['references'],14)
        self.assertEqual(info['sample_counts']['selected_han'],14)
        self.fetch.assert_called_once()
        self.api.assert_not_called()
        local = json.loads((self.out / 'report.json').read_bytes())
        self.assertTrue(local['training']['skipped'])
        self.assertEqual(local['proof'],info['proof'])
        self.assertEqual(local['pages'][0]['references'],14)
        self.assertGreaterEqual(local['variants']['duplicate_variants'],1)

    def test_only_requested_outside_han_is_kept_and_reported(self):
        def simulate(bank, refs, device):
            pressure = {c: [[[100,120,15],[800,850,18]]] for c in bank.generated}
            return (profiles.Bank({},bank.generated,profiles.standard(),pressure,{},frozenset(refs)),
                    {'han':{'train_count':len(refs),'best_epoch':40}})
        cap = self.photo('山棨襜a')
        args = handwriting.parser().parse_args(['onboard','--out',str(self.out),
                                                '--capture',str(cap),'--supplement','棨'])
        with patch('adapt.train',side_effect=simulate):
            info = handwriting.execute(args)
        self.assertEqual(profiles.read(self.out/'profile').direct.keys(),{'棨'})
        doc = json.loads((self.out/'report.json').read_bytes())
        self.assertEqual(doc['training']['han']['train_count'],1)
        self.assertEqual(doc['unmodeled'],'襜')
        self.assertEqual(doc['generation'],info['generation'])
        self.assertEqual(doc['pages'][0]['validation'],0)
        self.assertFalse((self.out/'profile'/'report.json').exists())

    def test_supplement_never_silently_enables_ink_mode(self):
        info = self.build('--capture',self.photo('山a'),'--supplement','山')
        self.assertIn('--supplement',info['error'])
        self.assertFalse(self.out.exists())
        self.fetch.assert_not_called()

    def test_model_rejects_identical_images_with_two_labels_before_download(self):
        # photo() paints exactly the same ink into every box.
        cap = self.photo('山水')
        args = handwriting.parser().parse_args(['onboard','--out',str(self.out),'--capture',str(cap)])
        with patch('adapt.train',side_effect=ValueError('too late')):
            info = handwriting.execute(args)
        self.assertIn('山', info['error'])
        self.assertIn('水', info['error'])
        self.fetch.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_partial_alphabet_without_han_never_downloads_or_deploys(self):
        info = self.build('--capture', self.photo('aB1+'), '--create-private','owner/new')
        self.assertEqual(info['references'],0)
        self.assertEqual(info['sample_counts']['digits'],1)
        self.assertEqual(info['sample_counts']['letters'],2)
        self.assertEqual(info['sample_counts']['symbols'],1)
        self.assertFalse(info['summary']['complete'])
        self.assertTrue(info['generation']['skipped'])
        self.assertTrue(json.loads((self.out/'report.json').read_bytes())['training']['skipped'])
        self.assertTrue(Path(info['proof']['files'][0]).is_file())
        self.assertIn('error',info)
        self.fetch.assert_not_called()
        self.api.assert_not_called()

    def test_project_reports_every_page_and_preserves_old_runs(self):
        self.photo('山川湖海日月星辰')
        self.photo('春风夏雨松竹梅兰', 'second')
        (self.root / 'third.jpg').write_bytes(b'unrelated')

        def command(*flags):
            cli = ['workspace', '--root', str(self.root), *flags]
            return handwriting.execute(handwriting.parser().parse_args(cli))

        for page in command()['pages'][:2]:
            number = str(page['id'])
            spec = self.root / (Path(page['name']).stem + '.json')
            Path(page['spec']).write_bytes(spec.read_bytes())
            command('--capture', number)
            command('--approve', number)
        self.assertTrue(command('--skip', '3', '--reason', 'unrelated')['ready'])
        local = self.root / '.runtime'
        args = handwriting.parser().parse_args(['onboard', '--project', str(self.root)])
        args.mode = 'ink'
        for run in ('001', '002'):
            info = handwriting.execute(args)
            self.assertEqual(info['summary']['direct'], 16)
            self.assertEqual(Path(info['profile']), local / 'runs' / run / 'profile')
            self.assertEqual(Path(info['current_profile']), self.root / '个人字库')
            self.assertEqual(profiles.read(self.root / '个人字库').summary(), info['summary'])
            self.assertTrue((self.root / '使用说明.md').is_file())
            self.assertTrue((self.root / '手写输出').is_dir())
            self.assertEqual(len(list((self.root / '历史版本').iterdir())), int(run) - 1)
            report = json.loads((local / 'runs' / run / 'report.json').read_bytes())
            self.assertEqual([p['references'] for p in report['pages']], [8, 8, 0])
            self.assertEqual(report['pages'][2]['reason'], 'unrelated')
            self.assertEqual(report['pages'][0]['kept_variants'],8)
            self.assertEqual(report['pages'][0]['dropped_variants'],0)
            self.assertTrue(report['training']['skipped'])
            self.assertEqual(report['summary'], info['summary'])
            self.assertEqual(report['sample_counts']['selected_han'],16)
            self.assertNotIn('third.jpg', json.dumps(report))
            self.assertTrue(Path(info['proof']['files'][0]).is_file())
        self.assertEqual(self.fetch.call_args.args, (local,))
        self.assertTrue((local / 'runs' / '001' / 'profile' / 'manifest.json').exists())
        self.api.assert_not_called()

    def test_complete_offline_no_private_request(self):
        cap = self.photo('山川湖海日月星辰春风夏雨松竹梅兰')
        info = self.build('--capture',cap)
        self.assertTrue(info['summary']['complete'])
        self.assertEqual(info['summary']['direct'],16)
        self.assertEqual(info['generation']['device'],'synthetic')
        self.assertEqual(profiles.read(self.out/'profile').source('春'),'direct')
        self.assertTrue(Path(info['proof']['files'][0]).is_file())
        self.api.assert_not_called()
        self.assertIn('error',self.build('--capture',cap))
        self.predictor.assert_called_once()

    def test_create_verified_private_repo_from_two_pages(self):
        user = {'id':1,'login':'owner','type':'User'}
        meta = {'full_name':'owner/my-handwriting','owner':user,'id':2,'private':True,
                'fork':False,'archived':False,'default_branch':'main','visibility':'private'}
        remote = {}
        head = '1'*40
        def serve(path, method='GET', data=None, missing=False):
            nonlocal head
            if path=='user':
                return user
            if path=='user/repos':
                self.assertEqual(data,{'name':'my-handwriting','private':True,'auto_init':True})
                return meta
            if path=='repos/owner/my-handwriting':
                return None if missing else meta
            if path.endswith('/git/ref/heads/main'):
                return {'object':{'sha':head}}
            if '/git/commits/' in path:
                return {'tree':{'sha':'2'*40}}
            if '/git/trees/' in path:
                return {'truncated':False,'tree':[{'path':k,'type':'blob','mode':'100644',
                         'sha':publish._git_hash(v)} for k,v in remote.items()]}
            self.assertEqual((path,method),('graphql','POST'))
            request = data['variables']['input']
            self.assertEqual(request['expectedHeadOid'], head)
            for item in request['fileChanges']['additions']:
                remote[item['path']] = base64.b64decode(item['contents'])
            head='3'*40
            return {'data':{'createCommitOnBranch':{'commit':{'oid':head}}}}
        self.api.side_effect = serve
        first = self.photo('山川湖海日月星辰')
        second = self.photo('春风夏雨松竹梅兰','second')
        info = self.build('--capture',first,'--capture',second,'--create-private','owner/my-handwriting')
        self.assertEqual(info['deployment']['sha'],'3'*40)
        self.assertTrue(info['deployment']['created'])
        self.assertTrue(all(k.startswith(publish.PREFIX) for k in remote))
        self.assertFalse(any(k.endswith(('.png','.jpg','.part','.pth','.pkl','.npz')) for k in remote))
        for path in ['scripts/bootstrap.py','scripts/resources.py','scripts/onboard.py',
                     'scripts/sdt_fast.py','profile/ink.json','profile/sdt.json.gz','SKILL.md']:
            self.assertIn(publish.PREFIX+path, remote)

    def test_no_credentials_keeps_profile_and_proof(self):
        self.api.side_effect = ValueError('GitHub CLI unavailable')
        info = self.build('--capture',self.photo('山川湖海日月星辰春风夏雨松竹梅兰'),
                          '--create-private','owner/new')
        self.assertIn('仅重试 deploy',info['next'])
        self.assertIn('error', info)
        self.assertTrue(profiles.read(Path(info['profile'])).summary()['complete'])
        self.assertTrue(Path(info['proof']['files'][0]).exists())
        self.api.assert_called_once_with('user')

    def test_existing_repository_not_touched_completed_profile_retained(self):
        self.api.side_effect = [{'id':1,'login':'owner','type':'User'},{'id':2}]
        info = self.build('--capture',self.photo('山川湖海日月星辰春风夏雨松竹梅兰'),
                          '--create-private','owner/existing')
        self.assertIn('已存在', info['error'])
        self.assertTrue(profiles.read(Path(info['profile'])).summary()['complete'])
        self.assertEqual(self.api.call_count,2)


@unittest.skipUnless(all(importlib.util.find_spec(m) for m in ('torch','torchvision','einops')),
                     'Requires the separate inference environment')
class DecoderTest(unittest.TestCase):
    def test_reference_chunking_preserves_order_and_bounds(self):
        import torch
        from sdt_fast import _encode, decoder
        from sdt_core.model import SDT_Generator
        torch.set_num_threads(min(3,torch.get_num_threads()))
        torch.manual_seed(12)
        model = SDT_Generator().eval()
        style = torch.rand(1,300,1,64,64)
        with torch.inference_mode():
            for n in (1,33,300):
                block = style[:,:n]
                expected = model.encode_style(block)
                actual = _encode(model,block)
                torch.testing.assert_close(actual,expected,atol=1e-4,rtol=1e-4)
            for bad in (style[:,:0],torch.cat((style,style[:,:1]),dim=1)):
                with self.assertRaises(ValueError):
                    decoder(model,bad)

    def test_incremental_decode_matches_reference_through_first_stop(self):
        import torch
        from sdt_fast import decoder
        from sdt_core.model import SDT_Generator
        torch.set_num_threads(min(3, torch.get_num_threads()))
        torch.manual_seed(233)
        model = SDT_Generator().eval()
        style = torch.rand(1,15,1,64,64)
        tiles = torch.rand(3,1,64,64)
        with torch.inference_mode():
            reference = model.inference(style.repeat(3,1,1,1,1), tiles, 7)
            actual = decoder(model,style)(tiles, 7)
            valid = (reference[:,:,4].cumsum(1)-reference[:,:,4]) == 0
            torch.testing.assert_close(actual[valid],reference[valid],atol=1e-4,rtol=1e-4)

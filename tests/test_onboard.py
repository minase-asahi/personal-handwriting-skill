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
        self.enterContext(patch.object(res, 'ARCHIVE_SIZE', len(self.archive)))
        self.enterContext(patch.dict(runtime.LIMITS,
                          {name:(sha256(data).hexdigest(), 1000) for name, data in
                           [(res.TEMPLATE,self.content),(runtime.CHECKPOINT,self.weights)]}))
        self.enterContext(patch.object(res.time, 'sleep'))
        self.folder = self.root/'model'
        self.part = self.folder/(runtime.CHECKPOINT+'.part')
        self.calls = []

    def get(self, request, timeout):
        span = request.get_header('Range')
        self.calls.append((request.full_url, span))
        if request.full_url == res.ARCHIVE:
            data = self.archive
            self.assertIsNotNone(span)
        else:
            self.assertEqual(request.full_url, res.WEIGHTS)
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
        self.assertEqual(self.calls[-1], (res.WEIGHTS, None))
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
            self.assertEqual(self.calls[-1], (res.WEIGHTS, 'bytes=4-'))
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
        page = Response(b'<title>Google Drive - Quota exceeded</title>', **{'Content-Type':'text/html'})
        with patch.object(res, 'urlopen', return_value=page):
            with self.assertRaisesRegex(ValueError, '配额'):
                res._checkpoint(self.folder/runtime.CHECKPOINT)
        self.assertEqual(self.part.read_bytes(),self.weights[:3])

    def test_server_ignores_archive_range_no_body_read(self):
        class Whole(Response):
            def read(self,*a):
                raise AssertionError("must not read the entire training archive")
        with patch.object(res,'urlopen',side_effect=lambda *a,**k: Whole(b'')):
            with self.assertRaisesRegex(ValueError, '分段'):
                res.fetch(self.root)

    def test_backend_choice(self):
        with patch.object(sys,'platform','win32'):
            self.assertEqual(bootstrap.backend('auto',(13,0)),'cu128')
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
        return handwriting.execute(handwriting.parser().parse_args(argv))

    def test_shortage_is_based_on_distinct_valid_samples(self):
        d = self.photo('山川湖海日月星辰春风夏雨松竹山山')
        info = self.build('--capture',d)
        self.assertEqual(info['references'],14)
        self.assertEqual(len(info['suggested']),1)
        self.assertTrue(Path(info['sheets'][0]).exists())
        self.fetch.assert_not_called()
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

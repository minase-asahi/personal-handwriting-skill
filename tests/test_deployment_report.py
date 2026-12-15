"""Offline CLI checks for deployment receipts, with synthetic pen strokes only."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import call, patch

from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'personal-handwriting' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import capture
import handwriting
import onboard
import profiles
import publish
import sdt


REPO = 'owner/handwriting-example'
RECEIPT = dict(applied=True, created=True, url='https://github.com/' + REPO,
               sha='3' * 40, branch='main')
PRIVATE_DETAIL = 'SYNTHETIC_PRIVATE_DETAIL'


def synthetic_generation(args, *_):
    line = sdt.decode([[32, 128, 480, 210]])
    glyphs = {chr(i): line for i in range(0x4e00, 0xa000)
              if chr(i).encode('gb2312', errors='ignore')}
    profiles.save(profiles.Bank({}, glyphs, {}), args.out / 'profile')
    counts = dict(duplicate_variants=0, dropped_variants=0)
    return dict(device='synthetic', characters=len(glyphs)), counts, dict(skipped=True), ''


class DeploymentReport(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root / 'run'
        self.report = self.out / 'report.json'
        self.enterContext(patch.object(publish, '_api', side_effect=AssertionError('network')))
        self.enterContext(patch.object(onboard.resources, 'fetch', return_value={'verified': []}))
        self.enterContext(patch.object(onboard, '_generate', side_effect=synthetic_generation))
        self.deploy = self.enterContext(patch.object(onboard.release, 'deploy', side_effect=self.send))

    def read(self):
        return json.loads(self.report.read_bytes())

    def send(self, profile, repo, *, create, apply=False, confirm=None):
        # The complete report and local proof must survive a network interruption.
        initial = self.read()
        self.assertTrue(initial['summary']['complete'])
        self.assertTrue(Path(initial['proof']['files'][0]).is_file())
        self.assertNotIn('deployment', initial)
        if not apply:
            return {'repo': repo, 'confirm': 'digest'}
        return dict(RECEIPT, details=PRIVATE_DETAIL)

    def run_cli(self, label='山', repo=REPO, status=0):
        image = Image.new('L', (80, 80), 'white')
        ImageDraw.Draw(image).line([(20, 15), (40, 60), (60, 20)], fill=0, width=5)
        photo, spec = self.root / 'sample.png', self.root / 'boxes.json'
        image.save(photo)
        boxes = [{'char': label, 'box': [0, 0, 80, 80]}]
        spec.write_text(json.dumps({'boxes': boxes}), encoding='utf8')
        capture.capture(photo, spec, self.root / 'capture')
        argv = ['onboard', '--capture', str(self.root / 'capture'), '--out', str(self.out)]
        args = argv if repo is None else [*argv, '--create-private', repo]
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(handwriting.main(args), status)
        return json.loads(output.getvalue())

    def test_success_persists_only_verified_receipt_fields(self):
        result = self.run_cli()
        profile = self.out / 'profile'
        self.assertEqual(self.deploy.call_args_list, [
            call(profile, REPO, create=True),
            call(profile, REPO, create=True, apply=True, confirm='digest')])
        self.assertEqual(result['deployment'], RECEIPT)
        self.assertEqual(self.read().get('deployment'), RECEIPT)
        self.assertEqual(self.read(), result)
        self.assertNotIn(PRIVATE_DETAIL, self.report.read_text(encoding='utf8'))
        self.assertFalse((profile / 'report.json').exists())

    def test_unverified_attempt_persists_safe_recovery_instructions(self):
        self.deploy.side_effect = [{'repo': REPO, 'confirm': 'digest'}, OSError(PRIVATE_DETAIL)]
        result = self.run_cli(status=2)
        self.assertIn('未核实', result['error'])
        self.assertIn('仅重试 deploy', result['next'])
        self.assertEqual(self.read().get('target'), REPO)
        self.assertNotIn('deployment', result)
        self.assertNotIn(PRIVATE_DETAIL, json.dumps(result))
        self.assertEqual(self.read(), result)

    def test_rejected_preflight_does_not_echo_unvalidated_input(self):
        self.deploy.side_effect = ValueError('请提供准确的 GitHub 个人账号/仓库名。')
        result = self.run_cli(repo='invalid input ' + PRIVATE_DETAIL, status=2)
        self.assertEqual(self.deploy.call_count, 1)
        self.assertNotIn(PRIVATE_DETAIL, json.dumps(result))
        self.assertEqual(self.read(), result)

    def test_partial_bank_records_refusal_without_network(self):
        result = self.run_cli(label='A', status=2)
        self.deploy.assert_not_called()
        self.assertIn('未部署', result['error'])
        self.assertEqual(self.read().get('error'), result['error'])
        self.assertEqual(self.read(), result)

    def test_no_upload_requested_preserves_offline_report(self):
        result = self.run_cli(repo=None)
        self.deploy.assert_not_called()
        self.assertNotIn('deployment', result)
        self.assertEqual(self.read(), result)

    def test_final_write_error_does_not_erase_receipt_or_initial_report(self):
        with patch('os.replace', side_effect=PermissionError(PRIVATE_DETAIL)):
            result = self.run_cli()
        self.assertEqual(result['deployment'], RECEIPT)
        self.assertNotIn('error', result)
        self.assertIn('report.json', ''.join(result['warnings']))
        self.assertNotIn(PRIVATE_DETAIL, json.dumps(result))
        self.assertNotIn('deployment', self.read())
        self.assertTrue(self.read()['summary']['complete'])
        self.assertEqual({p.name for p in self.out.iterdir()}, {'report.json', 'profile', 'proof'})

    def test_concurrent_edit_is_not_replaced(self):
        def edited(*args, **kwargs):
            response = self.send(*args, **kwargs)
            if kwargs.get('apply'):
                self.report.write_bytes(b'{"changed":true}')
            return response

        self.deploy.side_effect = edited
        result = self.run_cli()
        self.assertEqual(self.read(), {'changed': True})
        self.assertEqual(result['deployment'], RECEIPT)
        self.assertIn('report.json', ''.join(result['warnings']))


if __name__ == '__main__':
    unittest.main()

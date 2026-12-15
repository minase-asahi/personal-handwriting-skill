"""Exercise malformed GitHub responses without any network or personal data."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / 'skills/personal-handwriting/scripts'))
sys.path.insert(0, str(TESTS))
import handwriting
import publish
import test_onboard


USER = {'type': 'User', 'login': 'owner', 'id': 1}
REPO = 'owner/example'
META = dict(owner=USER, full_name=REPO, id=2, visibility='private', private=True,
            archived=False, fork=False, default_branch='main')
NULL_BRANCH = dict(META, default_branch=None)
NULL_MUTATION = {'data': {'createCommitOnBranch': None}}
HEAD = '1' * 40
TREE = '2' * 40
SENTINEL = 'SYNTHETIC_RESPONSE_DETAIL'


def response(payload):
    raw = b'HTTP/1.1 200 OK\r\n\r\n' + json.dumps(payload).encode('utf8')
    return SimpleNamespace(stdout=raw, returncode=0)


class GitHubResponseShape(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(publish, '_gh_executable', return_value='offline-fixture'))
        self.cli = self.enterContext(patch.object(publish.subprocess, 'run'))

    def test_invalid_default_branch_is_rejected(self):
        self.cli.return_value = response(NULL_BRANCH)
        meta = publish._api('repos/' + REPO)
        with self.assertRaisesRegex(ValueError, '默认分支'):
            publish._verify(meta, REPO, USER)

    def test_malformed_owner_is_rejected_without_echoing_response(self):
        with self.assertRaises(ValueError) as error:
            publish._verify(dict(META, owner=[SENTINEL]), REPO, USER)
        self.assertNotIn(SENTINEL, str(error.exception))

    def test_null_mutation_is_rejected(self):
        self.cli.return_value = response(NULL_MUTATION)
        with self.assertRaisesRegex(ValueError, 'GitHub'):
            publish._commit(REPO, 'main', HEAD, {})
        self.cli.assert_called_once()

    def test_invalid_nested_results_are_never_reported_as_commits(self):
        for data in (None, [SENTINEL], {}, {'createCommitOnBranch': {'commit': None}},
                     {'createCommitOnBranch': {'commit': {'oid': SENTINEL}}}):
            with self.subTest(data=data):
                self.cli.return_value = response({'data': data})
                with self.assertRaises(ValueError) as error:
                    publish._commit(REPO, 'main', HEAD, {})
                self.assertNotIn(SENTINEL, str(error.exception))

    def test_valid_branch_and_commit_are_preserved(self):
        self.cli.return_value = response({'data': {'createCommitOnBranch': {'commit': {'oid': HEAD}}}})
        branch = publish._verify(META, REPO, USER)
        self.assertEqual(branch, 'main')
        self.assertEqual(publish._commit(REPO, branch, HEAD, {}), HEAD)


class OnboardFailureReceipt(unittest.TestCase):
    def check_attempt(self, replies):
        # Use the existing synthetic camera, SDT and transport fixtures.
        build = test_onboard.BuildTests()
        self.addCleanup(build.doCleanups)
        build.setUp()
        build.api.side_effect = replies
        photo = build.photo('山')
        argv = ['onboard', '--capture', str(photo), '--out', str(build.out),
                '--mode', 'ink', '--create-private', REPO]
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(handwriting.main(argv), 2)
        info = json.loads(output.getvalue())
        self.assertIn('未核实', info['error'])
        self.assertEqual(info['target'], REPO)
        self.assertIn('仅重试 deploy', info['next'])
        self.assertNotIn('deployment', info)
        self.assertEqual(info, json.loads((build.out / 'report.json').read_bytes()))
        self.assertTrue(Path(info['proof']['files'][0]).is_file())
        self.assertTrue((Path(info['profile']) / 'manifest.json').is_file())
        self.assertEqual(build.api.call_count, len(replies))

    def test_bad_branch_after_creation_stops_before_upload(self):
        self.check_attempt([USER, None, NULL_BRANCH])

    def test_unconfirmed_mutation_preserves_profile_without_repeating_write(self):
        self.check_attempt([USER, None, META, META, {'object': {'sha': HEAD}},
                            {'tree': {'sha': TREE}}, {'truncated': False, 'tree': []}, NULL_MUTATION])


if __name__ == '__main__':
    unittest.main()

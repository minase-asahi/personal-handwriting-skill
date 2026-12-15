"""Fault injection for GitHub ref, tree and initialization responses. Offline only."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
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
            archived=False, fork=False, default_branch='main', size=0)
ARGS = (REPO, USER, META['id'], META['default_branch'])
HEAD = '1' * 40
REF = {'object': {'sha': HEAD}}
COMMIT = {'tree': {'sha': '2' * 40}}
KEY = publish.PREFIX + 'SKILL.md'
FILES = {KEY: b'synthetic'}
BLOB = dict(path=KEY, type='blob', mode='100644', sha=publish._git_hash(FILES[KEY]))
FOLDER = dict(path=publish.PREFIX[:-1], type='tree', mode='040000', sha='3' * 40)


class DeploymentStateShape(unittest.TestCase):
    def test_null_ref_object_blocks_further_reads(self):
        with patch.object(publish, '_api', side_effect=[META, {'object': None}]) as api:
            with self.assertRaises(ValueError):
                publish._state(*ARGS)
            self.assertEqual(api.call_count, 2)

    def test_null_commit_tree_blocks_further_reads(self):
        with patch.object(publish, '_api', side_effect=[META, REF, {'tree': None}]) as api:
            with self.assertRaises(ValueError):
                publish._state(*ARGS)
            self.assertEqual(api.call_count, 3)

    def test_invalid_tree_paths_are_rejected(self):
        for entry in (None, {}, [], {'path': None}, {'path': []}, {'path': ''}):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                publish._existing([entry])

    def test_missing_or_invalid_target_fields_are_rejected(self):
        for entry in (BLOB, FOLDER):
            for field in ('type', 'mode', 'sha'):
                missing = {k: v for k, v in entry.items() if k != field}
                for bad in (missing, entry | {field: ['SYNTHETIC_PRIVATE_DETAIL']}):
                    with self.subTest(entry=bad):
                        with self.assertRaises(ValueError) as error:
                            publish._existing([bad])
                        self.assertNotIn('SYNTHETIC_PRIVATE_DETAIL', str(error.exception))

    def test_valid_git_entries_outside_the_skill_remain_untouched(self):
        entries = [dict(BLOB, path='README.md'), dict(BLOB, path='link', mode='120000'),
                   dict(BLOB, path='tools/run', mode='100755'),
                   dict(BLOB, path='vendor/lib', type='commit', mode='160000'),
                   dict(FOLDER, path='.agents/skills/other'),
                   dict(BLOB, path='.agents/skills/other/SKILL.md'), FOLDER, BLOB]
        self.assertEqual(publish._existing(entries), {KEY: BLOB['sha']})

    def test_malformed_initial_commit_cannot_trigger_a_second_put(self):
        replies = [META, publish.EmptyRemote(), META, {'commit': None}]
        with patch.object(publish, '_api', side_effect=replies) as api:
            with self.assertRaises(ValueError):
                publish._initial_state(*ARGS, FILES)
            self.assertEqual(api.call_count, 4)
            self.assertEqual(api.call_args.kwargs['method'], 'PUT')

    def test_verified_empty_repo_initialization_preserves_valid_head(self):
        replies = [META, publish.EmptyRemote(), META, {'commit': {'sha': HEAD}},
                   META, REF, COMMIT, {'tree': [FOLDER, BLOB], 'truncated': False}]
        with patch.object(publish, '_api', side_effect=replies) as api:
            self.assertEqual(publish._initial_state(*ARGS, FILES), (HEAD, {KEY: BLOB['sha']}))
            self.assertEqual(sum(c.kwargs.get('method') == 'PUT' for c in api.call_args_list), 1)


class StateFailureReceipt(unittest.TestCase):
    def check_attempt(self, replies, writes):
        fixture = test_onboard.BuildTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.api.side_effect = replies
        args = ['onboard', '--capture', str(fixture.photo('山')), '--out', str(fixture.out),
                '--mode', 'ink', '--create-private', REPO]
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(handwriting.main(args), 2)
        result = json.loads(output.getvalue())
        self.assertEqual(result, json.loads((fixture.out / 'report.json').read_bytes()))
        self.assertIn('未核实', result['error'])
        self.assertEqual(result['target'], REPO)
        self.assertNotIn('deployment', result)
        self.assertIn('仅重试 deploy', result['next'])
        self.assertTrue((Path(result['profile']) / 'manifest.json').is_file())
        self.assertTrue(Path(result['proof']['files'][0]).is_file())
        self.assertEqual(fixture.api.call_count, len(replies))
        self.assertEqual([c.args[0] for c in fixture.api.call_args_list
                          if c.kwargs.get('method', 'GET') != 'GET'], writes)

    def test_invalid_ref_stops_before_graphql(self):
        self.check_attempt([USER, None, META, META, {'object': None}], ['user/repos'])

    def test_bad_post_commit_tree_does_not_repeat_graphql(self):
        oid = '4' * 40
        accepted = {'data': {'createCommitOnBranch': {'commit': {'oid': oid}}}}
        invalid = {'tree': [{'path': KEY, 'type': 'blob', 'mode': '100644'}], 'truncated': False}
        replies = [USER, None, META, META, REF, COMMIT, {'tree': [], 'truncated': False},
                   accepted, META, {'object': {'sha': oid}}, COMMIT, invalid]
        self.check_attempt(replies, ['user/repos', 'graphql'])


if __name__ == '__main__':
    unittest.main()

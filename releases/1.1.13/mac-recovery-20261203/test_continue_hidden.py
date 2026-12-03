"""Synthetic continuation tests; no network, token or production fixtures."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import continue_hidden as recovery
import test_replace_mac as fixtures

p = recovery.original


class DraftFake(fixtures.Fake):
    def __init__(self, *args):
        super().__init__(*args)
        self.release.update(draft=True, published_at=None, html_url=f'https://github.com/{p.REPO}/releases/tag/{recovery.DRAFT_TAG}')
        for a in self.release['assets']: a['browser_download_url'] = recovery.DRAFT_PREFIX + a['name']
        self.bad_new_url = False; self.url_lag_reads = 0; self.post_publish_patches = 0

    def __call__(self, method, url, **kw):
        if method == 'GET' and url == p.API + '/releases/tags/' + p.TAG and not self.release['draft'] and self.url_lag_reads:
            self.url_lag_reads -= 1
            if self.url_lag_reads == 0: self.canonicalize()
        result = super().__call__(method, url, **kw)
        if method == 'POST' and result[0] == 201:
            asset = self.release['assets'][-1]
            asset['browser_download_url'] = ('https://github.com/' + p.REPO + '/releases/download/untagged-wrong/' if self.bad_new_url else recovery.DRAFT_PREFIX) + asset['name']
        if method == 'PATCH' and json.loads(kw['data']).get('draft') is False:
            self.post_publish_patches += 1
            if not self.url_lag_reads: self.canonicalize()
        return result

    def canonicalize(self):
        for a in self.release['assets']: a['browser_download_url'] = f'https://github.com/{p.REPO}/releases/download/{p.TAG}/' + a['name']


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.plan, old, protected, old_bodies, bodies = fixtures.fixture()
        self.fake = DraftFake(self.plan, old, protected, old_bodies, bodies)
        self.failed = {'status': 'STOPPED_REQUIRES_READ_ONLY_REVIEW', 'reason': 'HIDDEN_STATE_DRIFT',
                       'mutations': [{'label': 'HIDE', 'method': 'PATCH', 'endpoint': f'/releases/{p.RELEASE}', 'state': 'RESPONSE_RECEIVED', 'responseStatus': 200}],
                       'readOnlyFailureSnapshot': p.snapshot(self.fake.release)}
        self.context = {'GITHUB_REPOSITORY': p.REPO, 'GITHUB_REF': p.BRANCH, 'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': '1' * 40, 'RRM_EXPECTED_WORKFLOW_SHA': '1' * 40}

    def runner(self, change=None):
        plan_raw = fixtures.encoded(self.plan)
        original_code = {n: (recovery.ORIGINAL / n).read_bytes() for n in p.CODE_FILES}
        go_raw = fixtures.encoded({'schema': 'rrm113-mac-replacement-go-v1', 'rootGoAfterQa': True, 'planSha256': p.sha(plan_raw), 'sourcePins': self.plan['sourcePins'], 'codeSha256': {n: p.sha(b) for n, b in original_code.items()}})
        new_code = {n: (Path(__file__).parent / n).read_bytes() for n in recovery.RECOVERY_FILES}
        failed_raw = fixtures.encoded(self.failed)
        go = {'schema': 'rrm113-hidden-draft-continuation-go-v1', 'rootRecoveryGo': True, 'failedRunId': recovery.FAILED_RUN,
              'originalPlanSha256': p.sha(plan_raw), 'originalGoSha256': p.sha(go_raw), 'failedLedgerSha256': p.sha(failed_raw),
              'sourcePins': self.plan['sourcePins'], 'draftAssetPrefix': recovery.DRAFT_PREFIX,
              'expectedHiddenSnapshot': copy.deepcopy(self.failed['readOnlyFailureSnapshot']),
              'oldAssetIds': {a['name']: a['id'] for a in self.failed['readOnlyFailureSnapshot']['assets']},
              'expectedPreflightLatestId': p.PROTECTED,
              'allowNewHide': False, 'allowReleaseCreate': False, 'allowTagWrite': False, 'allowMutationRetry': False,
              'codeSha256': {n: p.sha(b) for n, b in new_code.items()}}
        if change: change(go)
        raw = fixtures.encoded(go)
        return recovery.Continuation(plan_raw, go_raw, raw, failed_raw, p.sha(raw), new_code, self.context,
             original_code, self.fake, Path(self.temp.name) / 'receipt.json', sleep=lambda _: None)

    def rejected(self, reason):
        r = self.runner()
        with self.assertRaisesRegex(p.Rejected, reason): r.run()
        return r

    def test_exact_hidden_continuation_has_seventeen_mutations_and_no_hide(self):
        r = self.runner(); result = r.run()
        self.assertEqual(result['status'], 'COMPLETE_CORRECTED_113_STABLE_LATEST')
        self.assertEqual(len(result['mutations']), 17)
        self.assertEqual(sum(m['label'].startswith('DELETE:') for m in result['mutations']), 8)
        self.assertEqual(sum(m['label'].startswith('UPLOAD:') for m in result['mutations']), 8)
        self.assertNotIn('HIDE', [m['label'] for m in result['mutations']])
        self.assertEqual(result['mutations'][-1]['label'], 'REPUBLISH')
        self.assertEqual(len(result['publicDownloads']), 8)
        self.assertTrue(result['protected112Unchanged']); self.assertEqual(result['newHideRequests'], 0)

    def test_root_recovery_go_missing_no_calls(self):
        r = self.runner(lambda g: g.update(rootRecoveryGo=False))
        with self.assertRaisesRegex(p.Rejected, 'EXPLICIT_ROOT_RECOVERY_GO_REQUIRED'): r.run()
        self.assertEqual(self.fake.calls, [])

    def test_prior_extra_mutation_rejected_before_network(self):
        self.failed['mutations'].append({'label': 'DELETE:unexpected'})
        self.rejected('PRIOR_STOP_SCOPE'); self.assertEqual(self.fake.calls, [])

    def test_prior_snapshot_old_id_changed_rejected(self):
        self.failed['readOnlyFailureSnapshot']['assets'][0]['id'] = 9999
        self.rejected('EXACT_HIDDEN_EIGHT_OLD_ASSETS'); self.assertEqual(self.fake.calls, [])

    def test_fresh_old_digest_drift_no_delete(self):
        self.fake.release['assets'][0]['digest'] = 'sha256:' + '0' * 64
        self.rejected('FRESH_HIDDEN_RELEASE_DRIFT'); self.assertEqual(self.fake.writes, [])

    def test_fresh_old_draft_namespace_must_match_exactly(self):
        self.fake.release['assets'][0]['browser_download_url'] = 'https://github.com/' + p.REPO + '/releases/download/untagged-wrong/x'
        self.rejected('FRESH_HIDDEN_RELEASE_DRIFT'); self.assertEqual(self.fake.writes, [])

    def test_public_draft_visible_stops_before_delete(self):
        self.fake.public_draft = True; self.rejected('DRAFT_NOT_ANONYMOUSLY_HIDDEN'); self.assertEqual(self.fake.writes, [])

    def test_wrong_new_draft_url_never_republishes(self):
        self.fake.bad_new_url = True; r = self.rejected('EXACT_PROVIDER_DRAFT_ASSET_URL')
        self.assertNotIn('REPUBLISH', [m['label'] for m in r.ledger['mutations']])
        self.assertTrue(self.fake.release['draft'])

    def test_upload_lost_response_stops_without_retry_or_publish(self):
        self.fake.fail_after_upload = True; r = self.runner()
        with self.assertRaises(OSError): r.run()
        self.assertEqual(len(self.fake.writes), 9); self.assertTrue(r.ledger['uncertainMutation'])
        self.assertTrue(self.fake.release['draft']); self.assertEqual(self.fake.post_publish_patches, 0)

    def test_read_only_url_consistency_lag_no_second_patch(self):
        self.fake.url_lag_reads = 3; result = self.runner().run()
        self.assertEqual(result['status'], 'COMPLETE_CORRECTED_113_STABLE_LATEST')
        self.assertEqual(self.fake.post_publish_patches, 1); self.assertEqual(len(result['postPublishReads']), 3)

    def test_permanent_url_lag_stops_after_bounded_reads_never_repatches(self):
        self.fake.url_lag_reads = 100; r = self.rejected('PUBLIC_READ_CONSISTENCY_TIMEOUT_NO_REPATCH')
        self.assertEqual(len(r.ledger['postPublishReads']), 16); self.assertEqual(self.fake.post_publish_patches, 1)

    def test_workflow_rerun_rejected(self):
        self.context['GITHUB_RUN_ATTEMPT'] = '2'; self.rejected('WORKFLOW_SCOPE'); self.assertEqual(self.fake.calls, [])

    def test_explicit_hide_call_is_always_refused(self):
        r = self.runner()
        with self.assertRaisesRegex(p.Rejected, 'HIDE_RETRY_REFUSED'):
            r.mutate('HIDE', 'PATCH', f'/releases/{p.RELEASE}', {'draft': True, 'make_latest': 'false'})
        self.assertEqual(self.fake.writes, [])


if __name__ == '__main__': unittest.main()

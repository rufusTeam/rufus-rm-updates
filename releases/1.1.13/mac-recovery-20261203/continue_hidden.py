"""One Root-reviewed continuation from the exact hidden release after run47066192735.

No HIDE, create, tag write, S3 write, fallback, rollback or mutation retry.
The original plan/GO/three scripts remain byte-identical.
"""
import copy
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parent
if ROOT.parent.name == 'publication': ORIGINAL = ROOT.parent / 'github'
elif ROOT.parent.name == '1.1.13': ORIGINAL = ROOT.parent / 'mac-replacement-20261203'
else: raise RuntimeError('Unexpected recovery directory')
sys.path.insert(0, str(ORIGINAL))
import replace_mac as original

FAILED_RUN = 47066192735
FAILED_LEDGER_SHA = '09f0859eef4fa7d24b79f724a0aec77886e7f78e0440b5c1251317945e80ace8'
DRAFT_TAG = 'untagged-6b402e049afab497cae3'
DRAFT_PREFIX = f'https://github.com/{original.REPO}/releases/download/{DRAFT_TAG}/'
RECOVERY_FILES = ('continue_hidden.py', 'test_continue_hidden.py')


class Continuation(original.Replacer):
    def __init__(self, plan_raw, go_raw, recovery_raw, failed_raw, recovery_pin, recovery_code,
                 context, original_code, client, receipt, sleep=time.sleep):
        super().__init__(plan_raw, go_raw, {}, context, original_code, client, receipt, sleep)
        self.recovery_raw, self.failed_raw = recovery_raw, failed_raw
        self.recovery_pin, self.recovery_code = recovery_pin, recovery_code
        self.ledger.update(recoveryOfRun=FAILED_RUN, priorHideRequests=1, newHideRequests=0)

    def mutate(self, label, *args, **kwargs):
        original.require(label != 'HIDE', 'HIDE_RETRY_REFUSED')
        return super().mutate(label, *args, **kwargs)

    def check_new(self, release, draft):
        if not draft: return super().check_new(release, False)
        # GitHub changes asset download URLs as well as html_url while draft.
        fixed = copy.deepcopy(release)
        for asset in fixed['assets']:
            original.require(asset['browser_download_url'] == DRAFT_PREFIX + original.urllib.parse.quote(asset['name']), 'EXACT_PROVIDER_DRAFT_ASSET_URL')
            asset['browser_download_url'] = f'https://github.com/{original.REPO}/releases/download/{original.TAG}/' + original.urllib.parse.quote(asset['name'])
        return super().check_new(fixed, True)

    def validate_recovery(self):
        original.require(original.sha(self.recovery_raw) == self.recovery_pin, 'RECOVERY_GO_PIN')
        recovery, failed = json.loads(self.recovery_raw), json.loads(self.failed_raw)
        self.plan, go = json.loads(self.plan_raw), json.loads(self.go_raw)
        original.validate_plan(self.plan)
        original.require(recovery['schema'] == 'rrm113-hidden-draft-continuation-go-v1'
                         and recovery['rootRecoveryGo'] is True and recovery['failedRunId'] == FAILED_RUN,
                         'EXPLICIT_ROOT_RECOVERY_GO_REQUIRED')
        original.require(recovery['originalPlanSha256'] == original.sha(self.plan_raw)
                         and recovery['originalGoSha256'] == original.sha(self.go_raw)
                         and recovery['failedLedgerSha256'] == original.sha(self.failed_raw), 'ORIGINAL_INPUT_PINS')
        original.require(recovery['sourcePins'] == self.plan['sourcePins'] and recovery['draftAssetPrefix'] == DRAFT_PREFIX, 'RECOVERY_SCOPE')
        original.require(recovery['allowNewHide'] is False and recovery['allowReleaseCreate'] is False
                         and recovery['allowTagWrite'] is False and recovery['allowMutationRetry'] is False, 'RECOVERY_PROHIBITIONS')
        original.require(go['schema'] == 'rrm113-mac-replacement-go-v1' and go['rootGoAfterQa'] is True
                         and go['planSha256'] == original.sha(self.plan_raw) and go['sourcePins'] == self.plan['sourcePins'], 'ORIGINAL_GO_SCOPE')
        original.require(set(self.code) == set(original.CODE_FILES) == set(go['codeSha256'])
                         and all(original.sha(b) == go['codeSha256'][n] for n, b in self.code.items()), 'ORIGINAL_CODE_PINS')
        original.require(set(self.recovery_code) == set(RECOVERY_FILES) == set(recovery['codeSha256'])
                         and all(original.sha(b) == recovery['codeSha256'][n] for n, b in self.recovery_code.items()), 'RECOVERY_CODE_PINS')
        # The real CLI enforces the immutable prior ledger; synthetic unit tests pin their exact fixture separately.
        original.require(failed['status'] == 'STOPPED_REQUIRES_READ_ONLY_REVIEW'
                         and failed['reason'] == 'HIDDEN_STATE_DRIFT' and len(failed['mutations']) == 1, 'PRIOR_STOP_SCOPE')
        m = failed['mutations'][0]
        original.require(m['label'] == 'HIDE' and m['method'] == 'PATCH'
                         and m['endpoint'] == f'/releases/{original.RELEASE}' and m['responseStatus'] == 200
                         and m['state'] == 'RESPONSE_RECEIVED', 'ONLY_PRIOR_HIDE_COMPLETED')
        hidden = recovery['expectedHiddenSnapshot']
        original.require(hidden == failed['readOnlyFailureSnapshot'], 'FAILED_SNAPSHOT_PIN')
        expected = copy.deepcopy(self.plan['expectedOldRelease']); expected['draft'] = True
        expected['published_at'] = hidden['published_at']
        for asset in expected['assets']: asset['browser_download_url'] = DRAFT_PREFIX + original.urllib.parse.quote(asset['name'])
        original.require(hidden == expected, 'EXACT_HIDDEN_EIGHT_OLD_ASSETS')
        original.require(recovery['oldAssetIds'] == {a['name']: a['id'] for a in hidden['assets']}, 'OLD_ASSET_IDS_PIN')
        ctx = self.context
        original.require(ctx.get('GITHUB_REPOSITORY') == original.REPO and ctx.get('GITHUB_REF') == original.BRANCH
                         and ctx.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and ctx.get('GITHUB_RUN_ATTEMPT') == '1', 'WORKFLOW_SCOPE')
        original.require(re.fullmatch(r'[0-9a-f]{40}', ctx.get('GITHUB_SHA', ''))
                         and ctx['GITHUB_SHA'] == ctx.get('RRM_EXPECTED_WORKFLOW_SHA'), 'WORKFLOW_COMMIT_PIN')
        return recovery

    def run(self):
        try:
            recovery = self.validate_recovery()
            self.ledger.update(planSha256=original.sha(self.plan_raw), goSha256=original.sha(self.go_raw),
                               recoveryGoSha256=original.sha(self.recovery_raw), failedLedgerSha256=original.sha(self.failed_raw),
                               sourcePins=self.plan['sourcePins'], workflowCommit=self.context['GITHUB_SHA'])
            # Reverify every final body before the first delete.
            for name, descriptor in sorted(original.asset_map(self.plan['macAssets']).items()):
                self.bodies[name] = self.body(self.plan['s3Prefix'] + name, descriptor)
            original.validate_bodies(self.bodies, self.plan)
            self.protected(); self.tag()
            _, hidden = self.get(f'/releases/{original.RELEASE}')
            actual, expected = original.snapshot(hidden), copy.deepcopy(recovery['expectedHiddenSnapshot'])
            expected['published_at'] = actual['published_at']
            original.require(actual == expected, 'FRESH_HIDDEN_RELEASE_DRIFT')
            anon_status, _ = self.get('/releases/tags/' + original.TAG, auth=False, allowed=(200, 404))
            original.require(anon_status == 404, 'DRAFT_NOT_ANONYMOUSLY_HIDDEN')
            _, latest = self.get('/releases/latest', auth=False)
            original.require(latest['id'] == recovery['expectedPreflightLatestId'] and latest['draft'] is False, 'PREFLIGHT_LATEST_DRIFT')
            for asset in hidden['assets']:
                self.body(original.API + f"/releases/assets/{asset['id']}",
                          {'bytes': asset['size'], 'sha256': asset['digest'].removeprefix('sha256:')}, auth=True)
            self.ledger['hiddenVerified'] = True; self.step('EXACT_EXISTING_DRAFT_AND_ALL_BODIES_VERIFIED_NO_HIDE')
            for name, asset in sorted(original.asset_map(self.plan['expectedOldRelease']['assets']).items()):
                self.mutate('DELETE:' + name, 'DELETE', f"/releases/assets/{asset['id']}")
            self.ledger['oldAssetsDeleted'] = True
            names = sorted(original.ASSET_NAMES - {'latest-mac.yml'}) + ['latest-mac.yml']
            for name in names:
                asset = self.mutate('UPLOAD:' + name, 'POST', f'/releases/{original.RELEASE}/assets?name=' + original.urllib.parse.quote(name, safe=''), self.bodies[name], binary=True)
                original.require(asset['name'] == name and type(asset['id']) is int and asset['id'] not in self.new_ids.values(), 'UPLOAD_RESPONSE')
                self.new_ids[name] = asset['id']
                self.body(original.API + f"/releases/assets/{asset['id']}", original.asset_map(self.plan['macAssets'])[name], auth=True)
                self.step('DRAFT_DOWNLOAD_VERIFIED', name=name, id=asset['id'])
            _, draft = self.get(f'/releases/{original.RELEASE}'); self.check_new(draft, True)
            self.protected(); self.tag()
            self.ledger['draftDownloadsVerified'] = 8; self.persist()
            self.mutate('REPUBLISH', 'PATCH', f'/releases/{original.RELEASE}',
                        {'draft': False, 'prerelease': False, 'make_latest': 'true', 'body': self.plan['releaseNotes']})
            # Publication can briefly expose the old URL namespace; only GETs may repeat.
            self.ledger['postPublishReads'] = []
            published = None
            for attempt in range(16):
                _, latest = self.get('/releases/latest', auth=False)
                status, candidate = self.get('/releases/tags/' + original.TAG, auth=False, allowed=(200, 404))
                row = {'latestId': latest['id'], 'tagStatus': status}; self.ledger['postPublishReads'].append(row)
                if status == 200:
                    # Check all identity/hash/state fields immediately; tolerate only the exact old draft namespace.
                    fixed = copy.deepcopy(candidate); urls_canonical = True
                    for asset in fixed['assets']:
                        canonical = f'https://github.com/{original.REPO}/releases/download/{original.TAG}/' + original.urllib.parse.quote(asset['name'])
                        if asset['browser_download_url'] == DRAFT_PREFIX + original.urllib.parse.quote(asset['name']):
                            urls_canonical = False; asset['browser_download_url'] = canonical
                        else: original.require(asset['browser_download_url'] == canonical, 'UNEXPECTED_PUBLISHED_ASSET_URL')
                    super().check_new(fixed, False)
                    if latest['id'] == original.RELEASE and urls_canonical:
                        published = candidate; break
                if attempt < 15: self.sleep(2)
            original.require(published is not None, 'PUBLIC_READ_CONSISTENCY_TIMEOUT_NO_REPATCH')
            assets = self.check_new(published, False); verified = []
            for name, asset in sorted(assets.items()):
                descriptor = original.asset_map(self.plan['macAssets'])[name]
                self.body(asset['browser_download_url'], descriptor)
                verified.append({'id': asset['id'], **descriptor})
            self.protected(); self.tag()
            self.ledger.update(status='COMPLETE_CORRECTED_113_STABLE_LATEST', finalRelease=original.snapshot(published),
                               publicDownloads=verified, protected112Unchanged=True, boundedContinuation=True)
            return self.ledger
        except Exception as error:
            self.ledger.update(status='STOPPED_REQUIRES_READ_ONLY_REVIEW', reason=str(error) if isinstance(error, original.Rejected) else 'UNEXPECTED_RUNTIME_ERROR', uncertainMutation=self.inflight)
            if self.ledger['mutations']:
                try:
                    _, actual = self.get(f'/releases/{original.RELEASE}'); self.ledger['readOnlyFailureSnapshot'] = original.snapshot(actual)
                except Exception: self.ledger['failureReadback'] = 'UNAVAILABLE'
            raise
        finally: self.persist()


def main():
    original.require(sys.argv[1:] == ['--execute-reviewed-continuation'], 'EXPLICIT_CONTINUATION_ONLY')
    plan_raw, go_raw = (ORIGINAL / 'replacement-plan.json').read_bytes(), (ORIGINAL / 'replacement-go.json').read_bytes()
    failed_raw = (ROOT / 'failed-ledger.json').read_bytes()
    original.require(original.sha(failed_raw) == FAILED_LEDGER_SHA, 'IMMUTABLE_PRIOR_LEDGER_PIN')
    plan = json.loads(plan_raw)
    client = original.HTTPClient(os.environ.get('GITHUB_TOKEN', ''), [a['id'] for a in plan['expectedOldRelease']['assets']])
    Continuation(plan_raw, go_raw, (ROOT / 'continuation-go.json').read_bytes(), failed_raw,
                 os.environ.get('RRM_CONTINUATION_GO_SHA256'), {n: (ROOT / n).read_bytes() for n in RECOVERY_FILES},
                 dict(os.environ), {n: (ORIGINAL / n).read_bytes() for n in original.CODE_FILES}, client,
                 ROOT / 'continuation-receipt.json').run()


if __name__ == '__main__': main()

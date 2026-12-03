"""One reviewed replacement of the eight Mac assets in existing release 467024919.

No create-release, tag move, S3 write, Windows write, automatic retry or rollback.
Only --execute-reviewed can reach the network. Root must supply final QA/GO pins.
"""
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from mac_contract import ASSET_NAMES, VERSION, Rejected, asset_content_type, asset_map, require, sha, validate_bodies

ROOT = Path(__file__).resolve().parent
REPO = 'rufusTeam/rufus-rm-updates'
API = 'https://api.github.com/repos/' + REPO
UPLOADS = 'https://uploads.github.com/repos/' + REPO
RELEASE = 467024919
PROTECTED = 465243934
TAG = 'v1.1.13'
TAG_TARGET = '9a65a6a1803a7c24177ba44f90956356e0377cd5'
BRANCH = 'refs/heads/codex/rrm1113-mac-replace-20261203'
CODE_FILES = ('mac_contract.py', 'replace_mac.py', 'test_replace_mac.py')
HEX = r'[0-9a-f]{64}'


def snapshot(release):
    fields = ('id', 'name', 'draft', 'prerelease', 'immutable', 'target_commitish', 'published_at', 'body')
    out = {k: release.get(k) for k in fields}
    out['tag'] = release.get('tag_name', release.get('tag'))
    out['assets'] = sorted(({
        'id': a['id'], 'name': a['name'], 'bytes': a.get('size', a.get('bytes')),
        'digest': a['digest'], 'state': a.get('state', 'uploaded'),
        'content_type': a.get('content_type'), 'browser_download_url': a['browser_download_url'],
    } for a in release['assets']), key=lambda a: a['id'])
    return out


def validate_plan(plan, accepted=True):
    require(plan['schema'] == 'rrm113-mac-existing-release-replacement-v1', 'PLAN_SCHEMA')
    require(plan['repository'] == REPO and plan['version'] == VERSION and plan['releaseId'] == RELEASE and plan['tag'] == TAG, 'RELEASE_SCOPE')
    require(plan['operation'] == 'hideReplaceEightMacAssetsAndRepublishSameRelease' and plan['tagTarget'] == TAG_TARGET, 'OPERATION_SCOPE')
    old = plan['expectedOldRelease']
    require(old['id'] == RELEASE and old['tag'] == TAG and old['draft'] is False and old['prerelease'] is False and old['immutable'] is False, 'OLD_RELEASE_STATE')
    require(old['target_commitish'] == TAG_TARGET and set(asset_map(old['assets'])) == ASSET_NAMES and len(old['assets']) == 8, 'OLD_EIGHT_MAC_ASSETS')
    require(len({a['id'] for a in old['assets']}) == 8, 'OLD_ASSET_IDS')
    protected = plan['protectedRelease']
    require(protected['id'] == PROTECTED and protected['tag'] == 'v1.1.12' and len(protected['assets']) == 14, 'PROTECTED_RELEASE')
    require(protected['draft'] is False and protected['prerelease'] is False, 'PROTECTED_STATE')
    require(set(plan['sourcePins']) == {'electron', 'rrm', 'backend'} and all(re.fullmatch(r'[0-9a-f]{40}', v or '') for v in plan['sourcePins'].values()), 'SOURCE_PINS')
    prefix = 'https://rufus-electron-app-downloads.s3.us-east-1.amazonaws.com/releases/1.1.13/mac-20261203-' + plan['sourcePins']['electron'][:7] + '/'
    require(plan['s3Prefix'] == prefix, 'SOURCE_PINNED_S3_PREFIX')
    new = asset_map(plan['macAssets'])
    require(len(new) == 8 and set(new) == ASSET_NAMES, 'NEW_EIGHT_MAC_ASSETS')
    for a in new.values():
        require(type(a['bytes']) is int and 0 < a['bytes'] <= 256 * 1024 * 1024 and re.fullmatch(HEX, a['sha256']), 'ASSET_DESCRIPTOR')
    require(isinstance(plan['releaseNotes'], str) and plan['releaseNotes'].startswith('# RUFUS Race Manager 1.1.13\n') and len(plan['releaseNotes']) < 20000, 'NOTES_SCOPE')
    for flag in ('macQaAccepted', 'packageQaAccepted', 'webQaAccepted', 'productionFeatureQaAccepted', 'phoneValidationQaAccepted', 'legacyParticipantSaveQaAccepted', 'groupConfigurationQaAccepted', 'rootGo'):
        require(type(plan[flag]) is bool, 'QA_BOOLEAN')
        if accepted:
            require(plan[flag] is True, 'QA_AND_GO_REQUIRED')
    proof = plan['backupProof']
    require(proof['status'] == 'PASS' and re.fullmatch(HEX, proof['receiptSha256']) and len(proof['githubAssets']) == 8, 'BACKUP_PROOF')
    require({a['name']: (a['id'], a['bytes'], a['sha256']) for a in proof['githubAssets']} ==
            {a['name']: (a['id'], a['bytes'], a['digest'].removeprefix('sha256:')) for a in old['assets']}, 'BACKUP_BODY_DESCRIPTORS')
    qa = plan['qaProof']
    require(qa['sourcePins'] == plan['sourcePins'], 'QA_PROOF_SOURCE')
    packages = qa['packageChecks']
    require(len(packages) == 2 and {p['architecture'] for p in packages} == {'arm64', 'x64'}, 'QA_BOTH_PACKAGES')
    for package in packages:
        require(package['sourceCommit'] == plan['sourcePins']['electron'] and package['version'] == VERSION
                and package['environment'] == 'production', 'QA_PACKAGE_PROVENANCE')
        require(all(package.get(k) is True for k in ('signedNotarizedStapledGatekeeper', 'completeBackendStartup',
                    'nativePendingBodyReopenWithoutNetwork')), 'QA_PACKAGE_GATES')
        require(re.fullmatch(HEX, package['receiptSha256']), 'QA_PACKAGE_RECEIPT')
    visual = qa['nativeVisual']
    require(visual['architecture'] in {'arm64', 'x64'} and visual['sourceCommit'] == plan['sourcePins']['electron']
            and visual['version'] == VERSION and visual['environment'] == 'production'
            and visual['status'] == 'PASS' and re.fullmatch(HEX, visual['receiptSha256']), 'QA_NATIVE_VISUAL')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_kw):
        return None


class HTTPClient:
    """No retries; tokens never leave GitHub API/upload hosts."""
    def __init__(self, token, old_ids):
        self.token, self.old_ids = token, set(old_ids)
        self.opener = urllib.request.build_opener(NoRedirect())

    def __call__(self, method, url, data=None, auth=False, binary=False, redirects=0):
        p = urllib.parse.urlparse(url)
        require(p.scheme == 'https' and not p.username and not p.password, 'HTTPS_ONLY')
        require(method in ('GET', 'POST', 'PATCH', 'DELETE'), 'METHOD_SCOPE')
        if method != 'GET':
            allowed = (method == 'PATCH' and url == API + f'/releases/{RELEASE}') or (
                method == 'DELETE' and url in {API + f'/releases/assets/{a}' for a in self.old_ids}) or (
                method == 'POST' and url in {UPLOADS + f'/releases/{RELEASE}/assets?name=' + urllib.parse.quote(n, safe='') for n in ASSET_NAMES})
            require(allowed, 'MUTATION_ENDPOINT_SCOPE')
        if auth:
            require(p.hostname in ('api.github.com', 'uploads.github.com') and self.token, 'TOKEN_DESTINATION')
        headers = {'User-Agent': 'rufus-reviewed-mac-replacement', 'Accept': 'application/octet-stream' if binary and method == 'GET' else 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28', 'Cache-Control': 'no-cache'}
        if auth:
            headers['Authorization'] = 'Bearer ' + self.token
        if data is not None:
            name = urllib.parse.parse_qs(p.query).get('name', [None])[0]
            headers['Content-Type'] = asset_content_type(name) if binary and method == 'POST' else 'application/json'
            headers['Content-Length'] = str(len(data))
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            response = self.opener.open(req, timeout=180)
        except urllib.error.HTTPError as error:
            response = error
        if response.code in (301, 302, 303, 307, 308):
            require(method == 'GET' and binary and redirects < 3, 'REDIRECT_SCOPE')
            location = response.headers.get('Location', '')
            target = urllib.parse.urlparse(location)
            require(target.scheme == 'https' and target.hostname in ('release-assets.githubusercontent.com', 'objects.githubusercontent.com'), 'REDIRECT_DESTINATION')
            return self('GET', location, auth=False, binary=True, redirects=redirects + 1)
        body = response.read(256 * 1024 * 1024 + 1)
        require(len(body) <= 256 * 1024 * 1024, 'HTTP_BODY_TOO_LARGE')
        return response.code, body, dict(response.headers)


class Replacer:
    def __init__(self, plan_raw, go_raw, pins, context, code, client, receipt, sleep=time.sleep):
        self.plan_raw, self.go_raw, self.pins, self.context, self.code = plan_raw, go_raw, pins, context, code
        self.client, self.path, self.sleep = client, Path(receipt), sleep
        self.plan, self.bodies, self.new_ids = None, {}, {}
        self.inflight = False
        self.ledger = {'status': 'STARTED', 'version': VERSION, 'releaseId': RELEASE, 'mutations': [], 'steps': [], 'mutationRetries': 0, 'creates': 0, 'tagWrites': 0, 's3Writes': 0, 'windowsWrites': 0}

    def persist(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        with tmp.open('w') as f:
            json.dump(self.ledger, f, indent=2)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        tmp.replace(self.path)

    def step(self, step_name, **detail):
        self.ledger['steps'].append({'step': step_name, **detail}); self.persist()

    def get(self, suffix, auth=True, allowed=(200,)):
        status, body, _ = self.client('GET', API + suffix, auth=auth)
        require(status in allowed, 'READ_HTTP_' + str(status))
        return status, json.loads(body) if body else None

    def body(self, url, expected, auth=False):
        status, body, _ = self.client('GET', url, auth=auth, binary=True)
        require(status == 200 and len(body) == expected['bytes'] and sha(body) == expected['sha256'], 'FULL_BODY_SIZE_OR_HASH')
        return body

    def mutate(self, label, method, suffix, payload=None, binary=False):
        require(label not in {m['label'] for m in self.ledger['mutations']}, 'MUTATION_RETRY_REFUSED')
        url = (UPLOADS if binary else API) + suffix
        if label == 'HIDE':
            require(method == 'PATCH' and suffix == f'/releases/{RELEASE}' and payload == {'draft': True, 'make_latest': 'false'}, 'HIDE_SCOPE')
        elif label.startswith('DELETE:'):
            old = asset_map(self.plan['expectedOldRelease']['assets'])[label.removeprefix('DELETE:')]
            require(method == 'DELETE' and suffix == f"/releases/assets/{old['id']}" and payload is None and self.ledger.get('hiddenVerified') is True, 'DELETE_SCOPE')
        elif label.startswith('UPLOAD:'):
            name = label.removeprefix('UPLOAD:')
            require(method == 'POST' and binary and name in ASSET_NAMES and suffix == f'/releases/{RELEASE}/assets?name=' + urllib.parse.quote(name, safe='') and payload == self.bodies[name] and self.ledger.get('oldAssetsDeleted') is True, 'UPLOAD_SCOPE')
        elif label == 'REPUBLISH':
            require(method == 'PATCH' and suffix == f'/releases/{RELEASE}' and self.ledger.get('draftDownloadsVerified') == 8 and payload == {'draft': False, 'prerelease': False, 'make_latest': 'true', 'body': self.plan['releaseNotes']}, 'REPUBLISH_SCOPE')
        else:
            raise Rejected('UNKNOWN_MUTATION')
        data = payload if binary else (json.dumps(payload, separators=(',', ':')).encode() if payload is not None else None)
        row = {'label': label, 'method': method, 'endpoint': suffix, 'state': 'REQUEST_PREPARED', 'bodySha256': sha(data or b'')}
        self.ledger['mutations'].append(row); self.inflight = True; self.persist()
        status, body, _ = self.client(method, url, data=data, auth=True, binary=binary)
        row.update(responseStatus=status, state='RESPONSE_RECEIVED'); self.persist()
        require(status == (204 if method == 'DELETE' else 201 if method == 'POST' else 200), 'MUTATION_HTTP_' + str(status))
        result = json.loads(body) if body else None
        self.inflight = False
        return result

    def protected(self):
        _, r = self.get(f'/releases/{PROTECTED}')
        require(snapshot(r) == self.plan['protectedRelease'], 'PROTECTED_112_DRIFT')

    def tag(self):
        _, r = self.get('/git/ref/tags/' + TAG)
        require(r.get('ref') == 'refs/tags/' + TAG and r.get('object') == {'sha': TAG_TARGET, 'type': 'commit', 'url': API + '/git/commits/' + TAG_TARGET}, 'TAG_TARGET_DRIFT')

    def check_new(self, release, draft):
        require(release['id'] == RELEASE and release['tag_name'] == TAG and release['draft'] is draft and release['prerelease'] is False and release['immutable'] is False and release['target_commitish'] == TAG_TARGET, 'NEW_RELEASE_STATE')
        assets = asset_map(release['assets']); require(set(assets) == ASSET_NAMES and len(assets) == 8, 'NEW_ASSET_SET')
        old_ids = {a['id'] for a in self.plan['expectedOldRelease']['assets']}
        for name, a in assets.items():
            expected = asset_map(self.plan['macAssets'])[name]
            require(a['id'] == self.new_ids.get(name) and a['id'] not in old_ids and a['size'] == expected['bytes'] and a['digest'] == 'sha256:' + expected['sha256'] and a['state'] == 'uploaded' and a['browser_download_url'] == f'https://github.com/{REPO}/releases/download/{TAG}/' + urllib.parse.quote(name), 'NEW_ASSET_DRIFT')
        if not draft:
            require(release['body'].replace('\r\n', '\n') == self.plan['releaseNotes'], 'NOTES_DRIFT')
        return assets

    def run(self):
        try:
            require(self.plan_raw and sha(self.plan_raw) == self.pins['plan'] and self.go_raw and sha(self.go_raw) == self.pins['go'], 'PLAN_GO_PIN')
            self.plan, go = json.loads(self.plan_raw), json.loads(self.go_raw)
            validate_plan(self.plan)
            require(go['schema'] == 'rrm113-mac-replacement-go-v1' and go['rootGoAfterQa'] is True and go['planSha256'] == sha(self.plan_raw) and go['sourcePins'] == self.plan['sourcePins'], 'GO_SCOPE')
            require(set(self.code) == set(CODE_FILES) == set(go['codeSha256']), 'CODE_SET')
            require(all(sha(body) == go['codeSha256'][name] == self.pins[name] for name, body in self.code.items()), 'CODE_PIN')
            ctx = self.context
            require(ctx.get('GITHUB_REPOSITORY') == REPO and ctx.get('GITHUB_REF') == BRANCH and ctx.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and ctx.get('GITHUB_RUN_ATTEMPT') == '1', 'WORKFLOW_SCOPE')
            require(re.fullmatch(r'[0-9a-f]{40}', ctx.get('GITHUB_SHA', '')) and ctx['GITHUB_SHA'] == ctx.get('RRM_EXPECTED_WORKFLOW_SHA'), 'WORKFLOW_COMMIT_PIN')
            self.ledger.update(planSha256=sha(self.plan_raw), goSha256=sha(self.go_raw), sourcePins=self.plan['sourcePins'], workflowCommit=ctx['GITHUB_SHA'])
            for name, descriptor in sorted(asset_map(self.plan['macAssets']).items()):
                self.bodies[name] = self.body(self.plan['s3Prefix'] + name, descriptor)
            validate_bodies(self.bodies, self.plan)
            self.protected(); self.tag()
            _, old = self.get(f'/releases/{RELEASE}')
            require(snapshot(old) == self.plan['expectedOldRelease'], 'OLD_RELEASE_DRIFT')
            _, latest = self.get('/releases/latest'); require(latest['id'] == RELEASE, 'LATEST_BASELINE_DRIFT')
            for a in old['assets']:
                self.body(API + f"/releases/assets/{a['id']}", {'bytes': a['size'], 'sha256': a['digest'].removeprefix('sha256:')}, auth=True)
            self.step('ALL_FINAL_BODIES_AND_OLD_BACKUPS_VERIFIED')
            self.mutate('HIDE', 'PATCH', f'/releases/{RELEASE}', {'draft': True, 'make_latest': 'false'})
            _, hidden = self.get(f'/releases/{RELEASE}')
            expected_hidden = dict(self.plan['expectedOldRelease'], draft=True)
            observed = snapshot(hidden)
            # Providers may clear published_at or use an untagged URL while draft.
            expected_hidden['published_at'] = observed['published_at']
            require(observed == expected_hidden, 'HIDDEN_STATE_DRIFT')
            for attempt in range(6):
                anon_status, _ = self.get('/releases/tags/' + TAG, auth=False, allowed=(200, 404))
                if anon_status == 404: break
                if attempt < 5: self.sleep(2)
            require(anon_status == 404, 'PUBLIC_RELEASE_NOT_HIDDEN')
            self.ledger['hiddenVerified'] = True; self.step('HIDDEN_CONFIRMED')
            for name, a in sorted(asset_map(self.plan['expectedOldRelease']['assets']).items()):
                self.mutate('DELETE:' + name, 'DELETE', f"/releases/assets/{a['id']}")
            self.ledger['oldAssetsDeleted'] = True
            names = sorted(ASSET_NAMES - {'latest-mac.yml'}) + ['latest-mac.yml']
            for name in names:
                a = self.mutate('UPLOAD:' + name, 'POST', f'/releases/{RELEASE}/assets?name=' + urllib.parse.quote(name, safe=''), self.bodies[name], binary=True)
                require(a['name'] == name and type(a['id']) is int and a['id'] not in self.new_ids.values(), 'UPLOAD_RESPONSE')
                self.new_ids[name] = a['id']
                self.body(API + f"/releases/assets/{a['id']}", asset_map(self.plan['macAssets'])[name], auth=True)
                self.step('DRAFT_DOWNLOAD_VERIFIED', name=name, id=a['id'])
            _, draft = self.get(f'/releases/{RELEASE}'); self.check_new(draft, True)
            self.protected(); self.tag()
            self.ledger['draftDownloadsVerified'] = 8; self.persist()
            self.mutate('REPUBLISH', 'PATCH', f'/releases/{RELEASE}', {'draft': False, 'prerelease': False, 'make_latest': 'true', 'body': self.plan['releaseNotes']})
            self.ledger['latestReads'] = []
            for attempt in range(6):
                _, latest = self.get('/releases/latest', auth=False)
                self.ledger['latestReads'].append(latest['id'])
                if latest['id'] == RELEASE: break
                if attempt < 5: self.sleep(2)
            require(latest['id'] == RELEASE, 'LATEST_NOT_OBSERVED_NO_REPATCH')
            _, published = self.get('/releases/tags/' + TAG, auth=False)
            assets = self.check_new(published, False)
            verified = []
            for name, a in sorted(assets.items()):
                expected = asset_map(self.plan['macAssets'])[name]
                self.body(a['browser_download_url'], expected)
                verified.append({'id': a['id'], 'name': name, **expected})
            self.protected(); self.tag()
            self.ledger.update(status='COMPLETE_CORRECTED_113_STABLE_LATEST', finalRelease=snapshot(published), publicDownloads=verified, protected112Unchanged=True)
            return self.ledger
        except Exception as error:
            self.ledger.update(status='STOPPED_REQUIRES_READ_ONLY_REVIEW', reason=str(error) if isinstance(error, Rejected) else 'UNEXPECTED_RUNTIME_ERROR', uncertainMutation=self.inflight)
            if self.ledger['mutations']:
                try:
                    _, actual = self.get(f'/releases/{RELEASE}')
                    self.ledger['readOnlyFailureSnapshot'] = snapshot(actual)
                except Exception:
                    self.ledger['failureReadback'] = 'UNAVAILABLE'
            raise
        finally:
            self.persist()


def main():
    require(sys.argv[1:] == ['--execute-reviewed'], 'EXPLICIT_EXECUTION_REQUIRED')
    pins = {k: os.environ.get(env) for k, env in [('plan', 'RRM_REPLACE_PLAN_SHA256'), ('go', 'RRM_REPLACE_GO_SHA256'), ('mac_contract.py', 'RRM_REPLACE_CONTRACT_SHA256'), ('replace_mac.py', 'RRM_REPLACE_SCRIPT_SHA256'), ('test_replace_mac.py', 'RRM_REPLACE_TESTS_SHA256')]}
    plan_raw, go_raw = (ROOT / 'replacement-plan.json').read_bytes(), (ROOT / 'replacement-go.json').read_bytes()
    plan = json.loads(plan_raw)
    client = HTTPClient(os.environ.get('GITHUB_TOKEN', ''), [a['id'] for a in plan['expectedOldRelease']['assets']])
    Replacer(plan_raw, go_raw, pins, dict(os.environ), {n: (ROOT / n).read_bytes() for n in CODE_FILES}, client, ROOT / 'replacement-receipt.json').run()


if __name__ == '__main__':
    main()

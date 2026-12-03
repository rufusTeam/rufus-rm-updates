import base64
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import urllib.error
import urllib.parse

import replace_mac as p


def encoded(value):
    return json.dumps(value, separators=(',', ':')).encode()


def asset(name, body, aid):
    return {'id': aid, 'name': name, 'size': len(body), 'digest': 'sha256:' + p.sha(body), 'state': 'uploaded', 'content_type': p.asset_content_type(name), 'browser_download_url': f'https://github.com/{p.REPO}/releases/download/v1.1.13/' + urllib.parse.quote(name)}


def fixture():
    pins_source = {'electron': 'a' * 40, 'rrm': 'b' * 40, 'backend': 'c' * 40}
    names = sorted(p.ASSET_NAMES)
    bodies = {n: ('new:' + n).encode() for n in names if n.endswith(('.dmg', '.blockmap'))}
    feed = 'version: 1.1.13\nfiles:\n'
    for arch in ('arm64', 'x64'):
        n = f'RUFUS-Race-Manager-1.1.13-{arch}.dmg'; digest = base64.b64encode(hashlib.sha512(bodies[n]).digest()).decode()
        feed += f'  - url: {n}\n    sha512: {digest}\n    size: {len(bodies[n])}\n'
    feed += f"path: {n}\nsha512: {digest}\nreleaseDate: '2026-12-03T10:00:00Z'\n"
    notes = '# RUFUS Race Manager 1.1.13\n\nImproved legacy group compatibility.\n'
    bodies['latest-mac.yml'] = feed.encode()
    bodies['RELEASE-NOTES-1.1.13-MAC-EN.md'] = notes.encode()
    desc = lambda: [{'name': n, 'bytes': len(b), 'sha256': p.sha(b)} for n, b in sorted(bodies.items())]
    manifest = {'version': p.VERSION, 'environment': 'production', 'buildSources': pins_source, 'macQaAccepted': True, 'artifacts': desc()[:0]}
    manifest['artifacts'] = [{'name': n, 'bytes': len(bodies[n]), 'sha256': p.sha(bodies[n])} for n in sorted(bodies) if n.endswith(('.dmg', '.blockmap'))]
    manifest['packageChecks'] = [{'architecture': a, 'sourceCommit': pins_source['electron'], 'environment': 'production', 'version': p.VERSION, 'signedNotarizedStapledGatekeeper': True, 'completeBackendStartup': True, 'nativePendingBodyReopenWithoutNetwork': True} for a in ('arm64', 'x64')]
    bodies['RELEASE-SOURCES-1.1.13-MAC.json'] = encoded(manifest)
    bodies['SHA256SUMS-MAC.txt'] = ''.join(p.sha(b) + '  ' + n + '\n' for n, b in sorted(bodies.items())).encode()
    old_bodies = {n: ('old:' + n).encode() for n in names}
    old = {'id': p.RELEASE, 'tag_name': p.TAG, 'name': 'RUFUS Race Manager 1.1.13', 'draft': False, 'prerelease': False, 'immutable': False, 'target_commitish': p.TAG_TARGET, 'published_at': '2026-12-02T23:34:28Z', 'body': 'Old release notes\r\n', 'html_url': f'https://github.com/{p.REPO}/releases/tag/{p.TAG}', 'assets': [asset(n, old_bodies[n], 10 + i) for i, n in enumerate(names)]}
    protected = copy.deepcopy(old); protected.update(id=p.PROTECTED, tag_name='v1.1.12', name='RUFUS 1.1.12', body='Protected Windows and Mac')
    protected['assets'] = [asset('protected-' + str(i), b'p', 200 + i) for i in range(14)]
    plan = {'schema': 'rrm113-mac-existing-release-replacement-v1', 'repository': p.REPO, 'version': p.VERSION, 'tag': p.TAG, 'releaseId': p.RELEASE, 'operation': 'hideReplaceEightMacAssetsAndRepublishSameRelease', 'tagTarget': p.TAG_TARGET, 'expectedOldRelease': p.snapshot(old), 'protectedRelease': p.snapshot(protected), 'sourcePins': pins_source, 's3Prefix': 'https://rufus-electron-app-downloads.s3.us-east-1.amazonaws.com/releases/1.1.13/mac-20261203-aaaaaaa/', 'macAssets': desc(), 'releaseNotes': notes}
    for f in ('macQaAccepted', 'packageQaAccepted', 'webQaAccepted', 'productionFeatureQaAccepted', 'phoneValidationQaAccepted', 'legacyParticipantSaveQaAccepted', 'groupConfigurationQaAccepted', 'rootGo'): plan[f] = True
    plan['backupProof'] = {'status': 'PASS', 'receiptSha256': 'd' * 64, 'githubAssets': [{'name': n, 'id': 10 + i, 'bytes': len(old_bodies[n]), 'sha256': p.sha(old_bodies[n])} for i, n in enumerate(names)]}
    plan['qaProof'] = {'sourcePins': pins_source, 'packageChecks': [{**package, 'receiptSha256': 'e' * 64} for package in manifest['packageChecks']], 'nativeVisual': {'architecture': 'arm64', 'sourceCommit': pins_source['electron'], 'version': p.VERSION, 'environment': 'production', 'status': 'PASS', 'receiptSha256': 'f' * 64}}
    return plan, old, protected, old_bodies, bodies


class Fake:
    def __init__(self, plan, old, protected, old_bodies, bodies):
        self.plan, self.release, self.protected = plan, copy.deepcopy(old), copy.deepcopy(protected)
        self.bodies = {a['id']: old_bodies[a['name']] for a in old['assets']}
        self.source = bodies
        self.calls, self.writes = [], []
        self.fail_delete = False; self.fail_upload = False; self.public_draft = False; self.stale_latest = False
        self.bad_source = False; self.fail_after_upload = False; self.fail_hide = False

    def __call__(self, method, url, data=None, auth=False, binary=False):
        self.calls.append((method, url, auth, binary))
        suffix = url.removeprefix(p.API)
        if method != 'GET': self.writes.append((method, suffix, data))
        if method == 'GET':
            if url.startswith(self.plan['s3Prefix']):
                name = url.removeprefix(self.plan['s3Prefix']); b = self.source[name]
                return 200, b + (b'bad' if self.bad_source else b''), {}
            if suffix == f'/releases/{p.RELEASE}': return 200, encoded(self.release), {}
            if suffix == f'/releases/{p.PROTECTED}': return 200, encoded(self.protected), {}
            if suffix == '/releases/latest':
                r = self.protected if self.release['draft'] or self.stale_latest else self.release
                return 200, encoded(r), {}
            if suffix == '/git/ref/tags/' + p.TAG:
                return 200, encoded({'ref': 'refs/tags/' + p.TAG, 'object': {'sha': p.TAG_TARGET, 'type': 'commit', 'url': p.API + '/git/commits/' + p.TAG_TARGET}}), {}
            if suffix == '/releases/tags/' + p.TAG:
                if self.release['draft'] and not auth and not self.public_draft: return 404, b'{}', {}
                return 200, encoded(self.release), {}
            if suffix.startswith('/releases/assets/'):
                return 200, self.bodies[int(suffix.rsplit('/', 1)[1])], {}
            for a in self.release['assets']:
                if a['browser_download_url'] == url: return 200, self.bodies[a['id']], {}
        elif method == 'PATCH':
            patch = json.loads(data)
            if patch.get('draft') and self.fail_hide: return 200, encoded(self.release), {}
            for k, v in patch.items():
                if k != 'make_latest': self.release[k] = v
            if self.release['draft']: self.release.update(published_at=None, html_url=f'https://github.com/{p.REPO}/releases/tag/untagged-valid')
            else: self.release['html_url'] = f'https://github.com/{p.REPO}/releases/tag/{p.TAG}'
            return 200, encoded(self.release), {}
        elif method == 'DELETE':
            if self.fail_delete: return 500, b'{}', {}
            aid = int(suffix.rsplit('/', 1)[1]); self.release['assets'] = [a for a in self.release['assets'] if a['id'] != aid]
            return 204, b'', {}
        elif method == 'POST':
            if self.fail_upload: return 422, b'{}', {}
            name = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)['name'][0]
            a = asset(name, data, 1000 + len(self.release['assets'])); self.release['assets'].append(a); self.bodies[a['id']] = data
            if self.fail_after_upload: raise OSError('synthetic disconnect after accepted upload')
            return 201, encoded(a), {}
        raise AssertionError((method, url))


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.plan, old, protected, old_bodies, bodies = fixture()
        self.fake = Fake(self.plan, old, protected, old_bodies, bodies)
        self.context = {'GITHUB_REPOSITORY': p.REPO, 'GITHUB_REF': p.BRANCH, 'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': '1' * 40, 'RRM_EXPECTED_WORKFLOW_SHA': '1' * 40}

    def runner(self, change_go=None):
        raw = encoded(self.plan); code = {n: (Path(__file__).parent / n).read_bytes() for n in p.CODE_FILES}
        go = {'schema': 'rrm113-mac-replacement-go-v1', 'rootGoAfterQa': True, 'planSha256': p.sha(raw), 'sourcePins': self.plan['sourcePins'], 'codeSha256': {n: p.sha(b) for n, b in code.items()}}
        if change_go: change_go(go)
        go_raw = encoded(go); pins = {'plan': p.sha(raw), 'go': p.sha(go_raw), **go['codeSha256']}
        return p.Replacer(raw, go_raw, pins, self.context, code, self.fake, Path(self.temp.name) / 'receipt.json', sleep=lambda _: None)

    def rejected(self, reason):
        r = self.runner()
        with self.assertRaisesRegex(p.Rejected, reason): r.run()
        return r

    def test_complete_replacement_hides_first_and_republishes_once(self):
        r = self.runner(); receipt = r.run()
        self.assertEqual(receipt['status'], 'COMPLETE_CORRECTED_113_STABLE_LATEST')
        labels = [m['label'] for m in receipt['mutations']]
        self.assertEqual(labels[0], 'HIDE'); self.assertEqual(labels[-1], 'REPUBLISH')
        self.assertEqual(len([s for s in labels if s.startswith('DELETE:')]), 8)
        self.assertEqual(len([s for s in labels if s.startswith('UPLOAD:')]), 8)
        self.assertEqual(len(labels), 18); self.assertEqual(len(set(labels)), 18)
        self.assertEqual(labels[-2], 'UPLOAD:latest-mac.yml')
        self.assertEqual(len(receipt['publicDownloads']), 8)
        self.assertTrue(all(not path.startswith('/releases/465243934') for _, path, _ in self.fake.writes))
        patches = [json.loads(body) for method, _, body in self.fake.writes if method == 'PATCH']
        self.assertEqual(patches[0], {'draft': True, 'make_latest': 'false'})
        self.assertEqual(patches[-1]['make_latest'], 'true')

    def test_bad_go_no_mutation(self):
        r = self.runner(lambda g: g.update(rootGoAfterQa=False))
        with self.assertRaisesRegex(p.Rejected, 'GO_SCOPE'): r.run()
        self.assertEqual(self.fake.writes, [])

    def test_code_pin_mismatch_no_network(self):
        r = self.runner(); r.code['replace_mac.py'] += b'changed'
        with self.assertRaisesRegex(p.Rejected, 'CODE_PIN'): r.run()
        self.assertEqual(self.fake.calls, [])

    def test_backup_proof_mismatch_no_network(self):
        self.plan['backupProof']['githubAssets'][0]['sha256'] = 'f' * 64
        self.rejected('BACKUP_BODY_DESCRIPTORS'); self.assertEqual(self.fake.calls, [])

    def test_missing_legacy_qa_no_mutation(self):
        self.plan['legacyParticipantSaveQaAccepted'] = False; self.rejected('QA_AND_GO_REQUIRED'); self.assertEqual(self.fake.writes, [])

    def test_missing_intel_package_proof_no_network(self):
        self.plan['qaProof']['packageChecks'].pop(); self.rejected('QA_BOTH_PACKAGES'); self.assertEqual(self.fake.calls, [])

    def test_visual_proof_wrong_source_no_network(self):
        self.plan['qaProof']['nativeVisual']['sourceCommit'] = '0' * 40
        self.rejected('QA_NATIVE_VISUAL'); self.assertEqual(self.fake.calls, [])

    def test_arbitrary_windows_asset_refused(self):
        self.plan['macAssets'][0]['name'] = 'latest.yml'; self.rejected('NEW_EIGHT_MAC_ASSETS'); self.assertEqual(self.fake.writes, [])

    def test_protected_drift_stops_before_hide(self):
        self.fake.protected['body'] = 'changed'; self.rejected('PROTECTED_112_DRIFT'); self.assertEqual(self.fake.writes, [])

    def test_immutable_release_stops_before_hide(self):
        self.fake.release['immutable'] = True; self.rejected('OLD_RELEASE_DRIFT'); self.assertEqual(self.fake.writes, [])

    def test_tag_target_drift_stops_before_hide(self):
        original = self.fake.__call__
        def altered(method, url, **kw):
            if url == p.API + '/git/ref/tags/' + p.TAG:
                return 200, encoded({'ref': 'refs/tags/' + p.TAG, 'object': {'sha': '0' * 40, 'type': 'commit'}}), {}
            return original(method, url, **kw)
        r = self.runner(); r.client = altered
        with self.assertRaisesRegex(p.Rejected, 'TAG_TARGET_DRIFT'): r.run()
        self.assertEqual(self.fake.writes, [])

    def test_old_asset_drift_stops_before_hide(self):
        self.fake.release['assets'][0]['digest'] = 'sha256:' + 'f' * 64; self.rejected('OLD_RELEASE_DRIFT'); self.assertEqual(self.fake.writes, [])

    def test_unexpected_windows_asset_stops_before_hide(self):
        self.fake.release['assets'].append(asset('latest.yml', b'windows', 900)); self.rejected('OLD_RELEASE_DRIFT'); self.assertEqual(self.fake.writes, [])

    def test_final_source_body_mismatch_no_mutation(self):
        self.fake.bad_source = True; self.rejected('FULL_BODY_SIZE_OR_HASH'); self.assertEqual(self.fake.writes, [])

    def test_wrong_workflow_commit_no_mutation(self):
        self.context['RRM_EXPECTED_WORKFLOW_SHA'] = '2' * 40; self.rejected('WORKFLOW_COMMIT_PIN'); self.assertEqual(self.fake.writes, [])

    def test_workflow_rerun_refused(self):
        self.context['GITHUB_RUN_ATTEMPT'] = '2'; self.rejected('WORKFLOW_SCOPE'); self.assertEqual(self.fake.writes, [])

    def test_hide_not_applied_never_deletes(self):
        self.fake.fail_hide = True; r = self.rejected('HIDDEN_STATE_DRIFT'); self.assertEqual(len(self.fake.writes), 1); self.assertFalse(any(m['method'] == 'DELETE' for m in r.ledger['mutations']))

    def test_public_draft_not_hidden_never_deletes(self):
        self.fake.public_draft = True; r = self.rejected('PUBLIC_RELEASE_NOT_HIDDEN'); self.assertEqual(len(self.fake.writes), 1)

    def test_delete_error_stops_hidden_without_retry(self):
        self.fake.fail_delete = True; r = self.rejected('MUTATION_HTTP_500'); self.assertEqual(len(self.fake.writes), 2); self.assertTrue(self.fake.release['draft']); self.assertEqual(len(r.ledger['mutations']), 2)

    def test_upload_error_never_republishes(self):
        self.fake.fail_upload = True; r = self.rejected('MUTATION_HTTP_422'); self.assertTrue(self.fake.release['draft']); self.assertNotIn('REPUBLISH', [m['label'] for m in r.ledger['mutations']])

    def test_ambiguous_upload_stops_and_reads_actual_state(self):
        self.fake.fail_after_upload = True; r = self.runner()
        with self.assertRaises(OSError): r.run()
        self.assertTrue(r.ledger['uncertainMutation']); self.assertIn('readOnlyFailureSnapshot', r.ledger); self.assertEqual(len(self.fake.release['assets']), 1); self.assertTrue(self.fake.release['draft'])

    def test_stale_latest_only_get_retries_no_republish_retry(self):
        # Switch lag on only after final promotion, leaving preflight latest valid.
        original = self.fake.__call__
        def delayed(method, url, **kw):
            result = original(method, url, **kw)
            if method == 'PATCH' and json.loads(kw['data']).get('draft') is False: self.fake.stale_latest = True
            return result
        r = self.runner(); r.client = delayed
        with self.assertRaisesRegex(p.Rejected, 'LATEST_NOT_OBSERVED_NO_REPATCH'): r.run()
        self.assertEqual([m['label'] for m in r.ledger['mutations']].count('REPUBLISH'), 1)

    def test_client_refuses_windows_delete_before_transport(self):
        client = p.HTTPClient('synthetic-token', [10])
        with self.assertRaisesRegex(p.Rejected, 'MUTATION_ENDPOINT_SCOPE'):
            client('DELETE', p.API + '/releases/assets/818748344', auth=True)

    def test_real_request_uses_json_accept_on_upload(self):
        seen = []
        class Response:
            code = 201; headers = {}
            def read(self, _): return b'{}'
        class Opener:
            def open(self, request, **kwargs): seen.append(request); return Response()
        client = p.HTTPClient('synthetic-token', [10]); client.opener = Opener()
        name = 'RUFUS-Race-Manager-1.1.13-arm64.dmg'
        client('POST', p.UPLOADS + f'/releases/{p.RELEASE}/assets?name=' + name, data=b'fixture', auth=True, binary=True)
        self.assertEqual(seen[0].get_header('Accept'), 'application/vnd.github+json')
        self.assertEqual(seen[0].get_header('Content-type'), 'application/x-apple-diskimage')

    def test_authenticated_download_redirect_strips_token(self):
        seen = []
        class Redirect:
            code = 302; headers = {'Location': 'https://release-assets.githubusercontent.com/verified?signature=synthetic'}
        class Response:
            code = 200; headers = {}
            def read(self, _): return b'fixture'
        class Opener:
            def open(self, request, **kwargs):
                seen.append(request)
                return Redirect() if len(seen) == 1 else Response()
        client = p.HTTPClient('synthetic-token', [10]); client.opener = Opener()
        status, body, _ = client('GET', p.API + '/releases/assets/10', auth=True, binary=True)
        self.assertEqual((status, body), (200, b'fixture'))
        self.assertEqual(seen[0].get_header('Authorization'), 'Bearer synthetic-token')
        self.assertIsNone(seen[1].get_header('Authorization'))

    def test_mutation_redirect_is_never_followed(self):
        class Redirect:
            code = 307; headers = {'Location': 'https://api.github.com/another-write'}
        class Opener:
            def open(self, request, **kwargs): return Redirect()
        client = p.HTTPClient('synthetic-token', [10]); client.opener = Opener()
        with self.assertRaisesRegex(p.Rejected, 'REDIRECT_SCOPE'):
            client('DELETE', p.API + '/releases/assets/10', auth=True)


if __name__ == '__main__':
    unittest.main()

"""One explicit recovery of the empty 1.1.13 draft; never create/delete/replace."""
import json
import os
from pathlib import Path
import urllib.parse
import publish_mac as p

ROOT = Path(__file__).resolve().parent
DRAFT_ID = 467024919
FAILURE_HASH = 'de1e2de74bc19e5e1de3e37fda54f69b2f3e9d2fa9426dba09d142688f9eeb64'
NEW_CODE = ('recover_draft.py', 'test_recover_draft.py')
ORIGINAL_PINS = {
    'plan': '4fcc14c838861f7bbd02123f299c4415aca1aed0639306cd5dd9c465ce2e32ec',
    'go': '33d4c4b466adafa5556fbc4013e9896b10a7ac1d0db0b948d928346e68e19afa',
    'publish_mac.py': '79fc7f27729f014b5e8988e66ee494339ffa495db71cbb013fca530bfdf28870',
    'test_publication.py': 'a2714d099d57969031077d76d2870cf7c23b7be2522e6dd59240119a4e49c29b',
    'build_plan.py': 'c590197eae9ce2580ea6751eeaf1ab6c551a5f2de6fe0ae518d05d5927cceb24',
}


class UploadAcceptOpener:
    """Change only the response Accept header on this draft's binary POSTs."""
    def __init__(self, inner):
        self.inner = inner

    def open(self, request, **kwargs):
        parsed = urllib.parse.urlparse(request.full_url)
        method = request.get_method()
        if method != 'GET':
            allowed_uploads = {p.UPLOADS + f'/releases/{DRAFT_ID}/assets?name=' + urllib.parse.quote(name,safe='') for name in p.ASSET_NAMES}
            p.require((method == 'POST' and request.full_url in allowed_uploads)
                      or (method == 'PATCH' and request.full_url == p.API + f'/releases/{DRAFT_ID}'),
                      'RECOVERY_TRANSPORT_MUTATION_SCOPE')
        if method == 'POST':
            names = urllib.parse.parse_qs(parsed.query)
            p.require(parsed.scheme == 'https' and parsed.path == f'/repos/{p.REPO}/releases/{DRAFT_ID}/assets'
                      and set(names) == {'name'} and len(names['name']) == 1 and names['name'][0] in p.ASSET_NAMES, 'RECOVERY_UPLOAD_HEADER_SCOPE')
            p.require(request.get_header('Accept') == 'application/octet-stream', 'UNEXPECTED_ORIGINAL_ACCEPT')
            before = dict(request.header_items())
            request.add_header('Accept', 'application/vnd.github+json')
            after = dict(request.header_items())
            p.require({k:v for k,v in before.items() if k.lower() != 'accept'} ==
                      {k:v for k,v in after.items() if k.lower() != 'accept'}, 'NON_ACCEPT_HEADER_CHANGED')
        return self.inner.open(request, **kwargs)


def client(token):
    result = p.HTTPClient(token)
    result.opener = UploadAcceptOpener(result.opener)
    return result


def expected_empty(plan):
    return dict(id=DRAFT_ID, tag_name=p.TAG, name='RUFUS Race Manager 1.1.13',
                bodySha256=p.sha(plan['releaseNotes'].encode()), target_commitish=p.UPDATES_MAIN,
                draft=True, prerelease=False, immutable=False, assets=[])


class Recovery(p.Publisher):
    def __init__(self, *args, recovery_raw, recovery_pins, failed_raw, recovery_code, **kwargs):
        super().__init__(*args, **kwargs)
        self.recovery_raw, self.recovery_pins = recovery_raw, recovery_pins
        self.failed_raw, self.recovery_code = failed_raw, recovery_code

    def inputs(self):
        p.require(self.pins == ORIGINAL_PINS, 'ORIGINAL_FROZEN_PINS_CHANGED')
        p.require(self.context.get('GITHUB_RUN_ATTEMPT', '1') == '1', 'RECOVERY_RERUN_REFUSED')
        p.require(self.recovery_raw and p.sha(self.recovery_raw) == self.recovery_pins.get('go'), 'RECOVERY_GO_PIN')
        p.require(self.failed_raw and p.sha(self.failed_raw) == FAILURE_HASH == self.recovery_pins.get('failed'), 'FAILED_RECEIPT_PIN')
        go, failure = json.loads(self.recovery_raw), json.loads(self.failed_raw)
        p.require(go['schema'] == 'rrm1113-existing-empty-draft-recovery-v1' and go['rootGoAfterQa'] is True
                  and go['operation'] == 'recoverEmptyExistingDraftWithoutRecreate' and go['draftId'] == DRAFT_ID, 'RECOVERY_GO_SCOPE')
        p.require(go['originalPlanSha256'] == self.pins['plan'] and go['originalGoSha256'] == self.pins['go']
                  and go['failedAttemptReceiptSha256'] == FAILURE_HASH, 'RECOVERY_ORIGINAL_INPUT_PINS')
        p.require(set(self.recovery_code) == set(go['recoveryCodeSha256']) == set(NEW_CODE), 'RECOVERY_CODE_SET')
        for name, body in self.recovery_code.items():
            p.require(p.sha(body) == go['recoveryCodeSha256'][name] == self.recovery_pins.get(name), 'RECOVERY_CODE_PIN')
        super().inputs()
        p.require(go['sourcePins'] == self.plan['sourcePins'] and go['expectedEmptyDraft'] == expected_empty(self.plan), 'RECOVERY_EXPECTED_DRAFT_OR_SOURCES')
        p.require(failure['status'] == 'STOPPED_REQUIRES_READ_ONLY_REVIEW' and failure['reason'] == 'MUTATION_HTTP_415'
                  and failure['createdReleaseId'] == DRAFT_ID and failure['planSha256'] == self.pins['plan']
                  and failure['goSha256'] == self.pins['go'] and failure['sourcePins'] == self.plan['sourcePins'], 'FAILED_ATTEMPT_SCOPE')
        mutations = failure['mutations']
        p.require(len(mutations) == 2 and mutations[0]['label'] == 'CREATE_DRAFT' and mutations[0]['responseStatus'] == 201
                  and mutations[0]['method'] == 'POST' and mutations[0]['releaseId'] is None
                  and mutations[0]['state'] == 'RESPONSE_RECEIVED', 'FAILED_ATTEMPT_CREATE')
        first = mutations[1]
        note = next(a for a in self.plan['macAssets'] if a['name'] == 'RELEASE-NOTES-1.1.13-MAC-EN.md')
        p.require(first['label'] == 'UPLOAD:' + note['name'] and first['method'] == 'POST'
                  and first['releaseId'] == DRAFT_ID and first['responseStatus'] == 415
                  and first['requestSha256'] == note['sha256'] and first['requestBytes'] == note['bytes'], 'FAILED_ATTEMPT_UPLOAD')
        self.release_id = DRAFT_ID
        self.receipt.update(recoveryDraftId=DRAFT_ID, recoveryGoSha256=p.sha(self.recovery_raw), failedAttemptReceiptSha256=FAILURE_HASH,
                            creates=0, deletes=0, replacements=0, originalInputsUnchanged=True)
        self.step('RECOVERY_INPUTS_ACCEPTED')

    def mutate(self, label, method, url, payload, binary=False):
        p.require(self.release_id == DRAFT_ID and (label.startswith('UPLOAD:') or label == 'PROMOTE'), 'RECOVERY_NEVER_CREATE_DELETE_REPLACE')
        return super().mutate(label, method, url, payload, binary)

    def empty_draft(self):
        _, draft, _ = self.get_api(f'/releases/{DRAFT_ID}')
        actual = {key:draft.get(key) for key in ('id','tag_name','name','target_commitish','draft','prerelease','immutable','assets')}
        actual['bodySha256'] = p.sha(draft.get('body', '').encode())
        p.require(actual == expected_empty(self.plan), 'EXISTING_DRAFT_NOT_EXACTLY_EMPTY')
        p.require(draft['upload_url'].split('{',1)[0] == p.UPLOADS + f'/releases/{DRAFT_ID}/assets', 'DRAFT_UPLOAD_URL')
        _, assets, _ = self.get_api(f'/releases/{DRAFT_ID}/assets?per_page=100&page=1')
        p.require(assets == [], 'EXISTING_DRAFT_ASSET_OR_STARTER')
        self.step('PINNED_EMPTY_DRAFT_OBSERVED', releaseId=DRAFT_ID)

    def unique_release(self):
        matches = [row for row in self.list_releases() if row.get('tag_name') == p.TAG]
        p.require(len(matches) <= 1 and all(row['id'] == DRAFT_ID for row in matches), 'DUPLICATE_OR_OTHER_113_RELEASE')
        self.receipt['matchingReleaseListIds'] = [row['id'] for row in matches]

    def recover_read_only(self):
        super().recover_read_only()
        try:
            _, actual, _ = self.get_api(f'/releases/{DRAFT_ID}')
            self.receipt['recoveryReadOnly']['pinnedDraftById'] = p.snapshot(actual)
        except Exception as error:
            self.receipt['recoveryReadOnly']['pinnedDraftReadError'] = type(error).__name__

    def run(self):
        try:
            self.inputs()
            self.protected()
            _, main, _ = self.get_api('/git/ref/heads/main')
            p.require(main['object']['sha'] == p.UPDATES_MAIN, 'UPDATES_MAIN_CHANGED')
            self.unique_release()
            self.empty_draft()
            status, _, _ = self.get_api('/releases/tags/' + p.TAG, allowed=(200,404))
            p.require(status == 404, 'EXISTING_DRAFT_ALREADY_PUBLIC')
            tag = self.tag_commit()
            p.require(tag is None or tag == p.UPDATES_MAIN, 'RECOVERY_TAG_TARGET_CHANGED')
            _, latest, _ = self.get_api('/releases/latest')
            p.require(latest['id'] == p.PROTECTED_ID, 'LATEST_CHANGED_BEFORE_RECOVERY')
            for entry in self.plan['macAssets']:
                self.bodies[entry['name']] = self.read_body(self.plan['s3Prefix'] + entry['name'], entry)
            p.validate_bodies(self.bodies, self.plan)
            self.empty_draft()  # Recheck after all source downloads, before first POST.
            authenticated = []
            for name in sorted(p.ASSET_NAMES):
                asset = self.mutate('UPLOAD:' + name, 'POST', p.UPLOADS + f'/releases/{DRAFT_ID}/assets?name=' + urllib.parse.quote(name,safe=''), self.bodies[name], binary=True)
                p.require(asset['name'] == name and type(asset['id']) is int and asset['id'] > 0, 'ASSET_RESPONSE_ID')
                self.uploaded_ids[name] = asset['id']
                self.receipt['mutations'][-1]['assetId'] = asset['id']; self.persist()
                expected = p.asset_map(self.plan['macAssets'])[name]
                self.read_body(p.API + f"/releases/assets/{asset['id']}", expected, auth=True)
                authenticated.append(dict(id=asset['id'],name=name,bytes=expected['bytes'],sha256=expected['sha256']))
                self.step('DRAFT_ASSET_VERIFIED',assetId=asset['id'],name=name)
            _, release, _ = self.get_api(f'/releases/{DRAFT_ID}')
            assets = self.check_release(release, True)
            p.require(len(authenticated) == 8, 'AUTHENTICATED_DOWNLOADS_REQUIRED')
            self.protected(); self.unique_release()
            _, latest, _ = self.get_api('/releases/latest')
            p.require(latest['id'] == p.PROTECTED_ID, 'LATEST_CHANGED_BEFORE_PROMOTION')
            tag = self.tag_commit()
            p.require(tag is None or tag == p.UPDATES_MAIN, 'TAG_TARGET_CHANGED_BEFORE_PROMOTION')
            self.receipt['authenticatedDraftDownloads'] = authenticated
            self.step('PROMOTION_ACCEPTED',assets=8,authenticatedDownloads=8)
            promoted = self.mutate('PROMOTE','PATCH',p.API + f'/releases/{DRAFT_ID}',dict(draft=False,prerelease=False,make_latest='true'))
            self.check_release(promoted,False)
            self.receipt['latestReads'] = []
            for attempt in range(6):
                _, latest, _ = self.get_api('/releases/latest'); self.receipt['latestReads'].append(latest['id'])
                if latest['id'] == DRAFT_ID: break
                self.persist()
                if attempt < 5: self.sleep(2)
            p.require(latest['id'] == DRAFT_ID,'LATEST_NOT_YET_OBSERVED_NO_REPATCH')
            _, published, _ = self.get_api('/releases/tags/' + p.TAG); self.check_release(published,False)
            self.receipt['tagRefReads'] = []
            for attempt in range(6):
                tag = self.tag_commit(); self.receipt['tagRefReads'].append(tag)
                p.require(tag is None or tag == p.UPDATES_MAIN,'PUBLISHED_GIT_TAG_TARGET_CHANGED')
                if tag == p.UPDATES_MAIN: break
                self.persist()
                if attempt < 5: self.sleep(2)
            p.require(tag == p.UPDATES_MAIN,'PUBLISHED_GIT_TAG_NOT_YET_OBSERVED_NO_REPATCH')
            public = []
            for name,asset in sorted(assets.items()):
                expected = p.asset_map(self.plan['macAssets'])[name]
                self.read_body(asset['browser_download_url'],expected)
                public.append(dict(id=asset['id'],name=name,bytes=expected['bytes'],sha256=expected['sha256']))
            self.protected()
            _, final, _ = self.get_api(f'/releases/{DRAFT_ID}'); self.check_release(final,False)
            self.receipt.update(status='COMPLETE_EXISTING_DRAFT_STABLE_LATEST_MAC_ONLY_VERIFIED',publicDownloads=public,
                                finalRelease=p.snapshot(final),protected112Unchanged=True,windowsInstallerMutationEndpoints=0)
            self.step('COMPLETE',publicDownloads=8)
            return self.receipt
        except Exception as error:
            self.receipt.update(status='STOPPED_REQUIRES_READ_ONLY_REVIEW',errorType=type(error).__name__,
                                reason=str(error) if isinstance(error,p.Rejected) else 'UNEXPECTED_RUNTIME_ERROR',
                                failedPhase=self.phase,uncertainMutation=self.inflight)
            if self.receipt['mutations']: self.recover_read_only()
            raise
        finally:
            self.persist()


def main():
    receipt = ROOT / 'recovery-receipt.json'
    p.require(not receipt.exists(),'RECOVERY_RECEIPT_EXISTS_NO_RERUN')
    pins = {'plan':os.environ.get('RRM_PUBLICATION_PLAN_SHA256'),'go':os.environ.get('RRM_PUBLICATION_GO_SHA256'),
            'publish_mac.py':os.environ.get('RRM_PUBLISHER_SHA256'),'test_publication.py':os.environ.get('RRM_TESTS_SHA256'),
            'build_plan.py':os.environ.get('RRM_PLAN_BUILDER_SHA256')}
    runner = Recovery((ROOT/'publication-plan.json').read_bytes(),(ROOT/'publication-go.json').read_bytes(),pins,dict(os.environ),
        {name:(ROOT/name).read_bytes() for name in p.CODE_FILES},client(os.environ.get('GITHUB_TOKEN','')),receipt,
        recovery_raw=(ROOT/'recovery-go.json').read_bytes(),failed_raw=(ROOT/'failed-publication-receipt.json').read_bytes(),
        recovery_code={name:(ROOT/name).read_bytes() for name in NEW_CODE},
        recovery_pins={'go':os.environ.get('RRM_RECOVERY_GO_SHA256'),'failed':os.environ.get('RRM_FAILED_RECEIPT_SHA256'),
                       'recover_draft.py':os.environ.get('RRM_RECOVERY_SCRIPT_SHA256'),'test_recover_draft.py':os.environ.get('RRM_RECOVERY_TESTS_SHA256')})
    try:
        runner.run()
    except Exception:
        print(json.dumps(dict(status=runner.receipt['status'],reason=runner.receipt.get('reason'),receipt=str(receipt.relative_to(ROOT)))))
        raise SystemExit(1)
    print(json.dumps(dict(status=runner.receipt['status'],releaseId=DRAFT_ID,assets=8,creates=0,mutationRetries=0)))


if __name__ == '__main__':
    main()

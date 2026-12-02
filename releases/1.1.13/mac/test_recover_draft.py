"""Fake HTTP and real Request/header boundary tests; never contacts GitHub."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.parse
import publish_mac as p
import recover_draft as r
from test_publication import fixtures, FakeHTTP, encoded


class ExistingHTTP(FakeHTTP):
    def __init__(self, protected, bodies, plan):
        super().__init__(protected,bodies,plan)
        self.create(); self.new['id'] = r.DRAFT_ID
        self.new['upload_url'] = p.UPLOADS + f'/releases/{r.DRAFT_ID}/assets{{?name,label}}'
        self.actual_calls = []
        self.timeout_upload = False
        self.timeout_promote = False
        self.extra_release = False
        self.hidden_list = False
        self.starter = False

    def __call__(self,method,url,**kwargs):
        self.actual_calls.append((method,url))
        if method == 'POST' and url == p.API + '/releases': raise AssertionError('CREATE forbidden')
        if method == 'GET' and url == p.API + f'/releases/{r.DRAFT_ID}/assets?per_page=100&page=1':
            return self.response(200,[{'state':'starter'}] if self.starter else self.new['assets'])
        if method == 'GET' and url.startswith(p.API + '/releases?'):
            rows = ([] if self.hidden_list else [self.new]) + [self.protected]
            if self.extra_release: rows.append({'id':999,'tag_name':p.TAG})
            return self.response(200,rows)
        mapped = url.replace(f'/releases/{r.DRAFT_ID}', '/releases/131313')
        result = super().__call__(method,mapped,**kwargs)
        if self.timeout_upload and method == 'POST': raise TimeoutError('synthetic upload response lost')
        if self.timeout_promote and method == 'PATCH': raise TimeoutError('synthetic promotion response lost')
        return result


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        protected,bodies,plan,raw,go_raw,pins,code,context=fixtures()
        self.http=ExistingHTTP(protected,bodies,plan)
        note=next(a for a in plan['macAssets'] if a['name']=='RELEASE-NOTES-1.1.13-MAC-EN.md')
        failure={'status':'STOPPED_REQUIRES_READ_ONLY_REVIEW','reason':'MUTATION_HTTP_415','createdReleaseId':r.DRAFT_ID,
                 'planSha256':pins['plan'],'goSha256':pins['go'],'sourcePins':plan['sourcePins'],
                 'mutations':[dict(label='CREATE_DRAFT',method='POST',releaseId=None,state='RESPONSE_RECEIVED',responseStatus=201),
                     dict(label='UPLOAD:'+note['name'],method='POST',releaseId=r.DRAFT_ID,responseStatus=415,requestSha256=note['sha256'],requestBytes=note['bytes'])]}
        failed_raw=encoded(failure); recovery_code={name:('synthetic:'+name).encode() for name in r.NEW_CODE}
        recovery={'schema':'rrm1113-existing-empty-draft-recovery-v1','rootGoAfterQa':True,'operation':'recoverEmptyExistingDraftWithoutRecreate',
                  'draftId':r.DRAFT_ID,'originalPlanSha256':pins['plan'],'originalGoSha256':pins['go'],
                  'failedAttemptReceiptSha256':p.sha(failed_raw),'sourcePins':plan['sourcePins'],
                  'expectedEmptyDraft':r.expected_empty(plan),'recoveryCodeSha256':{name:p.sha(body) for name,body in recovery_code.items()}}
        recovery_raw=encoded(recovery)
        self.addCleanup(mock.patch.stopall)
        mock.patch.dict(r.ORIGINAL_PINS,pins,clear=True).start(); mock.patch.object(r,'FAILURE_HASH',p.sha(failed_raw)).start()
        self.runner=r.Recovery(raw,go_raw,pins,context,code,self.http,Path(self.temp.name)/'recovery.json',sleep=lambda _:None,
            recovery_raw=recovery_raw,failed_raw=failed_raw,recovery_code=recovery_code,
            recovery_pins={'go':p.sha(recovery_raw),'failed':p.sha(failed_raw),**recovery['recoveryCodeSha256']})

    def mutations(self):return [v for v in self.http.actual_calls if v[0]!='GET']

    def test_existing_draft_eight_uploads_one_promote_no_create_and_old_release_unchanged(self):
        before=p.snapshot(self.http.protected);result=self.runner.run()
        self.assertEqual(result['status'],'COMPLETE_EXISTING_DRAFT_STABLE_LATEST_MAC_ONLY_VERIFIED')
        self.assertEqual(len(self.mutations()),9); self.assertEqual(sum(m=='PATCH' for m,_ in self.mutations()),1)
        self.assertEqual(p.snapshot(self.http.protected),before)
        self.assertEqual(len(result['authenticatedDraftDownloads']),8);self.assertEqual(len(result['publicDownloads']),8)
        self.assertTrue(all('/releases/'+str(r.DRAFT_ID) in url for _,url in self.mutations()))

    def test_input_go_failed_receipt_and_code_pins_reject_before_http(self):
        for key in ('go','failed','recover_draft.py','test_recover_draft.py'):
            old=self.runner.recovery_pins[key];self.runner.recovery_pins[key]='0'*64
            with self.subTest(key=key),self.assertRaises(p.Rejected):self.runner.run()
            self.runner.recovery_pins[key]=old
            self.assertEqual(self.http.actual_calls,[])

    def test_missing_go_wrong_source_and_expected_id_rejected_without_http(self):
        original=self.runner.recovery_raw
        self.runner.recovery_raw=None
        with self.assertRaises(p.Rejected):self.runner.run()
        for field,value in [('draftId',9),('sourcePins',{'electron':'a'*40}),('expectedEmptyDraft',{})]:
            go=json.loads(original);go[field]=value;self.runner.recovery_raw=encoded(go)
            self.runner.recovery_pins['go']=p.sha(self.runner.recovery_raw)
            with self.subTest(field=field),self.assertRaises(p.Rejected):self.runner.run()
        self.assertEqual(self.http.actual_calls,[])

    def test_already_nonempty_starter_wrong_body_name_target_or_immutable_stops(self):
        original=copy.deepcopy(self.http.new)
        for changes in [{'assets':[{'state':'starter'}]},{'body':'drift'},{'name':'drift'},{'target_commitish':'b'*40},
                        {'immutable':True},{'draft':False},{'prerelease':True},{'id':8}]:
            self.http.new={**copy.deepcopy(original),**changes}
            with self.subTest(changes=changes),self.assertRaises(p.Rejected):self.runner.run()
            self.assertEqual(self.mutations(),[])
        self.http.new=original;self.http.starter=True
        with self.assertRaisesRegex(p.Rejected,'ASSET_OR_STARTER'):self.runner.run()

    def test_duplicate_release_default_head_or_latest_drift_prevents_mutations(self):
        for field,value in [('extra_release',True),('main_sha','b'*40)]:
            old=getattr(self.http,field);setattr(self.http,field,value)
            with self.subTest(field=field),self.assertRaises(p.Rejected):self.runner.run()
            setattr(self.http,field,old);self.assertEqual(self.mutations(),[])

    def test_hidden_draft_in_list_is_not_misreported_missing_when_direct_id_proves_empty(self):
        self.http.hidden_list=True
        self.assertEqual(self.runner.run()['status'],'COMPLETE_EXISTING_DRAFT_STABLE_LATEST_MAC_ONLY_VERIFIED')

    def test_known_failure_partial_upload_and_uncertain_upload_never_retry(self):
        self.http.fail_upload=3
        with self.assertRaisesRegex(p.Rejected,'MUTATION_HTTP_503'):self.runner.run()
        self.assertEqual(self.http.uploads,3);self.assertEqual(len(self.mutations()),3)
        self.assertFalse(any(m=='PATCH' for m,_ in self.mutations()))
        self.assertTrue(self.runner.receipt['recoveryReadOnly']['protected112Unchanged'])

    def test_timeout_after_server_accepts_first_upload_does_not_resume(self):
        self.http.timeout_upload=True
        with self.assertRaises(TimeoutError):self.runner.run()
        self.assertEqual(len(self.mutations()),1);self.assertEqual(len(self.http.new['assets']),1)
        self.assertTrue(self.runner.receipt['uncertainMutation'])

    def test_promotion_timeout_never_repatches_even_if_server_published(self):
        self.http.timeout_promote=True
        with self.assertRaises(TimeoutError):self.runner.run()
        self.assertEqual(sum(m=='PATCH' for m,_ in self.mutations()),1)
        self.assertFalse(self.http.new['draft'])

    def test_old_release_drift_corrupt_download_or_tag_drift_blocks_promotion(self):
        self.http.change_protected_before_promotion=True
        with self.assertRaisesRegex(p.Rejected,'PROTECTED_112'):self.runner.run()
        self.assertFalse(any(m=='PATCH' for m,_ in self.mutations()))

    def test_corrupt_authenticated_download_stops_after_first_upload(self):
        self.http.corrupt_draft_download=True
        with self.assertRaisesRegex(p.Rejected,'FULL_DOWNLOAD_HASH_OR_SIZE'):self.runner.run()
        self.assertEqual(len(self.mutations()),1)

    def test_tag_drift_after_uploads_never_promotes(self):
        self.http.tag_drift_after_uploads=True
        with self.assertRaisesRegex(p.Rejected,'TAG_TARGET_CHANGED'):self.runner.run()
        self.assertFalse(any(m=='PATCH' for m,_ in self.mutations()))

    def test_rerun_and_create_label_are_refused(self):
        self.runner.context['GITHUB_RUN_ATTEMPT']='2'
        with self.assertRaisesRegex(p.Rejected,'RERUN_REFUSED'):self.runner.run()
        self.assertEqual(self.http.actual_calls,[])
        self.runner.release_id=r.DRAFT_ID
        with self.assertRaisesRegex(p.Rejected,'NEVER_CREATE'):self.runner.mutate('CREATE_DRAFT','POST',p.API+'/releases',{})


class CaptureOpener:
    def __init__(self):self.requests=[]
    def open(self,request,**_kwargs):
        self.requests.append(request)
        class Response:
            code=200;headers={}
            def read(self,_limit):return b'{}'
        return Response()


class HeaderBoundary(unittest.TestCase):
    def setUp(self):
        self.capture=CaptureOpener();self.client=p.HTTPClient('synthetic-token')
        self.client.opener=r.UploadAcceptOpener(self.capture)

    def test_real_client_post_accept_is_json_get_binary_is_octet_and_auth_unchanged(self):
        for name in p.ASSET_NAMES:
            self.client('POST',p.UPLOADS+f'/releases/{r.DRAFT_ID}/assets?name='+urllib.parse.quote(name,safe=''),data=b'synthetic',auth=True,binary=True)
            request=self.capture.requests[-1]
            self.assertEqual(request.get_header('Accept'),'application/vnd.github+json')
            self.assertEqual(request.get_header('Content-type'),p.asset_content_type(name))
            self.assertEqual(request.get_header('Authorization'),'Bearer synthetic-token')
        self.client('GET',p.API+'/releases/assets/123',auth=True,binary=True)
        self.assertEqual(self.capture.requests[-1].get_header('Accept'),'application/octet-stream')
        self.client('GET',p.S3+'synthetic.dmg',binary=True)
        self.assertIsNone(self.capture.requests[-1].get_header('Authorization'))
        self.client('PATCH',p.API+f'/releases/{r.DRAFT_ID}',data=b'{}',auth=True)
        self.assertEqual(self.capture.requests[-1].get_header('Accept'),'application/vnd.github+json')

    def test_create_delete_other_release_s3_extra_query_and_unknown_upload_refused_before_inner(self):
        for method,url in [('POST',p.API+'/releases'),('PATCH',p.API+'/releases/12'),('DELETE',p.API+f'/releases/{r.DRAFT_ID}'),
                           ('PUT',p.S3+'somewhere'),('POST',p.UPLOADS+'/releases/12/assets?name=latest-mac.yml'),
                           ('POST',p.UPLOADS+f'/releases/{r.DRAFT_ID}/assets?name=evil.exe'),
                           ('POST',p.UPLOADS+f'/releases/{r.DRAFT_ID}/assets?name=latest-mac.yml&ignored=')]:
            with self.subTest(method=method,url=url),self.assertRaises(p.Rejected):self.client(method,url,data=b'x',auth='amazonaws' not in url,binary=method=='POST')
        self.assertEqual(self.capture.requests,[])


if __name__=='__main__':unittest.main()

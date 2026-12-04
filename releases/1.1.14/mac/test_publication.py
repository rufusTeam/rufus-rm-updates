"""Synthetic fake-HTTP integration tests; no network, token or release access."""
import base64
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
import urllib.parse
from unittest.mock import patch

import publish_mac as p
import build_plan


def encoded(value):
    return (json.dumps(value, indent=2) + "\n").encode()


def fixtures():
    protected = {key: "synthetic-baseline" for key in p.RELEASE_FIELDS}
    protected.update(id=p.PROTECTED_ID, tag_name="v1.1.13", draft=False, prerelease=False, immutable=False, assets=[])
    for i, name in enumerate(sorted(p.PROTECTED_ASSET_NAMES)):
        protected["assets"].append({"id": 830987747 if name == "SHA256SUMS-WINDOWS.txt" else i + 100, "name": name, "size": 10 + i, "digest": "sha256:" + "a" * 64, "state": "uploaded", "content_type": "application/octet-stream", "browser_download_url": f"https://github.com/{p.REPO}/releases/download/v1.1.13/{name}", "created_at": "baseline", "updated_at": "baseline"})
    pins = {"electron": "f" * 40, "rrm": "e" * 40, "backend": "d" * 40}
    acceptance = {"version": p.VERSION, "publicationAuthorized": True, "rootGoAfterQa": True, "sourcePins": pins, **{key: True for key in p.QA_KEYS}}
    acceptance["qaProof"] = {"sourcePins": pins, "packageChecks": [{"architecture": arch,"sourceCommit":pins["electron"],"environment":"production","version":p.VERSION,"signedNotarizedStapledGatekeeper":True,"completeBackendStartup":True,"nativePendingBodyReopenWithoutNetwork":True,"receiptSha256":"9"*64} for arch in ("arm64","x64")],"nativeVisual":{"architecture":"arm64","sourceCommit":pins["electron"],"environment":"production","version":p.VERSION,"status":"PASS","receiptSha256":"8"*64}}
    bodies = {name: ("synthetic-only:" + name).encode() for name in p.ASSET_NAMES if name.endswith((".dmg", ".blockmap"))}
    notes = "# RUFUS Race Manager 1.1.14\n\n- Synthetic fixture, never publish.\n"
    bodies[f"RELEASE-NOTES-{p.VERSION}-MAC-EN.md"] = notes.encode()
    packages = [{"architecture": arch, "sourceCommit": pins["electron"], "environment": "production", "version": p.VERSION, "signedNotarizedStapledGatekeeper": True, "completeBackendStartup": True, "nativePendingBodyReopenWithoutNetwork": True} for arch in ("arm64", "x64")]
    binaries = [{"name": name, "bytes": len(body), "sha256": p.sha(body)} for name, body in sorted(bodies.items()) if name.endswith((".dmg", ".blockmap"))]
    bodies[f"RELEASE-SOURCES-{p.VERSION}-MAC.json"] = encoded({"version": p.VERSION, "environment": "production", "buildSources": pins, "macQaAccepted": True, "packageChecks": packages, "artifacts": binaries})
    feed = "version: 1.1.14\nfiles:\n"
    for arch in ("arm64", "x64"):
        name = f"RUFUS-Race-Manager-{p.VERSION}-{arch}.dmg"
        digest = base64.b64encode(__import__('hashlib').sha512(bodies[name]).digest()).decode()
        feed += f"  - url: {name}\n    sha512: {digest}\n    size: {len(bodies[name])}\n"
    bodies["latest-mac.yml"] = (feed + f"path: {name}\nsha512: {digest}\nreleaseDate: '2026-12-02T00:00:00Z'\n").encode()
    bodies["SHA256SUMS-MAC.txt"] = "".join(p.sha(body) + "  " + name + "\n" for name, body in sorted(bodies.items())).encode()
    plan = build_plan.build(acceptance, protected, bodies, p.S3 + "releases/1.1.14/mac-20261204-fffffff/", freeze=True)
    code = {name: ("synthetic-code:" + name).encode() for name in p.CODE_FILES}
    raw = encoded(plan)
    go = {"schema":"rrm114-mac-publication-go-v1", "rootGoAfterQa": True, "planSha256": p.sha(raw), "sourcePins": pins, "codeSha256": {name: p.sha(body) for name, body in code.items()}}
    go_raw = encoded(go)
    hashes = {"plan": p.sha(raw), "go": p.sha(go_raw), **go["codeSha256"]}
    context = {"GITHUB_REPOSITORY": p.REPO, "GITHUB_REF": p.BRANCH, "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_RUN_ATTEMPT":"1", "GITHUB_SHA": "c" * 40, "RRM_EXPECTED_WORKFLOW_SHA":"c"*40}
    return protected, bodies, plan, raw, go_raw, hashes, code, context


class FakeHTTP:
    def __init__(self, protected, bodies, plan):
        self.protected, self.bodies, self.plan = copy.deepcopy(protected), bodies, plan
        self.calls, self.new, self.uploads = [], None, 0
        self.fail_upload, self.timeout_create, self.corrupt_draft_download = None, False, False
        self.change_protected_before_promotion, self.latest_stale_reads = False, 0
        self.main_sha, self.intervening_latest = p.UPDATES_MAIN, False
        self.orphan_tag, self.tag_drift_after_uploads, self.published_annotated_tag = False, False, False
        self.immutable_draft, self.changed_release_name = False, False
        self.untagged_draft = False

    def response(self, status, value, headers=None):
        return status, value if isinstance(value, bytes) else encoded(value), headers or {}

    def create(self):
        self.new = {key: "synthetic" for key in p.RELEASE_FIELDS}
        self.new.update(id=131313, tag_name=p.TAG, name="RUFUS Race Manager 1.1.14", body=self.plan["releaseNotes"], draft=True, prerelease=False, immutable=self.immutable_draft, target_commitish=p.UPDATES_MAIN, assets=[], upload_url=p.UPLOADS + "/releases/131313/assets{?name,label}")
        if self.untagged_draft:
            self.new["html_url"] = f"https://github.com/{p.REPO}/releases/tag/untagged-abc123"
        return self.new

    def __call__(self, method, url, data=None, auth=False, binary=False):
        self.calls.append({"method": method, "url": url, "auth": auth, "binary": binary})
        if method == "GET" and url == p.API + f"/releases/{p.PROTECTED_ID}":
            if self.change_protected_before_promotion and self.uploads == 8:
                self.protected["assets"][0]["digest"] = "sha256:" + "b" * 64
            return self.response(200, self.protected)
        if method == "GET" and url == p.API + "/git/ref/heads/main":
            return self.response(200, {"object": {"sha": self.main_sha}})
        if method == "GET" and url == p.API + "/git/ref/tags/" + p.TAG:
            if self.orphan_tag or (self.tag_drift_after_uploads and self.uploads == 8):
                return self.response(200, {"ref": "refs/tags/" + p.TAG, "object": {"type": "commit", "sha": "b" * 40}})
            if self.new and not self.new["draft"]:
                return self.response(200, {"ref": "refs/tags/" + p.TAG, "object": {"type": "tag" if self.published_annotated_tag else "commit", "sha": "a" * 40 if self.published_annotated_tag else p.UPDATES_MAIN}})
            return self.response(404, {"message": "Not Found"})
        if method == "GET" and url == p.API + "/git/tags/" + "a" * 40:
            return self.response(200, {"object": {"type": "commit", "sha": p.UPDATES_MAIN}})
        if method == "GET" and url.startswith(p.API + "/releases?per_page=100&page="):
            return self.response(200, ([self.new] if self.new else []) + [self.protected])
        if method == "GET" and url == p.API + "/releases/tags/" + p.TAG:
            return self.response(200, self.new) if self.new and not self.new["draft"] else self.response(404, {"message": "Not Found"})
        if method == "GET" and url == p.API + "/releases/latest":
            if self.intervening_latest and self.uploads == 8 and self.new["draft"]:
                return self.response(200, {"id": 999999})
            if self.new and not self.new["draft"]:
                if self.latest_stale_reads:
                    self.latest_stale_reads -= 1
                else:
                    return self.response(200, self.new)
            return self.response(200, self.protected)
        if method == "GET" and url.startswith(self.plan["s3Prefix"]):
            assert not auth
            return self.response(200, self.bodies[url.removeprefix(self.plan["s3Prefix"])])
        if method == "POST" and url == p.API + "/releases":
            payload = json.loads(data)
            assert payload["draft"] is True and payload["target_commitish"] == p.UPDATES_MAIN
            self.create()
            if self.timeout_create:
                raise TimeoutError("synthetic response lost after server creation")
            return self.response(201, self.new)
        if method == "POST" and url.startswith(p.UPLOADS + "/releases/131313/assets?name="):
            self.uploads += 1
            if self.uploads == self.fail_upload:
                return self.response(503, {"message": "synthetic failure"})
            name = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["name"][0]
            assert data == self.bodies[name]
            entry = {key: "synthetic" for key in p.ASSET_FIELDS}
            entry.update(id=1000 + self.uploads, name=name, size=len(data), digest="sha256:" + p.sha(data), state="uploaded", browser_download_url=f"https://github.com/{p.REPO}/releases/download/{p.TAG}/{urllib.parse.quote(name)}")
            if self.untagged_draft:
                entry["browser_download_url"] = f"https://github.com/{p.REPO}/releases/download/untagged-abc123/{urllib.parse.quote(name)}"
            self.new["assets"].append(entry)
            return self.response(201, entry)
        if method == "GET" and url.startswith(p.API + "/releases/assets/"):
            assert auth and binary
            entry = next(a for a in self.new["assets"] if a["id"] == int(url.rsplit('/', 1)[1]))
            body = self.bodies[entry["name"]]
            return self.response(200, body + b"corrupt" if self.corrupt_draft_download else body)
        if method == "GET" and url == p.API + "/releases/131313":
            if self.changed_release_name:
                self.new["name"] = "Unexpected release name"
            return self.response(200, self.new)
        if method == "PATCH" and url == p.API + "/releases/131313":
            assert json.loads(data) == {"draft": False, "prerelease": False, "make_latest": "true"}
            self.new["draft"] = False
            if self.untagged_draft:
                self.new["html_url"] = f"https://github.com/{p.REPO}/releases/tag/{p.TAG}"
                for asset in self.new["assets"]:
                    asset["browser_download_url"] = f"https://github.com/{p.REPO}/releases/download/{p.TAG}/{urllib.parse.quote(asset['name'])}"
            return self.response(200, self.new)
        if method == "GET" and url.startswith(f"https://github.com/{p.REPO}/releases/download/{p.TAG}/"):
            assert not auth
            return self.response(200, self.bodies[urllib.parse.unquote(url.rsplit('/', 1)[1])])
        raise AssertionError("Unexpected fake HTTP route")


class PublicationTests(unittest.TestCase):
    def setUp(self):
        target = patch.object(p, "UPDATES_MAIN", "7" * 40)
        target.start(); self.addCleanup(target.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        protected, bodies, plan, raw, go_raw, hashes, code, context = fixtures()
        self.fixture = protected, bodies, plan, raw, go_raw, hashes, code, context
        self.http = FakeHTTP(protected, bodies, plan)
        self.publisher = p.Publisher(raw, go_raw, hashes, context, code, self.http, Path(self.temp.name) / "receipt.json", sleep=lambda _: None)

    def mutations(self):
        return [r for r in self.http.calls if r["method"] != "GET"]

    def test_complete_release_only_touches_new_mac_scope_and_preserves_old_release(self):
        expected = p.snapshot(self.http.protected)
        result = self.publisher.run()
        self.assertEqual(result["status"], "COMPLETE_STABLE_LATEST_MAC_ONLY_VERIFIED")
        self.assertEqual(len(result["publicDownloads"]), 8)
        self.assertEqual(len(result["authenticatedDraftDownloads"]), 8)
        self.assertEqual(len(self.mutations()), 10)
        self.assertEqual(p.snapshot(self.http.protected), expected)
        self.assertTrue(all(f"/releases/{p.PROTECTED_ID}" not in r["url"] for r in self.mutations()))
        self.assertEqual(len([r for r in self.mutations() if r["method"] == "PATCH"]), 1)

    def test_missing_go_causes_no_http(self):
        self.publisher.go_raw = None
        with self.assertRaisesRegex(p.Rejected, "MISSING_GO"):
            self.publisher.run()
        self.assertEqual(self.http.calls, [])

    def test_wrong_workflow_ref_is_refused_before_http(self):
        self.publisher.context["GITHUB_REF"] = "refs/heads/main"
        with self.assertRaisesRegex(p.Rejected, "WORKFLOW_SCOPE"):
            self.publisher.run()
        self.assertEqual(self.http.calls, [])

    def test_changed_default_head_cannot_create_workflow_sensitive_tag(self):
        self.http.main_sha = "b" * 40
        with self.assertRaisesRegex(p.Rejected, "UPDATES_MAIN_CHANGED"):
            self.publisher.run()
        self.assertEqual(self.mutations(), [])

    def test_plan_and_source_pins_fail_before_http(self):
        for field in ("plan", "publish_mac.py"):
            with self.subTest(field=field):
                old = self.publisher.pins[field]
                self.publisher.pins[field] = "0" * 64
                with self.assertRaisesRegex(p.Rejected, "PIN"):
                    self.publisher.run()
                self.publisher.pins[field] = old
                self.assertEqual(self.http.calls, [])
        go = json.loads(self.publisher.go_raw)
        go["sourcePins"]["electron"] = "a" * 40
        self.publisher.go_raw = encoded(go)
        self.publisher.pins["go"] = p.sha(self.publisher.go_raw)
        with self.assertRaisesRegex(p.Rejected, "GO_SOURCE_OR_PLAN"):
            self.publisher.run()
        self.assertEqual(self.http.calls, [])

    def test_existing_draft_113_aborts_without_mutation(self):
        self.http.create()
        with self.assertRaisesRegex(p.Rejected, "EXISTING_114_ABORT"):
            self.publisher.run()
        self.assertEqual(self.mutations(), [])

    def test_immutable_new_draft_is_not_uploaded_or_published(self):
        self.http.immutable_draft = True
        with self.assertRaisesRegex(p.Rejected, "CREATED_DRAFT_NAME_OR_IMMUTABLE_STATE"):
            self.publisher.run()
        self.assertEqual(len(self.mutations()), 1)
        self.assertEqual(self.http.uploads, 0)

    def test_changed_release_name_blocks_promotion(self):
        self.http.changed_release_name = True
        with self.assertRaisesRegex(p.Rejected, "NEW_RELEASE_NAME_OR_IMMUTABLE_STATE"):
            self.publisher.run()
        self.assertFalse(any(r["method"] == "PATCH" for r in self.mutations()))

    def test_existing_orphan_git_tag_blocks_create_even_without_release(self):
        self.http.orphan_tag = True
        with self.assertRaisesRegex(p.Rejected, "EXISTING_114_GIT_TAG_ABORT"):
            self.publisher.run()
        self.assertEqual(self.mutations(), [])

    def test_git_tag_target_drift_blocks_promotion(self):
        self.http.tag_drift_after_uploads = True
        with self.assertRaisesRegex(p.Rejected, "TAG_TARGET_CHANGED_BEFORE_PROMOTION"):
            self.publisher.run()
        self.assertFalse(any(r["method"] == "PATCH" for r in self.mutations()))

    def test_published_annotated_tag_is_resolved_to_the_reviewed_commit(self):
        self.http.published_annotated_tag = True
        result = self.publisher.run()
        self.assertEqual(result["tagRefReads"], [p.UPDATES_MAIN])

    def test_draft_detection_follows_pagination_before_creating(self):
        original = self.publisher.client
        existing = {"id": 444444, "tag_name": p.TAG, "draft": True, "prerelease": False, "assets": []}
        def paged(method, url, **kwargs):
            if method == "GET" and url == p.API + "/releases?per_page=100&page=1":
                self.http.calls.append({"method": method, "url": url})
                return self.http.response(200, [self.http.protected], {"Link": '<https://api.github.com/ignored>; rel="next"'})
            if method == "GET" and url == p.API + "/releases?per_page=100&page=2":
                self.http.calls.append({"method": method, "url": url})
                return self.http.response(200, [existing])
            return original(method, url, **kwargs)
        self.publisher.client = paged
        with self.assertRaisesRegex(p.Rejected, "EXISTING_114_ABORT"):
            self.publisher.run()
        self.assertEqual(self.mutations(), [])

    def test_partial_upload_stops_and_does_not_promote_or_retry(self):
        self.http.fail_upload = 3
        with self.assertRaisesRegex(p.Rejected, "MUTATION_HTTP_503"):
            self.publisher.run()
        self.assertEqual(self.http.uploads, 3)
        self.assertTrue(self.http.new["draft"])
        self.assertEqual(len(self.mutations()), 4)
        self.assertTrue(self.publisher.receipt["recoveryReadOnly"]["protected113Unchanged"])
        self.assertFalse(any(r["method"] == "PATCH" for r in self.mutations()))

    def test_ambiguous_create_is_not_retried_and_is_recovered_read_only(self):
        self.http.timeout_create = True
        with self.assertRaises(TimeoutError):
            self.publisher.run()
        self.assertEqual(len(self.mutations()), 1)
        self.assertEqual(self.publisher.receipt["recoveryReadOnly"]["matchingReleases"][0]["id"], 131313)
        self.assertTrue(self.publisher.receipt["uncertainMutation"])
        self.assertTrue(Path(self.publisher.path).is_file())

    def test_authenticated_complete_download_is_a_promotion_gate(self):
        self.http.corrupt_draft_download = True
        with self.assertRaisesRegex(p.Rejected, "FULL_DOWNLOAD_HASH_OR_SIZE"):
            self.publisher.run()
        self.assertFalse(any(r["method"] == "PATCH" for r in self.mutations()))
        self.assertTrue(self.http.new["draft"])

    def test_old_release_change_blocks_promotion(self):
        self.http.change_protected_before_promotion = True
        with self.assertRaisesRegex(p.Rejected, "PROTECTED_113_RELEASE_CHANGED"):
            self.publisher.run()
        self.assertFalse(any(r["method"] == "PATCH" for r in self.mutations()))

    def test_new_latest_from_another_actor_blocks_promotion(self):
        self.http.intervening_latest = True
        with self.assertRaisesRegex(p.Rejected, "LATEST_CHANGED_BEFORE_PROMOTION"):
            self.publisher.run()
        self.assertFalse(any(r["method"] == "PATCH" for r in self.mutations()))

    def test_direct_promotion_and_windows_upload_are_refused(self):
        self.publisher.inputs()
        self.publisher.release_id = 131313
        with self.assertRaisesRegex(p.Rejected, "PROMOTION_GATE"):
            self.publisher.mutate("PROMOTE", "PATCH", p.API + "/releases/131313", {"draft": False, "prerelease": False, "make_latest": "true"})
        with self.assertRaisesRegex(p.Rejected, "UPLOAD_SCOPE"):
            self.publisher.mutate("UPLOAD:latest.yml", "POST", p.UPLOADS + "/releases/131313/assets?name=latest.yml", b"x", binary=True)
        self.assertEqual(self.http.calls, [])

    def test_latest_lag_only_repeats_get_and_never_repatches(self):
        self.http.latest_stale_reads = 2
        self.publisher.run()
        self.assertEqual(self.publisher.receipt["latestReads"], [p.PROTECTED_ID, p.PROTECTED_ID, 131313])
        self.assertEqual(len([r for r in self.mutations() if r["method"] == "PATCH"]), 1)

    def test_freeze_requires_explicit_root_go(self):
        protected, bodies, plan, *_ = self.fixture
        acceptance = {"version": p.VERSION, "publicationAuthorized": True, "rootGoAfterQa": False, "sourcePins": plan["sourcePins"], **{key: True for key in p.QA_KEYS}}
        with self.assertRaisesRegex(p.Rejected, "FREEZE_REQUIRES_ROOT_GO"):
            build_plan.build(acceptance, protected, bodies, plan["s3Prefix"], freeze=True)

    def test_redirect_never_forwards_bearer_to_asset_cdn(self):
        class Response(io.BytesIO):
            def __init__(self, code, body, headers):
                super().__init__(body)
                self.code, self.headers = code, headers
        class Opener:
            def __init__(self):
                self.requests = []
            def open(self, request, timeout):
                self.requests.append(request)
                if len(self.requests) == 1:
                    return Response(302, b"", {"Location": "https://release-assets.githubusercontent.com/synthetic?not-a-secret=1"})
                return Response(200, b"fixture", {})
        http = p.HTTPClient("synthetic-test-token")
        http.opener = Opener()
        status, body, _ = http("GET", p.API + "/releases/assets/1001", auth=True, binary=True)
        self.assertEqual((status, body), (200, b"fixture"))
        self.assertEqual(http.opener.requests[0].get_header("Authorization"), "Bearer synthetic-test-token")
        self.assertIsNone(http.opener.requests[1].get_header("Authorization"))

    def test_http_transport_has_no_delete_or_s3_write_path(self):
        http = p.HTTPClient("synthetic-test-token")
        with self.assertRaisesRegex(p.Rejected, "HTTP_METHOD_REFUSED"):
            http("DELETE", p.API + "/releases/131313", auth=True)
        with self.assertRaisesRegex(p.Rejected, "NO_S3_OR_OTHER_WRITES"):
            http("POST", p.S3 + "rufus-race-manager-latest.exe", data=b"x")

    def test_binary_upload_accepts_json_response_preventing_original_415(self):
        class Response(io.BytesIO):
            code, headers = 201, {}
        class Opener:
            def open(self, request, timeout):
                self.request = request
                return Response(b'{}')
        http = p.HTTPClient("synthetic-test-token")
        http.opener = Opener()
        name = f"RUFUS-Race-Manager-{p.VERSION}-arm64.dmg"
        status, _, _ = http("POST", p.UPLOADS + "/releases/131313/assets?name=" + name,
                            data=b"synthetic-dmg", auth=True, binary=True)
        self.assertEqual(status, 201)
        request = http.opener.request
        self.assertEqual(request.get_header("Accept"), "application/vnd.github+json")
        self.assertEqual(request.get_header("Content-type"), "application/x-apple-diskimage")
        self.assertEqual(request.get_header("Content-length"), str(len(b"synthetic-dmg")))

    def test_normal_untagged_draft_html_and_assets_complete_without_recreate(self):
        self.http.untagged_draft = True
        result = self.publisher.run()
        self.assertEqual(result["status"], "COMPLETE_STABLE_LATEST_MAC_ONLY_VERIFIED")
        self.assertEqual(len(result["authenticatedDraftDownloads"]), 8)
        self.assertEqual(len(result["publicDownloads"]), 8)
        self.assertEqual(len([m for m in result["mutations"] if m["label"]=="CREATE_DRAFT"]), 1)
        self.assertEqual(len([m for m in result["mutations"] if m["label"]=="PROMOTE"]), 1)
        self.assertEqual(result["mutationRetries"], 0)
        self.assertTrue(result["protected113Unchanged"])

    def test_untagged_url_is_refused_after_publication(self):
        result = self.publisher.run()
        altered = copy.deepcopy(result["finalRelease"])
        altered["assets"][0]["browser_download_url"] = altered["assets"][0]["browser_download_url"].replace(p.TAG, "untagged-abc123")
        with self.assertRaisesRegex(p.Rejected, "ASSET_DOWNLOAD_URL"):
            self.publisher.check_release(altered, False)

    def test_unconfigured_tag_target_and_false_new_qa_prevent_any_http(self):
        plan = copy.deepcopy(self.fixture[2])
        for key in p.QA_KEYS:
            changed = copy.deepcopy(plan); changed[key] = False
            with self.subTest(key=key), self.assertRaisesRegex(p.Rejected, "QA_AND_ROOT_GO_REQUIRED"):
                p.validate_plan(changed)
        with patch.object(p, "UPDATES_MAIN", None):
            with self.assertRaisesRegex(p.Rejected, "UPDATES_TARGET_NOT_CONFIGURED"):
                self.publisher.run()
        self.assertEqual(self.http.calls, [])

    def test_workflow_rerun_or_wrong_commit_never_calls_http(self):
        for key, value in [("GITHUB_RUN_ATTEMPT","2"),("RRM_EXPECTED_WORKFLOW_SHA","a"*40)]:
            with self.subTest(key=key):
                protected,bodies,plan,raw,go_raw,hashes,code,context=fixtures()
                context[key]=value
                http=FakeHTTP(protected,bodies,plan)
                publisher=p.Publisher(raw,go_raw,hashes,context,code,http,Path(self.temp.name)/(key+'.json'),sleep=lambda _:None)
                with self.assertRaises(p.Rejected): publisher.run()
                self.assertEqual(http.calls,[])

    def test_exact_fourteen_protected_windows_and_mac_assets_are_required(self):
        plan = copy.deepcopy(self.fixture[2])
        self.assertEqual(len(plan["protectedRelease"]["assets"]),14)
        self.assertEqual({a["name"] for a in plan["protectedRelease"]["assets"]},p.PROTECTED_ASSET_NAMES)
        plan["protectedRelease"]["assets"][0]["name"] = "unexpected-file.txt"
        with self.assertRaisesRegex(p.Rejected,"PROTECTED_113_EXACT_WINDOWS_AND_MAC_ASSETS"):
            p.validate_plan(plan)

    def test_real_113_windows_checksum_name_is_exact_and_legacy_name_is_refused(self):
        self.assertIn("SHA256SUMS-WINDOWS.txt", p.PROTECTED_ASSET_NAMES)
        self.assertNotIn("SHA256SUMS.txt", p.PROTECTED_ASSET_NAMES)
        plan = copy.deepcopy(self.fixture[2])
        checksum = next(a for a in plan["protectedRelease"]["assets"] if a["name"] == "SHA256SUMS-WINDOWS.txt")
        self.assertEqual(checksum["id"], 830987747)
        p.validate_plan(plan)
        checksum["name"] = "SHA256SUMS.txt"
        with self.assertRaisesRegex(p.Rejected, "PROTECTED_113_EXACT_WINDOWS_AND_MAC_ASSETS"):
            p.validate_plan(plan)

    def test_windows_checksum_identity_or_hash_drift_stops_before_new_release_writes(self):
        for field, value in [("id", 830987748), ("digest", "sha256:" + "b" * 64)]:
            with self.subTest(field=field):
                protected,bodies,plan,raw,go_raw,hashes,code,context=fixtures()
                http=FakeHTTP(protected,bodies,plan)
                checksum=next(a for a in http.protected["assets"] if a["name"]=="SHA256SUMS-WINDOWS.txt")
                checksum[field]=value
                publisher=p.Publisher(raw,go_raw,hashes,context,code,http,Path(self.temp.name)/(field+'-checksum.json'),sleep=lambda _:None)
                with self.assertRaisesRegex(p.Rejected,"PROTECTED_113_RELEASE_CHANGED"):
                    publisher.run()
                self.assertEqual([r for r in http.calls if r["method"]!="GET"],[])


if __name__ == "__main__":
    unittest.main(verbosity=2)

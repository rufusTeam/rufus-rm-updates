"""One reviewed Mac-only1.1.14 release; no replacement, deletion or write retry.

Products are pinned by the source manifest. The updates tag deliberately points
to the existing reviewed default-branch commit, avoiding Workflows-write grants.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent
REPO = "rufusTeam/rufus-rm-updates"
API = "https://api.github.com/repos/" + REPO
UPLOADS = "https://uploads.github.com/repos/" + REPO
S3 = "https://rufus-electron-app-downloads.s3.us-east-1.amazonaws.com/"
VERSION, TAG = "1.1.14", "v1.1.14"
BRANCH = "refs/heads/codex/rrm1114-mac-publisher-20261204"
CONFIG = json.loads((ROOT / "publication-config.json").read_bytes())
UPDATES_MAIN = CONFIG["updatesTagTargetCommit"]
PROTECTED_ID = 467024919
ASSET_NAMES = {f"RUFUS-Race-Manager-{VERSION}-{arch}.dmg{suffix}"
               for arch in ("arm64", "x64") for suffix in ("", ".blockmap")} | {
    "latest-mac.yml", f"RELEASE-NOTES-{VERSION}-MAC-EN.md",
    f"RELEASE-SOURCES-{VERSION}-MAC.json", "SHA256SUMS-MAC.txt"}
PROTECTED_ASSET_NAMES = {name.replace(VERSION, "1.1.13") for name in ASSET_NAMES} | {
    "RUFUS-Race-Manager-Setup-1.1.13.exe", "RUFUS-Race-Manager-Setup-1.1.13.exe.blockmap", "latest.yml",
    "RELEASE-NOTES-1.1.13-WINDOWS-EN.md", "RELEASE-SOURCES-1.1.13-WINDOWS.json", "SHA256SUMS-WINDOWS.txt"}
CODE_FILES = ("publish_mac.py", "test_publication.py", "build_plan.py", "publication-config.json")
QA_KEYS = ("macQaAccepted", "packageQaAccepted", "webQaAccepted", "productionFeatureQaAccepted",
           "phoneValidationQaAccepted", "legacyParticipantSaveQaAccepted", "groupConfigurationQaAccepted",
           "lateSaveAckQaAccepted", "calendarDateQaAccepted")
ASSET_FIELDS = ("id", "name", "size", "digest", "state", "content_type", "browser_download_url", "created_at", "updated_at")
RELEASE_FIELDS = ("id", "tag_name", "name", "body", "draft", "prerelease", "immutable", "target_commitish", "created_at", "published_at", "html_url")


def sha(body):
    return hashlib.sha256(body).hexdigest()


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


class Rejected(Exception):
    pass


def snapshot(release):
    return {**{k: release[k] for k in RELEASE_FIELDS}, "assets": sorted(
        ({k: a[k] for k in ASSET_FIELDS} for a in release["assets"]), key=lambda a: a["id"])}


def asset_map(assets):
    result = {a["name"]: a for a in assets}
    require(len(result) == len(assets), "DUPLICATE_ASSET_NAMES")
    return result


def asset_content_type(name):
    if name.endswith(".dmg"):
        return "application/x-apple-diskimage"
    if name.endswith(".json"):
        return "application/json"
    if name.endswith(".blockmap"):
        return "application/octet-stream"
    return "text/plain; charset=utf-8"


def validate_plan(plan, accepted=True):
    require(CONFIG["repository"] == REPO and CONFIG["version"] == VERSION and CONFIG["branch"] == BRANCH
            and CONFIG["protectedReleaseId"] == PROTECTED_ID, "PUBLICATION_CONFIG_SCOPE")
    require(isinstance(UPDATES_MAIN, str) and re.fullmatch(r"[0-9a-f]{40}", UPDATES_MAIN)
            and UPDATES_MAIN != "0" * 40, "UPDATES_TARGET_NOT_CONFIGURED")
    require(plan["schema"] == "rrm114-mac-new-release-v1", "PLAN_SCHEMA")
    require(plan["repository"] == REPO and plan["version"] == VERSION and plan["tag"] == TAG, "RELEASE_SCOPE")
    require(plan["operation"] == "createMacOnlyStableRelease" and plan["updatesTagTargetCommit"] == UPDATES_MAIN, "OPERATION_OR_TAG_TARGET")
    require(plan["expectedLatestReleaseId"] == PROTECTED_ID, "LATEST_BASELINE")
    require(plan["protectedRelease"]["id"] == PROTECTED_ID and plan["protectedRelease"]["tag_name"] == "v1.1.13", "PROTECTED_RELEASE")
    require(len(plan["protectedRelease"]["assets"]) == 14 and len(asset_map(plan["protectedRelease"]["assets"])) == 14, "PROTECT_ALL_113_ASSETS")
    require(set(asset_map(plan["protectedRelease"]["assets"])) == PROTECTED_ASSET_NAMES, "PROTECTED_113_EXACT_WINDOWS_AND_MAC_ASSETS")
    require(plan["protectedRelease"]["draft"] is False and plan["protectedRelease"]["prerelease"] is False and plan["protectedRelease"]["immutable"] is False, "PROTECTED_STATE")
    require(set(plan["sourcePins"]) == {"electron", "rrm", "backend"}, "SOURCE_PIN_KEYS")
    require(all(re.fullmatch(r"[0-9a-f]{40}", v or "") for v in plan["sourcePins"].values()), "SOURCE_PIN_FORMAT")
    require(plan["sourcePins"]["electron"] != "6d88797c246cd6e226a7de144af0200c7eb5dfeb", "OLD_112_SOURCE")
    require(plan["sourcePins"]["electron"] != "5123fa10bc260132752f1b28a1603904ab61f1e7", "OLD_113_SOURCE")
    require(re.fullmatch(re.escape(S3) + r"releases/1\.1\.14/mac-\d{8}-" + plan["sourcePins"]["electron"][:7] + "/", plan["s3Prefix"]), "IMMUTABLE_SOURCE_PREFIX")
    assets = asset_map(plan["macAssets"])
    require(set(assets) == ASSET_NAMES, "EXACT_EIGHT_MAC_ASSETS_REQUIRED")
    for a in assets.values():
        require(type(a["bytes"]) is int and 0 < a["bytes"] <= 256 * 1024 * 1024 and re.fullmatch(r"[0-9a-f]{64}", a["sha256"]), "ASSET_SIZE_HASH")
    require(isinstance(plan["releaseNotes"], str) and plan["releaseNotes"].startswith("# RUFUS Race Manager 1.1.14\n"), "NOTES_VERSION")
    require(0 < len(plan["releaseNotes"]) < 20000, "NOTES_LENGTH")
    for key in (*QA_KEYS, "rootGo"):
        require(type(plan[key]) is bool, "QA_BOOLEAN_REQUIRED")
        if accepted:
            require(plan[key] is True, "QA_AND_ROOT_GO_REQUIRED")
    proof = plan["qaProof"]
    require(proof["sourcePins"] == plan["sourcePins"], "QA_PROOF_SOURCE")
    packages = proof["packageChecks"]
    require(len(packages) == 2 and {p["architecture"] for p in packages} == {"arm64", "x64"}, "QA_BOTH_ARCHITECTURES")
    for package in packages:
        require(package["sourceCommit"] == plan["sourcePins"]["electron"] and package["version"] == VERSION
                and package["environment"] == "production", "QA_PACKAGE_SOURCE")
        require(all(package.get(k) is True for k in ("signedNotarizedStapledGatekeeper", "completeBackendStartup",
                    "nativePendingBodyReopenWithoutNetwork")), "QA_PACKAGE_GATES")
        require(re.fullmatch(r"[0-9a-f]{64}", package.get("receiptSha256", "")), "QA_PACKAGE_RECEIPT")
    visual = proof["nativeVisual"]
    require(visual["architecture"] in {"arm64", "x64"} and visual["sourceCommit"] == plan["sourcePins"]["electron"]
            and visual["version"] == VERSION and visual["environment"] == "production"
            and visual["status"] == "PASS" and re.fullmatch(r"[0-9a-f]{64}", visual.get("receiptSha256", "")), "QA_NATIVE_VISUAL")


def validate_bodies(bodies, plan):
    require(set(bodies) == ASSET_NAMES, "BODY_SET")
    assets = asset_map(plan["macAssets"])
    for name, body in bodies.items():
        require(len(body) == assets[name]["bytes"] and sha(body) == assets[name]["sha256"], "SOURCE_BODY_MISMATCH")
    manifest = json.loads(bodies[f"RELEASE-SOURCES-{VERSION}-MAC.json"])
    require(manifest["version"] == VERSION and manifest["environment"] == "production", "MANIFEST_SCOPE")
    require(manifest["buildSources"] == plan["sourcePins"] and manifest["macQaAccepted"] is True, "MANIFEST_SOURCE_OR_QA")
    packages = manifest["packageChecks"]
    require(len(packages) == 2 and {p["architecture"] for p in packages} == {"arm64", "x64"}, "BOTH_ARCHITECTURES")
    for p in packages:
        require(p["sourceCommit"] == plan["sourcePins"]["electron"] and p["environment"] == "production" and p["version"] == VERSION, "PACKAGE_SOURCE")
        require(p["signedNotarizedStapledGatekeeper"] is True and p["completeBackendStartup"] is True and p["nativePendingBodyReopenWithoutNetwork"] is True, "PACKAGE_CHECKS")
    binaries = {name for name in ASSET_NAMES if name.endswith((".dmg", ".blockmap"))}
    manifest_assets = asset_map(manifest["artifacts"])
    require(set(manifest_assets) == binaries and all(manifest_assets[name] == assets[name] for name in binaries), "MANIFEST_BINARY_MISMATCH")
    sums = bodies["SHA256SUMS-MAC.txt"].decode().splitlines()
    expected = {name: a["sha256"] for name, a in assets.items() if name != "SHA256SUMS-MAC.txt"}
    require(len(sums) == 7 and dict((line[66:], line[:64]) for line in sums if line[64:66] == "  ") == expected, "CHECKSUM_SET")
    metadata = bodies["latest-mac.yml"].decode()
    require(metadata.startswith("version: 1.1.14\n"), "FEED_VERSION")
    expected_feed = "version: 1.1.14\nfiles:\n"
    for arch in ("arm64", "x64"):
        name = f"RUFUS-Race-Manager-{VERSION}-{arch}.dmg"
        digest = base64.b64encode(hashlib.sha512(bodies[name]).digest()).decode()
        require(f"  - url: {name}\n    sha512: {digest}\n    size: {len(bodies[name])}\n" in metadata, "FEED_DIGEST")
        expected_feed += f"  - url: {name}\n    sha512: {digest}\n    size: {len(bodies[name])}\n"
    date = re.search(r"^releaseDate: '([0-9T:Z.\-]+)'$", metadata, re.M)
    require(date is not None, "FEED_DATE")
    expected_feed += f"path: {name}\nsha512: {digest}\nreleaseDate: '{date[1]}'\n"
    require(metadata == expected_feed, "EXACT_MAC_FEED_REQUIRED")
    require(bodies[f"RELEASE-NOTES-{VERSION}-MAC-EN.md"].decode() == plan["releaseNotes"], "NOTES_BODY")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class HTTPClient:
    """No retries. Token only sent to GitHub API/upload hosts, never asset CDNs."""
    def __init__(self, token):
        self.token = token
        self.opener = urllib.request.build_opener(NoRedirect())

    def __call__(self, method, url, data=None, auth=False, binary=False, _redirects=0):
        parsed = urllib.parse.urlparse(url)
        require(parsed.scheme == "https" and not parsed.username and not parsed.password, "HTTPS_ONLY")
        require(method in ("GET", "POST", "PATCH"), "HTTP_METHOD_REFUSED")
        require(method == "GET" or parsed.hostname in ("api.github.com", "uploads.github.com"), "NO_S3_OR_OTHER_WRITES")
        if auth:
            require(parsed.hostname in ("api.github.com", "uploads.github.com"), "TOKEN_DESTINATION")
            require(bool(self.token), "GITHUB_TOKEN_REQUIRED")
        headers = {"User-Agent": "rufus-reviewed-release-publisher", "Accept": "application/octet-stream" if binary and method == "GET" else "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "Cache-Control": "no-cache"}
        if auth:
            headers["Authorization"] = "Bearer " + self.token
        if data is not None:
            headers["Content-Type"] = "application/octet-stream" if binary else "application/json"
            if binary and method == "POST" and parsed.hostname == "uploads.github.com":
                names = urllib.parse.parse_qs(parsed.query).get("name", [])
                require(len(names) == 1 and names[0] in ASSET_NAMES, "UPLOAD_CONTENT_TYPE_SCOPE")
                headers["Content-Type"] = asset_content_type(names[0])
            headers["Content-Length"] = str(len(data))
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            response = self.opener.open(request, timeout=180)
        except urllib.error.HTTPError as error:
            response = error
        status = response.code
        if status in (301, 302, 303, 307, 308):
            require(method == "GET" and binary, "REDIRECT_REFUSED")
            require(_redirects < 3, "ASSET_REDIRECT_LIMIT")
            location = response.headers.get("Location", "")
            destination = urllib.parse.urlparse(location)
            require(destination.scheme == "https" and destination.hostname in ("release-assets.githubusercontent.com", "objects.githubusercontent.com"), "ASSET_REDIRECT_DESTINATION")
            # Deliberately new request with no Authorization header.
            return self("GET", location, auth=False, binary=True, _redirects=_redirects + 1)
        body = response.read(257 * 1024 * 1024)
        require(len(body) <= 256 * 1024 * 1024, "HTTP_BODY_TOO_LARGE")
        return status, body, dict(response.headers)


class Publisher:
    def __init__(self, plan_bytes, go_bytes, pins, context, code_bodies, client, receipt_path, sleep=time.sleep):
        self.raw, self.go_raw, self.pins, self.context = plan_bytes, go_bytes, pins, context
        self.code, self.client, self.path, self.sleep = code_bodies, client, Path(receipt_path), sleep
        self.plan, self.release_id, self.bodies = None, None, {}
        self.uploaded_ids, self.prior_ids = {}, set()
        self.phase, self.inflight = "INPUTS", False
        self.receipt = {"status": "STARTED", "version": VERSION, "startedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "steps": [], "mutations": [], "mutationRetries": 0, "s3Writes": 0, "windowsAssetWrites": 0}

    def persist(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        with temp.open("w") as handle:
            json.dump(self.receipt, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(self.path)

    def step(self, label, **data):
        self.phase = label
        self.receipt["steps"].append({"step": label, **data})
        self.persist()

    def get_api(self, suffix, allowed=(200,)):
        status, body, headers = self.client("GET", API + suffix, auth=True)
        require(status in allowed, "GET_API_HTTP_" + str(status))
        return status, json.loads(body) if body else None, headers

    def list_releases(self):
        result = []
        for page in range(1, 101):
            _, rows, headers = self.get_api(f"/releases?per_page=100&page={page}")
            require(isinstance(rows, list), "RELEASE_LIST_SHAPE")
            result.extend(rows)
            if 'rel="next"' not in headers.get("Link", headers.get("link", "")):
                return result
        raise Rejected("RELEASE_PAGINATION_LIMIT")

    def protected(self):
        _, release, _ = self.get_api(f"/releases/{PROTECTED_ID}")
        require(snapshot(release) == self.plan["protectedRelease"], "PROTECTED_113_RELEASE_CHANGED")

    def tag_commit(self):
        status, ref, _ = self.get_api("/git/ref/tags/" + TAG, allowed=(200, 404))
        if status == 404:
            return None
        require(ref.get("ref") == "refs/tags/" + TAG, "TAG_REF_SCOPE")
        node, seen = ref["object"], set()
        for _ in range(5):
            require(re.fullmatch(r"[0-9a-f]{40}", node.get("sha", "")), "TAG_OBJECT_SHA")
            if node.get("type") == "commit":
                return node["sha"]
            require(node.get("type") == "tag" and node["sha"] not in seen, "TAG_OBJECT_TYPE_OR_CYCLE")
            seen.add(node["sha"])
            _, annotated, _ = self.get_api("/git/tags/" + node["sha"])
            node = annotated["object"]
        raise Rejected("TAG_CHAIN_LIMIT")

    def inputs(self):
        require(self.go_raw is not None, "MISSING_GO")
        require(self.context.get("GITHUB_REPOSITORY") == REPO and self.context.get("GITHUB_REF") == BRANCH
                and self.context.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
                and self.context.get("GITHUB_RUN_ATTEMPT") == "1", "WORKFLOW_SCOPE")
        require(re.fullmatch(r"[0-9a-f]{40}", self.context.get("GITHUB_SHA", "")), "WORKFLOW_SHA")
        require(self.context.get("RRM_EXPECTED_WORKFLOW_SHA") == self.context["GITHUB_SHA"], "WORKFLOW_COMMIT_PIN")
        require(self.raw is not None and sha(self.raw) == self.pins.get("plan"), "PLAN_PIN")
        require(sha(self.go_raw) == self.pins.get("go"), "GO_PIN")
        self.plan, go = json.loads(self.raw), json.loads(self.go_raw)
        validate_plan(self.plan)
        require(go.get("schema") == "rrm114-mac-publication-go-v1" and go["rootGoAfterQa"] is True
                and go["planSha256"] == sha(self.raw) and go["sourcePins"] == self.plan["sourcePins"], "GO_SOURCE_OR_PLAN")
        require(set(self.code) == set(CODE_FILES) and set(go["codeSha256"]) == set(CODE_FILES), "CODE_SET")
        for name in CODE_FILES:
            require(sha(self.code[name]) == go["codeSha256"][name] == self.pins.get(name), "CODE_PIN")
        self.receipt.update(planSha256=sha(self.raw), goSha256=sha(self.go_raw), sourcePins=self.plan["sourcePins"], updatesTagTargetCommit=UPDATES_MAIN, workflowCommit=self.context["GITHUB_SHA"])
        self.step("INPUTS_ACCEPTED")

    def read_body(self, url, expected, auth=False):
        status, body, _ = self.client("GET", url, auth=auth, binary=True)
        require(status == 200 and len(body) == expected["bytes"] and sha(body) == expected["sha256"], "FULL_DOWNLOAD_HASH_OR_SIZE")
        return body

    def mutate(self, label, method, url, payload, binary=False):
        require(not any(row["label"] == label for row in self.receipt["mutations"]), "MUTATION_RETRY_REFUSED")
        if label == "CREATE_DRAFT":
            require(self.phase == "READY_TO_CREATE" and method == "POST" and url == API + "/releases", "CREATE_ENDPOINT")
            expected = {"tag_name": TAG, "target_commitish": UPDATES_MAIN, "name": "RUFUS Race Manager 1.1.14", "body": self.plan["releaseNotes"], "draft": True, "prerelease": False, "make_latest": "false", "generate_release_notes": False}
            require(payload == expected, "CREATE_PAYLOAD")
        elif label.startswith("UPLOAD:"):
            name = label.removeprefix("UPLOAD:")
            require(self.release_id and self.release_id != PROTECTED_ID and name in ASSET_NAMES and method == "POST", "UPLOAD_SCOPE")
            require(url == UPLOADS + f"/releases/{self.release_id}/assets?name=" + urllib.parse.quote(name, safe=""), "UPLOAD_ENDPOINT")
            require(binary and payload == self.bodies[name], "UPLOAD_BYTES")
        else:
            require(label == "PROMOTE" and self.phase == "PROMOTION_ACCEPTED" and self.release_id and self.release_id != PROTECTED_ID, "PROMOTION_GATE")
            require(method == "PATCH" and url == API + f"/releases/{self.release_id}" and payload == {"draft": False, "prerelease": False, "make_latest": "true"}, "PROMOTION_PAYLOAD")
        data = payload if binary else json.dumps(payload, separators=(",", ":")).encode()
        record = {"label": label, "method": method, "releaseId": self.release_id, "requestBytes": len(data), "requestSha256": sha(data), "state": "DISPATCHING"}
        self.receipt["mutations"].append(record)
        self.inflight = True
        self.persist()  # Durable local ledger before dispatch, including on timeout.
        status, body, _ = self.client(method, url, data=data, auth=True, binary=binary)
        record["responseStatus"] = status
        require(status == (200 if label == "PROMOTE" else 201), "MUTATION_HTTP_" + str(status))
        record["state"] = "RESPONSE_RECEIVED"
        self.inflight = False
        self.persist()
        return json.loads(body)

    def check_release(self, release, draft):
        require(release["id"] == self.release_id and release["tag_name"] == TAG and release["draft"] is draft and release["prerelease"] is False, "NEW_RELEASE_SCOPE")
        require(release["target_commitish"] == UPDATES_MAIN and release["body"] == self.plan["releaseNotes"], "NEW_RELEASE_BODY_OR_TARGET")
        require(release["name"] == "RUFUS Race Manager 1.1.14" and release.get("immutable") is False, "NEW_RELEASE_NAME_OR_IMMUTABLE_STATE")
        actual = asset_map(release["assets"])
        expected = asset_map(self.plan["macAssets"])
        require(set(actual) == ASSET_NAMES, "COMPLETE_EIGHT_ASSETS_REQUIRED")
        require(len({entry["id"] for entry in actual.values()}) == 8, "UNIQUE_ASSET_IDS_REQUIRED")
        for name, entry in actual.items():
            require(type(entry["id"]) is int and entry["id"] > 0 and entry["state"] == "uploaded", "UPLOADED_ASSET_ID")
            require(entry["size"] == expected[name]["bytes"] and entry["digest"] == "sha256:" + expected[name]["sha256"], "UPLOADED_ASSET_DIGEST")
            public_url = f"https://github.com/{REPO}/releases/download/{TAG}/" + urllib.parse.quote(name)
            draft_pattern = re.escape(f"https://github.com/{REPO}/releases/download/") + r"untagged-[0-9a-f]{1,64}/" + re.escape(urllib.parse.quote(name))
            require(entry["browser_download_url"] == public_url or (draft and re.fullmatch(draft_pattern, entry["browser_download_url"])), "ASSET_DOWNLOAD_URL")
            require(entry["id"] == self.uploaded_ids.get(name), "ASSET_ID_CHANGED_AFTER_UPLOAD")
        return actual

    def recover_read_only(self):
        recovery = {"automaticMutationRetry": False}
        try:
            status, release, _ = self.get_api("/releases/tags/" + TAG, allowed=(200, 404))
            recovery["tagStatus"] = status
            rows = self.list_releases()
            recovery["matchingReleases"] = [{"id": r["id"], "draft": r["draft"], "prerelease": r["prerelease"], "assets": [{k: a.get(k) for k in ("id", "name", "size", "digest", "state")} for a in r.get("assets", [])]} for r in rows if r.get("tag_name") == TAG]
            self.protected()
            recovery["protected113Unchanged"] = True
        except Exception as error:
            recovery["readErrorType"] = type(error).__name__
        self.receipt["recoveryReadOnly"] = recovery

    def run(self):
        try:
            self.inputs()
            self.protected()
            _, main, _ = self.get_api("/git/ref/heads/main")
            require(main["object"]["sha"] == UPDATES_MAIN, "UPDATES_MAIN_CHANGED")
            rows = self.list_releases()
            self.prior_ids = {row["id"] for row in rows}
            self.receipt["existing114"] = [{"id": row["id"], "draft": row["draft"], "prerelease": row["prerelease"]} for row in rows if row.get("tag_name") == TAG]
            require(not any(r.get("tag_name") == TAG for r in rows), "EXISTING_114_ABORT")
            status, _, _ = self.get_api("/releases/tags/" + TAG, allowed=(200, 404))
            require(status == 404, "EXISTING_114_TAG_ABORT")
            require(self.tag_commit() is None, "EXISTING_114_GIT_TAG_ABORT")
            _, latest, _ = self.get_api("/releases/latest")
            require(latest["id"] == PROTECTED_ID, "LATEST_CHANGED_BEFORE_CREATE")
            for entry in self.plan["macAssets"]:
                self.bodies[entry["name"]] = self.read_body(self.plan["s3Prefix"] + entry["name"], entry)
            validate_bodies(self.bodies, self.plan)
            self.step("READY_TO_CREATE", sourceAssetsVerified=8)
            release = self.mutate("CREATE_DRAFT", "POST", API + "/releases", {"tag_name": TAG, "target_commitish": UPDATES_MAIN, "name": "RUFUS Race Manager 1.1.14", "body": self.plan["releaseNotes"], "draft": True, "prerelease": False, "make_latest": "false", "generate_release_notes": False})
            require(type(release["id"]) is int and release["id"] > 0 and release["id"] not in self.prior_ids, "NEW_RELEASE_ID")
            self.release_id = release["id"]
            self.receipt["createdReleaseId"] = self.release_id
            require(release["draft"] is True and release["prerelease"] is False and release["tag_name"] == TAG and release["assets"] == [], "CREATED_DRAFT_STATE")
            require(release["name"] == "RUFUS Race Manager 1.1.14" and release.get("immutable") is False, "CREATED_DRAFT_NAME_OR_IMMUTABLE_STATE")
            require(release["upload_url"].split("{", 1)[0] == UPLOADS + f"/releases/{self.release_id}/assets", "RETURNED_UPLOAD_URL_SCOPE")
            self.step("DRAFT_CREATED", releaseId=self.release_id)
            authenticated = []
            for name in sorted(ASSET_NAMES):
                asset = self.mutate("UPLOAD:" + name, "POST", UPLOADS + f"/releases/{self.release_id}/assets?name=" + urllib.parse.quote(name, safe=""), self.bodies[name], binary=True)
                require(asset["name"] == name and type(asset["id"]) is int and asset["id"] > 0, "ASSET_RESPONSE_ID")
                self.uploaded_ids[name] = asset["id"]
                self.receipt["mutations"][-1]["assetId"] = asset["id"]
                self.persist()
                expected = asset_map(self.plan["macAssets"])[name]
                self.read_body(API + f"/releases/assets/{asset['id']}", expected, auth=True)
                authenticated.append({"id": asset["id"], "name": name, "bytes": expected["bytes"], "sha256": expected["sha256"]})
                self.step("DRAFT_ASSET_VERIFIED", assetId=asset["id"], name=name)
            _, release, _ = self.get_api(f"/releases/{self.release_id}")
            assets = self.check_release(release, True)
            require(len(authenticated) == 8, "AUTHENTICATED_DOWNLOADS_REQUIRED")
            self.protected()
            require([r["id"] for r in self.list_releases() if r.get("tag_name") == TAG] == [self.release_id], "DUPLICATE_114_BEFORE_PROMOTION")
            _, previous_latest, _ = self.get_api("/releases/latest")
            require(previous_latest["id"] == PROTECTED_ID, "LATEST_CHANGED_BEFORE_PROMOTION")
            before_tag = self.tag_commit()
            require(before_tag is None or before_tag == UPDATES_MAIN, "TAG_TARGET_CHANGED_BEFORE_PROMOTION")
            self.receipt["authenticatedDraftDownloads"] = authenticated
            self.step("PROMOTION_ACCEPTED", assets=8, authenticatedDownloads=8)
            promoted = self.mutate("PROMOTE", "PATCH", API + f"/releases/{self.release_id}", {"draft": False, "prerelease": False, "make_latest": "true"})
            self.check_release(promoted, False)
            self.step("PROMOTED", releaseId=self.release_id)
            self.receipt["latestReads"] = []
            for attempt in range(6):
                _, latest, _ = self.get_api("/releases/latest")
                self.receipt["latestReads"].append(latest["id"])
                if latest["id"] == self.release_id:
                    break
                self.persist()
                if attempt < 5:
                    self.sleep(2)
            require(latest["id"] == self.release_id, "LATEST_NOT_YET_OBSERVED_NO_REPATCH")
            _, published_tag, _ = self.get_api("/releases/tags/" + TAG)
            assets = self.check_release(published_tag, False)
            self.receipt["tagRefReads"] = []
            for attempt in range(6):
                actual_commit = self.tag_commit()
                self.receipt["tagRefReads"].append(actual_commit)
                require(actual_commit is None or actual_commit == UPDATES_MAIN, "PUBLISHED_GIT_TAG_TARGET_CHANGED")
                if actual_commit == UPDATES_MAIN:
                    break
                self.persist()
                if attempt < 5:
                    self.sleep(2)
            require(actual_commit == UPDATES_MAIN, "PUBLISHED_GIT_TAG_NOT_YET_OBSERVED_NO_REPATCH")
            public = []
            for name, asset in sorted(assets.items()):
                expected = asset_map(self.plan["macAssets"])[name]
                self.read_body(asset["browser_download_url"], expected)
                public.append({"id": asset["id"], "name": name, "bytes": expected["bytes"], "sha256": expected["sha256"]})
            self.protected()
            _, final, _ = self.get_api(f"/releases/{self.release_id}")
            self.check_release(final, False)
            self.receipt.update(status="COMPLETE_STABLE_LATEST_MAC_ONLY_VERIFIED", publicDownloads=public, finalRelease=snapshot(final), protected113Unchanged=True, windowsInstallerMutationEndpoints=0)
            self.step("COMPLETE", publicDownloads=8)
            return self.receipt
        except Exception as error:
            self.receipt.update(status="STOPPED_REQUIRES_READ_ONLY_REVIEW", errorType=type(error).__name__, reason=str(error) if isinstance(error, Rejected) else "UNEXPECTED_RUNTIME_ERROR", failedPhase=self.phase, uncertainMutation=self.inflight)
            if self.receipt["mutations"]:
                self.recover_read_only()
            raise
        finally:
            self.persist()


def main():
    if sys.argv[1:] != ["--execute-reviewed"]:
        print(json.dumps({"status":"PREPARED_NO_NETWORK", "requires":"--execute-reviewed plus frozen QA/GO/code pins and workflow context"}))
        return
    receipt = ROOT / "publication-receipt.json"
    pins = {"plan": os.environ.get("RRM_PUBLICATION_PLAN_SHA256"), "go": os.environ.get("RRM_PUBLICATION_GO_SHA256"), "publish_mac.py": os.environ.get("RRM_PUBLISHER_SHA256"), "test_publication.py": os.environ.get("RRM_TESTS_SHA256"), "build_plan.py": os.environ.get("RRM_PLAN_BUILDER_SHA256"), "publication-config.json": os.environ.get("RRM_PUBLICATION_CONFIG_SHA256")}
    plan_path, go_path = ROOT / "publication-plan.json", ROOT / "publication-go.json"
    plan_raw = plan_path.read_bytes() if plan_path.exists() else None
    go_raw = go_path.read_bytes() if go_path.exists() else None
    publisher = Publisher(plan_raw, go_raw, pins, dict(os.environ), {name: (ROOT / name).read_bytes() for name in CODE_FILES}, HTTPClient(os.environ.get("GITHUB_TOKEN", "")), receipt)
    try:
        publisher.run()
    except Exception:
        print(json.dumps({"status": publisher.receipt["status"], "phase": publisher.receipt.get("failedPhase"), "reason": publisher.receipt.get("reason"), "mutations": len(publisher.receipt["mutations"]), "receipt": str(receipt.relative_to(ROOT))}))
        raise SystemExit(1)
    print(json.dumps({"status": publisher.receipt["status"], "releaseId": publisher.release_id, "assets": 8, "mutationRetries": 0}))


if __name__ == "__main__":
    main()

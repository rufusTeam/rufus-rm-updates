"""Append accepted Mac assets to one existing stable release; no create/delete path."""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

REPOSITORY = "rufusTeam/rufus-rm-updates"
VERSION = "1.1.12"
TAG = "v" + VERSION
RELEASE_ID = 465243934
API = "https://api.github.com/repos/" + REPOSITORY
S3 = "https://rufus-electron-app-downloads.s3.us-east-1.amazonaws.com/"
BRANCH = "refs/heads/codex/rrm1112-mac-append-20261201"
ASSET_NAMES = {
    f"RUFUS-Race-Manager-{VERSION}-{arch}.dmg{suffix}"
    for arch in ("arm64", "x64") for suffix in ("", ".blockmap")
} | {"latest-mac.yml", f"RELEASE-NOTES-{VERSION}-MAC-EN.md",
     f"RELEASE-SOURCES-{VERSION}-MAC.json", "SHA256SUMS-MAC.txt"}
WINDOWS_NAMES = {"latest.yml", f"RELEASE-NOTES-{VERSION}-WINDOWS-EN.md",
                 f"RELEASE-SOURCES-{VERSION}-WINDOWS.json", "SHA256SUMS-WINDOWS.txt",
                 f"RUFUS-Race-Manager-Setup-{VERSION}.exe",
                 f"RUFUS-Race-Manager-Setup-{VERSION}.exe.blockmap"}
PROTECTED = [("v1.1.11", 464624989), ("v1.1.10", 458713908),
             ("v1.1.9", 454687283), ("v1.1.8", 450687888)]
BASELINE_SNAPSHOT_SHA256 = "d9e539f672dc89fd203b9eda2681a85b33e062ef8ea8c5d07d21f99fffb385a9"
PROTECTED_SNAPSHOT_SHA256 = "3b4be09fb3fccd212b9c0ba87582c012045f3a2e8a33d0304e573b04e2e97182"


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def asset_snapshot(asset):
    return {key: asset[key] for key in ("id", "name", "size", "digest", "state",
            "created_at", "updated_at", "browser_download_url", "content_type", "label")}


def asset_map(assets):
    result = {a["name"]: a for a in assets}
    assert len(result) == len(assets), "DUPLICATE_ASSET_NAMES"
    return result


def release_snapshot(release):
    return {**{k: release[k] for k in ("id", "tag_name", "name", "body", "draft", "prerelease",
             "target_commitish", "created_at", "published_at", "html_url")},
            "assets": sorted((asset_snapshot(a) for a in release["assets"]), key=lambda a: a["id"])}


def snapshot_sha(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def check_protected(actual, expected):
    for key in ("id", "tag_name", "name", "body", "draft", "prerelease",
                "target_commitish", "created_at", "published_at", "html_url"):
        assert actual[key] == expected[key], ("PROTECTED_RELEASE_CHANGED", key)
    got = sorted((asset_snapshot(a) for a in actual["assets"]), key=lambda a: a["id"])
    want = sorted((asset_snapshot(a) for a in expected["assets"]), key=lambda a: a["id"])
    assert got == want, "PROTECTED_ASSETS_CHANGED"


def validate_plan(plan, *, require_acceptance=True):
    assert plan["repository"] == REPOSITORY and plan["version"] == VERSION and plan["tag"] == TAG
    assert plan["operation"] == "appendMacToExistingPublishedRelease"
    assert plan["existingReleaseId"] == plan["expectedLatestReleaseId"] == RELEASE_ID
    assert type(plan["macQaAccepted"]) is bool and type(plan["rootGo"]) is bool
    assert not plan["rootGo"] or plan["macQaAccepted"], "ROOT_GO_REQUIRES_MAC_QA"
    if require_acceptance:
        assert plan["macQaAccepted"] is True and plan["rootGo"] is True, "ROOT_GO_AND_MAC_QA_REQUIRED"
    commit = plan["electronSourceCommit"]
    assert isinstance(commit, str) and re.fullmatch("[0-9a-f]{40}", commit)
    assert commit != "ed593ca513bb66a1cbb05ee11a6170be132058e0", "OLD_111_MAC_SOURCE"
    assert re.fullmatch(re.escape(S3) + r"releases/1\.1\.12/mac-\d{8}-" + commit[:7] + "/", plan["s3Prefix"])
    assert len(plan["macAssets"]) == 8 and set(asset_map(plan["macAssets"])) == ASSET_NAMES
    for asset in plan["macAssets"]:
        assert type(asset["bytes"]) is int and asset["bytes"] > 0
        assert re.fullmatch("[0-9a-f]{64}", asset["sha256"])
    baseline = plan["baselineRelease"]
    assert snapshot_sha(release_snapshot(baseline)) == BASELINE_SNAPSHOT_SHA256, "FROZEN_WINDOWS_BASELINE_CHANGED"
    assert snapshot_sha([release_snapshot(r) for r in plan["protectedReleases"]]) == PROTECTED_SNAPSHOT_SHA256, "FROZEN_HISTORICAL_BASELINE_CHANGED"
    assert baseline["id"] == RELEASE_ID and baseline["tag_name"] == TAG
    assert baseline["draft"] is False and baseline["prerelease"] is False
    assert len(baseline["assets"]) == 6 and set(asset_map(baseline["assets"])) == WINDOWS_NAMES
    exe = asset_map(baseline["assets"])[f"RUFUS-Race-Manager-Setup-{VERSION}.exe"]
    assert exe["size"] == 101374928 and exe["digest"] == "sha256:f6191b774ee658a848344751fd200c3a0fbfe9e239c444d13386f6daffaaa52b"
    assert [(r["tag_name"], r["id"]) for r in plan["protectedReleases"]] == PROTECTED
    assert all(len(r["assets"]) == 14 and len(asset_map(r["assets"])) == 14
               and r["draft"] is False and r["prerelease"] is False for r in plan["protectedReleases"])
    appendix = plan["macAppendix"]
    assert isinstance(appendix, str) and appendix.startswith("\n## macOS Apple silicon and Intel\n")
    assert "1.1.12" in appendix and "Install over" in appendix
    assert not re.search(r"stage-isolated|environment[^\n]*isolated", appendix, re.I)


def final_body(plan):
    return plan["baselineRelease"]["body"] + plan["macAppendix"]


def check_existing(release, plan, complete=False, body_final=False):
    baseline = plan["baselineRelease"]
    for key in ("id", "tag_name", "name", "draft", "prerelease", "target_commitish",
                "created_at", "published_at", "html_url"):
        assert release[key] == baseline[key], ("EXISTING_RELEASE_CHANGED", key)
    assert release["id"] == RELEASE_ID and not release["draft"] and not release["prerelease"]
    bodies = (final_body(plan),) if body_final else (baseline["body"], final_body(plan))
    assert release["body"] in bodies, "BODY_IS_NOT_EXACT_ADDITIVE_APPENDIX"
    actual = asset_map(release["assets"])
    assert WINDOWS_NAMES.issubset(actual) and set(actual).issubset(WINDOWS_NAMES | ASSET_NAMES), "UNEXPECTED_OR_MISSING_ASSET"
    before = asset_map(baseline["assets"])
    for name in WINDOWS_NAMES:
        assert asset_snapshot(actual[name]) == asset_snapshot(before[name]), ("WINDOWS_ASSET_CHANGED", name)
    expected = asset_map(plan["macAssets"])
    for name in set(actual) & ASSET_NAMES:
        asset = actual[name]
        assert asset["size"] == expected[name]["bytes"] and asset["digest"] == "sha256:" + expected[name]["sha256"], ("MAC_ASSET_COLLISION", name)
        assert asset["state"] == "uploaded", ("INCOMPLETE_MAC_ASSET", name)
        assert asset["browser_download_url"] == f"https://github.com/{REPOSITORY}/releases/download/{TAG}/" + urllib.parse.quote(name)
    if complete:
        assert len(actual) == 14 and set(actual) == WINDOWS_NAMES | ASSET_NAMES, "INCOMPLETE_MAC_APPEND"
    return actual


def validate_sources(sources, plan, *, require_acceptance=True):
    assert sources["version"] == VERSION and sources["environment"] == "production", "PRODUCTION_MANIFEST_REQUIRED"
    assert sources["buildSources"]["electron"] == plan["electronSourceCommit"]
    assert type(sources["macQaAccepted"]) is bool and sources["macQaAccepted"] == plan["macQaAccepted"]
    if require_acceptance:
        assert sources["macQaAccepted"] is True
    packages = sources["packageChecks"]
    assert len(packages) == 2 and {p["architecture"] for p in packages} == {"arm64", "x64"}
    for package in packages:
        assert package["sourceCommit"] == plan["electronSourceCommit"]
        assert package["environment"] == "production" and package["version"] == VERSION
        assert package["signedNotarizedStapledGatekeeper"] is True
        assert package["completeBackendStartup"] is True
        assert package["nativePendingBodyReopenWithoutNetwork"] is True
    artifacts = asset_map(sources["artifacts"])
    expected = asset_map(plan["macAssets"])
    binaries = {n for n in ASSET_NAMES if n.endswith((".dmg", ".blockmap"))}
    assert set(artifacts) == binaries
    assert all(artifacts[name] == expected[name] for name in binaries), "MANIFEST_BINARY_MISMATCH"


def validate_asset_bodies(bodies, plan, *, require_acceptance=True):
    expected = asset_map(plan["macAssets"])
    assert set(bodies) == ASSET_NAMES
    for name, body in bodies.items():
        assert len(body) == expected[name]["bytes"] and sha256(body) == expected[name]["sha256"], ("SOURCE_HASH_MISMATCH", name)
    validate_sources(json.loads(bodies[f"RELEASE-SOURCES-{VERSION}-MAC.json"]), plan, require_acceptance=require_acceptance)
    sums = bodies["SHA256SUMS-MAC.txt"].decode().splitlines()
    wanted = {name: expected[name]["sha256"] for name in ASSET_NAMES - {"SHA256SUMS-MAC.txt"}}
    assert len(sums) == 7
    assert dict((line[66:], line[:64]) for line in sums if line[64:66] == "  ") == wanted, "MAC_CHECKSUMS_MUST_BE_SEPARATE_AND_COMPLETE"
    metadata = bodies["latest-mac.yml"].decode()
    assert metadata.startswith("version: 1.1.12\n") and "1.1.11" not in metadata
    for arch in ("arm64", "x64"):
        name = f"RUFUS-Race-Manager-{VERSION}-{arch}.dmg"
        digest = base64.b64encode(hashlib.sha512(bodies[name]).digest()).decode()
        assert f"  - url: {name}\n    sha512: {digest}\n    size: {len(bodies[name])}\n" in metadata


def validate_mutation(url, method, data, plan):
    if method == "GET":
        return
    assert plan is not None, "MUTATION_REQUIRES_VALIDATED_PLAN"
    if method == "PATCH":
        assert url == API + f"/releases/{RELEASE_ID}"
        assert json.loads(data) == {"body": final_body(plan)}, "ONLY_EXACT_BODY_APPEND_PATCH_ALLOWED"
        return
    assert method == "POST", "CREATE_DELETE_REPLACE_FORBIDDEN"
    parsed = urllib.parse.urlparse(url)
    assert parsed.scheme == "https" and parsed.netloc == "uploads.github.com"
    assert parsed.path == f"/repos/{REPOSITORY}/releases/{RELEASE_ID}/assets", "ONLY_EXISTING_RELEASE_UPLOAD_ALLOWED"
    query = urllib.parse.parse_qs(parsed.query, strict_parsing=True)
    assert set(query) == {"name"} and len(query["name"]) == 1 and query["name"][0] in ASSET_NAMES
    expected = asset_map(plan["macAssets"])[query["name"][0]]
    assert len(data) == expected["bytes"] and sha256(data) == expected["sha256"]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, method="GET", data=None, token=None, plan=None, public_asset=False):
    validate_mutation(url, method, data, plan)
    parsed = urllib.parse.urlparse(url)
    assert parsed.scheme == "https" and parsed.username is None and parsed.password is None
    headers = {"User-Agent": "RUFUS-1.1.12-Mac-append", "Cache-Control": "no-cache"}
    if token:
        assert not public_asset and parsed.hostname in ("api.github.com", "uploads.github.com")
        headers.update(Authorization="Bearer " + token, Accept="application/vnd.github+json", **{"X-GitHub-Api-Version": "2022-11-28"})
    if data is not None:
        headers["Content-Type"] = "application/json" if method == "PATCH" else "application/octet-stream"
    for _ in range(4):
        try:
            with urllib.request.build_opener(NoRedirect()).open(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=180) as response:
                assert response.status in (200, 201)
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code not in (301, 302, 303, 307, 308) or method != "GET" or not public_asset:
                status = error.code
                error.close()
                raise RuntimeError(f"HTTP_{status}; mutation not retried") from None
            target = error.headers.get("Location", "")
            error.close()
            dest = urllib.parse.urlparse(target)
            assert dest.scheme == "https" and dest.username is None and dest.password is None
            assert dest.hostname in ("release-assets.githubusercontent.com", "objects.githubusercontent.com"), "UNREVIEWED_REDIRECT"
            assert token is None, "PUBLIC_DOWNLOAD_MUST_BE_UNAUTHENTICATED"
            url = target
    raise RuntimeError("PUBLIC_ASSET_REDIRECT_LIMIT")


def api(path, token, method="GET", body=None, plan=None):
    data = None if body is None else json.dumps(body).encode()
    return json.loads(request(API + path, method, data, token, plan))


def verify_protected(plan, token):
    assert api("/releases/latest", token)["id"] == RELEASE_ID, "LATEST_CHANGED"
    for baseline in plan["protectedReleases"]:
        check_protected(api("/releases/" + str(baseline["id"]), token), baseline)


def main():
    root = Path(__file__).resolve().parent
    raw_plan = (root / "publication-plan.json").read_bytes()
    plan = json.loads(raw_plan)
    validate_plan(plan)
    go = json.loads((root / "publication-go.json").read_text())
    assert go["rootGoAfterMacQa"] is True and go["planSha256"] == sha256(raw_plan), "FROZEN_PLAN_GO_REQUIRED"
    assert os.environ.get("GITHUB_REPOSITORY") == REPOSITORY and os.environ.get("GITHUB_REF") == BRANCH
    publication_commit = os.environ["GITHUB_SHA"]
    assert re.fullmatch("[0-9a-f]{40}", publication_commit)
    token = os.environ["GITHUB_TOKEN"]
    # Freeze and verify all production bodies before any GitHub mutation.
    bodies = {a["name"]: request(plan["s3Prefix"] + urllib.parse.quote(a["name"])) for a in plan["macAssets"]}
    validate_asset_bodies(bodies, plan)
    verify_protected(plan, token)
    release = api(f"/releases/{RELEASE_ID}", token)
    existing = check_existing(release, plan)
    for asset in sorted(plan["macAssets"], key=lambda a: (a["name"] == "latest-mac.yml", a["name"])):
        if asset["name"] in existing:
            continue
        # Fresh release/Windows guard before every upload. No retries after uncertain writes.
        existing = check_existing(api(f"/releases/{RELEASE_ID}", token), plan)
        assert asset["name"] not in existing
        url = f"https://uploads.github.com/repos/{REPOSITORY}/releases/{RELEASE_ID}/assets?name=" + urllib.parse.quote(asset["name"])
        uploaded = json.loads(request(url, "POST", bodies[asset["name"]], token, plan))
        assert uploaded["size"] == asset["bytes"] and uploaded["digest"] == "sha256:" + asset["sha256"] and uploaded["state"] == "uploaded"
        print(json.dumps({"uploaded": asset["name"], "id": uploaded["id"], "sha256": asset["sha256"]}), flush=True)
    release = api(f"/releases/{RELEASE_ID}", token)
    actual = check_existing(release, plan, complete=True)
    downloads = []
    # All fourteen downloads are public and have no Authorization header.
    for name, asset in sorted(actual.items()):
        body = request(asset["browser_download_url"], public_asset=True)
        assert len(body) == asset["size"] and "sha256:" + sha256(body) == asset["digest"], ("PUBLIC_DOWNLOAD_MISMATCH", name)
        downloads.append({"name": name, "bytes": len(body), "sha256": sha256(body), "publicUnauthenticated": True})
    verify_protected(plan, token)
    release = api(f"/releases/{RELEASE_ID}", token)
    check_existing(release, plan, complete=True)
    if release["body"] != final_body(plan):
        api(f"/releases/{RELEASE_ID}", token, "PATCH", {"body": final_body(plan)}, plan)
    final = api(f"/releases/{RELEASE_ID}", token)
    check_existing(final, plan, complete=True, body_final=True)
    assert sorted((asset_snapshot(a) for a in final["assets"]), key=lambda a: a["id"]) == sorted((asset_snapshot(a) for a in release["assets"]), key=lambda a: a["id"])
    verify_protected(plan, token)
    receipt = {"status": "MAC_APPENDED_TO_EXISTING_STABLE_RELEASE_VERIFIED", "releaseId": RELEASE_ID,
               "tag": TAG, "draft": False, "prerelease": False, "stableLatestReleaseId": RELEASE_ID,
               "windowsAssetsUnchanged": True, "protectedReleasesUnchanged": True,
               "publicDownloads": downloads, "assets": [asset_snapshot(a) for a in final["assets"]],
               "planSha256": sha256(raw_plan), "publicationCommit": publication_commit}
    (root / "publication-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()

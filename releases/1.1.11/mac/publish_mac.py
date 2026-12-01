"""One-use, guarded draft publisher. Never prints credentials or signed URLs."""

import hashlib
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

REPOSITORY = "rufusTeam/rufus-rm-updates"
TAG = "v1.1.11"
API = "https://api.github.com/repos/" + REPOSITORY
S3_PREFIX = "https://rufus-electron-app-downloads.s3.us-east-1.amazonaws.com/releases/1.1.11/mac-20261201-ed593ca/"
ASSET_NAMES = {
    "RUFUS-Race-Manager-1.1.11-arm64.dmg",
    "RUFUS-Race-Manager-1.1.11-arm64.dmg.blockmap",
    "RUFUS-Race-Manager-1.1.11-x64.dmg",
    "RUFUS-Race-Manager-1.1.11-x64.dmg.blockmap",
    "latest-mac.yml",
    "RELEASE-NOTES-1.1.11-MAC-EN.md",
    "RELEASE-SOURCES-1.1.11-MAC.json",
    "SHA256SUMS-MAC.txt",
}


def asset_snapshot(asset):
    return {key: asset[key] for key in ("id", "name", "size", "digest", "updated_at")}


def validate_plan(plan):
    assert plan["repository"] == REPOSITORY
    assert plan["tag"] == TAG and plan["version"] == "1.1.11"
    assert plan["draft"] is True and plan["prerelease"] is False
    assert plan["s3Prefix"] == S3_PREFIX
    assert plan["electronSourceCommit"] == "ed593ca513bb66a1cbb05ee11a6170be132058e0"
    assert len(plan["macAssets"]) == len(ASSET_NAMES) == 8
    assert {a["name"] for a in plan["macAssets"]} == ASSET_NAMES
    assert len({a["name"] for a in plan["macAssets"]}) == 8
    assert [r["tag_name"] for r in plan["protectedReleases"]] == ["v1.1.10", "v1.1.9", "v1.1.8"]
    assert plan["protectedReleases"][0]["id"] == plan["expectedLatestReleaseId"] == 458713908
    assert all(len(r["assets"]) == 14 for r in plan["protectedReleases"])
    assert len({r["id"] for r in plan["protectedReleases"]}) == 3
    assert plan["macQaAccepted"] is True
    for asset in plan["macAssets"]:
        assert isinstance(asset["bytes"], int) and asset["bytes"] > 0
        assert re.fullmatch("[a-f0-9]{64}", asset["sha256"])
    assert isinstance(plan["title"], str) and plan["title"]
    assert isinstance(plan["body"], str) and "Windows" in plan["body"]


def check_protected(actual, expected):
    for key in ("id", "tag_name", "name", "body", "draft", "prerelease", "target_commitish"):
        assert actual[key] == expected[key], ("PROTECTED_RELEASE_CHANGED", key)
    got = sorted((asset_snapshot(a) for a in actual["assets"]), key=lambda a: a["id"])
    want = sorted((asset_snapshot(a) for a in expected["assets"]), key=lambda a: a["id"])
    assert got == want, "PROTECTED_ASSETS_CHANGED"


def check_draft(release, plan, publication_commit):
    validate_plan(plan)
    assert release["tag_name"] == TAG
    assert release["draft"] is True and release["prerelease"] is False
    assert release["name"] == plan["title"] and release["body"] == plan["body"]
    assert re.fullmatch("[0-9a-f]{40}", publication_commit)
    assert release["target_commitish"] == publication_commit
    expected = {a["name"]: a for a in plan["macAssets"]}
    actual = {a["name"]: a for a in release["assets"]}
    assert len(actual) == len(release["assets"]), "DUPLICATE_ASSET_NAMES"
    assert set(actual).issubset(ASSET_NAMES), "UNEXPECTED_ASSETS_IN_DRAFT"
    for name in actual:
        assert actual[name]["size"] == expected[name]["bytes"], (name, "SIZE_MISMATCH")
        assert actual[name]["digest"] == "sha256:" + expected[name]["sha256"], (name, "DIGEST_MISMATCH")
        assert actual[name]["state"] == "uploaded", (name, "INCOMPLETE_UPLOAD")
    return actual


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, method="GET", data=None, token=None, content_type=None, octet=False):
    parsed = urllib.parse.urlparse(url)
    assert parsed.scheme == "https" and parsed.username is None and parsed.password is None
    headers = {"User-Agent": "RUFUS-1.1.11-Mac-draft-publication", "Cache-Control": "no-cache"}
    if token:
        assert parsed.hostname in ("api.github.com", "uploads.github.com")
        headers.update(Authorization="Bearer " + token,
                       Accept="application/octet-stream" if octet else "application/vnd.github+json",
                       **{"X-GitHub-Api-Version": "2022-11-28"})
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # Do not let urllib carry an Authorization header to a redirect destination.
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=180) as response:
            assert response.status in (200, 201)
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code not in (301, 302, 303, 307, 308) or method != "GET":
            status = error.code
            error.close()
            raise RuntimeError(f"HTTP_{status}; mutation not retried") from None
        target = error.headers.get("Location", "")
        error.close()
        dest = urllib.parse.urlparse(target)
        assert dest.scheme == "https" and dest.username is None and dest.password is None
        assert dest.hostname in ("release-assets.githubusercontent.com", "objects.githubusercontent.com"), "UNREVIEWED_REDIRECT"
        assert octet, "ONLY_ASSET_DOWNLOAD_MAY_REDIRECT"
        # A completely new unauthenticated request follows the signed Location.
        try:
            with urllib.request.build_opener(NoRedirect()).open(
                urllib.request.Request(target, headers={"User-Agent": headers["User-Agent"]}), timeout=180
            ) as response:
                assert response.status == 200
                return response.read()
        except urllib.error.HTTPError as second:
            status = second.code
            second.close()
            raise RuntimeError(f"ASSET_REDIRECT_HTTP_{status}") from None


def api(path, token, method="GET", body=None):
    payload = None if body is None else json.dumps(body).encode()
    return json.loads(request(API + path, method, payload, token, "application/json" if body is not None else None))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def verify_protected(plan, token):
    assert api("/releases/latest", token)["id"] == plan["expectedLatestReleaseId"]
    for expected in plan["protectedReleases"]:
        check_protected(api("/releases/" + str(expected["id"]), token), expected)


def find_draft(token):
    found = []
    for page in range(1, 21):
        releases = api(f"/releases?per_page=100&page={page}", token)
        found.extend(r for r in releases if r["tag_name"] == TAG)
        if len(releases) < 100:
            break
    else:
        raise RuntimeError("RELEASE_PAGINATION_BOUND_EXCEEDED")
    assert len(found) <= 1, "DUPLICATE_TAG_RELEASES"
    return found[0] if found else None


def main():
    root = Path(__file__).resolve().parent
    plan = json.loads((root / "publication-plan.json").read_text())
    validate_plan(plan)
    assert os.environ.get("GITHUB_REPOSITORY") == REPOSITORY
    assert os.environ.get("GITHUB_REF") == "refs/heads/codex/rrm1111-mac-publish-20261201"
    publication_commit = os.environ["GITHUB_SHA"]
    assert re.fullmatch("[0-9a-f]{40}", publication_commit)
    token = os.environ["GITHUB_TOKEN"]
    output = root / "verified-assets"
    output.mkdir(exist_ok=True)
    # Every source body is verified before the first GitHub write.
    for asset in plan["macAssets"]:
        body = request(plan["s3Prefix"] + urllib.parse.quote(asset["name"]))
        assert len(body) == asset["bytes"] and sha256(body) == asset["sha256"]
        (output / asset["name"]).write_bytes(body)
    verify_protected(plan, token)
    current = find_draft(token)
    if current is None:
        # Exactly one POST; an uncertain result stops for a subsequent read/reconciliation.
        current = api("/releases", token, "POST", {
            "tag_name": TAG, "target_commitish": publication_commit,
            "name": plan["title"], "body": plan["body"], "draft": True,
            "prerelease": False, "generate_release_notes": False, "make_latest": "false",
        })
    existing = check_draft(current, plan, publication_commit)
    release_id = current["id"]
    print(json.dumps({"draftReleaseId": release_id, "tag": TAG, "draft": True}), flush=True)
    for asset in sorted(plan["macAssets"], key=lambda a: (a["name"] == "latest-mac.yml", a["name"])):
        if asset["name"] in existing:
            continue
        url = f"https://uploads.github.com/repos/{REPOSITORY}/releases/{release_id}/assets?name=" + urllib.parse.quote(asset["name"])
        uploaded = json.loads(request(url, "POST", (output / asset["name"]).read_bytes(), token, "application/octet-stream"))
        assert uploaded["size"] == asset["bytes"] and uploaded["digest"] == "sha256:" + asset["sha256"]
        print(json.dumps({"uploaded": asset["name"], "id": uploaded["id"], "bytes": uploaded["size"], "sha256": asset["sha256"]}), flush=True)
    current = api("/releases/" + str(release_id), token)
    actual = check_draft(current, plan, publication_commit)
    assert set(actual) == ASSET_NAMES
    downloads = []
    for asset in plan["macAssets"]:
        body = request(API + "/releases/assets/" + str(actual[asset["name"]]["id"]), token=token, octet=True)
        assert len(body) == asset["bytes"] and sha256(body) == asset["sha256"]
        downloads.append({"name": asset["name"], "bytes": len(body), "sha256": sha256(body), "authenticatedDraftDownload": True})
    accepted_assets = sorted((asset_snapshot(a) for a in current["assets"]), key=lambda a: a["id"])
    verify_protected(plan, token)
    current = api("/releases/" + str(release_id), token)
    final_assets = check_draft(current, plan, publication_commit)
    assert set(final_assets) == ASSET_NAMES
    assert sorted((asset_snapshot(a) for a in current["assets"]), key=lambda a: a["id"]) == accepted_assets
    receipt = {"status": "DRAFT_VERIFIED_MAC_ONLY", "releaseId": release_id, "tag": TAG,
               "draft": True, "prerelease": False, "stableLatestUnchanged": plan["expectedLatestReleaseId"],
               "assets": [asset_snapshot(a) for a in current["assets"]],
               "macAuthenticatedDraftDownloads": downloads, "protectedReleasesUnchanged": True,
               "publicGithubDownloadsClaimed": False, "publicationCommit": publication_commit}
    (root / "publication-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()

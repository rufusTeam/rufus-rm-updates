import copy
import io
import unittest
from unittest.mock import patch
import urllib.error

import publish_mac as publisher

COMMIT = "a" * 40


def plan_fixture():
    protected = []
    for version, identity in (("1.1.10", 458713908), ("1.1.9", 454687283), ("1.1.8", 450687888)):
        protected.append({"id": identity, "tag_name": "v" + version, "name": "Existing " + version,
                          "body": "Previous release", "draft": False, "prerelease": False,
                          "target_commitish": "b" * 40,
                          "assets": [{"id": i, "name": "asset" + str(i), "size": 1,
                                      "digest": "sha256:" + "b" * 64, "updated_at": "2026-11-26T00:00:00Z"}
                                     for i in range(14)]})
    return {"repository": publisher.REPOSITORY, "tag": publisher.TAG, "version": "1.1.11",
            "draft": True, "prerelease": False, "s3Prefix": publisher.S3_PREFIX,
            "electronSourceCommit": "ed593ca513bb66a1cbb05ee11a6170be132058e0",
            "protectedReleases": protected, "expectedLatestReleaseId": 458713908,
            "macQaAccepted": True, "title": "RUFUS Race Manager 1.1.11", "body": "Windows pending.",
            "macAssets": [{"name": name, "bytes": 1, "sha256": "a" * 64} for name in sorted(publisher.ASSET_NAMES)]}


def release_fixture(plan):
    return {"id": 999, "tag_name": publisher.TAG, "draft": True, "prerelease": False,
            "target_commitish": COMMIT, "name": plan["title"], "body": plan["body"],
            "assets": [{"id": i, "name": a["name"], "size": a["bytes"], "digest": "sha256:" + a["sha256"],
                        "state": "uploaded", "updated_at": "2026-12-01T00:00:00Z"}
                       for i, a in enumerate(plan["macAssets"])]}


class Response:
    status = 200

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


class PublicationGuards(unittest.TestCase):
    def test_exact_mac_only_plan(self):
        plan = plan_fixture()
        publisher.validate_plan(plan)
        self.assertEqual(len(publisher.check_draft(release_fixture(plan), plan, COMMIT)), 8)

    def test_unknown_asset_or_duplicate_rejected(self):
        for mutation in (lambda p: p["macAssets"].append(dict(p["macAssets"][0])),
                         lambda p: p["macAssets"][0].update(name="latest.yml")):
            plan = plan_fixture()
            mutation(plan)
            with self.assertRaises(AssertionError):
                publisher.validate_plan(plan)

    def test_unaccepted_or_altered_identity_rejected(self):
        for key, value in (("macQaAccepted", False), ("draft", False), ("prerelease", True),
                           ("electronSourceCommit", "f" * 40), ("repository", "other/repo"),
                           ("s3Prefix", "https://example.org/")):
            plan = plan_fixture()
            plan[key] = value
            with self.assertRaises(AssertionError):
                publisher.validate_plan(plan)

    def test_windows_or_unknown_asset_in_new_draft_rejected(self):
        plan = plan_fixture()
        release = release_fixture(plan)
        release["assets"].append({"name": "latest.yml"})
        with self.assertRaises(AssertionError):
            publisher.check_draft(release, plan, COMMIT)

    def test_asset_size_digest_or_state_change_rejected(self):
        plan = plan_fixture()
        for key, value in (("size", 2), ("digest", "sha256:" + "c" * 64), ("state", "starter")):
            release = release_fixture(plan)
            release["assets"][0][key] = value
            with self.assertRaises(AssertionError):
                publisher.check_draft(release, plan, COMMIT)

    def test_published_prerelease_or_different_commit_rejected(self):
        plan = plan_fixture()
        for key, value in (("draft", False), ("prerelease", True), ("target_commitish", "c" * 40)):
            release = release_fixture(plan)
            release[key] = value
            with self.assertRaises(AssertionError):
                publisher.check_draft(release, plan, COMMIT)

    def test_protected_release_metadata_or_asset_change_rejected(self):
        expected = plan_fixture()["protectedReleases"][0]
        publisher.check_protected(copy.deepcopy(expected), expected)
        for key in ("body", "target_commitish", "draft"):
            actual = copy.deepcopy(expected)
            actual[key] = "changed"
            with self.assertRaises(AssertionError):
                publisher.check_protected(actual, expected)
        for key in ("id", "size", "digest", "updated_at"):
            actual = copy.deepcopy(expected)
            actual["assets"][0][key] = 100 if key in ("id", "size") else "changed"
            with self.assertRaises(AssertionError):
                publisher.check_protected(actual, expected)

    def test_authentication_never_sent_to_other_host(self):
        with self.assertRaises(AssertionError):
            publisher.request("https://example.org/file", token="synthetic-not-real")

    def test_draft_asset_redirect_strips_authorization(self):
        seen = []

        class Opener:
            def open(self, request, timeout):
                seen.append(request)
                if len(seen) == 1:
                    raise urllib.error.HTTPError(request.full_url, 302, "Found",
                                                 {"Location": "https://release-assets.githubusercontent.com/synthetic?not-a-real-signature"}, io.BytesIO())
                return Response(b"verified-body")

        with patch.object(publisher.urllib.request, "build_opener", return_value=Opener()):
            self.assertEqual(publisher.request(publisher.API + "/releases/assets/1", token="synthetic-not-real", octet=True), b"verified-body")
        self.assertIn("Authorization", seen[0].headers)
        self.assertNotIn("Authorization", seen[1].headers)
        self.assertEqual(len(seen), 2)

    def test_uncertain_mutation_not_retried_or_redirected(self):
        for status in (302, 500):
            count = []

            class Opener:
                def open(self, request, timeout):
                    count.append(request)
                    raise urllib.error.HTTPError(request.full_url, status, "Synthetic failure",
                                                 {"Location": "https://example.org/do-not-follow"}, io.BytesIO())

            with patch.object(publisher.urllib.request, "build_opener", return_value=Opener()):
                with self.assertRaises(RuntimeError):
                    publisher.request(publisher.API + "/releases", method="POST", data=b"{}", token="synthetic-not-real")
            self.assertEqual(len(count), 1)


if __name__ == "__main__":
    unittest.main()

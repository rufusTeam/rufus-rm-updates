"""Offline safety tests. Fixtures never authorize an actual publication."""

import base64
import copy
import hashlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse

import publish_mac as publisher


COMMIT = "f" * 40
OLD_COMMIT = "ed593ca513bb66a1cbb05ee11a6170be132058e0"
PLAN_PATH = Path(__file__).with_name("publication-plan.json")
ASSET_FIELDS = ("id", "name", "size", "digest", "state", "created_at",
                "updated_at", "browser_download_url", "content_type", "label")
RELEASE_FIELDS = ("id", "tag_name", "name", "draft", "prerelease",
                  "target_commitish", "created_at", "published_at", "html_url")


def descriptor(name, body):
    return {"name": name, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}


def fixture():
    """Use the frozen public baseline, with small synthetic Mac content only."""
    plan = json.loads(PLAN_PATH.read_text())
    plan.update(macQaAccepted=True, rootGo=True, electronSourceCommit=COMMIT,
                s3Prefix=publisher.S3 + "releases/1.1.12/mac-20261201-fffffff/",
                macAppendix="\n## macOS Apple silicon and Intel\n\n1.1.12: Install over the existing application.\n")
    bodies = {name: ("synthetic production Mac fixture: " + name).encode()
              for name in publisher.ASSET_NAMES if name.endswith((".dmg", ".blockmap"))}
    bodies["RELEASE-NOTES-1.1.12-MAC-EN.md"] = b"Synthetic Mac 1.1.12 notes.\n"
    metadata = ["version: 1.1.12", "files:"]
    for arch in ("arm64", "x64"):
        name = f"RUFUS-Race-Manager-1.1.12-{arch}.dmg"
        digest = base64.b64encode(hashlib.sha512(bodies[name]).digest()).decode()
        metadata += ["  - url: " + name, "    sha512: " + digest,
                     "    size: " + str(len(bodies[name]))]
    bodies["latest-mac.yml"] = ("\n".join(metadata) + "\n").encode()
    sources = {"version": "1.1.12", "environment": "production",
               "buildSources": {"electron": COMMIT}, "macQaAccepted": True,
               "packageChecks": [{"architecture": arch, "sourceCommit": COMMIT,
                                  "environment": "production", "version": "1.1.12",
                                  "signedNotarizedStapledGatekeeper": True,
                                  "completeBackendStartup": True,
                                  "nativePendingBodyReopenWithoutNetwork": True}
                                 for arch in ("arm64", "x64")],
               "artifacts": [descriptor(name, body) for name, body in sorted(bodies.items())
                             if name.endswith((".dmg", ".blockmap"))]}
    bodies["RELEASE-SOURCES-1.1.12-MAC.json"] = json.dumps(sources, sort_keys=True).encode()
    bodies["SHA256SUMS-MAC.txt"] = "".join(
        hashlib.sha256(body).hexdigest() + "  " + name + "\n"
        for name, body in sorted(bodies.items())).encode()
    plan["macAssets"] = [descriptor(name, body) for name, body in sorted(bodies.items())]
    return plan, bodies, sources


def release_fixture(plan, count=8, final_body=False):
    release = copy.deepcopy(plan["baselineRelease"])
    for index, asset in enumerate(plan["macAssets"][:count]):
        release["assets"].append({
            "id": 990000000 + index, "name": asset["name"], "size": asset["bytes"],
            "digest": "sha256:" + asset["sha256"], "state": "uploaded",
            "created_at": "2026-12-01T22:00:00Z", "updated_at": "2026-12-01T22:00:00Z",
            "browser_download_url": f"https://github.com/{publisher.REPOSITORY}/releases/download/{publisher.TAG}/" + urllib.parse.quote(asset["name"]),
            "content_type": "application/octet-stream", "label": ""})
    if final_body:
        release["body"] = publisher.final_body(plan)
    return release


def changed(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 1
    return str(value) + "-changed"


def upload_url(name, identity=publisher.RELEASE_ID):
    return f"https://uploads.github.com/repos/{publisher.REPOSITORY}/releases/{identity}/assets?name=" + urllib.parse.quote(name)


class Response:
    status = 200

    def __init__(self, body=b"ok"):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


class PublicationGuards(unittest.TestCase):
    def setUp(self):
        # Every test fails closed if a path accidentally reaches the network.
        self.network = patch.object(publisher.urllib.request, "build_opener",
                                    side_effect=AssertionError("NETWORK_FORBIDDEN_IN_TESTS"))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.plan, self.bodies, self.sources = fixture()

    def test_skeleton_does_not_authorize_publication(self):
        # Keep this negative test valid when the real plan is frozen after QA.
        skeleton = copy.deepcopy(self.plan)
        skeleton.update(rootGo=False, macQaAccepted=False)
        with self.assertRaises((AssertionError, TypeError)):
            publisher.validate_plan(skeleton)

    def test_complete_plan_and_eight_production_bodies_are_accepted(self):
        publisher.validate_plan(self.plan)
        publisher.validate_asset_bodies(self.bodies, self.plan)

    def test_explicit_local_preparation_never_authorizes_publisher_or_s3(self):
        plan = copy.deepcopy(self.plan)
        plan.update(macQaAccepted=False, rootGo=False)
        publisher.validate_plan(plan, require_acceptance=False)
        with self.assertRaisesRegex(AssertionError, "ROOT_GO_AND_MAC_QA_REQUIRED"):
            publisher.validate_plan(plan)
        sources = copy.deepcopy(self.sources)
        sources["macQaAccepted"] = False
        publisher.validate_sources(sources, plan, require_acceptance=False)
        with self.assertRaises(AssertionError):
            publisher.validate_sources(sources, plan)
        bodies = copy.deepcopy(self.bodies)
        bodies["RELEASE-SOURCES-1.1.12-MAC.json"] = json.dumps(sources, sort_keys=True).encode()
        bodies["SHA256SUMS-MAC.txt"] = "".join(
            hashlib.sha256(body).hexdigest() + "  " + name + "\n"
            for name, body in sorted(bodies.items()) if name != "SHA256SUMS-MAC.txt").encode()
        plan["macAssets"] = [descriptor(name, body) for name, body in sorted(bodies.items())]
        publisher.validate_asset_bodies(bodies, plan, require_acceptance=False)
        with self.assertRaises(AssertionError):
            publisher.validate_asset_bodies(bodies, plan)

    def test_local_preparation_cannot_mix_source_qa_or_root_go_with_unaccepted_qa(self):
        plan = copy.deepcopy(self.plan)
        plan.update(macQaAccepted=False, rootGo=True)
        with self.assertRaisesRegex(AssertionError, "ROOT_GO_REQUIRES_MAC_QA"):
            publisher.validate_plan(plan, require_acceptance=False)
        plan["rootGo"] = False
        with self.assertRaises(AssertionError):
            publisher.validate_sources(self.sources, plan, require_acceptance=False)
        self.assertEqual(len(self.plan["macAssets"]), 8)

    def test_plan_identity_and_go_are_fixed(self):
        mutations = {"repository": "other/repo", "version": "1.1.11", "tag": "v1.1.11",
                     "operation": "createDraft", "existingReleaseId": 1,
                     "expectedLatestReleaseId": 1, "macQaAccepted": False, "rootGo": False}
        for field, value in mutations.items():
            with self.subTest(field=field):
                plan = copy.deepcopy(self.plan)
                plan[field] = value
                with self.assertRaises(AssertionError):
                    publisher.validate_plan(plan)

    def test_old_or_invalid_source_and_wrong_prefix_are_rejected(self):
        for commit in (OLD_COMMIT, None, "f" * 39, "F" * 40, "../source"):
            with self.subTest(commit=commit):
                plan = copy.deepcopy(self.plan)
                plan["electronSourceCommit"] = commit
                with self.assertRaises(AssertionError):
                    publisher.validate_plan(plan)
        for prefix in (publisher.S3 + "releases/1.1.11/mac-20261201-fffffff/",
                       publisher.S3 + "releases/1.1.12/mac-20261201-aaaaaaa/",
                       publisher.S3 + "releases/1.1.12/stage-isolated/",
                       "https://example.org/releases/1.1.12/mac-20261201-fffffff/"):
            with self.subTest(prefix=prefix):
                plan = copy.deepcopy(self.plan)
                plan["s3Prefix"] = prefix
                with self.assertRaises(AssertionError):
                    publisher.validate_plan(plan)

    def test_mac_asset_inventory_and_descriptors_are_strict(self):
        for field, value in (("name", "latest.yml"), ("bytes", True), ("bytes", 0),
                             ("bytes", -1), ("sha256", "a" * 63), ("sha256", "G" * 64)):
            with self.subTest(field=field, value=value):
                plan = copy.deepcopy(self.plan)
                plan["macAssets"][0][field] = value
                with self.assertRaises(AssertionError):
                    publisher.validate_plan(plan)
        for mode in ("missing", "duplicate", "extra"):
            plan = copy.deepcopy(self.plan)
            if mode == "missing":
                plan["macAssets"].pop()
            elif mode == "duplicate":
                plan["macAssets"][-1] = copy.deepcopy(plan["macAssets"][0])
            else:
                plan["macAssets"].append({"name": "unreviewed.txt", "bytes": 1, "sha256": "a" * 64})
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                publisher.validate_plan(plan)

    def test_windows_baseline_requires_six_exact_names_and_pinned_installer(self):
        for mode in ("missing", "duplicate", "unknown", "exe-size", "exe-digest"):
            plan = copy.deepcopy(self.plan)
            assets = plan["baselineRelease"]["assets"]
            if mode == "missing":
                assets.pop()
            elif mode == "duplicate":
                assets[-1] = copy.deepcopy(assets[0])
            elif mode == "unknown":
                assets[0]["name"] = "latest-mac.yml"
            else:
                exe = next(a for a in assets if a["name"].endswith(".exe"))
                field = "size" if mode == "exe-size" else "digest"
                exe[field] = changed(exe[field])
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                publisher.validate_plan(plan)

    def test_historical_plan_requires_four_fixed_releases_and_fourteen_assets(self):
        for mode in ("missing-release", "wrong-id", "wrong-tag", "missing-asset", "duplicate", "draft", "prerelease"):
            plan = copy.deepcopy(self.plan)
            historical = plan["protectedReleases"]
            if mode == "missing-release":
                historical.pop()
            elif mode == "wrong-id":
                historical[0]["id"] += 1
            elif mode == "wrong-tag":
                historical[0]["tag_name"] = "v0.0.0"
            elif mode == "missing-asset":
                historical[0]["assets"].pop()
            elif mode == "duplicate":
                historical[0]["assets"][-1] = copy.deepcopy(historical[0]["assets"][0])
            else:
                historical[0][mode] = True
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                publisher.validate_plan(plan)

    def test_baseline_snapshots_cannot_be_redefined_to_match_tampered_live_data(self):
        for field in RELEASE_FIELDS + ("body",):
            plan = copy.deepcopy(self.plan)
            baseline = plan["baselineRelease"]
            baseline[field] = changed(baseline[field])
            with self.subTest(baseline="Windows release", field=field), self.assertRaises(AssertionError):
                publisher.validate_plan(plan)
        for index in range(6):
            for field in ASSET_FIELDS:
                plan = copy.deepcopy(self.plan)
                asset = plan["baselineRelease"]["assets"][index]
                asset[field] = changed(asset[field])
                with self.subTest(baseline="Windows asset", index=index, field=field), self.assertRaises(AssertionError):
                    publisher.validate_plan(plan)
        for index in range(4):
            for field in RELEASE_FIELDS + ("body",):
                plan = copy.deepcopy(self.plan)
                release = plan["protectedReleases"][index]
                release[field] = changed(release[field])
                with self.subTest(baseline="historical release", index=index, field=field), self.assertRaises(AssertionError):
                    publisher.validate_plan(plan)
            for field in ASSET_FIELDS:
                plan = copy.deepcopy(self.plan)
                asset = plan["protectedReleases"][index]["assets"][0]
                asset[field] = changed(asset[field])
                with self.subTest(baseline="historical asset", index=index, field=field), self.assertRaises(AssertionError):
                    publisher.validate_plan(plan)

    def test_historical_release_metadata_and_every_asset_field_are_preserved(self):
        for expected in self.plan["protectedReleases"]:
            publisher.check_protected(copy.deepcopy(expected), expected)
            for field in RELEASE_FIELDS + ("body",):
                actual = copy.deepcopy(expected)
                actual[field] = changed(actual[field])
                with self.subTest(tag=expected["tag_name"], field=field), self.assertRaises(AssertionError):
                    publisher.check_protected(actual, expected)
            for field in ASSET_FIELDS:
                actual = copy.deepcopy(expected)
                actual["assets"][0][field] = changed(actual["assets"][0][field])
                with self.subTest(tag=expected["tag_name"], asset_field=field), self.assertRaises(AssertionError):
                    publisher.check_protected(actual, expected)

    def test_existing_release_identity_and_metadata_are_preserved(self):
        for field in RELEASE_FIELDS:
            release = release_fixture(self.plan)
            release[field] = changed(release[field])
            with self.subTest(field=field), self.assertRaises(AssertionError):
                publisher.check_existing(release, self.plan)

    def test_each_of_six_windows_assets_preserves_every_snapshotted_field(self):
        for index in range(6):
            for field in ASSET_FIELDS:
                release = release_fixture(self.plan)
                asset = release["assets"][index]
                asset[field] = changed(asset[field])
                with self.subTest(asset=index, field=field), self.assertRaises(AssertionError):
                    publisher.check_existing(release, self.plan)

    def test_missing_unknown_and_duplicate_release_assets_are_rejected(self):
        for mode in ("missing-windows", "unknown", "duplicate"):
            release = release_fixture(self.plan)
            if mode == "missing-windows":
                release["assets"].pop(0)
            elif mode == "unknown":
                release["assets"].append({"name": "extra.txt"})
            else:
                release["assets"].append(copy.deepcopy(release["assets"][0]))
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                publisher.check_existing(release, self.plan)

    def test_resume_accepts_only_matching_mac_assets_and_final_requires_fourteen(self):
        for count in (0, 1, 7):
            release = release_fixture(self.plan, count=count)
            self.assertEqual(len(publisher.check_existing(release, self.plan)), 6 + count)
            with self.subTest(count=count), self.assertRaises(AssertionError):
                publisher.check_existing(release, self.plan, complete=True)
        complete = release_fixture(self.plan, final_body=True)
        self.assertEqual(len(publisher.check_existing(complete, self.plan, complete=True, body_final=True)), 14)

    def test_mac_collision_wrong_state_and_wrong_download_url_are_rejected(self):
        for field in ("size", "digest", "state", "browser_download_url"):
            release = release_fixture(self.plan)
            release["assets"][6][field] = changed(release["assets"][6][field])
            with self.subTest(field=field), self.assertRaises(AssertionError):
                publisher.check_existing(release, self.plan)

    def test_release_body_is_exact_append_only_and_idempotent(self):
        for body in ("replacement", self.plan["macAppendix"],
                     publisher.final_body(self.plan) + self.plan["macAppendix"],
                     self.plan["baselineRelease"]["body"].replace("Windows", "changed Windows", 1)):
            release = release_fixture(self.plan)
            release["body"] = body
            with self.subTest(body=body[:40]), self.assertRaises(AssertionError):
                publisher.check_existing(release, self.plan)
        publisher.check_existing(release_fixture(self.plan), self.plan)
        publisher.check_existing(release_fixture(self.plan, final_body=True), self.plan, body_final=True)
        with self.assertRaises(AssertionError):
            publisher.check_existing(release_fixture(self.plan), self.plan, body_final=True)

    def test_appendix_cannot_be_missing_or_claim_isolated_environment(self):
        for appendix in (None, "replacement", "\n## macOS Apple silicon and Intel\n1.1.12 Install over stage-isolated",
                         "\n## macOS Apple silicon and Intel\n1.1.12 Install over; environment: isolated"):
            plan = copy.deepcopy(self.plan)
            plan["macAppendix"] = appendix
            with self.subTest(appendix=appendix), self.assertRaises(AssertionError):
                publisher.validate_plan(plan)

    def test_manifest_rejects_isolated_wrong_version_source_and_unaccepted_qa(self):
        for field, value in (("environment", "stage-isolated"), ("environment", "isolated"),
                             ("version", "1.1.11"), ("macQaAccepted", False)):
            sources = copy.deepcopy(self.sources)
            sources[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(AssertionError):
                publisher.validate_sources(sources, self.plan)
        sources = copy.deepcopy(self.sources)
        sources["buildSources"]["electron"] = OLD_COMMIT
        with self.assertRaises(AssertionError):
            publisher.validate_sources(sources, self.plan)

    def test_both_architecture_package_gates_are_required(self):
        for index in (0, 1):
            for field, value in (("sourceCommit", OLD_COMMIT), ("environment", "stage-isolated"),
                                 ("version", "1.1.11"), ("signedNotarizedStapledGatekeeper", False),
                                 ("completeBackendStartup", False), ("nativePendingBodyReopenWithoutNetwork", False)):
                sources = copy.deepcopy(self.sources)
                sources["packageChecks"][index][field] = value
                with self.subTest(index=index, field=field), self.assertRaises(AssertionError):
                    publisher.validate_sources(sources, self.plan)
        for mode in ("missing", "duplicate"):
            sources = copy.deepcopy(self.sources)
            if mode == "missing":
                sources["packageChecks"].pop()
            else:
                sources["packageChecks"][1] = copy.deepcopy(sources["packageChecks"][0])
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                publisher.validate_sources(sources, self.plan)

    def test_manifest_binary_inventory_and_hashes_are_exact(self):
        for mode in ("missing", "duplicate", "windows", "digest"):
            sources = copy.deepcopy(self.sources)
            if mode == "missing":
                sources["artifacts"].pop()
            elif mode == "duplicate":
                sources["artifacts"][1] = copy.deepcopy(sources["artifacts"][0])
            elif mode == "windows":
                sources["artifacts"][0]["name"] = "latest.yml"
            else:
                sources["artifacts"][0]["sha256"] = "a" * 64
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                publisher.validate_sources(sources, self.plan)

    def test_every_body_hash_and_inventory_is_checked(self):
        for name in self.bodies:
            bodies = dict(self.bodies)
            bodies[name] += b"corrupt"
            with self.subTest(name=name), self.assertRaises(AssertionError):
                publisher.validate_asset_bodies(bodies, self.plan)
        for mode in ("missing", "extra"):
            bodies = dict(self.bodies)
            if mode == "missing":
                bodies.pop("latest-mac.yml")
            else:
                bodies["latest.yml"] = b"Windows must be preserved"
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                publisher.validate_asset_bodies(bodies, self.plan)

    def test_mac_checksums_cannot_include_windows_or_omit_a_mac_file(self):
        for sums in (b"a" * 64 + b"  latest.yml\n", self.bodies["SHA256SUMS-MAC.txt"].splitlines()[0] + b"\n"):
            plan, bodies = copy.deepcopy(self.plan), dict(self.bodies)
            bodies["SHA256SUMS-MAC.txt"] = sums
            plan["macAssets"] = [descriptor(name, body) for name, body in sorted(bodies.items())]
            with self.subTest(sums=sums[:70]), self.assertRaises(AssertionError):
                publisher.validate_asset_bodies(bodies, plan)

    def test_only_exact_body_patch_and_verified_mac_uploads_are_permitted(self):
        publisher.validate_mutation(publisher.API + f"/releases/{publisher.RELEASE_ID}", "PATCH",
                                    json.dumps({"body": publisher.final_body(self.plan)}).encode(), self.plan)
        for name, body in self.bodies.items():
            publisher.validate_mutation(upload_url(name), "POST", body, self.plan)

    def test_create_delete_replace_wrong_release_and_windows_uploads_are_forbidden(self):
        cases = [(publisher.API + "/releases", "POST", b"{}"),
                 (publisher.API + f"/releases/{publisher.RELEASE_ID}", "DELETE", None),
                 (publisher.API + "/releases/assets/1", "DELETE", None),
                 (publisher.API + "/git/refs/tags/v1.1.12", "DELETE", None),
                 (publisher.API + "/releases/1", "PATCH", b"{}")]
        cases += [(upload_url(name), "POST", b"replacement") for name in publisher.WINDOWS_NAMES]
        name = next(iter(self.bodies))
        cases += [(upload_url(name, identity=1), "POST", self.bodies[name]),
                  (upload_url(name), "PUT", self.bodies[name]),
                  (upload_url(name), "POST", b"incorrect-hash"),
                  (upload_url(name) + "&label=unreviewed", "POST", self.bodies[name])]
        for url, method, data in cases:
            with self.subTest(url=url, method=method), self.assertRaises(AssertionError):
                publisher.validate_mutation(url, method, data, self.plan)

    def test_patch_cannot_modify_windows_body_release_flags_or_target(self):
        for body in ({"body": "replacement"}, {"body": publisher.final_body(self.plan), "draft": False},
                     {"body": publisher.final_body(self.plan), "make_latest": "true"},
                     {"body": publisher.final_body(self.plan), "target_commitish": COMMIT}):
            with self.subTest(body=body), self.assertRaises(AssertionError):
                publisher.validate_mutation(publisher.API + f"/releases/{publisher.RELEASE_ID}", "PATCH",
                                            json.dumps(body).encode(), self.plan)

    def test_mutation_without_plan_is_rejected_before_network(self):
        with self.assertRaisesRegex(AssertionError, "MUTATION_REQUIRES_VALIDATED_PLAN"):
            publisher.request(publisher.API + "/releases", "POST", b"{}")

    def test_latest_guard_reads_all_four_historicals_and_rejects_changed_latest(self):
        protected = {str(r["id"]): r for r in self.plan["protectedReleases"]}

        def fake_api(path, _token):
            return {"id": publisher.RELEASE_ID} if path == "/releases/latest" else copy.deepcopy(protected[path.rsplit("/", 1)[1]])

        with patch.object(publisher, "api", side_effect=fake_api) as api:
            publisher.verify_protected(self.plan, "synthetic-token")
            self.assertEqual(api.call_count, 5)
            self.assertEqual([call.args[0] for call in api.call_args_list],
                             ["/releases/latest"] + ["/releases/" + str(r["id"]) for r in self.plan["protectedReleases"]])
        with patch.object(publisher, "api", return_value={"id": 1}):
            with self.assertRaisesRegex(AssertionError, "LATEST_CHANGED"):
                publisher.verify_protected(self.plan, "synthetic-token")

    def test_public_download_never_accepts_token(self):
        with self.assertRaises(AssertionError):
            publisher.request("https://github.com/rufusTeam/rufus-rm-updates/releases/download/v1.1.12/latest-mac.yml",
                              token="synthetic-token", public_asset=True)
        with self.assertRaises(AssertionError):
            publisher.request("https://example.org/file", token="synthetic-token")

    def test_public_redirect_is_unauthenticated_and_restricted(self):
        seen = []

        class Opener:
            def open(self, request, timeout):
                seen.append(request)
                if len(seen) == 1:
                    raise urllib.error.HTTPError(request.full_url, 302, "Found",
                                                 {"Location": "https://release-assets.githubusercontent.com/synthetic"}, io.BytesIO())
                return Response(b"verified-public-body")

        with patch.object(publisher.urllib.request, "build_opener", return_value=Opener()):
            self.assertEqual(publisher.request("https://github.com/rufusTeam/rufus-rm-updates/releases/download/v1.1.12/latest-mac.yml",
                                               public_asset=True), b"verified-public-body")
        self.assertEqual(len(seen), 2)
        self.assertTrue(all("Authorization" not in request.headers for request in seen))

    def test_unreviewed_public_redirect_is_rejected(self):
        class Opener:
            def open(self, request, timeout):
                raise urllib.error.HTTPError(request.full_url, 302, "Found",
                                             {"Location": "https://example.org/unreviewed"}, io.BytesIO())

        with patch.object(publisher.urllib.request, "build_opener", return_value=Opener()):
            with self.assertRaisesRegex(AssertionError, "UNREVIEWED_REDIRECT"):
                publisher.request("https://github.com/synthetic", public_asset=True)

    def test_uncertain_mutations_are_never_retried_or_redirected(self):
        for status in (302, 409, 422, 500):
            calls = []

            class Opener:
                def open(self, request, timeout):
                    calls.append(request)
                    raise urllib.error.HTTPError(request.full_url, status, "Synthetic failure",
                                                 {"Location": "https://example.org/do-not-follow"}, io.BytesIO())

            with self.subTest(status=status), patch.object(publisher.urllib.request, "build_opener", return_value=Opener()):
                with self.assertRaises(RuntimeError):
                    publisher.request(publisher.API + f"/releases/{publisher.RELEASE_ID}", "PATCH",
                                      json.dumps({"body": publisher.final_body(self.plan)}).encode(),
                                      "synthetic-token", self.plan)
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()

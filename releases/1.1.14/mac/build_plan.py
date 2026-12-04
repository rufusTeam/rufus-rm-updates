"""Prepare verified Mac-only inputs; --freeze additionally requires Root's QA GO.

No network, credential, upload, release, installer or deployment operation.
"""
import argparse
import json
from pathlib import Path

import publish_mac as publication

ROOT = Path(__file__).resolve().parent
SMALL_ASSETS = {"latest-mac.yml", f"RELEASE-NOTES-{publication.VERSION}-MAC-EN.md",
                f"RELEASE-SOURCES-{publication.VERSION}-MAC.json", "SHA256SUMS-MAC.txt"}


def build(acceptance, protected, bodies, prefix, freeze=False):
    publication.require(acceptance["version"] == publication.VERSION and acceptance["publicationAuthorized"] is True, "PUBLICATION_AUTHORIZATION")
    publication.require(not freeze or acceptance["rootGoAfterQa"] is True, "FREEZE_REQUIRES_ROOT_GO")
    publication.require(set(bodies) == publication.ASSET_NAMES, "EIGHT_VERIFIED_ASSET_FILES")
    plan = {
        "schema": "rrm114-mac-new-release-v1",
        "repository": publication.REPO, "version": publication.VERSION, "tag": publication.TAG,
        "operation": "createMacOnlyStableRelease", "updatesTagTargetCommit": publication.UPDATES_MAIN,
        "expectedLatestReleaseId": publication.PROTECTED_ID, "protectedRelease": publication.snapshot(protected),
        "sourcePins": acceptance["sourcePins"], "s3Prefix": prefix,
        "releaseNotes": bodies[f"RELEASE-NOTES-{publication.VERSION}-MAC-EN.md"].decode(),
        "macAssets": [{"name": name, "bytes": len(body), "sha256": publication.sha(body)} for name, body in sorted(bodies.items())],
        **{key: acceptance[key] for key in publication.QA_KEYS},
        "qaProof": acceptance["qaProof"],
        "rootGo": bool(freeze), "acceptanceEvidence": acceptance.get("evidence", {}),
        "verificationLimits": acceptance.get("limits", []),
    }
    publication.validate_plan(plan, accepted=freeze)
    publication.validate_bodies(bodies, plan)
    return plan


def encode(value):
    return (json.dumps(value, indent=2) + "\n").encode()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--acceptance", required=True, type=Path)
    parser.add_argument("--protected-release", required=True, type=Path)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--s3-prefix", required=True)
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    acceptance = json.loads(args.acceptance.read_bytes())
    protected = json.loads(args.protected_release.read_bytes())
    publication.require(args.assets.is_dir() and {p.name for p in args.assets.iterdir()} == publication.ASSET_NAMES, "FLAT_EIGHT_ASSET_DIRECTORY")
    bodies = {p.name: p.read_bytes() for p in args.assets.iterdir()}
    plan = build(acceptance, protected, bodies, args.s3_prefix, args.freeze)
    raw = encode(plan)
    go = {"schema": "rrm114-mac-publication-go-v1", "rootGoAfterQa": bool(args.freeze), "planSha256": publication.sha(raw), "sourcePins": plan["sourcePins"],
          "acceptanceSha256": publication.sha(args.acceptance.read_bytes()),
          "codeSha256": {name: publication.sha((ROOT / name).read_bytes()) for name in publication.CODE_FILES}}
    go_raw = encode(go)
    plan_path, go_path = ROOT / "publication-plan.json", ROOT / "publication-go.json"
    if go_path.exists():
        publication.require(args.freeze and plan_path.read_bytes() == raw and go_path.read_bytes() == go_raw, "FROZEN_ENVELOPE_CANNOT_CHANGE")
        for name in SMALL_ASSETS:
            publication.require((ROOT / name).read_bytes() == bodies[name], "FROZEN_METADATA_CANNOT_CHANGE")
        print(json.dumps({"status": "ALREADY_FROZEN_VERIFIED_NO_REWRITE", "planSha256": publication.sha(raw), "goSha256": publication.sha(go_raw)}))
        return
    plan_path.write_bytes(raw)
    for name in SMALL_ASSETS:
        (ROOT / name).write_bytes(bodies[name])
    if args.freeze:
        go_path.write_bytes(go_raw)
        for p in [plan_path, go_path, *(ROOT / name for name in SMALL_ASSETS)]:
            p.chmod(0o444)
    print(json.dumps({"status": "FROZEN_LOCAL_NOT_PUBLISHED" if args.freeze else "PREPARED_LOCAL_NO_GO", "planSha256": publication.sha(raw), "goSha256": publication.sha(go_raw) if args.freeze else None, "codeSha256": go["codeSha256"]}))


if __name__ == "__main__":
    main()

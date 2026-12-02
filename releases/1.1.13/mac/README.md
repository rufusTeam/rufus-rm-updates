# RRM 1.1.13 — reviewed Mac-only publisher

> Archived after successful publication on 2026-12-02 at23:34:28UTC. Both workflows are disabled and read-only. Release467024919/v1.1.13 is stable/latest with eight verified Mac assets; Windows remains1.1.12 pending its own build. Do not rerun either workflow.
>
> The first run created the draft but its first upload was rejected because binary POST used the GET-only octet-stream Accept header. The explicit recovery uploaded and authenticated all eight files, then stopped before publication because the old validator expected final URLs while GitHub still used its normal untagged draft URLs. Root published that same draft once through the authenticated normal GitHub UI, without changing files; independent final API and complete anonymous downloads verified all bodies/IDs, latest/tag and old-release preservation. The UI normalizes release-description LF to CRLF; the LF notes asset and all installers remain exact. Failed receipts are retained.

Preparation status: code/tests/workflow only. No real plan, GO, assets or release ID is frozen by this preparation. The workflow is explicitly inactive (`false && ...`) and all five hash pins are placeholders. Root owns QA, source commits, S3 transfers, activation, publication and archival.

The customer release will be stable/latest with eight Mac assets. Windows continues selecting the accepted 1.1.12 installer until its 1.1.13 handoff is completed. This publisher never creates or relabels Windows assets, replaces existing assets, deletes a release/tag, modifies the previous release, or writes to S3.

## Source versus updates tag

The actual product source is pinned by `sourcePins` and the verified Mac source manifest. The new updates-repository tag intentionally targets existing default-branch commit `9a65a6a1803a7c24177ba44f90956356e0377cd5`; this is an updates reference, not the Electron source. Creating a tag at a private publisher commit that changes `.github/workflows` can require Workflows-write permission, which the Actions token cannot grant. The publisher checks the default head still equals the reviewed baseline and uses only repository-contents write permission.

## Build the local envelope after QA

Root supplies a flat directory containing exactly:

- `RUFUS-Race-Manager-1.1.13-arm64.dmg` and its `.blockmap`
- `RUFUS-Race-Manager-1.1.13-x64.dmg` and its `.blockmap`
- `latest-mac.yml`
- `RELEASE-NOTES-1.1.13-MAC-EN.md`
- `RELEASE-SOURCES-1.1.13-MAC.json`
- `SHA256SUMS-MAC.txt`

The source manifest uses the existing Mac publication shape: `version`, `environment: production`, exact `buildSources` (`electron`, `rrm`, `backend`), `macQaAccepted: true`, four binary artifact `{name,bytes,sha256}` records, and two architecture-specific `packageChecks` records with exact source/version plus signature/notary/Gatekeeper, complete backend and durable synthetic pending-reopen acceptance. Verification limits and raw-receipt hashes should be retained in that manifest. The updater feed has both architecture SHA512/size records, x64 fallback path/digest and a quoted releaseDate, exactly as the existing canonical feed generator emits.

Acceptance JSON must contain `version: 1.1.13`, `publicationAuthorized: true`, exact three `sourcePins`, boolean `macQaAccepted`, `packageQaAccepted`, `webQaAccepted`, `productionFeatureQaAccepted`, `phoneValidationQaAccepted`, `rootGoAfterQa`, plus optional `evidence` and `limits`. Those are concrete QA acceptances, not assumptions based on the earlier release.

```sh
python3 -B releases/1.1.13/mac/test_publication.py
python3 -B releases/1.1.13/mac/build_plan.py \
  --acceptance /absolute/path/accepted-qa.json \
  --protected-release /absolute/path/fresh-github-1.1.12.json \
  --assets /absolute/path/eight-verified-assets \
  --s3-prefix https://rufus-electron-app-downloads.s3.us-east-1.amazonaws.com/releases/1.1.13/mac-YYYYMMDD-SOURCESHORT/
```

The first builder command creates a prepared local plan, no GO. Only after Root's final review set `rootGoAfterQa: true` and repeat with `--freeze`. The builder pins plan, source manifest/artifact hashes and all three code files; it rejects any change to an existing frozen envelope. It copies only small publication metadata into Git, never DMGs/blockmaps. It does not upload anything. The immutable public S3 prefix must already contain the accepted eight exact bodies before the workflow executes; S3 writes/alias backup and conditional replacement belong to Root's separate reviewed AWS flow.

## Activation and action behavior

Root fills the five workflow SHA256 literals from the frozen files and code, independently reviews them, and removes only the initial `false &&` in the exact repository/ref/push-event job guard. Commit/push the approved envelope to `codex/rrm1113-mac-publisher-20261202`. Only a push changing `publication-go.json` on that exact branch can trigger the controlled job. Default permission is contents-read; the publisher job alone has contents-write. Checkout does not persist Git credentials. The token exists only for the publisher step. Concurrency never cancels a running publisher.

The action performs:

1. Validate source/QA/ref/code/plan/GO pins before any HTTP request. Read the protected 14-asset 1.1.12 release, default head, paginated authenticated release list, release-by-tag, actual Git tag ref and latest. Any existing 1.1.13—including a draft or an orphan Git tag without a release—stops the run. No automatic resume/delete/recreate behavior exists.
2. Download all eight immutable S3 bodies completely and verify size/SHA256, source manifest, separate Mac checksums, notes and both updater SHA512 entries.
3. Persist an attempt ledger, then POST one draft. Pin the returned new ID and returned upload endpoint. Upload each exact Mac asset once; record its returned ID immediately and download/verify its full body by authenticated asset-ID API while it is still draft.
4. Re-read all eight asset IDs/digests, old-release preservation, duplicate/tag scope and unchanged previous latest. If a Git tag ref now exists, it must resolve to the reviewed updates commit; foreign target drift stops promotion. Only then PATCH this new release once with `draft:false`, `prerelease:false`, string `make_latest:"true"`.
5. Verify published release-by-tag/release/latest, resolve the actual Git ref through any annotated tags to the reviewed updates commit, and verify all eight complete anonymous public downloads. Temporary latest/tag visibility lag causes GET polling only, never another PATCH. Recheck old-release preservation. The receipt contains all asset IDs, hashes, phases and mutation counts.

The HTTP client sends Bearer auth only to GitHub API/upload hosts; binary redirects create a new unauthenticated CDN request. No token, header or signed redirect URL is exported. There is no DELETE transport and no S3 write transport.

The new draft, pre-promotion snapshot and published release must all report `immutable:false`, because Windows will later append its own artifacts. Draft state alone does not establish the repository's future immutability policy: publishing can activate it. The separate policy endpoint requires Administration-read permission, which is deliberately not added to this job. Root should retain any available read-only policy observation; the script verifies the actual published state before declaring success. An unexpected immutable published release is a hold for review, not permission to republish or modify policy. See [GitHub immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases).

## Failure and archival

Every mutation is journaled before dispatch. A timeout, server error or later assertion does not trigger a retry. The script performs read-only recovery, retains any partial draft/release/asset IDs and stops. A failed post-publication check does not imply rollback and never causes another publish PATCH. Root must inspect actual remote state and receipts before any separate recovery plan.

The workflow uploads the receipt with `if: always()`, including failures before the publisher starts. A hard runner loss can still prevent artifact delivery; the early mutation markers and immediate release/asset IDs reduce that uncertainty but cannot remove it.

After accepted publication, Root archives this workflow to `workflow_dispatch` only, an unconditional `if: false` job and read-only job permissions, then consolidates updates main normally. Preserve 1.1.12 and historical assets. Before closing, evaluate actual current/1.1.12 platform selectors over the real public feed: Mac offers 1.1.13 and Windows remains 1.1.12. Metadata checks are not a full online installation cycle.

## Customer-facing notes

```md
# RUFUS Race Manager 1.1.13

- Choose an individual race-order segment for selected participants in CLASSICAL races while keeping them in the overall classification.
- Manage Wave starts in CLASSICAL and Time Trial races, with per-Wave clocks and individual start times.
- Clearer phone-number validation helps you save valid international contact numbers.
```

API references used in review: [GitHub releases](https://docs.github.com/en/rest/releases/releases?apiVersion=2022-11-28), [release assets](https://docs.github.com/en/rest/releases/assets?apiVersion=2022-11-28), [Actions token permissions](https://docs.github.com/en/actions/tutorials/authenticate-with-github_token).

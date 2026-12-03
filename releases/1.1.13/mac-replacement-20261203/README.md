# Mac 1.1.13 corrected package publication — completed

The existing [release 467024919 / v1.1.13](https://github.com/rufusTeam/rufus-rm-updates/releases/tag/v1.1.13) is stable/latest. Its eight corrected Mac assets were fully downloaded and verified, with the two Mac S3 aliases subsequently replaced conditionally and independently checked for signatures, notarization, stapling, Gatekeeper acceptance and exact app contents.

The [curated final publication receipt](../mac-recovery-20261203/s3-final-publication-accepted.json) records all eight new GitHub asset IDs, lengths and SHA256 digests, both alias hashes/ETags, public-download verification and signature evidence hashes. The [exact GitHub continuation ledger](../mac-recovery-20261203/continuation-receipt.json) records the completed mutation/read sequence.

## Accepted build sources

- Electron: `5123fa10bc260132752f1b28a1603904ab61f1e7`
- RRM build: `2d36c7a843177a9dfeb185715ae4d792d07295a7`
- Backend reference, unchanged by this refresh: `704de539053d43a584ac5de4663aff4237ce749c`

The original plan/GO and three original runtime files remain byte-for-byte frozen. Recovery code, failed-run evidence and its separately approved GO are also retained unchanged.

## Publication sequence and preserved scope

The first workflow stopped after its single HIDE request because GitHub rewrote draft asset URLs to an `untagged` prefix. It had not deleted or uploaded assets. After fresh state inspection and a separate recovery approval, the [bounded continuation run 47067830453](https://github.com/rufusTeam/rufus-rm-updates/actions/runs/47067830453) completed 17 actions: eight exact old asset deletions, eight verified new uploads and one republication of the same release. It did not issue another HIDE, create a release or move a tag.

Eight source-pinned S3 objects were created and publicly verified under `releases/1.1.13/mac-20261203-5123fa1/`. Each Mac alias was replaced by one AWS Core CopyObject using both destination `IfMatch` and source `CopySourceIfMatch`, with grants, cache headers, tags and encryption preserved; metadata updates were limited to the reviewed source/checksum provenance. The notes upload had an initial DNS failure before HTTP and a separately authorized transport recovery after absence checks; the curated receipt retains that history.

Windows remains on its independently published 1.1.12 installer; Windows assets/alias and historical releases were untouched. No backend-2, Journey, shared-core or MCP deployment belongs to this Mac refresh. Rosetta x64 checks do not claim physical Intel GUI acceptance, customer queue recovery or a new ordinary upload ACK.

The workflow on this branch is archived with `if:false` and contents-read permissions. Do not dispatch or rerun it. Default/main remains archived and unchanged.

## Installing an already installed 1.1.13

Existing installed 1.1.13 copies require a **manual reinstall** of the corrected installer because the version remains 1.1.13. Close RRM normally, install over the existing application and keep the profile, databases and pending changes. Do not uninstall or delete local data.

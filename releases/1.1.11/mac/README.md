# RRM 1.1.11 Mac publication verified

Eight accepted Mac assets were uploaded to new S3 versioned keys with `If-None-Match: *`. Full anonymous downloads matched every accepted size and SHA256. Both Mac aliases were replaced using destination `IfMatch` and source `CopySourceIfMatch`; MIME type, cache policy, ACL, tags and AES256 encryption were preserved. Full anonymous alias downloads also matched.

GitHub draft `v1.1.11`, release ID `464624989`, contains exactly the same eight Mac assets. Workflow run [46629689351](https://github.com/rufusTeam/rufus-rm-updates/actions/runs/46629689351) succeeded from commit `3ed4f3f0bcebcf3360b3fd128264dcd9f585bb34`; all eight authenticated draft downloads were checked in full. These are not public GitHub downloads. The workflow is now archived, disabled and read-only.

Windows packaging/publication follows separately. The stable/latest GitHub release remains `v1.1.10` (ID `458713908`). All 14 assets and metadata of each protected release `v1.1.10`, `v1.1.9` and `v1.1.8` are unchanged. The Windows S3 alias retained its original metadata/ACL/tags and complete body.

Public Mac downloads:

- [Apple silicon](https://rufus-electron-app-downloads.s3.us-east-1.amazonaws.com/rufus-race-manager-latest-mac-arm64.dmg)
- [Intel](https://rufus-electron-app-downloads.s3.us-east-1.amazonaws.com/rufus-race-manager-latest-mac-x64.dmg)

Install over the existing application and retain the profile and pending changes. `RELEASE-SOURCES-1.1.11-MAC.json` records package/native QA, exact source pins and limits. It separates build reference `4a640be02659e91c0ce0bde43af6c58ddd9c3f81`, production Git closure `651ef2326c553f458ed2d9aa7e943626d0b2a949`, and accepted production runtime source `764c97bd561cb339037d782130bf562c9c4cd02b`.

`publication-receipt.json` records the verified GitHub draft. `s3-publication-receipt.json` records complete publication checks. Private legacy alias bodies, signed URLs and original QA/profile evidence remain outside this repository. No production race edit, reset, capture, Results/Progress publication, ordinary upload HTTP ACK or customer queue recovery was performed or inferred by this publication.

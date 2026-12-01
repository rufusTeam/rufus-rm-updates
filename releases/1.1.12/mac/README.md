# RUFUS Race Manager 1.1.12 — macOS publication

Eight verified Mac assets were appended to existing stable release 465243934 (v1.1.12). The six Windows assets, Windows notes/feed/checksums and four previous 14-asset releases were preserved.

The production source is Electron 6d88797c246cd6e226a7de144af0200c7eb5dfeb, RRM b91554040f5045a3c8314d34ab1ac6ba74e35cde and backend a18b93a5df257e101d79319fa5c72b5730bd3b78. The separate web deployment uses Amplify app d34xthxe0nao51, main commit a71a7b243a406b1508a233113a77f42556f3e77a, job 100.

Both installers contain the Developer ID signed, notarized and stapled RUFUS app. ARM64 installed upgrade/session/Pause/Live/reopen QA passed. Each signed runtime passed 80 synthetic cases, including six creation cases, with no skips; Intel execution used Rosetta, without physical Intel GUI QA. Full scope and limits are in RELEASE-SOURCES-1.1.12-MAC.json.

Workflow run 46732408713 verified all 14 public unauthenticated GitHub downloads and exact body append. s3-publication-receipt.json records both conditional Mac alias updates and public full-body verification, with unchanged Windows control. The publication workflow is archived, read-only and unconditionally inactive.

The initial unpublished envelope was revoked before any external write because a web provenance field was mislabeled. This accepted envelope explicitly supersedes its hash and contains the corrected app ID and full web commit.

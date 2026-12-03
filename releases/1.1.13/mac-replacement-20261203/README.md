# Mac 1.1.13 corrected package replacement

Prepared for the existing mutable release 467024919/v1.1.13. Root QA and the final frozen plan/GO are accepted. This branch enables only the reviewed replacement workflow with repository/ref/event/attempt/commit guards; default/main remains archived. Dispatch is owned by the release coordinator and has not been requested by this commit.

The reviewed publisher never creates a release, moves a tag, writes S3 or Windows, or retries a mutation. It stops for read-only inspection after failure/uncertainty.

The exact final download prefix is releases/1.1.13/mac-20261203-5123fa1/. This repository directory is scripts/metadata only.

Existing installed 1.1.13 copies require a manual reinstall.

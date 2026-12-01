# RRM 1.1.11 Mac publication preparation

This publisher is prepared but disabled. Do not activate it until both exact
Mac packages have passed signature/notarization/content/native checks and the
coordinator accepts their QA and hashes. The final plan and publisher checksums
must be pinned in the workflow before changing its job to write permission.

The authorized scope is eight Mac assets in a new draft `v1.1.11`. Windows will
follow separately. Stable/latest remains `v1.1.10` until the later Windows close.
No historical asset, release body or Windows alias may change in this pass.

Before a GitHub mutation the publisher downloads and checks all eight accepted
S3 versioned objects, and checks the protected releases. It creates at most one
draft and does not retry uncertain POST requests. A subsequent run must first
reconcile any existing draft/assets; mismatching size/digest/state fails closed.
`latest-mac.yml` is uploaded last. Draft asset bodies are verified with the API's
authenticated download endpoint. Redirects carry no Authorization header and are
restricted to GitHub's release-asset hosts. These are not public GitHub downloads.

S3 aliases are a separate operation: privately back up the existing full bodies
and metadata/ACL/tags, create versioned objects with `If-None-Match: *`, verify
complete anonymous downloads, then replace only the two Mac aliases with the
reviewed destination `If-Match` and source guard. Preserve content type, caching,
ACL, tags and encryption, and verify complete anonymous alias bodies afterward.
Do not retry uncertain writes without a fresh readback.

Tests are local and synthetic; they do not prove a live GitHub publication or
an S3 write. Accepted package/source/QA manifests and later receipts identify the
actual operations. Do not commit credentials, signed URLs, raw logs or profiles.

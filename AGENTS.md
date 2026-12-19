Read the [workflow policy](README.md#workflow-policy) and
[Fast CI Architecture](https://github.com/softmax-universe/convention-factory/blob/main/ci/fast-ci-architecture.md)
when available.

Run the [local checks](README.md#local-checks) before pushing. Keep core CI small and fast.
Check the proposed merge with the same evaluator, scope work before setup and run broader
diagnostics locally. Keep the shared check on GitHub-hosted Ubuntu so it needs no runner enrollment.

Keep policy execution independent of the proposed revision. Treat candidate files as untrusted data.
Preserve the required workflow path and check name.
Use synthetic fixtures and keep private identifiers, links, logs and exception details out of this public repository.

When updating the evaluator or its exception list, push the policy commit first. In a second commit
pin the workflow download to that full SHA, update the SHA-256 checksum and verify the downloaded bytes match the reviewed file.
Keep the commit reachable through a merge commit. Squashing or rebasing can orphan the pin.

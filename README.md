# softmax-universe/org-workflows

Public repository hosting organization-wide required GitHub Actions workflows referenced by `softmax-universe` organization rulesets.

## Why this repo is public
GitHub Actions cannot start a required workflow hosted in a private repository on a public repository. Keeping org-required workflows in this public repository allows rulesets targeting `~ALL` repositories to run cleanly across both public and private repos, while `softmax-universe/.github` stays private for internal security/ops workflows.

## Workflows
- `.github/workflows/require-job-timeouts.yml` — Referenced by org ruleset **Require job timeouts** (`28615075`). Checks only workflow files added or modified in a pull request and fails if any non-reusable job omits `timeout-minutes`. Runs on `nscloud-ubuntu-24.04-amd64-2x4` for private repos and `ubuntu-latest` for public repos; skips `merge_group` events.

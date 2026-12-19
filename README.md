# Organization workflows

GitHub can run required workflows from this public repository on both public and private repositories.
Keep examples synthetic and private repository information out of code, issues and pull requests.

## Workflow policy

The [require-job-timeouts](.github/workflows/require-job-timeouts.yml) check compares changed workflows
in the proposed merge with the event's base revision on pull requests and merge groups.
The check uses GitHub-hosted `ubuntu-latest` in every repository, including private ones.
It downloads [policy.py](policy.py) from a pinned commit here and reads Git blobs as YAML.
It never checks out candidate code. Changes merged here affect all repositories using the rule.

Start with one to four jobs, two to four Linux vCPUs and five minutes per job.
Run broad sweeps locally or on demand. Use one concurrent merge queue build by
default. This check evaluates workflow files only. Queue settings are separate.

- Set a positive integer `timeout-minutes` of at most 15 on every runner job.
- Choose a standard Ubuntu or Windows label or an approved Namespace or Blacksmith Linux size
  with at most 8 vCPUs. See `RUNNERS` in the evaluator. macOS, privileged runners, unknown labels and
  arbitrary expressions need review.
- Keep each static matrix to 8 jobs after exclusions and includes. Keep the whole workflow to
  8 expanded jobs. Conditions and `max-parallel` do not reduce the count.
  Reusable calls count once per expansion and omit the caller timeout. Check the callee separately.

Existing positive limits can stay in place or shrink at the same filename and job ID.
In a changed workflow, give every runner job a literal timeout, including unchanged jobs.
Adding copies of an oversized job requires fixing its limits. Renames count as additions.
A simple condition may select between two approved
literal runner labels. One choice may retain the previous literal label if the matrix does not grow.
A public repository can move an existing `blacksmith-12vcpu-macos-27` job to `macos-latest`
with a known matrix size and a literal timeout if neither increases.

The evaluator cannot trace upstream changes to an unchanged expression or count across files.
It charges each unknown matrix 256 jobs against both revisions and rejects new unknown sizes.
Use lists of literal scalar values, explicit mappings and unique keys.

## Local checks

From the target repository root, compare two committed revisions with a trusted clone of this repository.

```sh
uv run /path/to/org-workflows/policy.py origin/main HEAD
```

For a public repository, insert `--public` before the revisions to simulate the macOS migration rule.
CI reads repository visibility directly from GitHub.
Use the same base and merged result as CI for an exact comparison. Set `GITHUB_REPOSITORY_ID` to
the target's numeric ID to reproduce exception matching. Run the policy tests here with
`uv run --with pyyaml python -m unittest` and lint the workflow with `actionlint`.

## Exceptions

First measure the cost and try reducing work. For a necessary exception, have a maintainer
review the proposed settings, evidence, owner and removal date privately. Send only the opaque
review key from CI in a pull request adding it to `EXCEPTIONS` here. The key binds the repository ID,
filename, job ID, timeout, runner and strategy. A workflow total needs a separate key covering every
job ID and strategy. Review changes to dynamic inputs separately. Remove the key when the need ends.

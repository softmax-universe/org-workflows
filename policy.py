# /// script
# requires-python = ">=3.10"
# dependencies = ["PyYAML>=6.0.2,<7"]
# ///
"""Check proposed workflow budgets against the base revision."""

import hashlib
import itertools
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

MAX_TIMEOUT = 15
MAX_MATRIX = 8
MAX_JOBS = 8
EXCEPTIONS: set[str] = {
    # softmax-universe/babybear macos-release.yml `build`: native macOS release build, measured 22-34 min
    # on successful runs (50622704512, 50619955897, 50624774224); budget stays 150 (proof) / 300 (ordinary).
    "0d82cff618b5424e1cf076b1b9506775f5d281210b6265452f95e15b993d08ca",
    # Reviewed exception: private repo workflow native runner selector (see private review).
    "269fec6fae7156ebe7dfa8f91d1dc070e9e0ddecdd6541c0a3fb75f458e6b728",
    # softmax-universe/babybear ios-build.yml `simulator-build`: full iOS simulator suite on the native macOS runner,
    # 1497 test cases pass in ~1h; the 60 min cap cancelled runs 51330073068 and 51330118895. Budget 120 min.
    "dbc9961db2d005de97d0712059e82b5789a9852e99673c891269e3c38afe004e",
}

RUNNERS = re.compile(
    r"ubuntu-(?:latest|22\.04|24\.04)(?:-arm)?|ubuntu-slim"
    r"|windows-(?:latest|2022|2025)"
    r"|nscloud-ubuntu-(?:22|24)\.04-(?:amd64|arm64)-(?:2x4|4x8|8x16)(?:-with-cache)?"
    r"|blacksmith-(?:2|4|8)vcpu-ubuntu-(?:2204|2404)(?:-arm)?"
)
RUNNER_CHOICE = re.compile(
    r"\$\{\{\s*(?:github|matrix|needs)\.[a-zA-Z0-9_.-]+"
    r"(?:\s*==\s*'[a-zA-Z0-9_.-]+')?"
    r"\s*&&\s*'([a-zA-Z0-9_.-]+)'\s*\|\|\s*'([a-zA-Z0-9_.-]+)'\s*\}\}"
)


class Plain(str):
    pass


class WorkflowLoader(yaml.BaseLoader):
    # Bound alias expansion before comparing or serializing untrusted mappings.
    def compose_node(self, parent, index):
        alias = self.check_event(yaml.AliasEvent)
        start = getattr(self, "weight", 0)
        node = super().compose_node(parent, index)
        if not alias:
            node.weight = getattr(self, "weight", 0) - start + 1
            if isinstance(node, yaml.ScalarNode):
                node.weight += len(node.value)
        self.weight = start + node.weight
        if self.weight > 2_000_000:
            raise ValueError("workflow exceeds parser budget")
        return node

    # Distinguish a quoted string from a numeric or boolean matrix exclusion.
    def construct_scalar(self, node):
        value = super().construct_scalar(node)
        if not node.style and re.fullmatch(r"(?:true|false|null|-?[0-9]+(?:\.[0-9]+)?)", value):
            return Plain(value)
        return value

    # Preserve keys such as 'on' and reject ambiguous duplicate settings.
    def construct_mapping(self, node, deep=False):
        result = {}
        for key, value in node.value:
            name = self.construct_object(key).lower()
            if name in result or name == "<<":
                raise ValueError("duplicate key or YAML merge")
            result[name] = self.construct_object(value)
        return result


def jobs(source):
    document = yaml.load(source, Loader=WorkflowLoader)
    result = document["jobs"]
    if (
        not result
        or not isinstance(result, dict)
        or not all(isinstance(job, dict) for job in result.values())
    ):
        raise ValueError("invalid jobs")
    return result


def known_runner(value, previous_label=None):
    if isinstance(value, str) and (choice := RUNNER_CHOICE.fullmatch(value)):
        unknown = [label for label in choice.groups() if not RUNNERS.fullmatch(label)]
        return not unknown or unknown == [previous_label]
    labels = value if isinstance(value, list) else [value]
    if not labels or not isinstance(labels[0], str) or not RUNNERS.fullmatch(labels[0]):
        return False
    return len(labels) == 1 or (
        labels[0].startswith("nscloud-")
        and all(
            isinstance(tag, str) and re.fullmatch(r"nscloud-cache-tag-[\w.-]+", tag)
            for tag in labels[1:]
        )
    )


def matrix_size(matrix):
    if matrix is SINGLE_JOB:
        return 1
    if not isinstance(matrix, dict) or not matrix or any("${{" in key for key in matrix):
        return None
    axes = {key: values for key, values in matrix.items() if key not in ("include", "exclude")}
    includes = matrix.get("include", [])
    excludes = matrix.get("exclude", [])
    if not all(isinstance(values, list) for values in matrix.values()):
        return None
    if any(not isinstance(row, dict) for row in includes + excludes):
        return None
    if any(not values for values in axes.values()):
        return None

    # Only subtract exclusions with unambiguous static string equality.
    values = itertools.chain(*axes.values(), *(row.values() for row in includes + excludes))
    if any(not isinstance(v, str) or "${{" in v for v in values):
        return None
    if any(not rule or not rule.keys() <= axes.keys() for rule in excludes):
        return None
    if not axes:
        return len(includes) or None
    if math.prod(map(len, axes.values())) > 256 or len(includes) + len(excludes) > 256:
        return None

    def matches(rule, row):
        return all(type(row[k]) is type(v) and row[k] == v for k, v in rule.items())

    rows = []
    for combination in itertools.product(*axes.values()):
        row = dict(zip(axes, combination))
        if not any(matches(rule, row) for rule in excludes):
            rows.append(row)

    # Includes can decorate original combinations, never earlier additions.
    extra = 0
    for entry in includes:
        constraints = {key: value for key, value in entry.items() if key in axes}
        if not any(matches(constraints, row) for row in rows):
            extra += 1
    return len(rows) + extra or None


SINGLE_JOB = object()


def matrix(job):
    strategy = job.get("strategy", {})
    if not isinstance(strategy, dict):
        return strategy
    return strategy.get("matrix", SINGLE_JOB)


def minutes(value):
    if isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,5}", value):
        return int(value)
    return 0


def check_job(job, previous, size, public):
    old_size = matrix_size(matrix(previous))
    same = previous and size == old_size and matrix(job) == matrix(previous)
    expanded = not same and (size is None or old_size is None or size > old_size)
    if size is None and not same:
        yield "declare a static matrix"
    elif size and size > MAX_MATRIX and expanded:
        yield f"reduce matrix from {size} to {MAX_MATRIX}"
    if "uses" in job:
        return

    timeout = job.get("timeout-minutes")
    old_timeout = previous.get("timeout-minutes")
    current = minutes(timeout)
    if not current or (current > MAX_TIMEOUT and (expanded or current > minutes(old_timeout))):
        yield f"set timeout-minutes to 1–{MAX_TIMEOUT}"

    runner = job.get("runs-on")
    if (
        public
        and previous.get("runs-on") == "blacksmith-12vcpu-macos-27"
        and runner == "macos-latest"
        and size is not None
        and not expanded
        and 0 < current <= minutes(old_timeout)
    ):
        return

    previous_label = previous.get("runs-on") if not expanded else None
    if not known_runner(runner, previous_label) and (
        not previous
        or expanded
        or runner != previous.get("runs-on")
        or (not same and "${{" in str(runner))
    ):
        yield "choose an approved runner of at most 8 vCPUs"


def compare(repository_id, path, before, after, *, public=False):
    errors = []
    old_total = sum(matrix_size(matrix(job)) or 256 for job in before.values())
    total = 0
    for name, job in after.items():
        previous = before.get(name, {})
        if ("uses" in job) != ("uses" in previous):
            previous = {}
        size = matrix_size(matrix(job))
        total += size or 256
        problems = list(check_job(job, previous, size, public))
        if problems:
            key = digest(
                repository_id,
                path,
                name,
                job.get("timeout-minutes"),
                job.get("runs-on"),
                job.get("strategy"),
                size,
            )
            if key not in EXCEPTIONS:
                errors.append(f"{name!r} — {', '.join(problems)} (review key {key})")

    if total > max(MAX_JOBS, old_total):
        key = digest(
            repository_id, path, total, {name: job.get("strategy") for name, job in after.items()}
        )
        if key not in EXCEPTIONS:
            errors.append(f"reduce expanded jobs from {total} to {MAX_JOBS} (review key {key})")
    return errors


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def command(*args):
    return subprocess.check_output(args, text=True)


def github_trees(repo, base, head):
    query = """
    query($owner:String!, $repo:String!, $base:String!, $head:String!,
          $old:String!, $new:String!) {
      repository(owner:$owner, name:$repo) {
        visibility
        base:object(expression:$base){oid}
        head:object(expression:$head){oid}
        old:object(expression:$old){... on Tree {entries {name oid mode}}}
        new:object(expression:$new){... on Tree {entries {name oid mode}}}
      }
    }"""
    owner, name = repo.split("/")
    data = json.loads(
        command(
            "gh",
            "api",
            "graphql",
            "-f",
            f"query={query}",
            "-f",
            f"owner={owner}",
            "-f",
            f"repo={name}",
            "-f",
            f"base={base}",
            "-f",
            f"head={head}",
            "-f",
            f"old={base}:.github/workflows",
            "-f",
            f"new={head}:.github/workflows",
        )
    )["data"]["repository"]
    if data["base"]["oid"] != base or data["head"]["oid"] != head:
        raise ValueError("cannot verify revisions")

    def entries(tree):
        if tree is None:
            return {}
        return {entry["name"]: (entry["mode"], entry["oid"]) for entry in tree["entries"]}

    return entries(data["old"]), entries(data["new"]), data["visibility"] == "PUBLIC"


def git_tree(ref):
    files = {}
    for entry in command("git", "ls-tree", "-z", ref, ".github/workflows/").split("\0"):
        if entry:
            metadata, path = entry.split("\t", 1)
            mode, _, oid = metadata.split()
            files[Path(path).name] = (int(mode, 8), oid)
    return files


INVALID_WORKFLOW = (yaml.YAMLError, ValueError, KeyError, TypeError, AttributeError, RecursionError)


def baseline_jobs(source):
    # An invalid base grants no exceptions. Check its replacement as a new workflow.
    try:
        return jobs(source)
    except INVALID_WORKFLOW:
        return {}


def main():
    if sys.argv[1:] == ["--github"]:
        repo = os.environ["GITHUB_REPOSITORY"]
        before, after, public = github_trees(repo, os.environ["BASE_SHA"], os.environ["GITHUB_SHA"])

        def read(oid):
            return command(
                "gh",
                "api",
                f"repos/{repo}/git/blobs/{oid}",
                "-H",
                "Accept: application/vnd.github.raw",
            )
    else:
        public = sys.argv[1:2] == ["--public"]
        base, head = sys.argv[2:] if public else sys.argv[1:]
        before, after = git_tree(base), git_tree(head)

        def read(oid):
            return command("git", "cat-file", "blob", oid)

    failed = False
    for path, (mode, oid) in after.items():
        if not path.lower().endswith((".yaml", ".yml")) or before.get(path) == (mode, oid):
            continue
        try:
            if mode not in (0o100644, 0o100755):
                raise ValueError("expected a regular file")
            old = baseline_jobs(read(before[path][1])) if path in before else {}
            issues = compare(
                os.getenv("GITHUB_REPOSITORY_ID"), path, old, jobs(read(oid)), public=public
            )
        except INVALID_WORKFLOW:
            issues = ["cannot evaluate YAML, use explicit mappings and unique keys"]
        for issue in issues:
            print(f"Workflow {path!r} — {issue}")
            failed = True
    if failed:
        sys.exit("See https://github.com/softmax-universe/org-workflows#workflow-policy")
    print("Workflow budget check passed.")


if __name__ == "__main__":
    main()

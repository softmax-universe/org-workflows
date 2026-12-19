import unittest
from unittest.mock import patch

import policy


def check(job, previous=None):
    before = {"build": previous} if previous else {}
    return policy.compare("1", "check.yml", before, {"build": job})


class WorkflowBudget(unittest.TestCase):
    def test_repair_invalid_workflow_without_inheriting_limits(self):
        tree = {"check.yml": (0o100644, "old")}
        after = {"check.yml": (0o100644, "new")}
        valid = "jobs: {build: {runs-on: ubuntu-latest, timeout-minutes: 5}}"
        with (
            patch("sys.argv", ["policy.py", "base", "head"]),
            patch.object(policy, "git_tree", side_effect=lambda ref: tree if ref == "base" else after),
            patch.object(policy, "command") as read,
            patch("builtins.print"),
        ):
            read.side_effect = ["", valid]
            policy.main()
            for candidate in ["", valid.replace(": 5", ": 50")]:
                read.side_effect = ["jobs: [", candidate]
                with self.assertRaises(SystemExit):
                    policy.main()
            read.side_effect = OSError("cannot read base")
            with self.assertRaises(OSError):
                policy.main()

    def test_runner_authority(self):
        for label in [
            "ubuntu-24.04",
            "windows-latest",
            "blacksmith-8vcpu-ubuntu-2404",
            ["nscloud-ubuntu-24.04-amd64-8x16-with-cache", "nscloud-cache-tag-build"],
        ]:
            self.assertFalse(check({"runs-on": label, "timeout-minutes": "15"}))
        for label in [
            "macos-latest",
            "blacksmith-16vcpu-ubuntu-2404",
            "nscloud-ubuntu-24.04-arm64-16x32",
            ["ubuntu-latest", "privileged"],
            {"group": "special"},
            "${{ inputs.runner }}",
        ]:
            self.assertTrue(check({"runs-on": label, "timeout-minutes": "15"}))

    def test_bounded_runner_choices(self):
        job = {"timeout-minutes": "10", "runs-on": "macos-latest"}
        for condition in [
            "github.event.pull_request.draft",
            "matrix.version == '1.0'",
            "needs.plan.outputs.mode == 'small'",
        ]:
            choice = "${{ " + condition + " && 'ubuntu-latest' || 'macos-latest' }}"
            proposed = {**job, "runs-on": choice}
            self.assertFalse(check(proposed, job))
            self.assertTrue(check(proposed))
            self.assertTrue(check({**proposed, "strategy": {"matrix": {"x": ["a", "b"]}}}, job))
            self.assertFalse(
                check({**job, "runs-on": choice.replace("macos-latest", "windows-latest")})
            )
        unsafe = "${{ inputs.runner || github.event.pull_request.draft && 'ubuntu-latest' || 'windows-latest' }}"
        self.assertTrue(check({**job, "runs-on": unsafe}, job))

    def test_changed_workflow_requires_timeouts_on_all_runner_jobs(self):
        before = {"build": {"runs-on": "ubuntu-latest"}}
        after = {**before, "test": {"uses": "./.github/workflows/tests.yml"}}
        problems = policy.compare("1", "check.yml", before, after)
        self.assertEqual(len(problems), 1)
        self.assertIn("'build' — set timeout-minutes", problems[0])

    def test_public_mac_migration_cannot_grow(self):
        old = {"runs-on": "blacksmith-12vcpu-macos-27", "timeout-minutes": "10"}
        new = {"runs-on": "macos-latest", "timeout-minutes": "10"}
        before = {"build": old}
        self.assertTrue(check(new, old))
        self.assertFalse(policy.compare("1", "ci.yml", before, {"build": new}, public=True))
        for proposal in [
            {"other": new},
            {"build": {**new, "timeout-minutes": "11"}},
            {"build": {**new, "runs-on": "macos-latest-large"}},
            {"build": {**new, "strategy": {"matrix": {"x": ["a", "b"]}}}},
        ]:
            self.assertTrue(policy.compare("1", "ci.yml", before, proposal, public=True))

    def test_timeout_and_review_scope(self):
        for timeout in [None, "0", "16", "${{ inputs.minutes }}"]:
            job = {"timeout-minutes": timeout, "runs-on": "ubuntu-latest"}
            self.assertTrue(check(job))
        key = policy.digest("1", "check.yml", "build", timeout, "ubuntu-latest", None, 1)
        with patch.object(policy, "EXCEPTIONS", {key}):
            self.assertFalse(check(job))
            self.assertTrue(check({**job, "runs-on": "macos-latest"}))
            self.assertTrue(policy.compare("2", "check.yml", {}, {"build": job}))

    def test_grandfathering_does_not_multiply_legacy_jobs(self):
        previous = {"timeout-minutes": "40", "runs-on": "macos-latest"}
        self.assertFalse(check({**previous, "timeout-minutes": "20"}, previous))
        self.assertTrue(check({**previous, "timeout-minutes": "60"}, previous))
        self.assertTrue(check({**previous, "strategy": {"matrix": {"x": ["a", "b"]}}}, previous))

    def test_reusable_matrix_and_workflow_total(self):
        matrix = {
            "os": ["a", "b", "c"],
            "arch": ["x", "y", "z"],
            "exclude": [{"os": "a", "arch": "x"}],
            "include": [{"color": "green"}],
        }
        job = {"uses": "./.github/workflows/reuse.yml", "strategy": {"matrix": matrix}}
        self.assertFalse(check(job))
        ninth = {"uses": "./.github/workflows/other.yml"}
        nine = {"one": job, "two": ninth}
        problems = policy.compare("1", "check.yml", {}, nine)
        self.assertEqual(len(problems), 1)
        self.assertIn("reduce expanded jobs from 9 to 8", problems[0])
        self.assertFalse(policy.compare("1", "check.yml", dict(nine, three=ninth), nine))
        matrix["include"].append({"os": "a", "arch": "x"})
        self.assertTrue(check(job))

    def test_unknown_and_ambiguous_inputs(self):
        for matrix in [
            "${{ fromJSON(inputs.jobs) }}",
            {"include": "${{ inputs.jobs }}"},
            {"a": ["${{ inputs.jobs }}"]},
        ]:
            self.assertTrue(check({"uses": "reusable", "strategy": {"matrix": matrix}}))
        with self.assertRaises(ValueError):
            policy.jobs("jobs: {build: {runs-on: macos-latest, RUNS-ON: ubuntu-latest}}")

"""Synthetic platform reports test the comparison logic only."""
import unittest
from importlib.metadata import version
from types import SimpleNamespace

from tools import qualify


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.refs = {profile: dict(profile=profile, sha256=profile, candidate=profile,
                                   motion={"status": "matched" if profile != "none" else "unavailable"},
                                   controller={"status": "matched" if profile == "power" else "unavailable"},
                                   status="unavailable" if profile == "none" else "matched")
                     for profile in qualify.PROFILES}
        self.reports = []
        for system in sorted(qualify.SYSTEMS):
            host = dict(system=system, machine="test")
            runtime = dict(host, mango=version("mango-robotics"))
            self.reports.append(dict(outcome="pass", mode="archives", wheel={"sha256": "wheel"}, host=host,
                                     detached=[dict(row, runtime=runtime) for row in self.refs.values()]))

    def test_native_matrix_requires_every_host_and_exact_inputs(self):
        def issues():
            return qualify.platform_results(self.reports, "wheel", self.refs)

        self.assertEqual(issues(), [])
        self.reports[0]["wheel"]["sha256"] = "old"
        self.reports[1]["detached"][0]["sha256"] = "changed"
        self.reports.pop()
        self.assertEqual(len(issues()), 3)
        self.assertIn("Windows native replay missing", issues())

    def test_one_machine_cannot_cover_multiple_hosts(self):
        self.reports[1]["host"]["system"] = "Darwin"
        blockers = qualify.platform_results(self.reports, "wheel", self.refs)
        self.assertIn("Linux native replay missing", blockers)
        self.assertIn("duplicate or unexpected native platform", blockers)

    def test_no_inputs_never_qualify(self):
        args = SimpleNamespace(motion=None, power=None, flag=None, none=None, holdout=None, wheel=None, smoke=[])
        result = qualify.qualify(args)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("holdout missing", result["blockers"])

"""Validate observed backing pixels, rather than accepting a display label alone."""

import json
import unittest
from unittest.mock import patch

from test_desktop_release import make_account, make_displays, make_native
from test_desktop_signing import POLICY, WHEEL, signed_reports
from tools import desktop_displays as displays, desktop_qualification as audit


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.reports = signed_reports()

    def qualify(self, evidence):
        return audit.qualify_desktop(
            self.reports, wheel_sha256=WHEEL, policy=POLICY, first_release=True,
            native_reports=list(map(make_native, self.reports)), account_reports=list(map(make_account, self.reports)),
            mac_displays=evidence,
        )

    def test_only_visible_native_mixed_display_evidence_qualifies(self):
        evidence = make_displays(self.reports[0])
        self.assertTrue(self.qualify(evidence)["distribution_ready"])
        for bad in (None, [], {}, {**evidence, "scope": "rehearsal"}, {**evidence, "emulated": []},
                    {**evidence, "lifecycle_sha256": "d" * 64}, {**evidence, "native": evidence["native"][:2]}):
            self.assertFalse(self.qualify(bad)["distribution_ready"])
        for index, change in (
            (0, {"hidden": True}), (1, {"native_scale": 2}), (1, {"focused": False}), (1, {"candidate": "other"}),
            (1, {"backing": [1492, 706]}), (1, {"physical": [2048, 1280]}), (1, {"viewport": [1024, 640]}),
            (1, {"native_scale": 2, "scale": 2, "physical": [2048, 1280], "backing": [1492, 706]}),
            (1, {"label": "Front view, wrong size"}), (1, {"scale": True}), (1, {"css": [None, 1]}),
            (2, {"restored": False}), (2, {"drawing": "b" * 64}), (1, {"model": "c" * 64}),
        ):
            with self.subTest(index=index, change=change):
                data = make_displays(self.reports[0])
                data["native"][index].update(change)
                result = self.qualify(data)
                self.assertFalse(result["distribution_ready"])
                self.assertEqual(result["mac_displays"], "failed")

    def test_single_display_resize_is_distinct_from_crossing_displays(self):
        evidence = make_displays(self.reports[0])
        rows = evidence["native"]
        rows[1].update(scale=2, native_scale=2, physical=[1600, 1120], viewport=[800, 528],
                       css=[732, 306], backing=[1464, 612])
        audit.check_display_samples(rows, evidence["candidate"], "resize")
        self.assertFalse(self.qualify(evidence)["distribution_ready"])

    def test_preflight_distinguishes_blocked_login_and_hardware(self):
        with (patch.object(displays.subprocess, "run") as probe,
              patch.object(displays.registration, "clean_account", side_effect=ValueError("existing profile"))):
            for locked, scales, ready in [(True, [2, 1], False), (False, [2, 2], False), (False, [2, 1], True)]:
                probe.return_value.stdout = json.dumps({"locked": locked, "scales": scales})
                result = displays.preflight()
                self.assertEqual(result["mixed_ready"], ready)
                self.assertEqual(result["account"], "existing profile")

    def test_missing_displays_do_not_open_the_project(self):
        with (patch.object(displays, "preflight", return_value={"mixed_ready": False}),
              patch.object(displays.account, "_inputs") as verify,
              self.assertRaisesRegex(ValueError, "unlocked")):
            displays.verify(None, None, None)
        verify.assert_not_called()

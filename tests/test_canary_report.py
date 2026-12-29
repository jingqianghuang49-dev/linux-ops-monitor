import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from drills.canary.report import RATIO, generate


def fixture(n=19):
    rows = []
    for i in range(32 + n):
        bad = 16 <= i < 16 + n
        row = {"t": 1700000000 + i, "codes": [200, 200, 200, 502 if bad else 200]}
        if i >= 4:
            row.update({"up": 1, "nginx_up": 1, RATIO: .25 if bad else 0})
        if bad:
            row["alert"] = "pending" if i < 24 else "firing"
        rows.append(row)
    return {"rounds": rows, "first_bad": 16, "first_good": 16 + n,
            "notifications": {"FIRING": rows[29]["t"], "RESOLVED": rows[-4]["t"]}}


class ReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "review"

    @patch.dict(os.environ, GITHUB_RUN_NUMBER="12", GITHUB_RUN_ATTEMPT="2", GITHUB_SHA="a" * 40)
    def test_self_contained_outputs_match_the_run(self):
        for n in (19, 22):
            out = self.folder / str(n)
            report = fixture(n)
            report["rounds"][0]["debug"] = "DO_NOT_PUBLISH"
            generate(report, out)
            self.assertEqual({p.name for p in out.iterdir()}, {"chart.svg", "report.html"})
            svg = (out / "chart.svg").read_text(encoding="utf-8")
            ElementTree.fromstring(svg)
            html = (out / "report.html").read_text(encoding="utf-8")
            self.assertIn(svg, html)
            self.assertIn(f"{n} / {4*n} 次", svg)
            self.assertIn("Actions #12.2", svg)
            self.assertIn("约 <strong>13 秒", html)
            self.assertEqual(html.count('class="s502"'), n)
            self.assertNotIn("DO_NOT_PUBLISH", html)
            self.assertNotIn("<script", html)

    def test_rejects_missing_recovery_and_bad_samples(self):
        for change in (lambda d: d["notifications"].pop("RESOLVED"),
                       lambda d: d["rounds"][-1].update({RATIO: .12}),
                       lambda d: d["rounds"][18]["codes"].__setitem__(0, 502),
                       lambda d: d["rounds"][18].pop(RATIO)):
            report = fixture()
            change(report)
            with self.assertRaises(ValueError):
                generate(report, self.folder)
            self.assertFalse(self.folder.exists())

    def test_existing_directory_is_not_overwritten(self):
        self.folder.mkdir()
        with self.assertRaises(FileExistsError):
            generate(fixture(), self.folder)
        self.assertEqual(list(self.folder.iterdir()), [])

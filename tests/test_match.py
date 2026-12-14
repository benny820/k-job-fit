import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from match import evaluate


class MatchTest(unittest.TestCase):
    def setUp(self):
        self.posting = json.loads((ROOT / "examples/posting.json").read_text(encoding="utf-8"))
        self.profile = json.loads((ROOT / "examples/profile.json").read_text(encoding="utf-8"))

    def test_example(self):
        result = evaluate(self.posting, self.profile)
        self.assertEqual(result["verdict"], "REVIEW")
        self.assertEqual([r["status"] for r in result["requirements"]], ["MET", "UNKNOWN", "NOT_MET"])

    def test_preferred_does_not_veto(self):
        self.profile["statement"] += " Python으로 2년간 주문 집계를 자동화했습니다."
        self.profile["evidence"].append({"requirement_id": "python", "assessment": "MET",
                                         "quote": "Python으로 2년간 주문 집계를 자동화했습니다."})
        self.assertEqual(evaluate(self.posting, self.profile)["verdict"], "READY")

    def test_explicit_miss_vetoes(self):
        self.profile["statement"] = self.profile["statement"].replace(
            "가상 프로젝트에서 SQL로 주간 주문 데이터를 집계했습니다.", "SQL 집계 경험이 없습니다.")
        self.profile["evidence"][0] = {"requirement_id": "sql", "assessment": "NOT_MET",
                                       "quote": "SQL 집계 경험이 없습니다."}
        self.assertEqual(evaluate(self.posting, self.profile)["verdict"], "NOT_ELIGIBLE")

    def test_conflict_needs_review(self):
        neg = copy.deepcopy(self.profile["evidence"][0])
        neg["assessment"] = "NOT_MET"
        self.profile["evidence"].append(neg)
        result = evaluate(self.posting, self.profile)
        self.assertEqual(result["requirements"][0]["status"], "CONFLICT")
        self.assertEqual(result["verdict"], "REVIEW")

    def test_rejects_missing_statement_quote(self):
        self.profile["evidence"][0]["quote"] = "원문에 없는 근거"
        with self.assertRaisesRegex(ValueError, "지원자 원문"):
            evaluate(self.posting, self.profile)

    def test_rejects_missing_posting_quote(self):
        self.posting["requirements"][0]["quote"] = "원문에 없는 요건"
        with self.assertRaisesRegex(ValueError, "공고 원문"):
            evaluate(self.posting, self.profile)

    def test_no_required_needs_review(self):
        for req in self.posting["requirements"]:
            req["kind"] = "preferred"
        self.assertEqual(evaluate(self.posting, self.profile)["verdict"], "REVIEW")

    def test_rejects_duplicate_ids(self):
        self.posting["requirements"].append(self.posting["requirements"][0])
        with self.assertRaisesRegex(ValueError, "중복"):
            evaluate(self.posting, self.profile)


if __name__ == "__main__":
    unittest.main()

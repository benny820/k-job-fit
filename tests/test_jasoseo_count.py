"""tools/jasoseo_count.py measures 자기소개서 answers the way Korean portals do.

10-korean-jasoseo.md forbids estimating a count, so the counter is the only
thing standing between a draft and a portal that truncates the closing
sentence. These cases pin each basis, the sheet format the spec writes, the
NFD trap, and the exit codes the spec relies on.
"""
import json
import os
import subprocess
import sys
import unicodedata
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "jasoseo_count.py"
SPEC = REPO / ".claude" / "skills" / "job-application-assistant" / "10-korean-jasoseo.md"

sys.path.insert(0, str(REPO / "tools"))
import jasoseo_count as jc  # noqa: E402


def run(*args, stdin=None):
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    return subprocess.run(
        [sys.executable, str(TOOL), *map(str, args)],
        input=stdin.encode("utf-8") if stdin is not None else None,
        capture_output=True,
        env=env,
    )


class CountBases(unittest.TestCase):
    def test_every_basis(self):
        r = jc.count("한글 ab\n다")
        self.assertEqual(r["with_spaces"], 7)  # 한 글 space a b newline 다
        self.assertEqual(r["no_spaces"], 5)
        self.assertEqual(r["bytes_cp949"], 2 * 3 + 1 + 2 + 1)  # 3 Hangul, space, ab, newline
        self.assertEqual(r["bytes_utf8"], 3 * 3 + 1 + 2 + 1)
        self.assertEqual(r["lines"], 2)

    def test_crlf_counts_as_one_line_break(self):
        self.assertEqual(jc.count("가\r\n나")["with_spaces"], 3)

    def test_surrounding_whitespace_is_not_counted(self):
        self.assertEqual(jc.count("\n  가나  \n")["with_spaces"], 2)

    def test_nfd_hangul_is_normalised_and_reported(self):
        nfd = unicodedata.normalize("NFD", "한글")
        self.assertEqual(len(nfd), 6)
        r = jc.count(nfd)
        self.assertEqual(r["with_spaces"], 2)
        self.assertTrue(r["normalised_from_nfd"])

    def test_invisible_and_cp949_unencodable_characters_are_reported(self):
        r = jc.count("가​나 😀")
        self.assertEqual(r["invisible_chars"], 1)
        self.assertEqual(r["cp949_unencodable"], ["😀"])


class LimitParsing(unittest.TestCase):
    def test_limit_lines(self):
        cases = {
            "1000자 (공백 포함)": (1000, "with_spaces", True),
            "1,500자(공백제외)": (1500, "no_spaces", True),
            "2000byte": (2000, "bytes_cp949", True),
            "2000 바이트": (2000, "bytes_cp949", True),
            "3000byte (UTF-8)": (3000, "bytes_utf8", True),
            "800자": (800, "with_spaces", False),
        }
        for body, expected in cases.items():
            with self.subTest(body=body):
                self.assertEqual(jc.parse_limit(body), expected)

    def test_unreadable_limit_is_an_error(self):
        with self.assertRaises(jc.SheetError):
            jc.parse_limit("천 자")


SHEET = """# 자기소개서: 테스트 / 개발
## [문항 1] 지원 동기
문항 원문: 지원 동기를 쓰시오
제한: 10자 (공백 포함)
<<<
가나다라마
>>>
=== NOTE TO SELF (붙여넣지 말 것) ===
이 줄은 세지 않는다 이 줄은 세지 않는다
=== END NOTE ===
## [문항 2] 포부
제한: 4자 (공백 제외)
<<<
가 나 다 라 마
>>>
"""


class SheetMode(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def write(self, text):
        p = self.dir / "jasoseo.txt"
        p.write_text(text, encoding="utf-8")
        return p

    def test_sheet_counts_only_answer_blocks_and_flags_over_limit(self):
        proc = run("--sheet", self.write(SHEET), "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr.decode("utf-8", "replace"))
        rows = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual([r["title"] for r in rows], ["[문항 1] 지원 동기", "[문항 2] 포부"])
        self.assertEqual(rows[0]["used"], 5)
        self.assertFalse(rows[0]["over"])
        self.assertTrue(any("분량 부족" in w for w in rows[0]["warnings"]))
        self.assertEqual(rows[1]["basis"], "no_spaces")
        self.assertEqual(rows[1]["used"], 5)
        self.assertTrue(rows[1]["over"])

    def test_sheet_within_limits_exits_zero_and_prints_utf8_under_legacy_stdout(self):
        ok = SHEET.replace("제한: 4자 (공백 제외)", "제한: 5자 (공백 제외)")
        proc = run("--sheet", self.write(ok))
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        out = proc.stdout.decode("utf-8")
        self.assertIn("제한 초과 0개", out)
        self.assertNotIn("세지 않는다", out)

    def test_nfd_inside_a_sheet_answer_is_reported(self):
        nfd = SHEET.replace("가나다라마", unicodedata.normalize("NFD", "한글한글"))
        rows = json.loads(run("--sheet", self.write(nfd), "--json").stdout.decode("utf-8"))
        self.assertEqual(rows[0]["used"], 4)
        self.assertTrue(rows[0]["normalised_from_nfd"])

    def test_unclosed_block_is_a_parse_error(self):
        proc = run("--sheet", self.write("## a\n<<<\n가\n"))
        self.assertEqual(proc.returncode, 2)

    def test_sheet_without_blocks_is_a_parse_error(self):
        self.assertEqual(run("--sheet", self.write("## a\n가\n")).returncode, 2)


class SingleTextMode(unittest.TestCase):
    def test_stdin_with_limit(self):
        proc = run("--limit", "3", "--basis", "no_spaces", "--json", stdin="가 나 다 라")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8"))[0]["used"], 4)

    def test_counts_without_limit_exit_zero(self):
        proc = run(stdin="가나다")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("공백 포함 3자", proc.stdout.decode("utf-8"))

    def test_basis_requires_limit(self):
        self.assertEqual(run("--basis", "no_spaces", stdin="가").returncode, 2)


if __name__ == "__main__":
    unittest.main()

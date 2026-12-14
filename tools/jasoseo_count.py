#!/usr/bin/env python3
"""Count Korean self-introduction (자기소개서) answers the way portals do.

Korean application portals cap each 자소서 answer by one of four bases, and
the posting does not always say which:

  * 공백 포함 (with_spaces)  - every character, spaces and line breaks included
  * 공백 제외 (no_spaces)    - every character that is not whitespace
  * byte, 한글 2byte (bytes_cp949) - legacy portals and many 공공기관 systems
                               store answers in EUC-KR/CP949, where a Hangul
                               syllable is 2 bytes and ASCII is 1
  * byte, UTF-8 (bytes_utf8) - newer systems that count raw UTF-8, where a
                               Hangul syllable is 3 bytes

An estimate is wrong often enough to matter: a portal that truncates at the
limit cuts the closing sentence, and one that rejects over-limit text loses
the draft. Check the portal instructions before choosing a counting basis.

Text is NFC-normalised before counting. Hangul copied from macOS files or
some PDF viewers arrives decomposed (NFD): one syllable becomes two or three
jamo code points, so a naive count roughly doubles. The tool reports when it
had to normalise, because the text the user pastes may still be NFD.

Two modes:

  Single text:  jasoseo_count.py --in answer.txt [--limit 1000 --basis with_spaces]
                (or the text on stdin)
  Answer sheet: jasoseo_count.py --sheet jasoseo.txt

The sheet format is one
block per answer: a `## ` heading, an optional `제한:` line, and the answer
between a line holding only `<<<` and a line holding only `>>>`:

    ## [문항 1] 지원 동기
    제한: 1000자 (공백 포함)
    <<<
    answer text
    >>>

Anything outside `<<<`/`>>>` (NOTE TO SELF blocks, the header) is not
counted. A `제한:` line reads `<N>자 (공백 포함)`, `<N>자 (공백 제외)`,
`<N>byte` / `<N>바이트` (한글 2byte), or `<N>byte (UTF-8)`. `<N>자` with no
qualifier is counted as 공백 포함 and warned about, since the basis was not
confirmed.

Exit codes: 0 every answer within its limit; 1 at least one answer over its
limit; 2 usage or parse error. Under-filling (below 80% of the limit) and
invisible characters are reported as warnings and never change the exit code.
Reads files only; writes nothing but stdout/stderr.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

BASES = ("with_spaces", "no_spaces", "bytes_cp949", "bytes_utf8")
BASIS_LABEL = {
    "with_spaces": "공백 포함",
    "no_spaces": "공백 제외",
    "bytes_cp949": "byte (한글 2byte)",
    "bytes_utf8": "byte (UTF-8)",
}
UNDERFILL_RATIO = 0.8

# Characters that render as nothing but still count against a limit (and can
# make a portal reject or mangle the answer).
INVISIBLE = {
    "​", "‌", "‍", "⁠", "﻿", "­",
    "‪", "‫", "‬", "‭", "‮",
    "⁦", "⁧", "⁨", "⁩",
}

LIMIT_LINE = re.compile(r"^\s*제한\s*[:：]\s*(?P<body>.+?)\s*$")
LIMIT_BODY = re.compile(
    r"^(?P<n>\d[\d,]*)\s*(?P<unit>자|byte|bytes|바이트|Byte|BYTE)?\s*(?P<qual>.*)$"
)
HEADING = re.compile(r"^##\s+(?P<title>.+?)\s*$")


class SheetError(ValueError):
    pass


def normalise(text: str) -> tuple[str, bool]:
    """NFC-normalise and unify line endings. Returns (text, was_changed_by_nfc)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    nfc = unicodedata.normalize("NFC", text)
    return nfc, nfc != text


def cp949_bytes(text: str) -> tuple[int, list[str]]:
    """Byte length in CP949. Unencodable characters count as 2 and are returned."""
    total = 0
    missing: list[str] = []
    for ch in text:
        try:
            total += len(ch.encode("cp949"))
        except UnicodeEncodeError:
            total += 2
            missing.append(ch)
    return total, missing


def count(text: str) -> dict:
    text, was_nfd = normalise(text)
    text = text.strip()
    cp949, missing = cp949_bytes(text)
    return {
        "with_spaces": len(text),
        "no_spaces": sum(1 for ch in text if not ch.isspace()),
        "bytes_cp949": cp949,
        "bytes_utf8": len(text.encode("utf-8")),
        "lines": text.count("\n") + 1 if text else 0,
        "normalised_from_nfd": was_nfd,
        "invisible_chars": sum(1 for ch in text if ch in INVISIBLE),
        # Invisible characters are reported on their own line above.
        "cp949_unencodable": sorted(set(missing) - INVISIBLE),
    }


def parse_limit(body: str) -> tuple[int, str, bool]:
    """Parse the text after `제한:`. Returns (limit, basis, basis_confirmed)."""
    m = LIMIT_BODY.match(body.strip())
    if not m:
        raise SheetError(f"제한 줄을 읽을 수 없습니다: {body!r}")
    limit = int(m.group("n").replace(",", ""))
    if limit <= 0:
        raise SheetError(f"제한은 1 이상이어야 합니다: {body!r}")
    unit = (m.group("unit") or "").lower()
    qual = re.sub(r"\s+", "", m.group("qual") or "")
    if unit in ("byte", "bytes", "바이트"):
        if "utf" in qual.lower():
            return limit, "bytes_utf8", True
        return limit, "bytes_cp949", True
    if "공백제외" in qual:
        return limit, "no_spaces", True
    if "공백포함" in qual:
        return limit, "with_spaces", True
    return limit, "with_spaces", False


def parse_sheet(text: str) -> list[dict]:
    # Unify line endings only. Answer text stays as written so count() can
    # report NFD; headings and 제한 lines are matched on their NFC form.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    answers: list[dict] = []
    title = None
    limit = None
    in_answer = False
    buf: list[str] = []
    start_line = 0
    for lineno, line in enumerate(text.split("\n"), 1):
        stripped = line.strip()
        nfc_line = unicodedata.normalize("NFC", line)
        if in_answer:
            if stripped == ">>>":
                answers.append({
                    "title": title or f"(제목 없음, {start_line}행)",
                    "limit": limit,
                    "text": "\n".join(buf),
                    "line": start_line,
                })
                in_answer = False
                buf = []
                limit = None
            elif stripped == "<<<":
                raise SheetError(f"{lineno}행: 이전 답변이 '>>>'로 닫히지 않았습니다")
            else:
                buf.append(line)
            continue
        if stripped == "<<<":
            in_answer = True
            start_line = lineno
            continue
        if stripped == ">>>":
            raise SheetError(f"{lineno}행: 짝이 없는 '>>>'")
        h = HEADING.match(nfc_line)
        if h:
            title = h.group("title")
            limit = None
            continue
        lm = LIMIT_LINE.match(nfc_line)
        if lm:
            limit = parse_limit(lm.group("body"))
    if in_answer:
        raise SheetError(f"{start_line}행에서 시작한 답변이 '>>>'로 닫히지 않았습니다")
    if not answers:
        raise SheetError("'<<<' ... '>>>' 답변 블록을 하나도 찾지 못했습니다")
    return answers


def evaluate(text: str, limit: tuple[int, str, bool] | None) -> dict:
    result = count(text)
    warnings: list[str] = []
    result["over"] = False
    if limit is not None:
        n, basis, confirmed = limit
        used = result[basis]
        result.update({
            "limit": n,
            "basis": basis,
            "basis_confirmed": confirmed,
            "used": used,
            "remaining": n - used,
            "fill_ratio": round(used / n, 3),
        })
        if used > n:
            result["over"] = True
        elif used < n * UNDERFILL_RATIO:
            warnings.append(
                f"분량 부족: 제한의 {used / n:.0%}만 사용 (권장 {UNDERFILL_RATIO:.0%} 이상)"
            )
        if not confirmed:
            warnings.append("글자 수 기준(공백 포함/제외)이 명시되지 않아 공백 포함으로 계산함 - 공고에서 확인 필요")
    if result["normalised_from_nfd"]:
        warnings.append("NFD(자모 분리) 한글을 NFC로 정규화해 계산함 - 붙여넣을 텍스트도 NFC인지 확인 필요")
    if result["invisible_chars"]:
        warnings.append(f"보이지 않는 문자 {result['invisible_chars']}개 포함 - 제거 권장")
    if result["cp949_unencodable"]:
        chars = " ".join(f"U+{ord(c):04X}" for c in result["cp949_unencodable"])
        warnings.append(f"EUC-KR/CP949로 표현할 수 없는 문자 포함 ({chars}) - 구형 포털에서 깨질 수 있음")
    result["warnings"] = warnings
    return result


def render(rows: list[tuple[str, dict]]) -> str:
    out: list[str] = []
    for title, r in rows:
        out.append(f"▶ {title}")
        out.append(
            f"  공백 포함 {r['with_spaces']}자 | 공백 제외 {r['no_spaces']}자 | "
            f"{r['bytes_cp949']}byte (한글 2byte) | {r['bytes_utf8']}byte (UTF-8)"
        )
        if "limit" in r:
            status = "초과" if r["over"] else "통과"
            out.append(
                f"  {status}: {BASIS_LABEL[r['basis']]} 기준 {r['used']} / {r['limit']} "
                f"({r['fill_ratio']:.0%}, 남은 {r['remaining']})"
            )
        for w in r["warnings"]:
            out.append(f"  ⚠ {w}")
    over = sum(1 for _, r in rows if r["over"])
    out.append(f"결과: 답변 {len(rows)}개, 제한 초과 {over}개")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)  # absent on a StringIO under test
        if reconfigure:
            reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="자기소개서 글자 수 / byte 계산기")
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--in", dest="infile", help="답변 하나가 든 텍스트 파일 (생략하면 stdin)")
    src.add_argument("--sheet", help="'## 제목 / 제한: / <<< ... >>>' 형식의 답변 시트")
    parser.add_argument("--limit", type=int, help="--in 모드의 글자/byte 제한")
    parser.add_argument("--basis", choices=BASES, help="--in 모드의 제한 기준")
    parser.add_argument("--json", action="store_true", help="JSON으로 출력")
    args = parser.parse_args(argv)

    if args.sheet and (args.limit is not None or args.basis):
        parser.error("--limit/--basis는 --sheet와 함께 쓸 수 없습니다 (시트의 '제한:' 줄을 사용)")
    if args.basis and args.limit is None:
        parser.error("--basis에는 --limit이 필요합니다")
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit은 1 이상이어야 합니다")

    try:
        if args.sheet:
            raw = Path(args.sheet).read_text(encoding="utf-8")
            rows = [(a["title"], evaluate(a["text"], a["limit"])) for a in parse_sheet(raw)]
        else:
            if args.infile:
                raw = Path(args.infile).read_text(encoding="utf-8")
            else:
                # Decode stdin as UTF-8 whatever the host locale: a Windows
                # pipe defaults to the ANSI code page and garbles Hangul.
                buf = getattr(sys.stdin, "buffer", None)
                raw = buf.read().decode("utf-8") if buf is not None else sys.stdin.read()
            limit = None
            if args.limit is not None:
                limit = (args.limit, args.basis or "with_spaces", args.basis is not None)
            rows = [(args.infile or "stdin", evaluate(raw, limit))]
    except (OSError, UnicodeDecodeError) as exc:
        print(f"jasoseo_count: 파일을 읽을 수 없습니다: {exc}", file=sys.stderr)
        return 2
    except SheetError as exc:
        print(f"jasoseo_count: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(
            [{"title": t, **r} for t, r in rows], ensure_ascii=False, indent=2
        ))
    else:
        print(render(rows))
    return 1 if any(r["over"] for _, r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())

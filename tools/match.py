#!/usr/bin/env python3
"""Compare structured job requirements and applicant-provided evidence offline."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

STATUS = {
    "MET": "충족",
    "NOT_MET": "미충족",
    "UNKNOWN": "정보 부족",
    "CONFLICT": "근거 상충",
}
OUTCOME = {"READY": "필수요건 충족", "REVIEW": "필수요건 확인 필요", "NOT_ELIGIBLE": "미충족 필수요건 있음"}


def string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: 비어 있지 않은 문자열이 필요합니다.")
    return value.strip()


def records(value: Any, field: str) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError(f"{field}: 객체 목록이 필요합니다.")
    return value


def contains(text: str, excerpt: str) -> bool:
    return " ".join(excerpt.split()) in " ".join(text.split())


def evaluate(job: dict, profile: dict) -> dict:
    title = string(job.get("title"), "title")
    description = string(job.get("posting_text"), "posting_text")
    statement = string(profile.get("statement"), "statement")
    requirements = records(job.get("requirements"), "requirements")
    if not requirements:
        raise ValueError("requirements: 최소 1개 요건을 입력하세요.")
    ids: set[str] = set()
    for requirement in requirements:
        req_id = string(requirement.get("id"), "requirement.id")
        if req_id in ids:
            raise ValueError(f"중복된 요건 ID: {req_id}")
        ids.add(req_id)
    evidence: dict[str, list[dict]] = {}
    for item in records(profile.get("evidence"), "evidence"):
        req_id = string(item.get("requirement_id"), "evidence.requirement_id")
        if req_id not in ids:
            raise ValueError(f"알 수 없는 요건 ID: {req_id}")
        if item.get("assessment") not in ("MET", "NOT_MET"):
            raise ValueError(f"{req_id}: 근거 판정은 MET 또는 NOT_MET이어야 합니다.")
        quote = string(item.get("quote"), "evidence.quote")
        if not contains(statement, quote):
            raise ValueError(f"{req_id}: 지원자 원문에서 근거 문구를 찾을 수 없습니다.")
        evidence.setdefault(req_id, []).append({"assessment": item["assessment"], "quote": quote})

    rows = []
    for requirement in requirements:
        req_id = string(requirement.get("id"), "requirement.id")
        label = string(requirement.get("label"), "requirement.label")
        quote = string(requirement.get("quote"), "requirement.quote")
        kind = requirement.get("kind")
        if kind not in ("required", "preferred"):
            raise ValueError(f"{req_id}: kind는 required 또는 preferred여야 합니다.")
        if not contains(description, quote):
            raise ValueError(f"{req_id}: 공고 원문에서 요건 문구를 찾을 수 없습니다.")
        supporting = evidence.get(req_id, [])
        choices = {e["assessment"] for e in supporting}
        result = next(iter(choices)) if len(choices) == 1 else ("CONFLICT" if choices else "UNKNOWN")
        rows.append(dict(id=req_id, label=label, kind=kind, status=result, posting_quote=quote, evidence=supporting))

    required = [row["status"] for row in rows if row["kind"] == "required"]
    verdict = ("NOT_ELIGIBLE" if "NOT_MET" in required else
               "REVIEW" if not required or any(x != "MET" for x in required) else "READY")
    return dict(title=title, verdict=verdict, requirements=rows)


def read_json(path: Path) -> dict:
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError(f"{path.name}: JSON 객체를 입력하세요.")
    return obj


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("posting", type=Path)
    parser.add_argument("profile", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = evaluate(read_json(args.posting), read_json(args.profile))
    except (OSError, ValueError) as exc:
        print(f"입력 오류: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f'{result["title"]}: {OUTCOME[result["verdict"]]}')
        for row in result["requirements"]:
            kind = "필수" if row["kind"] == "required" else "우대"
            print(f'- [{kind}] {row["label"]}: {STATUS[row["status"]]}')
            print(f'  공고: {row["posting_quote"]}')
            for entry in row["evidence"]:
                print(f'  내 근거 ({STATUS[entry["assessment"]]}): {entry["quote"]}')
    return 0


if __name__ == "__main__":
    sys.exit(main())

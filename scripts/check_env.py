#!/usr/bin/env python3
"""클라우드 환경 점검. 비밀값은 통하는지만 보고 값은 출력하지 않는다.

사용: python3 scripts/check_env.py
Drive·Higgsfield는 MCP 도구로만 닿으므로 여기서는 점검하지 않는다(docs/설계.md 2절).
"""
from __future__ import annotations

import shutil
import sys

import lc_common as lc


def check_openai(rules: dict) -> tuple[bool, str]:
    return lc.openai_ready(rules["image"]["model"])


def main() -> int:
    rules = lc.load_rules()
    rows = []
    ok_all = True

    ok, msg = check_openai(rules)
    rows.append(("OpenAI 키", ok, msg))

    for tool in ("ffmpeg", "ffprobe"):
        ok = shutil.which(tool) is not None
        rows.append((tool, ok, shutil.which(tool) or "없음"))

    font = lc.find_font()
    rows.append(("한글 글꼴", font is not None,
                 font or "없음: apt-get install -y fonts-nanum 또는 LC_FONT 지정"))

    for mod in ("requests", "PIL"):
        try:
            __import__(mod)
            rows.append((f"python {mod}", True, "있음"))
        except ImportError:
            rows.append((f"python {mod}", False, "pip install -r requirements.txt"))

    for name, ok, msg in rows:
        ok_all &= ok
        print(f"{'OK ' if ok else 'NO '} {name}: {msg}")
    print("Drive·Higgsfield: MCP 도구로 점검(스크립트 밖)")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())

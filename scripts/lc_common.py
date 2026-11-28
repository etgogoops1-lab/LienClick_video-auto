"""라인클릭 광고 영상 자동화 공통 함수.

규칙 수치는 config/rules.json 한 곳에서 읽는다. 비밀값(OPENAI_API_KEY)은
있는지만 확인하고 값은 어디에도 출력하지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = ROOT / "config" / "rules.json"

FONT_CANDIDATES = [
    os.environ.get("LC_FONT", ""),
    "/usr/share/fonts/truetype/nanum/NanumSquareB.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]


def load_rules() -> dict:
    with open(RULES_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_json(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str | Path, data: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def die(msg: str, code: int = 1) -> None:
    print(f"[중단] {msg}", file=sys.stderr)
    sys.exit(code)


OPENAI_BASE = os.environ.get("LC_OPENAI_BASE", "https://api.openai.com")
KEY_MISSING_MSG = "환경 설정에 OPENAI_API_KEY를 넣어 주세요"


def openai_headers() -> dict:
    """OpenAI 인증 헤더. 클라우드 환경의 '네트워크 비밀값'에 키를 저장하면 프록시가
    Authorization 헤더를 실제 키로 바꿔 넣으므로, 환경변수가 없을 때는 자리표시 값을 보낸다.
    환경변수 OPENAI_API_KEY가 있으면 그것을 쓴다. 어느 쪽이든 값은 출력하지 않는다."""
    key = os.environ.get("OPENAI_API_KEY", "").strip() or "proxy-injected"
    return {"Authorization": f"Bearer {key}"}


def openai_ready(model: str | None = None) -> tuple[bool, str]:
    """키가 실제로 통하는지 /v1/models로 확인한다(비용 없음)."""
    import requests
    try:
        r = requests.get(f"{OPENAI_BASE}/v1/models", headers=openai_headers(), timeout=30)
    except Exception as e:
        return False, f"OpenAI 연결 실패: {type(e).__name__}"
    if r.status_code in (401, 403):
        return False, KEY_MISSING_MSG + f" (HTTP {r.status_code})"
    if r.status_code != 200:
        return False, f"OpenAI HTTP {r.status_code}"
    ids = {m.get("id") for m in r.json().get("data", [])}
    if model and model not in ids:
        return False, f"키는 통하지만 모델 목록에 {model}이 없습니다(계정 권한 확인 필요)"
    return True, "연결됨" + (f", {model} 사용 가능" if model else "")


def find_font() -> str | None:
    for p in FONT_CANDIDATES:
        if p and Path(p).is_file():
            return p
    return None


def run(cmd: list[str], quiet: bool = True) -> subprocess.CompletedProcess:
    """명령을 실행하고 실패하면 표준오류 끝부분을 보여 주고 멈춘다."""
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        tail = "\n".join(res.stderr.strip().splitlines()[-15:])
        die(f"명령 실패: {' '.join(cmd[:3])} ...\n{tail}")
    if not quiet and res.stdout:
        print(res.stdout)
    return res


def ffprobe(path: str | Path) -> dict:
    res = run([
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ])
    return json.loads(res.stdout)


def media_info(path: str | Path) -> dict:
    info = ffprobe(path)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    out = {"duration": float(info["format"]["duration"]), "has_audio": a is not None}
    if v:
        num, den = v.get("r_frame_rate", "0/1").split("/")
        out.update(width=int(v["width"]), height=int(v["height"]),
                   fps=(float(num) / float(den)) if float(den) else 0.0)
    return out


def need_tool(name: str) -> None:
    if shutil.which(name) is None:
        die(f"{name}이(가) 없습니다. 설치 후 다시 실행하세요.")


# ---- 문구 검사 ----------------------------------------------------------

def banned_hits(text: str, rules: dict | None = None) -> list[str]:
    rules = rules or load_rules()
    low = text.lower()
    return [w for w in rules["banned_words"] if w.lower() in low]


# ---- 장소 재사용 검사 ---------------------------------------------------

# 장소 종류를 뜻하는 흔한 낱말은 겹쳐도 다른 장소로 본다(다른 카페, 다른 공원).
_PLACE_STOP = {"노을", "해질녘", "해", "질", "녘", "앞", "거리", "길", "옆모습", "있는",
               "산책로", "카페", "정원", "광장", "공원", "테라스", "창가", "데크", "전망대",
               "최종", "1차", "폐기", "the", "of"}


def _place_tokens(name: str) -> set[str]:
    toks = re.split(r"[\s·,/()\-]+", name)
    return {t for t in toks if len(t) >= 2 and t not in _PLACE_STOP}


def place_conflicts(place: str, rules: dict | None = None, exclude_code: str | None = None) -> list[str]:
    """이미 쓴 장소와 핵심 낱말(벚꽃, 한강, 호수 등)이 겹치면 겹친 기록을 돌려준다.
    낱말 일부가 겹쳐도 잡는다(석촌호수 ↔ 호수)."""
    rules = rules or load_rules()
    mine = _place_tokens(place)
    hits = []
    for rec in rules["used_places"]:
        if exclude_code and rec.get("code") == exclude_code:
            continue  # 같은 상품의 기록(다시 편집할 때)은 겹침으로 보지 않는다
        for used in rec["places"]:
            common = {a for a in mine for b in _place_tokens(used) if a in b or b in a}
            if common:
                hits.append(f"{rec['date']} {rec['product']}: '{used}' (겹침: {', '.join(sorted(common))})")
    return hits

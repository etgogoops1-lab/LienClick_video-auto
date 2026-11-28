#!/usr/bin/env python3
"""독립 검수(장면 이미지·영상): Claude 자체 검수와 따로 GPT와 Gemini에게 같은 자료를 주고 각각 판정을 받는다.

  python3 scripts/review_ai.py jobs/하의2 --images --approve  # 장면 이미지 후보 전부(images/scene*_v*.png)
  python3 scripts/review_ai.py jobs/하의2 --images --image scene2_v1 --approve

  python3 scripts/review_ai.py jobs/하의2                     # 클립 4개, 비용 추정만(호출 없음)
  python3 scripts/review_ai.py jobs/하의2 --approve           # 클립 4개 검수 실행
  python3 scripts/review_ai.py jobs/하의2 --final --approve   # 32초 최종 영상 검수
  python3 scripts/review_ai.py jobs/하의2 --clip scene2 --only gemini --approve
  python3 scripts/review_ai.py jobs/하의2 --merge             # 결과만 다시 합쳐 표 만들기
  python3 scripts/review_ai.py jobs/하의2 --dry-run           # 보낼 내용만 저장(시험용, 호출 없음)

역할: GPT·Gemini는 세 가지를 본다. ① 생성 오류(얼굴·손 깨짐, 옷·몸 뚫림, 단추 수 바뀜,
배경 녹음, 튐·멈춤 등) ② 얼굴이 모델 참고 사진과 같은 사람인지 ③ 옷이 상품 사진과 같은지.
장소·동작·자막이 계획과 맞는지는 Claude가 자체 검수에서 본다. 그래서 장면 계획 내용과
Claude의 판정은 보내지 않는다(독립 검수). 참고 사진 파일 이름만 plan.json에서 읽는다.

- 참고 사진: 모델 사진(plan의 model_refs, 최대 2장), 상품 사진(product_refs, 최대 3장)
- GPT: frames.py가 만든 1초 간격 프레임(긴 변 1280으로 줄임). 동영상을 직접 받지 않는다.
- Gemini: 클립을 긴 변 1280으로 다시 인코딩해 영상 그대로 보낸다(초당 fps 장은 rules.json).

이미지 검수 결과: images/AI검수/, images/독립검수표.md (Claude 판정은 images/검수표.md에서 읽는다).
영상 검수 결과: frames/AI검수/<대상>_<검수자>.json, frames/AI검수/log.json(사용량·비용),
      frames/독립검수표.md(Claude·GPT·Gemini 판정을 나란히, 다시 볼 시각 표시).
키: OpenAI는 OPENAI_API_KEY 또는 네트워크 비밀값(Authorization). Gemini는 GEMINI_API_KEY 또는
    네트워크 비밀값(x-goog-api-key 헤더). 값은 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from PIL import Image

import lc_common as lc

GEMINI_BASE = os.environ.get("LC_GEMINI_BASE", "https://generativelanguage.googleapis.com")
GEMINI_KEY_MSG = ("Gemini 키가 통하지 않습니다. 환경 설정 → 네트워크 비밀값에서 "
                  "generativelanguage.googleapis.com 키의 헤더를 x-goog-api-key(접두어 없음)로 해 주세요")

GEMINI_BILLING_MSG = ("Gemini 키가 무료 등급이라 pro 모델 한도가 0입니다. Google AI Studio에서 이 키의 프로젝트에 "
                      "결제를 연결해 주세요(무료 등급은 보낸 사진·영상을 Google이 제품 개선에 쓸 수 있어 쓰지 않습니다)")

CATEGORIES = ["얼굴 불일치", "상품 불일치", "얼굴 깨짐", "손·손가락", "몸·옷 뚫림", "옷 모양 변함", "배경 깨짐", "물체 생김·사라짐",
              "튐·끊김·멈춤", "화질·번짐", "이상한 글자", "기타"]
VERDICTS = ["오류 없음", "오류 있음", "확인필요"]
SEVERITIES = ["심각", "보통", "경미"]
CLAUDE_VERDICTS = ["통과", "재생성", "확인필요"]  # frames/검수표.md에 Claude가 쓰는 값

# OpenAI strict json_schema 형식. Gemini용은 to_gemini_schema()로 바꾼다.
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "face_match", "garment_match", "issues", "summary"],
    "properties": {
        "verdict": {"type": "string", "enum": VERDICTS},
        "face_match": {"type": "integer", "description": "얼굴이 모델 참고 사진과 같은 사람인 정도 1~5 (얼굴이 안 보이면 0)"},
        "garment_match": {"type": "integer", "description": "옷이 상품 사진과 같은 정도(색·형태·주름·단추·주머니·기장) 1~5"},
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["time_s", "category", "severity", "description"],
                "properties": {
                    "time_s": {"type": "number", "description": "문제가 보이는 시각(초)"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "severity": {"type": "string", "enum": SEVERITIES},
                    "description": {"type": "string", "description": "어디가 어떻게 잘못됐는지 한국어 한두 문장"},
                },
            },
        },
        "summary": {"type": "string", "description": "한국어 한두 문장 총평"},
    },
}


def to_gemini_schema(s: dict) -> dict:
    """OpenAPI 부분집합(Gemini responseSchema)으로 바꾼다."""
    out: dict = {"type": s["type"].upper()}
    if "enum" in s:
        out["enum"] = s["enum"]
    if "description" in s:
        out["description"] = s["description"]
    if s["type"] == "object":
        out["properties"] = {k: to_gemini_schema(v) for k, v in s["properties"].items()}
        out["required"] = s["required"]
        out["propertyOrdering"] = list(s["properties"])
    if s["type"] == "array":
        out["items"] = to_gemini_schema(s["items"])
    return out


# ---- 자료 모으기 ---------------------------------------------------------

def jpeg_b64(path: Path, max_side: int) -> str:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode()


def references(job: Path, plan: dict, target: str) -> list[tuple[str, Path]]:
    """(설명, 경로). 클립은 그 장면의 참고 사진, 최종 영상은 전 장면의 참고 사진. 없는 파일은 빼고 알린다."""
    m = re.match(r"scene(\d+)", target)
    no = int(m.group(1)) if m else None
    scenes = [s for s in plan.get("scenes", []) if no is None or s.get("no") == no]
    def uniq(key: str) -> list[str]:
        out: list[str] = []
        for s in scenes:
            out += [n for n in s.get(key, []) if n not in out]
        return out
    refs = [(f"모델 참고 사진({n}) — 영상 속 인물은 이 사람이어야 한다", job / "refs" / "model" / n) for n in uniq("model_refs")[:2]]
    refs += [(f"상품 사진({n}) — 영상 속 옷(상품)은 이것과 같아야 한다", job / "refs" / "product" / n) for n in uniq("product_refs")[:3]]
    ok = [(d, p) for d, p in refs if p.is_file()]
    for d, p in refs:
        if not p.is_file():
            print(f"  참고 사진 없음(빼고 진행): {p}")
    return ok


def error_prompt(target: str, duration: float, n_frames: int, mode: str, has_model: bool = True, has_product: bool = True) -> str:
    if mode == "image":
        return image_prompt(has_model, has_product)
    what = "8초 클립" if target != "final" else f"{duration:.0f}초 최종 영상(8초 장면 4개를 이은 것, 자막·로고 있음)"
    shown = (f"아래는 이 영상을 1초 간격으로 뽑은 프레임 {n_frames}장이다(0초부터 순서대로)." if mode == "frames"
             else "영상 파일을 처음부터 끝까지 본다.")
    checks = [
        "얼굴이 일그러지거나, 녹거나, 프레임 사이에 다른 사람처럼 바뀌는 것",
        "손가락 수가 틀리거나 손 모양이 뭉개지는 것, 손이 갑자기 사라지거나 생기는 것",
        "손·팔·가방이 옷이나 몸을 뚫고 지나가는 것, 손이 주머니 속으로 녹아 들어가는 것",
        "옷 모양이 프레임 사이에 바뀌는 것(단추 수, 주름, 주머니, 기장, 색이 달라짐)",
        "배경이 녹거나 휘는 것, 사람·물체가 갑자기 생기거나 사라지는 것, 구름·배경이 부자연스럽게 빨리 움직이는 것",
        "움직임이 튀거나, 거꾸로 가거나, 멈추거나, 끊기는 것, 검은 화면",
        "심한 번짐·깨짐, 뜻 없는 글자·로고·워터마크" + (", 자막 글자가 깨지거나 잘린 것" if target == "final" else ""),
    ]
    return "\n".join([
        f"너는 AI가 만든 9:16 세로 패션 광고 {what}의 검수자다. 먼저 [참고] 사진이 나오고 그다음 검수할 영상이 나온다. {shown}",
        "할 일은 세 가지다. ① 생성 오류 찾기 ② 얼굴이 모델 참고 사진과 같은 사람인지 ③ 옷(상품)이 상품 사진과 같은지.",
        "연출·장소·동작 선택·자막 내용의 좋고 나쁨은 판단하지 않는다. 상품이 아닌 다른 옷(상의 코디 등)은 상품 사진과 달라도 된다.",
        "다른 검수자의 의견은 없다. 네가 본 것만으로 판단한다.",
        "",
        "대조:",
        "- 얼굴: 참고 사진과 다른 사람으로 보이면 '얼굴 불일치'(얼굴이 보이는 프레임만 판단, 클로즈업으로 얼굴이 없으면 face_match 0).",
        "- 상품: 상품의 색·형태·주름·단추 수·주머니·허리·기장이 상품 사진과 다르면 '상품 불일치'.",
        *([] if has_model else ["- 이번에는 모델 참고 사진이 없다. 얼굴 대조는 하지 말고 face_match는 0."]),
        *([] if has_product else ["- 이번에는 상품 사진이 없다. 상품 대조는 하지 말고 garment_match는 0."]),
        "",
        "찾을 생성 오류:",
        *[f"- {c}" for c in checks],
        "",
        "심각: 광고에 그대로 쓰면 보는 사람이 알아챌 오류. 보통: 자세히 보면 보이는 오류. 경미: 거의 안 보이는 것.",
        "판정: 심각이나 보통 문제(불일치 포함)가 있으면 '오류 있음', 확실하지 않으면 '확인필요', 없으면 '오류 없음'과 빈 issues.",
        "없는 오류를 만들어 내지 말고, 본 것만 시각(초)과 함께 한국어로 적는다.",
    ])


def image_prompt(has_model: bool, has_product: bool) -> str:
    """장면 이미지(영상의 시작 장면이 될 정지 이미지) 검수용."""
    checks = [
        "얼굴이 일그러지거나 비대칭이 심하거나 눈·이가 이상한 것",
        "손가락 수가 틀리거나 손 모양이 뭉개진 것, 손이 주머니에 들어가 있거나 옷·몸을 뚫은 것",
        "옷이 몸과 어색하게 붙거나 찢어지거나 녹은 것, 단추·주름·솔기가 뒤엉킨 것",
        "팔·다리·몸 비율이 어색한 것, 사람·물체가 녹거나 겹친 것, 배경이 휘거나 깨진 것",
        "뜻 없는 글자·로고·워터마크, 심한 번짐",
    ]
    return "\n".join([
        "너는 AI가 만든 9:16 세로 패션 광고 장면 이미지의 검수자다. 이 이미지는 영상의 시작 장면으로 쓰인다.",
        "먼저 [참고] 사진이 나오고 그다음 검수할 이미지 한 장이 나온다.",
        "할 일은 세 가지다. ① 생성 오류 찾기 ② 얼굴이 모델 참고 사진과 같은 사람인지 ③ 옷(상품)이 상품 사진과 같은지.",
        "연출·장소·구도의 좋고 나쁨은 판단하지 않는다. 상품이 아닌 다른 옷(코디)은 상품 사진과 달라도 된다.",
        "다른 검수자의 의견은 없다. 네가 본 것만으로 판단한다.",
        "",
        "대조:",
        "- 얼굴: 참고 사진과 다른 사람으로 보이면 '얼굴 불일치'(얼굴이 화면 밖이면 face_match 0).",
        "- 상품: 상품의 색·원단 질감·칼라·여밈(단추 수)·소매·커프스·기장·솔기 선이 상품 사진과 다르면 '상품 불일치'.",
        *([] if has_model else ["- 이번에는 모델 참고 사진이 없다. 얼굴 대조는 하지 말고 face_match는 0."]),
        *([] if has_product else ["- 이번에는 상품 사진이 없다. 상품 대조는 하지 말고 garment_match는 0."]),
        "",
        "찾을 생성 오류:",
        *[f"- {c}" for c in checks],
        "",
        "심각: 광고에 그대로 쓰면 보는 사람이 알아챌 오류. 보통: 자세히 보면 보이는 오류. 경미: 거의 안 보이는 것.",
        "판정: 심각이나 보통 문제(불일치 포함)가 있으면 '오류 있음', 확실하지 않으면 '확인필요', 없으면 '오류 없음'과 빈 issues.",
        "time_s는 모두 0으로 적는다. 없는 오류를 만들어 내지 말고, 본 것만 위치(예: 왼손, 칼라 오른쪽)와 함께 한국어로 적는다.",
    ])


def frame_list(job: Path, target: str, clip: Path, every: float) -> list[Path]:
    """GPT용 프레임. 클립은 frames.py 결과를 쓰고, 최종 영상은 여기서 뽑는다."""
    d = job / "frames" / target
    have = sorted(d.glob("t*.jpg")) if d.is_dir() else []
    if have and target != "final":
        return have
    for old in have:  # 최종 영상은 다시 편집될 수 있으니 매번 새로 뽑는다
        old.unlink()
    d.mkdir(parents=True, exist_ok=True)
    dur = lc.media_info(clip)["duration"]
    t, out = 0.0, []
    while t <= dur + 1e-6:
        p = d / f"t{int(round(t)):02d}.jpg"
        lc.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{min(t, dur - 0.05):.3f}", "-i", str(clip),
                "-frames:v", "1", "-q:v", "3", str(p)])
        out.append(p)
        t += every
    return out


def review_video(clip: Path, max_side: int) -> Path:
    """Gemini용 작은 영상(긴 변 max_side, 무음 유지)."""
    out = Path(tempfile.gettempdir()) / f"lc_review_{os.getpid()}_{clip.stem}.mp4"
    lc.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-vf",
            f"scale='if(gt(iw,ih),{max_side},-2)':'if(gt(iw,ih),-2,{max_side})'",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-c:a", "aac", "-b:a", "64k", str(out)])
    return out


# ---- 호출 ---------------------------------------------------------------

def post_json(url: str, headers: dict, body: dict, timeout: int = 600) -> tuple[int, dict]:
    import requests
    last = None
    for attempt in range(3):
        try:
            r = requests.post(url, headers={**headers, "Content-Type": "application/json"},
                              data=json.dumps(body), timeout=timeout)
        except Exception as e:  # 연결 문제만 다시 시도
            last = f"연결 실패: {type(e).__name__}"
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code in (429, 500, 502, 503) and attempt < 2:
            time.sleep(10 * (attempt + 1))
            continue
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {"error": r.text[:500]}
    return 0, {"error": last}


def gpt_body(rules: dict, prompt: str, refs: list[tuple[str, Path]], frames: list[Path]) -> dict:
    cfg = rules["review"]["gpt"]
    content: list[dict] = [{"type": "input_text", "text": prompt}]
    for desc, p in refs:
        content.append({"type": "input_text", "text": f"[참고] {desc}"})
        content.append({"type": "input_image", "image_url": "data:image/jpeg;base64," + jpeg_b64(p, cfg["ref_max_side"]),
                        "detail": "high"})
    for p in frames:
        label = f"[프레임] {p.stem.lstrip('t')}초" if re.fullmatch(r"t\d+", p.stem) else "[검수할 이미지]"
        content.append({"type": "input_text", "text": label})
        content.append({"type": "input_image", "image_url": "data:image/jpeg;base64," + jpeg_b64(p, cfg["frame_max_side"]),
                        "detail": "high"})
    return {"model": cfg["model"], "input": [{"role": "user", "content": content}],
            "text": {"format": {"type": "json_schema", "name": "video_review", "schema": REVIEW_SCHEMA, "strict": True}}}


def call_gpt(body: dict) -> tuple[dict | None, dict | None, str]:
    code, resp = post_json(lc.OPENAI_BASE + "/v1/responses", lc.openai_headers(), body)
    if code != 200:
        msg = (resp.get("error") or {}).get("message") if isinstance(resp.get("error"), dict) else resp.get("error")
        if code in (401, 403):
            return None, None, lc.KEY_MISSING_MSG + f" (HTTP {code})"
        return None, None, f"HTTP {code}: {str(msg)[:300]}"
    text = "".join(c.get("text", "") for o in resp.get("output", []) if o.get("type") == "message"
                   for c in o.get("content", []) if c.get("type") == "output_text")
    try:
        return json.loads(text), resp.get("usage"), "ok"
    except ValueError:
        return None, resp.get("usage"), "응답이 JSON이 아님"


def gemini_headers() -> dict:
    key = os.environ.get("GEMINI_API_KEY", "").strip() or "proxy-injected"
    return {"x-goog-api-key": key}


def gemini_model(rules: dict) -> tuple[str | None, str]:
    """rules의 모델 이름을 쓰고, 'auto'면 목록에서 가장 새 pro 모델을 고른다."""
    want = rules["review"]["gemini"]["model"]
    import requests
    try:
        r = requests.get(f"{GEMINI_BASE}/v1beta/models?pageSize=200", headers=gemini_headers(), timeout=30)
    except Exception as e:
        return None, f"Gemini 연결 실패: {type(e).__name__}"
    if r.status_code in (400, 401, 403):
        return None, GEMINI_KEY_MSG + f" (HTTP {r.status_code})"
    if r.status_code != 200:
        return None, f"Gemini HTTP {r.status_code}"
    models = [m for m in r.json().get("models", []) if "generateContent" in m.get("supportedGenerationMethods", [])]
    names = [m["name"].split("/", 1)[1] for m in models]
    if want != "auto":
        return (want, "ok") if want in names else (None, f"Gemini 모델 목록에 {want}이 없습니다")

    def ver(n: str) -> tuple:
        m = re.match(r"gemini-(\d+)(?:\.(\d+))?-pro", n)
        return (int(m.group(1)), int(m.group(2) or 0), "preview" not in n, -len(n)) if m else (-1,)
    pros = sorted((n for n in names if re.match(r"gemini-\d+(\.\d+)?-pro", n) and "tts" not in n
                   and "image" not in n), key=ver, reverse=True)
    global GEMINI_FALLBACK
    GEMINI_FALLBACK = newest_flash(names)
    return (pros[0], "ok") if pros else (None, "Gemini pro 모델을 찾지 못했습니다")


GEMINI_FALLBACK: str | None = None


def newest_flash(names: list[str]) -> str | None:
    """pro가 혼잡(503)할 때 쓸 가장 새 flash 모델(lite·tts·image 제외)."""
    def v(n: str) -> tuple:
        m = re.fullmatch(r"gemini-(\d+)(?:\.(\d+))?-flash(-preview)?", n)
        return (int(m.group(1)), int(m.group(2) or 0), m.group(3) is None) if m else (-1,)
    fl = sorted((n for n in names if v(n)[0] >= 0), key=v, reverse=True)
    return fl[0] if fl else None


def gemini_body(rules: dict, prompt: str, refs: list[tuple[str, Path]], video: Path) -> dict:
    cfg = rules["review"]["gemini"]
    parts: list[dict] = [{"text": prompt}]
    for desc, p in refs:
        parts.append({"text": f"[참고] {desc}"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": jpeg_b64(p, cfg["ref_max_side"])}})
    if video.suffix.lower() == ".mp4":
        parts.append({"text": "[검수할 영상]"})
        parts.append({"inline_data": {"mime_type": "video/mp4", "data": base64.b64encode(video.read_bytes()).decode()},
                      "video_metadata": {"fps": cfg["video_fps"]}})
    else:
        parts.append({"text": "[검수할 이미지]"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": jpeg_b64(video, cfg.get("image_max_side", 2048))}})
    return {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json",
                                 "mediaResolution": cfg.get("media_resolution", "MEDIA_RESOLUTION_HIGH"),
                                 "responseSchema": to_gemini_schema(REVIEW_SCHEMA)}}


def call_gemini(model: str, body: dict) -> tuple[dict | None, dict | None, str]:
    url = f"{GEMINI_BASE}/v1beta/models/{model}:generateContent"
    code, resp = post_json(url, gemini_headers(), body)
    if code == 503 and GEMINI_FALLBACK and GEMINI_FALLBACK != model:
        # pro가 계속 혼잡하면 가장 새 flash로 한 번 더 한다(결과의 model에 실제 쓴 모델을 남긴다)
        print(f"  Gemini {model} 혼잡(503) → {GEMINI_FALLBACK}로 다시")
        rv, usage, status = call_gemini(GEMINI_FALLBACK, body)
        return rv, usage, (f"ok(대체 {GEMINI_FALLBACK})" if status == "ok" else status)
    err = json.dumps(resp, ensure_ascii=False) if code == 400 else ""
    if "video_metadata" in err or "mediaResolution" in err or "media_resolution" in err:
        for part in body["contents"][0]["parts"]:  # fps·해상도 지정을 못 받는 모델이면 빼고 다시
            part.pop("video_metadata", None)
        body["generationConfig"].pop("mediaResolution", None)
        code, resp = post_json(url, gemini_headers(), body)
    if code != 200:
        msg = (resp.get("error") or {}).get("message") if isinstance(resp.get("error"), dict) else resp.get("error")
        if code in (401, 403):
            return None, None, GEMINI_KEY_MSG + f" (HTTP {code})"
        if code == 429 and "free_tier" in str(msg):
            return None, None, GEMINI_BILLING_MSG
        return None, None, f"HTTP {code}: {str(msg)[:300]}"
    try:
        text = "".join(p.get("text", "") for p in resp["candidates"][0]["content"]["parts"])
        return json.loads(text), resp.get("usageMetadata"), "ok"
    except (KeyError, IndexError, ValueError):
        return None, resp.get("usageMetadata"), "응답이 JSON이 아님(차단 또는 빈 응답)"


# ---- 비용·기록 -----------------------------------------------------------

def gpt_cost(rules: dict, usage: dict | None) -> float | None:
    if not usage:
        return None
    pr = rules["review"]["gpt"]["price_usd_per_1m_tokens"]
    return round(usage.get("input_tokens", 0) / 1e6 * pr["input"] + usage.get("output_tokens", 0) / 1e6 * pr["output"], 4)


def append_log(rdir: Path, entry: dict) -> None:
    p = rdir / "log.json"
    log = lc.load_json(p) if p.is_file() else {"entries": []}
    log["entries"].append(entry)
    log["gpt_usd_total"] = round(sum(e.get("usd") or 0 for e in log["entries"] if e["reviewer"] == "gpt"), 4)
    lc.save_json(p, log)


# ---- 합치기 -------------------------------------------------------------

def claude_verdicts(job: Path, kind: str = "frames") -> dict[str, str]:
    """<kind>/검수표.md의 마지막 칸(판정)을 읽는다. Claude가 직접 채운 값."""
    p = job / kind / "검수표.md"
    out: dict[str, str] = {}
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and re.fullmatch(r"(scene\d+(_end)?(_v\d+)?|final)\.(mp4|png)", cells[0]) and len(cells) >= 2:
            out[cells[0].rsplit(".", 1)[0]] = cells[-1] or "(미기입)"
    return out


def merge(job: Path, kind: str = "frames") -> Path:
    rdir = job / kind / "AI검수"
    targets = sorted({p.stem.rsplit("_", 1)[0] for p in rdir.glob("*_*.json")
                      if p.stem != "log" and not p.stem.endswith("_payload")},
                     key=lambda t: (t == "final", t))
    claude = claude_verdicts(job, kind)
    title = "장면 이미지" if kind == "images" else "영상"
    lines = [f"# {title} 독립 검수표 (Claude · GPT · Gemini)", "",
             f"만든 시각: {datetime.now().strftime('%Y-%m-%d %H:%M')}. 세 검수는 서로의 판정을 보지 않고 따로 했다.", "",
             "| 대상 | Claude | GPT | Gemini | 다시 볼 시각 | 결론 |", "|---|---|---|---|---|---|"]
    detail = []
    for t in targets:
        res = {}
        for who in ("gpt", "gemini"):
            p = rdir / f"{t}_{who}.json"
            res[who] = lc.load_json(p) if p.is_file() else None
        cells, flagged, votes = [], [], []
        for who in ("gpt", "gemini"):
            r = res[who]
            if not r or not str(r.get("status", "")).startswith("ok"):
                cells.append("실패: " + (r or {}).get("status", "결과 없음")[:40] if r else "안 함")
                continue
            rv = r["review"]
            votes.append(rv["verdict"])
            n = sum(i["severity"] != "경미" for i in rv["issues"])
            cells.append(rv["verdict"] + (f" ({n}건)" if n else "") + f" · 얼굴 {rv['face_match']}·상품 {rv['garment_match']}")
            for i in rv["issues"]:
                if i["severity"] != "경미":
                    flagged.append((i["time_s"], who, i))
        cv = claude.get(t, "(미기입)")
        if "오류 있음" in votes or cv == "재생성" or flagged:
            concl = "Claude가 표시 시각 원본 프레임 재확인 → 오류가 맞으면 재생성 후보(비용 승인 후)"
        elif "확인필요" in votes or cv not in CLAUDE_VERDICTS or len(votes) < 2:
            concl = "Claude 재확인 필요"
        else:
            concl = "통과(Claude 통과, AI 둘 다 오류 없음)"
        times = sorted({round(ts) for ts, _, _ in flagged})
        lines.append(f"| {t} | {cv} | {cells[0]} | {cells[1]} | {', '.join(f'{x}초' for x in times) or '-'} | {concl} |")
        for who in ("gpt", "gemini"):
            r = res[who]
            if r and str(r.get("status", "")).startswith("ok"):
                rv = r["review"]
                used = r["status"][3:-1] if r["status"].startswith("ok(") else r.get("model")
                detail.append(f"\n### {t} · {who.upper()} ({used}) — {rv['verdict']}\n{rv['summary']}")
                for i in sorted(rv["issues"], key=lambda x: x["time_s"]):
                    detail.append(f"- {i['time_s']:.1f}초 [{i['severity']}·{i['category']}] {i['description']}")
        # 두 검수자가 비슷한 시각(±1초)에 같은 종류를 지적하면 따로 표시
        g = [x for x in flagged if x[1] == "gpt"]
        m = [x for x in flagged if x[1] == "gemini"]
        both = sorted({f"{round(a[0])}초 {a[2]['category']}" for a in g for b in m
                       if abs(a[0] - b[0]) <= 1.0 and a[2]["category"] == b[2]["category"]})
        if both:
            detail.append(f"- **GPT·Gemini가 함께 지적:** {', '.join(both)}")
    lines += ["", "역할: Claude는 계획·규칙까지 전부, GPT·Gemini는 생성 오류와 얼굴·상품 대조만 본다. 점수는 1~5(얼굴이 안 보이면 0).",
              "판정 규칙: GPT·Gemini 중 하나라도 보통 이상 오류를 내거나 Claude가 '재생성'이면 Claude가 그 시각 원본 프레임을 확대해 다시 본다.",
              "오류가 맞으면 재생성 후보로 대표님께 비용과 함께 보고하고, 확인되지 않으면 '이견'으로 보고에 남긴다. AI 판정만으로 자동 재생성하지 않는다.",
              "", "## 검수자별 내용", *detail]
    out = job / kind / "독립검수표.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


# ---- 실행 ---------------------------------------------------------------

def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("job_dir")
    p.add_argument("--clip", action="append", help="scene2처럼 특정 클립만(여러 번 가능)")
    p.add_argument("--final", nargs="?", const="", help="최종 영상 검수(경로를 안 주면 out/*_32초.mp4)")
    p.add_argument("--only", choices=["gpt", "gemini"], help="한쪽만")
    p.add_argument("--approve", action="store_true", help="호출 실행(비용 발생). 없으면 추정만")
    p.add_argument("--dry-run", action="store_true", help="보낼 내용 요약만 저장(호출 없음)")
    p.add_argument("--merge", action="store_true", help="이미 받은 결과만 합쳐 표를 만든다")
    p.add_argument("--images", action="store_true", help="영상 대신 장면 이미지(images/scene*_v*.png)를 검수")
    p.add_argument("--image", action="append", help="scene2_v1처럼 특정 이미지만(--images와 함께)")
    a = p.parse_args()
    rules = lc.load_rules()
    cfg = rules["review"]
    job = Path(a.job_dir)
    kind = "images" if a.images else "frames"
    rdir = job / kind / "AI검수"
    rdir.mkdir(parents=True, exist_ok=True)
    if a.merge:
        print(f"독립검수표: {merge(job, kind)}")
        return 0
    plan = lc.load_json(job / "plan.json")
    targets: list[tuple[str, Path]] = []
    if a.images:
        names = a.image or sorted(x.stem for x in (job / "images").glob("scene*_v*.png"))
        for n in names:
            f = job / "images" / f"{n}.png"
            if not f.is_file():
                lc.die(f"이미지가 없습니다: {f}")
            targets.append((n, f))
    elif a.final is not None:
        f = Path(a.final) if a.final else next(iter(sorted((job / "out").glob("*_32초.mp4"))), None)
        if not f or not f.is_file():
            lc.die("최종 영상이 없습니다(out/*_32초.mp4)")
        targets.append(("final", f))
    else:
        names = a.clip or [c.stem for c in sorted((job / "clips").glob("scene*.mp4"))]
        for n in names:
            c = job / "clips" / f"{n}.mp4"
            if not c.is_file():
                lc.die(f"클립이 없습니다: {c}")
            targets.append((n, c))
    if not targets:
        lc.die("검수할 클립이 없습니다(clips/scene1.mp4 ...)")
    who_list = [a.only] if a.only else ["gpt", "gemini"]

    n_final = sum(t == "final" for t, _ in targets)
    n_clip = 0 if a.images else len(targets) - n_final
    n_img = len(targets) if a.images else 0
    est = {w: cfg[w]["estimate_usd_per_clip"] * n_clip + cfg[w]["estimate_usd_per_final"] * n_final
           + cfg[w].get("estimate_usd_per_image", 0.05) * n_img for w in ("gpt", "gemini")}
    print(f"대상 {len(targets)}개({', '.join(t for t, _ in targets)}) · 검수자 {', '.join(who_list)}")
    for w in who_list:
        print(f"  {w}: 예상 약 ${est[w]:.2f} (추정, 실제는 frames/AI검수/log.json)")
    if not (a.approve or a.dry_run):
        print("추정만 보여 줬습니다. 생성 비용 승인에 묶어 승인받은 뒤 --approve 를 붙여 실행하세요.")
        return 0

    gem_model = None
    if "gemini" in who_list and not a.dry_run:
        gem_model, msg = gemini_model(rules)
        if not gem_model:
            print(f"[Gemini 건너뜀] {msg}")
            for t, _ in targets:
                lc.save_json(rdir / f"{t}_gemini.json", {"status": msg, "target": t})
            who_list = [w for w in who_list if w != "gemini"]
    if "gpt" in who_list and not a.dry_run:
        ok, msg = lc.openai_ready(cfg["gpt"]["model"])
        if not ok:
            print(f"[GPT 건너뜀] {msg}")
            for t, _ in targets:
                lc.save_json(rdir / f"{t}_gpt.json", {"status": msg, "target": t})
            who_list = [w for w in who_list if w != "gpt"]

    for t, clip in targets:
        dur = 0.0 if a.images else lc.media_info(clip)["duration"]
        refs = references(job, plan, t)
        has = (any(d.startswith("모델") for d, _ in refs), any(d.startswith("상품") for d, _ in refs))
        for who in who_list:
            if who == "gpt":
                frames = [clip] if a.images else frame_list(job, t, clip, 1.0)
                prompt = error_prompt(t, dur, len(frames), "image" if a.images else "frames", *has)
                body = gpt_body(rules, prompt, refs, frames)
                model = cfg["gpt"]["model"]
            else:
                video = clip if a.images else review_video(clip, cfg["gemini"]["video_max_side"])
                prompt = error_prompt(t, dur, 0, "image" if a.images else "video", *has)
                body = gemini_body(rules, prompt, refs, video)
                model = gem_model or cfg["gemini"]["model"]
            if a.dry_run:
                n_img = (sum(c["type"] == "input_image" for c in body["input"][0]["content"]) if who == "gpt"
                         else sum("inline_data" in part for part in body["contents"][0]["parts"]))
                lc.save_json(rdir / f"{t}_{who}_payload.json",
                             {"model": model, "prompt": prompt, "refs": [d for d, _ in refs], "media_parts": n_img,
                              "bytes": len(json.dumps(body))})
                print(f"{t} · {who}: 보낼 내용 저장(참고 {len(refs)}장, 매체 {n_img}개)")
                continue
            t0 = time.time()
            review, usage, status = call_gpt(body) if who == "gpt" else call_gemini(model, body)
            if who == "gemini" and not a.images:
                video.unlink(missing_ok=True)
            usd = gpt_cost(rules, usage) if who == "gpt" else None
            lc.save_json(rdir / f"{t}_{who}.json", {"status": status, "target": t, "model": model,
                                                     "review": review, "usage": usage})
            append_log(rdir, {"time": datetime.now().isoformat(timespec="seconds"), "target": t, "reviewer": who,
                              "model": model, "status": status, "usage": usage, "usd": usd,
                              "seconds": round(time.time() - t0, 1)})
            v = review["verdict"] if review else "-"
            print(f"{t} · {who}: {status} · 판정 {v}" + (f" · ${usd}" if usd is not None else ""))
    if not a.dry_run:
        print(f"독립검수표: {merge(job, kind)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env bash
# 돈이 드는 호출 없이 전체 흐름을 가짜 자료로 시험한다.
# 사용: bash tests/selftest.sh [작업폴더]   (기본: 임시 폴더, 끝나면 남겨 둔다)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
S="$ROOT/scripts"
J="${1:-$(mktemp -d)/selftest_job}"
echo "작업 폴더: $J"
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; exit 1; }

python3 "$S/plan.py" init "$J" --code TEST001 --name "시험 와이드 슬랙스" --hair 중단발 >/dev/null

# 가짜 참고 사진(모델 468장 파일명 규칙) · 상품 사진
for d in 000 030 180; do
  ffmpeg -v error -y -f lavfi -i color=c=beige:s=576x1024 -frames:v 1 "$J/refs/model/슬랙스_크림_중단발_${d}도.png"
done
for v in 정면 뒷면 원단; do
  ffmpeg -v error -y -f lavfi -i color=c=navy:s=800x1000 -frames:v 1 "$J/refs/product/${v}.png"
done

# 1) 규칙 위반을 잡는지: 이전 영상 장소(한강 강변) + 같은 코디 + 금지 표현
python3 - "$J/plan.json" <<'PY'
import json, sys
p = sys.argv[1]; d = json.load(open(p, encoding="utf-8"))
d["product"]["description_en"] = "navy wide-leg pleated slacks with an elastic back waistband"
d["product"]["selling_point"] = "핏"
for s in d["scenes"]:
    s.update(place="한강 강변", place_en="Han river", outfit="같은 코디", outfit_en="white knit",
             shot_en="Full-body shot.", model_refs=["슬랙스_크림_중단발_000도.png"],
             product_refs=["정면.png"], action="걷기", motion_en="She walks.",
             background_motion_en="leaves sway", caption="배 군살 1위 커버")
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
if python3 "$S/plan.py" check "$J/plan.json" > "$J/check_bad.txt"; then fail "위반 계획이 통과됨"; fi
grep -q "이전 영상과 겹칩니다" "$J/check_bad.txt" && grep -q "장소가 달라야" "$J/check_bad.txt" \
  && grep -q "코디가 달라야" "$J/check_bad.txt" && grep -q "금지 표현" "$J/check_bad.txt" \
  && pass "plan check가 장소 재사용·같은 장소·같은 코디·금지 표현을 막음" || fail "위반 검출 누락"

# 2) 올바른 계획은 통과
python3 - "$J/plan.json" <<'PY'
import json, sys
p = sys.argv[1]; d = json.load(open(p, encoding="utf-8"))
rows = [("올림픽공원 장미 정원", "Olympic Park rose garden path", "흰 니트", "an ivory knit top", "walks toward the camera", "걸어오기", "rose leaves sway softly", "몸선을 누르지 않는 와이드 핏"),
        ("서촌 통인시장 입구", "the entrance street of Tongin market in Seochon", "하늘색 셔츠", "a pale blue shirt", "walks past in profile, then looks back over her shoulder", "뒤돌아보기", "water ripples gently", "걸을 때 더 고급스러운 실루엣"),
        ("정원 카페 테라스", "garden cafe terrace", "베이지 카디건", "a beige cardigan", "stands still and shifts her weight slightly", "서 있기", "plant shadows flicker softly", "주름이 만드는 깔끔한 라인"),
        ("남산 둘레길 전망대", "Namsan trail lookout at sunset", "네이비 재킷", "a navy jacket", "turns toward the camera and smiles", "미소", "tree branches sway gently", "봄 나들이 코디 완성")]
for s, r in zip(d["scenes"], rows):
    s.update(place=r[0], place_en=r[1], outfit=r[2], outfit_en=r[3], motion_en=f"She {r[4]}.",
             action=r[5], background_motion_en=r[6], caption=r[7], accessories_en="small gold hoop earrings", background_people=3,
             model_refs=["슬랙스_크림_중단발_000도.png", "슬랙스_크림_중단발_030도.png"],
             product_refs=["정면.png", "원단.png"] if s["role"] == "디테일" else ["정면.png", "뒷면.png"])
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
python3 "$S/plan.py" check "$J/plan.json" >/dev/null && pass "올바른 계획 통과, 프롬프트 생성" || fail "올바른 계획이 막힘"
python3 - "$J/plan.json" <<'PY' || exit 1
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))["built"]
v = d["scene3"]["video_prompt"]; i = d["scene3"]["image_prompt"]
assert "never go into any pocket" in v and "never cross over the front" in v and "extremely slowly" in v
assert "outside the frame" in i
assert "at most 3" in i and "not a composite" in i and "gold hoop earrings" in i, "배경 인원·조명 맞추기·액세서리"
assert "nobody new walks into the frame" in v and "accessories stay exactly the same" in v
print("PASS 영상 프롬프트에 손·주머니·클로즈업·구름 규칙 포함, 이미지에 배경 인원 상한·조명 맞추기·액세서리 포함")
PY

# 3) 이미지 생성: 승인 없으면 호출하지 않음
OUT=$(env -u OPENAI_API_KEY LC_OPENAI_OFFLINE=1 python3 "$S/gen_images.py" "$J/plan.json")
echo "$OUT" | grep -q "합계 8장" && echo "$OUT" | grep -q -- "--approve" && pass "gen_images 기본은 계획만(8장, 호출 없음)" || fail "gen_images 계획 출력"
if env -u OPENAI_API_KEY LC_OPENAI_BASE=https://127.0.0.1:9 python3 "$S/gen_images.py" "$J/plan.json" --approve >/dev/null 2>"$J/key.txt"; then fail "OpenAI에 닿지 않는데 승인 실행이 진행됨"; fi
grep -q "OpenAI 연결 실패" "$J/key.txt" && pass "OpenAI 확인 실패 시 생성 전에 멈춤" || fail "키 확인"

# 3-1) 배경 인원 상한(10명 미만) 위반은 막고, 확정 이미지 기준 고치기는 기준 사진을 첫 장으로 보냄
python3 - "$J/plan.json" <<'PY2' || exit 1
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8")); d["scenes"][0]["background_people"] = 12
json.dump(d, open(sys.argv[1] + ".bad.json", "w", encoding="utf-8"), ensure_ascii=False)
PY2
cp "$J/plan.json" "$J/plan.ok.json"; cp "$J/plan.json.bad.json" "$J/plan.json"
if python3 "$S/plan.py" check "$J/plan.json" > "$J/check_crowd.txt"; then fail "배경 12명이 통과됨"; fi
grep -q "background_people는 0~9명" "$J/check_crowd.txt" && pass "배경 인원 10명 이상 막음" || fail "배경 인원 검사"
cp "$J/plan.ok.json" "$J/plan.json"
mkdir -p "$J/refs/base" && ffmpeg -v error -y -f lavfi -i color=c=gray:s=576x1024 -frames:v 1 "$J/refs/base/scene1.png"
python3 - "$J/plan.json" <<'PY2' || exit 1
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
d["scenes"][0].update(revise_from="refs/base/scene1.png", revise_changes_en="fewer background people")
json.dump(d, open(sys.argv[1], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY2
python3 "$S/plan.py" check "$J/plan.json" >/dev/null || fail "revise 계획 검사"
ROUT=$(env -u OPENAI_API_KEY python3 "$S/gen_images.py" "$J/plan.json" --revise)
echo "$ROUT" | grep -q "장면1 걸어오기.*(고치기): 참고 5장" && echo "$ROUT" | grep -q "합계 2장" && pass "고치기 모드: revise_from 장면만, 기준 사진+참고" || { echo "$ROUT"; fail "고치기 모드"; }
python3 -c "import json,sys;b=json.load(open(sys.argv[1]))['built']['scene1']['revise_prompt'];assert b.startswith('Use the first image as the base photo') and 'fewer background people' in b and 'never in any pocket' in b" "$J/plan.json" || fail "revise_prompt"

# 4) 보드: 가짜 결과 이미지로 후보·확정
for n in 1 2 3 4; do for k in 1 2; do
  ffmpeg -v error -y -f lavfi -i "color=c=0x$((n*2))0$((k*3))060:s=1152x2048" -frames:v 1 "$J/images/scene${n}_v${k}.png"
done; done
python3 "$S/board.py" "$J" >/dev/null && python3 "$S/board.py" "$J" --pick 1:1,2:2,3:1,4:2 >/dev/null \
  && [ -f "$J/images/final/scene4.png" ] && [ -f "$J/out/확정_4장면.jpg" ] && pass "보드 후보·확정" || fail "보드"

# 5) Kling 요청값: 4k는 100크레딧 넘으면 pro로
echo '{"scene1":"m1","scene2":"m2","scene3":"m3","scene4":"m4"}' > "$J/higgsfield_media.json"
KOUT=$(python3 "$S/kling_requests.py" "$J" --mode 4k --quoted-credits 48)
echo "$KOUT" | grep -q "pro(풀HD)" && pass "4k 192크레딧 → pro 강제" || fail "4k 규칙"
python3 - "$J/out/kling_requests.json" <<'PY' || exit 1
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
r = d["requests"][0]["params"]
assert (r["model"], r["mode"], r["duration"], r["sound"], r["aspect_ratio"]) == ("kling3_0", "pro", 8, "off", "9:16")
assert all(len(x["params"]["medias"]) == 1 for x in d["requests"]), "end_image는 끝 장면 동작에만"
assert d["credits_total_estimate"] == 56
print("PASS Kling 요청값: kling3_0·pro·8초·무음·9:16, end_image 없음, 56크레딧")
PY

# 6) 클립 검수 + 32초 편집 (가짜 8초 클립 4개, 시험용 음악)
for n in 1 2 3 4; do
  ffmpeg -v error -y -f lavfi -i "testsrc2=s=1080x1920:r=24:d=8" -pix_fmt yuv420p "$J/clips/scene${n}.mp4"
done
ffmpeg -v error -y -f lavfi -i "sine=frequency=440:duration=40" -ac 2 "$J/refs/music.m4a"
ffmpeg -v error -y -f lavfi -i "color=c=white@0.0:s=800x600,format=rgba" -frames:v 1 "$J/refs/logo.png"
FOUT=$(python3 "$S/frames.py" "$J")
[ "$(echo "$FOUT" | grep -c "통과")" = 4 ] && pass "클립 4개 기계 검수(8초·1080x1920)" || fail "frames"
python3 "$S/edit.py" "$J" --music "$J/refs/music.m4a" --logo "$J/refs/logo.png" > "$J/edit.txt" || { cat "$J/edit.txt"; fail "edit"; }
python3 - "$J/out/편집_보고.json" <<'PY' || exit 1
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
for name, o in d["outputs"].items():
    assert all(o["checks"].values()), (name, o)
    assert abs(o["seconds"] - 32.0) < 0.1, o
print("PASS 편집 결과 32.0초·1080x1920·소리 있음·전송용 10MB 이하")
PY
# 짧은 음악은 거부
ffmpeg -v error -y -f lavfi -i "sine=frequency=440:duration=20" -ac 2 "$J/refs/short.m4a"
if python3 "$S/edit.py" "$J" --music "$J/refs/short.m4a" 2>/dev/null; then fail "짧은 음악 통과"; fi
pass "32초보다 짧은 음악 거부"

# 7) 독립 검수(GPT·Gemini): 승인 없으면 호출 안 함, 보낼 내용 확인, 키 실패 기록, 표 합치기
ROUT=$(python3 "$S/review_ai.py" "$J")
echo "$ROUT" | grep -q -- "--approve" && pass "review_ai 기본은 추정만(호출 없음)" || fail "review_ai 추정"
python3 "$S/review_ai.py" "$J" --dry-run >/dev/null
python3 - "$J/frames/AI검수" <<'PY' || exit 1
import json, sys
d = sys.argv[1]
g = json.load(open(f"{d}/scene3_gpt_payload.json", encoding="utf-8"))
m = json.load(open(f"{d}/scene3_gemini_payload.json", encoding="utf-8"))
assert g["media_parts"] == 4 + 9, g["media_parts"]          # 참고 4장(모델 2·상품 2) + 1초 프레임 9장
assert m["media_parts"] == 4 + 1, m["media_parts"]          # 참고 4장 + 영상 1개
assert "Claude" not in g["prompt"] and "다른 검수자의 의견은 없다" in g["prompt"]
assert "얼굴 불일치" in g["prompt"] and "상품 불일치" in g["prompt"] and "옷 모양이 프레임 사이에 바뀌는 것" in g["prompt"]
assert "시험 와이드 슬랙스" not in g["prompt"] and "정원 카페" not in g["prompt"]   # 계획 내용은 안 보냄
print("PASS 독립 검수 자료: 모델·상품 참고 사진 + GPT 프레임 9장 / Gemini 영상, 계획 내용·Claude 판정은 안 보냄")
PY
LC_GEMINI_BASE=https://127.0.0.1:9 python3 "$S/review_ai.py" "$J" --clip scene2 --only gemini --approve >/dev/null
grep -q "연결 실패" "$J/frames/AI검수/scene2_gemini.json" && pass "Gemini에 못 닿으면 실패로 기록하고 계속" || fail "Gemini 실패 기록"
python3 - "$J" <<'PY' || exit 1
import json, sys
from pathlib import Path
j = Path(sys.argv[1]); d = j / "frames" / "AI검수"
ok = lambda v, issues: {"status": "ok", "model": "fake", "review": {"verdict": v, "face_match": 5, "garment_match": 5, "issues": issues, "summary": "시험"}}
iss = [{"time_s": 3.0, "category": "몸·옷 뚫림", "severity": "심각", "description": "손이 바지를 뚫고 들어감"}]
json.dump(ok("오류 없음", []), open(d / "scene1_gpt.json", "w")); json.dump(ok("오류 없음", []), open(d / "scene1_gemini.json", "w"))
json.dump(ok("오류 있음", iss), open(d / "scene2_gpt.json", "w"))
iss2 = [dict(iss[0], time_s=3.5)]
json.dump(ok("확인필요", iss2), open(d / "scene3_gemini.json", "w")); json.dump(ok("오류 있음", iss), open(d / "scene3_gpt.json", "w"))
t = (j / "frames" / "검수표.md").read_text(encoding="utf-8")
lines = [l[:-3] + " 통과 |" if l.startswith("| scene1.mp4") else l for l in t.splitlines()]
(j / "frames" / "검수표.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
python3 "$S/review_ai.py" "$J" --merge >/dev/null
python3 - "$J/frames/독립검수표.md" <<'PY' || exit 1
import sys
t = open(sys.argv[1], encoding="utf-8").read()
row = {l.split("|")[1].strip(): l for l in t.splitlines() if l.startswith("| scene")}
assert "통과(Claude 통과, AI 둘 다 오류 없음)" in row["scene1"], row["scene1"]
assert "재확인 → 오류가 맞으면 재생성 후보" in row["scene2"] and "3초" in row["scene2"], row["scene2"]
assert "실패" in row["scene2"]
assert "GPT·Gemini가 함께 지적:** 3초 몸·옷 뚫림" in t, t
print("PASS 독립검수표: 통과/재확인/실패 표시, 두 AI가 같은 시각·종류를 지적하면 따로 표시")
PY
# 8) 장면 이미지 독립 검수: 후보 8장, 이미지 한 장 + 참고 사진
python3 "$S/review_ai.py" "$J" --images --dry-run >/dev/null
python3 - "$J/images/AI검수" <<'PY2' || exit 1
import json, sys, glob
fs = sorted(glob.glob(f"{sys.argv[1]}/scene*_v*_gpt_payload.json"))
assert len(fs) == 8, fs
g = json.load(open(fs[0], encoding="utf-8"))
assert g["media_parts"] == len(g["refs"]) + 1 and "장면 이미지" in g["prompt"], g
print("PASS 장면 이미지 독립 검수: 후보 8장, 각각 이미지 1장 + 참고 사진")
PY2
echo "전체 통과"

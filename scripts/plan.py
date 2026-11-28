#!/usr/bin/env python3
"""장면 계획(plan.json) 만들기와 규칙 검사.

  python3 scripts/plan.py init jobs/하의2 --code 26PT00X --name "상품명" [--season 봄] [--hair 중단발]
      → jobs/하의2/plan.json 틀을 만든다. 장소·코디·동작 같은 창작 칸은 Claude가 채운다.
  python3 scripts/plan.py check jobs/하의2/plan.json
      → 확정 규칙(v9)을 검사하고, 통과하면 장면별 이미지·영상 프롬프트를 plan.json의 built에 쓴다.
        규칙 위반이 하나라도 있으면 종료코드 1.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import lc_common as lc

MODEL_NAME_RE = re.compile(r"^(?P<kind>[^_]+)_(?P<color>[^_]+)_(?P<hair>단발|중단발|장발)_(?P<deg>\d{3})도\.(png|jpg|jpeg)$")

SEASON_EN = {
    "봄": "in spring: fresh green leaves and spring flowers, soft clear spring light, people around in light spring clothes",
    "여름": "in summer: lush green trees, bright summer light",
    "가을": "in autumn: autumn leaves, warm low sunlight",
    "겨울": "in winter: bare trees, crisp cool winter light, people in coats",
}


def cmd_init(a) -> int:
    rules = lc.load_rules()
    job = Path(a.job_dir)
    out = job / "plan.json"
    if out.exists() and not a.force:
        lc.die(f"{out}이 이미 있습니다. 덮어쓰려면 --force")
    scenes = []
    for i, role in enumerate(rules["scene_roles"], start=1):
        scenes.append({
            "no": i,
            "role": role,
            "place": "",
            "place_en": "",
            "outfit": "",
            "outfit_en": "",
            "shot_en": "",
            "closeup": role == "디테일",
            "model_refs": [],
            "product_refs": [],
            "action": "",
            "motion_en": "",
            "background_motion_en": "",
            "light_en": "",
            "accessories": "",
            "accessories_en": "",
            "background_people": 4,
            "end_frame": False,
            "end_frame_edit_en": "",
            "caption": "",
            "caption_y": 0.66,
        })
    plan = {
        "_안내": "빈 칸을 채운 뒤 plan.py check 로 검사한다. 모델 사진은 Drive '모델 468장' 원본 파일명 그대로 refs/model/ 에 둔다.",
        "product": {"code": a.code, "name": a.name, "drive_folder": f"라인클릭/상품/{job.name}",
                    "description_en": "", "selling_point": ""},
        "season": a.season or rules["season_default"],
        "hair": a.hair or "",
        "scenes": scenes,
        "ending": {"product_name": a.name},
        "built": {},
    }
    lc.save_json(out, plan)
    for sub in ("refs/model", "refs/product", "images", "clips", "frames", "out"):
        (job / sub).mkdir(parents=True, exist_ok=True)
    print(f"만듦: {out}")
    return 0


def check_plan(plan: dict, job: Path, rules: dict) -> tuple[list[str], list[str]]:
    errs: list[str] = []
    warns: list[str] = []
    scenes = plan.get("scenes", [])
    roles = [s.get("role") for s in scenes]
    if roles != rules["scene_roles"]:
        errs.append(f"장면 순서는 {rules['scene_roles']} 이어야 합니다 (지금 {roles})")

    if plan.get("season") not in SEASON_EN:
        errs.append("season은 봄·여름·가을·겨울 중 하나")
    if not plan["product"].get("description_en"):
        errs.append("product.description_en(상품 특징 영어 문구: 색·여밈·허리·주름·주머니·기장·밑단 순)이 비었습니다")
    if not plan["product"].get("selling_point"):
        errs.append("product.selling_point(메인 판매 포인트 1개)가 비었습니다")

    # 장소: 비어 있지 않고, 서로 다르고, 이전 영상과 겹치지 않을 것
    places = [s.get("place", "").strip() for s in scenes]
    if any(not p for p in places):
        errs.append("장소가 빈 장면이 있습니다")
    if len(set(places)) != len(places):
        errs.append("장면마다 장소가 달라야 합니다")
    for s in scenes:
        if not s.get("place"):
            continue
        hits = lc.place_conflicts(s["place"], rules, plan["product"].get("code"))
        if hits and not s.get("reuse_ok"):
            errs.append(f"장면{s['no']} 장소 '{s['place']}'가 이전 영상과 겹칩니다: " + "; ".join(hits)
                        + " (대표님이 허락했으면 reuse_ok에 사유를 적는다)")

    # 코디: 장면마다 다르게
    outfits = [s.get("outfit", "").strip() for s in scenes]
    if any(not o for o in outfits):
        errs.append("코디가 빈 장면이 있습니다")
    elif len(set(outfits)) != len(outfits):
        errs.append("장면마다 코디가 달라야 합니다")

    # 모델 사진: 모델 468장 원본 이름 규칙, 머리 길이 하나로 통일, 파일 존재
    hairs = set()
    for s in scenes:
        refs = s.get("model_refs", [])
        if not refs:
            errs.append(f"장면{s['no']} model_refs가 비었습니다(모델 폴더 사진 2~3장)")
        for r in refs:
            m = MODEL_NAME_RE.match(Path(r).name)
            if not m:
                errs.append(f"장면{s['no']} 모델 사진 '{r}'은 모델 468장 파일명 규칙(종류_색_머리_각도도.png)이 아닙니다")
                continue
            hairs.add(m["hair"])
            if not (job / "refs" / "model" / Path(r).name).is_file():
                errs.append(f"장면{s['no']} 모델 사진 파일 없음: refs/model/{Path(r).name}")
        if not s.get("product_refs"):
            errs.append(f"장면{s['no']} product_refs가 비었습니다(상품 사진 2~3장)")
        for r in s.get("product_refs", []):
            if not (job / "refs" / "product" / Path(r).name).is_file():
                errs.append(f"장면{s['no']} 상품 사진 파일 없음: refs/product/{Path(r).name}")
        n = len(refs) + len(s.get("product_refs", []))
        if n > rules["image"]["max_reference_images"]:
            errs.append(f"장면{s['no']} 참고 사진이 {n}장입니다(최대 {rules['image']['max_reference_images']})")
    if len(hairs) > 1:
        errs.append(f"한 영상 안에서는 머리 길이를 하나로: 지금 {sorted(hairs)}")
    if plan.get("hair") and hairs and hairs != {plan["hair"]}:
        errs.append(f"plan.hair={plan['hair']}인데 모델 사진 머리는 {sorted(hairs)}")

    # 동작: 하나만, 끝 화면 고정은 정해진 동작만
    for s in scenes:
        for key in ("place_en", "outfit_en", "shot_en", "motion_en", "background_motion_en", "action", "accessories_en"):
            if not s.get(key):
                errs.append(f"장면{s['no']} {key}가 비었습니다" + (" (액세서리가 없으면 none)" if key == "accessories_en" else ""))
        bp = s.get("background_people", 4)
        if not isinstance(bp, int) or not 0 <= bp <= rules["background_people_max"]:
            errs.append(f"장면{s['no']} background_people는 0~{rules['background_people_max']}명 (지금 {bp})")
        if s.get("revise_from"):
            if not (job / s["revise_from"]).is_file():
                errs.append(f"장면{s['no']} revise_from 파일 없음: {s['revise_from']}")
            if not s.get("revise_changes_en"):
                errs.append(f"장면{s['no']} revise_changes_en(기준 이미지에서 바꿀 것)이 비었습니다")
        if s.get("end_frame"):
            if s.get("action") not in rules["video"]["end_image_actions"]:
                errs.append(f"장면{s['no']} 끝 화면 고정은 {rules['video']['end_image_actions']}에만 씁니다(지금 '{s.get('action')}')")
            if not s.get("end_frame_edit_en"):
                errs.append(f"장면{s['no']} end_frame_edit_en(끝 장면에서 바뀌는 부분)이 비었습니다")
        bg = s.get("background_motion_en", "")
        if bg.count(",") + bg.count(" and ") > 1:
            warns.append(f"장면{s['no']} 배경 움직임은 1~2가지만: '{bg}'")
        if re.search(r"\bpocket", s.get("motion_en", ""), re.I) and "never" not in s.get("motion_en", ""):
            errs.append(f"장면{s['no']} 동작에 주머니가 들어 있습니다(손 주머니 금지)")

    # 자막·엔딩 문구
    maxc = rules["edit"]["subtitle_max_chars"]
    for s in scenes:
        cap = s.get("caption", "")
        cy = float(s.get("caption_y", 0.66))
        if not 0.05 <= cy <= 0.9:
            errs.append(f"장면{s['no']} caption_y는 0.05~0.9 (화면 높이 비율)")
        if s["role"] == rules["scene_roles"][-1] and cy < rules["edit"]["logo_zone_top_ratio"]:
            errs.append(f"장면{s['no']} 자막이 마지막 장면 로고 자리(위 30%)와 겹칩니다")
        if not cap:
            errs.append(f"장면{s['no']} 자막이 비었습니다")
        if len(cap.replace(" ", "")) > maxc:
            warns.append(f"장면{s['no']} 자막이 깁니다({len(cap)}자, 권장 {maxc}자 이하)")
        hits = lc.banned_hits(cap, rules)
        if hits:
            errs.append(f"장면{s['no']} 자막 금지 표현: {hits}")
    name = plan.get("ending", {}).get("product_name", "")
    if not name:
        errs.append("ending.product_name이 비었습니다")
    if lc.banned_hits(name, rules):
        errs.append(f"상품명 금지 표현: {lc.banned_hits(name, rules)}")
    return errs, warns


def build_prompts(plan: dict, rules: dict) -> dict:
    ph = rules["prompt_phrases"]
    season = SEASON_EN[plan["season"]]
    built = {}
    for s in plan["scenes"]:
        has_acc = s.get("accessories_en", "none").strip().lower() not in ("", "none")
        acc = ph["accessories"].format(accessories=s["accessories_en"]) if has_acc else ""
        img = " ".join([
            ph["person"],
            f"She is wearing the exact {plan['product']['description_en']} from the product reference photos;",
            f"styled with {s['outfit_en']}.",
            f"Scene: {s['place_en']}, Seoul, {season}.",
            s["shot_en"],
            ph["closeup_frame"] if s.get("closeup") else "",
            ph["logo_space"] if s["role"] == rules["scene_roles"][-1] else "",
            acc,
            ph["image_hands"],
            ph["crowd"].format(n=s.get("background_people", 4)),
            ph["integration"],
            s.get("light_en", ""),
            "Vertical 9:16 composition.",
            "The scene continues the same day outing: same weather, same light direction and color tone as the other scenes.",
            ph["style"],
        ]).replace("  ", " ").strip()
        vid = " ".join([
            s["motion_en"],
            ph["motion_common"],
            ph["hands"],
            ph["closeup_hands"] if s.get("closeup") else "",
            ph["background"].format(background_motion=s["background_motion_en"]),
            ph["video_integration"],
            ph["video_crowd"],
            ph["video_accessories"] if has_acc else "",
            "Keep her face, the garment shape, pleats, buttons and colors exactly the same throughout.",
        ]).replace("  ", " ").strip()
        entry = {"image_prompt": img, "video_prompt": vid}
        if s.get("revise_from"):
            # 확정 이미지를 기준으로 고칠 때: 배경·구도는 두고 바꿀 것만 바꾼다. 인물·상품·조명 규칙은 그대로 붙인다.
            entry["revise_prompt"] = " ".join([
                ph["revise"].format(changes=s["revise_changes_en"]),
                "The other images are references: " + ph["person"],
                f"She wears the exact {plan['product']['description_en']} from the product reference photos; styled with {s['outfit_en']}.",
                ph["closeup_frame"] if s.get("closeup") else "",
                ph["logo_space"] if s["role"] == rules["scene_roles"][-1] else "",
                acc, ph["image_hands"], ph["crowd"].format(n=s.get("background_people", 4)), ph["integration"], s.get("light_en", ""),
                ph["style"],
            ]).replace("  ", " ").strip()
        if s.get("end_frame"):
            entry["end_frame_prompt"] = (
                "Edit this exact image. Keep the same person, face, pose framing, camera angle, background, light and colors. "
                f"Change only this: {s['end_frame_edit_en']}. "
                "Keep the exact number of buttons and every garment detail unchanged. No text, no logos.")
        built[f"scene{s['no']}"] = entry
    return built


def cmd_check(a) -> int:
    rules = lc.load_rules()
    path = Path(a.plan)
    plan = lc.load_json(path)
    errs, warns = check_plan(plan, path.parent, rules)
    for w in warns:
        print(f"[주의] {w}")
    if errs:
        for e in errs:
            print(f"[위반] {e}")
        print(f"검사 실패: 위반 {len(errs)}건")
        return 1
    plan["built"] = build_prompts(plan, rules)
    lc.save_json(path, plan)
    print(f"검사 통과. 프롬프트를 {path}의 built에 썼습니다.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    pi = sub.add_parser("init")
    pi.add_argument("job_dir")
    pi.add_argument("--code", required=True)
    pi.add_argument("--name", required=True)
    pi.add_argument("--season")
    pi.add_argument("--hair", choices=["단발", "중단발", "장발"])
    pi.add_argument("--force", action="store_true")
    pc = sub.add_parser("check")
    pc.add_argument("plan")
    a = p.parse_args()
    return cmd_init(a) if a.cmd == "init" else cmd_check(a)


if __name__ == "__main__":
    sys.exit(main())

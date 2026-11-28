#!/usr/bin/env python3
"""확정 장면으로 Kling 3.0 영상 요청값을 만든다.

Higgsfield는 MCP 도구(generate_video)로만 부를 수 있어서, 이 스크립트는 요청값 JSON만 만든다.
Claude가 이 JSON으로 estimate_video_cost → (대표님 승인) → generate_video 를 부른다.

  1) 올릴 파일 목록:  python3 scripts/kling_requests.py jobs/하의2 --upload-list
  2) 업로드 뒤 jobs/하의2/higgsfield_media.json 에 {"scene1": "<media_id>", "scene3_end": "<media_id>", ...} 기록
  3) 요청값 만들기:   python3 scripts/kling_requests.py jobs/하의2 [--mode 4k --quoted-credits 48]
      → out/kling_requests.json

규칙: kling3_0 · 8초 · 무음 · 9:16 · pro(풀HD). 4k는 4개 합이 100크레딧 이하일 때만.
끝 화면 고정(end_image)은 plan에서 end_frame=true인 장면(단추 풀기·손목 들기)만.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import lc_common as lc
import plan as planmod


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("job_dir")
    p.add_argument("--upload-list", action="store_true")
    p.add_argument("--mode", choices=["pro", "4k"], default=None)
    p.add_argument("--quoted-credits", type=float, help="estimate_video_cost로 조회한 클립 1개 크레딧")
    p.add_argument("--scenes", help="다시 만들 장면만, 예: 2,3")
    a = p.parse_args()

    rules = lc.load_rules()
    vcfg = rules["video"]
    job = Path(a.job_dir)
    plan = lc.load_json(job / "plan.json")
    final = job / "images" / "final"

    files = []
    for s in plan["scenes"]:
        files.append((f"scene{s['no']}", final / f"scene{s['no']}.png"))
        if s.get("end_frame"):
            files.append((f"scene{s['no']}_end", final / f"scene{s['no']}_end.png"))
    missing = [str(f) for _, f in files if not f.is_file()]
    if missing:
        lc.die("확정 이미지가 없습니다(board.py --pick 먼저): " + ", ".join(missing))

    if a.upload_list:
        for key, f in files:
            print(f"{key}\t{f}")
        return 0

    media_path = job / "higgsfield_media.json"
    if not media_path.is_file():
        lc.die(f"{media_path} 가 없습니다. 업로드 후 media_id를 기록하세요")
    media = lc.load_json(media_path)

    mode = a.mode or vcfg["mode"]
    want = {int(x) for x in a.scenes.split(",")} if a.scenes else None
    scenes = [s for s in plan["scenes"] if not want or s["no"] in want]
    per = a.quoted_credits or (vcfg["credits_per_clip_4k"] if mode == "4k" else vcfg["credits_per_clip_pro"])
    total = per * len(scenes)
    if mode == "4k" and total > vcfg["allow_4k_if_total_credits_at_most"]:
        print(f"[알림] 4k 합계 {total}크레딧 > {vcfg['allow_4k_if_total_credits_at_most']} → 규칙에 따라 pro(풀HD)로 만듭니다")
        mode = "pro"
        per = vcfg["credits_per_clip_pro"]
        total = per * len(scenes)

    built = planmod.build_prompts(plan, rules)
    reqs = []
    for s in scenes:
        key = f"scene{s['no']}"
        if key not in media:
            lc.die(f"higgsfield_media.json 에 {key} 없음")
        medias = [{"role": "start_image", "value": media[key]}]
        if s.get("end_frame"):
            ek = f"{key}_end"
            if ek not in media:
                lc.die(f"higgsfield_media.json 에 {ek} 없음(끝 장면 이미지)")
            medias.append({"role": "end_image", "value": media[ek]})
        reqs.append({
            "scene": s["no"], "place": s["place"], "action": s["action"],
            "params": {
                "model": vcfg["model"], "mode": mode, "duration": vcfg["duration"],
                "sound": vcfg["sound"], "aspect_ratio": vcfg["aspect_ratio"],
                "prompt": built[key]["video_prompt"], "medias": medias,
            },
        })
    out = job / "out" / "kling_requests.json"
    lc.save_json(out, {"mode": mode, "credits_per_clip": per, "credits_total_estimate": total, "requests": reqs})
    print(f"요청 {len(reqs)}개 · {mode} · 예상 {total}크레딧 → {out}")
    print("다음: 각 params로 estimate_video_cost 조회 → 대표님 승인 → generate_video")
    return 0


if __name__ == "__main__":
    sys.exit(main())

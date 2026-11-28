#!/usr/bin/env python3
"""장면 대표 이미지 생성 (OpenAI /v1/images/edits).

  기본(돈 안 듦): 호출 계획과 예상 비용만 보여 준다.
    python3 scripts/gen_images.py jobs/하의2/plan.json
  실제 생성(대표님 승인 뒤에만):
    python3 scripts/gen_images.py jobs/하의2/plan.json --approve [--scenes 1,3]
  확정 이미지를 기준으로 고치기(배경·구도 유지, plan의 revise_from·revise_changes_en이 있는 장면):
    python3 scripts/gen_images.py jobs/하의2/plan.json --revise --approve [--scenes 1,4] [--force]
  끝 장면 이미지(단추 풀기·손목 들기 장면만, 고른 시작 이미지를 편집):
    python3 scripts/gen_images.py jobs/하의2/plan.json --end-frame 3 --from jobs/하의2/images/scene3_v2.png --approve

이미 만든 장면은 건너뛴다(중복 비용 방지). 다시 만들려면 --force.
결과: images/scene{N}_v{K}.png, images/scene{N}_end_v{K}.png, images/log.json(실제 usage와 비용)
키는 클라우드 환경의 네트워크 비밀값(프록시가 넣음) 또는 환경변수 OPENAI_API_KEY를 쓰고, 값은 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import sys
import time
from pathlib import Path

import lc_common as lc
import plan as planmod


def est_cost(rules: dict, n_images: int) -> float:
    return round(n_images * rules["image"]["estimate_usd_per_image"], 2)


def usage_cost(rules: dict, usage: dict | None) -> float | None:
    if not usage:
        return None
    pr = rules["image"]["price_usd_per_1m_tokens"]
    det = usage.get("input_tokens_details") or {}
    text_in = det.get("text_tokens", 0)
    img_in = det.get("image_tokens", 0)
    out = usage.get("output_tokens", 0)
    return round((text_in * pr["text_input"] + img_in * pr["image_input"] + out * pr["image_output"]) / 1e6, 4)


def call_edit(rules: dict, prompt: str, images: list[Path], n: int) -> dict:
    import requests
    cfg = rules["image"]
    files = [("image[]", (p.name, open(p, "rb"), "image/png" if p.suffix.lower() == ".png" else "image/jpeg"))
             for p in images]
    data = {"model": cfg["model"], "prompt": prompt, "size": cfg["size"],
            "quality": cfg["quality"], "n": str(n)}
    headers = lc.openai_headers()
    try:
        for attempt in range(2):
            r = requests.post(lc.OPENAI_BASE + cfg["endpoint_path"], headers=headers, data=data, files=files, timeout=900)
            if r.status_code in (429, 503) and attempt == 0:
                print(f"  서버 혼잡({r.status_code}), 30초 뒤 한 번만 다시 시도")
                time.sleep(30)
                for _, f in files:
                    f[1].seek(0)
                continue
            break
    finally:
        for _, f in files:
            f[1].close()
    if r.status_code != 200:
        try:
            msg = r.json().get("error", {}).get("message", "")
        except Exception:
            msg = r.text[:200]
        lc.die(f"OpenAI 오류 HTTP {r.status_code}: {msg}")
    return r.json()


def save_results(resp: dict, out_paths: list[Path], rules: dict) -> list[str]:
    from PIL import Image
    want = tuple(int(x) for x in rules["image"]["size"].split("x"))
    notes = []
    for item, path in zip(resp.get("data", []), out_paths):
        path.write_bytes(base64.b64decode(item["b64_json"]))
        with Image.open(path) as im:
            if im.size != want:
                notes.append(f"{path.name} 크기 {im.size} (기대 {want})")
    if len(resp.get("data", [])) < len(out_paths):
        notes.append(f"받은 이미지 {len(resp.get('data', []))}장 < 요청 {len(out_paths)}장")
    return notes


def append_log(job: Path, entry: dict) -> None:
    log_path = job / "images" / "log.json"
    log = lc.load_json(log_path) if log_path.exists() else {"calls": []}
    log["calls"].append(entry)
    log["total_usd_actual"] = round(sum(c.get("usd_actual") or 0 for c in log["calls"]), 4)
    lc.save_json(log_path, log)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("plan")
    p.add_argument("--scenes", help="예: 1,3 (기본: 전체)")
    p.add_argument("--approve", action="store_true", help="대표님 승인 뒤에만. 없으면 계획만 보여 준다")
    p.add_argument("--force", action="store_true", help="이미 있는 결과도 다시 만든다(추가 비용)")
    p.add_argument("--end-frame", type=int, help="끝 장면 이미지를 만들 장면 번호")
    p.add_argument("--revise", action="store_true", help="revise_from 이미지를 기준으로 고친다(배경·구도 유지)")
    p.add_argument("--from", dest="src", help="--end-frame에 쓸 고른 시작 이미지")
    a = p.parse_args()

    rules = lc.load_rules()
    plan_path = Path(a.plan)
    job = plan_path.parent
    plan = lc.load_json(plan_path)
    errs, _ = planmod.check_plan(plan, job, rules)
    if errs:
        for e in errs:
            print(f"[위반] {e}")
        lc.die("plan.py check를 먼저 통과해야 합니다")
    built = planmod.build_prompts(plan, rules)
    n = rules["image"]["n_per_scene"]
    (job / "images").mkdir(exist_ok=True)

    jobs_to_run = []  # (label, prompt, refs, outs)
    if a.end_frame:
        s = next((x for x in plan["scenes"] if x["no"] == a.end_frame), None)
        if not s or not s.get("end_frame"):
            lc.die(f"장면{a.end_frame}은 end_frame=true가 아닙니다(단추 풀기·손목 들기 장면만)")
        if not a.src or not Path(a.src).is_file():
            lc.die("--from 에 고른 시작 이미지 경로를 주세요")
        outs = [job / "images" / f"scene{a.end_frame}_end_v{k}.png" for k in range(1, n + 1)]
        jobs_to_run.append((f"장면{a.end_frame} 끝", built[f"scene{a.end_frame}"]["end_frame_prompt"],
                            [Path(a.src)], outs))
    else:
        want = {int(x) for x in a.scenes.split(",")} if a.scenes else None
        for s in plan["scenes"]:
            if want and s["no"] not in want:
                continue
            outs = [job / "images" / f"scene{s['no']}_v{k}.png" for k in range(1, n + 1)]
            if all(o.exists() for o in outs) and not a.force:
                print(f"장면{s['no']}: 이미 있음, 건너뜀 (--force로 다시)")
                continue
            refs = [job / "refs" / "model" / Path(r).name for r in s["model_refs"]] + \
                   [job / "refs" / "product" / Path(r).name for r in s["product_refs"]]
            prompt = built[f"scene{s['no']}"]["image_prompt"]
            if a.revise:
                if not s.get("revise_from"):
                    print(f"장면{s['no']}: revise_from 없음, 건너뜀")
                    continue
                cap = rules["image"]["max_reference_images"]
                model = [r for r in refs if r.parent.name == "model"][:2]
                prod = [r for r in refs if r.parent.name == "product"][:max(0, cap - 1 - len(model))]
                refs = [job / s["revise_from"]] + model + prod  # 첫 장이 기준 사진
                prompt = built[f"scene{s['no']}"]["revise_prompt"]
            jobs_to_run.append((f"장면{s['no']} {s['role']}·{s['place']}" + (" (고치기)" if a.revise else ""), prompt, refs, outs))

    total_imgs = sum(len(j[3]) for j in jobs_to_run)
    print(f"모델 {rules['image']['model']} · {rules['image']['size']} · {rules['image']['quality']} · 장면당 {n}안")
    for label, prompt, refs, outs in jobs_to_run:
        print(f"- {label}: 참고 {len(refs)}장 → {', '.join(o.name for o in outs)} (프롬프트 {len(prompt)}자)")
    print(f"합계 {total_imgs}장, 예상 약 ${est_cost(rules, total_imgs)} (추정 단가 ${rules['image']['estimate_usd_per_image']}/장, 실제는 log.json)")

    if not jobs_to_run:
        return 0
    if not a.approve:
        print("계획만 보여 줬습니다. 대표님 승인 뒤 --approve 를 붙여 실행하세요.")
        return 0
    ok, msg = lc.openai_ready(rules["image"]["model"])
    if not ok:
        lc.die(msg)

    for label, prompt, refs, outs in jobs_to_run:
        print(f"생성 중: {label} ...", flush=True)
        t0 = time.time()
        resp = call_edit(rules, prompt, refs, len(outs))
        notes = save_results(resp, outs, rules)
        usage = resp.get("usage")
        entry = {"time": dt.datetime.now().isoformat(timespec="seconds"), "label": label,
                 "outputs": [o.name for o in outs], "refs": [r.name for r in refs],
                 "usage": usage, "usd_actual": usage_cost(rules, usage),
                 "seconds": round(time.time() - t0, 1), "notes": notes}
        append_log(job, entry)
        print(f"  완료 {entry['seconds']}초, 실제 비용 ${entry['usd_actual']}" + (f" · 확인: {notes}" if notes else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

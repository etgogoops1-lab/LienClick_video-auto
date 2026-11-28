#!/usr/bin/env python3
"""장면 이미지를 한 장 보드로 모은다(대표님 확인용).

  후보 보드(장면 × 2안):
    python3 scripts/board.py jobs/하의2
  고른 안 확정 + 4장면 보드:
    python3 scripts/board.py jobs/하의2 --pick 1:2,2:1,3:2,4:1
      → images/final/scene{N}.png 로 복사하고 out/확정_4장면.jpg 를 만든다.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import lc_common as lc

THUMB_W = 432  # 1152x2048 → 432x768


def font(size: int):
    path = lc.find_font()
    return ImageFont.truetype(path, size) if path else ImageFont.load_default()


def make_board(cells: list[list[tuple[str, Path | None]]], out: Path, title: str) -> None:
    th = int(THUMB_W * 16 / 9)
    pad, label_h, title_h = 16, 44, 60
    rows, cols = len(cells), max(len(r) for r in cells)
    W = pad + cols * (THUMB_W + pad)
    H = title_h + rows * (label_h + th + pad) + pad
    board = Image.new("RGB", (W, H), (245, 243, 240))
    d = ImageDraw.Draw(board)
    d.text((pad, 14), title, fill=(30, 30, 30), font=font(30))
    for r, row in enumerate(cells):
        for c, (label, path) in enumerate(row):
            x = pad + c * (THUMB_W + pad)
            y = title_h + r * (label_h + th + pad)
            d.text((x, y + 6), label, fill=(40, 40, 40), font=font(26))
            if path and path.is_file():
                with Image.open(path) as im:
                    im = im.convert("RGB")
                    im.thumbnail((THUMB_W, th))
                    board.paste(im, (x, y + label_h))
            else:
                d.rectangle([x, y + label_h, x + THUMB_W, y + label_h + th], outline=(180, 0, 0), width=3)
                d.text((x + 20, y + label_h + 20), "없음", fill=(180, 0, 0), font=font(26))
    out.parent.mkdir(parents=True, exist_ok=True)
    board.save(out, quality=88)
    print(f"보드: {out} ({W}x{H})")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("job_dir")
    p.add_argument("--pick", help="장면:안 목록, 예 1:2,2:1,3:2,4:1")
    p.add_argument("--pick-end", help="끝 장면 이미지 고른 안, 예 3:1 (end_frame 장면만)")
    a = p.parse_args()
    job = Path(a.job_dir)
    plan = lc.load_json(job / "plan.json")
    img = job / "images"

    if not a.pick:
        cells = []
        for s in plan["scenes"]:
            vs = sorted(img.glob(f"scene{s['no']}_v*.png"))
            ends = sorted(img.glob(f"scene{s['no']}_end_v*.png"))
            row = [(f"장면{s['no']} {s['place']} · {p.stem.split('_')[-1]}", p) for p in vs + ends]
            cells.append(row or [(f"장면{s['no']} {s['place']}", None)])
        make_board(cells, job / "out" / "후보_보드.jpg", f"{plan['product']['code']} 장면 후보 (장면×안)")
        return 0

    picks = {}
    for part in a.pick.split(","):
        m = re.fullmatch(r"\s*(\d+):(\d+)\s*", part)
        if not m:
            lc.die(f"--pick 형식 오류: {part}")
        picks[int(m[1])] = int(m[2])
    final = img / "final"
    final.mkdir(parents=True, exist_ok=True)
    row = []
    for s in plan["scenes"]:
        k = picks.get(s["no"])
        if not k:
            lc.die(f"장면{s['no']}의 고른 안이 없습니다")
        src = img / f"scene{s['no']}_v{k}.png"
        if not src.is_file():
            lc.die(f"{src} 없음")
        shutil.copy2(src, final / f"scene{s['no']}.png")
        row.append((f"{s['no']}. {s['place']}", src))
    for part in (a.pick_end or "").split(","):
        if not part.strip():
            continue
        n_, k_ = (int(x) for x in part.split(":"))
        src = img / f"scene{n_}_end_v{k_}.png"
        if not src.is_file():
            lc.die(f"{src} 없음")
        shutil.copy2(src, final / f"scene{n_}_end.png")
        row.append((f"{n_}. 끝 장면", src))
    plan.setdefault("picked", {}).update({str(k): v for k, v in picks.items()})
    lc.save_json(job / "plan.json", plan)
    make_board([row], job / "out" / "확정_4장면.jpg", f"{plan['product']['code']} 확정 4장면")
    return 0


if __name__ == "__main__":
    sys.exit(main())

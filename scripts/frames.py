#!/usr/bin/env python3
"""영상 클립 검수용 1초 간격 프레임과 한 장 시트를 만든다.

  python3 scripts/frames.py jobs/하의2            # clips/scene*.mp4 전부
  python3 scripts/frames.py jobs/하의2 --clip jobs/하의2/clips/scene2.mp4

결과: frames/<클립이름>/t00.jpg ~ t08.jpg (원본 크기), frames/<클립이름>_시트.jpg,
      frames/검수표.md (얼굴·손·단추 수·배경 속도 확인 칸). 기계 검사(길이·크기)는 여기서 하고,
      얼굴·손·단추는 시트와 원본 프레임을 확대해서 사람(Claude)이 본다.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import lc_common as lc


def extract(clip: Path, out_dir: Path) -> list[Path]:
    info = lc.media_info(clip)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    t = 0
    while t <= info["duration"] + 1e-6:
        tt = min(t, info["duration"] - 0.05)
        p = out_dir / f"t{t:02d}.jpg"
        lc.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{tt:.3f}", "-i", str(clip),
                "-frames:v", "1", "-q:v", "2", str(p)])
        paths.append(p)
        t += 1
    return paths


def sheet(frames: list[Path], out: Path, title: str) -> None:
    tw, th, cols, pad = 270, 480, 5, 8
    rows = (len(frames) + cols - 1) // cols
    W, H = pad + cols * (tw + pad), 50 + rows * (th + 34 + pad)
    img = Image.new("RGB", (W, H), (250, 250, 250))
    d = ImageDraw.Draw(img)
    fp = lc.find_font()
    f = ImageFont.truetype(fp, 24) if fp else ImageFont.load_default()
    d.text((pad, 12), title, fill=(20, 20, 20), font=f)
    for i, p in enumerate(frames):
        x, y = pad + (i % cols) * (tw + pad), 50 + (i // cols) * (th + 34 + pad)
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((tw, th))
            img.paste(im, (x, y + 30))
        d.text((x, y + 2), p.stem.replace("t", "") + "초", fill=(60, 60, 60), font=f)
    img.save(out, quality=85)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("job_dir")
    p.add_argument("--clip", action="append", help="특정 클립만(여러 번 가능)")
    a = p.parse_args()
    rules = lc.load_rules()
    job = Path(a.job_dir)
    clips = [Path(c) for c in a.clip] if a.clip else sorted((job / "clips").glob("scene*.mp4"))
    if not clips:
        lc.die("검수할 클립이 없습니다(clips/scene1.mp4 ...)")
    fdir = job / "frames"
    fdir.mkdir(exist_ok=True)
    lines = ["# 클립 검수표", "", "| 클립 | 길이 | 크기 | 기계 검사 | 얼굴 | 손·옷 뚫림 | 단추·디테일 수 | 배경·구름 속도 | 판정 |",
             "|---|---|---|---|---|---|---|---|---|"]
    W, H = rules["edit"]["width"], rules["edit"]["height"]
    for c in clips:
        info = lc.media_info(c)
        probs = []
        if abs(info["duration"] - rules["video"]["duration"]) > 0.2:
            probs.append(f"길이 {info['duration']:.2f}초")
        if (info.get("width"), info.get("height")) != (W, H):
            probs.append(f"크기 {info.get('width')}x{info.get('height')}")
        frames = extract(c, fdir / c.stem)
        sheet(frames, fdir / f"{c.stem}_시트.jpg", f"{c.stem} · 1초 간격 · {info['duration']:.2f}초")
        mech = "통과" if not probs else "문제: " + ", ".join(probs)
        lines.append(f"| {c.name} | {info['duration']:.2f}초 | {info.get('width')}x{info.get('height')} | {mech} |  |  |  |  |  |")
        print(f"{c.name}: {mech} · 프레임 {len(frames)}장 · 시트 {fdir / (c.stem + '_시트.jpg')}")
    lines += ["", "판정: 통과 / 재생성(문제 구간과 이유). 문제 있는 클립만 다시 만든다."]
    (fdir / "검수표.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

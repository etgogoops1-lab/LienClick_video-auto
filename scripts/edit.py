#!/usr/bin/env python3
"""32초 광고 영상 편집 (ffmpeg).

  python3 scripts/edit.py jobs/하의2 --music jobs/하의2/refs/music.mp3 --logo jobs/하의2/refs/logo.png

규칙(config/rules.json edit):
- 8초 클립 4개를 자르지 않고 순서대로 잇는다. 겹치는 전환(크로스페이드)은 쓰지 않고,
  컷마다 0.25초 페이드(앞 클립 끝 0.125초 어둡게 + 뒤 클립 처음 0.125초 밝게)만 넣는다.
- 장면마다 한글 자막 1문장. 높이는 장면별 caption_y(화면 높이 비율, 기본 0.66)로 정한다.
  얼굴과 상품 핵심 부위를 가리지 않는 자리를 이미지를 보고 고른다(하의는 바지를 피해서).
  효능·순위 표현이 있으면 멈춘다.
- 마지막 4초: 위쪽 로고 자리(화면 위 30%)에 공식 로고(LINE & CLICK 포함), 상품명, "지금 만나보세요".
  로고만 있는 화면을 따로 붙이지 않는다.
- 음악은 영상 길이에 맞춰 자르고 끝 1.5초 줄인다. 음악이 영상보다 짧으면 멈춘다.
결과: out/<품번>_<계절>_광고영상_32초.mp4 (원본 화질), out/..._전송용.mp4 (10MB 이하), out/편집_보고.json
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

import lc_common as lc

DRIVE_LIMIT_MB = 9.5  # Drive 커넥터 내려받기 한도 10MB 아래로


def esc_path(p: Path) -> str:
    # ffmpeg 필터 인자 안의 경로: \ : ' 를 이스케이프
    return str(p).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def build_filter(n_clips: int, durs: list[float], caps: list[str], cap_ys: list[float], tmp: Path, font: str,
                 ending: list[str], logo: bool, cfg: dict) -> tuple[str, float]:
    W, H, fps = cfg["width"], cfg["height"], cfg["fps"]
    half = cfg["fade_seconds"] / 2
    parts = []
    for i in range(n_clips):
        d = durs[i]
        chain = (f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                 f"fps={fps},setsar=1,format=yuv420p")
        if i > 0:
            chain += f",fade=t=in:st=0:d={half}"
        if i < n_clips - 1:
            chain += f",fade=t=out:st={d - half:.3f}:d={half}"
        parts.append(chain + f"[c{i}]")
    parts.append("".join(f"[c{i}]" for i in range(n_clips)) + f"concat=n={n_clips}:v=1:a=0[base]")

    total = sum(durs)
    end_start = total - cfg["ending_start_seconds"]
    fontq = esc_path(Path(font))
    draws = []
    t0 = 0.0
    for i, cap in enumerate(caps):
        t1 = t0 + durs[i]
        show_end = min(t1 - 0.3, end_start - 0.2) if i == n_clips - 1 else t1 - 0.3
        tf = tmp / f"cap{i}.txt"
        tf.write_text(cap, encoding="utf-8")
        draws.append(
            f"drawtext=fontfile='{fontq}':textfile='{esc_path(tf)}':fontsize=54:fontcolor=white:"
            f"box=1:boxcolor=black@0.28:boxborderw=22:x=(w-text_w)/2:y=h*{cap_ys[i]:.3f}:"
            f"enable='between(t,{t0 + 0.3:.2f},{show_end:.2f})'")
        t0 = t1
    # 엔딩: 위쪽만 부드럽게 어둡게(위에서 아래로 옅어지는 그라데이션, 0.6초 동안 나타남).
    # 경계선이 생기는 네모 상자 대신 써서 하늘이 자연스럽게 이어지고 은색 로고·글자가 잘 보인다.
    end_len = total - end_start + 0.1
    parts.append(f"color=c=black:s={W}x{H}:r={fps}:d={end_len:.3f},format=rgba,"
                 f"geq=r='0':g='0':b='0':a='if(lt(Y,H*0.42),190*pow(1-Y/(H*0.42),1.4),0)',"
                 f"fade=t=in:st=0:d=0.6:alpha=1,setpts=PTS+{end_start:.3f}/TB[grad]")
    parts.append(f"[base][grad]overlay=eof_action=pass:format=auto[bg]")
    ys = [0.205, 0.245] if logo else [0.09, 0.16, 0.21]
    sizes = [54, 46] if logo else [72, 56, 46]
    for j, (line, y, fs) in enumerate(zip(ending, ys, sizes)):
        tf = tmp / f"end{j}.txt"
        tf.write_text(line, encoding="utf-8")
        st = end_start + 0.4 + 0.3 * j
        draws.append(
            f"drawtext=fontfile='{fontq}':textfile='{esc_path(tf)}':fontsize={fs}:fontcolor=white:"
            f"shadowcolor=black@0.6:shadowx=2:shadowy=2:x=(w-text_w)/2:y=h*{y}:"
            f"alpha='if(lt(t,{st:.2f}),0,min(1,(t-{st:.2f})/0.5))':enable='gte(t,{st:.2f})'")
    parts.append("[bg]" + ",".join(draws) + ("[txt]" if logo else "[vout]"))
    if logo:
        li = n_clips + 1  # 입력 순서: 클립들, 음악, 로고
        parts.append(f"[{li}:v]format=rgba,scale=340:-1,fade=t=in:st={end_start + 0.2:.2f}:d=0.6:alpha=1[lg]")
        parts.append(f"[txt][lg]overlay=x=(W-w)/2:y=H*0.035:enable='gte(t,{end_start + 0.2:.2f})'[vout]")
    a_fade = total - cfg["music_fade_out_seconds"]
    parts.append(f"[{n_clips}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
                 f"afade=t=in:st=0:d=0.3,afade=t=out:st={a_fade:.3f}:d={cfg['music_fade_out_seconds']},"
                 f"loudnorm=I=-16:TP=-1.5:LRA=11[aout]")
    return ";".join(parts), total


def encode(inputs: list[str], fgraph: str, total: float, out: Path, vopts: list[str]) -> None:
    cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", fgraph,
           "-map", "[vout]", "-map", "[aout]", "-t", f"{total:.3f}",
           "-c:v", "libx264", *vopts, "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-movflags", "+faststart", str(out)]
    lc.run(cmd)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("job_dir")
    p.add_argument("--music", help="32초 이상 음악 파일(사용권 확인된 것)")
    p.add_argument("--logo", help="공식 로고 투명 PNG (라인클릭/로고/공식로고)")
    p.add_argument("--clips", nargs="+", help="클립 4개 직접 지정(기본 clips/scene1~4.mp4)")
    p.add_argument("--test-silence", action="store_true", help="시험용: 음악 대신 무음(실제 결과물에 쓰지 않는다)")
    p.add_argument("--out-name", help="결과 파일 이름 앞부분")
    a = p.parse_args()

    for t in ("ffmpeg", "ffprobe"):
        lc.need_tool(t)
    rules = lc.load_rules()
    cfg = rules["edit"]
    job = Path(a.job_dir)
    plan = lc.load_json(job / "plan.json")
    n = rules["scene_count"]

    clips = [Path(c) for c in a.clips] if a.clips else [job / "clips" / f"scene{i}.mp4" for i in range(1, n + 1)]
    if len(clips) != n or any(not c.is_file() for c in clips):
        lc.die(f"클립 {n}개가 필요합니다: " + ", ".join(str(c) for c in clips if not c.is_file()))
    font = lc.find_font()
    if not font:
        lc.die("한글 글꼴이 없습니다: apt-get install -y fonts-nanum 또는 LC_FONT 지정")

    caps = [s["caption"] for s in plan["scenes"]]
    cap_ys = [float(s.get("caption_y", cfg["caption_y"])) for s in plan["scenes"]]
    name = plan["ending"]["product_name"]
    ending = [x.format(product_name=name) for x in cfg["ending_lines"]]
    if a.logo:
        ending = [x for x in ending if x != "LINE & CLICK"]  # 공식 로고 안에 LINE & CLICK이 있다
    bad = {t: lc.banned_hits(t, rules) for t in caps + ending if lc.banned_hits(t, rules)}
    if bad:
        lc.die(f"금지 표현: {bad}")

    infos = [lc.media_info(c) for c in clips]
    durs = [i["duration"] for i in infos]
    total = sum(durs)
    if abs(total - cfg["target_seconds"]) > cfg["tolerance_seconds"]:
        lc.die(f"클립 합계 {total:.2f}초가 {cfg['target_seconds']}초와 다릅니다(자르거나 늘리지 않는 규칙). 클립을 확인하세요")

    inputs = []
    for c in clips:
        inputs += ["-i", str(c)]
    if a.music:
        mdur = lc.media_info(a.music)["duration"]
        if mdur + 0.05 < total:
            lc.die(f"음악 {mdur:.1f}초가 영상 {total:.1f}초보다 짧습니다")
        inputs += ["-i", a.music]
    elif a.test_silence:
        inputs += ["-f", "lavfi", "-t", f"{total + 1:.2f}", "-i", "anullsrc=r=48000:cl=stereo"]
    else:
        lc.die("--music 이 필요합니다(시험만 할 때는 --test-silence)")
    if a.logo:
        if not Path(a.logo).is_file():
            lc.die(f"로고 없음: {a.logo}")
        inputs += ["-loop", "1", "-t", f"{total:.2f}", "-i", a.logo]

    out_dir = job / "out"
    out_dir.mkdir(exist_ok=True)
    base = a.out_name or f"{plan['product']['code']}_{plan['season']}_광고영상_32초"
    master = out_dir / f"{base}.mp4"
    small = out_dir / f"{base}_전송용.mp4"

    tmp = Path(tempfile.mkdtemp(prefix="lc_edit_"))
    try:
        fg, total = build_filter(n, durs, caps, cap_ys, tmp, font, ending, bool(a.logo), cfg)
        print(f"편집: 클립 {[round(d, 2) for d in durs]} → {total:.2f}초")
        encode(inputs, fg, total, master, ["-preset", "medium", "-crf", "18"])
        kbps = int((DRIVE_LIMIT_MB * 8 * 1024 * 1024 / total) / 1000) - 128 - 40
        encode(inputs, fg, total, small, ["-preset", "medium", "-b:v", f"{kbps}k",
                                          "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    report = {"clips": [str(c) for c in clips], "clip_seconds": durs, "captions": caps, "ending": ending,
              "music": a.music or ("무음(시험)" if a.test_silence else None), "logo": a.logo, "outputs": {}}
    ok = True
    for f in (master, small):
        mi = lc.media_info(f)
        mb = f.stat().st_size / 1024 / 1024
        checks = {
            "길이": abs(mi["duration"] - total) < 0.1 and abs(mi["duration"] - cfg["target_seconds"]) <= cfg["tolerance_seconds"],
            "크기": (mi["width"], mi["height"]) == (cfg["width"], cfg["height"]),
            "소리트랙": mi["has_audio"],
        }
        if f == small:
            checks["10MB이하"] = mb <= 10
        ok &= all(checks.values())
        report["outputs"][f.name] = {"seconds": round(mi["duration"], 3), "size": f"{mi['width']}x{mi['height']}",
                                     "mb": round(mb, 2), "checks": checks}
        print(f"{f.name}: {mi['duration']:.2f}초 · {mi['width']}x{mi['height']} · {mb:.1f}MB · "
              + " ".join(f"{k}{'OK' if v else 'X'}" for k, v in checks.items()))
    lc.save_json(out_dir / "편집_보고.json", report)
    if not ok:
        lc.die("결과 검사 실패(편집_보고.json 확인)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""验收检查: 元数据 / 日期一致性 / 事件位置 / 音画时长对齐 / 抽帧。"""

import json
import logging
import os
import subprocess

log = logging.getLogger("validator")


def ffprobe(ff: str, path: str):
    out = subprocess.run(
        [ff, "-hide_banner", "-i", path], capture_output=True, text=True)
    info = out.stderr
    dur = None
    for line in info.splitlines():
        if line.strip().startswith("Duration:"):
            hh, mm, ss = line.split()[1].split(":")
            dur = int(hh) * 3600 + int(mm) * 60 + float(ss.rstrip(","))
    streams = [l.strip() for l in info.splitlines() if "Stream #" in l]
    return dur, streams


def validate(cfg) -> dict:
    import yaml
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    sb = json.load(open(cfg["paths"]["storyboard_json"], encoding="utf-8"))
    ma = json.load(open(cfg["paths"]["music_analysis"], encoding="utf-8"))
    video = cfg["paths"]["output_video"]
    checks = []

    def ok(name, passed, detail=""):
        checks.append({"check": name, "passed": bool(passed), "detail": detail})
        log.info("%s %s %s", "✓" if passed else "✗", name, detail)

    # 1) 视频存在且编码正确
    ok("视频文件存在", os.path.exists(video), video)
    dur, streams = ffprobe(ff, video)
    ok("视频时长 = 分镜时长", abs(dur - sb["duration"]) < 1.5,
       f"{dur:.2f}s vs {sb['duration']:.2f}s")
    ok("视频流 H.264 1080x1920 30fps", any(
        "h264" in s and "1080x1920" in s and "30 fps" in s for s in streams),
       streams[0] if streams else "")
    ok("音频流 AAC", any("Audio: aac" in s for s in streams), "")

    # 2) 音画时长对齐
    ok("音乐时长 ≈ 视频时长", abs(ma["duration"] - dur) < 1.5,
       f"music {ma['duration']}s vs video {dur:.1f}s")

    # 3) 分镜单调性与事件合法性
    a = sb["anchors"]
    ok("历史锚点时刻单调", all(a[i][0] <= a[i + 1][0] for i in
                               range(len(a) - 1)))
    ok("历史锚点索引单调", all(a[i][1] <= a[i + 1][1] for i in
                               range(len(a) - 1)))
    ok("事件日期在数据范围内", all(
        0 <= e["idx"] < sb["n_days"] for e in sb["events"]))
    ok("事件卡不超出视频时长", all(
        e["video_time"] + e["dwell"] <= sb["duration"] for e in sb["events"]))
    ok("事件时刻严格递增", all(
        sb["events"][i]["video_time"] < sb["events"][i + 1]["video_time"]
        for i in range(len(sb["events"]) - 1)))

    # 4) 抽帧验证非黑帧
    os.makedirs("output/checks", exist_ok=True)
    import numpy as np
    from PIL import Image
    all_ok = True
    for t in (2.0, sb["intro_end"] + 1, sb["duration"] / 2,
              sb["duration"] - 3):
        png = f"output/checks/frame_{int(t*10):04d}.png"
        subprocess.run([ff, "-hide_banner", "-loglevel", "error",
                        "-ss", str(t), "-i", video,
                        "-frames:v", "1", "-y", png], check=True)
        arr = np.asarray(Image.open(png).convert("L"))
        if arr.mean() < 4:
            all_ok = False
    ok("抽帧非全黑", all_ok, "4 帧抽检")

    report = {"passed": all(c["passed"] for c in checks), "checks": checks}
    with open("logs/validation.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    return report


if __name__ == "__main__":
    import yaml
    logging.basicConfig(level=logging.INFO)
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    rep = validate(cfg)
    print("验收:", "全部通过 ✓" if rep["passed"] else "存在失败项 ✗")

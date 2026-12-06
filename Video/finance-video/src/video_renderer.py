#!/usr/bin/env python3
"""视频渲染: 流式管道 (帧 -> ffmpeg stdin) + 音乐混流。

音频优先使用用户提供的音乐 (已解码 wav), 否则用合成 fallback。
视频时长 = 音乐时长, 不截断不提前结束。
"""

import json
import logging
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(__file__))
from chart_renderer import ChartRenderer, load_style  # noqa: E402
from music_analysis import find_user_audio  # noqa: E402

log = logging.getLogger("video_renderer")


def pick_audio(cfg) -> str:
    p = cfg["paths"]
    user = find_user_audio(p)
    if user:
        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        out = "data/cache/music.wav"
        subprocess.run([ff, "-y", "-loglevel", "error", "-i", user,
                        "-ar", "44100", "-ac", "2", out], check=True)
        return out
    return p["fallback_audio"]


def render(cfg) -> str:
    import csv
    import yaml
    import imageio_ffmpeg

    style = load_style(os.path.join("config", "style.yaml"))
    rows = [(r["date"], float(r["close"]))
            for r in csv.DictReader(open(cfg["paths"]["market_csv"]))]
    sb = json.load(open(cfg["paths"]["storyboard_json"], encoding="utf-8"))
    chart = ChartRenderer(cfg, style, rows, sb, [x[0] for x in rows])

    audio = pick_audio(cfg)
    out = cfg["paths"]["output_video"]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    W, H, FPS = cfg["video"]["width"], cfg["video"]["height"], cfg["video"]["fps"]
    total = int(sb["duration"] * FPS)

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ff, "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:",
           "-i", audio,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
           "-movflags", "+faststart", "-shortest", out]
    log.info("渲染 %d 帧 (%.1fs @ %dfps) + 音轨 %s", total,
             sb["duration"], FPS, audio)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for fi in range(total):
        frame = chart.frame(fi / FPS)
        proc.stdin.write(frame.tobytes())
        if (fi + 1) % 300 == 0:
            log.info("  %d/%d 帧 (%.0fs)", fi + 1, total, (fi + 1) / FPS)
    proc.stdin.close()
    proc.wait()
    log.info("完成: %s (退出码 %s, %.1f MB)", out, proc.returncode,
             os.path.getsize(out) / 1048576)
    return out


if __name__ == "__main__":
    import yaml
    logging.basicConfig(level=logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    render(cfg)

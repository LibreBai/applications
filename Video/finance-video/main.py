#!/usr/bin/env python3
"""finance-video 一键流水线。

用法:
  python main.py                 # 全流程 (各阶段有缓存, 可断点续跑)
  python main.py --fresh         # 清空缓存重新执行
  python main.py --stage render  # 只跑渲染及之后
"""

import argparse
import glob
import json
import logging
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
import yaml  # noqa: E402

from market_data import MarketData  # noqa: E402
from market_analysis import MarketAnalysis  # noqa: E402
from event_research import EventResearch  # noqa: E402
import music_analysis  # noqa: E402
from beat_matching import assign  # noqa: E402
import storyboard as sb_mod  # noqa: E402
import video_renderer  # noqa: E402
import validator  # noqa: E402

STAGES = ["data", "analysis", "events", "music", "storyboard", "render",
          "validate"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="data",
                    help=f"从此阶段开始: {'/'.join(STAGES)}")
    ap.add_argument("--fresh", action="store_true", help="清空缓存")
    args = ap.parse_args()

    os.makedirs("logs", exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler("logs/pipeline.log", encoding="utf-8"),
                  logging.StreamHandler()])
    log = logging.getLogger("main")

    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    if args.fresh:
        for pat in ("data/cache/*", "data/market/*", "data/events/*"):
            for f in glob.glob(pat):
                os.path.isfile(f) and os.remove(f)
        log.info("已清空缓存")

    assert args.stage in STAGES, f"未知阶段 {args.stage}"
    start = STAGES.index(args.stage)
    t0 = time.time()

    if start <= STAGES.index("data"):
        log.info("=== 阶段 1/7: 行情数据 ===")
        rows, meta = MarketData(cfg).acquire()
        log.info("数据覆盖 %s, %d 交易日, 来源 %s",
                 meta["coverage"], meta["rows"], meta["source"])

    if start <= STAGES.index("analysis"):
        log.info("=== 阶段 2/7: 行情分析 ===")
        ma = MarketAnalysis(cfg, rows)
        events = ma.detect()
        summary = ma.summary()
        with open(cfg["paths"]["events_json"], "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "events": events},
                      f, ensure_ascii=False)
        log.info("识别事件 %d 个 (S%d A%d B%d)", len(events),
                 sum(1 for e in events if e["level"] == "S"),
                 sum(1 for e in events if e["level"] == "A"),
                 sum(1 for e in events if e["level"] == "B"))

    if start <= STAGES.index("events"):
        log.info("=== 阶段 3/7: 历史事件关联 ===")
        data = json.load(open(cfg["paths"]["events_json"], encoding="utf-8"))
        enriched = EventResearch(cfg).enrich(data["events"])
        with open(cfg["paths"]["events_verified"], "w", encoding="utf-8") as f:
            json.dump({"summary": data["summary"], "events": enriched},
                      f, ensure_ascii=False)
        log.info("核实关联 %d 个",
                 sum(1 for e in enriched if e.get("verified")))

    if start <= STAGES.index("music"):
        log.info("=== 阶段 4/7: 音乐分析 ===")
        import imageio_ffmpeg
        music = music_analysis.run(cfg, imageio_ffmpeg.get_ffmpeg_exe())
        log.info("%.1fs %.1f BPM 高潮段 %s",
                 music["duration"], music["bpm"], music["climax"])

    if start <= STAGES.index("storyboard"):
        log.info("=== 阶段 5/7: 节奏匹配与分镜 ===")
        data = json.load(open(cfg["paths"]["events_verified"],
                              encoding="utf-8"))
        music = json.load(open(cfg["paths"]["music_analysis"],
                               encoding="utf-8"))
        sb = sb_mod.build(assign(data["events"], music, cfg), music,
                          data["summary"], cfg)
        with open(cfg["paths"]["storyboard_json"], "w", encoding="utf-8") as f:
            json.dump(sb, f, ensure_ascii=False)

    if start <= STAGES.index("render"):
        log.info("=== 阶段 6/7: 视频渲染 ===")
        out = video_renderer.render(cfg)

    if start <= STAGES.index("validate"):
        log.info("=== 阶段 7/7: 验收 ===")
        rep = validator.validate(cfg)
        if not rep["passed"]:
            log.warning("验收未全部通过, 详见 logs/validation.json")

    log.info("流水线完成, 总耗时 %.1fs", time.time() - t0)


if __name__ == "__main__":
    main()

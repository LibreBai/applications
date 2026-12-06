#!/usr/bin/env python3
"""分镜生成: 建立视频时间 <-> 历史交易日 的非线性映射。

锚点 = intro结束 + 各事件时刻 + ending开始, 分段线性插值。
事件密集的历史区间自然推进慢, 平淡区间快速掠过。
事件卡为独立图层, 曲线推进不因卡片停留而暂停或跳变。
"""

import json
import logging

log = logging.getLogger("storyboard")

DWELL = {"S": 1.0, "A": 0.5, "B": 0.25}
DWELL_TOP3_S = 1.2   # 最重要 3 个 S 级事件延长停留


def build(events_slots: list, music: dict, summary: dict, cfg: dict) -> dict:
    v = cfg["video"]
    duration = music["duration"]
    intro_end = min(v["intro_duration"], duration * 0.15)
    ending_start = duration - min(v["ending_duration"], duration * 0.15)
    n_days = summary["trading_days"]

    # dwell: |value| 最大的 3 个 S 事件延长
    s_events = [e for e in events_slots if e["level"] == "S"]
    top3 = sorted(s_events, key=lambda e: -abs(e["value"]))[:3]
    slots = []
    for e in events_slots:
        d = DWELL[e["level"]]
        if e in top3:
            d = DWELL_TOP3_S
        slots.append({**e, "dwell": d})

    # 历史锚点
    anchors = [[0.0, 0], [intro_end, 0]]
    for e in slots:
        anchors.append([e["video_time"], e["idx"]])
    anchors.append([ending_start, n_days - 1])
    anchors.append([duration, n_days - 1])
    anchors.sort()

    sb = {
        "duration": duration,
        "fps": v["fps"],
        "intro_end": round(intro_end, 2),
        "ending_start": round(ending_start, 2),
        "n_days": n_days,
        "anchors": anchors,
        "events": slots,
        "summary": summary,
    }
    log.info("分镜: %.1fs, %d 天历史, %d 锚点, %d 事件卡",
             duration, n_days, len(anchors), len(slots))
    return sb


def hist_at(sb: dict, t: float) -> float:
    """视频时刻 t -> 历史交易日索引 (浮点, 分段线性插值)。"""
    a = sb["anchors"]
    if t <= a[0][0]:
        return a[0][1]
    for (t0, i0), (t1, i1) in zip(a, a[1:]):
        if t0 <= t <= t1:
            if t1 == t0:
                return i1
            f = (t - t0) / (t1 - t0)
            return i0 + (i1 - i0) * f
    return a[-1][1]


if __name__ == "__main__":
    import sys
    import os
    import yaml
    sys.path.insert(0, os.path.dirname(__file__))
    logging.basicConfig(level=logging.INFO)
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    from beat_matching import assign
    data = json.load(open(cfg["paths"]["events_verified"], encoding="utf-8"))
    music = json.load(open(cfg["paths"]["music_analysis"], encoding="utf-8"))
    sb = build(assign(data["events"], music, cfg), music,
               data["summary"], cfg)
    with open(cfg["paths"]["storyboard_json"], "w", encoding="utf-8") as f:
        json.dump(sb, f, ensure_ascii=False)
    for t in [0, 5, 30, 60, 90, 99]:
        hi = hist_at(sb, t)
        print(f"t={t:5.1f}s -> 历史第 {hi:9.1f} 天")
    print("分镜已保存", cfg["paths"]["storyboard_json"])

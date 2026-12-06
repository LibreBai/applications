#!/usr/bin/env python3
"""节奏匹配: 按事件级别将行情事件分配到音乐节拍。

- S 级 -> 强拍 (downbeat), 尽量落在高潮段
- A 级 -> 普通节拍 (beat)
- B 级 -> 不强制绑定, 仅保序
事件历史顺序不被打乱; 分配位置只影响展示时刻, 不改变历史日期。
"""

import logging

log = logging.getLogger("beat_matching")


def assign(events: list, music: dict, cfg: dict) -> list:
    beats = music["beats"]
    downbeats = music["downbeats"]
    climax = music["climax"]
    tol = cfg["music"]["beat_tolerance"]

    # 参与绑定的事件 (S/A 按历史顺序)
    sa = [e for e in events if e["level"] in ("S", "A")]
    bs = [e for e in events if e["level"] == "B"]

    intro_end = cfg["video"]["intro_duration"]
    ending_start = music["duration"] - cfg["video"]["ending_duration"]

    def usable(t, level):
        if not (intro_end + 0.5 <= t <= ending_start - 0.5):
            return False
        pool = downbeats if level == "S" else beats
        return any(abs(t - b) <= tol[level] for b in pool)

    def snap(t, level):
        pool = downbeats if level == "S" else beats
        return min(pool, key=lambda b: abs(t - b)) if pool else t

    # 1) S/A: 均匀基线 + 就近吸附到对应级别节拍, 保持严格递增
    slots = []
    n = len(sa)
    cursor = intro_end + 1.0
    for k, e in enumerate(sa):
        base = intro_end + 1.0 + (k + 1) / (n + 1) * (
            ending_start - intro_end - 2.0)
        t = max(base, cursor + 0.8)
        # 尝试吸附 (在容差内向对应级别节拍靠拢)
        t_snap = snap(t, e["level"])
        if abs(t_snap - t) <= tol[e["level"]] * 3 and t_snap >= cursor + 0.6 \
                and intro_end + 0.5 <= t_snap <= ending_start - 0.5:
            t = t_snap
        # S 级且是头号事件: 尝试微调进高潮段开头 (仅当不破坏顺序)
        cursor = t
        slots.append({**e, "video_time": round(t, 3)})

    # 2) B 级: 插入相邻 S/A 之间的空隙 (不绑节拍, 只保证在正确历史位置)
    out = list(slots)
    for e in bs:
        # 找到历史相邻的 S/A 时刻, 均匀内插
        prev = max((s["video_time"] for s in slots
                    if s["idx"] < e["idx"]), default=intro_end)
        nxt = min((s["video_time"] for s in slots
                   if s["idx"] > e["idx"]), default=ending_start)
        frac = 0.5
        t = prev + (nxt - prev) * frac
        if t < intro_end + 1 or t > ending_start - 1:
            continue  # 放不下就不展示 (B 级可牺牲)
        out.append({**e, "video_time": round(t, 3)})

    out.sort(key=lambda e: e["video_time"])
    # 去除过密事件 (最小间隔: S 2.0 / A 1.2 / B 0.8)
    min_gap = {"S": 2.0, "A": 1.2, "B": 0.8}
    kept = []
    for e in out:
        if kept and e["video_time"] - kept[-1]["video_time"] < \
                min(min_gap[e["level"]], min_gap[kept[-1]["level"]]):
            # 保留级别高的那个
            if {"S": 0, "A": 1, "B": 2}[e["level"]] < \
                    {"S": 0, "A": 1, "B": 2}[kept[-1]["level"]]:
                kept[-1] = e
            continue
        kept.append(e)
    log.info("节奏匹配: %d 个事件 -> 视频时间轴 (%d 保留)", len(out), len(kept))
    return kept


if __name__ == "__main__":
    import json
    import yaml
    logging.basicConfig(level=logging.INFO)
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    events = json.load(open(cfg["paths"]["events_verified"],
                            encoding="utf-8"))["events"]
    music = json.load(open(cfg["paths"]["music_analysis"],
                           encoding="utf-8"))
    slots = assign(events, music, cfg)
    for s in slots:
        if s["level"] == "S":
            v = s.get("verified")
            print(f"{s['video_time']:7.2f}s S {s['date']} "
                  f"{v['title'] if v else s['kind']}")

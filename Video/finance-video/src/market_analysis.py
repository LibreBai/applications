#!/usr/bin/env python3
"""行情自动分析: 识别 S/A/B 级行情节点。

多维判定: 单日涨跌 / 5·20·60日累计 / 历史回撤 / 连涨连跌 / 里程碑关口。
阈值全部来自 config/settings.yaml, 同向事件按窗口合并去重。
"""

import csv
import json
import logging

import numpy as np

log = logging.getLogger("market_analysis")


class MarketAnalysis:
    def __init__(self, cfg, rows):
        self.cfg = cfg
        self.an = cfg["analysis"]
        self.dates = [r[0] for r in rows]
        self.close = np.array([r[1] for r in rows], dtype=np.float64)
        self.n = len(rows)

    # ------------------------------------------------------------ 指标
    def compute_indicators(self):
        c = self.close
        self.pct = np.zeros(self.n)
        self.pct[1:] = (c[1:] / c[:-1] - 1) * 100
        # 滚动累计
        def roll_cum(k):
            out = np.zeros(self.n)
            out[k:] = (c[k:] / c[:-k] - 1) * 100
            return out
        self.cum5 = roll_cum(5)
        self.cum20 = roll_cum(20)
        self.cum60 = roll_cum(60)
        # 滚动历史峰与回撤
        peak = np.maximum.accumulate(c)
        self.dd = (c / peak - 1) * 100  # <= 0
        # 历史新高
        self.is_new_high = np.zeros(self.n, dtype=bool)
        self.is_new_high[0] = True
        self.is_new_high[1:] = c[1:] > peak[:-1]
        # 连涨连跌
        up = self.pct > 0
        self.streak = np.zeros(self.n, dtype=int)
        for i in range(1, self.n):
            if up[i] == up[i - 1]:
                self.streak[i] = self.streak[i - 1] + (1 if up[i] else -1)
            else:
                self.streak[i] = 1 if up[i] else -1

    # ------------------------------------------------------------ 识别
    def detect(self):
        self.compute_indicators()
        ev = []
        S, A, B = self.an["S"], self.an["A"], self.an["B"]
        mw = self.an["merge_window_days"]

        # 1) 单日极值
        for i in range(1, self.n):
            p = self.pct[i]
            if abs(p) >= S["daily_pct"]:
                ev.append(self._mk(i, "S", "单日暴涨" if p > 0 else "单日暴跌", p))
            elif abs(p) >= A["daily_pct"]:
                ev.append(self._mk(i, "A", "单日大涨" if p > 0 else "单日大跌", p))
            elif abs(p) >= B["daily_pct"]:
                ev.append(self._mk(i, "B", "上涨" if p > 0 else "下跌", p))

        # 2) 区间累计 (60日 S / 20日 A / 5日 B)
        for i in range(60, self.n):
            v = self.cum60[i]
            if abs(v) >= S["window_pct_60"]:
                ev.append(self._mk(i, "S", "60日急涨" if v > 0 else "60日急跌", v))
        for i in range(20, self.n):
            v = self.cum20[i]
            if abs(v) >= A["window_pct_20"]:
                ev.append(self._mk(i, "A", "20日大涨" if v > 0 else "20日大跌", v))
        for i in range(5, self.n):
            v = self.cum5[i]
            if abs(v) >= B["window_pct_5"]:
                ev.append(self._mk(i, "B", "短线冲高" if v > 0 else "短线回落", v))

        # 3) 熊市/牛市区间: 重大回撤的谷底 (相邻峰 -> 谷)
        peak_i = 0
        for i in range(1, self.n):
            if self.close[i] >= self.close[peak_i]:
                peak_i = i
            d = self.dd[i]
            if d <= -S["drawdown"] and self._is_local_trough(i):
                ev.append(self._mk(i, "S", "深度回撤谷底", d,
                                   extra={"peak_date": self.dates[peak_i],
                                          "drawdown_pct": round(d, 1)}))
            elif d <= -A["drawdown"] and self._is_local_trough(i):
                ev.append(self._mk(i, "A", "阶段回撤谷底", d,
                                   extra={"peak_date": self.dates[peak_i],
                                          "drawdown_pct": round(d, 1)}))

        # 4) 里程碑关口首次突破 (S级新高)
        for m in self.cfg["index"]["milestones"]:
            idx = np.argmax(self.close >= m) if (self.close >= m).any() else None
            if idx is not None and idx > 0:
                ev.append(self._mk(idx, "S", f"首次突破 {m:,} 点",
                                   (self.close[idx] / self.close[idx - 1] - 1) * 100,
                                   extra={"milestone": m}))

        # 5) 连涨连跌
        k = self.an["streak_days"]
        for i in range(self.n):
            if abs(self.streak[i]) >= k:
                ev.append(self._mk(i, "B",
                                   f"连续{k}日上涨" if self.streak[i] > 0
                                   else f"连续{k}日下跌",
                                   float(self.streak[i])))

        # 3.5) 同一轮熊市 (相同 peak_date) 的谷底只保留最深的一个
        trough_groups = {}
        for e in ev:
            if "drawdown_pct" in e:
                key = e["peak_date"]
                if key not in trough_groups or \
                        e["drawdown_pct"] < trough_groups[key]["drawdown_pct"]:
                    trough_groups[key] = e
        dropped = {id(e) for e in ev
                   if "drawdown_pct" in e
                   and id(e) != id(trough_groups[e["peak_date"]])}
        ev = [e for e in ev if id(e) not in dropped]

        return self._merge_dedup(ev, mw)

    def _is_local_trough(self, i, w=20):
        """谷底判定: 前后 w 日内不再创新低。"""
        lo = max(0, i - w)
        hi = min(self.n, i + w)
        return self.close[i] == self.close[lo:hi].min()

    def _mk(self, i, level, kind, value, extra=None):
        return {"idx": int(i), "date": self.dates[i], "level": level,
                "kind": kind, "value": round(float(value), 2),
                "close": round(float(self.close[i]), 2),
                "cum_from_start": round(
                    (self.close[i] / self.close[0] - 1) * 100, 1),
                **(extra or {})}

    # ------------------------------------------------------------ 合并去重
    def _merge_dedup(self, events, window):
        """同级别+同方向事件在 window 日内合并保留 |value| 最大者;
        高级别事件周围 window 日内抑制低级别事件。"""
        events.sort(key=lambda e: e["idx"])
        rank = {"S": 0, "A": 1, "B": 2}
        kept = []
        for e in events:
            suppressed = False
            for k in kept:
                gap = abs(e["idx"] - k["idx"])
                if gap > window:
                    continue
                same_dir = (e["value"] > 0) == (k["value"] > 0)
                if rank[e["level"]] < rank[k["level"]]:
                    # 新事件级别更高: 只有同向时替换, 否则共存
                    if same_dir and e["kind"] not in ("里程碑",) and \
                            "milestone" not in e and "drawdown_pct" not in e:
                        kept.remove(k)
                    continue
                if gap <= window // 2 and same_dir and rank[e["level"]] >= rank[k["level"]]:
                    suppressed = True  # 低级别被高级别吞并
                    break
                if same_dir and abs(e["value"]) <= abs(k["value"]) and \
                        e["kind"] == k["kind"]:
                    suppressed = True
                    break
            if not suppressed:
                kept.append(e)
        # 数量上限 (里程碑关口事件优先保留)
        for level, cap in self.an["max_events"].items():
            pool = [e for e in kept if e["level"] == level]
            pool.sort(key=lambda e: ("milestone" not in e, -abs(e["value"])))
            drop = {id(e) for e in pool[cap:]}
            kept = [e for e in kept if id(e) not in drop]
        kept.sort(key=lambda e: e["idx"])
        return kept

    # ------------------------------------------------------------ 统计
    def summary(self):
        years = {}
        for i, d in enumerate(self.dates):
            years.setdefault(d[:4], []).append(self.close[i])
        annual = {y: round((v[-1] / v[0] - 1) * 100, 1)
                  for y, v in sorted(years.items())}
        max_dd_end = int(np.argmin(self.dd))
        peak_i = int(np.argmax(self.close[:max_dd_end + 1])) if max_dd_end else 0
        return {
            "trading_days": self.n,
            "first": self.dates[0], "last": self.dates[-1],
            "start_close": float(self.close[0]),
            "last_close": float(self.close[-1]),
            "total_return_pct": round((self.close[-1] / self.close[0] - 1) * 100, 1),
            "all_time_high": round(float(self.close.max()), 2),
            "all_time_high_date": self.dates[int(np.argmax(self.close))],
            "max_drawdown_pct": round(float(self.dd[max_dd_end]), 1),
            "max_drawdown_peak": self.dates[peak_i],
            "max_drawdown_trough": self.dates[max_dd_end],
            "best_day": {"date": self.dates[int(np.argmax(self.pct))],
                         "pct": round(float(self.pct.max()), 2)},
            "worst_day": {"date": self.dates[int(np.argmin(self.pct))],
                          "pct": round(float(self.pct.min()), 2)},
            "annual_returns": annual,
        }


if __name__ == "__main__":
    import yaml
    logging.basicConfig(level=logging.INFO)
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    rows = [(r["date"], float(r["close"]))
            for r in csv.DictReader(open(cfg["paths"]["market_csv"]))]
    ma = MarketAnalysis(cfg, rows)
    events = ma.detect()
    out = {"summary": ma.summary(), "events": events}
    with open(cfg["paths"]["events_json"], "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    from collections import Counter
    print("事件数:", Counter(e["level"] for e in events))
    print("摘要:", json.dumps(ma.summary(), ensure_ascii=False,
                              indent=1)[:600])
    for e in events:
        if e["level"] == "S":
            print(f"S | {e['date']} | {e['kind']} | {e['value']}%")

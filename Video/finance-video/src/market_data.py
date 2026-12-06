#!/usr/bin/env python3
"""行情数据采集模块: 多源获取 -> 校验 -> 缓存。

- FRED (圣路易斯联储) 为主源: NASDAQCOM 序列, 1971-02-05 起, 仅收盘价
- yfinance / stooq 备选 (OHLCV), 失败自动降级
- 不伪造/插值任何行情; 缺失区间如实记录在 meta.json
"""

import csv
import io
import json
import logging
import os
import time
import urllib.request

log = logging.getLogger("market_data")


class MarketData:
    def __init__(self, cfg):
        self.cfg = cfg
        self.net = cfg["network"]

    # ------------------------------------------------------------ 基础请求
    def _get(self, url: str) -> bytes:
        """优先 curl 子进程 (对慢速大文件更稳), 失败回退 urllib。"""
        import subprocess
        last_err = None
        for attempt in range(self.net["retries"]):
            try:
                out = subprocess.run(
                    ["curl", "-s", "--http1.1", "--max-time", "120", "-L",
                     "--retry", "3", "--retry-delay", "2", "--retry-all-errors",
                     "-A", "Mozilla/5.0 finance-video/1.0", url],
                    capture_output=True, timeout=150, check=True)
                if len(out.stdout) > 1000:
                    return out.stdout
                raise ConnectionError(f"响应过短: {len(out.stdout)}B")
            except Exception as e:  # noqa: BLE001
                last_err = e
                log.warning("curl 失败(%s/%s): %s",
                            attempt + 1, self.net["retries"], e)
                time.sleep(self.net["retry_backoff"])
        # urllib 回退
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0 finance-video/1.0"})
            with urllib.request.urlopen(
                    req, timeout=self.net["timeout_seconds"]) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            raise ConnectionError(f"数据源不可达: {url} ({last_err} / {e})")

    # ------------------------------------------------------------ 各数据源
    def fetch_fred(self):
        """FRED NASDAQCOM: date,close。'.' 表示缺失, 如实剔除。"""
        raw = self._get(self.cfg["data_sources"][0]["url"]).decode()
        rows, missing = [], 0
        for r in csv.DictReader(io.StringIO(raw)):
            v = r["NASDAQCOM"]
            if v in (".", "", None):
                missing += 1
                continue
            rows.append((r["observation_date"], float(v)))
        return rows, {"missing_observations": missing}

    def fetch_yfinance(self):
        import yfinance as yf  # 延迟导入, 可选依赖
        df = yf.download(self.cfg["data_sources"][1]["ticker"],
                         period="max", progress=False)
        if df.empty:
            raise ConnectionError("yfinance 返回空数据 (可能限流)")
        rows = []
        for date, row in df.iterrows():
            close = row[("Close", "^IXIC")]
            rows.append((date.strftime("%Y-%m-%d"), float(close)))
        return rows, {"columns": "OHLCV 可用 (本版仅用收盘)"}

    def fetch_stooq(self):
        raw = self._get(self.cfg["data_sources"][2]["url"]).decode()
        if "Date" not in raw[:200]:
            raise ConnectionError("stooq 返回非 CSV (JS 验证页)")
        rows = []
        for r in csv.DictReader(io.StringIO(raw)):
            rows.append((r["Date"], float(r["Close"])))
        return rows, {}

    # ------------------------------------------------------------ 校验
    @staticmethod
    def validate(rows):
        """连续性/空值/重复/异常检查, 返回问题列表。"""
        issues = []
        dates = [r[0] for r in rows]
        if len(set(dates)) != len(dates):
            issues.append("存在重复日期记录")
        import datetime as dt
        ds = [dt.date.fromisoformat(d) for d in dates]
        big_gaps = [(str(a), str(b)) for a, b in zip(ds, ds[1:])
                    if (b - a).days > 31]
        if big_gaps:
            issues.append(f"存在超过31天的日历间隔 {len(big_gaps)} 处: "
                          f"{big_gaps[:3]}")
        zero_or_neg = [d for d, v in rows if v <= 0]
        if zero_or_neg:
            issues.append(f"非正价格 {len(zero_or_neg)} 条")
        # 单日异常: |pct| > 30% (纳斯达克历史最大单日约 +12%/−12%)
        outlier = []
        for i in range(1, len(rows)):
            pct = abs(rows[i][1] / rows[i - 1][1] - 1) * 100
            if pct > 30:
                outlier.append((rows[i][0], round(pct, 1)))
        if outlier:
            issues.append(f"疑似异常单日跳动 {outlier[:5]}")
        return issues

    # ------------------------------------------------------------ 主流程
    def acquire(self):
        """按优先级取数, 校验后写缓存与元数据。"""
        p = self.cfg["paths"]
        if os.path.exists(p["market_csv"]):
            log.info("使用缓存 %s (删除可强制重取)", p["market_csv"])
            return self._load_cache()

        errors = {}
        for name, fn in (("fred", self.fetch_fred),
                         ("yfinance", self.fetch_yfinance),
                         ("stooq", self.fetch_stooq)):
            try:
                rows, extra = fn()
                log.info("%s 返回 %d 条", name, len(rows))
                if len(rows) < 1000:
                    raise ConnectionError(f"{name} 数据量不足: {len(rows)}")
                issues = self.validate(rows)
                for msg in issues:
                    log.warning("校验: %s", msg)
                meta = {
                    "source": name, "rows": len(rows),
                    "coverage": [rows[0][0], rows[-1][0]],
                    "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "validation_issues": issues, **extra,
                }
                self._save(rows, meta)
                return rows, meta
            except Exception as e:  # noqa: BLE001
                errors[name] = str(e)
                log.warning("数据源 %s 失败: %s", name, e)
        raise RuntimeError(f"所有数据源失败: {errors}")

    def _save(self, rows, meta):
        p = self.cfg["paths"]
        os.makedirs(os.path.dirname(p["market_csv"]), exist_ok=True)
        with open(p["market_csv"], "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["date", "close"])
            w.writerows(rows)
        with open(p["market_meta"], "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        log.info("已缓存 %d 条 -> %s (来源 %s)",
                 len(rows), p["market_csv"], meta["source"])

    def _load_cache(self):
        p = self.cfg["paths"]
        with open(p["market_csv"], encoding="utf-8") as f:
            rows = [(r["date"], float(r["close"]))
                    for r in csv.DictReader(f)]
        with open(p["market_meta"], encoding="utf-8") as f:
            meta = json.load(f)
        return rows, meta


if __name__ == "__main__":
    import yaml
    logging.basicConfig(level=logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    rows, meta = MarketData(cfg).acquire()
    print(f"覆盖 {meta['coverage']}, {meta['rows']} 个交易日, 来源 {meta['source']}")

#!/usr/bin/env python3
"""行情图表渲染器: log Y 轴 + 列增量聚合 + 事件卡叠加。

14067 个交易日聚合为 ~912 像素列 (每列 min/max), 已画列进缓存层,
每帧只补新列 + 叠加动态元素, 保证 30fps 流水线渲染性能。
"""

import json
import logging
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from storyboard import hist_at

log = logging.getLogger("chart_renderer")


def lerp(c1, c2, a):
    return tuple(int(c1[i] + (c2[i] - c1[i]) * a) for i in range(3))


def fade(t, start, dur):
    x = max(0.0, min(1.0, (t - start) / dur))
    return x * x * (3 - 2 * x)


def draw_mixed(d, x, y, parts, fill, anchor="l"):
    total = sum(d.textlength(txt, font=f) for txt, f in parts)
    cx = x - total if anchor[0] == "r" else \
        x - total / 2 if anchor[0] == "m" else x
    baseline = y + max(f.getmetrics()[0] for _, f in parts)
    for txt, f in parts:
        d.text((cx, baseline), txt, font=f, fill=fill, anchor="ls")
        cx += d.textlength(txt, font=f)


def fit_text(draw, text, font, max_width):
    """按像素宽度裁切单行文字，避免超出卡片边界。"""
    text = str(text)
    if draw.textlength(text, font=font) <= max_width:
        return text
    suffix = "…"
    while text and draw.textlength(text + suffix, font=font) > max_width:
        text = text[:-1]
    return text + suffix if text else suffix


class ChartRenderer:
    def __init__(self, cfg, style, rows, sb, dates):
        self.cfg, self.style, self.sb = cfg, style, sb
        self.dates, self.close = dates, np.array([r[1] for r in rows])
        self.n = len(rows)
        ly = style["layout"]
        self.W, self.H = cfg["video"]["width"], cfg["video"]["height"]
        self.PADX = ly["pad_x"]
        self.T, self.B = ly["chart_top"], ly["chart_bottom"]
        self.chart_w = self.W - 2 * self.PADX
        self._fonts()
        self._columns()
        self.bg = self._build_bg()
        self.intro_bg = self._build_intro_bg()
        self.lines = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        self.drawn_col = -1

    # ------------------------------------------------字体
    def _cjk(self, size):
        p = self.style["fonts"]["cjk_bold"]
        for idx in range(8):
            try:
                f = ImageFont.truetype(p, size, index=idx)
                if "SC" in f.getname()[0]:
                    return f
            except OSError:
                break
        return ImageFont.truetype(p, size)

    def _fonts(self):
        fs = self.style["fonts"]
        z = fs["sizes"]
        self.f_title = self._cjk(z["title"])
        self.f_label = self._cjk(z["label"])
        self.f_small = self._cjk(z["small"])
        self.f_card = self._cjk(z["card_title"])
        self.f_body = self._cjk(z["card_body"])
        self.f_num = ImageFont.truetype(fs["mono_bold"], z.get("big_number", 100))
        self.f_num_m = ImageFont.truetype(fs["mono_bold"], z.get("badge", 50))
        self.f_num_s = ImageFont.truetype(fs["mono_bold"], z["label"])
        self.f_axis = ImageFont.truetype(fs["mono_bold"], z["axis"])

    # ------------------------------------------------坐标
    def py(self, price):
        lo = math.log10(self.close.min())
        hi = math.log10(self.close.max())
        y = self.B - (math.log10(max(price, 1)) - lo) / (hi - lo) * (
            self.B - self.T)
        return min(self.B, max(self.T, y))

    def px(self, idx):
        return self.PADX + idx / self.n * self.chart_w

    # ------------------------------------------------列聚合
    def _columns(self):
        st = self.style
        up, down = tuple(st["up"]), tuple(st["down"])
        bg = tuple(st["background"])
        ncol = self.chart_w
        cols = []
        for k in range(ncol):
            i0 = int(k * self.n / ncol)
            i1 = max(i0 + 1, int((k + 1) * self.n / ncol))
            seg = self.close[i0:i1]
            pct = (seg[-1] / seg[0] - 1) * 100
            base = up if pct >= 0 else down
            k_intensity = 0.55 + 0.45 * min(1.0, abs(pct) / 12)
            cols.append({
                "x": self.PADX + k,
                "ylo": self.py(seg.min()), "yhi": self.py(seg.max()),
                "ylast": self.py(seg[-1]),
                "col": lerp(bg, base, k_intensity),
            })
        self.cols = cols

    # ------------------------------------------------静态层
    def _build_bg(self):
        st = self.style
        bg, grid, glabel = (tuple(st["background"]), tuple(st["grid"]),
                            tuple(st["grid_label"]))
        img = Image.new("RGB", (self.W, self.H), bg)
        d = ImageDraw.Draw(img)
        ly = self.style["layout"]
        # 顶部渐晕
        for y in range(320):
            d.line([(0, y), (self.W, y)],
                   fill=lerp(bg, (24, 26, 34), 0.5 * (1 - y / 320)))
        # log Y 网格: 100/200/500/1000/.../20000 (刻度放图区内侧, 避免左缘裁切)
        for m in (100, 200, 500, 1000, 2000, 5000, 10000, 20000):
            y = self.py(m)
            d.line([(self.PADX, y), (self.W - self.PADX, y)],
                   fill=grid, width=2)
            d.text((self.PADX + 14, y - 20), f"{m:,}", font=self.f_axis,
                   fill=glabel)
        # 年代竖线 (每10年)
        for year in range(1975, 2030, 10):
            i = next((k for k, dt in enumerate(self.dates)
                      if dt >= f"{year}-01-01"), None)
            if i:
                x = int(self.px(i))
                d.line([(x, self.T), (x, self.B)], fill=grid, width=1)
                d.text((x, self.B - 24), str(year), font=self.f_axis,
                       fill=glabel, anchor="ma")
        # 里程碑水平金线
        for m in self.cfg["index"]["milestones"]:
            if self.close.min() < m < self.close.max():
                y = self.py(m)
                for sx in range(self.PADX, self.W - self.PADX, 30):
                    d.line([(sx, y), (min(sx + 16, self.W - self.PADX), y)],
                           fill=(255, 197, 61, 60), width=1)
        # 固定文字
        fg, dim = tuple(st["text"]), tuple(st["text_dim"])
        d.text((self.PADX, ly["header_top"]), "纳斯达克综合指数",
               font=self.f_title, fill=fg)
        d.text((self.PADX, ly["header_top"] + 108),
               "IXIC · 1971 → 2026 · 对数坐标", font=self.f_small, fill=dim)
        d.text((self.W / 2, ly["footer_y"]),
               "数据来源 FRED NASDAQCOM  ·  历史收盘价  ·  事件来源已核实",
               font=self.f_small, fill=(92, 100, 112), anchor="ma")
        d.line([(self.PADX, self.T), (self.W - self.PADX, self.T)],
               fill=lerp(bg, fg, 0.25), width=2)
        return img

    def _build_intro_bg(self):
        """片头使用独立的编辑式标题页，避免与主体行情 HUD 重叠。"""
        bg = tuple(self.style["background"])
        img = Image.new("RGB", (self.W, self.H), bg)
        d = ImageDraw.Draw(img)
        accent = tuple(self.style["gold"])
        dim = tuple(self.style["text_dim"])
        # 柔和的上方光晕和细分隔线建立层次，不提前展示行情曲线。
        for y in range(520):
            strength = 0.18 * (1 - y / 520)
            d.line([(0, y), (self.W, y)], fill=lerp(bg, (30, 34, 44), strength))
        d.line([(self.PADX, 470), (self.W - self.PADX, 470)],
               fill=lerp(bg, accent, 0.45), width=2)
        d.line([(self.PADX, 1450), (self.W - self.PADX, 1450)],
               fill=lerp(bg, dim, 0.22), width=1)
        # 低对比度边缘刻度呼应金融图表，同时保持标题页干净。
        for x in range(self.PADX, self.W - self.PADX + 1, 72):
            d.line([(x, 1442), (x, 1458)], fill=lerp(bg, dim, 0.28), width=1)
        return img

    # ------------------------------------------------曲线增量绘制
    def _draw_columns(self, upto_idx: float):
        """把 [drawn_col+1, 当前列] 的列画进缓存层 (三层辉光)。"""
        st = self.style["glow"]
        ncol = len(self.cols)
        cur_col = min(ncol - 1, int(upto_idx / self.n * ncol))
        if cur_col <= self.drawn_col:
            return
        d = ImageDraw.Draw(self.lines)
        wts, als = st["line_widths"], st["line_alphas"]
        for k in range(self.drawn_col + 1, cur_col + 1):
            c = self.cols[k]
            for wdt, al in zip(wts, als):
                d.line([(c["x"], c["ylo"]), (c["x"], c["yhi"])],
                       fill=c["col"] + (al,), width=wdt)
        self.drawn_col = cur_col

    def _restore_columns(self):
        """结尾阶段需要完整曲线: 一次性画满。"""
        self._draw_columns(self.n)

    # ------------------------------------------------帧合成
    def frame(self, t: float) -> Image.Image:
        sb = self.sb
        canvas = self.bg.copy()
        d = ImageDraw.Draw(canvas, "RGBA")

        if t < sb["intro_end"]:                      # ---- 开场
            canvas = self.intro_bg.copy()
            d = ImageDraw.Draw(canvas, "RGBA")
            self._intro(d, t)
            return canvas

        idx = hist_at(sb, t)
        self._draw_columns(idx)
        canvas.paste(self.lines, (0, 0), self.lines)

        if t >= sb["ending_start"]:                  # ---- 结尾
            self._ending(d, t)
            return canvas

        self._header(d, t, idx)                      # ---- 主体
        self._head_glow(canvas, d, idx)
        self._event_cards(d, t)
        alpha = min(1.0, (sb["ending_start"] + 1.0 - t))  # 收尾过渡
        return canvas if alpha >= 1 else self._dim(canvas, alpha)

    @staticmethod
    def _dim(canvas, alpha):
        arr = np.asarray(canvas).astype(np.int16)
        return Image.fromarray((arr * alpha).astype(np.uint8))

    # ------------------------------------------------开场
    def _intro(self, d, t):
        bg = tuple(self.style["background"])
        fg = tuple(self.style["text"])
        dim = tuple(self.style["text_dim"])
        gold = tuple(self.style["gold"])
        a1 = fade(t, 0.35, 0.9)
        a2 = fade(t, 1.0, 1.0)
        a3 = fade(t, 1.8, 0.9)
        a4 = fade(t, 2.7, 0.8)
        if a1 > 0:
            d.text((self.W / 2, 580), "MARKET HISTORY  /  01",
                   font=self.f_small, fill=lerp(bg, gold, a1), anchor="ma")
        if a2 > 0:
            d.text((self.W / 2, 700), "纳斯达克综合指数",
                   font=self.f_title, fill=lerp(bg, fg, a2), anchor="ma")
        if a3 > 0:
            d.text((self.W / 2, 815), "科技市场的 55 年起伏与跃迁",
                   font=self.f_label, fill=lerp(bg, dim, a3), anchor="ma")
        if a4 > 0:
            metrics = [("1971—2026", "历史跨度"),
                       ("55 年", "市场演变"),
                       (f"{self.n:,}", "交易日数据")]
            centers = (self.W * 0.24, self.W * 0.50, self.W * 0.76)
            for x, (value, label) in zip(centers, metrics):
                d.text((x, 1080), value, font=self.f_num_m,
                       fill=lerp(bg, fg, a4), anchor="mm")
                d.text((x, 1140), label, font=self.f_small,
                       fill=lerp(bg, dim, a4), anchor="mm")
            d.text((self.W / 2, 1515),
                   "NASDAQ COMPOSITE     ·     IXIC     ·     LOG SCALE",
                   font=self.f_small, fill=lerp(bg, dim, a4), anchor="ma")
            d.text((self.W / 2, 1790),
                   "数据来源 FRED NASDAQCOM  ·  历史收盘价  ·  事件来源已核实",
                   font=self.f_small, fill=lerp(bg, dim, a4 * 0.72), anchor="ma")

    # ------------------------------------------------顶部信息
    def _header(self, d, t, idx):
        st = self.style
        fg, dim = tuple(st["text"]), tuple(st["text_dim"])
        i0 = int(idx)
        i1 = min(self.n - 1, i0 + 1)
        f = idx - i0
        price = self.close[i0] * (1 - f) + self.close[i1] * f
        date = self.dates[min(self.n - 1, i0 + int(f > 0.999))]
        cum = (price / 100 - 1) * 100
        d.text((self.PADX, 200), f"{price:9,.2f}", font=self.f_num, fill=fg)
        draw_mixed(d, self.PADX, 350, [(date, self.f_num_s)],
                   dim, anchor="l")
        # 累计涨跌 badge (右上)
        col = tuple(st["up"]) if cum >= 0 else tuple(st["down"])
        label = f"{'▲' if cum >= 0 else '▼'} {abs(cum):,.1f}%"
        tw = d.textlength(label, font=self.f_label)
        bw = tw + 60
        cx = self.W - self.PADX - 12 - bw / 2
        d.rounded_rectangle([cx - bw / 2, 230, cx + bw / 2, 294], radius=14,
                            fill=lerp(tuple(st["background"]), col, 0.28),
                            outline=col, width=3)
        d.text((cx, 262), label, font=self.f_label, fill=col, anchor="mm")
        # 近期动量小字
        i60 = max(0, i0 - 60)
        m60 = (self.close[i0] / self.close[i60] - 1) * 100
        m_col = tuple(st["up"]) if m60 >= 0 else tuple(st["down"])
        draw_mixed(d, self.W - self.PADX - 12, 350,
                   [("近60日 ", self.f_small),
                    (f"{m60:+.1f}%", self.f_num_s)], m_col, anchor="r")

    def _head_glow(self, canvas, d, idx):
        """曲线头部光点 (log 坐标)。"""
        ncol = len(self.cols)
        k = min(ncol - 1, int(idx / self.n * ncol))
        c = self.cols[k]
        pulse = 0.85 + 0.15 * math.sin(idx * 0.35)
        sz = int(self.style["glow"]["head_sprite_size"] * pulse)
        col = c["col"]
        s = 72
        yy, xx = np.mgrid[0:s, 0:s]
        dist = np.hypot(xx - s / 2, yy - s / 2) / (s / 2)
        alpha = (np.clip(1.3 - dist * 1.3, 0, 1) ** 2.2 * 235).astype(np.uint8)
        arr = np.zeros((s, s, 4), np.uint8)
        arr[..., 0], arr[..., 1], arr[..., 2] = col
        arr[..., 3] = alpha
        spr = Image.fromarray(arr).resize((sz, sz))
        x, y = c["x"], c["ylast"]
        canvas.paste(spr, (int(x - sz / 2), int(y - sz / 2)), spr)
        d.ellipse([x - 6, y - 6, x + 6, y + 6], fill=(255, 255, 255))

    # ------------------------------------------------事件卡
    def _event_cards(self, d, t):
        st = self.style
        bg = tuple(st["background"])
        for e in self.sb["events"]:
            vt, dw = e["video_time"], e["dwell"]
            if not (vt <= t <= vt + dw + 0.3):
                continue
            a_in = fade(t, vt, 0.15)
            a_out = 1.0 if t < vt + dw else \
                max(0.0, 1 - (t - vt - dw) / 0.2)
            alpha = min(a_in, a_out)
            if alpha <= 0:
                continue
            v = e.get("verified")
            if e["level"] == "S":
                self._card_s(d, e, v, alpha, bg)
            elif e["level"] == "A":
                self._card_a(d, e, v, alpha, bg)
            else:
                self._tag_b(d, e, alpha, bg)

    def _card_s(self, d, e, v, a, bg):
        fg = tuple(self.style["text"])
        dim = tuple(self.style["text_dim"])
        gold = tuple(self.style["gold"])
        title = v["title"] if v else e["kind"]
        desc = (v["description"] if v else
                f"{e['kind']} {e['value']:+.1f}%")
        title = fit_text(d, title, self.f_card, self.W - 220)
        desc = fit_text(d, desc, self.f_body, self.W - 220)
        pct = e["value"]
        pcol = tuple(self.style["up"]) if pct >= 0 else tuple(self.style["down"])
        y0 = 760
        d.rounded_rectangle([70, y0, self.W - 70, y0 + 330], radius=22,
                            fill=(10, 11, 15, 232),
                            outline=lerp(bg, gold, a), width=2)
        d.text((110, y0 + 28), e["date"], font=self.f_num_m,
               fill=lerp(bg, gold, a))
        d.text((110, y0 + 100), title, font=self.f_card,
               fill=lerp(bg, fg, a))
        d.text((110, y0 + 168), desc, font=self.f_body,
               fill=lerp(bg, dim, a))
        label = f"{pct:+.1f}%" + ("  回撤" if "drawdown" in e or
                                  e["kind"].endswith("谷底") else "")
        d.rounded_rectangle([110, y0 + 236, 470, y0 + 300], radius=12,
                            fill=lerp(bg, pcol, 0.3 * a),
                            outline=lerp(bg, pcol, a), width=2)
        d.text((290, y0 + 268), label, font=self.f_label,
               fill=lerp(bg, pcol, a), anchor="mm")

    def _card_a(self, d, e, v, a, bg):
        fg = tuple(self.style["text"])
        dim = tuple(self.style["text_dim"])
        title = v["title"] if v else e["kind"]
        title = fit_text(d, title, self.f_body, self.W - 300)
        y0 = 830
        d.rounded_rectangle([110, y0, self.W - 110, y0 + 190], radius=18,
                            fill=(10, 11, 15, 225),
                            outline=(60, 66, 78, int(255 * a)), width=2)
        d.text((150, y0 + 20), e["date"], font=self.f_num_s,
               fill=lerp(bg, dim, a))
        d.text((150, y0 + 64), title, font=self.f_body,
               fill=lerp(bg, fg, a))
        pct = e["value"]
        pcol = tuple(self.style["up"]) if pct >= 0 else tuple(self.style["down"])
        d.text((150, y0 + 120), f"{pct:+.1f}%", font=self.f_num_m,
               fill=lerp(bg, pcol, a))

    def _tag_b(self, d, e, a, bg):
        dim = tuple(self.style["text_dim"])
        label = f"{e['date'][2:]}  {e['kind']} {e['value']:+.1f}%"
        d.rounded_rectangle([self.PADX, self.T + 16,
                             self.PADX + 420, self.T + 62], radius=12,
                            fill=(16, 18, 24, 220))
        d.text((self.PADX + 24, self.T + 39), label, font=self.f_small,
               fill=lerp(bg, dim, a), anchor="lm")

    # ------------------------------------------------结尾
    def _ending(self, d, t):
        sb = self.sb
        s = sb["summary"]
        t_in = t - sb["ending_start"]
        st = self.style
        bg, fg, dim = (tuple(st["background"]), tuple(st["text"]),
                       tuple(st["text_dim"]))
        gold = tuple(st["gold"])
        a0 = fade(t_in, 0.3, 0.8)
        if a0 <= 0:
            return
        pw, ph = 880, 560
        x0, y0 = (self.W - pw) / 2, self.T + 330  # 下移避开 2000 年峰顶
        d.rounded_rectangle([x0, y0, x0 + pw, y0 + ph], radius=24,
                            fill=(10, 11, 15, 238),
                            outline=lerp(bg, gold, a0), width=2)
        d.text((self.W / 2, y0 + 56), "55 年 · 一部科技史",
               font=self.f_card, fill=lerp(bg, gold, a0), anchor="ma")
        rows = [
            ([("1971 起点 ", self.f_small), ("100.00", self.f_num_m)],
             [(s["first"], self.f_num_s)], fg),
            ([("2026 最新 ", self.f_small),
              (f"{s['last_close']:,.2f}", self.f_num_m)],
             [(s["last"], self.f_num_s)], fg),
            ([("累计涨幅 ", self.f_small),
              (f"+{s['total_return_pct']:,.1f}%", self.f_num_m)],
             [("238", self.f_num_s), (" 倍", self.f_small)],
             tuple(st["up"])),
            ([("历史最高 ", self.f_small),
              (f"{s['all_time_high']:,.2f}", self.f_num_m)],
             [(s["all_time_high_date"], self.f_num_s)], gold),
            ([("最深回撤 ", self.f_small),
              (f"{s['max_drawdown_pct']}%", self.f_num_m)],
             [(f"{s['max_drawdown_peak'][:7]} → "
               f"{s['max_drawdown_trough'][:7]}", self.f_num_s)],
             tuple(st["down"])),
        ]
        for k, (big, small, col) in enumerate(rows):
            aa = fade(t_in, 1.0 + k * 0.45, 0.6)
            if aa <= 0:
                continue
            yy = y0 + 140 + k * 80
            draw_mixed(d, x0 + 70, yy, big, lerp(bg, col, aa), anchor="lm")
            draw_mixed(d, x0 + pw - 70, yy, small,
                       lerp(bg, dim, aa), anchor="rm")


def load_style(path="config/style.yaml"):
    """读取 style.yaml 并扁平化 (style 节合并到顶层)。"""
    import yaml
    raw = yaml.safe_load(open(path, encoding="utf-8"))
    flat = dict(raw.get("style", {}))
    for k in ("fonts", "layout", "glow"):
        flat[k] = raw.get(k, {})
    return flat


if __name__ == "__main__":
    import sys
    import os
    import csv
    import yaml
    sys.path.insert(0, os.path.dirname(__file__))
    logging.basicConfig(level=logging.INFO)
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    style = load_style()
    rows = [(r["date"], float(r["close"]))
            for r in csv.DictReader(open(cfg["paths"]["market_csv"]))]
    sb = json.load(open(cfg["paths"]["storyboard_json"], encoding="utf-8"))
    r = ChartRenderer(cfg, style, rows, sb, [x[0] for x in rows])
    for t in (2.0, 9.5, 30.0, 60.0, 88.9, 95.0):
        r.frame(t).save(f"output/preview_{int(t*10):04d}.jpg", quality=88)
    print("预览帧已输出 output/")

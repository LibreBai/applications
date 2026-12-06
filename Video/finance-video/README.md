# finance-video — 财经历史行情音乐动画视频生成器

输入一个财经主题和一段背景音乐，自动生成一部**真实数据驱动、事件经核实、
音乐节奏协调**的竖屏行情历史动画视频。

第一部样片: **《纳斯达克综合指数：1971 → 2026 的 55 年》**
(`output/nasdaq_history.mp4`, 1080×1920, 30fps, 100s)

## 效果

- 真实行情: FRED 圣路易斯联储 NASDAQCOM 序列, 1971-02-05 (100 点) 至今
  14,067 个交易日, 对数坐标发光曲线
- 行情分析: 自动识别 S/A/B 三级节点 (滞胀谷底、互联网泡沫、金融危机、
  新冠崩盘、破千/两万点里程碑…), 阈值全部配置化
- 事件核实: 重大事件经公开资料核实 (Wikipedia/FRED/媒体报道), 含来源,
  未核实节点如实标注"待核实", 绝不虚构
- 音乐驱动: 分析 BPM/节拍/强拍/高潮段, S 级事件对齐强拍、重要行情落在
  音乐高潮; 事件密集区曲线推进慢、平淡年代快速掠过
- 自动分镜: 视频时间轴与历史时间轴非线性映射, 音画时长严格对齐

## 安装

```bash
python3 -m venv .venv --system-site-packages
.venv/bin/pip install -r requirements.txt   # 建议配置国内镜像源
```

## 使用

```bash
# 1. 放入背景音乐 (可选; 无则自动合成节拍音轨)
cp /path/to/PASSO\ FUNK.mp3 audio/

# 2. 一键生成
.venv/bin/python main.py            # 全流程 (各阶段带缓存, 可断点续跑)
.venv/bin/python main.py --fresh    # 清空缓存重来
.venv/bin/python main.py --stage render   # 只重跑渲染
```

产物:

| 文件 | 说明 |
|---|---|
| `output/nasdaq_history.mp4` | 成片 (H.264+AAC) |
| `data/market/ixic_daily.csv` + `meta.json` | 行情数据与来源元数据 |
| `data/events/events_verified.json` | 行情节点 + 核实历史事件 |
| `data/cache/music_analysis.json` | 音乐节拍分析 |
| `data/cache/storyboard.json` | 分镜 (非线性时间映射 + 事件卡) |
| `logs/pipeline.log` / `logs/validation.json` | 流水线日志与验收报告 |

## 流水线

```
行情数据 (多源+校验+缓存)
  -> 行情分析 (S/A/B 节点, 阈值配置化)
  -> 事件关联 (内置核实库 / OpenAI 扩展)
  -> 音乐分析 (librosa 或自研能量包循节拍检测)
  -> 节奏匹配 (S=强拍, A=节拍, B=保序)
  -> 分镜 (非线性历史时间轴)
  -> 渲染 (列增量发光曲线, 流式 ffmpeg 管道)
  -> 验收 (时长/流/锚点单调/事件日期/抽帧)
```

## 配置

- `config/settings.yaml`: 主题、数据源、视频参数、事件阈值、音乐参数、路径
- `config/style.yaml`: 颜色、字体、布局、辉光样式
- API Key: `export OPENAI_API_KEY=...` 可启用在线事件研究 (未设置时用内置核实库)

## 数据说明

- 主源 FRED `NASDAQCOM` (仅收盘价; 487 个缺失观测如实剔除并记录于 meta)
- 备选 yfinance (OHLCV, 可能限流) / stooq
- **不伪造、不插值任何行情**; 缺失区间在 `meta.json` 中如实报告
- 事件日期为事件发生/市场开始反应日期, 不为节奏而移动

## 已核实的重大事件 (内置库摘要)

1974 滞胀谷底 / 1982 牛市启动 / 1987 黑色星期一 / 1995 首破千点 /
1998 互联网热潮 / 2000-03 泡沫顶 5048.62 / 2001-01-03 降息日 +14.17% /
9·11 / 2002-10-09 谷底 1114.11 (-78%) / 2008 雷曼与危机 / 2009-03 六年低点 /
2020 新冠崩盘与反弹 / 2021 破 15000 / 2022 加息熊市 / 2022-11 ChatGPT 发布 /
2023 AI 行情 / 2024-12-11 破 20000 点

来源: Wikipedia 纳斯达克综合指数/互联网泡沫/相关事件词条、FRED、Yahoo Finance。

## 后续扩展

- TTS 旁白接口预留 (storyboard 事件卡时刻即旁白时间轴)
- `event_research.py` 预留 OpenAI 在线研究 (设置 Key 即启用)

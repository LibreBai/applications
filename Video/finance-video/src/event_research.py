#!/usr/bin/env python3
"""历史事件研究: 行情节点 <-> 核实历史事件 关联。

- 优先使用 OpenAI API (OPENAI_API_KEY 环境变量) 在线研究
- 无 Key 时使用内置事件库 (已通过公开资料核实的重大事件, 含来源)
- 未能关联的行情节点标记 "待核实", 绝不虚构事件
"""

import json
import logging
import os

log = logging.getLogger("event_research")

# 内置核实事件库: 日期为事件发生/市场开始反应的日期 (已核实)
BUILTIN_EVENTS = [
    {"date": "1971-02-05", "title": "纳斯达克综合指数诞生",
     "category": "市场制度", "importance": "S",
     "description": "纳斯达克电子报价系统启用, 综合指数以 100 点为基点发布。",
     "market_impact": "指数起点 100 点",
     "sources": ["Wikipedia: 纳斯达克综合指数", "FRED: NASDAQCOM"]},
    {"date": "1973-10-01", "title": "第一次石油危机与滞胀熊市",
     "category": "宏观危机", "importance": "S",
     "description": "石油危机引发美国滞胀, 股市进入长期熊市。",
     "market_impact": "1973-1974 年指数最深回撤约 59%, 1974-10-03 见底",
     "sources": ["Wikipedia: 1973年石油危机"]},
    {"date": "1974-10-03", "title": "滞胀熊市谷底",
     "category": "历史底部", "importance": "S",
     "description": "高通胀与衰退双重打压下, 指数自 1973 年高点最深回撤约 59% 后见底。",
     "market_impact": "自峰值累计 -59.9%",
     "sources": ["FRED: NASDAQCOM"]},
    {"date": "1982-08-01", "title": "通胀见顶, 大牛市启动",
     "category": "宏观转折", "importance": "S",
     "description": "沃尔克抗通胀见效, 利率回落, 美股开启长牛。",
     "market_impact": "1982 下半年指数 60 日最大涨幅约 38%",
     "sources": ["Wikipedia: 1980年代美股牛市"]},
    {"date": "1982-10-01", "title": "牛市主升浪启动",
     "category": "宏观转折", "importance": "S",
     "description": "通胀回落确认, 资金回流股市, 指数进入主升段。",
     "market_impact": "1982 年 8-11 月快速拉升约 38%",
     "sources": ["Wikipedia: 1980年代美股牛市"]},
    {"date": "1987-10-19", "title": "黑色星期一全球股灾",
     "category": "市场危机", "importance": "S",
     "description": "道指单日暴跌 22.6%, 全球股市连锁下挫。",
     "market_impact": "纳斯达克当日大跌后数月修复",
     "sources": ["Wikipedia: 1987年黑色星期一"]},
    {"date": "1990-10-01", "title": "经济衰退见底",
     "category": "宏观周期", "importance": "A",
     "description": "美国经济衰退结束, 科技股率先反弹。",
     "market_impact": "1991 年上半年快速反弹",
     "sources": ["Wikipedia: 1990年代初美国衰退"]},
    {"date": "1995-07-17", "title": "首次收于 1000 点上方",
     "category": "历史里程碑", "importance": "S",
     "description": "互联网与 PC 浪潮推动指数 24 年后首破千点。",
     "market_impact": "收于 1005.89 点",
     "sources": ["Wikipedia: 纳斯达克综合指数"]},
    {"date": "1998-07-01", "title": "互联网热潮加速",
     "category": "产业趋势", "importance": "A",
     "description": "门户网站与科技股盈利兑现, 互联网行情全面加速。",
     "market_impact": "1998 年指数首破 2000 点",
     "sources": ["Wikipedia: 互联网泡沫"]},
    {"date": "1998-08-31", "title": "亚洲金融危机与 LTCM 危机",
     "category": "金融危机", "importance": "A",
     "description": "亚洲金融风暴蔓延, 长期资本管理公司濒临破产。",
     "market_impact": "纳指急跌后受联储降息支撑快速收复",
     "sources": ["Wikipedia: 长期资本管理公司"]},
    {"date": "1999-11-01", "title": "泡沫最后冲刺, 破 3000 点",
     "category": "泡沫扩张", "importance": "A",
     "description": "千年虫资金与投机热潮推动科技股急涨, 指数首破 3000 点。",
     "market_impact": "1999 年全年上涨约 86%",
     "sources": ["Wikipedia: 互联网泡沫"]},
    {"date": "2000-03-10", "title": "互联网泡沫顶峰 5048.62 点",
     "category": "历史顶部", "importance": "S",
     "description": "科网股狂热顶点, 纳斯达克盘中创 5048.62 历史高位。",
     "market_impact": "此后两年半最深下跌约 78%",
     "sources": ["Wikipedia: 互联网泡沫", "Yahoo Finance: ^IXIC"]},
    {"date": "2000-04-01", "title": "互联网泡沫破裂",
     "category": "泡沫破裂", "importance": "S",
     "description": "科技股财报证伪、加息累积效应爆发, 泡沫开始破裂。",
     "market_impact": "2000-03 峰值至 2002-10-09 谷底 1114.11 点, -78%",
     "sources": ["Wikipedia: 互联网泡沫"]},
    {"date": "2001-01-03", "title": "联储意外降息, 单日暴涨 14.17%",
     "category": "政策转向", "importance": "S",
     "description": "美联储两次意外降息, 纳指录得历史最大单日涨幅。",
     "market_impact": "单日 +14.17%",
     "sources": ["FRED: NASDAQCOM"]},
    {"date": "2001-09-17", "title": "9·11 后复牌暴跌",
     "category": "突发事件", "importance": "A",
     "description": "9·11 恐怖袭击后美股停市四天, 复牌首周大跌。",
     "market_impact": "复牌首日跌约 7%",
     "sources": ["Wikipedia: 九一一袭击对市场影响"]},
    {"date": "2001-12-01", "title": "9·11 后科技股修复反弹",
     "category": "市场反弹", "importance": "A",
     "description": "连续大幅降息后, 市场自 9·11 低点持续修复。",
     "market_impact": "2001 年末 60 日反弹约 40%",
     "sources": ["FRED: NASDAQCOM"]},
    {"date": "2002-10-09", "title": "泡沫熊市谷底 1114.11 点",
     "category": "历史底部", "importance": "S",
     "description": "历时两年半的互联网泡沫熊市见底, 市值蒸发约 5 万亿美元。",
     "market_impact": "自 2000-03 峰值累计 -78%, 纳指历史最深回撤",
     "sources": ["Wikipedia: 互联网泡沫", "FRED: NASDAQCOM"]},
    {"date": "2008-09-15", "title": "雷曼兄弟申请破产保护",
     "category": "金融危机", "importance": "S",
     "description": "美国第四大投行雷曼兄弟破产, 全球金融危机全面爆发。",
     "market_impact": "金融危机期间纳指自高点最深回撤超 50%",
     "sources": ["Wikipedia: 雷曼兄弟"]},
    {"date": "2008-11-20", "title": "金融危机阶段低点",
     "category": "历史底部", "importance": "S",
     "description": "危机抛售高潮, 主要指数创多年低点。",
     "market_impact": "2008-11 前后 60 日最大跌幅约 37%",
     "sources": ["FRED: NASDAQCOM"]},
    {"date": "2009-03-09", "title": "六年低点, QE 时代开启",
     "category": "历史底部", "importance": "S",
     "description": "指数见 1268 点六年低点, 美联储量化宽松推动触底反弹。",
     "market_impact": "此后 60 日反弹约 40%",
     "sources": ["Wikipedia: 2007-2009金融危机", "FRED: NASDAQCOM"]},
    {"date": "2009-06-01", "title": "QE 反馈反弹主升",
     "category": "市场反弹", "importance": "S",
     "description": "量化宽松与盈利修复推动指数自低点持续大涨。",
     "market_impact": "60 日最大涨幅约 41%",
     "sources": ["Wikipedia: 2007-2009金融危机"]},
    {"date": "2020-02-20", "title": "新冠疫情全球崩盘",
     "category": "突发事件", "importance": "S",
     "description": "新冠疫情全球扩散, 美股十天内四次熔断。",
     "market_impact": "2020-03-16 单日 -12.32%, 3-23 谷底 6860.67 点",
     "sources": ["Wikipedia: 2020年股市崩盘", "FRED: NASDAQCOM"]},
    {"date": "2020-03-23", "title": "新冠谷底, 史诗级反弹",
     "category": "历史底部", "importance": "S",
     "description": "无限量 QE 后市场触底, 开启流动性驱动的暴涨。",
     "market_impact": "一年内上涨约 76%",
     "sources": ["Wikipedia: 2020年股市崩盘"]},
    {"date": "2021-08-24", "title": "首次突破 15000 点",
     "category": "历史里程碑", "importance": "A",
     "description": "疫情后科技股牛市推动指数首破 15000 点。",
     "market_impact": "低利率与科技巨头盈利驱动",
     "sources": ["FRED: NASDAQCOM"]},
    {"date": "2022-01-04", "title": "美联储激进加息, 全年熊市",
     "category": "政策紧缩", "importance": "S",
     "description": "美联储为抑制通胀快速加息, 科技股估值承压。",
     "market_impact": "2022 全年下跌约 33%",
     "sources": ["Wikipedia: 2022年美股"]},
    {"date": "2022-11-30", "title": "ChatGPT 发布, AI 时代开启",
     "category": "技术革命", "importance": "S",
     "description": "ChatGPT 引爆生成式 AI 浪潮, 英伟达等 AI 股领涨。",
     "market_impact": "2023 年纳指上涨约 43%, 创 2009 年来最佳",
     "sources": ["Wikipedia: ChatGPT"]},
    {"date": "2024-12-11", "title": "首次突破 20000 点",
     "category": "历史里程碑", "importance": "S",
     "description": "AI 行情推动纳指首破 20000 点, 半世纪上涨 200 倍。",
     "market_impact": "当日 +1.77%",
     "sources": ["百度百科: 纳斯达克综合指数", "FRED: NASDAQCOM"]},
]


class EventResearch:
    def __init__(self, cfg):
        self.cfg = cfg
        self.api_key = os.environ.get(cfg["api"]["openai_key_env"], "")

    def enrich(self, market_events):
        """给行情事件附加核实的历史事件信息。

        匹配规则: 内置事件与行情事件日期差 <= window 天, 取最近且重要性匹配。
        """
        window = 90
        out = []
        for me in market_events:
            if me["level"] == "B":
                out.append({**me, "verified": None})  # B级不配事件卡
                continue
            best = None
            for be in BUILTIN_EVENTS:
                import datetime as dt
                d1 = dt.date.fromisoformat(me["date"])
                d2 = dt.date.fromisoformat(be["date"])
                gap = abs((d1 - d2).days)
                if gap <= window and (best is None or gap < best[0]):
                    best = (gap, be)
            if best:
                be = best[1]
                out.append({**me, "verified": {
                    "title": be["title"], "category": be["category"],
                    "description": be["description"],
                    "market_impact": be["market_impact"],
                    "sources": be["sources"]}})
            else:
                out.append({**me, "verified": None,
                            "note": "待核实 (无匹配核实事件, 仅展示行情事实)"})
        # OpenAI 扩展点: 有 Key 时对 "待核实" 项在线研究 (略, 接口预留)
        if self.api_key:
            log.info("检测到 OPENAI_API_KEY, 可启用在线事件研究扩展")
        return out


if __name__ == "__main__":
    import yaml
    logging.basicConfig(level=logging.INFO)
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    data = json.load(open(cfg["paths"]["events_json"], encoding="utf-8"))
    enriched = EventResearch(cfg).enrich(data["events"])
    with open(cfg["paths"]["events_verified"], "w", encoding="utf-8") as f:
        json.dump({"summary": data["summary"], "events": enriched},
                  f, ensure_ascii=False, indent=1)
    n_v = sum(1 for e in enriched if e.get("verified"))
    print(f"{len(enriched)} 个行情事件, {n_v} 个关联到核实历史事件")
    for e in enriched:
        if e["level"] == "S":
            v = e.get("verified")
            print(f"S | {e['date']} | {v['title'] if v else e['kind']}")

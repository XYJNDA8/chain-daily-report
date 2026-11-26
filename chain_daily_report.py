#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
三链日报小脚本（Solana / BSC / Robinhood 的 DEX 每日交易量）

用法：  python3 chain_daily_report.py

它做的事：
  1. 从 DefiLlama 拉三条链的 DEX 交易量（日柱 + 滚动 24 小时 + 按协议拆分）
  2. 自动做三道核对（都是吃过亏总结出来的，见下面「经验一/二/三」）
  3. 输出一份能直接看的日报：每条链先给「可信量」，再给核对细节，
     最后和 2026 年 9 月的单日峰值比一下还剩几成。

口径：DefiLlama 的日柱是 UTC 日（北京时间早上 8 点换日），日报报的是
「昨天（UTC）」一整天的量。只用 Python 自带库，不用装任何东西。
"""

import json
import time
import urllib.request
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------- 配置区（改这里就能改脚本行为）
CHAINS = ["Solana", "BSC", "Robinhood"]   # 想加链，在这里加 DefiLlama 的链名即可
PEAK_MONTH = "2026-09"                     # 峰值对比的月份
API = "https://api.llama.fi/overview/dexs/{chain}?dataType=dailyVolume"
# ----------------------------------------------------------------


def fetch(chain):
    """拉一条链的 DefiLlama DEX 总览数据，返回 dict。"""
    url = API.format(chain=urllib.request.quote(chain))
    req = urllib.request.Request(url, headers={"User-Agent": "chain-daily-report/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def day_str(ts):
    """Unix 时间戳 -> 'YYYY-MM-DD'（UTC）。"""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def yi(v):
    """美元金额 -> 'xx.xx 亿' 的中文写法。"""
    return f"${v / 1e8:.2f} 亿"


def analyze(chain, data, today):
    """对一条链做三道核对，返回一段日报文本。"""
    # 日柱：{日期: 总量}
    bars = {day_str(ts): v for ts, v in data["totalDataChart"]}
    # 按协议拆分：{日期: {协议名: 量}}
    breakdown = {}
    for ts, m in data.get("totalDataChartBreakdown") or []:
        flat = {}
        for proto, v in m.items():
            flat[proto] = sum(v.values()) if isinstance(v, dict) else v
        breakdown[day_str(ts)] = flat

    yday = (today - timedelta(days=1)).strftime("%Y-%m-%d")     # 昨天（UTC）
    dbefore = (today - timedelta(days=2)).strftime("%Y-%m-%d")  # 前天
    tday = today.strftime("%Y-%m-%d")                           # 今天（未走完）

    bar_y = bars.get(yday)              # 昨日日柱
    bar_b = bars.get(dbefore)           # 前日日柱
    bar_t = bars.get(tday)              # 今日日柱（半成品）
    roll24 = data.get("total24h")       # 滚动 24 小时
    warnings = []

    if bar_y is None:
        return f"【{chain}】昨日（{yday}）日柱还没出来，跳过。\n"

    # ---- 经验一：最新一两根日柱是半成品，必须和滚动 24 小时交叉核对 ----
    # 2026-11-22 的教训：SOL 日柱只有 $4.30 亿，滚动 24 小时却是 $11.86 亿，
    # 今天的半成品柱子都比「昨天一整天」高 —— 那根柱子根本没汇总完。
    # 判定：今日半成品已超过昨日整根，或昨日日柱不到滚动 24 小时的七成。
    incomplete = False
    if bar_t is not None and bar_t > bar_y:
        incomplete = True
        warnings.append("今日未走完的日柱已超过昨日整根日柱 → 昨日日柱是半成品")
    if roll24 and bar_y < roll24 * 0.7:
        incomplete = True
        warnings.append(f"昨日日柱 {yi(bar_y)} 不到滚动 24 小时 {yi(roll24)} 的七成 → 昨日日柱疑似未汇总完")

    # ---- 经验二 + 三：拆开看协议，防「单协议暴涨」和「数值卡住」 ----
    # 经验二（2026-11-22）：Uniswap V4 在 BSC 一天从 $0.21 亿涨到 $44.02 亿，
    # 一家占全链 85%，其他协议全在跌 —— 不是真量。处理：剔掉它再报。
    # 判定要严：这一家必须占全链昨日量 1/4 以上、且一天涨超 5 倍，
    # 否则正常放量也会误伤（v1 就误伤过 SOL 的 Manifest Trade）。
    # 经验三（2026-11-23）：PancakeSwap V3 两天数值一字不差 $363,934,989 ——
    # 数据卡住了。处理：只警告，不剔除（量级正常，只是值存疑）；
    # 且只看占全链 1/10 以上的大协议 —— 小协议和今日一字不差很常见
    # （DefiLlama 拿昨天的拆分填今天的占位），全报出来就是噪音。
    bd_y = breakdown.get(yday, {})
    bd_b = breakdown.get(dbefore, {})
    bd_t = breakdown.get(tday, {})
    suspects = {}  # 要剔除的协议：{协议名: 昨日量}
    for proto, v_y in bd_y.items():
        v_b = bd_b.get(proto, 0)
        v_t = bd_t.get(proto)
        # 经验三：大协议和今天一字不差 → 卡住
        if v_t is not None and v_y >= bar_y * 0.1 and abs(v_t - v_y) < 1:
            warnings.append(f"{proto} 昨日与今日数值一字不差（{yi(v_y)}），疑似数据卡住，该值存疑")
        # 经验二：占全链 1/4 以上、一天涨超 5 倍、涨幅超 $1 亿 → 脏数据
        if v_b > 0 and v_y >= bar_y * 0.25 and v_y > v_b * 5 and (v_y - v_b) > 1e8:
            suspects[proto] = v_y
            warnings.append(
                f"{proto} 一天从 {yi(v_b)} 暴涨到 {yi(v_y)}，一家占全链 {v_y / bar_y * 100:.0f}%，疑似脏数据，已剔除"
            )

    cleaned = bar_y - sum(suspects.values())  # 剔除异常后的昨日量

    # 可信量：半成品时用滚动 24 小时兜底（并注明）；否则用剔除后的日柱
    if incomplete and roll24:
        trusted = roll24
        trusted_note = "滚动 24 小时（日柱未汇总完，先用这个，确切日量待补齐）"
    elif suspects:
        trusted = cleaned
        trusted_note = "昨日日柱剔除异常协议后"
    else:
        trusted = bar_y
        trusted_note = "昨日日柱"

    # ---- 峰值对比（必须等可信量定了再比，脏数据会把比例算错） ----
    peak_day, peak_val = None, 0
    for d, v in bars.items():
        if d.startswith(PEAK_MONTH) and v > peak_val:
            peak_day, peak_val = d, v
    pct = f"，约为 {PEAK_MONTH} 峰值的 {trusted / peak_val * 100:.0f}%" if peak_val else ""

    lines = [f"【{chain}】昨日（{yday}）可信量 {yi(trusted)}{pct}"]
    lines.append(f"    口径：{trusted_note}；日柱 {yi(bar_y)}，滚动 24h {yi(roll24) if roll24 else '无'}，前日 {yi(bar_b) if bar_b else '无'}")
    if peak_val:
        lines.append(f"    {PEAK_MONTH} 峰值：{peak_day} 的 {yi(peak_val)}")
    for w in warnings:
        lines.append(f"    ⚠️ {w}")
    return "\n".join(lines) + "\n"


def main():
    now_utc = datetime.now(timezone.utc)
    now_cst = now_utc.astimezone(timezone(timedelta(hours=8)))
    print("=" * 60)
    print("三链 DEX 交易量日报（DefiLlama，UTC 日口径）")
    print(f"拉取时间：北京时间 {now_cst:%Y-%m-%d %H:%M} / UTC {now_utc:%H:%M}")
    print("=" * 60)
    for chain in CHAINS:
        try:
            data = fetch(chain)
            print(analyze(chain, data, now_utc.date()))
        except Exception as e:
            print(f"【{chain}】拉取失败：{e}\n")
        time.sleep(0.5)
    print("注：DefiLlama 之后可能修正日柱，修正后以新数为准。")


if __name__ == "__main__":
    main()

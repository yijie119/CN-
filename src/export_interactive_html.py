"""
导出中国股市版（蚂蚁财富 20 万）交互式全周期净值与收盘持仓预览 HTML。

功能升级：
- 100% 离线自包含（纯原生 SVG + 内嵌逐日 JSON，零外部 CDN 依赖，兼容浅色/深色主题）
- 两种纵轴口径一键切换：「账户金额 (万元)」 vs 「区间收益率 (%)（任意缩放自动归零对齐起点）」
- 策略基准组（方案 CN-M / CN-V12 / CN-A / CN-Steady / 股债 60/40 / 沪深300）+ 4 只核心成分 ETF（创业板 004744 / 红利低波 020603 / 黄金 008702 / 7-10年国开债 009803）均可点击卡片独立叠加/隐藏曲线
- 所有策略与 ETF 卡片实时联动光标日期：同步显示【等效 20 万市值 / 收益额(元) / 收益率(%) / 区间年化 / 区间最大回撤】
- 下方持仓面板支持切换 CN-M / CN-V12 / CN-A / CN-Steady，并同步显示各成分 ETF 的【当日涨跌】与【区间收益率】
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

from src.engine import StrategyConfig, run_backtest
from src.research_compare import LONG_START, load_data, run_buy_and_hold, run_static_rebalanced
from src.research_optimize import CN_V12

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
OUT_HTML = ROOT / "reports" / "cn_equity_holdings_preview.html"
DOCS_HTML = ROOT / "docs" / "backtest_preview.html"

# 各真实 C 类基金的正式起算日（之前为校准代理期，之后为 100% 真实蚂蚁财富 C 类净值）
REAL_FUND_INFO = {
    "CHINEXT": ("004744", "2017-06-05", "易方达创业板联接C", "110026代理"),
    "DIV_LOWVOL": ("020603", "2019-07-15", "易方达红利低波C", "H20269代理"),
    "GOLD": ("008702", "2013-08-22", "华夏黄金联接C", "金价汇率代理"),
    "LONG_BOND": ("009803", "2016-09-26", "易方达7-10年国开债C", "国债代理"),
}


def load_unit_nav_aligned(code: str, dates: pd.DatetimeIndex, fallback_tr: pd.Series) -> pd.Series:
    """加载真实基金单位净值（成立前按复权序列连续回推），用于估算每日持仓份额。"""
    p = RAW_DIR / f"fund_{code}_v2.csv"
    if not p.exists():
        return fallback_tr.reindex(dates).ffill().bfill()
    df = pd.read_csv(p, parse_dates=["date"]).sort_values("date").drop_duplicates("date").set_index("date")
    u = df["unit_nav"]
    first_dt = u.index[0]
    u_aligned = u.reindex(dates.union(u.index)).sort_index().ffill().reindex(dates)
    fb = fallback_tr.reindex(dates).ffill().bfill()
    if pd.notna(u_aligned.loc[dates[dates >= first_dt][0]]):
        anchor_dt = dates[dates >= first_dt][0]
        scale = float(u_aligned.loc[anchor_dt]) / float(fb.loc[anchor_dt])
        mask_before = dates < anchor_dt
        u_aligned.loc[mask_before] = fb.loc[mask_before] * scale
    return u_aligned.ffill().bfill()


def extract_holdings_payload(
    res,
    prices: pd.DataFrame,
    unit_navs: Dict[str, pd.Series],
    dates: pd.DatetimeIndex,
) -> Dict:
    """提取每日收盘各标的市值 (元) 与估算份数，并保留 1 位小数控制文件体积。"""
    assets = ["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"]
    nav = res.nav.reindex(dates).ffill()
    w = res.weights_history.reindex(dates).ffill().fillna(0.0)

    value_map: Dict[str, List[float]] = {}
    units_map: Dict[str, List[float]] = {}
    for a in assets:
        v_ser = (nav * w[a]).round(1)
        u_ser = (v_ser / unit_navs[a]).round(1)
        v_arr = [0.0 if x < 1.0 else float(x) for x in v_ser.values]
        u_arr = [0.0 if v == 0.0 else float(u) for v, u in zip(v_arr, u_ser.values)]
        value_map[a] = v_arr
        units_map[a] = u_arr

    cash_ser = (nav * w["CASH"]).round(1)
    cash_arr = [0.0 if x < 0.5 else float(x) for x in cash_ser.values]
    eq_arr = [float(x) for x in nav.round(1).values]

    return {
        "value": value_map,
        "units": units_map,
        "cash": cash_arr,
        "equity": eq_arr,
    }


HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-Hans">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>方案 CN-A · 13.8 年净值、成分 ETF 收益与持仓交互预览（蚂蚁财富 20 万）</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font: 15px/1.55 system-ui, -apple-system, "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
      color: var(--foreground, #212923);
      background: var(--background, #f3f5f0);
      -webkit-font-smoothing: antialiased;
    }
    main { max-width: 1152px; padding: 26px 20px 28px; margin: 0 auto; }
    h1 { font-size: clamp(23px, 4vw, 36px); line-height: 1.2; letter-spacing: -.03em; margin: 0 0 8px; }
    p { margin: 0; }
    .meta, .notes, .preview { color: var(--muted-foreground, #516158); }
    .preview { font-size: .85rem; margin-bottom: 4px; font-weight: 500; }
    .meta span { white-space: nowrap; }
    .panel {
      margin-top: 16px;
      padding: 16px 18px;
      border: 1px solid var(--border, #d8dfd8);
      border-radius: 14px;
      background: var(--card, #ffffff);
    }
    .toolbar, .presets, .toolbar-right, .inspection, .range-fields, .mode-tabs, .group-hd {
      display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
    }
    .toolbar, .inspection, .group-hd { justify-content: space-between; }
    button, select, input { color: inherit; font: inherit; }
    button, select, input[type="date"], summary {
      border: 1px solid var(--border, #d8dfd8);
      background: var(--card, #ffffff);
      border-radius: 7px;
      min-height: 35px;
      padding: 4px 10px;
      transition: border-color .15s, background-color .15s;
    }
    button, summary, select { cursor: pointer; }
    button:hover:not(:disabled), summary:hover { border-color: var(--primary, #106650); }
    button[aria-pressed="true"].preset,
    button[aria-pressed="true"].mode-btn,
    button[aria-pressed="true"].metric-btn {
      background: color-mix(in srgb, var(--primary, #106650) 14%, var(--card, #ffffff));
      color: var(--primary, #0d573f);
      border-color: color-mix(in srgb, var(--primary, #106650) 45%, var(--border, #a6c7b8));
      font-weight: 650;
    }
    button:disabled { cursor: default; opacity: .48; }
    :focus-visible { outline: 2px solid var(--primary, #106650); outline-offset: 2px; }
    .scale-label { white-space: nowrap; font-size: .86rem; color: var(--muted-foreground, #516158); }
    .metric-switch { display: inline-flex; gap: 4px; }
    .metric-btn { font-size: .84rem; padding: 4px 9px; }

    #chart {
      width: 100%; height: clamp(275px, 40vh, 395px); display: block;
      margin: 6px 0 4px; touch-action: pan-y; user-select: none;
    }
    .grid { stroke: var(--border, #e0e5df); stroke-width: 1; stroke-opacity: .75; }
    .zero-line { stroke: var(--muted-foreground, #64748b); stroke-width: 1.15; stroke-dasharray: 4 3; stroke-opacity: .7; }
    .axis-label { fill: var(--muted-foreground, #526057); font-size: 12px; font-variant-numeric: tabular-nums; }
    .trace { fill: none; stroke-linejoin: round; stroke-linecap: round; }
    #hit-area, #holdings-hit { fill: transparent; cursor: crosshair; }
    #cursor-line { stroke: var(--muted-foreground, #5f6f64); stroke-width: 1.1; stroke-dasharray: 3 3; }
    #brush, #holdings-brush {
      fill: var(--primary, #106650); fill-opacity: .14;
      stroke: var(--primary, #106650); stroke-width: 1;
    }
    .inspection { border-top: 1px solid var(--border, #d8dfd8); padding-top: 10px; margin-top: 4px; }
    .inspection-label { color: var(--muted-foreground, #516158); font-size: .86rem; }
    #selected-day, #window-label, .amount, .pnl-line, .sub-stat { font-variant-numeric: tabular-nums; }
    #selected-day { font-size: 1.08rem; margin-left: .4rem; }
    .step { width: 40px; padding: 4px; margin-left: 4px; }

    .group-hd { margin-top: 12px; margin-bottom: 6px; }
    .group-title { font-size: .84rem; font-weight: 700; color: var(--muted-foreground, #516158); letter-spacing: .01em; }
    .mini-action { font-size: .79rem; min-height: 28px; padding: 2px 9px; border-radius: 6px; }

    .series { display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 8px; }
    .series button {
      text-align: left; min-width: 0; padding: 9px 11px;
      background: color-mix(in srgb, var(--card, #ffffff) 96%, var(--foreground, #212923));
    }
    .series button[aria-pressed="false"] { background: var(--card, #ffffff); border-style: dashed; opacity: .74; }
    .series button[aria-pressed="false"] .swatch { opacity: .35; }
    .key { display: flex; align-items: center; gap: 7px; color: var(--series); font-weight: 700; font-size: .86rem; }
    .swatch { width: 20px; height: 8px; flex: none; }
    .amount-row { display: flex; align-items: baseline; justify-content: space-between; gap: 6px; margin-top: 3px; flex-wrap: wrap; }
    .amount { font-size: clamp(.94rem, 1.8vw, 1.12rem); font-weight: 750; }
    .ret-pill { font-size: .80rem; font-weight: 700; font-variant-numeric: tabular-nums; }
    .pos { color: #b91c1c; }
    .neg { color: #047857; }
    .flat { color: var(--muted-foreground, #516158); }
    .pnl-line { display: block; margin-top: 2px; font-size: .78rem; color: var(--foreground, #334155); }
    .sub-stat { display: block; margin-top: 1px; font-size: .75rem; color: var(--muted-foreground, #516158); }

    .holdings-panel { border-top: 1px solid var(--border, #d8dfd8); margin-top: 18px; padding-top: 14px; }
    .holdings-heading { display: flex; justify-content: space-between; gap: 10px; flex-wrap: wrap; align-items: center; }
    .holdings-title-wrap { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
    .holdings-heading h2 { margin: 0; font-size: clamp(17px, 2.8vw, 22px); line-height: 1.3; }
    #holdings-date { color: var(--muted-foreground, #516158); font-variant-numeric: tabular-nums; font-size: .92rem; }
    .mode-btn { font-size: .84rem; min-height: 32px; padding: 3px 10px; }
    .holdings-keys { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 6px 8px; margin: 10px 0 4px; padding: 0; list-style: none; }
    .holdings-keys li { display: flex; gap: 6px; align-items: center; min-width: 0; font-size: .85rem; }
    .holdings-keys strong { color: var(--foreground, #212923); font-variant-numeric: tabular-nums; margin-left: auto; }
    .asset-swatch { display: inline-block; width: 11px; height: 11px; flex: none; border-radius: 2px; border: 1px solid rgba(0,0,0,.18); }
    #holdings-chart { width: 100%; height: 205px; display: block; margin: 2px 0 0; touch-action: pan-y; user-select: none; }
    #holdings-cursor { stroke: var(--foreground, #253d33); stroke-width: 1.4; stroke-dasharray: 4 3; }

    .holdings-table-wrap { width: 100%; overflow-x: auto; margin-top: 8px; }
    .holdings-table { width: 100%; border-collapse: collapse; table-layout: fixed; text-align: right; font-variant-numeric: tabular-nums; min-width: 620px; }
    .holdings-table caption { text-align: left; padding: 8px 0 5px; font-size: .9rem; font-weight: 650; }
    .holdings-table :is(th, td) { padding: 7px 6px; border-bottom: 1px solid var(--border, #d8dfd8); font-size: .86rem; }
    .holdings-table thead { color: var(--muted-foreground, #516158); font-size: .81rem; }
    .holdings-table :is(th, td):first-child { width: 34%; text-align: left; padding-left: 0; }
    .holdings-table :is(th, td):last-child { width: 11%; padding-right: 0; }
    .holding-type { display: inline-block; color: var(--muted-foreground, #516158); font-size: .75rem; margin-left: 4px; }
    .badge-proxy {
      display: inline-block; font-size: .70rem; padding: 0 4px; border-radius: 4px;
      background: color-mix(in srgb, var(--warning, #c27803) 14%, transparent);
      color: var(--warning, #9a5b00); margin-left: 4px;
    }
    .attrib-box {
      margin-top: 14px;
      padding: 12px 14px;
      border: 1px solid var(--border, #d8dfd8);
      border-radius: 10px;
      background: color-mix(in srgb, var(--card, #ffffff) 96%, var(--foreground, #212923));
    }
    .attrib-hd {
      display: flex; justify-content: space-between; align-items: baseline;
      gap: 8px; flex-wrap: wrap; margin-bottom: 6px;
    }
    .attrib-hd h3 { margin: 0; font-size: .96rem; font-weight: 750; }
    .attrib-summary { font-size: .84rem; font-variant-numeric: tabular-nums; color: var(--muted-foreground, #516158); }
    .attrib-summary strong { color: var(--foreground, #212923); }
    .attrib-table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; min-width: 600px; text-align: right; }
    .attrib-table :is(th, td) { padding: 6px 6px; border-bottom: 1px solid var(--border, #e2e8e2); font-size: .84rem; }
    .attrib-table thead { color: var(--muted-foreground, #516158); font-size: .79rem; }
    .attrib-table :is(th, td):first-child { text-align: left; padding-left: 0; }
    .attrib-table :is(th, td):last-child { padding-right: 0; }
    .attrib-table tr.total-row td { font-weight: 750; border-top: 1.5px solid var(--border, #cbd5cb); border-bottom: none; padding-top: 8px; }
    .share-bar-wrap { display: inline-flex; align-items: center; gap: 6px; justify-content: flex-end; width: 100%; }
    .share-bar-track { width: 58px; height: 7px; border-radius: 99px; background: var(--border, #e2e8e2); overflow: hidden; flex: none; }
    .share-bar-fill { height: 100%; border-radius: 99px; }
    .holdings-note { color: var(--muted-foreground, #516158); margin-top: 8px; font-size: .84rem; }

    details { margin-top: 14px; }
    summary { display: list-item; width: max-content; font-size: .88rem; }
    .range-fields { margin-top: 8px; }
    .range-fields label { display: flex; align-items: center; gap: 6px; font-size: .88rem; }
    #range-error { color: var(--error, #b42318); font-size: .86rem; }
    .notes { display: grid; gap: 4px; margin-top: 12px; font-size: .85rem; }

    @media (any-pointer: coarse) {
      button, select, input[type="date"], summary { min-height: 40px; }
    }
    @media (max-width: 780px) {
      main { padding: 16px 10px 20px; }
      .panel { padding: 12px; margin-top: 12px; }
      .preset { padding-inline: 7px; font-size: .82rem; }
      #chart { height: clamp(235px, 36vh, 300px); }
      #holdings-chart { height: 168px; }
      .series { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .holdings-keys { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .holdings-table :is(th, td) { padding: 6px 4px; font-size: .80rem; }
      .holding-type { display: block; margin-left: 0; font-size: .72rem; }
    }
  </style>
</head>
<body>
<main>
  <header>
    <p class="preview">中国股市版 · 蚂蚁财富 20 万 C 类基金交互预览（含单 ETF 收益与收益率交互叠加）</p>
    <h1>方案 CN-A · 13.8 年净值、成分 ETF 与收盘持仓</h1>
    <p class="meta"><span>__START_DATE__ 至 __END_DATE__</span> · <span>起始本金 ¥200,000</span> · <span>__DAY_COUNT__ 个 A 股交易日</span> · <span>严格 T-1 零未来数据</span></p>
  </header>

  <section class="panel" aria-label="净值曲线与收盘持仓">
    <div class="toolbar">
      <div class="presets" role="group" aria-label="时间范围">
        <button type="button" class="preset" data-range="all" aria-pressed="true">全程 13.8年</button>
        <button type="button" class="preset" data-range="pre2025" aria-pressed="false">前12年 (13-24)</button>
        <button type="button" class="preset" data-range="live" aria-pressed="false">纯实盘 5.75年</button>
        <button type="button" class="preset" data-range="2" aria-pressed="false">近 2 年 (25-26)</button>
        <button type="button" class="preset" data-range="crash2015" aria-pressed="false">2015 股灾</button>
        <button type="button" class="preset" data-range="bear2022" aria-pressed="false">22-24 熊市</button>
      </div>
      <div class="toolbar-right">
        <div class="metric-switch" role="group" aria-label="显示口径">
          <button type="button" class="metric-btn" data-metric="equity" aria-pressed="true">账户金额 (万元)</button>
          <button type="button" class="metric-btn" data-metric="return" aria-pressed="false">区间收益率 (%)</button>
        </div>
        <label class="scale-label" id="scale-wrap">纵轴 <select id="scale"><option value="log">对数</option><option value="linear">线性</option></select></label>
      </div>
    </div>

    <svg id="chart" tabindex="0" role="group" aria-label="交互式净值与收益率曲线" aria-describedby="chart-help" aria-keyshortcuts="ArrowLeft ArrowRight Home End">
      <g id="grid" aria-hidden="true"></g>
      <g id="traces" aria-hidden="true"></g>
      <g id="crosshair" aria-hidden="true"><line id="cursor-line"></line></g>
      <rect id="brush" visibility="hidden" aria-hidden="true"></rect>
      <rect id="hit-area" aria-hidden="true"></rect>
    </svg>

    <div class="inspection">
      <span><span class="inspection-label">查看日期</span><strong id="selected-day"></strong> <span class="inspection-label" id="selected-span" style="margin-left:8px;"></span></span>
      <span>
        <button type="button" class="step" id="prev" aria-label="上一个交易日">←</button>
        <button type="button" class="step" id="next" aria-label="下一个交易日">→</button>
      </span>
    </div>

    <!-- GROUP 1: STRATEGIES & BENCHMARKS -->
    <div class="group-hd">
      <span class="group-title">策略与对照基准（点击卡片显示 / 隐藏曲线）</span>
      <span class="inspection-label" style="font-size:.78rem;">A 股色标：红涨绿跌 · 收益额按区间起点投入 ¥200,000 折算</span>
    </div>
    <div class="series" id="series-strat" role="group" aria-label="策略与基准曲线开关"></div>

    <!-- GROUP 2: INDIVIDUAL CORE ETFs -->
    <div class="group-hd">
      <span class="group-title">4 只核心成分 ETF 独立持有表现（点击任意 ETF 叠加到主图对比）</span>
      <div style="display:flex;gap:6px;">
        <button type="button" class="mini-action" id="btn-toggle-etfs">全部叠加 ETF 曲线</button>
        <button type="button" class="mini-action" id="btn-only-etfs">仅看 CN-M + 4 只 ETF</button>
      </div>
    </div>
    <div class="series" id="series-etf" role="group" aria-label="成分 ETF 曲线开关与实时收益"></div>

    <p id="selection-status" role="status" style="position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap;"></p>

    <section class="holdings-panel" aria-labelledby="holdings-heading">
      <div class="holdings-heading">
        <div class="holdings-title-wrap">
          <h2 id="holdings-heading">方案 CN-M 收盘持仓（50%A + 50%Steady 折中均衡）</h2>
          <time id="holdings-date"></time>
        </div>
        <div class="mode-tabs" role="group" aria-label="切换持仓方案">
          <button type="button" class="mode-btn" data-hmode="cn_m" aria-pressed="true">方案 CN-M (50%A+50%S 均衡)</button>
          <button type="button" class="mode-btn" data-hmode="cn_v12" aria-pressed="false">方案 CN-V12 (4选2控波动)</button>
          <button type="button" class="mode-btn" data-hmode="cn_a" aria-pressed="false">方案 CN-A (4选2进攻)</button>
          <button type="button" class="mode-btn" data-hmode="cn_steady" aria-pressed="false">方案 CN-Steady (4选3稳健)</button>
        </div>
      </div>

      <ul class="holdings-keys" id="holdings-keys" aria-label="收盘仓位比例"></ul>

      <svg id="holdings-chart" tabindex="0" role="group" aria-label="收盘仓位比例堆叠曲线" aria-describedby="chart-help" aria-keyshortcuts="ArrowLeft ArrowRight Home End">
        <g id="holdings-areas" aria-hidden="true"></g>
        <g id="holdings-axis" aria-hidden="true"></g>
        <line id="holdings-cursor" aria-hidden="true"></line>
        <rect id="holdings-brush" visibility="hidden" aria-hidden="true"></rect>
        <rect id="holdings-hit" aria-hidden="true"></rect>
      </svg>

      <div class="holdings-table-wrap">
        <table class="holdings-table">
          <caption id="table-caption">当日持仓与各 ETF 收益明细（方案 CN-M · 全额扣除 C 类运作费）</caption>
          <thead>
            <tr>
              <th scope="col">标的（蚂蚁财富 C 类）</th>
              <th scope="col">当日涨跌</th>
              <th scope="col">ETF区间收益率</th>
              <th scope="col">估算份数</th>
              <th scope="col">收盘市值</th>
              <th scope="col">持仓比例</th>
            </tr>
          </thead>
          <tbody id="holdings-table"></tbody>
        </table>
      </div>

      <div class="attrib-box" aria-label="策略内各ETF贡献收益归因">
        <div class="attrib-hd">
          <h3 id="attrib-title">📊 当前区间 · 策略内各 ETF 真实贡献收益（方案 CN-M）</h3>
          <span class="attrib-summary" id="attrib-summary"></span>
        </div>
        <div class="holdings-table-wrap" style="margin-top:0;">
          <table class="attrib-table">
            <thead>
              <tr>
                <th scope="col">标的</th>
                <th scope="col">策略内贡献收益 (元)</th>
                <th scope="col">占总盈利比例</th>
                <th scope="col">持有期真实收益率</th>
                <th scope="col">同期单买收益率</th>
                <th scope="col">持有天数 / 均仓</th>
              </tr>
            </thead>
            <tbody id="attrib-table"></tbody>
          </table>
        </div>
      </div>

      <p class="holdings-note">提示：点击上方任意 ETF 卡片即可把该 ETF 的走势曲线直接叠加到主图；切换右上角「区间收益率 (%)」后，所有策略与 ETF 会自动以当前显示区间起点归零对齐（0.0%）；下方归因表会随任意时间区间缩放或 CN-M / CN-V12 / CN-A / CN-Steady 切换实时重算每个 ETF 在策略里实际赚了多少钱。</p>
    </section>

    <details>
      <summary>自选日期</summary>
      <form id="range-form" class="range-fields">
        <label>开始 <input id="start" type="date" required></label>
        <label>结束 <input id="end" type="date" required></label>
        <button type="submit">应用</button>
        <span id="range-error" role="alert"></span>
      </form>
    </details>

    <div class="notes">
      <p><span class="inspection-label">当前区间</span> <span id="window-label"></span></p>
      <p id="chart-help">悬停或轻点任一图表，两张图与全部 10 张收益卡片同步联动查看同一交易日；鼠标横向拖曳放大局部区间，点击「全程 13.8年」复位；键盘 ← / → 逐日步进。</p>
    </div>
  </section>
</main>

<script type="application/json" id="equity-data">__EQUITY_JSON__</script>
<script type="application/json" id="holdings-data">__HOLDINGS_JSON__</script>

<script>
  "use strict";
  const get = id => document.getElementById(id);
  const { dates, values } = JSON.parse(get("equity-data").textContent);
  const holdingsAll = JSON.parse(get("holdings-data").textContent);
  const times = dates.map(d => Date.parse(d));
  const last = dates.length - 1;
  const INIT_CAP = 200_000;

  const chart = get("chart");
  const hitArea = get("hit-area");
  const brush = get("brush");
  const holdingsChart = get("holdings-chart");
  const scale = get("scale");
  const startInput = get("start");
  const endInput = get("end");
  const presets = [...document.querySelectorAll(".preset")];
  const modeButtons = [...document.querySelectorAll(".mode-btn")];
  const metricButtons = [...document.querySelectorAll(".metric-btn")];

  const rmb = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY", maximumFractionDigits: 0 });
  const rmbDec = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY", minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const percent = new Intl.NumberFormat("zh-CN", { style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const quantities = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
  const axisNumber = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 });
  const dayMs = 86_400_000;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  const fmtSignedPct = (v, d = 1) => `${v >= 0 ? "+" : ""}${v.toFixed(d)}%`;
  const fmtSignedRmb = v => `${v >= 0 ? "+" : "-"}${rmb.format(Math.abs(v))}`;
  const signClass = v => (v > 0.0001 ? "pos" : v < -0.0001 ? "neg" : "flat");

  const series = [
    { key: "cn_m", group: "strat", name: "方案 CN-M (50%A+50%S)", color: "#d97706", dash: "", width: 2.8, defaultOn: true },
    { key: "cn_v12", group: "strat", name: "方案 CN-V12 (4选2控波动)", color: "#be185d", dash: "", width: 2.4, defaultOn: true },
    { key: "cn_a", group: "strat", name: "方案 CN-A (4选2进攻)", color: "#107563", dash: "", width: 2.2, defaultOn: true },
    { key: "cn_steady", group: "strat", name: "方案 CN-Steady (4选3)", color: "#285292", dash: "", width: 2.15, defaultOn: true },
    { key: "bm_6040", group: "strat", name: "股债 60/40 基准", color: "#9a3412", dash: "7 3", width: 1.55, defaultOn: false },
    { key: "bm_300", group: "strat", name: "沪深 300 联接 C", color: "#7b6c8d", dash: "2 3", width: 1.65, defaultOn: true },
    { key: "etf_chinext", group: "etf", name: "创业板 004744", color: "#d95f4e", dash: "", width: 1.85, defaultOn: false },
    { key: "etf_div", group: "etf", name: "红利低波 020603", color: "#2e8b6e", dash: "", width: 1.85, defaultOn: false },
    { key: "etf_gold", group: "etf", name: "黄金 008702", color: "#cfa43c", dash: "", width: 1.85, defaultOn: false },
    { key: "etf_bond", group: "etf", name: "7-10年国开债 009803", color: "#4e7fb8", dash: "", width: 1.85, defaultOn: false },
  ];

  const ETF_KEY_BY_CODE = {
    CHINEXT: "etf_chinext",
    DIV_LOWVOL: "etf_div",
    GOLD: "etf_gold",
    LONG_BOND: "etf_bond",
    CASH: "etf_cash",
  };

  const buckets = [
    { code: "CHINEXT", name: "创业板 004744", color: "#d95f4e", realFrom: "2017-06-05", meta: "易方达 · 7天免赎", proxyMeta: "110026代理" },
    { code: "DIV_LOWVOL", name: "红利低波 020603", color: "#2e8b6e", realFrom: "2019-07-15", meta: "易方达 · 7天免赎", proxyMeta: "H20269代理" },
    { code: "GOLD", name: "黄金 008702", color: "#cfa43c", realFrom: "2013-08-22", meta: "华夏 · 7天免赎", proxyMeta: "金价代理" },
    { code: "LONG_BOND", name: "7-10年国开债 009803", color: "#4e7fb8", realFrom: "2016-09-26", meta: "易方达 · 7天免赎", proxyMeta: "国债代理" },
    { code: "CASH", name: "余额宝现金", color: "#cfd6ce", realFrom: "2012-01-01", meta: "000198 · 活期生息", proxyMeta: "" },
  ];

  let activeHMode = "cn_m";
  let metricMode = "equity"; // "equity" (万元) | "return" (区间收益率 %)
  let first = 0;
  let end = last;
  let selected = last;
  const shown = new Set(series.filter(item => item.defaultOn).map(item => item.key));
  let layout;
  let holdingsLayout;

  const curHoldings = () => holdingsAll[activeHMode];
  const holdingValue = (code, idx) => {
    const h = curHoldings();
    return code === "CASH" ? h.cash[idx] : h.value[code][idx];
  };

  // Plot value at index i under active metricMode
  function plotVal(key, idx) {
    const arr = values[key];
    if (metricMode === "return") {
      return (arr[idx] / arr[first] - 1) * 100;
    }
    return arr[idx];
  }

  function attrs(el, props) {
    for (const [k, v] of Object.entries(props)) el.setAttribute(k, v);
    return el;
  }

  function svg(tag, props, text) {
    const el = attrs(document.createElementNS("http://www.w3.org/2000/svg", tag), props);
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function lowerBound(list, val) {
    let lo = 0, hi = list.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (list[mid] < val) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }

  function nearestDay(t) {
    const r = clamp(lowerBound(times, t), first, end);
    const l = Math.max(first, r - 1);
    return t - times[l] < times[r] - t ? l : r;
  }

  function rangeStats(arr, s, e) {
    const startVal = arr[s];
    const endVal = arr[e];
    const ret = (endVal / startVal - 1) * 100;
    const yrs = Math.max((times[e] - times[s]) / (365.25 * dayMs), 1 / 252);
    const cagr = yrs >= 0.5 ? ((Math.pow(endVal / startVal, 1 / yrs) - 1) * 100) : null;
    let peak = -Infinity, mdd = 0;
    for (let i = s; i <= e; i++) {
      if (arr[i] > peak) peak = arr[i];
      const dd = (arr[i] / peak - 1) * 100;
      if (dd < mdd) mdd = dd;
    }
    return { ret, cagr, mdd };
  }

  function syncEtfToggleLabel() {
    const etfKeys = series.filter(s => s.group === "etf").map(s => s.key);
    const allOn = etfKeys.every(k => shown.has(k));
    get("btn-toggle-etfs").textContent = allOn ? "隐藏全部 ETF 曲线" : "全部叠加 ETF 曲线";
    for (const item of series) {
      item.btn.setAttribute("aria-pressed", shown.has(item.key));
    }
  }

  function initializeHoldings() {
    for (const b of buckets) {
      const li = document.createElement("li");
      const sw = document.createElement("span");
      sw.className = "asset-swatch";
      sw.style.backgroundColor = b.color;
      sw.setAttribute("aria-hidden", "true");
      const label = document.createElement("span");
      label.textContent = b.name.split(" ")[0];
      b.readout = document.createElement("strong");
      li.append(sw, label, b.readout);
      get("holdings-keys").append(li);

      b.area = svg("path", { fill: b.color, "fill-opacity": 0.90 });
      get("holdings-areas").append(b.area);

      b.row = document.createElement("tr");
      b.nameCell = document.createElement("td");
      b.dayRetCell = document.createElement("td");
      b.spanRetCell = document.createElement("td");
      b.qtyCell = document.createElement("td");
      b.valCell = document.createElement("td");
      b.wCell = document.createElement("td");
      b.row.append(b.nameCell, b.dayRetCell, b.spanRetCell, b.qtyCell, b.valCell, b.wCell);
      get("holdings-table").append(b.row);
    }
  }

  function selectHoldings(dateStr) {
    const h = curHoldings();
    const account = h.equity[selected];
    const dateLabel = get("holdings-date");
    dateLabel.dateTime = dateStr;
    dateLabel.textContent = dateStr;

    for (const b of buckets) {
      const val = holdingValue(b.code, selected);
      const w = account > 0 ? val / account : 0;
      b.readout.textContent = percent.format(w);
      // Show all 4 ETFs even when 0% so users can always inspect each ETF's daily & interval return in the table
      b.row.hidden = false;
      b.row.style.opacity = (b.code !== "CASH" && val <= 0.5) ? "0.62" : "1";

      const isProxy = dateStr < b.realFrom;
      b.nameCell.textContent = b.name;
      const metaSpan = document.createElement("span");
      metaSpan.className = "holding-type";
      metaSpan.textContent = b.meta;
      b.nameCell.append(metaSpan);
      if (isProxy && b.proxyMeta) {
        const badge = document.createElement("span");
        badge.className = "badge-proxy";
        badge.textContent = b.proxyMeta;
        b.nameCell.append(badge);
      }

      const etfKey = ETF_KEY_BY_CODE[b.code];
      if (etfKey) {
        const arr = values[etfKey];
        const dRet = selected > 0 ? (arr[selected] / arr[selected - 1] - 1) * 100 : 0;
        const sRet = (arr[selected] / arr[first] - 1) * 100;
        b.dayRetCell.textContent = fmtSignedPct(dRet, 2);
        b.dayRetCell.className = signClass(dRet);
        b.spanRetCell.textContent = fmtSignedPct(sRet, 1);
        b.spanRetCell.className = signClass(sRet);
      } else {
        b.dayRetCell.textContent = "—";
        b.dayRetCell.className = "flat";
        b.spanRetCell.textContent = "—";
        b.spanRetCell.className = "flat";
      }

      if (b.code === "CASH") {
        b.qtyCell.textContent = "—";
      } else if (val <= 0.5) {
        b.qtyCell.textContent = "0 份";
      } else {
        const unitLabel = isProxy ? " 模拟份" : " 份";
        b.qtyCell.textContent = quantities.format(h.units[b.code][selected]) + unitLabel;
      }
      b.valCell.textContent = rmbDec.format(val);
      b.wCell.textContent = percent.format(w);
    }
    const x = holdingsLayout.x(times[selected]);
    attrs(get("holdings-cursor"), { x1: x, x2: x, y1: holdingsLayout.top, y2: holdingsLayout.bottom });
  }

  function selectDay(index, announce = false) {
    selected = clamp(index, first, end);
    const dateStr = dates[selected];
    const x = layout.x(times[selected]);
    get("selected-day").textContent = dateStr;
    get("selected-span").textContent = selected === first ? "（区间起点）" : `（自 ${dates[first]} 起）`;
    get("prev").disabled = selected === first;
    get("next").disabled = selected === end;
    attrs(get("cursor-line"), { x1: x, x2: x, y1: layout.top, y2: layout.bottom });

    const summary = [dateStr];
    for (const item of series) {
      const arr = values[item.key];
      const amount = arr[selected];
      const spanRatio = arr[selected] / arr[first] - 1;
      const spanPct = spanRatio * 100;
      // Equivalent RMB profit if investing ¥200,000 at interval start dates[first]
      const spanProfit = INIT_CAP * spanRatio;
      const visible = shown.has(item.key);

      if (metricMode === "return") {
        item.amount.textContent = fmtSignedPct(spanPct, 1);
        item.amount.className = "amount " + signClass(spanPct);
        item.retPill.textContent = fmtSignedRmb(spanProfit);
        item.retPill.className = "ret-pill " + signClass(spanProfit);
        item.pnlLine.textContent = `全程净值 ${rmb.format(amount)} · 较起点收益 ${fmtSignedRmb(spanProfit)}`;
      } else {
        item.amount.textContent = rmb.format(amount);
        item.amount.className = "amount";
        item.retPill.textContent = fmtSignedPct(spanPct, 1);
        item.retPill.className = "ret-pill " + signClass(spanPct);
        const totalPnl = amount - INIT_CAP;
        item.pnlLine.textContent = first === 0
          ? `累计收益 ${fmtSignedRmb(totalPnl)}`
          : `区间20万收益 ${fmtSignedRmb(spanProfit)}`;
      }

      item.path.style.display = visible ? "" : "none";
      item.marker.style.display = visible ? "" : "none";
      attrs(item.marker, { cx: x, cy: visible ? layout.y(plotVal(item.key, selected)) : layout.bottom });
      if (visible) summary.push(`${item.name} ${fmtSignedPct(spanPct, 1)}`);
    }
    selectHoldings(dateStr);
    if (announce) {
      get("selection-status").textContent = summary.join("，");
    }
  }

  function tickValues(low, high, logarithmic, pixels) {
    const count = Math.max(2, Math.floor(pixels / 44));
    const min = logarithmic ? Math.exp(low) : low;
    const max = logarithmic ? Math.exp(high) : high;
    if (logarithmic) {
      const candidates = [];
      let prev = -Infinity;
      for (let p = Math.floor(Math.log10(min)); p <= Math.ceil(Math.log10(max)); p++) {
        for (const m of [1, 1.5, 2, 3, 5, 7]) {
          const val = m * 10 ** p;
          const pos = pixels * (Math.log(val) - low) / (high - low);
          if (pos >= 2 && pos <= pixels - 2 && pos - prev >= 30) {
            candidates.push(val);
            prev = pos;
          }
        }
      }
      if (candidates.length >= 3) return candidates;
    }
    const gap = Math.max((max - min) / count, 1e-6);
    const mag = 10 ** Math.floor(Math.log10(gap));
    const step = ([1, 2, 2.5, 5, 10].find(m => m * mag >= gap) ?? 10) * mag;
    const ticks = [];
    for (let i = Math.ceil(min / step); i * step <= max; i++) ticks.push(i * step);
    return ticks;
  }

  function dateTicks(tStart, tEnd, width) {
    const span = tEnd - tStart;
    if (span > 3.5 * 365.25 * dayMs) {
      const targetYears = span / (365.25 * dayMs * Math.max(1, Math.ceil(width / 88)));
      const step = [1, 2, 3, 4, 5].find(y => y >= targetYears) ?? 5;
      const startYear = new Date(tStart).getUTCFullYear();
      const ticks = [];
      for (let yr = Math.ceil(startYear / step) * step; Date.UTC(yr, 0) <= tEnd; yr += step) {
        const t = Date.UTC(yr, 0);
        if (t >= tStart) ticks.push({ time: t, label: String(yr), anchor: "middle" });
      }
      return ticks;
    }
    const count = Math.min(end - first, Math.max(1, Math.floor(width / 88)));
    const ticks = [];
    for (let i = 0; i <= count; i++) {
      const idx = nearestDay(tStart + span * (count ? i / count : 0.5));
      const anchor = !count ? "middle" : i === 0 ? "start" : i === count ? "end" : "middle";
      ticks.push({ time: times[idx], label: dates[idx], anchor });
    }
    return ticks;
  }

  function drawHoldings(tStart, tEnd) {
    const width = holdingsChart.clientWidth;
    const height = holdingsChart.clientHeight;
    if (!width || !height) return;
    const { left, right, x, time } = layout;
    const top = 6;
    const bottom = height - 25;
    const y = frac => bottom - frac * (bottom - top);
    holdingsLayout = { left, right, top, bottom, x, time };
    attrs(holdingsChart, { viewBox: `0 0 ${width} ${height}` });
    attrs(get("holdings-hit"), { x: left, y: top, width: right - left, height: bottom - top });

    const h = curHoldings();
    const edges = buckets.map(() => []);
    const pts = [];
    const stride = Math.max(1, Math.floor((end - first) / Math.max(300, width)));
    for (let i = first; i <= end; i += stride) pts.push({ index: i, x: x(times[i]) });
    if (pts.length && pts[pts.length - 1].index !== end) pts.push({ index: end, x: x(times[end]) });
    if (first === end) pts.splice(0, 1, { index: first, x: left }, { index: first, x: right });

    const floor = pts.map(p => p.x.toFixed(1) + "," + bottom);
    for (const p of pts) {
      let tot = 0;
      const eq = h.equity[p.index] || 1;
      for (const [bi, b] of buckets.entries()) {
        tot += holdingValue(b.code, p.index);
        const frac = bi === buckets.length - 1 ? 1 : Math.min(1, tot / eq);
        edges[bi].push(p.x.toFixed(1) + "," + y(frac).toFixed(1));
      }
    }
    for (const [bi, b] of buckets.entries()) {
      const lower = bi === 0 ? floor : edges[bi - 1];
      b.area.setAttribute("d", "M" + edges[bi].join("L") + "L" + [...lower].reverse().join("L") + "Z");
    }

    const grid = [];
    for (const v of [0, 0.25, 0.5, 0.75, 1]) {
      const row = y(v);
      grid.push(svg("line", { x1: left, x2: right, y1: row, y2: row, stroke: "#ffffff", "stroke-opacity": 0.55 }));
      grid.push(svg("text", { x: left - 8, y: Math.max(12, row + 4), "text-anchor": "end", class: "axis-label" }, Math.round(v * 100) + "%"));
    }
    for (const tk of dateTicks(tStart, tEnd, right - left)) {
      grid.push(svg("text", { x: x(tk.time), y: bottom + 18, "text-anchor": tk.anchor, class: "axis-label" }, tk.label));
    }
    get("holdings-axis").replaceChildren(...grid);
  }

  function draw() {
    const width = chart.clientWidth;
    const height = chart.clientHeight;
    if (!width || !height) return;
    const left = width < 480 ? 58 : 68;
    const right = width - 18;
    const top = 24;
    const bottom = height - 30;
    const isReturn = metricMode === "return";
    const logarithmic = !isReturn && scale.value === "log";
    get("scale-wrap").style.opacity = isReturn ? "0.42" : "1";
    scale.disabled = isReturn;
    const transform = logarithmic ? Math.log : v => v;

    let min = Infinity, max = -Infinity;
    for (const k of shown) {
      for (let i = first; i <= end; i++) {
        const pv = plotVal(k, i);
        if (pv < min) min = pv;
        if (pv > max) max = pv;
      }
    }
    if (isReturn) {
      min = Math.min(min, 0);
      max = Math.max(max, 0);
    }
    const lower = transform(min), upper = transform(max);
    const pad = Math.max((upper - lower) * 0.08, logarithmic ? 0.005 : (isReturn ? 2.0 : 2000));
    const low = lower - pad, high = upper + pad;
    const tStart = times[first] - (first === end ? dayMs : 0);
    const tEnd = times[end] + (first === end ? dayMs : 0);
    const tSpan = tEnd - tStart;
    const x = t => left + (t - tStart) * (right - left) / tSpan;
    const y = v => bottom - (transform(v) - low) * (bottom - top) / (high - low);
    const time = px => tStart + (px - left) * tSpan / (right - left);
    layout = { left, right, top, bottom, x, y, time };

    attrs(chart, { viewBox: `0 0 ${width} ${height}` });
    attrs(hitArea, { x: left, y: top, width: right - left, height: bottom - top });

    const grid = [svg("text", { x: left, y: 14, class: "axis-label" }, isReturn ? "区间收益率 (%)" : "万元 (RMB)")];
    for (const v of tickValues(low, high, logarithmic, bottom - top)) {
      const row = y(v);
      const isZero = isReturn && Math.abs(v) < 1e-6;
      grid.push(svg("line", { x1: left, x2: right, y1: row, y2: row, class: isZero ? "zero-line" : "grid" }));
      const lbl = isReturn ? `${v >= 0 ? "+" : ""}${Math.round(v)}%` : axisNumber.format(v / 1e4);
      grid.push(svg("text", { x: left - 8, y: row + 4, "text-anchor": "end", class: "axis-label" }, lbl));
    }
    for (const tk of dateTicks(tStart, tEnd, right - left)) {
      const col = x(tk.time);
      grid.push(svg("line", { x1: col, x2: col, y1: top, y2: bottom, class: "grid" }));
      grid.push(svg("text", { x: col, y: bottom + 20, "text-anchor": tk.anchor, class: "axis-label" }, tk.label));
    }
    get("grid").replaceChildren(...grid);

    const stride = Math.max(1, Math.floor((end - first) / Math.max(450, width)));
    for (const item of series) {
      const st = rangeStats(values[item.key], first, end);
      const cagrTxt = st.cagr !== null ? ` · 年化 ${fmtSignedPct(st.cagr, 1)}` : "";
      item.subStat.textContent = `全段 ${fmtSignedPct(st.ret, 1)}${cagrTxt} · 回撤 ${st.mdd.toFixed(1)}%`;
      if (!shown.has(item.key)) continue;
      const pts = [];
      for (let i = first; i <= end; i += stride) {
        pts.push(`${x(times[i]).toFixed(1)},${y(plotVal(item.key, i)).toFixed(1)}`);
      }
      if ((end - first) % stride !== 0) {
        pts.push(`${x(times[end]).toFixed(1)},${y(plotVal(item.key, end)).toFixed(1)}`);
      }
      item.path.setAttribute("d", `M${pts.join("L")}`);
    }
    drawHoldings(tStart, tEnd);
    renderAttribution();
    selectDay(selected);
  }

  function renderAttribution() {
    const h = curHoldings();
    const modeNames = {
      cn_m: "方案 CN-M (50%A+50%Steady)",
      cn_v12: "方案 CN-V12 (4选2控波动)",
      cn_a: "方案 CN-A (4选2进攻)",
      cn_steady: "方案 CN-Steady (4选3稳健)",
    };
    const modeName = modeNames[activeHMode] || activeHMode;
    get("attrib-title").textContent = `📊 当前区间 · 策略内各 ETF 真实贡献收益（${modeName}）`;

    const eqStart = h.equity[first] || INIT_CAP;
    const eqEnd = h.equity[end] || eqStart;
    const scale = INIT_CAP / eqStart;
    const stratProfit = (eqEnd - eqStart) * scale;
    const stratRet = (eqEnd / eqStart - 1) * 100;
    const spanDays = Math.max(end - first, 1);

    get("attrib-summary").innerHTML =
      `${dates[first]} → ${dates[end]} · 区间起投 ¥200,000 策略总盈亏 <strong class="${signClass(stratProfit)}">${fmtSignedRmb(stratProfit)} (${fmtSignedPct(stratRet, 1)})</strong>`;

    const rows = [];
    let sumPnl = 0;
    for (const b of buckets) {
      const etfKey = ETF_KEY_BY_CODE[b.code];
      const arr = values[etfKey];
      let pnl = 0;
      let heldDays = 0;
      let heldGrowth = 1.0;
      let wSum = 0;

      for (let i = first; i <= end; i++) {
        const eqI = h.equity[i] || 1;
        wSum += holdingValue(b.code, i) / eqI;
        if (i === first) continue;
        const prevVal = holdingValue(b.code, i - 1);
        const prevEq = h.equity[i - 1] || 1;
        const r = arr[i - 1] > 0 ? (arr[i] / arr[i - 1] - 1) : 0;
        pnl += prevVal * r * scale;
        if (prevVal / prevEq > 0.01) {
          heldDays++;
          heldGrowth *= (1 + r);
        }
      }
      sumPnl += pnl;
      const heldTwr = heldDays > 0 ? (heldGrowth - 1) * 100 : 0;
      const bhTwr = arr[first] > 0 ? (arr[end] / arr[first] - 1) * 100 : 0;
      const avgW = (wSum / (end - first + 1)) * 100;
      const heldPct = (heldDays / spanDays) * 100;
      rows.push({ b, pnl, heldTwr, bhTwr, heldDays, heldPct, avgW });
    }

    const maxAbsPnl = Math.max(1, ...rows.map(r => Math.abs(r.pnl)));
    const tbody = get("attrib-table");
    let html = "";
    for (const r of rows) {
      const sharePct = Math.abs(stratProfit) > 10 ? (r.pnl / Math.abs(stratProfit)) * 100 : 0;
      const barW = Math.min(100, (Math.abs(r.pnl) / maxAbsPnl) * 100).toFixed(1);
      const shareTxt = stratProfit > 10
        ? `${(r.pnl / stratProfit * 100).toFixed(1)}%`
        : `${r.pnl >= 0 ? "+" : ""}${sharePct.toFixed(1)}%`;
      html += `<tr>
        <td><span class="asset-swatch" style="background:${r.b.color};vertical-align:-1px;margin-right:6px;"></span><strong>${r.b.name}</strong></td>
        <td class="${signClass(r.pnl)}" style="font-weight:700;">${fmtSignedRmb(r.pnl)}</td>
        <td>
          <span class="share-bar-wrap">
            <span>${shareTxt}</span>
            <span class="share-bar-track"><span class="share-bar-fill" style="width:${barW}%;background:${r.b.color};"></span></span>
          </span>
        </td>
        <td class="${signClass(r.heldTwr)}" style="font-weight:650;">${r.heldDays > 0 ? fmtSignedPct(r.heldTwr, 1) : "未持有"}</td>
        <td class="${signClass(r.bhTwr)}">${fmtSignedPct(r.bhTwr, 1)}</td>
        <td>${r.heldDays}天 (${r.heldPct.toFixed(0)}%) · 均仓 ${r.avgW.toFixed(1)}%</td>
      </tr>`;
    }
    html += `<tr class="total-row">
      <td>合计（${modeName}）</td>
      <td class="${signClass(sumPnl)}">${fmtSignedRmb(sumPnl)}</td>
      <td>100.0%</td>
      <td class="${signClass(stratRet)}">${fmtSignedPct(stratRet, 1)}</td>
      <td>—</td>
      <td>${end - first + 1} 交易日 · 100%</td>
    </tr>`;
    tbody.innerHTML = html;
  }

  function setRange(start, stop, preset) {
    first = start;
    end = stop;
    selected = end;
    startInput.value = dates[first];
    endInput.value = dates[end];
    for (const btn of presets) btn.setAttribute("aria-pressed", btn.dataset.range === preset);
    get("range-error").textContent = "";
    get("window-label").textContent = `${dates[first]} 至 ${dates[end]} · ${(end - first + 1).toLocaleString("zh-CN")} 个交易日`;
    draw();
  }

  function useDates(start, stop, preset) {
    const from = lowerBound(dates, start);
    const stopIdx = lowerBound(dates, stop);
    const through = dates[stopIdx] === stop ? stopIdx : stopIdx - 1;
    if (from > through) {
      get("range-error").textContent = start > stop ? "结束日期必须不早于开始日期。" : "这个日期范围内没有交易日。";
      return;
    }
    setRange(from, through, preset);
  }

  for (const item of series) {
    const stroke = { stroke: item.color, "stroke-width": item.width, "stroke-dasharray": item.dash };
    item.path = svg("path", { class: "trace", ...stroke });
    item.marker = svg("circle", { r: 4, fill: item.color, stroke: "#ffffff", "stroke-width": 1.4 });

    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute("aria-pressed", shown.has(item.key));
    btn.style.setProperty("--series", item.color);
    item.btn = btn;

    const key = document.createElement("span");
    key.className = "key";
    const sw = svg("svg", { class: "swatch", viewBox: "0 0 22 8", "aria-hidden": "true" });
    sw.append(svg("line", { x1: 0, x2: 22, y1: 4, y2: 4, ...stroke }));
    key.append(sw, item.name);

    const amountRow = document.createElement("span");
    amountRow.className = "amount-row";
    item.amount = document.createElement("span");
    item.amount.className = "amount";
    item.retPill = document.createElement("span");
    item.retPill.className = "ret-pill";
    amountRow.append(item.amount, item.retPill);

    item.pnlLine = document.createElement("span");
    item.pnlLine.className = "pnl-line";
    item.subStat = document.createElement("span");
    item.subStat.className = "sub-stat";

    btn.append(key, amountRow, item.pnlLine, item.subStat);
    btn.addEventListener("click", () => {
      if (shown.has(item.key) && shown.size === 1) return;
      if (shown.has(item.key)) shown.delete(item.key);
      else shown.add(item.key);
      syncEtfToggleLabel();
      draw();
      selectDay(selected, true);
    });
    get(item.group === "strat" ? "series-strat" : "series-etf").append(btn);
    get("crosshair").append(item.marker);
  }
  get("traces").append(...[...series].reverse().map(item => item.path));

  get("btn-toggle-etfs").addEventListener("click", () => {
    const etfKeys = series.filter(s => s.group === "etf").map(s => s.key);
    const allOn = etfKeys.every(k => shown.has(k));
    if (allOn) {
      etfKeys.forEach(k => shown.delete(k));
      if (shown.size === 0) shown.add("cn_a");
    } else {
      etfKeys.forEach(k => shown.add(k));
    }
    syncEtfToggleLabel();
    draw();
  });

  get("btn-only-etfs").addEventListener("click", () => {
    shown.clear();
    shown.add("cn_m");
    series.filter(s => s.group === "etf").forEach(s => shown.add(s.key));
    syncEtfToggleLabel();
    draw();
  });

  for (const btn of metricButtons) {
    btn.addEventListener("click", () => {
      metricMode = btn.dataset.metric;
      for (const b of metricButtons) b.setAttribute("aria-pressed", b.dataset.metric === metricMode);
      draw();
    });
  }

  for (const inp of [startInput, endInput]) {
    inp.min = dates[0];
    inp.max = dates[last];
  }

  for (const btn of presets) {
    btn.addEventListener("click", () => {
      const r = btn.dataset.range;
      if (r === "all") setRange(0, last, r);
      else if (r === "pre2025") useDates(dates[0], "2024-12-31", r);
      else if (r === "live") useDates("2021-03-01", dates[last], r);
      else if (r === "crash2015") useDates("2015-04-01", "2016-12-30", r);
      else if (r === "bear2022") useDates("2022-01-04", "2024-09-30", r);
      else {
        const dt = new Date(times[last]);
        dt.setUTCFullYear(dt.getUTCFullYear() - Number(r));
        useDates(dt.toISOString().slice(0, 10), dates[last], r);
      }
    });
  }

  for (const btn of modeButtons) {
    btn.addEventListener("click", () => {
      activeHMode = btn.dataset.hmode;
      for (const b of modeButtons) b.setAttribute("aria-pressed", b.dataset.hmode === activeHMode);
      const titles = {
        cn_m: "方案 CN-M 收盘持仓（50%A + 50%Steady 折中均衡）",
        cn_v12: "方案 CN-V12 收盘持仓（4选2 · 波动率上限12%）",
        cn_a: "方案 CN-A 收盘持仓（4选2进攻）",
        cn_steady: "方案 CN-Steady 收盘持仓（4选3稳健）",
      };
      const shortNames = { cn_m: "方案 CN-M", cn_v12: "方案 CN-V12", cn_a: "方案 CN-A", cn_steady: "方案 CN-Steady" };
      get("holdings-heading").textContent = titles[activeHMode];
      get("table-caption").textContent = `当日持仓与各 ETF 收益明细（${shortNames[activeHMode]} · 全额扣除 C 类运作费）`;
      draw();
    });
  }

  get("range-form").addEventListener("submit", e => {
    e.preventDefault();
    useDates(startInput.value, endInput.value, "custom");
  });
  scale.addEventListener("change", draw);
  get("prev").addEventListener("click", () => selectDay(selected - 1, true));
  get("next").addEventListener("click", () => selectDay(selected + 1, true));

  function navigateDay(e) {
    const idx = { ArrowLeft: selected - 1, ArrowRight: selected + 1, Home: first, End: end }[e.key];
    if (idx === undefined) return;
    e.preventDefault();
    selectDay(idx, true);
  }

  function bindChartNavigation(el, surface, selection, getLayout) {
    let dragX = null;
    const pointerX = e => {
      const plot = getLayout();
      return clamp(e.clientX - el.getBoundingClientRect().left, plot.left, plot.right);
    };
    const clearBrush = () => {
      dragX = null;
      selection.setAttribute("visibility", "hidden");
    };
    el.addEventListener("keydown", navigateDay);
    surface.addEventListener("pointerdown", e => {
      if (e.pointerType !== "mouse" || e.button !== 0) return;
      dragX = pointerX(e);
      surface.setPointerCapture(e.pointerId);
    });
    surface.addEventListener("pointermove", e => {
      if (e.pointerType === "touch") return;
      const plot = getLayout();
      const x = pointerX(e);
      if (dragX !== null) {
        attrs(selection, { x: Math.min(dragX, x), y: plot.top, width: Math.abs(x - dragX), height: plot.bottom - plot.top, visibility: "visible" });
      } else {
        selectDay(nearestDay(plot.time(x)));
      }
    });
    surface.addEventListener("pointerup", e => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      const plot = getLayout();
      const x = pointerX(e);
      const idx = nearestDay(plot.time(x));
      const origin = dragX;
      clearBrush();
      if (origin !== null && Math.abs(x - origin) > 12) {
        const other = nearestDay(plot.time(origin));
        if (other !== idx) {
          setRange(Math.min(idx, other), Math.max(idx, other), "custom");
          return;
        }
      }
      selectDay(idx, true);
    });
    surface.addEventListener("pointercancel", clearBrush);
    surface.addEventListener("lostpointercapture", clearBrush);
  }

  initializeHoldings();
  syncEtfToggleLabel();
  bindChartNavigation(chart, hitArea, brush, () => layout);
  bindChartNavigation(holdingsChart, get("holdings-hit"), get("holdings-brush"), () => holdingsLayout);
  new ResizeObserver(draw).observe(chart);
  window.addEventListener("themechange", draw);
  setRange(0, last, "all");
</script>
</body>
</html>
"""


def build_interactive_html(output_path: Path = OUT_HTML, downsample_step: int = 1) -> Path:
    prices, cash = load_data()
    assets4 = ["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"]

    cfg_a = StrategyConfig("CN-A", assets4, safe_asset="CASH", top_k=2, no_trade_band=0.05, initial_capital=200_000.0)
    cfg_s = StrategyConfig("CN-Steady", assets4, safe_asset="CASH", top_k=3, no_trade_band=0.05, initial_capital=200_000.0)
    cfg_m = StrategyConfig("CN-M", assets4, safe_asset="CASH", top_k=2, no_trade_band=0.05, initial_capital=200_000.0, blend_sub_configs=[cfg_a, cfg_s])
    cfg_v12 = CN_V12.engine_config("CN-V12", initial_capital=200_000.0)

    res_a = run_backtest(prices, cash, cfg_a, start_date=LONG_START)
    res_s = run_backtest(prices, cash, cfg_s, start_date=LONG_START)
    res_m = run_backtest(prices, cash, cfg_m, start_date=LONG_START)
    res_v12 = run_backtest(prices, cash, cfg_v12, start_date=LONG_START)
    bm_6040 = run_static_rebalanced(prices, {"CSI300": 0.6, "LONG_BOND": 0.4}, LONG_START, initial_capital=200_000.0)
    bm_300 = run_buy_and_hold(prices["CSI300"], LONG_START, initial_capital=200_000.0)

    # Individual core ETF buy-and-hold curves (same ¥200,000 initial capital)
    etf_chinext = run_buy_and_hold(prices["CHINEXT"], LONG_START, initial_capital=200_000.0)
    etf_div = run_buy_and_hold(prices["DIV_LOWVOL"], LONG_START, initial_capital=200_000.0)
    etf_gold = run_buy_and_hold(prices["GOLD"], LONG_START, initial_capital=200_000.0)
    etf_bond = run_buy_and_hold(prices["LONG_BOND"], LONG_START, initial_capital=200_000.0)
    etf_cash = run_buy_and_hold(cash, LONG_START, initial_capital=200_000.0)

    dates = res_a.nav.index
    if downsample_step > 1:
        idx = list(range(0, len(dates), downsample_step))
        if idx[-1] != len(dates) - 1:
            idx.append(len(dates) - 1)
        dates = dates[idx]

    unit_navs = {
        a: load_unit_nav_aligned(info[0], dates, prices[a])
        for a, info in REAL_FUND_INFO.items()
    }

    equity_payload = {
        "dates": [d.strftime("%Y-%m-%d") for d in dates],
        "values": {
            "cn_m": [float(x) for x in res_m.nav.reindex(dates).round(1).values],
            "cn_v12": [float(x) for x in res_v12.nav.reindex(dates).round(1).values],
            "cn_a": [float(x) for x in res_a.nav.reindex(dates).round(1).values],
            "cn_steady": [float(x) for x in res_s.nav.reindex(dates).round(1).values],
            "bm_6040": [float(x) for x in bm_6040.reindex(dates).round(1).values],
            "bm_300": [float(x) for x in bm_300.reindex(dates).round(1).values],
            "etf_chinext": [float(x) for x in etf_chinext.reindex(dates).round(1).values],
            "etf_div": [float(x) for x in etf_div.reindex(dates).round(1).values],
            "etf_gold": [float(x) for x in etf_gold.reindex(dates).round(1).values],
            "etf_bond": [float(x) for x in etf_bond.reindex(dates).round(1).values],
            "etf_cash": [float(x) for x in etf_cash.reindex(dates).round(1).values],
        },
    }

    holdings_payload = {
        "cn_m": extract_holdings_payload(res_m, prices, unit_navs, dates),
        "cn_v12": extract_holdings_payload(res_v12, prices, unit_navs, dates),
        "cn_a": extract_holdings_payload(res_a, prices, unit_navs, dates),
        "cn_steady": extract_holdings_payload(res_s, prices, unit_navs, dates),
    }

    html = (
        HTML_TEMPLATE.replace("__START_DATE__", dates[0].strftime("%Y-%m-%d"))
        .replace("__END_DATE__", dates[-1].strftime("%Y-%m-%d"))
        .replace("__DAY_COUNT__", f"{len(dates):,}")
        .replace("__EQUITY_JSON__", json.dumps(equity_payload, separators=(",", ":")))
        .replace("__HOLDINGS_JSON__", json.dumps(holdings_payload, separators=(",", ":")))
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    size_kb = output_path.stat().st_size / 1024.0
    print(f"已生成交互式 HTML：{output_path} ({len(dates)} 天, {size_kb:.1f} KB)")
    return output_path


if __name__ == "__main__":
    build_interactive_html(OUT_HTML, downsample_step=1)
    build_interactive_html(DOCS_HTML, downsample_step=1)

#!/usr/bin/env python3
"""
Generate publication-grade A4 high-resolution logic & execution flowchart PNG
for Scheme CN-A (Ant Fortune 200,000 RMB) at 1654 x 2339 px (200 DPI A4 portrait).

Renders crisp HTML/CSS/SVG via headless Google Chrome with Noto Sans CJK SC typography.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_PNG = ROOT / "docs" / "scheme_cn_logic_flowchart_a4.png"

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 827px;
    height: 1170px;
    overflow: hidden;
    background: #f8fafc;
    font-family: "Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC", -apple-system, sans-serif;
    color: #0f172a;
    -webkit-font-smoothing: antialiased;
  }
  .page {
    width: 827px;
    height: 1170px;
    padding: 11px 16px 10px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background: #f8fafc;
  }

  /* HEADER BANNER */
  .banner {
    background: linear-gradient(135deg, #0f172a 0%, #172554 55%, #1d4ed8 100%);
    color: #fff;
    border-radius: 10px;
    padding: 10px 14px 9px;
    box-shadow: 0 4px 12px rgba(15,23,42,0.14);
  }
  .banner-top {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 7px;
  }
  .banner h1 {
    font-size: 20px;
    font-weight: 900;
    letter-spacing: 0.4px;
    line-height: 1.2;
  }
  .banner .sub {
    font-size: 9px;
    color: #cbd5e1;
    margin-top: 2.5px;
  }
  .banner-badge {
    background: rgba(255,255,255,0.12);
    border: 1px solid rgba(255,255,255,0.24);
    border-radius: 7px;
    padding: 4px 9px;
    text-align: right;
    font-size: 8.5px;
    line-height: 1.35;
    flex-shrink: 0;
  }
  .banner-badge strong { font-size: 9.2px; color: #fff; display: block; }
  .banner-chips {
    display: grid;
    grid-template-columns: 1.18fr 1.24fr 1.12fr 1.06fr;
    gap: 5px;
  }
  .bchip {
    background: rgba(255,255,255,0.11);
    border: 1px solid rgba(255,255,255,0.18);
    border-radius: 6px;
    padding: 3px 6px;
    font-size: 7.75px;
    color: #e2e8f0;
    white-space: nowrap;
  }
  .bchip b { color: #fff; }

  /* SECTION HEADERS */
  .sec-hd {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 5px;
  }
  .sec-hd-l {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .sec-num {
    width: 17px;
    height: 17px;
    border-radius: 50%;
    background: #1d4ed8;
    color: #fff;
    font-size: 10px;
    font-weight: 900;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .sec-num.red { background: #dc2626; }
  .sec-num.purple { background: #6d28d9; }
  .sec-title { font-size: 11.8px; font-weight: 900; color: #0f172a; }
  .sec-note { font-size: 8px; color: #64748b; }

  /* SECTION 1: 4 STEP CARDS */
  .step-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 7px;
  }
  .scard {
    background: #fff;
    border-radius: 8px;
    padding: 7px 8px;
    border: 1px solid #cbd5e1;
    border-top-width: 3px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }
  .scard.blue { border-top-color: #2563eb; background: #f8fbff; }
  .scard.green { border-top-color: #059669; background: #f5fdf9; }
  .scard.amber { border-top-color: #d97706; background: #fffcf3; }
  .scard.purple { border-top-color: #7c3aed; background: #faf7ff; }
  .stag {
    display: inline-block;
    font-size: 7.4px;
    font-weight: 800;
    color: #fff;
    padding: 1.5px 5px;
    border-radius: 4px;
    margin-right: 4px;
  }
  .scard.blue .stag { background: #2563eb; }
  .scard.green .stag { background: #059669; }
  .scard.amber .stag { background: #d97706; }
  .scard.purple .stag { background: #7c3aed; }
  .stitle { font-size: 9.2px; font-weight: 800; color: #0f172a; }
  .sbody { font-size: 7.7px; color: #334155; line-height: 1.42; margin-top: 4px; }
  .sbody b { color: #0f172a; }
  .sprune {
    margin-top: 5px;
    padding-top: 4px;
    border-top: 1px dashed #cbd5e1;
    font-size: 7.3px;
    color: #b91c1c;
    line-height: 1.35;
  }

  /* SECTION 2: MAIN FLOWCHART + DARK SIDEBAR */
  .s2-wrap {
    display: grid;
    grid-template-columns: 1fr 242px;
    gap: 8px;
    align-items: stretch;
  }
  .flow-col {
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 0;
  }
  .arrow-down {
    height: 9px;
    display: flex;
    justify-content: center;
    align-items: center;
  }
  .fbox {
    background: #fff;
    border: 1.2px solid #cbd5e1;
    border-radius: 8px;
    padding: 5.5px 8.5px;
  }
  .fbox.navy { border-color: #94a3b8; background: #f8fafc; }
  .fbox.blue { border-color: #93c5fd; background: #f0f7ff; }
  .fbox.teal { border-color: #5eead4; background: #f0fdfa; }
  .fbox.amber { border-color: #fcd34d; background: #fffbeb; }
  .fbox.purple { border-color: #c4b5fd; background: #f5f3ff; }

  .fbox-hd {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 4px;
  }
  .fpill {
    background: #1e293b;
    color: #fff;
    font-size: 7.8px;
    font-weight: 800;
    padding: 1.5px 6px;
    border-radius: 4px;
    flex-shrink: 0;
  }
  .fpill.blue { background: #1d4ed8; }
  .fpill.teal { background: #0f766e; }
  .fpill.amber { background: #b45309; }
  .fpill.purple { background: #6d28d9; }
  .fsub { font-size: 7.9px; color: #334155; font-weight: 600; }
  .fsub b { color: #0f172a; }

  .asset-chips {
    display: flex;
    gap: 4px;
    flex-wrap: nowrap;
  }
  .achip {
    flex: 1;
    font-size: 7.3px;
    font-weight: 700;
    padding: 2.5px 4px;
    border-radius: 4px;
    text-align: center;
    border: 1px solid #cbd5e1;
    background: #fff;
    color: #1e293b;
    white-space: nowrap;
  }
  .achip.c1 { border-color: #fca5a5; background: #fef2f2; color: #991b1b; }
  .achip.c2 { border-color: #6ee7b7; background: #ecfdf5; color: #065f46; }
  .achip.c3 { border-color: #fcd34d; background: #fffbeb; color: #92400e; }
  .achip.c4 { border-color: #93c5fd; background: #eff6ff; color: #1e40af; }

  .formula-row {
    display: grid;
    grid-template-columns: 1.1fr 1.05fr 1fr;
    gap: 5px;
  }
  .fcard {
    background: #fff;
    border: 1px solid #bfdbfe;
    border-radius: 5px;
    padding: 4px 6px;
    font-size: 7.4px;
    line-height: 1.35;
  }
  .fcard strong { color: #1e3a8a; display: block; font-size: 7.8px; }
  .fcard.hi { background: #eff6ff; border-color: #3b82f6; }

  /* Step 3 branching */
  .s3-grid {
    display: grid;
    grid-template-columns: 102px 66px 1fr;
    gap: 6px;
    align-items: center;
  }
  .rank-box {
    background: #fff;
    border: 1px solid #99f6e4;
    border-radius: 6px;
    padding: 5px 6px;
    font-size: 7.4px;
    line-height: 1.38;
  }
  .rank-box strong { color: #0f766e; display: block; margin-bottom: 2px; font-size: 7.8px; }
  .diamond-wrap {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
  }
  .diamond {
    width: 62px;
    height: 48px;
    background: #fef3c7;
    border: 1.5px solid #d97706;
    clip-path: polygon(50% 0%, 100% 50%, 50% 100%, 0% 50%);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 7px;
    font-weight: 800;
    color: #92400e;
    line-height: 1.15;
    padding: 6px;
  }
  .branches {
    display: flex;
    flex-direction: column;
    gap: 3.5px;
  }
  .br {
    border-radius: 5px;
    padding: 3.5px 6px;
    font-size: 7.4px;
    display: flex;
    align-items: center;
    gap: 5px;
    border: 1px solid;
  }
  .br.g { background: #ecfdf5; border-color: #34d399; color: #065f46; }
  .br.y { background: #fffbeb; border-color: #fbbf24; color: #92400e; }
  .br.r { background: #fef2f2; border-color: #f87171; color: #991b1b; }
  .br-tag {
    font-weight: 900;
    padding: 1px 4px;
    border-radius: 3px;
    color: #fff;
    font-size: 7.2px;
    flex-shrink: 0;
  }
  .br.g .br-tag { background: #059669; }
  .br.y .br-tag { background: #d97706; }
  .br.r .br-tag { background: #dc2626; }

  /* Step 4 dual slice */
  .dual-row {
    display: grid;
    grid-template-columns: 1fr 14px 1fr 14px 1.15fr;
    align-items: center;
    gap: 3px;
  }
  .dcard {
    background: #fff;
    border: 1px solid #fcd34d;
    border-radius: 5px;
    padding: 4px 6px;
    font-size: 7.4px;
    line-height: 1.35;
  }
  .dcard strong { color: #92400e; font-size: 7.8px; display: block; }
  .dcard.res { background: #fef3c7; border-color: #d97706; }
  .dop { text-align: center; font-weight: 900; font-size: 11px; color: #b45309; }

  /* Step 5 gateway */
  .s5-grid {
    display: grid;
    grid-template-columns: 118px 1fr;
    gap: 7px;
    align-items: center;
  }
  .gate-l {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .gate-q {
    background: #ede9fe;
    border: 1.3px solid #7c3aed;
    border-radius: 6px;
    padding: 5px 6px;
    text-align: center;
    font-size: 7.4px;
    font-weight: 800;
    color: #4c1d95;
    line-height: 1.3;
  }
  .gate-no {
    background: #f1f5f9;
    border: 1px dashed #94a3b8;
    border-radius: 5px;
    padding: 3.5px 5px;
    text-align: center;
    font-size: 7.1px;
    color: #475569;
  }
  .rules-r {
    display: flex;
    flex-direction: column;
    gap: 3.5px;
  }
  .rline {
    background: #fff;
    border: 1px solid #ddd6fe;
    border-radius: 5px;
    padding: 3.2px 6px;
    font-size: 7.35px;
    color: #1e293b;
    display: flex;
    align-items: center;
    gap: 5px;
  }
  .rbadge {
    font-size: 7px;
    font-weight: 800;
    color: #fff;
    padding: 1px 4.5px;
    border-radius: 3px;
    flex-shrink: 0;
  }
  .rbadge.r1 { background: #dc2626; }
  .rbadge.r2 { background: #2563eb; }
  .rbadge.r3 { background: #059669; }

  /* Step 6 execution engine */
  .s6-body {
    font-size: 7.5px;
    color: #1e293b;
    line-height: 1.45;
  }
  .s6-body b { color: #0f172a; }

  /* RIGHT DARK SIDEBAR: WORKED EXAMPLE */
  .example-panel {
    background: linear-gradient(180deg, #0f172a 0%, #172554 100%);
    color: #e2e8f0;
    border-radius: 9px;
    padding: 9px 10px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    box-shadow: 0 4px 12px rgba(15,23,42,0.16);
  }
  .ex-pill {
    display: inline-block;
    background: #1d4ed8;
    color: #fff;
    font-size: 7.4px;
    font-weight: 800;
    padding: 2px 7px;
    border-radius: 99px;
    margin-bottom: 4px;
  }
  .ex-title { font-size: 11px; font-weight: 900; color: #fff; }
  .ex-sub { font-size: 7.4px; color: #94a3b8; margin-top: 2px; margin-bottom: 6px; }
  .ex-card {
    background: rgba(255,255,255,0.06);
    border: 1px solid rgba(148,163,184,0.22);
    border-radius: 6px;
    padding: 6px 7px;
    margin-bottom: 5.5px;
  }
  .ex-card:last-child { margin-bottom: 0; }
  .ex-card.green { background: rgba(16,185,129,0.12); border-color: rgba(52,211,153,0.45); }
  .ex-chd { font-size: 8px; font-weight: 800; color: #93c5fd; margin-bottom: 4px; }
  .ex-card.green .ex-chd { color: #6ee7b7; }
  .ex-tbl {
    width: 100%;
    border-collapse: collapse;
    font-size: 7.2px;
    font-variant-numeric: tabular-nums;
  }
  .ex-tbl th {
    color: #94a3b8;
    font-weight: 600;
    text-align: right;
    padding-bottom: 2px;
    border-bottom: 1px solid rgba(148,163,184,0.2);
  }
  .ex-tbl th:first-child, .ex-tbl td:first-child { text-align: left; }
  .ex-tbl td { padding: 2px 0; text-align: right; color: #f1f5f9; }
  .ex-tbl .ok { color: #34d399; font-weight: 800; }
  .ex-tbl .no { color: #f87171; font-weight: 800; }
  .ex-res {
    margin-top: 4px;
    padding-top: 3.5px;
    border-top: 1px dashed rgba(148,163,184,0.25);
    font-size: 7.4px;
    color: #fde68a;
    font-weight: 700;
  }
  .ex-list {
    font-size: 7.4px;
    line-height: 1.48;
    font-variant-numeric: tabular-nums;
  }
  .ex-list b { color: #fff; }
  .ex-next {
    margin-top: 4px;
    padding-top: 4px;
    border-top: 1px solid rgba(52,211,153,0.3);
    font-size: 7.3px;
    color: #a7f3d0;
    font-weight: 700;
  }

  /* SECTION 3: 5-STEP PHONE WORKFLOW + 3-TIER PRIVACY */
  .wf-grid {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 6px;
    margin-bottom: 6px;
  }
  .wfcard {
    background: #fff;
    border: 1px solid #cbd5e1;
    border-radius: 7px;
    padding: 6px 7px;
    font-size: 7.4px;
    line-height: 1.38;
  }
  .wf-time {
    display: inline-block;
    font-size: 7.2px;
    font-weight: 800;
    color: #fff;
    padding: 1px 5px;
    border-radius: 3px;
    margin-bottom: 3px;
  }
  .wfcard.t1 { border-top: 2.5px solid #2563eb; } .wfcard.t1 .wf-time { background: #2563eb; }
  .wfcard.t2 { border-top: 2.5px solid #0284c7; } .wfcard.t2 .wf-time { background: #0284c7; }
  .wfcard.t3 { border-top: 2.5px solid #7c3aed; } .wfcard.t3 .wf-time { background: #7c3aed; }
  .wfcard.t4 { border-top: 2.5px solid #059669; } .wfcard.t4 .wf-time { background: #059669; }
  .wfcard.t5 { border-top: 2.5px solid #d97706; } .wfcard.t5 .wf-time { background: #d97706; }
  .wfcard strong { display: block; font-size: 8.3px; color: #0f172a; margin-bottom: 2px; }

  .arch-box {
    background: #fff;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 6px 9px;
  }
  .arch-hd { font-size: 8.4px; font-weight: 800; color: #0f172a; margin-bottom: 4.5px; }
  .arch-grid {
    display: grid;
    grid-template-columns: 1fr 48px 1fr 48px 1fr;
    align-items: center;
    gap: 4px;
  }
  .azone {
    border-radius: 6px;
    padding: 5px 7px;
    font-size: 7.2px;
    line-height: 1.4;
    border: 1px solid;
  }
  .azone.z1 { background: #eff6ff; border-color: #93c5fd; }
  .azone.z2 { background: #ecfdf5; border-color: #6ee7b7; }
  .azone.z3 { background: #f5f3ff; border-color: #c4b5fd; }
  .azone strong { display: block; font-size: 7.8px; margin-bottom: 2px; }
  .azone.z1 strong { color: #1d4ed8; }
  .azone.z2 strong { color: #047857; }
  .azone.z3 strong { color: #6d28d9; }
  .aarrow {
    text-align: center;
    font-size: 7px;
    font-weight: 800;
    color: #475569;
    line-height: 1.2;
  }
  .aarrow span { display: block; font-size: 11px; color: #1d4ed8; }

  /* SECTION 4: 4 IRON RULES + EXPECTATION ANCHORS */
  .s4-grid {
    display: grid;
    grid-template-columns: 1.28fr 1fr;
    gap: 8px;
  }
  .red-card {
    background: #fff8f8;
    border: 1.2px solid #fca5a5;
    border-radius: 8px;
    padding: 7px 9px;
  }
  .red-card h4 { font-size: 9px; font-weight: 900; color: #b91c1c; margin-bottom: 5px; }
  .rrow {
    display: flex;
    align-items: flex-start;
    gap: 6px;
    font-size: 7.45px;
    line-height: 1.38;
    margin-bottom: 4px;
    color: #334155;
  }
  .rrow:last-child { margin-bottom: 0; }
  .rpill {
    background: #dc2626;
    color: #fff;
    font-size: 6.9px;
    font-weight: 800;
    padding: 1px 5px;
    border-radius: 3px;
    flex-shrink: 0;
    margin-top: 1px;
  }
  .rrow b { color: #0f172a; }

  .metric-card {
    background: #f8fbff;
    border: 1.2px solid #93c5fd;
    border-radius: 8px;
    padding: 7px 9px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }
  .metric-card h4 { font-size: 9px; font-weight: 900; color: #1e3a8a; margin-bottom: 4px; }
  .mrow {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 4px 0;
    border-bottom: 1px dashed #cbd5e1;
    font-size: 7.6px;
  }
  .mrow:last-child { border-bottom: none; padding-bottom: 0; }
  .mrow .ml b { display: block; color: #0f172a; font-size: 8px; }
  .mrow .ml span { font-size: 7px; color: #64748b; }
  .mrow .mv { font-size: 10.5px; font-weight: 900; font-variant-numeric: tabular-nums; text-align: right; }
  .mv.blue { color: #1d4ed8; }
  .mv.green { color: #059669; }
  .mv.red { color: #dc2626; }
  .mv.purple { color: #6d28d9; }

  /* FOOTER */
  .footer {
    border-top: 1px solid #cbd5e1;
    padding-top: 4px;
    display: flex;
    justify-content: space-between;
    font-size: 7px;
    color: #64748b;
  }
</style>
</head>
<body>
<div class="page">

  <!-- TOP BANNER -->
  <div class="banner">
    <div class="banner-top">
      <div>
        <h1>方案 CN-A · 算法逻辑与蚂蚁财富实盘操作全流程图</h1>
        <div class="sub">从「原始复权净值」到「支付宝 14:30 前操作 &amp; 云端 FIFO 记账」的完整决策链条 · Ver 1.0 严格 T-1 零未来数据封版定稿</div>
      </div>
      <div class="banner-badge">
        <strong>算法架构速查 · A4</strong>
        2026-12-01 封版定稿
      </div>
    </div>
    <div class="banner-chips">
      <div class="bchip"><b>标的:</b> 004744 + 020603 + 008702 + 009803</div>
      <div class="bchip"><b>核心信号:</b> Score = M / max(RV60, 5%) + M&gt;0</div>
      <div class="bchip"><b>调仓节奏:</b> 双切片错峰 (第 1 &amp; 第 11 交易日)</div>
      <div class="bchip"><b>现金底仓:</b> 天弘余额宝 000198 (0费率 T+0)</div>
    </div>
  </div>

  <!-- SECTION 1 -->
  <div>
    <div class="sec-hd">
      <div class="sec-hd-l"><div class="sec-num">1</div><div class="sec-title">逻辑是怎么形成的？—— 经过 6 轮 13.8 年红队剪枝，只留下经得起考验的 4 块积木</div></div>
      <div class="sec-note">每一项规则均有硬回测支撑，拒绝过度拟合与跨境 QDII 限购坑</div>
    </div>
    <div class="step-grid">
      <div class="scard blue">
        <div>
          <div><span class="stag">STEP A</span><span class="stitle">确立 4+1 全天候零费池</span></div>
          <div class="sbody">
            <b>保留：</b>创业板(004744) + 红利低波(020603) + 黄金(008702) + 7-10年国开债(009803) + 余额宝(000198)。<br/>
            全 C 类 0 申购费、满 7 自然日 0 赎回费；3 只易方达系支持 0 天基金转换。
          </div>
        </div>
        <div class="sprune">剪枝淘汰：跨境 QDII(限购/高溢价)、科创50(高回撤)、沪深300(近5年拖累)</div>
      </div>
      <div class="scard green">
        <div>
          <div><span class="stag">STEP B</span><span class="stitle">确立「风险调整」排名</span></div>
          <div class="sbody">
            <b>保留：</b>Score = 复合动量 M ÷ max(RV60, 5%)；Top2 按 1/RV60 倒波动率加权。<br/>
            国开债入池充当自动减震器，大幅压制 A 股尖顶暴跌回撤（CN-Steady 可选 Top3）。
          </div>
        </div>
        <div class="sprune">剪枝淘汰：原始涨幅排名 / 50:50 等权 / 债基上限 / 200日均线双过滤</div>
      </div>
      <div class="scard amber">
        <div>
          <div><span class="stag">STEP C</span><span class="stitle">确立「双切片」错峰节奏</span></div>
          <div class="sbody">
            <b>保留：</b>每月第 1 交易日(50%) + 第 11 交易日(50%)，两份独立月度策略拼合。<br/>
            平滑单日暴涨暴跌运气，且两次调仓天然间隔 13~15 自然日，自然满足 7 天免赎。
          </div>
        </div>
        <div class="sprune">剪枝淘汰：单月调仓(运气差大) / 周频调仓(易撞 7 天 1.50% 惩罚费红线)</div>
      </div>
      <div class="scard purple">
        <div>
          <div><span class="stag">STEP D</span><span class="stitle">确立「蚂蚁财富」执行层</span></div>
          <div class="sbody">
            <b>保留：</b>M≤0 自动熔断切余额宝、5% 偏离防抖缓冲、新入金顺买低配绝不卖旧仓。<br/>
            易方达同公司互换走 0 天「基金转换」，内置 FIFO 买入批次 7 天锁仓防呆。
          </div>
        </div>
        <div class="sprune">剪枝淘汰：盘中估值抢跑(破坏 T-1 因果) / 跨公司硬赎多耗在途空窗</div>
      </div>
    </div>
  </div>

  <!-- SECTION 2 -->
  <div>
    <div class="sec-hd">
      <div class="sec-hd-l"><div class="sec-num">2</div><div class="sec-title">核心算法决策流程图（从复权净值输入 → 权重生成 → 支付宝下单过滤）</div></div>
      <div class="sec-note">左侧看通用规则，右侧对照 2026-12-01 实盘数字</div>
    </div>
    <div class="s2-wrap">
      <!-- LEFT FLOWCHART -->
      <div class="flow-col">
        <!-- Box 1 -->
        <div class="fbox navy">
          <div class="fbox-hd">
            <span class="fpill">① 数据输入</span>
            <span class="fsub">收盘当晚 19:15–22:45 CST 多档自动拉取确认复权净值（次晨 07:30 兜底 · <b>严格 T-1 绝不用估值</b>）</span>
          </div>
          <div class="asset-chips">
            <div class="achip c1">004744 创业板C (易方达)</div>
            <div class="achip c2">020603 红利低波C (易方达)</div>
            <div class="achip c3">008702 黄金ETF联接C (华夏)</div>
            <div class="achip c4">009803 7-10年国开债C (易方达)</div>
          </div>
        </div>

        <div class="arrow-down"><svg width="16" height="11"><path d="M8 0 L8 8 M4 5 L8 9 L12 5" stroke="#1d4ed8" stroke-width="1.6" fill="none"/></svg></div>

        <!-- Box 2 -->
        <div class="fbox blue">
          <div class="fbox-hd">
            <span class="fpill blue">② 信号打分</span>
            <span class="fsub">对 4 只 C 类基金分别计算趋势强度与风险水平（均基于 <b>t-1 收盘分红再投资复权净值</b>）</span>
          </div>
          <div class="formula-row">
            <div class="fcard"><strong>复合动量 M = (3M+6M+12M) ÷ 3</strong>对应 63 / 126 / 252 个交易日均值，衡量中长期趋势</div>
            <div class="fcard"><strong>年化波动率 RV60 = 近60日标准差×√252</strong>衡量近期震荡剧烈程度（设下限 5% 防债基溢出）</div>
            <div class="fcard hi"><strong>风险调整分 Score = M ÷ max(RV60, 5%)</strong>单位风险的收益效率 · 兼顾爆发力与低波稳健</div>
          </div>
        </div>

        <div class="arrow-down"><svg width="16" height="11"><path d="M8 0 L8 8 M4 5 L8 9 L12 5" stroke="#1d4ed8" stroke-width="1.6" fill="none"/></svg></div>

        <!-- Box 3 -->
        <div class="fbox teal">
          <div class="fbox-hd">
            <span class="fpill teal">③ 单切片选基与风控</span>
            <span class="fsub">双动量精髓：先「相对排座次」挑最强 Top2（稳健版 Top3），再「绝对看正负」防熊市</span>
          </div>
          <div class="s3-grid">
            <div class="rank-box">
              <strong>第 1 关：相对排名</strong>
              按 Score 降序排列：<br/>
              • #1 → 入选 Top-2<br/>
              • #2 → 入选 Top-2<br/>
              • #3/#4 → 淘汰 (0%)
            </div>
            <div class="diamond-wrap">
              <div class="diamond">第2关 熔断<br/>Top-2 中有<br/>几个 M&gt;0?</div>
            </div>
            <div class="branches">
              <div class="br g"><span class="br-tag">2个 &gt; 0</span><span><b>满仓 100%</b>：按 1/max(RV60, 5%) 反波动率配权（国开债入选时自动压低高波仓位）</span></div>
              <div class="br y"><span class="br-tag">仅1个 &gt; 0</span><span><b>半仓防御 50%</b>：唯一达标者固定占 50%，另 50% 自动切入天弘余额宝(000198)</span></div>
              <div class="br r"><span class="br-tag">0个 &gt; 0</span><span><b>空仓熔断 0%</b>：系统性熊市保护，100% 撤回天弘余额宝（0 费率生息）</span></div>
            </div>
          </div>
        </div>

        <div class="arrow-down"><svg width="16" height="11"><path d="M8 0 L8 8 M4 5 L8 9 L12 5" stroke="#1d4ed8" stroke-width="1.6" fill="none"/></svg></div>

        <!-- Box 4 -->
        <div class="fbox amber">
          <div class="fbox-hd">
            <span class="fpill amber">④ 双切片错峰合成</span>
            <span class="fsub">把 20 万拆成 A/B 两半，每月错开半个月各执行步骤③，彻底消除「撞上单日大跌」并自然满 7 天免赎</span>
          </div>
          <div class="dual-row">
            <div class="dcard"><strong>切片 A（占 50% 资金）</strong>每月第 1 交易日 按上月末收盘刷新</div>
            <div class="dop">+</div>
            <div class="dcard"><strong>切片 B（占 50% 资金）</strong>每月第 11 交易日 按第 10 日收盘刷新</div>
            <div class="dop">=</div>
            <div class="dcard res"><strong>最终目标权重 = 0.5×A + 0.5×B</strong>余额宝目标 = 100% − Σ(4只基金目标权重)</div>
          </div>
        </div>

        <div class="arrow-down"><svg width="16" height="11"><path d="M8 0 L8 8 M4 5 L8 9 L12 5" stroke="#1d4ed8" stroke-width="1.6" fill="none"/></svg></div>

        <!-- Box 5 -->
        <div class="fbox purple">
          <div class="fbox-hd">
            <span class="fpill purple">⑤ 下单过滤网关 (planOrders)</span>
            <span class="fsub">把「理论目标比例」翻译成「支付宝可执行操作」，严控无效折腾与 7 天锁仓风险</span>
          </div>
          <div class="s5-grid">
            <div class="gate-l">
              <div class="gate-q">今天是第1/11交易日<br/>或首次建仓 / 新入金？</div>
              <div class="gate-no"><b>NO → 休战日</b>：无需任何操作<br/>关掉支付宝，严禁手痒</div>
            </div>
            <div class="rules-r">
              <div class="rline"><span class="rbadge r1">规则1 · 直通门</span><span>目标=0% 且仍有持仓 → 无条件全卖；目标&gt;0% 且空仓 → 直接建仓（绕开5%限制）</span></div>
              <div class="rline"><span class="rbadge r2">规则2 · 5%防抖</span><span>已持有且 |目标% − 当前%| &lt; 5% → 跳过不折腾（省在途损耗）；偏离 ≥ 5% 才调仓</span></div>
              <div class="rline"><span class="rbadge r3">规则3 · 增资顺买</span><span>追加本金（非清仓防御期）→ 优先只顺买低配基金，绝不误卖盈利旧仓</span></div>
            </div>
          </div>
        </div>

        <div class="arrow-down"><svg width="16" height="11"><path d="M8 0 L8 8 M4 5 L8 9 L12 5" stroke="#1d4ed8" stroke-width="1.6" fill="none"/></svg></div>

        <!-- Box 6 -->
        <div class="fbox navy">
          <div class="fbox-hd">
            <span class="fpill">⑥ 蚂蚁财富精准下单引擎（自动配对同公司 0 天转换 &amp; FIFO 7 天审计）</span>
          </div>
          <div class="s6-body">
            <b>① 同公司优先转换：</b>易方达系（004744 / 020603 / 009803）一卖一买自动配对为<b>【基金转换 · 0天在途 · 0费率】</b>；<br/>
            <b>② 跨公司先卖后买：</b>涉及华夏黄金(008702)时，先点普通卖出到余额宝（T+1到账）再申购；<b>③ FIFO 红线：</b>自动校验待卖份额是否满 7 自然日，未满则高亮预警防扣 1.50%。
          </div>
        </div>
      </div>

      <!-- RIGHT DARK EXAMPLE PANEL -->
      <div class="example-panel">
        <div>
          <span class="ex-pill">实战演练 · 实时算例</span>
          <div class="ex-title">2026-12-01 信号生成过程</div>
          <div class="ex-sub">对照左侧算法一步步推演，彻底看懂 20 万建仓</div>

          <div class="ex-card">
            <div class="ex-chd">1) 切片 A（11/30 收盘刷新，占 50%）</div>
            <table class="ex-tbl">
              <thead><tr><th>基金</th><th>复合M</th><th>RV60</th><th>Score</th><th>状态</th></tr></thead>
              <tbody>
                <tr><td>009803 国开债</td><td>+2.0%</td><td>1.9%</td><td>+0.41</td><td class="ok">#1 ✓</td></tr>
                <tr><td>020603 红利低波</td><td>+3.8%</td><td>12.1%</td><td>+0.32</td><td class="ok">#2 ✓</td></tr>
                <tr><td>004744 创业板</td><td>-25.2%</td><td>43.5%</td><td>-0.58</td><td class="no">#3 ✕</td></tr>
                <tr><td>008702 黄金C</td><td>-20.0%</td><td>23.3%</td><td>-0.86</td><td class="no">#4 ✕</td></tr>
              </tbody>
            </table>
            <div class="ex-res">Top-2 均&gt;0，按 1/max(RV,5%) 配权：<br/>→ 009803 = 70.8% | 020603 = 29.2%</div>
          </div>

          <div class="ex-card">
            <div class="ex-chd">2) 切片 B（11/13 收盘锁定，占 50%）</div>
            <table class="ex-tbl">
              <thead><tr><th>基金</th><th>复合M</th><th>RV60</th><th>Score</th><th>状态</th></tr></thead>
              <tbody>
                <tr><td>009803 国开债</td><td>+1.7%</td><td>1.7%</td><td>+0.35</td><td class="ok">#1 ✓</td></tr>
                <tr><td>020603 红利低波</td><td>+2.5%</td><td>11.6%</td><td>+0.21</td><td class="ok">#2 ✓</td></tr>
                <tr><td>008702 黄金C</td><td>-22.3%</td><td>22.3%</td><td>-1.00</td><td class="no">#3 ✕</td></tr>
                <tr><td>004744 创业板</td><td>-24.1%</td><td>43.5%</td><td>-0.55</td><td class="no">#4 ✕</td></tr>
              </tbody>
            </table>
            <div class="ex-res">切片 B 目标：009803 = 70.0% | 020603 = 30.0%</div>
          </div>

          <div class="ex-card">
            <div class="ex-chd">3) 50/50 合成 = 当前目标仓位</div>
            <div class="ex-list">
              • 009803 7-10年国开债: 0.5×70.8 + 0.5×70.0 = <b>70.4%</b><br/>
              • 020603 红利低波C: &nbsp;&nbsp;&nbsp;0.5×29.2 + 0.5×30.0 = <b>29.6%</b><br/>
              • 004744 创业板C / 008702 黄金C = <b>0.0%</b><br/>
              • 天弘余额宝 (CASH) = <b>0.0%</b>
            </div>
          </div>
        </div>

        <div class="ex-card green">
          <div class="ex-chd">4) 20 万元首次建仓挂单（11/30晚起可挂）</div>
          <div class="ex-list">
            • 0费率申购 <b>009803 国开债C</b>：<b>140,748 元</b><br/>
            • 0费率申购 <b>020603 红利低波C</b>：<b>59,252 元</b><br/>
            • 申购费：<b>0 元</b> | 按 12/1 收盘净值成交
          </div>
          <div class="ex-next">▸ 下次挂单：12/14(周一) 晚净值齐备后可挂 12/15 切片 B<br/>&nbsp;&nbsp;届时已满 14 自然日，0% 赎回费安全过关！</div>
        </div>
      </div>
    </div>
  </div>

  <!-- SECTION 3 -->
  <div>
    <div class="sec-hd">
      <div class="sec-hd-l"><div class="sec-num purple">3</div><div class="sec-title">前夜 3 分钟手机直接挂单流 &amp; 三端云同步架构</div></div>
      <div class="sec-note">平时 0 操作，仅每月上月末 &amp; 第 10 交易日晚净值齐备后直接预约挂单（或次日 14:30 前补挂）</div>
    </div>
    <div class="wf-grid">
      <div class="wfcard t1">
        <span class="wf-time">19:15–22:45 CST</span>
        <strong>自动算好次日信号</strong>
        前夜多档自动拉取收盘确认净值，4 只全齐即亮绿灯（次晨 07:30 兜底刷新）。
      </div>
      <div class="wfcard t2">
        <span class="wf-time">前夜 21:30 睡前</span>
        <strong>打开手机 PWA</strong>
        核对余额宝现金与持仓市值（有新入金填入追加框），查看生效日 7 天锁仓状态。
      </div>
      <div class="wfcard t3">
        <span class="wf-time">第一步 · 直接挂单</span>
        <strong>同公司基金转换</strong>
        若清单有紫色【易方达同公司转换】，在支付宝直接提交预约转换（按明日净值 0 天在途）。
      </div>
      <div class="wfcard t4">
        <span class="wf-time">第二步 · 直接挂单</span>
        <strong>跨公司卖出/申购</strong>
        跨华夏黄金先提交普通卖出至余额宝，余额宝可用资金当晚直接 0 费率预约申购。
      </div>
      <div class="wfcard t5">
        <span class="wf-time">挂单完成 · 记账</span>
        <strong>写入生效日 FIFO</strong>
        点「确认下单并记账」，自动按生效交易日写入 FIFO 7 天批次并同步私有 Gist。
      </div>
    </div>

    <div class="arch-box">
      <div class="arch-hd">三端数据隔离与安全架构（公开信号 vs 个人隐私完全物理分离）</div>
      <div class="arch-grid">
        <div class="azone z1">
          <strong>公开区 · GitHub Pages (yijie119/CN-)</strong>
          • 仅存算法脚本、静态网页、每日公开目标比例<br/>
          • 19:15/20:30/21:30/22:45 + 次晨 07:30 自动更新<br/>
          • 零持仓、零金额、零密码（谁看都不泄密）
        </div>
        <div class="aarrow">单向拉取<br/>公开信号<span>━━▶</span></div>
        <div class="azone z2">
          <strong>执行区 · 手机 / Mac / Win 本地浏览器</strong>
          • 你的持仓、余额宝现金、FIFO批次全存本机<br/>
          • 网页本地结合公开信号算出专属支付宝订单<br/>
          • 无任何第三方服务器经手你的资金信息
        </div>
        <div class="aarrow">双向加密<br/>同步账本<span>◀━━▶</span></div>
        <div class="azone z3">
          <strong>私密区 · Secret Gist + 支付宝</strong>
          • 私有 Gist 保存三端持仓/FIFO批次与流水<br/>
          • 支付宝前夜直接预约挂单，按次日净值成交<br/>
          • 闲置防御资金自动留存余额宝计息
        </div>
      </div>
    </div>
  </div>

  <!-- SECTION 4 -->
  <div>
    <div class="sec-hd">
      <div class="sec-hd-l"><div class="sec-num red">4</div><div class="sec-title">长久跑赢的 4 条执行铁律 &amp; 心理预期锚点</div></div>
      <div class="sec-note">把这张图存手机/贴桌边：大跌或主升浪震荡时对照核查</div>
    </div>
    <div class="s4-grid">
      <div class="red-card">
        <h4>不可逾越的 4 条支付宝实盘红线（破任何一条都可能让回测失效）</h4>
        <div class="rrow"><span class="rpill">红线 1</span><span><b>前夜确认净值齐备即挂单，绝不看盘中估值：</b>15:00 后挂单与次日 14:30 前等价（均按次日收盘成交），彻底避开白天盯盘情绪干扰。</span></div>
        <div class="rrow"><span class="rpill">红线 2</span><span><b>严守 7 自然日 FIFO 免赎红线：</b>任何至生效交易日仍未满 7 自然日的份额绝不强行卖出/转换，彻底杜绝 1.50% 惩罚性赎回费。</span></div>
        <div class="rrow"><span class="rpill">红线 3</span><span><b>易方达系互换优先走「基金转换」：</b>004744 / 020603 / 009803 互换 0 天在途 0 费率；跨华夏黄金才走普通卖出至余额宝。</span></div>
        <div class="rrow"><span class="rpill">红线 4</span><span><b>机械服从信号，禁止主观抄底逃顶：</b>不因「创业板涨太多不敢买」跳过进场，也不因「刚减仓换债」质疑系统——超额收益全靠纪律兑现。</span></div>
      </div>

      <div class="metric-card">
        <h4>策略体检卡 · 严格 T-1 真实预期锚点（20万起）</h4>
        <div class="mrow">
          <div class="ml"><b>长期全周期年化预期 (CN-A 4选2)</b><span>13.8年 2013~2026 (20万→83.4万) · 13/14正收益年</span></div>
          <div class="mv blue">+10.88%/年</div>
        </div>
        <div class="mrow">
          <div class="ml"><b>近 5.75 年纯实盘净值 (2021~2026)</b><span>同期沪深300为 -2.22% · 实盘夏普 1.20</span></div>
          <div class="mv green">+14.15% / -12.6%</div>
        </div>
        <div class="mrow">
          <div class="ml"><b>低波稳健备选 (CN-Steady 4选3)</b><span>13.8年最大回撤仅 -11.59% · 卡玛 0.85 · 夏普 0.96</span></div>
          <div class="mv purple">+9.86% / -11.6%</div>
        </div>
        <div class="mrow">
          <div class="ml"><b>必须扛住的回撤与摩擦成本</b><span>常规回撤 -10%~-15%(极端股灾-34.8%) · 0次7天罚金</span></div>
          <div class="mv red">~14笔/年 · 0申赎</div>
        </div>
      </div>
    </div>
  </div>

  <div class="footer">
    <span>实盘手机 PWA：https://yijie119.github.io/CN-/ &nbsp;|&nbsp; 版本：Scheme CN-A Ver 1.0（已通过 6 轮红队压力测试 &amp; 零未来数据审计）</span>
    <span>注：历史回测基于真实复权净值与严格 T-1 因果模拟，不构成未来收益保证。</span>
  </div>
</div>
</body>
</html>
"""


def main() -> None:
    chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not chrome:
        raise RuntimeError("未找到 google-chrome / chromium，无法渲染高清 A4 PNG。")

    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        html_path = Path(td) / "flowchart_a4.html"
        html_path.write_text(HTML_TEMPLATE, encoding="utf-8")

        cmd = [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--force-device-scale-factor=2",
            "--window-size=827,1170",
            f"--screenshot={OUT_PNG}",
            html_path.as_uri(),
        ]
        subprocess.run(cmd, check=True)

    # Ensure exact 1654x2339 PNG metadata (200 DPI A4)
    from PIL import Image

    im = Image.open(OUT_PNG)
    if im.size != (1654, 2339):
        im = im.crop((0, 0, min(im.width, 1654), min(im.height, 2339)))
    im.save(OUT_PNG, dpi=(200, 200), optimize=True)
    print(f"[OK] Generated {OUT_PNG} ({im.size[0]}x{im.size[1]}, {OUT_PNG.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()

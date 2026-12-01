"""
生成高清 300 DPI 中文回测与红队审计图谱，输出至 reports/charts/
"""

from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import numpy as np
import pandas as pd

from src.engine import StrategyConfig, compute_metrics, run_backtest
from src.research_compare import LIVE_START, LONG_START, load_data, run_buy_and_hold, run_static_rebalanced

ROOT = Path(__file__).resolve().parents[1]
CHART_DIR = ROOT / "reports" / "charts"
PROC_DIR = ROOT / "data" / "processed"

# 配置中文字体与清爽现代排版风格
plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "DejaVu Sans", "sans-serif"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.facecolor"] = "white"
plt.rcParams["axes.facecolor"] = "#FAFAFC"
plt.rcParams["axes.grid"] = True
plt.rcParams["grid.alpha"] = 0.35
plt.rcParams["grid.linestyle"] = "--"


def main() -> None:
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    prices, cash = load_data()
    assets4 = ["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"]

    cfg_a = StrategyConfig("方案 CN-A (4选2主推)", assets4, safe_asset="CASH", top_k=2, no_trade_band=0.05)
    cfg_s = StrategyConfig("方案 CN-Steady (4选3稳健)", assets4, safe_asset="CASH", top_k=3, no_trade_band=0.05)
    cfg_b = StrategyConfig("方案 CN-B (3件套无债)", ["CHINEXT", "DIV_LOWVOL", "GOLD"], safe_asset="CASH", top_k=2, no_trade_band=0.05)
    cfg_pa = StrategyConfig("对照: 纯A股4选2", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL"], safe_asset="CASH", top_k=2, no_trade_band=0.05)

    res_a = run_backtest(prices, cash, cfg_a, start_date=LONG_START)
    res_s = run_backtest(prices, cash, cfg_s, start_date=LONG_START)
    res_b = run_backtest(prices, cash, cfg_b, start_date=LONG_START)
    res_pa = run_backtest(prices, cash, cfg_pa, start_date=LONG_START)

    bm_300 = run_buy_and_hold(prices["CSI300"], LONG_START)
    bm_6040 = run_static_rebalanced(prices, {"CSI300": 0.6, "LONG_BOND": 0.4}, LONG_START)

    def fmt_lbl(prefix: str, nav: pd.Series, include_sh: bool = True) -> str:
        m = compute_metrics(nav, cash)
        sh_part = f" / 夏普{m['sharpe']:.2f}" if include_sh else ""
        return f"{prefix}（年化{m['cagr']*100:+.2f}% / MDD {m['mdd']*100:.1f}%{sh_part}）"

    # ==========================================================
    # 图 1：13.8 年全周期净值曲线 + 回撤曲线
    # ==========================================================
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 8.2), gridspec_kw={"height_ratios": [2.2, 1]}, sharex=True)
    series_list = [
        (res_a.nav / 1e4, fmt_lbl("方案 CN-A（4选2主推）", res_a.nav), "#D62728", 2.4, "-"),
        (res_s.nav / 1e4, fmt_lbl("方案 CN-Steady（4选3稳健）", res_s.nav), "#1F77B4", 2.2, "-"),
        (res_b.nav / 1e4, fmt_lbl("方案 CN-B（3件套无债）", res_b.nav), "#FF7F0E", 1.5, "--"),
        (res_pa.nav / 1e4, fmt_lbl("对照：纯A股4选2（含科创50）", res_pa.nav, False), "#9467BD", 1.3, ":"),
        (bm_6040 / 1e4, fmt_lbl("基准：股债60/40", bm_6040, False), "#2CA02C", 1.4, "-."),
        (bm_300 / 1e4, fmt_lbl("基准：沪深300单持", bm_300, False), "#7F7F7F", 1.5, "-"),
    ]

    for s, lbl, col, lw, ls in series_list:
        ax1.plot(s.index, s.values, label=lbl, color=col, linewidth=lw, linestyle=ls)
        dd = (s / s.cummax() - 1.0) * 100.0
        ax2.plot(dd.index, dd.values, color=col, linewidth=lw * 0.85, linestyle=ls)

    ax1.set_yscale("log")
    ax1.set_ylabel("账户总资产（万元，对数坐标，起始20万）", fontsize=11, fontweight="bold")
    ax1.set_title("中国股市版双切片多资产双动量（蚂蚁财富20万C类 · 严苛T-1下单）· 13.8年全周期净值与回撤 (2013-02 ~ 2026-11)", fontsize=13.0, fontweight="bold", pad=12)
    ax1.legend(loc="upper left", fontsize=9.2, frameon=True, facecolor="white", framealpha=0.92)
    ax1.set_yticks([20, 30, 50, 75, 100, 120])
    ax1.get_yaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())

    # 标注重大危机灰影
    crises = [
        ("2015-06-12", "2016-01-28", "2015-16股灾"),
        ("2018-01-24", "2018-12-28", "2018熊市"),
        ("2022-01-04", "2024-08-30", "2022-24成长长熊"),
    ]
    for s_dt, e_dt, txt in crises:
        for ax in (ax1, ax2):
            ax.axvspan(pd.Timestamp(s_dt), pd.Timestamp(e_dt), color="#E0E0E0", alpha=0.32)
        ax2.text(pd.Timestamp(s_dt), -57, txt, fontsize=8.5, color="#555555", ha="left")

    ax2.set_ylabel("动态回撤 (%)", fontsize=11, fontweight="bold")
    ax2.set_ylim(-60, 3)
    ax2.xaxis.set_major_locator(mdates.YearLocator(2))
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    fig.tight_layout()
    fig.savefig(CHART_DIR / "chart1_equity_and_drawdown.png", dpi=300)
    plt.close(fig)

    # ==========================================================
    # 图 2：近 5.75 年纯实盘净值（零回推） + 方案 CN-A 历史仓位演变
    # ==========================================================
    res_a_live = run_backtest(prices, cash, cfg_a, start_date=LIVE_START)
    res_s_live = run_backtest(prices, cash, cfg_s, start_date=LIVE_START)
    res_b_live = run_backtest(prices, cash, cfg_b, start_date=LIVE_START)
    bm_300_live = run_buy_and_hold(prices["CSI300"], LIVE_START)
    bm_div_live = run_buy_and_hold(prices["DIV_LOWVOL"], LIVE_START)
    bm_gold_live = run_buy_and_hold(prices["GOLD"], LIVE_START)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 8.5), gridspec_kw={"height_ratios": [1.35, 1]})
    live_list = [
        (res_a_live.nav / 1e4, fmt_lbl("方案 CN-A（4选2主推）", res_a_live.nav), "#D62728", 2.5, "-"),
        (res_s_live.nav / 1e4, fmt_lbl("方案 CN-Steady（4选3稳健）", res_s_live.nav), "#1F77B4", 2.2, "-"),
        (res_b_live.nav / 1e4, fmt_lbl("方案 CN-B（3件套无债）", res_b_live.nav), "#FF7F0E", 1.5, "--"),
        (bm_gold_live / 1e4, fmt_lbl("参照：黄金联接C单持", bm_gold_live, False), "#BCBD22", 1.3, ":"),
        (bm_div_live / 1e4, fmt_lbl("参照：红利低波C单持", bm_div_live, False), "#2CA02C", 1.3, "-."),
        (bm_300_live / 1e4, fmt_lbl("参照：沪深300联接C单持", bm_300_live, False), "#7F7F7F", 1.5, "-"),
    ]
    for s, lbl, col, lw, ls in live_list:
        ax1.plot(s.index, s.values, label=lbl, color=col, linewidth=lw, linestyle=ls)
    ax1.set_title("纯实盘近 5.75 年真实蚂蚁财富 C 类基金净值对比 (2021-03 ~ 2026-11，零指数回推)", fontsize=13, fontweight="bold")
    ax1.set_ylabel("20万初始市值（万元）", fontsize=11, fontweight="bold")
    ax1.legend(loc="upper left", fontsize=9.0, frameon=True, facecolor="white", framealpha=0.92)

    # 方案 CN-A 13.8年仓位月均堆叠图
    w_m = res_a.weights_history[["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND", "CASH"]].resample("ME").mean() * 100.0
    labels_w = ["创业板 (004744)", "红利低波 (020603)", "黄金 (008702)", "7-10年国开债 (009803)", "余额宝现金 (CASH)"]
    colors_w = ["#E74C3C", "#27AE60", "#F1C40F", "#3498DB", "#BDC3C7"]
    ax2.stackplot(w_m.index, [w_m[c].values for c in w_m.columns], labels=labels_w, colors=colors_w, alpha=0.88)
    ax2.set_title("方案 CN-A（4选2主推）13.8 年动态资产轮动仓位演变（月均占比 %）", fontsize=12.5, fontweight="bold")
    ax2.set_ylabel("仓位占比 (%)", fontsize=11, fontweight="bold")
    ax2.set_ylim(0, 100)
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=5, fontsize=9.2, frameon=False)
    ax2.xaxis.set_major_locator(mdates.YearLocator(2))
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))

    fig.tight_layout()
    fig.savefig(CHART_DIR / "chart2_live_5y_and_weights.png", dpi=300, bbox_inches="tight")
    plt.close(fig)

    # ==========================================================
    # 图 3：2013-2026 逐年收益对比 + 红队 3 项核心审计可视化
    # ==========================================================
    fig, axes = plt.subplots(2, 2, figsize=(14, 9.2))

    # (0,0) 年度收益对比：CN-A vs CN-Steady vs 沪深300
    years = list(range(2013, 2027))
    def calc_ann(nav: pd.Series) -> list[float]:
        vals = []
        for yr in years:
            sub = nav[nav.index.year == yr]
            prev = nav[nav.index.year < yr]
            base = prev.iloc[-1] if len(prev) > 0 else sub.iloc[0]
            vals.append((sub.iloc[-1] / base - 1.0) * 100.0)
        return vals

    y_a = calc_ann(res_a.nav)
    y_s = calc_ann(res_s.nav)
    y_300 = calc_ann(bm_300)
    x = np.arange(len(years))
    w = 0.27
    ax = axes[0, 0]
    ax.bar(x - w, y_a, width=w, label="方案 CN-A (14年13红)", color="#D62728")
    ax.bar(x, y_s, width=w, label="方案 CN-Steady (低波稳健)", color="#1F77B4")
    ax.bar(x + w, y_300, width=w, label="沪深300", color="#999999", alpha=0.8)
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_xticks(x)
    ax.set_xticklabels([str(yr)[2:] for yr in years], fontsize=9)
    ax.set_ylabel("年度收益率 (%)", fontsize=10, fontweight="bold")
    ax.set_title("2013–2026 逐年收益率对比（14年13年正收益）", fontsize=11.5, fontweight="bold")
    ax.legend(fontsize=8.5, loc="upper right")

    # (0,1) 红队 2B：10 组日历运气偏移分布
    ax = axes[0, 1]
    dual_cagr, mon_cagr = [], []
    for off in range(10):
        c1 = StrategyConfig("d", assets4, safe_asset="CASH", top_k=2, no_trade_band=0.05, rebalance_mode="dual_slice", slice_offset=off)
        c2 = StrategyConfig("m", assets4, safe_asset="CASH", top_k=2, no_trade_band=0.05, rebalance_mode="monthly", slice_offset=off)
        dual_cagr.append(compute_metrics(run_backtest(prices, cash, c1, start_date=LONG_START).nav, cash)["cagr"] * 100)
        mon_cagr.append(compute_metrics(run_backtest(prices, cash, c2, start_date=LONG_START).nav, cash)["cagr"] * 100)
    offs = np.arange(1, 11)
    ax.plot(offs, dual_cagr, marker="o", linewidth=2.2, color="#D62728", label=f"双切片 (均值 {np.mean(dual_cagr):.2f}%, Std {np.std(dual_cagr,ddof=1):.2f}pp)")
    ax.plot(offs, mon_cagr, marker="s", linewidth=1.8, linestyle="--", color="#7F7F7F", label=f"单月 (均值 {np.mean(mon_cagr):.2f}%, Std {np.std(mon_cagr,ddof=1):.2f}pp)")
    ax.set_xlabel("起始调仓交易日偏移（每月第 N 交易日）", fontsize=10)
    ax.set_ylabel("13.8年年化收益 (%)", fontsize=10, fontweight="bold")
    ax.set_title("红队审计：10组日历运气偏移分布（双切片Std砍半）", fontsize=11.5, fontweight="bold")
    ax.set_xticks(offs)
    ax.legend(fontsize=8.5)

    # (1,0) 红队 3：No-Trade Band 缓冲带敏感性（年化 vs 笔数）
    ax = axes[1, 0]
    df_band = pd.read_csv(PROC_DIR / "redteam_no_trade_band.csv")
    bx = np.arange(len(df_band))
    ax.bar(bx, df_band["笔数"], width=0.45, color="#AED6F1", label="13.8年累计成交笔数（左轴）")
    ax.set_xticks(bx)
    ax.set_xticklabels(df_band["方案"], fontsize=9.5)
    ax.set_ylabel("累计成交笔数", fontsize=10, color="#2471A3", fontweight="bold")
    ax_r = ax.twinx()
    ax_r.plot(bx, df_band["年化%"], marker="D", color="#D62728", linewidth=2.2, label="年化收益%（右轴）")
    ax_r.set_ylabel("年化收益率 (%)", fontsize=10, color="#D62728", fontweight="bold")
    ax_r.set_ylim(10.0, 11.6)
    ax.set_title("红队审计：No-Trade Band 平坦高原（5%减半笔数且收益最高）", fontsize=11.5, fontweight="bold")
    ax.grid(True, alpha=0.3)
    ax_r.grid(False)

    # (1,1) 红队 4 & 5：执行摩擦 & 规则剪枝对比
    ax = axes[1, 1]
    df_prune = pd.read_csv(PROC_DIR / "redteam_pruning.csv")
    df_fric = pd.read_csv(PROC_DIR / "redteam_friction.csv")
    items = [
        ("CN-A 基线 (0天在途)", float(df_prune.loc[0, "年化%"]), "#D62728"),
        ("CN-A 1天在途 (普通T+1)", float(df_fric.loc[1, "年化%"]), "#E67E22"),
        ("CN-Steady (4选3低波)", float(df_prune.loc[3, "年化%"]), "#1F77B4"),
        ("+ MA200双过滤 (淘汰)", float(df_prune.loc[5, "年化%"]), "#95A5A6"),
        ("创业板上限50% (淘汰)", float(df_prune.loc[6, "年化%"]), "#95A5A6"),
        ("长债上限60% (淘汰)", float(df_prune.loc[7, "年化%"]), "#95A5A6"),
        ("改等权配权 (淘汰)", float(df_prune.loc[1, "年化%"]), "#7F8C8D"),
    ]
    labels_p = [i[0] for i in items][::-1]
    vals_p = [i[1] for i in items][::-1]
    cols_p = [i[2] for i in items][::-1]
    bars = ax.barh(labels_p, vals_p, color=cols_p, height=0.58)
    for bar, v in zip(bars, vals_p):
        ax.text(v + 0.08, bar.get_y() + bar.get_height() / 2, f"{v:.2f}%", va="center", fontsize=9, fontweight="bold")
    ax.set_xlim(9.0, 11.8)
    ax.set_xlabel("13.8年年化收益率 (%)", fontsize=10, fontweight="bold")
    ax.set_title("红队剪枝 & 在途摩擦实证（不加冗余规则收益最优）", fontsize=11.5, fontweight="bold")

    fig.tight_layout()
    fig.savefig(CHART_DIR / "chart3_redteam_and_annual.png", dpi=300)
    plt.close(fig)

    print("高清中文图谱已全部生成：", list(CHART_DIR.glob("*.png")))


if __name__ == "__main__":
    main()

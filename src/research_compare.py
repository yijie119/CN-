"""
阶段 2.1：中国股市版多资产候选池 & 防御底仓同口径横评

全量横评（双时间窗口）：
- 长周期主口径：2013-02-01 ~ 2026-11-30 (13.8 年，穿越 2015 股灾、2018 熊市、2021-2024 成长长熊、2024-09 脉冲)
- 纯实盘近 5.75 年口径：2021-03-01 ~ 2026-11-30 (全员含科创50，全部使用真实场外 C 类基金净值)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

from src.engine import BacktestResult, StrategyConfig, compute_metrics, run_backtest

ROOT = Path(__file__).resolve().parents[1]
PROC_DIR = ROOT / "data" / "processed"
OUT_DIR = ROOT / "reports"

LONG_START = "2013-02-01"
LIVE_START = "2021-03-01"


def load_data() -> tuple[pd.DataFrame, pd.Series]:
    df = pd.read_csv(PROC_DIR / "cn_assets_nav.csv", index_col="date", parse_dates=True)
    cash = df["CASH"].copy()
    prices = df.drop(columns=["CASH"])
    return prices, cash


def run_buy_and_hold(series: pd.Series, start_date: str, initial_capital: float = 200_000.0) -> pd.Series:
    s = series.loc[series.index >= pd.Timestamp(start_date)].dropna()
    return s / s.iloc[0] * initial_capital


def run_static_rebalanced(
    prices: pd.DataFrame,
    weights: Dict[str, float],
    start_date: str,
    rebal_freq: str = "YE",
    initial_capital: float = 200_000.0,
) -> pd.Series:
    sub = prices[list(weights.keys())].loc[prices.index >= pd.Timestamp(start_date)].dropna()
    dates = sub.index
    # 年度首日再平衡
    rebal_dates = set()
    last_year = None
    for d in dates:
        if d.year != last_year:
            rebal_dates.add(d)
            last_year = d.year

    shares = {}
    nav = []
    tot = initial_capital
    for i, d in enumerate(dates):
        if i == 0:
            for k, w in weights.items():
                shares[k] = (tot * w) / float(sub.at[d, k])
        else:
            tot = sum(shares[k] * float(sub.at[d, k]) for k in weights)
            if d in rebal_dates:
                for k, w in weights.items():
                    shares[k] = (tot * w) / float(sub.at[d, k])
        nav.append(tot)
    return pd.Series(nav, index=dates)


def build_candidate_configs() -> List[StrategyConfig]:
    """构建零调参基线（继承原版 3/6/12M + RV60 + 双切片 + 倒波动率 + 5% 缓冲带）的候选标的池矩阵。"""
    base = dict(
        momentum_windows=(63, 126, 252),
        vol_window=60,
        vol_floor=0.05,
        top_k=2,
        weighting="inv_vol",
        single_pos_weight=0.50,
        rebalance_mode="dual_slice",
        slice_offset=0,
        no_trade_band=0.05,
        transit_days=0,
        initial_capital=200_000.0,
    )
    configs = [
        # --- 组 1：纯 A 股内部轮动（空仓放余额宝 CASH）---
        StrategyConfig("P1_纯A股3选2(300/创/红利)", ["CSI300", "CHINEXT", "DIV_LOWVOL"], safe_asset="CASH", **base),
        StrategyConfig("P2_纯A股4选2(+科创50)", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL"], safe_asset="CASH", **base),
        StrategyConfig("P3_纯A股5选2(+500)", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL", "CSI500"], safe_asset="CASH", **base),
        StrategyConfig("P4_纯A股6选2(+500/1000)", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL", "CSI500", "CSI1000"], safe_asset="CASH", **base),

        # --- 组 2：A 股 + 国内黄金（对标日本方案 A 跨资产结构，不含 QDII）---
        StrategyConfig("P5_A3+黄金(300/创/红利/金)", ["CSI300", "CHINEXT", "DIV_LOWVOL", "GOLD"], safe_asset="CASH", **base),
        StrategyConfig("P6_A4+黄金(+科创50)", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL", "GOLD"], safe_asset="CASH", **base),
        StrategyConfig("P7_极简3件套(创/红利/金)", ["CHINEXT", "DIV_LOWVOL", "GOLD"], safe_asset="CASH", **base),
        StrategyConfig("P8_极简3件套(300/创/金)", ["CSI300", "CHINEXT", "GOLD"], safe_asset="CASH", **base),
        StrategyConfig("P9_A3+黄金+长债入主池", ["CSI300", "CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"], safe_asset="CASH", **base),
        StrategyConfig("P10_A4+黄金+长债入主池", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL", "GOLD", "LONG_BOND"], safe_asset="CASH", **base),

        # --- 组 3：防御底仓专项对比（基于 P6 / P5 / P7 替换空仓去向：余额宝 vs 超短债 vs 7-10年国开债）---
        StrategyConfig("S1_P5_空仓买超短债", ["CSI300", "CHINEXT", "DIV_LOWVOL", "GOLD"], safe_asset="SHORT_BOND", **base),
        StrategyConfig("S2_P5_空仓买长债(7-10年)", ["CSI300", "CHINEXT", "DIV_LOWVOL", "GOLD"], safe_asset="LONG_BOND", **base),
        StrategyConfig("S3_P6_空仓买超短债", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL", "GOLD"], safe_asset="SHORT_BOND", **base),
        StrategyConfig("S4_P6_空仓买长债(7-10年)", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL", "GOLD"], safe_asset="LONG_BOND", **base),
        StrategyConfig("S5_P7_空仓买超短债", ["CHINEXT", "DIV_LOWVOL", "GOLD"], safe_asset="SHORT_BOND", **base),
        StrategyConfig("S6_P7_空仓买长债(7-10年)", ["CHINEXT", "DIV_LOWVOL", "GOLD"], safe_asset="LONG_BOND", **base),
        StrategyConfig("S7_P2纯A_空仓买长债", ["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL"], safe_asset="LONG_BOND", **base),
    ]
    return configs


def summarize_period(prices: pd.DataFrame, cash: pd.Series, start_date: str, label: str) -> pd.DataFrame:
    rows = []
    # Benchmarks
    bms = {
        "BM_沪深300(007339)": run_buy_and_hold(prices["CSI300"], start_date),
        "BM_股债60/40(300+长债)": run_static_rebalanced(prices, {"CSI300": 0.6, "LONG_BOND": 0.4}, start_date),
        "BM_A股等权(300/创/红利)": run_static_rebalanced(prices, {"CSI300": 1/3, "CHINEXT": 1/3, "DIV_LOWVOL": 1/3}, start_date),
        "BM_红利低波单持": run_buy_and_hold(prices["DIV_LOWVOL"], start_date),
        "BM_黄金单持": run_buy_and_hold(prices["GOLD"], start_date),
        "BM_余额宝(CASH)": run_buy_and_hold(cash, start_date),
    }
    for name, nav in bms.items():
        m = compute_metrics(nav, rf_series=cash)
        rows.append(
            {
                "策略": name,
                "年化%": round(m["cagr"] * 100, 2),
                "最大回撤%": round(m["mdd"] * 100, 2),
                "年化波动%": round(m["ann_vol"] * 100, 2),
                "夏普": round(m["sharpe"], 2),
                "卡玛": round(m["calmar"], 2),
                "20万期末(万)": round(m["end_val"] / 10000.0, 2),
                "笔数": 1,
                "7天罚费次": 0,
                "平均防御仓%": 0.0,
            }
        )

    for cfg in build_candidate_configs():
        res: BacktestResult = run_backtest(prices, cash, cfg, start_date=start_date)
        m = compute_metrics(res.nav, rf_series=cash)
        rows.append(
            {
                "策略": cfg.name,
                "年化%": round(m["cagr"] * 100, 2),
                "最大回撤%": round(m["mdd"] * 100, 2),
                "年化波动%": round(m["ann_vol"] * 100, 2),
                "夏普": round(m["sharpe"], 2),
                "卡玛": round(m["calmar"], 2),
                "20万期末(万)": round(m["end_val"] / 10000.0, 2),
                "笔数": res.total_trades,
                "7天罚费次": res.penalty_7d_count,
                "平均防御仓%": round(res.avg_safe_weight * 100, 1),
            }
        )

    out = pd.DataFrame(rows)
    print(f"\n==================== {label} ({start_date} ~ {prices.index[-1].date()}) ====================")
    print(out.to_markdown(index=False))
    return out


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prices, cash = load_data()
    df_long = summarize_period(prices, cash, LONG_START, "长周期全量横评 (13.8年)")
    df_live = summarize_period(prices, cash, LIVE_START, "纯实盘近5.75年横评 (含科创50全员真实C类)")

    df_long.to_csv(PROC_DIR / "compare_long.csv", index=False)
    df_live.to_csv(PROC_DIR / "compare_live.csv", index=False)


if __name__ == "__main__":
    main()

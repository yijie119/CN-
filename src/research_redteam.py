"""
阶段 2.2：红队全维度审计 & 7 大历史危机/脉冲压力测试

针对横评胜出的核心候选池，执行对标原版方案 A 级别的 7 轮红队审计：
1. 7 大 A 股历史危机/脉冲压力测试
2. 动量窗口参数高原检验（防过拟合）
3. 调仓频率对比 & 10 组日历运气偏移分布（双切片 vs 单月 vs 4 切片 vs 周度）
4. No-Trade Band 缓冲区重校准（A 股免资本利得税）
5. 蚂蚁财富执行摩擦压测（0/1/2 天资金在途 + 30天0.1%赎回费对比 + 7天惩罚费审计）
6. 规则剪枝审计（倒波动率 vs 等权、Top1 vs Top2、MA200 双过滤、超额动量过滤、高波上限 50%）
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

from src.engine import StrategyConfig, compute_metrics, run_backtest
from src.research_compare import LIVE_START, LONG_START, load_data, run_buy_and_hold, run_static_rebalanced

ROOT = Path(__file__).resolve().parents[1]
PROC_DIR = ROOT / "data" / "processed"

STRESS_SCENARIOS = [
    ("2015-16 杠杆牛+股灾熔断", "2015-05-01", "2016-12-30"),
    ("2018 去杠杆+贸易战熊市", "2018-01-02", "2018-12-28"),
    ("2019-21 结构性牛市", "2019-01-02", "2021-12-31"),
    ("2022-24H1 成长长熊+红利独涨", "2022-01-04", "2024-08-30"),
    ("2024-09 政策底脉冲急涨", "2024-09-01", "2024-12-31"),
    ("2025-26 最新周期(纯实盘)", "2025-01-02", "2026-11-30"),
    ("全周期 (2013-02~2026-11)", LONG_START, "2026-11-30"),
]


def eval_cfg(prices: pd.DataFrame, cash: pd.Series, cfg: StrategyConfig, start: str = LONG_START) -> Dict:
    res = run_backtest(prices, cash, cfg, start_date=start)
    m = compute_metrics(res.nav, rf_series=cash)
    return {
        "方案": cfg.name,
        "年化%": round(m["cagr"] * 100, 2),
        "最大回撤%": round(m["mdd"] * 100, 2),
        "年化波动%": round(m["ann_vol"] * 100, 2),
        "夏普": round(m["sharpe"], 2),
        "卡玛": round(m["calmar"], 2),
        "20万期末(万)": round(m["end_val"] / 10000.0, 2),
        "笔数": res.total_trades,
        "7天罚费次": res.penalty_7d_count,
        "赎回费(元)": round(res.total_redemption_fees, 1),
        "平均防御仓%": round(res.avg_safe_weight * 100, 1),
    }


def run_stress_tests(
    prices: pd.DataFrame,
    cash: pd.Series,
    configs: List[StrategyConfig],
) -> pd.DataFrame:
    """用全周期连续跑出的净值切片统计各历史压力区间表现（避免区间起止日重新建仓失真）。"""
    navs: Dict[str, pd.Series] = {}
    trade_logs: Dict[str, pd.DataFrame] = {}

    for cfg in configs:
        res = run_backtest(prices, cash, cfg, start_date=LONG_START)
        navs[cfg.name] = res.nav
        trade_logs[cfg.name] = res.trade_log

    navs["BM_沪深300"] = run_buy_and_hold(prices["CSI300"], LONG_START)
    navs["BM_股债60/40"] = run_static_rebalanced(prices, {"CSI300": 0.6, "LONG_BOND": 0.4}, LONG_START)

    rows = []
    for label, s_dt, e_dt in STRESS_SCENARIOS:
        row = {"压力测试阶段": label}
        for name, nav in navs.items():
            sub = nav.loc[(nav.index >= pd.Timestamp(s_dt)) & (nav.index <= pd.Timestamp(e_dt))]
            if len(sub) < 5:
                row[name] = "N/A"
                continue
            tot_r = (sub.iloc[-1] / sub.iloc[0] - 1.0) * 100.0
            mdd = (sub / sub.cummax() - 1.0).min() * 100.0
            row[name] = f"{tot_r:+.1f}% / {mdd:.1f}%"
        rows.append(row)

    df = pd.DataFrame(rows)
    print("\n=== 7 大历史危机与脉冲压力测试 (区间收益 / 区间最大回撤) ===")
    print(df.to_markdown(index=False))
    return df


def run_full_redteam(
    core_assets: List[str],
    safe_asset: str = "SHORT_BOND",
    alt_pure_a_assets: List[str] | None = None,
) -> Dict[str, pd.DataFrame]:
    prices, cash = load_data()
    results: Dict[str, pd.DataFrame] = {}

    def mk(name: str, **overrides) -> StrategyConfig:
        base = dict(
            risk_assets=core_assets,
            safe_asset=safe_asset,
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
        base.update(overrides)
        return StrategyConfig(name=name, **base)

    # 1. 动量窗口参数高原审计
    win_specs = [
        ("W1_原版3/6/12M (63,126,252)", (63, 126, 252)),
        ("W2_快中1/3/6M (21,63,126)", (21, 63, 126)),
        ("W3_中短2/4/6M (42,84,126)", (42, 84, 126)),
        ("W4_中长2/6/12M (42,126,252)", (42, 126, 252)),
        ("W5_全谱1/3/6/12M (21,63,126,252)", (21, 63, 126, 252)),
        ("W6_单窗口6M (126)", (126,)),
        ("W7_单窗口12M (252)", (252,)),
        ("W8_极快1/2/3M (21,42,63)", (21, 42, 63)),
    ]
    df_win = pd.DataFrame([eval_cfg(prices, cash, mk(n, momentum_windows=w)) for n, w in win_specs])
    df_win_live = pd.DataFrame([eval_cfg(prices, cash, mk(n, momentum_windows=w), start=LIVE_START) for n, w in win_specs])
    df_win["近5.75年年化%"] = df_win_live["年化%"]
    df_win["近5.75年回撤%"] = df_win_live["最大回撤%"]
    df_win["近5.75年夏普"] = df_win_live["夏普"]
    print("\n=== 红队 1：动量窗口参数高原检验 (长周期13.8年 + 纯实盘5.75年) ===")
    print(df_win.to_markdown(index=False))
    results["windows"] = df_win

    # 2. 调仓频率 & 10 组日历偏移运气分布
    freq_cfgs = [
        mk("F1_双切片(第1/11日)"),
        mk("F2_单月极简(每月第1日)", rebalance_mode="monthly"),
        mk("F3_4切片周度滚动(每周25%)", rebalance_mode="weekly_4slice"),
        mk("F4_周度全仓(每周100%)", rebalance_mode="weekly_full"),
    ]
    df_freq = pd.DataFrame([eval_cfg(prices, cash, c) for c in freq_cfgs])
    print("\n=== 红队 2A：调仓频率横评 ===")
    print(df_freq.to_markdown(index=False))
    results["frequency"] = df_freq

    offset_rows = []
    for mode_label, mode in [("双切片 (10组配对)", "dual_slice"), ("单月 (10组日期)", "monthly")]:
        cagrs, mdds, sharpes = [], [], []
        for off in range(10):
            r = eval_cfg(prices, cash, mk(f"{mode}_{off}", rebalance_mode=mode, slice_offset=off))
            cagrs.append(r["年化%"])
            mdds.append(r["最大回撤%"])
            sharpes.append(r["夏普"])
        offset_rows.append(
            {
                "调度方式": mode_label,
                "年化均值%": round(float(np.mean(cagrs)), 2),
                "年化Std(pp)": round(float(np.std(cagrs, ddof=1)), 2),
                "年化区间%": f"{min(cagrs):.2f}% ~ {max(cagrs):.2f}%",
                "最大回撤区间%": f"{min(mdds):.2f}% ~ {max(mdds):.2f}%",
                "夏普均值": round(float(np.mean(sharpes)), 2),
            }
        )
    df_offset = pd.DataFrame(offset_rows)
    print("\n=== 红队 2B：10 组日历运气偏移稳定性审计 ===")
    print(df_offset.to_markdown(index=False))
    results["calendar_luck"] = df_offset

    # 3. No-Trade Band 缓冲区重校准
    bands = [0.0, 0.03, 0.05, 0.08, 0.10]
    df_band = pd.DataFrame([eval_cfg(prices, cash, mk(f"Band_{int(b*100)}%", no_trade_band=b)) for b in bands])
    print("\n=== 红队 3：No-Trade Band 缓冲区重校准 (A 股免资本利得税) ===")
    print(df_band.to_markdown(index=False))
    results["no_trade_band"] = df_band

    # 4. 蚂蚁财富执行摩擦压测（在途天数 & 30天0.1%赎回费）
    fee_30d = {a: 0.001 for a in core_assets + ([safe_asset] if safe_asset != "CASH" else [])}
    fric_cfgs = [
        mk("T0_0天在途(同公司转换/备付金) + 全7天免赎", transit_days=0),
        mk("T1_1天在途(普通T+1赎回再买) + 全7天免赎", transit_days=1),
        mk("T2_2天在途(慢速跨公司) + 全7天免赎", transit_days=2),
        mk("T3_0天在途 + 混入30天0.1%赎回费基金", transit_days=0, fee_7_29_map=fee_30d),
        mk("T4_1天在途 + 混入30天0.1%赎回费基金", transit_days=1, fee_7_29_map=fee_30d),
    ]
    df_fric = pd.DataFrame([eval_cfg(prices, cash, c) for c in fric_cfgs])
    print("\n=== 红队 4：蚂蚁财富真实执行摩擦压测 (资金在途 + 赎回费阶梯) ===")
    print(df_fric.to_markdown(index=False))
    results["friction"] = df_fric

    # 5. 规则剪枝审计（配权 / TopK / 过滤 / 高波上限）
    prune_cfgs = [
        mk("R0_基线(倒波动率 + Top2 + M>0)"),
        mk("R1_等权配权(Equal Weight)", weighting="equal"),
        mk("R2_集中持仓Top1(只买第1名)", top_k=1),
        mk("R3_分散持仓Top3(选前3名)", top_k=3),
        mk("R4_超额动量过滤(M > 余额宝收益)", abs_filter_mode="cash"),
        mk("R5_叠加MA200双过滤(M>0且P>MA200)", abs_filter_mode="ma200"),
        mk("R6_高波单切片上限50%(创业板<=50%)", asset_caps={"CHINEXT": 0.50}),
        mk("R7_长债单切片上限60%(防债霸仓)", asset_caps={"LONG_BOND": 0.60}),
        mk("R8_单正动量满仓100%(不留50%现金)", single_pos_weight=1.0),
    ]
    df_prune = pd.DataFrame([eval_cfg(prices, cash, c) for c in prune_cfgs])
    df_prune_live = pd.DataFrame([eval_cfg(prices, cash, c, start=LIVE_START) for c in prune_cfgs])
    df_prune["5.75年化%"] = df_prune_live["年化%"]
    df_prune["5.75MDD%"] = df_prune_live["最大回撤%"]
    df_prune["5.75夏普"] = df_prune_live["夏普"]
    print("\n=== 红队 5：规则剪枝审计 (是否需要加/改规则) ===")
    print(df_prune.to_markdown(index=False))
    results["pruning"] = df_prune

    # 6. 7 大历史压力测试
    stress_cfgs = [
        mk("方案CN-A(4件套双切片)"),
        mk("对照_单月极简", rebalance_mode="monthly"),
        mk("对照_4切片周度", rebalance_mode="weekly_4slice"),
        mk("对照_3件套无债(创/红利/金)", risk_assets=["CHINEXT", "DIV_LOWVOL", "GOLD"]),
    ]
    if alt_pure_a_assets:
        stress_cfgs.append(mk("对照_纯A股4选2", risk_assets=alt_pure_a_assets, safe_asset="CASH"))
    df_stress = run_stress_tests(prices, cash, stress_cfgs)
    results["stress"] = df_stress

    for k, df in results.items():
        df.to_csv(PROC_DIR / f"redteam_{k}.csv", index=False)

    return results


if __name__ == "__main__":
    run_full_redteam(
        core_assets=["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"],
        safe_asset="CASH",
        alt_pure_a_assets=["CSI300", "CHINEXT", "STAR50", "DIV_LOWVOL"],
    )

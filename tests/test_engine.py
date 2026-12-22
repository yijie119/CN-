"""Unit tests for Ant Fortune C-share backtest engine."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.engine import (
    StrategyConfig,
    build_rebalance_schedule,
    compute_slice_weights,
    run_backtest,
)


def _make_synthetic_prices(n_days: int = 400) -> tuple[pd.DataFrame, pd.Series]:
    dates = pd.bdate_range("2020-01-02", periods=n_days)
    rng = np.random.default_rng(42)
    # Asset A: steady uptrend, low vol
    r_a = 0.0008 + rng.normal(0, 0.005, n_days)
    # Asset B: higher uptrend, higher vol
    r_b = 0.0012 + rng.normal(0, 0.015, n_days)
    # Asset C: downtrend
    r_c = -0.0006 + rng.normal(0, 0.010, n_days)

    prices = pd.DataFrame(
        {
            "A": np.cumprod(1 + r_a),
            "B": np.cumprod(1 + r_b),
            "C": np.cumprod(1 + r_c),
        },
        index=dates,
    )
    cash = pd.Series(np.cumprod(1 + np.full(n_days, 0.02 / 252.0)), index=dates)
    return prices, cash


def test_strict_causality_shift1():
    """Modifying prices on day t or later must NOT affect target weights computed for day t."""
    prices, cash = _make_synthetic_prices(350)
    cfg = StrategyConfig(name="test", risk_assets=["A", "B", "C"])

    t_idx = 300
    w_before = compute_slice_weights(prices.iloc[:t_idx], cash.iloc[:t_idx], cfg)

    prices_shocked = prices.copy()
    prices_shocked.iloc[t_idx:] *= 0.01  # Massive crash starting on day t
    w_after = compute_slice_weights(prices_shocked.iloc[:t_idx], cash.iloc[:t_idx], cfg)
    assert w_before == w_after


def test_single_positive_momentum_fixed_half_cash():
    """When only 1 asset has positive momentum, allocate 50% to it and 50% to safe asset."""
    dates = pd.bdate_range("2020-01-02", periods=300)
    prices = pd.DataFrame(
        {
            "UP": np.linspace(1.0, 1.5, 300),
            "DOWN1": np.linspace(1.0, 0.7, 300),
            "DOWN2": np.linspace(1.0, 0.6, 300),
        },
        index=dates,
    )
    cfg = StrategyConfig(name="single_pos", risk_assets=["UP", "DOWN1", "DOWN2"], safe_asset="CASH")
    w = compute_slice_weights(prices, None, cfg)
    assert pytest.approx(w["UP"], abs=1e-6) == 0.50
    assert pytest.approx(w["CASH"], abs=1e-6) == 0.50


def test_all_negative_momentum_full_safe():
    """When all assets have non-positive momentum, allocate 100% to safe asset."""
    dates = pd.bdate_range("2020-01-02", periods=300)
    prices = pd.DataFrame(
        {
            "D1": np.linspace(1.0, 0.8, 300),
            "D2": np.linspace(1.0, 0.7, 300),
        },
        index=dates,
    )
    cfg = StrategyConfig(name="all_neg", risk_assets=["D1", "D2"], safe_asset="CASH")
    w = compute_slice_weights(prices, None, cfg)
    assert w == {"CASH": 1.0}


def test_dual_slice_avoids_7d_penalty():
    """Standard dual-slice (day 1 & day 11) should trigger zero 7-day redemption penalties."""
    prices, cash = _make_synthetic_prices(500)
    cfg = StrategyConfig(
        name="dual",
        risk_assets=["A", "B", "C"],
        rebalance_mode="dual_slice",
        no_trade_band=0.05,
        transit_days=0,
    )
    res = run_backtest(prices, cash, cfg, start_date=str(prices.index[260].date()))
    assert res.penalty_7d_count == 0
    assert res.total_redemption_fees == 0.0
    assert len(res.nav) == 500 - 260


def test_transit_days_runs_cleanly():
    """Transit days 0, 1, 2 should all produce valid NAV curves without NaNs."""
    prices, cash = _make_synthetic_prices(450)
    for td in (0, 1, 2):
        cfg = StrategyConfig(name=f"td_{td}", risk_assets=["A", "B", "C"], transit_days=td)
        res = run_backtest(prices, cash, cfg, start_date=str(prices.index[260].date()))
        assert not res.nav.isna().any()
        assert (res.nav > 0).all()


def test_rebalance_schedule_dual_slice_count():
    dates = pd.bdate_range("2024-01-01", "2024-12-31")
    sched = build_rebalance_schedule(dates, "dual_slice", slice_offset=0)
    # 12 months * 2 slices = 24 dates
    assert len(sched) == 24
    assert sum(1 for v in sched.values() if v == 0) == 12
    assert sum(1 for v in sched.values() if v == 1) == 12


def test_cli_fifo_7day_lock_check():
    from datetime import date
    from src.signal_cn import check_fifo_7day

    lots = [
        {"date": "2026-11-10", "shares": 1000.0},  # 20 days old (safe)
        {"date": "2026-11-27", "shares": 500.0},   # 3 days old (unsafe, wait 4 days)
    ]
    # Selling 800 shares uses only the old lot -> 0 unsafe
    unsafe_sh, wait_d = check_fifo_7day(lots, 800.0, date(2026, 11, 30))
    assert unsafe_sh == 0.0
    assert wait_d == 0

    # Selling 1200 shares eats 200 from the 3-day-old lot -> triggers 7d warning
    unsafe_sh2, wait_d2 = check_fifo_7day(lots, 1200.0, date(2026, 11, 30))
    assert pytest.approx(unsafe_sh2, abs=1e-6) == 200.0
    assert wait_d2 == 4


def test_no_intraday_execution_lookahead():
    """Shocking close prices on rebalance day T must NOT alter T-day sell triggers or sell share quantities."""
    prices, cash = _make_synthetic_prices(500)
    cfg = StrategyConfig(name="strict_exec", risk_assets=["A", "B", "C"], no_trade_band=0.05)
    start = str(prices.index[260].date())
    res_base = run_backtest(prices, cash, cfg, start_date=start)
    sells_base = res_base.trade_log[res_base.trade_log["action"] == "SELL"]
    assert len(sells_base) > 0
    test_t = pd.Timestamp(sells_base.iloc[len(sells_base) // 2]["date"])

    # Shock prices on day T and after
    p_shock = prices.copy()
    p_shock.loc[test_t, "A"] *= 1.80
    p_shock.loc[test_t, "B"] *= 0.45
    p_shock.loc[p_shock.index > test_t] *= 0.20

    res_shock = run_backtest(p_shock, cash, cfg, start_date=start)

    # All NAV before T must match bit-for-bit
    diff_prev = (res_base.nav.loc[:test_t].iloc[:-1] - res_shock.nav.loc[:test_t].iloc[:-1]).abs().max()
    assert diff_prev < 1e-9

    # On day T itself, SELL assets and SELL share quantities must match bit-for-bit
    s_b = res_base.trade_log[(res_base.trade_log["date"] == test_t) & (res_base.trade_log["action"] == "SELL")][["asset", "shares"]].reset_index(drop=True)
    s_s = res_shock.trade_log[(res_shock.trade_log["date"] == test_t) & (res_shock.trade_log["action"] == "SELL")][["asset", "shares"]].reset_index(drop=True)
    assert list(s_b["asset"]) == list(s_s["asset"])
    assert np.allclose(s_b["shares"].values, s_s["shares"].values, atol=1e-9)


def test_cli_month_start_slice_anchor_dates():
    """On the 1st trading day of a new month before close, last month's final close must become Slice A anchor."""
    from datetime import date
    from src.signal_cn import get_slice_anchor_dates

    # Business days spanning Oct-Nov 2026 (2026-11-30 is Monday, last day of Nov)
    td = pd.bdate_range("2026-10-01", "2026-11-30")
    nov_days = td[(td.year == 2026) & (td.month == 11)]
    oct_days = td[(td.year == 2026) & (td.month == 10)]

    # Case 1: Dec 1 morning before close (latest closed NAV is 2026-11-30)
    a_dt, b_dt, cnt, msg = get_slice_anchor_dates(td, pd.Timestamp("2026-11-30"), exec_date=date(2026, 12, 1))
    assert a_dt == pd.Timestamp("2026-11-30")
    assert b_dt == nov_days[9]
    assert cnt == 0
    assert "切片 A" in msg

    # Case 2: Nov 11th trading day morning (latest closed NAV is 10th trading day of Nov)
    a_dt2, b_dt2, cnt2, msg2 = get_slice_anchor_dates(td, nov_days[9], exec_date=nov_days[10].date())
    assert a_dt2 == oct_days[-1]
    assert b_dt2 == nov_days[9]
    assert cnt2 == 10
    assert "切片 B" in msg2


def test_pwa_signal_exporter_offline():
    """Verify scripts/update_cn_signal.py produces valid public signal JSON matching strict T-1 rules."""
    from datetime import date
    from pathlib import Path
    from scripts.update_cn_signal import build_payload

    raw_dir = Path(__file__).resolve().parents[1] / "data" / "raw"
    if not (raw_dir / "fund_004744_v2.csv").exists():
        pytest.skip("Offline raw cache not present")

    payload = build_payload(date(2026, 12, 1), raw_dir, after_close=False)
    assert payload["asof_date"] == "2026-12-01"
    assert payload["exec_trade_date"] == "2026-12-01"
    assert payload["last_cn_close_date"] == "2026-11-30"
    assert payload["preorder_mode"] is False
    assert payload["waiting_nav"] is False
    assert payload["calendar"]["is_tranche_a_day"] is True
    assert payload["calendar"]["is_tranche_b_day"] is False

    cn_a = payload["presets"]["CN_A"]
    assert cn_a["is_rebal_today"] is True
    assert cn_a["tranche_a"]["signal_date"] == "2026-11-30"
    assert cn_a["tranche_b"]["signal_date"] == "2026-11-13"
    assert pytest.approx(sum(cn_a["target_weights"].values()) + cn_a["target_cash"], abs=1e-5) == 1.0
    assert cn_a["target_weights"]["009803"] > 0.65
    assert cn_a["target_weights"]["020603"] > 0.25

    # Case B: Prior trading day evening (2026-11-30 after close, when 11/30 NAVs are all ready)
    eve = build_payload(date(2026, 11, 30), raw_dir, after_close=True)
    assert eve["asof_date"] == "2026-11-30"
    assert eve["exec_trade_date"] == "2026-12-01"
    assert eve["preorder_mode"] is True
    assert eve["waiting_nav"] is False
    assert eve["nav_ready_count"] == 4
    assert eve["presets"]["CN_A"]["is_rebal_today"] is True
    assert eve["presets"]["CN_A"]["tranche_a"]["signal_date"] == "2026-11-30"
    assert eve["presets"]["CN_A"]["target_weights"] == cn_a["target_weights"]

    # Case C: 2026-12-01 evening before 12/01 NAVs publish -> waiting_nav=True, next day 12/02 not rebal
    eve_dec1 = build_payload(date(2026, 12, 1), raw_dir, after_close=True)
    assert eve_dec1["exec_trade_date"] == "2026-12-02"
    assert eve_dec1["waiting_nav"] is True
    assert eve_dec1["presets"]["CN_A"]["is_rebal_today"] is False
    assert eve_dec1["presets"]["CN_A"]["next_rebal"]["next_rebal_date"] == "2026-12-15"
    assert eve_dec1["presets"]["CN_A"]["next_rebal"]["next_rebal_evening_date"] == "2026-12-14"

    # Verify CN_M equals exact 50/50 blend of CN_A and CN_STEADY
    cn_m = payload["presets"]["CN_M"]
    cn_s = payload["presets"]["CN_STEADY"]
    for a in cn_m["assets"]:
        exp_w = 0.5 * cn_a["target_weights"][a] + 0.5 * cn_s["target_weights"][a]
        assert pytest.approx(cn_m["target_weights"][a], abs=1e-5) == exp_w
    assert pytest.approx(cn_m["target_cash"], abs=1e-5) == 0.5 * (cn_a["target_cash"] + cn_s["target_cash"])


def test_cn_m_blend_weights_and_zero_7d_penalty():
    """Single-account CN-M (blend_sub_configs=[CN-A, CN-Steady]) averages slice weights with 0 7-day penalties."""
    prices, cash = _make_synthetic_prices(480)
    rng = np.random.default_rng(99)
    prices["D"] = np.cumprod(1 + 0.0005 + rng.normal(0, 0.004, len(prices)))
    assets = ["A", "B", "C", "D"]
    cfg_a = StrategyConfig(name="A", risk_assets=assets, top_k=2)
    cfg_s = StrategyConfig(name="S", risk_assets=assets, top_k=3)
    cfg_m = StrategyConfig(name="M", risk_assets=assets, top_k=2, blend_sub_configs=[cfg_a, cfg_s])

    wa = compute_slice_weights(prices.iloc[:350], cash.iloc[:350], cfg_a)
    ws = compute_slice_weights(prices.iloc[:350], cash.iloc[:350], cfg_s)
    wm = compute_slice_weights(prices.iloc[:350], cash.iloc[:350], cfg_m)
    for k in set(wa) | set(ws):
        assert pytest.approx(wm.get(k, 0.0), abs=1e-6) == 0.5 * wa.get(k, 0.0) + 0.5 * ws.get(k, 0.0)

    res_m = run_backtest(prices, cash, cfg_m, start_date=str(prices.index[260].date()))
    assert res_m.penalty_7d_count == 0
    assert res_m.total_redemption_fees == 0.0







def _risk_limit_cfg(**overrides) -> StrategyConfig:
    base = dict(
        risk_assets=["E1", "E2", "BOND"],
        top_k=2,
        overflow_asset="BOND",
        group_cap_assets=("E1", "E2"),
    )
    return StrategyConfig(name="risk", **{**base, **overrides})


def _two_equities_one_bond(bond_drift: float = 0.0001) -> pd.DataFrame:
    rng = np.random.default_rng(5)
    n = 400
    common = rng.normal(0, 0.02, n)
    e1 = 0.003 + common + rng.normal(0, 0.002, n)
    e2 = 0.003 + common + rng.normal(0, 0.002, n)
    bond = bond_drift + rng.normal(0, 0.0003, n)
    return pd.DataFrame(
        {"E1": np.cumprod(1 + e1), "E2": np.cumprod(1 + e2), "BOND": np.cumprod(1 + bond)},
        index=pd.bdate_range("2020-01-02", periods=n),
    )


def test_group_cap_moves_excess_to_overflow_asset():
    w = compute_slice_weights(_two_equities_one_bond(), None, _risk_limit_cfg(group_cap=0.6))
    assert pytest.approx(w["E1"] + w["E2"], abs=1e-9) == 0.6
    assert pytest.approx(w["BOND"], abs=1e-9) == 0.4


def test_vol_target_caps_portfolio_vol_without_leverage():
    prices = _two_equities_one_bond()
    w = compute_slice_weights(prices, None, _risk_limit_cfg(vol_target=0.12))
    vec = np.array([w.get(a, 0.0) for a in prices.columns])
    cov = np.cov(prices.pct_change().iloc[-20:].values, rowvar=False) * 252
    assert np.sqrt(vec @ cov @ vec) < 0.125
    assert pytest.approx(sum(w.values()), abs=1e-9) == 1.0
    # 波动率低于上限时权重不变
    assert compute_slice_weights(prices, None, _risk_limit_cfg(vol_target=9.0)) == compute_slice_weights(prices, None, _risk_limit_cfg())


def test_risk_limit_excess_goes_to_cash_when_bond_momentum_negative():
    w = compute_slice_weights(_two_equities_one_bond(bond_drift=-0.0005), None, _risk_limit_cfg(group_cap=0.6))
    assert "BOND" not in w
    assert pytest.approx(w["CASH"], abs=1e-9) == 0.4


def test_fast_simulator_matches_engine():
    """研究脚本的快速模拟器必须与正式引擎逐日一致。"""
    from src import research_optimize as ro

    for params, offset in ((ro.CN_V12, 0), (ro.CN_V08, 4), (ro.CN_S, 7)):
        fast, _ = ro.simulate(params, offset)
        res = run_backtest(ro.PRICES, ro.CASH, params.engine_config("x", slice_offset=offset), ro.LONG_START)
        assert np.allclose(fast.values, res.nav.values, rtol=1e-6)
        assert res.penalty_7d_count == 0


def test_pwa_cn_v12_matches_engine_on_every_rebalance_day():
    """网页信号脚本里的 CN-V12 切片权重，必须与回测引擎在每个历史调仓日算出的完全一致。"""
    from scripts.update_cn_signal import ASSET_META, V12_LIMITS, V12_VOL_FLOOR, compute_single_tranche
    from src.research_optimize import CN_V12

    root = Path(__file__).resolve().parents[1]
    prices = pd.read_csv(root / "data" / "processed" / "cn_assets_nav.csv", index_col="date", parse_dates=True)
    code_of = {m["key"]: code for code, m in ASSET_META.items()}
    by_key = prices[list(code_of)]
    by_code = by_key.rename(columns=code_of)
    cfg = CN_V12.engine_config("CN-V12")
    days = build_rebalance_schedule(prices.index[prices.index >= "2013-02-01"], "dual_slice")

    n_equity_capped = n_vol_capped = 0
    for d in days:
        t = prices.index.get_loc(d) - 1
        tr = compute_single_tranche(by_code, t, list(ASSET_META), 2, vol_floor=V12_VOL_FLOOR, limits=V12_LIMITS)
        expected = compute_slice_weights(by_key.iloc[: t + 1], None, cfg)
        for key, code in code_of.items():
            assert tr["weights"][code] == pytest.approx(expected.get(key, 0.0), abs=5e-6), (d, key)
        assert tr["cash_weight"] == pytest.approx(expected.get("CASH", 0.0), abs=5e-6), d
        n_equity_capped += tr["risk"]["equity_capped"]
        n_vol_capped += tr["risk"]["vol_capped"]
    assert len(days) > 300 and n_equity_capped > 0 and n_vol_capped > 0  # 两道上限都真的被触发过

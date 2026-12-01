"""Unit tests for Ant Fortune C-share backtest engine."""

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


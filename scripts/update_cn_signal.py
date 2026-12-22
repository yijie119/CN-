#!/usr/bin/env python3
"""
Standalone daily signal exporter for Scheme CN-A / CN-M / CN-Steady / CN-V12 PWA (GitHub Actions & Local).
Strictly reuses the audited T-1 Dual-Slice Multi-Asset Dual Momentum logic for Ant Fortune C-share funds.
Outputs ONLY public market signal data to docs/signal_latest.json (ZERO personal data).
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

CST = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "docs" / "signal_latest.json"
DEFAULT_RAW_DIR = ROOT / "data" / "raw"

HORIZONS = (63, 126, 252)
VOL_WINDOW = 60
VOL_FLOOR = 0.05

# CN-V12 参数，须与 src/research_optimize.py 的 CN_V12 保持一致（tests/test_engine.py 逐个调仓日比对引擎权重）
V12_VOL_FLOOR = 0.08
V12_LIMITS = {"equity_cap": 0.60, "vol_cap": 0.12}
VOL_CAP_WINDOW = 20
EQUITY_CODES = ("004744", "020603")
BOND_CODE = "009803"

ASSET_META = {
    "004744": {
        "code": "004744",
        "key": "CHINEXT",
        "name": "易方达创业板ETF联接C",
        "short": "创业板",
        "company": "易方达基金",
        "fee": "0.45%/年",
        "free_days": 7,
        "color": "#dc2626",
    },
    "020603": {
        "code": "020603",
        "key": "DIV_LOWVOL",
        "name": "易方达中证红利低波ETF联接C",
        "short": "红利低波",
        "company": "易方达基金",
        "fee": "0.45%/年",
        "free_days": 7,
        "color": "#059669",
    },
    "008702": {
        "code": "008702",
        "key": "GOLD",
        "name": "华夏黄金ETF联接C",
        "short": "黄金ETF联接",
        "company": "华夏基金",
        "fee": "0.55%/年",
        "free_days": 7,
        "color": "#d97706",
    },
    "009803": {
        "code": "009803",
        "key": "LONG_BOND",
        "name": "易方达中债7-10年国开债指数C",
        "short": "7-10年国开债",
        "company": "易方达基金",
        "fee": "0.30%/年",
        "free_days": 7,
        "color": "#2563eb",
    },
}

# Built-in SSE/SZSE China A-share market holidays (2025-2028)
CN_HOLIDAYS_FALLBACK = {
    # 2025
    "2025-01-01",
    "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31",
    "2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04",
    "2025-04-04", "2025-04-05", "2025-04-06",
    "2025-05-01", "2025-05-02", "2025-05-03", "2025-05-04", "2025-05-05",
    "2025-05-31", "2025-06-01", "2025-06-02",
    "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-04",
    "2025-10-05", "2025-10-06", "2025-10-07", "2025-10-08",
    # 2026
    "2026-01-01", "2026-01-02", "2026-01-03",
    "2026-02-15", "2026-02-16", "2026-02-17", "2026-02-18",
    "2026-02-19", "2026-02-20", "2026-02-21", "2026-02-22", "2026-02-23",
    "2026-04-04", "2026-04-05", "2026-04-06",
    "2026-05-01", "2026-05-02", "2026-05-03", "2026-05-04", "2026-05-05",
    "2026-06-19", "2026-06-20", "2026-06-21",
    "2026-09-25", "2026-09-26", "2026-09-27",
    "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04",
    "2026-10-05", "2026-10-06", "2026-10-07",
    # 2027
    "2027-01-01", "2027-01-02", "2027-01-03",
    "2027-02-05", "2027-02-06", "2027-02-07", "2027-02-08",
    "2027-02-09", "2027-02-10", "2027-02-11", "2027-02-12",
    "2027-04-05",
    "2027-05-01", "2027-05-02", "2027-05-03", "2027-05-04", "2027-05-05",
    "2027-06-09", "2027-06-10", "2027-06-11",
    "2027-09-15", "2027-09-16", "2027-09-17",
    "2027-10-01", "2027-10-02", "2027-10-03", "2027-10-04",
    "2027-10-05", "2027-10-06", "2027-10-07",
    # 2028
    "2028-01-01", "2028-01-02", "2028-01-03",
    "2028-01-25", "2028-01-26", "2028-01-27", "2028-01-28",
    "2028-01-29", "2028-01-30", "2028-01-31", "2028-02-01",
    "2028-04-04",
    "2028-05-01", "2028-05-02", "2028-05-03", "2028-05-04", "2028-05-05",
    "2028-05-29",
    "2028-10-01", "2028-10-02", "2028-10-03", "2028-10-04",
    "2028-10-05", "2028-10-06", "2028-10-07",
}


def is_cn_trading_day(d: date) -> bool:
    """True if `d` is an open China A-share (SSE/SZSE) trading day."""
    if d.weekday() >= 5:
        return False
    if d.isoformat() in CN_HOLIDAYS_FALLBACK:
        return False
    return True


def next_cn_trading_day(d: date) -> date:
    """Return the first open China A-share trading day strictly after `d`."""
    cur = d + timedelta(days=1)
    while not is_cn_trading_day(cur):
        cur += timedelta(days=1)
    return cur


def prev_cn_trading_day(d: date) -> date:
    """Return the last open China A-share trading day strictly before `d`."""
    cur = d - timedelta(days=1)
    while not is_cn_trading_day(cur):
        cur -= timedelta(days=1)
    return cur


def list_month_cn_days(year: int, month: int) -> list[date]:
    d = date(year, month, 1)
    out = []
    while d.month == month:
        if is_cn_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def is_calendar_rebal_day(d: date) -> tuple[bool, str]:
    """Check purely by A-share trading calendar whether `d` is Day 1 (Slice A) or Day 11 (Slice B)."""
    if not is_cn_trading_day(d):
        return False, ""
    days = list_month_cn_days(d.year, d.month)
    if len(days) >= 1 and d == days[0]:
        return True, "切片 A（本月第1交易日）"
    if len(days) >= 11 and d == days[10]:
        return True, "切片 B（本月第11交易日）"
    return False, ""


def compute_next_rebal_info(ref_exec_date: date) -> dict:
    """Compute exact upcoming A-share rebalance dates (Day 1 & Day 11) and their prior-evening pre-order dates."""
    is_open = is_cn_trading_day(ref_exec_date)
    cur_days = list_month_cn_days(ref_exec_date.year, ref_exec_date.month)
    ny, nm = (ref_exec_date.year + 1, 1) if ref_exec_date.month == 12 else (ref_exec_date.year, ref_exec_date.month + 1)
    next_days = list_month_cn_days(ny, nm)

    candidates: list[tuple[date, str]] = []
    if len(cur_days) >= 1:
        candidates.append((cur_days[0], "切片 A（本月第1交易日）"))
    if len(cur_days) >= 11:
        candidates.append((cur_days[10], "切片 B（本月第11交易日）"))
    if len(next_days) >= 1:
        candidates.append((next_days[0], "切片 A（下月第1交易日）"))
    if len(next_days) >= 11:
        candidates.append((next_days[10], "切片 B（下月第11交易日）"))

    next_dt, next_lbl = None, ""
    for dt, lbl in candidates:
        if dt > ref_exec_date:
            next_dt, next_lbl = dt, lbl
            break

    td_until = 0
    if next_dt:
        cur = ref_exec_date + timedelta(days=1)
        while cur <= next_dt:
            if is_cn_trading_day(cur):
                td_until += 1
            cur += timedelta(days=1)

    wd_cn = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    eve_dt = prev_cn_trading_day(next_dt) if next_dt else None
    return {
        "is_cn_open_today": is_open,
        "today_weekday": wd_cn[ref_exec_date.weekday()],
        "next_rebal_date": next_dt.isoformat() if next_dt else "",
        "next_rebal_weekday": wd_cn[next_dt.weekday()] if next_dt else "",
        "next_rebal_evening_date": eve_dt.isoformat() if eve_dt else "",
        "next_rebal_evening_weekday": wd_cn[eve_dt.weekday()] if eve_dt else "",
        "next_rebal_label": next_lbl,
        "trading_days_until_next": td_until,
    }


def _fetch_open_fund_df(code: str, offline_raw_dir: Path | None) -> pd.DataFrame:
    """Load unit_nav + accum_nav + daily_pct either from local cache or live Eastmoney via akshare."""
    if offline_raw_dir is not None:
        p = offline_raw_dir / f"fund_{code}_v2.csv"
        if not p.exists():
            raise FileNotFoundError(f"离线缓存不存在: {p}")
        df = pd.read_csv(p, parse_dates=["date"])
    else:
        import akshare as ak

        u_raw = ak.fund_open_fund_info_em(symbol=code, indicator="单位净值走势")
        a_raw = ak.fund_open_fund_info_em(symbol=code, indicator="累计净值走势")
        u_df = pd.DataFrame(
            {
                "date": pd.to_datetime(u_raw["净值日期"]),
                "unit_nav": pd.to_numeric(u_raw["单位净值"], errors="coerce"),
                "daily_pct": pd.to_numeric(u_raw["日增长率"], errors="coerce"),
            }
        ).dropna(subset=["date", "unit_nav"])
        a_df = pd.DataFrame(
            {
                "date": pd.to_datetime(a_raw["净值日期"]),
                "accum_nav": pd.to_numeric(a_raw["累计净值"], errors="coerce"),
            }
        ).dropna(subset=["date", "accum_nav"])
        df = pd.merge(u_df, a_df, on="date", how="left")
        time.sleep(0.15)

    df = df.sort_values("date").drop_duplicates("date").set_index("date")
    df.index = pd.to_datetime(df.index).normalize()
    return df


def _reconstruct_tr_series(code: str, df: pd.DataFrame) -> tuple[pd.Series, pd.Series, list[str]]:
    """
    精确还原场外基金分红再投资复权净值，同时返回最新单位净值序列与异常警报。
    逻辑与 src/data_fetch.py:fetch_open_fund_tr 完全一致。
    """
    warnings: list[str] = []
    u = df["unit_nav"].astype(float).values
    acc = df["accum_nav"].astype(float).ffill().values
    dp = (df["daily_pct"].astype(float) / 100.0).values
    rets = np.zeros(len(df), dtype=float)

    for i in range(1, len(df)):
        if u[i - 1] <= 0 or not np.isfinite(u[i - 1]) or not np.isfinite(u[i]):
            continue
        du = u[i] - u[i - 1]
        da = acc[i] - acc[i - 1] if (np.isfinite(acc[i]) and np.isfinite(acc[i - 1])) else du
        div_est = da - du
        raw_ratio = u[i] / u[i - 1]
        if (raw_ratio < 0.70 or raw_ratio > 1.45) and np.isfinite(dp[i]) and abs(dp[i]) < 0.25:
            rets[i] = dp[i]
        elif abs(div_est) > 1e-4:
            if np.isfinite(dp[i]) and abs(dp[i]) > 1e-7 and abs(dp[i] - ((u[i] + div_est) / u[i - 1] - 1.0)) < 0.01:
                rets[i] = dp[i]
            else:
                rets[i] = (u[i] + div_est) / u[i - 1] - 1.0
        else:
            rets[i] = raw_ratio - 1.0

    tr = pd.Series(np.cumprod(1.0 + rets), index=df.index, name=code)
    unit = df["unit_nav"].astype(float).rename(code)

    recent_r = tr.tail(260).pct_change()
    bad = recent_r[recent_r.abs() > 0.18]
    for dt, val in bad.items():
        warnings.append(
            f"异常净值警报: {ASSET_META[code]['name']}({code}) 在 {dt.date()} 单日涨跌幅 {val*100:+.2f}%，"
            f"请先在支付宝核对是否大额分红/折算后再操作！"
        )
    return tr, unit, warnings


def _fetch_yuebao_yield(offline_raw_dir: Path | None) -> float | None:
    """Optional: fetch latest 天弘余额宝 (000198) approximate annualized yield for display."""
    try:
        if offline_raw_dir is not None:
            p = offline_raw_dir / "money_000198.csv"
            if p.exists():
                mdf = pd.read_csv(p, parse_dates=["date"]).sort_values("date")
                per10k = float(mdf["per_10k"].tail(7).mean())
                return round(per10k / 10000.0 * 365.0, 4)
            return None
        import akshare as ak

        raw = ak.fund_open_fund_info_em(symbol="000198", indicator="每万份收益")
        vals = pd.to_numeric(raw["每万份收益"], errors="coerce").dropna().tail(7)
        if len(vals) > 0:
            return round(float(vals.mean()) / 10000.0 * 365.0, 4)
    except Exception:
        pass
    return None


def _apply_risk_limits(
    sub: pd.DataFrame, weights: dict[str, float], bond_mom: float, equity_cap: float, vol_cap: float
) -> tuple[dict[str, float], dict]:
    """
    单切片风控（与 src/engine.py:_apply_risk_limits 一致）：先压 A 股权益合计权重，再压组合 20 日年化波动率。
    减下的部分转入国开债；国开债动量不为正时留在余额宝。
    """
    w = dict(weights)
    moved = 0.0

    equity_raw = sum(w[c] for c in EQUITY_CODES)
    equity_capped = equity_raw > equity_cap
    if equity_capped:
        for c in EQUITY_CODES:
            w[c] *= equity_cap / equity_raw
        moved += equity_raw - equity_cap

    port_vol = 0.0
    held = [a for a in w if w[a] > 0.0]
    if held:
        rets = sub[held].iloc[-(VOL_CAP_WINDOW + 1) :].pct_change().iloc[1:]
        cov = np.atleast_2d(np.cov(rets.values, rowvar=False, ddof=1)) * 252.0
        vec = np.array([w[a] for a in held])
        port_vol = float(np.sqrt(max(vec @ cov @ vec, 0.0)))
    vol_capped = port_vol > vol_cap
    if vol_capped:
        for a in held:
            if a != BOND_CODE:
                cut = w[a] * (1.0 - vol_cap / port_vol)
                w[a] -= cut
                moved += cut

    to_bond = bond_mom > 0.0
    if to_bond:
        w[BOND_CODE] += moved
    return w, {
        "equity_cap": equity_cap,
        "vol_cap": vol_cap,
        "raw_weights": {a: round(v, 6) for a, v in weights.items()},
        "equity_raw": round(equity_raw, 6),
        "equity_capped": equity_capped,
        "port_vol": round(port_vol, 6),
        "vol_capped": vol_capped,
        "moved": round(moved, 6),
        "moved_to": BOND_CODE if to_bond else "CASH",
    }


def compute_single_tranche(
    sig_df: pd.DataFrame,
    signal_idx: int,
    assets: list[str],
    top_k: int,
    vol_floor: float = VOL_FLOOR,
    limits: dict | None = None,
) -> dict:
    sub = sig_df[assets].iloc[: signal_idx + 1]
    sig_date = sub.index[-1]

    metrics = {}
    for a in assets:
        s = sub[a].dropna()
        r63 = float(s.iloc[-1] / s.iloc[-1 - 63] - 1.0)
        r126 = float(s.iloc[-1] / s.iloc[-1 - 126] - 1.0)
        r252 = float(s.iloc[-1] / s.iloc[-1 - 252] - 1.0)
        mom = (r63 + r126 + r252) / 3.0
        rv60 = float(s.iloc[-(VOL_WINDOW + 1) :].pct_change().dropna().std(ddof=1) * np.sqrt(252.0))
        rv_eff = max(rv60, vol_floor)
        score = mom / rv_eff
        metrics[a] = {
            "r63": round(r63, 6),
            "r126": round(r126, 6),
            "r252": round(r252, 6),
            "mom": round(mom, 6),
            "rv60": round(rv60, 6),
            "score": round(score, 6),
        }

    ranked = sorted(assets, key=lambda x: metrics[x]["score"], reverse=True)
    top_sel = ranked[:top_k]
    pos_sel = [a for a in top_sel if metrics[a]["mom"] > 0.0]

    weights = {a: 0.0 for a in assets}
    if len(pos_sel) >= 2:
        inv_v = {a: 1.0 / max(metrics[a]["rv60"], vol_floor) for a in pos_sel}
        tot_iv = sum(inv_v.values())
        for a in pos_sel:
            weights[a] = inv_v[a] / tot_iv
    elif len(pos_sel) == 1:
        a = pos_sel[0]
        weights[a] = 0.50

    risk = None
    if limits is not None:
        weights, risk = _apply_risk_limits(sub, weights, metrics[BOND_CODE]["mom"], **limits)

    weights = {a: round(weights[a], 6) for a in assets}
    cash_w = round(max(0.0, 1.0 - sum(weights.values())), 6)
    out = {
        "signal_date": str(sig_date.date()),
        "ranked": ranked,
        "top_selected": top_sel,
        "positive": pos_sel,
        "weights": weights,
        "cash_weight": cash_w,
        "metrics": metrics,
    }
    if risk is not None:
        out["risk"] = risk
    return out


def locate_tranche_indices(closed_cal: pd.DatetimeIndex, asof: pd.Timestamp, is_cn_open: bool) -> dict:
    cur_ym = asof.to_period("M")
    ym_series = closed_cal.to_period("M")
    in_cur_pos = np.where(ym_series == cur_ym)[0]
    completed_cur = len(in_cur_pos)
    today_td_num = (completed_cur + 1) if is_cn_open else completed_cur

    before_cur = np.where(ym_series < cur_ym)[0]
    if len(before_cur) == 0:
        raise RuntimeError("找不到上月末交易日以计算切片 A。")
    tr_a_idx = int(before_cur[-1])

    if completed_cur >= 10:
        tr_b_idx = int(in_cur_pos[9])
        tr_b_label = f"{cur_ym} 第10交易日收盘 (本月切片B)"
    else:
        prev_ym = ym_series[tr_a_idx]
        in_prev_pos = np.where(ym_series == prev_ym)[0]
        tr_b_idx = int(in_prev_pos[min(9, len(in_prev_pos) - 1)])
        tr_b_label = f"{prev_ym} 第10交易日收盘 (上月切片B)"

    is_a_day = is_cn_open and (today_td_num == 1)
    is_b_day = is_cn_open and (today_td_num == 11)
    return {
        "cur_month": str(cur_ym),
        "completed_cur_month": int(completed_cur),
        "today_td_num": int(today_td_num),
        "is_tranche_a_day": is_a_day,
        "is_tranche_b_day": is_b_day,
        "is_rebal_day": is_a_day or is_b_day,
        "tr_a_idx": tr_a_idx,
        "tr_b_idx": tr_b_idx,
        "tr_b_label": tr_b_label,
    }


def build_payload(
    asof_date: date,
    offline_raw_dir: Path | None,
    after_close: bool | None = None,
) -> dict:
    """
    构建公开信号 JSON，原生支持「前一个交易日收盘净值齐备后（通常 19:30–22:00 CST）直接挂单」模式：
    - 交易日 15:00 前：当前生效交易日 exec_trade_date = asof_date（当日 14:30 前仍可挂单）；
    - 交易日 15:00 后（after_close=True）：支付宝当日 15:00 已截单，当前下单均按下一交易日 exec_trade_date 成交：
      * 若 4 只基金均已公布 asof_date 确认净值 -> 立即切换至 exec_trade_date 信号（preorder_mode=True），
        若明日为第 1/11 交易日则今晚直接亮绿灯可挂单；
      * 若 4 只基金尚未全部公布 asof_date 确认净值 -> 标记 waiting_nav=True，严禁拿前日旧净值误挂单；
    - 周末/节假日：自动预展下一交易日 exec_trade_date 的预约挂单状态。
    """
    now_cst = datetime.now(CST)
    if after_close is None:
        after_close = (asof_date == now_cst.date()) and (now_cst.hour >= 15)

    all_codes = ["004744", "020603", "008702", "009803"]
    wd_cn = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

    tr_map: dict[str, pd.Series] = {}
    unit_map: dict[str, pd.Series] = {}
    warnings: list[str] = []

    for code in all_codes:
        raw_df = _fetch_open_fund_df(code, offline_raw_dir)
        tr_s, unit_s, ws = _reconstruct_tr_series(code, raw_df)
        tr_map[code] = tr_s
        unit_map[code] = unit_s
        warnings.extend(ws)

    # Determine Alipay effective execution trading day & expected prior-close NAV date
    is_today_open = is_cn_trading_day(asof_date)
    if is_today_open and after_close:
        exec_trade_date = next_cn_trading_day(asof_date)
        expected_close_date = asof_date
        preorder_mode = True
    elif is_today_open:
        exec_trade_date = asof_date
        expected_close_date = prev_cn_trading_day(asof_date)
        preorder_mode = False
    else:
        exec_trade_date = next_cn_trading_day(asof_date)
        expected_close_date = prev_cn_trading_day(exec_trade_date)
        preorder_mode = True

    expected_ts = pd.Timestamp(expected_close_date).normalize()
    pending_codes = [c for c in all_codes if unit_map[c].index.max() < expected_ts]
    nav_ready_count = len(all_codes) - len(pending_codes)
    waiting_nav = len(pending_codes) > 0

    exec_ts = pd.Timestamp(exec_trade_date).normalize()

    # Use intersection of all 4 core funds as authoritative A-share closed trading calendar
    common_cal = tr_map[all_codes[0]].index
    for c in all_codes[1:]:
        common_cal = common_cal.intersection(tr_map[c].index)
    closed_cal = common_cal[common_cal < exec_ts].sort_values()
    if len(closed_cal) < 260:
        raise RuntimeError(f"有效共同 A 股交易日不足 260 天（当前 {len(closed_cal)} 天）。")

    last_closed = closed_cal[-1]
    if (exec_ts - last_closed).days > 12:
        warnings.append(f"数据陈旧警告：最近已收盘净值日期为 {last_closed.date()}，距今超过 12 天（请核对是否为长假或接口延迟）。")

    sig_df = pd.DataFrame({c: tr_map[c].reindex(closed_cal).ffill() for c in all_codes}, index=closed_cal)

    # Latest confirmed unit NAV & 1-day TR return
    latest_prices: dict[str, dict] = {}
    for code in all_codes:
        u_sub = unit_map[code][unit_map[code].index <= last_closed].dropna()
        t_sub = tr_map[code][tr_map[code].index <= last_closed].dropna()
        p_now = float(u_sub.iloc[-1])
        chg = float(t_sub.iloc[-1] / t_sub.iloc[-2] - 1.0) if len(t_sub) >= 2 else 0.0
        latest_prices[code] = {
            "nav": round(p_now, 4),
            "date": str(u_sub.index[-1].date()),
            "chg_1d": round(chg, 6),
        }

    next_info = compute_next_rebal_info(exec_trade_date)
    cal_is_rebal, cal_rebal_label = is_calendar_rebal_day(exec_trade_date)
    cal_info = locate_tranche_indices(closed_cal, exec_ts, True)

    # Safety lock: if waiting for expected_close_date NAVs before a rebalance day, do NOT unlock order execution yet
    effective_rebal_ready = (not waiting_nav) and cal_is_rebal
    is_tranche_a_ready = effective_rebal_ready and ("切片 A" in cal_rebal_label)
    is_tranche_b_ready = effective_rebal_ready and ("切片 B" in cal_rebal_label)

    presets_spec = {
        "CN_A": {
            "label": "方案 CN-A · 全天候4选2（主推）",
            "assets": ["004744", "020603", "008702", "009803"],
            "top_k": 2,
        },
        "CN_V12": {
            "label": "方案 CN-V12 · 控波动版（4选2 + 波动率上限12%）",
            "assets": ["004744", "020603", "008702", "009803"],
            "top_k": 2,
            "vol_floor": V12_VOL_FLOOR,
            "limits": V12_LIMITS,
        },
        "CN_STEADY": {
            "label": "方案 CN-Steady · 全天候4选3（低波稳健）",
            "assets": ["004744", "020603", "008702", "009803"],
            "top_k": 3,
        },
        "CN_B": {
            "label": "方案 CN-B · 极简3件套无债（高进攻）",
            "assets": ["004744", "020603", "008702"],
            "top_k": 2,
        },
    }

    presets_out = {}
    for key, sp in presets_spec.items():
        assets = sp["assets"]
        top_k = sp["top_k"]
        risk_kw = {"vol_floor": sp.get("vol_floor", VOL_FLOOR), "limits": sp.get("limits")}
        tr_a = compute_single_tranche(sig_df, cal_info["tr_a_idx"], assets, top_k, **risk_kw)
        tr_b = compute_single_tranche(sig_df, cal_info["tr_b_idx"], assets, top_k, **risk_kw)
        target_w = {a: round(0.5 * tr_a["weights"][a] + 0.5 * tr_b["weights"][a], 6) for a in assets}
        target_cash = round(max(0.0, 1.0 - sum(target_w.values())), 6)
        presets_out[key] = {
            "label": sp["label"],
            "top_k": top_k,
            "assets": assets,
            "is_rebal_today": effective_rebal_ready,
            "next_rebal": next_info,
            "target_weights": target_w,
            "target_cash": target_cash,
            "tranche_a": tr_a,
            "tranche_b": tr_b,
        }

    # Build CN_M (Balanced Hybrid: 50% CN_A + 50% CN_STEADY, single-account unified weights)
    m_assets = ["004744", "020603", "008702", "009803"]
    def _merge_cn_tranche(tr1: dict, tr2: dict) -> dict:
        m_w = {a: round(0.5 * tr1["weights"].get(a, 0.0) + 0.5 * tr2["weights"].get(a, 0.0), 6) for a in m_assets}
        m_cash = round(max(0.0, 1.0 - sum(m_w.values())), 6)
        return {
            "signal_date": tr1["signal_date"],
            "ranked": tr1["ranked"],
            "top_selected": list(dict.fromkeys(tr1["top_selected"] + tr2["top_selected"])),
            "positive": [a for a in tr1["ranked"] if m_w[a] > 1e-6],
            "weights": m_w,
            "cash_weight": m_cash,
            "metrics": tr1["metrics"],
        }

    pa, ps = presets_out["CN_A"], presets_out["CN_STEADY"]
    tr_a_m = _merge_cn_tranche(pa["tranche_a"], ps["tranche_a"])
    tr_b_m = _merge_cn_tranche(pa["tranche_b"], ps["tranche_b"])
    m_tw = {a: round(0.5 * tr_a_m["weights"][a] + 0.5 * tr_b_m["weights"][a], 6) for a in m_assets}
    m_tcash = round(max(0.0, 1.0 - sum(m_tw.values())), 6)
    presets_out["CN_M"] = {
        "label": "方案 CN-M · 折中均衡（50%A+50%Steady · 兼顾牛熊）",
        "top_k": 2,
        "assets": m_assets,
        "is_rebal_today": effective_rebal_ready,
        "next_rebal": next_info,
        "target_weights": m_tw,
        "target_cash": m_tcash,
        "tranche_a": tr_a_m,
        "tranche_b": tr_b_m,
    }

    yuebao_apy = _fetch_yuebao_yield(offline_raw_dir)
    return {
        "schema_version": 2,
        "generated_at_cst": now_cst.strftime("%Y-%m-%d %H:%M CST"),
        "asof_date": asof_date.isoformat(),
        "exec_trade_date": exec_trade_date.isoformat(),
        "exec_trade_weekday": wd_cn[exec_trade_date.weekday()],
        "expected_close_date": expected_close_date.isoformat(),
        "preorder_mode": preorder_mode,
        "waiting_nav": waiting_nav,
        "nav_ready_count": nav_ready_count,
        "pending_nav_codes": pending_codes,
        "data_source": "offline_cache" if offline_raw_dir else "eastmoney_live",
        "last_cn_close_date": str(last_closed.date()),
        "yuebao_apy": yuebao_apy,
        "calendar": {
            "cur_month": cal_info["cur_month"],
            "today_td_num": cal_info["today_td_num"],
            "is_cn_open_today": is_today_open,
            "today_weekday": wd_cn[asof_date.weekday()],
            "is_exec_rebal_day": cal_is_rebal,
            "exec_rebal_label": cal_rebal_label,
            "is_tranche_a_day": is_tranche_a_ready,
            "is_tranche_b_day": is_tranche_b_ready,
            "tranche_b_label": cal_info["tr_b_label"],
        },
        "warnings": warnings,
        "asset_meta": ASSET_META,
        "latest_prices": latest_prices,
        "presets": presets_out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="导出方案 CN-A 实盘公开信号 JSON（供 GitHub Pages PWA 使用）")
    parser.add_argument("--asof", type=str, default=None, help="指定北京时间日期 YYYY-MM-DD（默认今日 CST）")
    parser.add_argument("--after-close", action="store_true", help="强制按收盘后晚间预约挂单模式计算（默认当日 15:00 CST 后自动开启）")
    parser.add_argument("--before-close", action="store_true", help="强制按盘前/14:30前模式计算")
    parser.add_argument("--offline", action="store_true", help="离线调试：读取本地 data/raw 目录")
    parser.add_argument("--offline-dir", type=str, default=None, help="自定义离线缓存目录")
    parser.add_argument("--out", type=str, default=str(DEFAULT_OUT), help="输出 JSON 路径")
    args = parser.parse_args()

    asof_date = date.fromisoformat(args.asof) if args.asof else datetime.now(CST).date()
    offline_dir = Path(args.offline_dir) if args.offline_dir else (DEFAULT_RAW_DIR if args.offline else None)
    after_close_flag: bool | None = None
    if args.after_close:
        after_close_flag = True
    elif args.before_close:
        after_close_flag = False

    payload = build_payload(asof_date, offline_dir, after_close=after_close_flag)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    p_a = payload["presets"]["CN_A"]
    w_str = ", ".join(f"{k}={v*100:.1f}%" for k, v in p_a["target_weights"].items())
    print(
        f"[OK] Exported {out_path} | asof={payload['asof_date']} -> exec={payload['exec_trade_date']} "
        f"| last_close={payload['last_cn_close_date']} | preorder={payload['preorder_mode']} | waiting_nav={payload['waiting_nav']}"
    )
    print(f"     CN_A target: {w_str}, Cash={p_a['target_cash']*100:.1f}% | rebal_ready={p_a['is_rebal_today']} | warnings={len(payload['warnings'])}")


if __name__ == "__main__":
    main()

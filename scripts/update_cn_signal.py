#!/usr/bin/env python3
"""
Standalone daily signal exporter for Scheme CN-A / CN-Steady PWA (GitHub Actions & Local).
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


def list_month_cn_days(year: int, month: int) -> list[date]:
    d = date(year, month, 1)
    out = []
    while d.month == month:
        if is_cn_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def compute_next_rebal_info(asof_date: date) -> dict:
    """Compute exact upcoming A-share rebalance dates (Day 1 & Day 11 of each month)."""
    is_open = is_cn_trading_day(asof_date)
    cur_days = list_month_cn_days(asof_date.year, asof_date.month)
    ny, nm = (asof_date.year + 1, 1) if asof_date.month == 12 else (asof_date.year, asof_date.month + 1)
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
        if dt > asof_date:
            next_dt, next_lbl = dt, lbl
            break

    td_until = 0
    if next_dt:
        cur = asof_date + timedelta(days=1)
        while cur <= next_dt:
            if is_cn_trading_day(cur):
                td_until += 1
            cur += timedelta(days=1)

    wd_cn = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return {
        "is_cn_open_today": is_open,
        "today_weekday": wd_cn[asof_date.weekday()],
        "next_rebal_date": next_dt.isoformat() if next_dt else "",
        "next_rebal_weekday": wd_cn[next_dt.weekday()] if next_dt else "",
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


def compute_single_tranche(sig_df: pd.DataFrame, signal_idx: int, assets: list[str], top_k: int) -> dict:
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
        rv_eff = max(rv60, VOL_FLOOR)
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
        inv_v = {a: 1.0 / max(metrics[a]["rv60"], VOL_FLOOR) for a in pos_sel}
        tot_iv = sum(inv_v.values())
        for a in pos_sel:
            weights[a] = inv_v[a] / tot_iv
    elif len(pos_sel) == 1:
        a = pos_sel[0]
        weights[a] = 0.50

    weights = {a: round(weights[a], 6) for a in assets}
    cash_w = round(max(0.0, 1.0 - sum(weights.values())), 6)
    return {
        "signal_date": str(sig_date.date()),
        "ranked": ranked,
        "top_selected": top_sel,
        "positive": pos_sel,
        "weights": weights,
        "cash_weight": cash_w,
        "metrics": metrics,
    }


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


def build_payload(asof_date: date, offline_raw_dir: Path | None) -> dict:
    asof = pd.Timestamp(asof_date).normalize()
    all_codes = ["004744", "020603", "008702", "009803"]

    tr_map: dict[str, pd.Series] = {}
    unit_map: dict[str, pd.Series] = {}
    warnings: list[str] = []

    for code in all_codes:
        raw_df = _fetch_open_fund_df(code, offline_raw_dir)
        tr_s, unit_s, ws = _reconstruct_tr_series(code, raw_df)
        tr_map[code] = tr_s
        unit_map[code] = unit_s
        warnings.extend(ws)

    # Use intersection of all 4 core funds as authoritative A-share closed trading calendar
    common_cal = tr_map[all_codes[0]].index
    for c in all_codes[1:]:
        common_cal = common_cal.intersection(tr_map[c].index)
    common_cal = common_cal[common_cal <= asof].sort_values()
    closed_cal = common_cal[common_cal < asof]
    if len(closed_cal) < 260:
        raise RuntimeError(f"有效共同 A 股交易日不足 260 天（当前 {len(closed_cal)} 天）。")

    last_closed = closed_cal[-1]
    if (asof - last_closed).days > 10:
        warnings.append(f"数据陈旧警告：最近已收盘净值日期为 {last_closed.date()}，距今超过 10 天（请核对是否为长假或接口延迟）。")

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

    next_info = compute_next_rebal_info(asof_date)
    cal_info = locate_tranche_indices(closed_cal, asof, next_info["is_cn_open_today"])

    presets_spec = {
        "CN_A": {
            "label": "方案 CN-A · 全天候4选2（主推）",
            "assets": ["004744", "020603", "008702", "009803"],
            "top_k": 2,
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
        tr_a = compute_single_tranche(sig_df, cal_info["tr_a_idx"], assets, top_k)
        tr_b = compute_single_tranche(sig_df, cal_info["tr_b_idx"], assets, top_k)
        target_w = {a: round(0.5 * tr_a["weights"][a] + 0.5 * tr_b["weights"][a], 6) for a in assets}
        target_cash = round(max(0.0, 1.0 - sum(target_w.values())), 6)
        presets_out[key] = {
            "label": sp["label"],
            "top_k": top_k,
            "assets": assets,
            "is_rebal_today": cal_info["is_rebal_day"],
            "next_rebal": next_info,
            "target_weights": target_w,
            "target_cash": target_cash,
            "tranche_a": tr_a,
            "tranche_b": tr_b,
        }

    now_cst = datetime.now(CST)
    yuebao_apy = _fetch_yuebao_yield(offline_raw_dir)
    return {
        "schema_version": 1,
        "generated_at_cst": now_cst.strftime("%Y-%m-%d %H:%M CST"),
        "asof_date": asof_date.isoformat(),
        "data_source": "offline_cache" if offline_raw_dir else "eastmoney_live",
        "last_cn_close_date": str(last_closed.date()),
        "yuebao_apy": yuebao_apy,
        "calendar": {
            "cur_month": cal_info["cur_month"],
            "today_td_num": cal_info["today_td_num"],
            "is_cn_open_today": next_info["is_cn_open_today"],
            "today_weekday": next_info["today_weekday"],
            "is_tranche_a_day": cal_info["is_tranche_a_day"],
            "is_tranche_b_day": cal_info["is_tranche_b_day"],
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
    parser.add_argument("--offline", action="store_true", help="离线调试：读取本地 data/raw 目录")
    parser.add_argument("--offline-dir", type=str, default=None, help="自定义离线缓存目录")
    parser.add_argument("--out", type=str, default=str(DEFAULT_OUT), help="输出 JSON 路径")
    args = parser.parse_args()

    asof_date = date.fromisoformat(args.asof) if args.asof else datetime.now(CST).date()
    offline_dir = Path(args.offline_dir) if args.offline_dir else (DEFAULT_RAW_DIR if args.offline else None)

    payload = build_payload(asof_date, offline_dir)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    p_a = payload["presets"]["CN_A"]
    w_str = ", ".join(f"{k}={v*100:.1f}%" for k, v in p_a["target_weights"].items())
    print(f"[OK] Exported {out_path} | asof={payload['asof_date']} | last_close={payload['last_cn_close_date']} | src={payload['data_source']}")
    print(f"     CN_A target: {w_str}, Cash={p_a['target_cash']*100:.1f}% | rebal_today={p_a['is_rebal_today']} | warnings={len(payload['warnings'])}")


if __name__ == "__main__":
    main()

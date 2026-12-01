"""
阶段 1：免费开源数据拉取、复权还原、拼接与追踪误差校准

数据源（均免费开源、无需付费 Token）：
1. 东方财富天天基金开放式基金净值接口 (ak.fund_open_fund_info_em)：场外 ETF 联接 C/A 类、债券基金、货币基金真实复权净值。
2. 中证指数官网历史接口 (ak.index_hist_csindex)：沪深300/红利低波/中证500/中证1000全收益指数及科创50指数。
3. Yahoo Finance (yfinance)：仅用于补全 2012-01 ~ 2013-08 国内黄金 ETF 成立前的国际金价 × 人民币汇率序列。

输出：
- data/raw/*.csv : 原始拉取缓存
- data/processed/cn_assets_nav.csv : 统一对齐 A 股交易日历的复权净值总表 (2012-01-04 ~ 最新)
- data/processed/calibration_report.json : 重叠期年化追踪误差审计报告
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Dict, Optional

import akshare as ak
import numpy as np
import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
PROC_DIR = ROOT / "data" / "processed"


def fetch_open_fund_tr(code: str, use_cache: bool = True, skip_first_days: int = 0) -> pd.Series:
    """
    拉取场外基金「单位净值走势」与「累计净值走势」，精确还原分红再投资复权净值：
    - 非分红/折算日：直接用 unit_nav[t] / unit_nav[t-1] - 1（彻底免疫建仓期天天基金将非连续日 daily_pct 置 0 的坑）；
    - 分红/折算日（累计净值增量与单位净值增量偏离 > 1e-4）：优先用 (unit_nav[t] + div_t) / unit_nav[t-1] - 1
      （若为份额折算导致 unit_nav 剧变且 daily_pct 非 0，则用官方 daily_pct / 100）。
    """
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = RAW_DIR / f"fund_{code}_v2.csv"
    if use_cache and cache_path.exists():
        df = pd.read_csv(cache_path, parse_dates=["date"])
    else:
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
        df = df.sort_values("date").drop_duplicates("date")
        df.to_csv(cache_path, index=False)
        time.sleep(0.15)

    df = df.sort_values("date").drop_duplicates("date").set_index("date")
    if skip_first_days > 0 and len(df) > skip_first_days:
        df = df.iloc[skip_first_days:]

    u = df["unit_nav"].values
    acc = df["accum_nav"].ffill().values
    dp = (df["daily_pct"] / 100.0).values
    rets = np.zeros(len(df), dtype=float)

    for i in range(1, len(df)):
        if u[i - 1] <= 0 or not np.isfinite(u[i - 1]) or not np.isfinite(u[i]):
            continue
        du = u[i] - u[i - 1]
        da = acc[i] - acc[i - 1] if (np.isfinite(acc[i]) and np.isfinite(acc[i - 1])) else du
        div_est = da - du
        # 判断是否为份额折算（如 1:2 拆分导致单日单位净值腰斩）
        raw_ratio = u[i] / u[i - 1]
        if (raw_ratio < 0.70 or raw_ratio > 1.45) and np.isfinite(dp[i]) and abs(dp[i]) < 0.25:
            rets[i] = dp[i]
        elif abs(div_est) > 1e-4:
            # 普通分红日：按除权分红再投资公式精确还原
            if np.isfinite(dp[i]) and abs(dp[i]) > 1e-7 and abs(dp[i] - ((u[i] + div_est) / u[i - 1] - 1.0)) < 0.01:
                rets[i] = dp[i]
            else:
                rets[i] = (u[i] + div_est) / u[i - 1] - 1.0
        else:
            rets[i] = raw_ratio - 1.0

    tr = pd.Series(np.cumprod(1.0 + rets), index=df.index, name=code)
    return tr


def fetch_money_fund_tr(code: str, use_cache: bool = True) -> pd.Series:
    """拉取货币基金每日每万份收益，按自然日精确复利还原为累计净值曲线。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = RAW_DIR / f"money_{code}.csv"
    if use_cache and cache_path.exists():
        df = pd.read_csv(cache_path, parse_dates=["date"])
    else:
        raw = ak.fund_open_fund_info_em(symbol=code, indicator="每万份收益")
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(raw["净值日期"]),
                "per_10k": pd.to_numeric(raw["每万份收益"], errors="coerce"),
            }
        ).dropna(subset=["date", "per_10k"])
        df = df.sort_values("date").drop_duplicates("date")
        df.to_csv(cache_path, index=False)
        time.sleep(0.2)

    df = df.sort_values("date").drop_duplicates("date").set_index("date")
    # 剔除极端异常值（极少情况下节假日合并派息可能达5-10元/万份，保留合理范围）
    r = (df["per_10k"] / 10000.0).clip(lower=0.0, upper=0.01)
    tr = (1.0 + r).cumprod()
    tr.name = code
    return tr


def fetch_csindex(symbol: str, start_date: str = "20111201", end_date: str = "20261231", use_cache: bool = True) -> pd.Series:
    """拉取中证指数官网日收盘点位。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = RAW_DIR / f"csi_{symbol}.csv"
    if use_cache and cache_path.exists():
        df = pd.read_csv(cache_path, parse_dates=["date"])
    else:
        raw = ak.index_hist_csindex(symbol=symbol, start_date=start_date, end_date=end_date)
        df = pd.DataFrame(
            {
                "date": pd.to_datetime(raw["日期"]),
                "close": pd.to_numeric(raw["收盘"], errors="coerce"),
            }
        ).dropna(subset=["date", "close"])
        df = df.sort_values("date").drop_duplicates("date")
        df.to_csv(cache_path, index=False)
        time.sleep(0.2)

    s = df.sort_values("date").drop_duplicates("date").set_index("date")["close"]
    s.name = symbol
    return s


def fetch_yf_gold_cny(start: str = "2011-11-01", end: str = "2014-01-01", use_cache: bool = True) -> pd.Series:
    """拉取 2012-2013 国内黄金 ETF 上市前的国际金价 × 人民币汇率，用于回推预热。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = RAW_DIR / "yf_gold_cny.csv"
    if use_cache and cache_path.exists():
        df = pd.read_csv(cache_path, parse_dates=["date"]).set_index("date")
        return df["gold_cny"]

    raw = yf.download(["GC=F", "CNY=X"], start=start, end=end, progress=False, auto_adjust=True)["Close"]
    raw = raw.ffill().dropna()
    gold_cny = (raw["GC=F"] * raw["CNY=X"]).rename("gold_cny")
    gold_cny.index.name = "date"
    gold_cny.to_frame().to_csv(cache_path)
    return gold_cny


def adjust_series_fee(s: pd.Series, annual_fee_drag: float, equity_beta: float = 1.0, cash_series: Optional[pd.Series] = None) -> pd.Series:
    """
    对回推代理序列施加年化费率扣除与联接基金 95% 仓位校准：
    r_adj = equity_beta * r_idx + (1 - equity_beta) * r_cash - annual_fee_drag / 252
    """
    r = s.pct_change().fillna(0.0)
    if equity_beta < 1.0 and cash_series is not None:
        r_cash = cash_series.reindex(s.index).ffill().bfill().pct_change().fillna(0.0)
        r = equity_beta * r + (1.0 - equity_beta) * r_cash
    r = r - annual_fee_drag / 252.0
    r.iloc[0] = 0.0
    return (1.0 + r).cumprod()


def splice_backward(primary: pd.Series, proxy: pd.Series) -> pd.Series:
    """
    将较早的 proxy 序列无缝向后拼接到 primary 起始日之前（严格按首日重叠点缩放，保持 primary 100% 原貌）。
    """
    primary = primary.dropna().sort_index()
    proxy = proxy.dropna().sort_index()
    if primary.empty:
        return proxy
    first_dt = primary.index[0]
    proxy_aligned = proxy.reindex(proxy.index.union(primary.index)).ffill()
    if first_dt not in proxy_aligned.index or pd.isna(proxy_aligned.loc[first_dt]):
        return primary
    scale = float(primary.iloc[0]) / float(proxy_aligned.loc[first_dt])
    earlier = proxy[proxy.index < first_dt] * scale
    combined = pd.concat([earlier, primary]).sort_index()
    combined = combined[~combined.index.duplicated(keep="last")]
    return combined


def overlap_tracking_audit(real_s: pd.Series, proxy_s: pd.Series, label: str) -> Dict:
    """计算真实基金与校准代理序列在重叠期的年化收益率差（追踪误差审计）。"""
    common = real_s.dropna().index.intersection(proxy_s.dropna().index)
    if len(common) < 60:
        return {"label": label, "overlap_days": len(common), "note": "insufficient overlap"}
    r1 = real_s.loc[common]
    r2 = proxy_s.loc[common]
    years = (common[-1] - common[0]).days / 365.25
    cagr_real = (r1.iloc[-1] / r1.iloc[0]) ** (1.0 / years) - 1.0
    cagr_proxy = (r2.iloc[-1] / r2.iloc[0]) ** (1.0 / years) - 1.0
    corr = float(r1.pct_change().dropna().corr(r2.pct_change().dropna()))
    return {
        "label": label,
        "start": str(common[0].date()),
        "end": str(common[-1].date()),
        "overlap_days": int(len(common)),
        "cagr_real": round(float(cagr_real), 6),
        "cagr_proxy": round(float(cagr_proxy), 6),
        "annual_diff_pp": round(float((cagr_real - cagr_proxy) * 100.0), 3),
        "daily_corr": round(corr, 5),
    }


def build_all_datasets(use_cache: bool = True) -> pd.DataFrame:
    print("正在拉取免费开源数据（中证官网全收益指数 + 天天基金真实场外复权净值）...")

    # 1. A 股交易日历基准：使用沪深 300 全收益指数 H00300 (2012-01-04 ~ 最新)
    h00300 = fetch_csindex("H00300", start_date="20120101", end_date="20261231", use_cache=use_cache)
    h20269 = fetch_csindex("H20269", start_date="20120101", end_date="20261231", use_cache=use_cache)
    h00905 = fetch_csindex("H00905", start_date="20120101", end_date="20261231", use_cache=use_cache)
    h00852 = fetch_csindex("H00852", start_date="20120101", end_date="20261231", use_cache=use_cache)
    idx_000688 = fetch_csindex("000688", start_date="20191231", end_date="20261231", use_cache=use_cache)

    trading_days = h00300.index[h00300.index >= pd.Timestamp("2012-01-01")].sort_values()

    # 2. 货币基金 / 余额宝真实日收益
    m_yeb = fetch_money_fund_tr("000198", use_cache=use_cache)  # 天弘余额宝 2013-05-30起
    m_efund = fetch_money_fund_tr("110006", use_cache=use_cache)  # 易方达货币A 2005年起
    cash_full = splice_backward(m_yeb, m_efund)
    cash_td = cash_full.reindex(trading_days).ffill().bfill()
    cash_td = cash_td / cash_td.iloc[0]

    # 3. 场外 ETF 联接 C / A 与债券真实复权净值
    f_007339 = fetch_open_fund_tr("007339", use_cache=use_cache)  # 易方达沪深300联接C (7天0赎回)
    f_110020 = fetch_open_fund_tr("110020", use_cache=use_cache)  # 易方达沪深300联接A (2009起)
    f_004744 = fetch_open_fund_tr("004744", use_cache=use_cache)  # 易方达创业板联接C (7天0赎回)
    f_110026 = fetch_open_fund_tr("110026", use_cache=use_cache)  # 易方达创业板联接A (2011起)
    f_011609 = fetch_open_fund_tr("011609", use_cache=use_cache, skip_first_days=10)  # 易方达科创50联接C (7天0赎回)
    f_588000 = fetch_open_fund_tr("588000", use_cache=use_cache, skip_first_days=5)   # 华夏科创50ETF (2020-09起)
    f_020603 = fetch_open_fund_tr("020603", use_cache=use_cache, skip_first_days=10)  # 易方达红利低波联接C (7天0赎回)
    f_007467 = fetch_open_fund_tr("007467", use_cache=use_cache, skip_first_days=10)  # 华泰柏瑞红利低波联接C (2019-07起)
    f_007029 = fetch_open_fund_tr("007029", use_cache=use_cache, skip_first_days=10)  # 易方达中证500联接C (2019-03起)
    f_510500 = fetch_open_fund_tr("510500", use_cache=use_cache, skip_first_days=5)   # 南方中证500ETF (2013-02起)
    f_016631 = fetch_open_fund_tr("016631", use_cache=use_cache, skip_first_days=10)  # 易方达中证1000联接C (2023-01起)
    f_512100 = fetch_open_fund_tr("512100", use_cache=use_cache, skip_first_days=5)   # 南方中证1000ETF (2016-09起)
    f_008702 = fetch_open_fund_tr("008702", use_cache=use_cache, skip_first_days=10)  # 华夏黄金联接C (7天0赎回, 2020-08起)
    f_000217 = fetch_open_fund_tr("000217", use_cache=use_cache, skip_first_days=5)   # 华安黄金联接C (2013-08起)
    yf_gold = fetch_yf_gold_cny(use_cache=use_cache)
    f_006663 = fetch_open_fund_tr("006663", use_cache=use_cache, skip_first_days=10)  # 易方达安悦超短债C (7天0赎回, 2018-12起)
    f_070009 = fetch_open_fund_tr("070009", use_cache=use_cache)  # 嘉实超短债C (2006起, 7天0赎回)
    f_009803 = fetch_open_fund_tr("009803", use_cache=use_cache, skip_first_days=10)  # 易方达7-10年国开债C (7天0赎回, 0.30%总费, 2020-07起)
    f_003377 = fetch_open_fund_tr("003377", use_cache=use_cache)  # 广发中债7-10年国开债C (2016-09起)
    f_511010 = fetch_open_fund_tr("511010", use_cache=use_cache)  # 国泰5年期国债ETF (2013-03起)
    f_110037 = fetch_open_fund_tr("110037", use_cache=use_cache)  # 易方达纯债A (2012-05起)

    # 4. 校准拼接（全部按真实 C 类运作费率与 95% 联接仓位校准回推）
    audits = []

    # CSI300: 007339 <- 110020 (-0.20% C类销售费)
    p_110020_c = adjust_series_fee(f_110020, annual_fee_drag=0.0020)
    audits.append(overlap_tracking_audit(f_007339, p_110020_c, "CSI300: 007339(C) vs 110020(A-0.20%)"))
    csi300 = splice_backward(f_007339, p_110020_c)

    # CHINEXT: 004744 <- 110026 (-0.25% C类销售费)
    p_110026_c = adjust_series_fee(f_110026, annual_fee_drag=0.0025)
    audits.append(overlap_tracking_audit(f_004744, p_110026_c, "CHINEXT: 004744(C) vs 110026(A-0.25%)"))
    chinext = splice_backward(f_004744, p_110026_c)

    # STAR50: 011609 <- 000688 (中证官网科创50指数, 95%仓位 -0.30%总费)
    p_000688_c = adjust_series_fee(idx_000688, annual_fee_drag=0.0030, equity_beta=0.95, cash_series=cash_full)
    audits.append(overlap_tracking_audit(f_011609, p_000688_c, "STAR50: 011609(C) vs 000688(95%-0.30%)"))
    star50 = splice_backward(f_011609, p_000688_c)

    # DIV_LOWVOL: 020603 <- 007467 <- H20269 (95%仓位 -0.45%总费)
    p_h20269_c = adjust_series_fee(h20269, annual_fee_drag=0.0045, equity_beta=0.95, cash_series=cash_full)
    audits.append(overlap_tracking_audit(f_020603, f_007467, "DIV_LOWVOL: 020603(易方达C) vs 007467(华泰柏瑞C)"))
    audits.append(overlap_tracking_audit(f_007467, p_h20269_c, "DIV_LOWVOL: 007467(C) vs H20269(95%-0.45%)"))
    div_lowvol = splice_backward(splice_backward(f_020603, f_007467), p_h20269_c)

    # CSI500: 007029 <- H00905 (中证官网500全收益, 95% -0.45%)
    p_h00905_c = adjust_series_fee(h00905, annual_fee_drag=0.0045, equity_beta=0.95, cash_series=cash_full)
    audits.append(overlap_tracking_audit(f_007029, p_h00905_c, "CSI500: 007029(C) vs H00905(95%-0.45%)"))
    csi500 = splice_backward(f_007029, p_h00905_c)

    # CSI1000: 016631 <- H00852 (中证官网1000全收益, 95% -0.45%)
    p_h00852_c = adjust_series_fee(h00852, annual_fee_drag=0.0045, equity_beta=0.95, cash_series=cash_full)
    audits.append(overlap_tracking_audit(f_016631, p_h00852_c, "CSI1000: 016631(C) vs H00852(95%-0.45%)"))
    csi1000 = splice_backward(f_016631, p_h00852_c)

    # GOLD: 008702 (7天0赎回) <- 000217 (2013-08起真实黄金C) <- yf GC=F*CNY=X (95% -0.85%)
    p_yfgold_c = adjust_series_fee(yf_gold, annual_fee_drag=0.0085, equity_beta=0.95, cash_series=cash_full)
    audits.append(overlap_tracking_audit(f_008702, f_000217, "GOLD: 008702(华夏C) vs 000217(华安C)"))
    gold = splice_backward(splice_backward(f_008702, f_000217), p_yfgold_c)

    # SHORT_BOND: 006663 (易方达安悦超短债C, 7天0赎回) <- 070009 (嘉实超短债C)
    audits.append(overlap_tracking_audit(f_006663, f_070009, "SHORT_BOND: 006663(易方达C) vs 070009(嘉实C)"))
    short_bond = splice_backward(f_006663, f_070009)

    # LONG_BOND: 009803 (易方达7-10年国开债C, 7天0赎回, 0.30%总费) <- 003377 (广发7-10年国开C) <- 511010 <- 110037 <- 070009
    audits.append(overlap_tracking_audit(f_009803, f_003377, "LONG_BOND: 009803(易方达C) vs 003377(广发C)"))
    p_511010_c = adjust_series_fee(f_511010, annual_fee_drag=0.0015)
    long_bond = splice_backward(
        splice_backward(splice_backward(splice_backward(f_009803, f_003377), p_511010_c), f_110037),
        f_070009,
    )

    # 5. 统一对齐到 A 股交易日历 (仅前向填充非交易日/极少数缺失，STAR50 在 2019-12-31 之前保持 NaN 严禁伪造历史)
    panel = pd.DataFrame(index=trading_days)
    series_map = {
        "CSI300": csi300,
        "CHINEXT": chinext,
        "STAR50": star50,
        "DIV_LOWVOL": div_lowvol,
        "CSI500": csi500,
        "CSI1000": csi1000,
        "GOLD": gold,
        "SHORT_BOND": short_bond,
        "LONG_BOND": long_bond,
        "CASH": cash_td,
        "CSI300_IDX_TR": h00300,
    }
    for col, ser in series_map.items():
        aligned = ser.reindex(trading_days.union(ser.index)).sort_index().ffill().reindex(trading_days)
        if col == "STAR50":
            aligned.loc[aligned.index < pd.Timestamp("2019-12-31")] = np.nan
        first_valid = aligned.first_valid_index()
        if first_valid is not None:
            aligned = aligned / aligned.loc[first_valid]
        panel[col] = aligned

    PROC_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = PROC_DIR / "cn_assets_nav.csv"
    panel.index.name = "date"
    panel.to_csv(out_csv)

    audit_path = PROC_DIR / "calibration_report.json"
    with open(audit_path, "w", encoding="utf-8") as f:
        json.dump(audits, f, ensure_ascii=False, indent=2)

    print(f"\n数据对齐完成：{out_csv} (shape={panel.shape}, {panel.index[0].date()} -> {panel.index[-1].date()})")
    print("\n=== 重叠期追踪误差审计报告 ===")
    for item in audits:
        if "cagr_real" in item:
            print(
                f"  {item['label']:<48} | {item['start']}~{item['end']} ({item['overlap_days']}d) "
                f"| Real={item['cagr_real']*100:+.2f}% Proxy={item['cagr_proxy']*100:+.2f}% "
                f"| Diff={item['annual_diff_pp']:+.2f}pp | Corr={item['daily_corr']:.4f}"
            )
    return panel


if __name__ == "__main__":
    build_all_datasets(use_cache=True)

#!/usr/bin/env python3
"""
方案 CN-A（蚂蚁财富 20 万 RMB）· 双切片多资产双动量实盘信号与下单清单 CLI

核心特性：
1. 严格因果性 (shift(1))：调仓日 14:30 前运行，仅使用已公布的最新收盘复权净值，绝不用盘中估算价。
2. 蚂蚁财富专属适配：
   - 全部核心标的均为 0 申购费、满 7 自然日 0 赎回费的 C 类份额；
   - 自动配对【易方达同公司 0 天在途基金转换】（创业板 004744 / 红利低波 020603 / 7-10年国开债 009803）；
   - 内置 FIFO 买入批次追踪与 7 自然日锁仓防呆，杜绝误触发 1.50% 惩罚性赎回费；
   - 支持 --deposit 追加本金顺买机制（优先只买低配、不误卖旧仓）。

常用示例：
  # 1) 首次 20 万元建仓试算
  uv run python src/signal_cn.py --cash 200000 --init

  # 2) 建仓确认份额后保存本地状态 (支持记录买入日期用于 FIFO 7天防呆)
  uv run python src/signal_cn.py --cash 0 --pos CHINEXT=30000 DIV_LOWVOL=50000 GOLD=0 LONG_BOND=80000 --buy-date 2026-12-01 --save-state

  # 3) 常规调仓日 (每月第 1 & 第 11 个 A 股交易日 14:30 前) 一键核对信号与操作清单
  uv run python src/signal_cn.py --load-state

  # 4) 不定期追加本金 (例如追加 3 万元，优先顺买低配)
  uv run python src/signal_cn.py --load-state --deposit 30000

  # 5) 离线使用本地缓存复核 / 非调仓日强制试算
  uv run python src/signal_cn.py --load-state --offline --force
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data_fetch import PROC_DIR, build_all_datasets, fetch_open_fund_tr
from src.engine import StrategyConfig, compute_slice_weights

STATE_PATH = ROOT / "data" / "state.json"


@dataclass(frozen=True)
class FundMeta:
    key: str
    code: str
    name: str
    company: str
    fee_annual: str
    free_days: int = 7


FUND_CATALOG: Dict[str, FundMeta] = {
    "CHINEXT": FundMeta("CHINEXT", "004744", "易方达创业板ETF联接C", "易方达", "0.45%", 7),
    "DIV_LOWVOL": FundMeta("DIV_LOWVOL", "020603", "易方达中证红利低波ETF联接C", "易方达", "0.45%", 7),
    "GOLD": FundMeta("GOLD", "008702", "华夏黄金ETF联接C", "华夏", "0.55%", 7),
    "LONG_BOND": FundMeta("LONG_BOND", "009803", "易方达中债7-10年国开债指数C", "易方达", "0.30%", 7),
    "CSI300": FundMeta("CSI300", "007339", "易方达沪深300ETF联接C", "易方达", "0.40%", 7),
    "CASH": FundMeta("CASH", "000198", "余额宝 / 货币基金", "支付宝活期", "0.00%", 0),
}

MODE_PRESETS: Dict[str, Tuple[str, List[str], int]] = {
    "M": ("方案 CN-M（均衡主推 · 50%A + 50%Steady 兼顾牛熊）", ["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"], 2),
    "A": ("方案 CN-A（进攻主推 · 全天候四件套 Top2）", ["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"], 2),
    "S": ("方案 CN-Steady（低波稳健 · 全天候四件套 Top3）", ["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"], 3),
    "B": ("方案 CN-B（纯进攻 · 极简三件套无债 Top2）", ["CHINEXT", "DIV_LOWVOL", "GOLD"], 2),
    "C": ("方案 CN-C（均衡 · 含沪深300五件套 Top2）", ["CSI300", "CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"], 2),
}


def load_prices(offline: bool = False) -> Tuple[pd.DataFrame, pd.Series, Dict[str, float]]:
    """加载校准全周期净值（用于动量计算）及各基金最新真实单位净值（用于份额换算）。"""
    csv_path = PROC_DIR / "cn_assets_nav.csv"
    if not offline or not csv_path.exists():
        try:
            panel = build_all_datasets(use_cache=offline)
        except Exception as e:
            print(f"⚠️  在线拉取失败 ({e})，自动降级读取本地缓存：{csv_path}")
            panel = pd.read_csv(csv_path, index_col="date", parse_dates=True)
    else:
        panel = pd.read_csv(csv_path, index_col="date", parse_dates=True)

    cash = panel["CASH"].copy()
    prices = panel.drop(columns=["CASH"])

    # 读取最新真实单位净值（用于估算基金份数）
    latest_unit_nav: Dict[str, float] = {}
    for key, meta in FUND_CATALOG.items():
        if key == "CASH":
            latest_unit_nav[key] = 1.0
            continue
        raw_v2 = ROOT / "data" / "raw" / f"fund_{meta.code}_v2.csv"
        if raw_v2.exists():
            df_u = pd.read_csv(raw_v2, parse_dates=["date"]).sort_values("date")
            latest_unit_nav[key] = float(df_u["unit_nav"].iloc[-1])
        else:
            latest_unit_nav[key] = float(prices[key].dropna().iloc[-1])

    return prices, cash, latest_unit_nav


def anomaly_check(prices: pd.DataFrame, assets: List[str], as_of: pd.Timestamp) -> List[str]:
    """数据异常防呆：检测单日异常跳变 (>18%) 或缺失停更。"""
    warnings: List[str] = []
    sub = prices.loc[:as_of]
    for a in assets:
        s = sub[a].dropna()
        if len(s) < 260:
            warnings.append(f"⚠️ {a} 历史数据不足 260 日，无法准确计算 12M 动量！")
            continue
        last_ret = float(s.iloc[-1] / s.iloc[-2] - 1.0)
        if abs(last_ret) > 0.18:
            warnings.append(f"⚠️ {a} ({FUND_CATALOG[a].code}) 最新单日涨跌幅异常 ({last_ret*100:+.2f}%)，请先核对支付宝官方净值！")
        lag_days = (as_of - s.index[-1]).days
        if lag_days > 4:
            warnings.append(f"⚠️ {a} ({FUND_CATALOG[a].code}) 最新净值日期为 {s.index[-1].date()}，已落后 {lag_days} 天！")
    return warnings


def get_slice_anchor_dates(
    trading_days: pd.DatetimeIndex,
    ref_date: pd.Timestamp,
    exec_date: Optional[date] = None,
) -> Tuple[pd.Timestamp, pd.Timestamp, int, str]:
    """
    根据 A 股历史交易日历与计划执行日 exec_date（北京时间），判定：
    - 切片 A 信号基准收盘日（上月最后一个交易日收盘）
    - 切片 B 信号基准收盘日（本月第 10 个交易日收盘，若本月未满 10 个交易日则沿用上月第 10 个交易日收盘）
    - 当前月份已收盘交易日数与操作提醒

    关键边界修复：当北京时间已进入新月份第 1 个交易日盘中（如 12/1 14:30 前），最新已公布收盘净值仍为上月最后一日（11/30），
    此时应自动将上月最后一日（11/30）升格为【切片 A】最新基准日，并保留上月第 10 交易日作为【切片 B】基准日。
    """
    td = trading_days[trading_days <= ref_date]
    last_dt = td[-1]
    ym = (last_dt.year, last_dt.month)

    this_month = td[(td.year == ym[0]) & (td.month == ym[1])]
    prev_months = td[(td.year < ym[0]) | ((td.year == ym[0]) & (td.month < ym[1]))]

    # 情况 1：执行日已进入新月份，且新月份尚未产生任何已收盘净值（即本月第 1 交易日 14:30 前或月初节假日）
    if exec_date is not None and (exec_date.year, exec_date.month) > ym:
        slice_a_close = last_dt
        slice_b_close = this_month[min(9, len(this_month) - 1)]
        if exec_date.weekday() < 5:
            status = (
                f"🔔 今日 ({exec_date}) 为本月第 1 个交易日（上月最终收盘 {last_dt.date()} 已就绪）"
                f"→ 请在 14:30 前执行【切片 A】调仓！"
            )
        else:
            status = (
                f"🔔 已进入新月份（上月最终收盘 {last_dt.date()} 已就绪）"
                f"→ 请在本月第 1 个交易日 14:30 前执行【切片 A】调仓！"
            )
        return slice_a_close, slice_b_close, 0, status

    # 情况 2：执行日与最新已收盘日同月
    prev_ym = (prev_months[-1].year, prev_months[-1].month)
    prev_month_days = prev_months[(prev_months.year == prev_ym[0]) & (prev_months.month == prev_ym[1])]

    # 切片 A 的最新已完成收盘基准：上月最后一日
    slice_a_close = prev_month_days[-1]

    # 切片 B 的最新已完成收盘基准：若本月已过 >= 10 个交易日，则为本月第 10 交易日收盘；否则沿用上月第 10 交易日收盘
    if len(this_month) >= 10:
        slice_b_close = this_month[9]
    else:
        slice_b_close = prev_month_days[min(9, len(prev_month_days) - 1)]

    td_count = len(this_month)
    if td_count == 10:
        if exec_date is not None and exec_date > last_dt.date():
            status = (
                f"🔔 今日 ({exec_date}) 为本月第 11 个交易日（第 10 交易日收盘 {last_dt.date()} 已就绪）"
                f"→ 请在 14:30 前执行【切片 B】调仓！"
            )
        else:
            status = "🔔 今日收盘恰为本月第 10 交易日 → 下一交易日 (第 11 交易日) 14:30 前刷新【切片 B】！"
    elif td_count >= 20:
        status = f"📅 本月已收盘 {td_count} 个交易日，请关注下月第 1 个交易日 14:30 前刷新【切片 A】。"
    elif td_count == 1:
        status = "🔔 本月第 1 个交易日已收盘（若尚未执行切片 A 调仓请核对）。"
    else:
        status = f"📅 本月已收盘 {td_count} 个交易日（常规调仓日：第 1 / 第 11 交易日 14:30 前）。"

    return slice_a_close, slice_b_close, td_count, status


def compute_asset_diagnostics(prices_hist: pd.DataFrame, assets: List[str], windows=(63, 126, 252), vol_win=60) -> pd.DataFrame:
    rows = []
    for a in assets:
        s = prices_hist[a].dropna()
        cur = float(s.iloc[-1])
        r_map = {w: cur / float(s.iloc[-1 - w]) - 1.0 for w in windows}
        m_val = float(np.mean(list(r_map.values())))
        rv = float(s.iloc[-(vol_win + 1) :].pct_change().dropna().std(ddof=1) * np.sqrt(252.0))
        score = m_val / max(rv, 0.05)
        meta = FUND_CATALOG[a]
        rows.append(
            {
                "资产": f"{meta.name} ({meta.code})",
                "key": a,
                "3M%": round(r_map[63] * 100, 2),
                "6M%": round(r_map[126] * 100, 2),
                "12M%": round(r_map[252] * 100, 2),
                "复合动量M%": round(m_val * 100, 2),
                "RV60%": round(rv * 100, 2),
                "得分Score": round(score, 3),
                "绝对动量": "PASS ✓" if m_val > 0 else "CASH ✕",
            }
        )
    return pd.DataFrame(rows).sort_values("得分Score", ascending=False)


def check_fifo_7day(lots: List[Dict], sell_shares: float, exec_date: date) -> Tuple[float, int]:
    """检查 FIFO 卖出份额中有多少尚未满 7 自然日，并返回 (未满7天份额, 最短还需等待天数)。"""
    rem = sell_shares
    unsafe_shares = 0.0
    max_wait = 0
    for lot in lots:
        if rem <= 1e-6:
            break
        lot_sh = float(lot["shares"])
        take = min(rem, lot_sh)
        b_dt = datetime.strptime(lot["date"], "%Y-%m-%d").date()
        held = (exec_date - b_dt).days
        if held < 7:
            unsafe_shares += take
            max_wait = max(max_wait, 7 - held)
        rem -= take
    return unsafe_shares, max_wait


def load_state() -> Dict:
    if not STATE_PATH.exists():
        raise FileNotFoundError(f"未找到本地状态文件 {STATE_PATH}，请先运行 --init 或使用 --save-state 初始化！")
    with open(STATE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state: Dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    print(f"\n✅ 持仓状态已保存至：{STATE_PATH}")


def generate_alipay_orders(
    assets: List[str],
    target_w: Dict[str, float],
    cur_values: Dict[str, float],
    cash: float,
    deposit: float,
    unit_navs: Dict[str, float],
    lots_map: Dict[str, List[Dict]],
    exec_date: date,
    no_trade_band: float = 0.05,
    is_init: bool = False,
) -> None:
    """生成蚂蚁财富（支付宝）实盘操作清单，自动配对同公司 0 天在途基金转换与 7 天锁仓警告。"""
    tot_val = cash + deposit + sum(cur_values.get(a, 0.0) for a in assets)
    print(f"\n{'='*72}")
    print(f"💰 账户总资产估算：{tot_val:,.2f} 元（现有现金 {cash:,.2f} + 新入金 {deposit:,.2f} + 基金市值 {tot_val - cash - deposit:,.2f}）")
    print(f"{'='*72}")

    # 追加本金顺买逻辑（当 deposit > 0 且非清仓防御期时，优先只买低配、绝不误卖盈利旧仓）
    target_cash_w = target_w.get("CASH", 0.0)
    excess_cash = cash + deposit - tot_val * target_cash_w
    deposit_buy_only = (not is_init) and (deposit > 0) and (excess_cash > 100.0) and (target_cash_w < 0.99)

    sells: Dict[str, float] = {}
    buys: Dict[str, float] = {}

    summary_rows = []
    for a in assets:
        w_tgt = target_w.get(a, 0.0)
        cur_v = cur_values.get(a, 0.0)
        w_cur = cur_v / tot_val if tot_val > 0 else 0.0
        diff = w_tgt - w_cur

        action_note = "不动 (缓冲内)"
        if is_init:
            if w_tgt > 1e-4:
                buys[a] = w_tgt * tot_val
                action_note = f"首次建仓 +{buys[a]:,.0f}元"
        elif w_tgt <= 1e-6 and cur_v > 10.0:
            sells[a] = cur_v
            action_note = f"强制清仓 -{cur_v:,.0f}元"
        elif deposit_buy_only:
            if diff > 0.005:
                buys[a] = diff * tot_val
                action_note = f"顺买补配 +{buys[a]:,.0f}元"
            else:
                action_note = "顺买模式不卖旧仓"
        elif cur_v <= 10.0 and w_tgt > 1e-4:
            buys[a] = w_tgt * tot_val
            action_note = f"新入选建仓 +{buys[a]:,.0f}元"
        elif abs(diff) >= no_trade_band:
            if diff < 0:
                sells[a] = -diff * tot_val
                action_note = f"减仓 -{sells[a]:,.0f}元"
            else:
                buys[a] = diff * tot_val
                action_note = f"加仓 +{buys[a]:,.0f}元"

        summary_rows.append(
            {
                "基金": f"{FUND_CATALOG[a].name} ({FUND_CATALOG[a].code})",
                "当前市值": f"{cur_v:,.0f}",
                "当前%": f"{w_cur*100:.1f}%",
                "目标%": f"{w_tgt*100:.1f}%",
                "偏离%": f"{diff*100:+.1f}%",
                "操作建议": action_note,
            }
        )

    cur_cash_tot = cash + deposit
    summary_rows.append(
        {
            "基金": "余额宝 / 现金 (CASH)",
            "当前市值": f"{cur_cash_tot:,.0f}",
            "当前%": f"{(cur_cash_tot/tot_val)*100:.1f}%",
            "目标%": f"{target_cash_w*100:.1f}%",
            "偏离%": f"{(target_cash_w - cur_cash_tot/tot_val)*100:+.1f}%",
            "操作建议": "自动留存生息",
        }
    )
    print(pd.DataFrame(summary_rows).to_markdown(index=False))

    # 若为顺买模式且总买单超出可用超额现金，按比例缩放以严守目标现金底线
    if deposit_buy_only and buys:
        tot_b = sum(buys.values())
        if tot_b > excess_cash:
            scale = excess_cash / tot_b
            buys = {k: v * scale for k, v in buys.items() if v * scale >= 10.0}

    if not sells and not buys:
        print("\n✅ 本次所有持仓均在 5% 缓冲区内，【无需任何操作】，继续躺平！")
        return

    # 7 自然日 FIFO 安全审计
    print("\n--- 📋 支付宝 14:30 前执行清单（含同公司 0 天在途基金转换配对）---")
    for a, s_amt in sells.items():
        nav = unit_navs.get(a, 1.0)
        sh = s_amt / nav
        unsafe_sh, wait_d = check_fifo_7day(lots_map.get(a, []), sh, exec_date)
        if unsafe_sh > 1e-4:
            print(
                f"  🚨 警告：{FUND_CATALOG[a].name} ({FUND_CATALOG[a].code}) 待卖 {sh:,.2f} 份中有 {unsafe_sh:,.2f} 份持有不足 7 自然日！"
                f"强卖将触发 1.50% 惩罚费！建议延迟 {wait_d} 天后再赎回该部分。"
            )

    # 优先配对同公司（如易方达系之间）0 天在途【基金转换】
    rem_sells = dict(sells)
    rem_buys = dict(buys)
    step = 1

    for sa in list(rem_sells.keys()):
        for ba in list(rem_buys.keys()):
            if rem_sells[sa] < 10.0 or rem_buys[ba] < 10.0:
                continue
            if FUND_CATALOG[sa].company == FUND_CATALOG[ba].company:
                conv_amt = min(rem_sells[sa], rem_buys[ba])
                nav_s = unit_navs.get(sa, 1.0)
                conv_sh = conv_amt / nav_s
                print(
                    f"  [{step}] 🔄 同公司【基金转换 · 0天在途 · 0费率】："
                    f"{FUND_CATALOG[sa].name}({FUND_CATALOG[sa].code}) ➔ {FUND_CATALOG[ba].name}({FUND_CATALOG[ba].code}) "
                    f"| 转换约 {conv_sh:,.2f} 份（≈ {conv_amt:,.0f} 元）"
                )
                rem_sells[sa] -= conv_amt
                rem_buys[ba] -= conv_amt
                step += 1

    # 剩余卖单（跨公司赎回至余额宝）
    for sa, amt in rem_sells.items():
        if amt < 10.0:
            continue
        nav_s = unit_navs.get(sa, 1.0)
        sh = amt / nav_s
        flag = "全部清仓" if target_w.get(sa, 0.0) <= 1e-6 else f"约 {sh:,.2f} 份"
        print(
            f"  [{step}] 🔻 跨公司【普通卖出 ➔ 余额宝】："
            f"{FUND_CATALOG[sa].name}({FUND_CATALOG[sa].code}) | 卖出 {flag}（≈ {amt:,.0f} 元，T+1 到账余额宝）"
        )
        step += 1

    # 剩余买单（余额宝直接申购，或待跨公司卖出款 T+1 到账后申购）
    imm_cash = max(cash + deposit - tot_val * target_cash_w, 0.0)
    for ba, amt in rem_buys.items():
        if amt < 10.0:
            continue
        timing = "今日 14:30 前直接用余额宝买入" if imm_cash + 1e-2 >= amt else "优先用现有余额宝买入，差额待跨公司卖出款 T+1 到账后补买"
        imm_cash = max(imm_cash - amt, 0.0)
        print(
            f"  [{step}] 🔺 【0费率申购】："
            f"{FUND_CATALOG[ba].name}({FUND_CATALOG[ba].code}) | 买入 {amt:,.0f} 元（{timing}）"
        )
        step += 1

    print("\n💡 实盘铁律提示：全部操作须在交易日 14:30 前在支付宝完成；确认净值与份额后，请使用 --save-state 更新本地持仓批次！")


def main() -> None:
    parser = argparse.ArgumentParser(description="方案 CN-A（蚂蚁财富 20 万）双切片多资产双动量实盘信号 CLI")
    parser.add_argument("--mode", choices=["M", "A", "S", "B", "C"], default="M", help="M=折中均衡50%A+50%Steady(推荐) | A=全天候4件套Top2 | S=全天候4件套Top3(低波稳健) | B=极简3件套无债 | C=含沪深300五件套")
    parser.add_argument("--cash", type=float, default=None, help="余额宝可用现金（元）")
    parser.add_argument("--deposit", type=float, default=0.0, help="本次追加新本金（元，自动顺买低配）")
    parser.add_argument("--pos", nargs="*", default=[], help="当前各基金持仓市值或份额，格式 KEY=金额，如 CHINEXT=50000 LONG_BOND=80000")
    parser.add_argument("--buy-date", type=str, default=None, help="配合 --save-state 记录买入日期 (YYYY-MM-DD)，默认计划执行日")
    parser.add_argument("--exec-date", type=str, default=None, help="计划执行日期 (YYYY-MM-DD，默认取当前北京时间日期)")
    parser.add_argument("--init", action="store_true", help="首次建仓模式（忽略 5% 缓冲区）")
    parser.add_argument("--load-state", action="store_true", help="从 data/state.json 加载当前持仓状态")
    parser.add_argument("--save-state", action="store_true", help="将当前 --cash / --pos 保存到 data/state.json")
    parser.add_argument("--band", type=float, default=0.05, help="No-Trade Band 缓冲区，默认 0.05 (5%)")
    parser.add_argument("--offline", action="store_true", help="离线模式，仅读取本地 data/ 缓存")
    parser.add_argument("--force", action="store_true", help="强制按最新已收盘日刷新两个切片试算")
    args = parser.parse_args()

    mode_title, assets, top_k = MODE_PRESETS[args.mode]
    prices, cash_idx, unit_navs = load_prices(offline=args.offline)
    latest_dt = prices.index[-1]
    exec_dt = (
        datetime.strptime(args.exec_date, "%Y-%m-%d").date()
        if args.exec_date
        else datetime.now(ZoneInfo("Asia/Shanghai")).date()
    )

    print(f"\n{'#'*72}")
    print(f"  {mode_title}")
    print(f"  计划执行日(北京)：{exec_dt} | 最新已收盘净值基准日：{latest_dt.date()}")
    print(f"  交易平台：蚂蚁财富 C 类（0申购 / 满7自然日0赎回）")
    print(f"{'#'*72}")

    # 异常数据检测
    for w in anomaly_check(prices, assets, latest_dt):
        print(w)

    if args.mode == "M":
        sub_a = StrategyConfig(name="CN-A", risk_assets=assets, safe_asset="CASH", top_k=2, no_trade_band=args.band)
        sub_s = StrategyConfig(name="CN-Steady", risk_assets=assets, safe_asset="CASH", top_k=3, no_trade_band=args.band)
        cfg = StrategyConfig(
            name=mode_title,
            risk_assets=assets,
            safe_asset="CASH",
            momentum_windows=(63, 126, 252),
            vol_window=60,
            vol_floor=0.05,
            top_k=2,
            weighting="inv_vol",
            single_pos_weight=0.50,
            no_trade_band=args.band,
            blend_sub_configs=[sub_a, sub_s],
        )
    else:
        cfg = StrategyConfig(
            name=mode_title,
            risk_assets=assets,
            safe_asset="CASH",
            momentum_windows=(63, 126, 252),
            vol_window=60,
            vol_floor=0.05,
            top_k=top_k,
            weighting="inv_vol",
            single_pos_weight=0.50,
            no_trade_band=args.band,
        )

    slice_a_dt, slice_b_dt, td_cnt, status_msg = get_slice_anchor_dates(prices.index, latest_dt, exec_date=exec_dt)
    print(f"\n{status_msg}")
    print(f"  • 切片 A (50%) 信号基准收盘日：{slice_a_dt.date()}")
    print(f"  • 切片 B (50%) 信号基准收盘日：{slice_b_dt.date()}")

    w_a = compute_slice_weights(prices.loc[:slice_a_dt], cash_idx.loc[:slice_a_dt], cfg)
    w_b = compute_slice_weights(prices.loc[:slice_b_dt], cash_idx.loc[:slice_b_dt], cfg)

    if args.force:
        print(f"  ⚡ [--force 模式] 同时输出截至最新收盘 ({latest_dt.date()}) 的实时单切片信号供参考：")
        w_now = compute_slice_weights(prices.loc[:latest_dt], cash_idx.loc[:latest_dt], cfg)
        print("     最新单切片目标：", {k: f"{v*100:.1f}%" for k, v in w_now.items()})

    target_w: Dict[str, float] = {}
    for sw in (w_a, w_b):
        for k, v in sw.items():
            target_w[k] = target_w.get(k, 0.0) + 0.5 * v

    print(f"\n--- 📊 最新收盘 ({latest_dt.date()}) 各标的动量与波动率诊断 ---")
    diag = compute_asset_diagnostics(prices.loc[:latest_dt], assets)
    print(diag.drop(columns=["key"]).to_markdown(index=False))

    print("\n--- 🎯 双切片合并目标权重 ---")
    print("  • 切片 A (50%):", {k: f"{v*100:.1f}%" for k, v in w_a.items()})
    print("  • 切片 B (50%):", {k: f"{v*100:.1f}%" for k, v in w_b.items()})
    print("  • 合并目标权重:", {k: f"{v*100:.1f}%" for k, v in target_w.items()})

    # 处理持仓状态读取/保存
    cur_values: Dict[str, float] = {a: 0.0 for a in assets}
    lots_map: Dict[str, List[Dict]] = {a: [] for a in assets}
    cash_val = 0.0

    if args.load_state:
        st = load_state()
        cash_val = float(st.get("cash", 0.0))
        saved_lots = st.get("lots", {})
        for a in assets:
            lots_map[a] = saved_lots.get(a, [])
            tot_sh = sum(float(x["shares"]) for x in lots_map[a])
            cur_values[a] = tot_sh * unit_navs.get(a, 1.0)
    else:
        cash_val = float(args.cash) if args.cash is not None else 200_000.0
        b_date = args.buy_date or str(exec_dt)
        for item in args.pos:
            if "=" not in item:
                continue
            k, v = item.split("=", 1)
            k = k.strip().upper()
            val_rmb = float(v)
            if k in cur_values:
                cur_values[k] = val_rmb
                sh = val_rmb / unit_navs.get(k, 1.0)
                if sh > 0:
                    lots_map[k] = [{"date": b_date, "shares": round(sh, 4)}]

    if args.save_state:
        save_state(
            {
                "updated_at": str(exec_dt),
                "mode": args.mode,
                "cash": cash_val,
                "lots": lots_map,
            }
        )
        return

    generate_alipay_orders(
        assets=assets,
        target_w=target_w,
        cur_values=cur_values,
        cash=cash_val,
        deposit=args.deposit,
        unit_navs=unit_navs,
        lots_map=lots_map,
        exec_date=exec_dt,
        no_trade_band=args.band,
        is_init=args.init,
    )


if __name__ == "__main__":
    main()

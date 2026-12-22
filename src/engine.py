"""
蚂蚁财富（支付宝）场外 C 类 ETF 联接基金 · 双切片多资产双动量真实回测引擎

核心特性：
1. 严格因果性 (shift(1))：调仓日 t 仅使用 <= t-1 收盘数据计算信号，在 t 日收盘净值执行。
2. FIFO 7 自然日赎回费红线：精确维护每只基金的买入批次队列，持有 < 7 自然日强制扣除 1.50% 惩罚性赎回费，
   支持 7-29 天阶梯费率（如部分基金 0.10%，优选 7 天免赎品种为 0.00%）。
3. 资金在途摩擦建模：支持 transit_days = 0 (同公司基金转换/极速垫付)、1、2 个交易日在途空窗。
4. 多切片调度：支持双切片 (1/11 交易日 + 任意 0..9 日历偏移)、单月、周度 4 切片、周度全仓。
5. 防御底仓泛化：空仓/半仓防御资金可配置为 CASH (余额宝/货币基金真实日收益) 或任意债券基金 (走同等申赎摩擦)。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd


@dataclass
class StrategyConfig:
    name: str
    risk_assets: List[str]
    safe_asset: str = "CASH"  # "CASH" 或某只债券资产名 (必须在 prices 列中)
    momentum_windows: Tuple[int, ...] = (63, 126, 252)
    vol_window: int = 60
    vol_floor: float = 0.05
    top_k: int = 2
    weighting: str = "inv_vol"  # "inv_vol" | "equal"
    single_pos_weight: float = 0.50  # 仅 1 只正动量时的固定仓位
    asset_caps: Dict[str, float] = field(default_factory=dict)  # 单切片权重上限
    abs_filter_mode: str = "zero"  # "zero" (M > 0) | "cash" (M > cash_return) | "ma200" (M>0 and P>MA200)
    rebalance_mode: str = "dual_slice"  # "dual_slice" | "monthly" | "weekly_4slice" | "weekly_full"
    slice_offset: int = 0  # 双切片偏移 0..9 (0 表示每月第 1 & 第 11 交易日)
    no_trade_band: float = 0.05  # 权重偏离缓冲区
    transit_days: int = 0  # 跨基金赎回再申购的资金在途交易日数 (0=同公司转换, 1/2=跨公司普通赎回)
    fee_7_29_map: Dict[str, float] = field(default_factory=dict)  # 7-29天赎回费率映射，默认全0
    initial_capital: float = 200_000.0
    dynamic_entry: bool = True  # 允许晚上市标的（如科创50）在满足动量计算窗口后动态入池
    blend_sub_configs: Optional[List["StrategyConfig"]] = None  # 多策略等权合成（如 CN-M = 50% CN-A + 50% CN-Steady）
    # --- 组合层风险约束（默认全部关闭，不影响既有方案）---
    group_cap_assets: Tuple[str, ...] = ()  # 高度相关的一组资产（如 A 股权益）
    group_cap: Optional[float] = None  # 该组资产单切片合计权重上限
    vol_target: Optional[float] = None  # 组合年化波动率上限；超出时等比例缩减风险资产
    vol_target_window: int = 20  # 估算组合波动率的协方差窗口（交易日）
    overflow_asset: Optional[str] = None  # 被削减的权重优先转入该资产（须动量为正），否则转入 safe_asset
    sweep_idle_cash: bool = True  # True: 目标现金为 0 时买单吃满全部现金；False: 与实盘 CLI/PWA 一致，只按差额买入


@dataclass
class BacktestResult:
    config: StrategyConfig
    nav: pd.Series  # 每日账户总市值 (起始 = initial_capital)
    weights_history: pd.DataFrame  # 每日实际持仓权重 (含 CASH)
    trade_log: pd.DataFrame  # 成交明细
    total_trades: int
    total_turnover: float  # 单边累计换手倍数
    penalty_7d_count: int
    total_redemption_fees: float
    avg_safe_weight: float


def compute_slice_weights(
    prices_hist: pd.DataFrame,
    cash_hist: Optional[pd.Series],
    cfg: StrategyConfig,
) -> Dict[str, float]:
    """
    严格使用截至 t-1 收盘的历史数据计算单切片目标权重。
    返回的权重之和为 1.0，key 包含 risk_assets 及 safe_asset。
    """
    if cfg.blend_sub_configs:
        merged: Dict[str, float] = {}
        n_sub = len(cfg.blend_sub_configs)
        for sub_cfg in cfg.blend_sub_configs:
            sw = compute_slice_weights(prices_hist, cash_hist, sub_cfg)
            for k, v in sw.items():
                merged[k] = merged.get(k, 0.0) + v / n_sub
        s_tot = sum(merged.values())
        return {k: v / s_tot for k, v in merged.items() if v > 1e-9} if s_tot > 0 else {cfg.safe_asset: 1.0}

    return _apply_risk_limits(prices_hist, _base_slice_weights(prices_hist, cash_hist, cfg), cfg)


def _apply_risk_limits(prices_hist: pd.DataFrame, weights: Dict[str, float], cfg: StrategyConfig) -> Dict[str, float]:
    """
    组合层风险约束：先压相关资产组的合计权重，再压组合整体波动率。
    只减不加（不使用杠杆）；仅使用传入的 T-1 及之前数据，因果性与基础信号一致。
    """
    if cfg.group_cap is None and cfg.vol_target is None:
        return weights

    w = dict(weights)
    freed = 0.0

    if cfg.group_cap is not None:
        group = [a for a in cfg.group_cap_assets if w.get(a, 0.0) > 0.0]
        total = sum(w[a] for a in group)
        if total > cfg.group_cap:
            for a in group:
                w[a] *= cfg.group_cap / total
            freed += total - cfg.group_cap

    if cfg.vol_target is not None:
        held = [a for a in w if a != "CASH" and w[a] > 0.0]
        if held:
            rets = prices_hist[held].iloc[-(cfg.vol_target_window + 1) :].pct_change().iloc[1:]
            cov = np.atleast_2d(np.cov(rets.values, rowvar=False, ddof=1)) * 252.0
            vec = np.array([w[a] for a in held])
            port_vol = float(np.sqrt(max(vec @ cov @ vec, 0.0)))
            if port_vol > cfg.vol_target:
                for a in held:
                    if a in (cfg.overflow_asset, cfg.safe_asset):
                        continue
                    cut = w[a] * (1.0 - cfg.vol_target / port_vol)
                    w[a] -= cut
                    freed += cut

    if freed > 0.0:
        dest = cfg.safe_asset
        if cfg.overflow_asset is not None:
            s = prices_hist[cfg.overflow_asset].dropna()
            if len(s) > max(cfg.momentum_windows):
                m_val = np.mean([s.iloc[-1] / s.iloc[-1 - n] - 1.0 for n in cfg.momentum_windows])
                if m_val > 0.0:
                    dest = cfg.overflow_asset
        w[dest] = w.get(dest, 0.0) + freed
    return {k: v for k, v in w.items() if v > 1e-9}


def _base_slice_weights(
    prices_hist: pd.DataFrame,
    cash_hist: Optional[pd.Series],
    cfg: StrategyConfig,
) -> Dict[str, float]:
    """动量排序 + 绝对动量过滤 + 配权（未施加组合层风险约束）。"""
    max_win = max(max(cfg.momentum_windows), cfg.vol_window + 1)
    if cfg.abs_filter_mode == "ma200":
        max_win = max(max_win, 200)

    candidates: List[Tuple[str, float, float, float]] = []  # (asset, score, M, rv60)

    for asset in cfg.risk_assets:
        if asset not in prices_hist.columns:
            continue
        s = prices_hist[asset].dropna()
        if len(s) < max_win + 1:
            if not cfg.dynamic_entry:
                continue
            continue

        cur_p = float(s.iloc[-1])
        rets_m = []
        for w in cfg.momentum_windows:
            past_p = float(s.iloc[-1 - w])
            rets_m.append(cur_p / past_p - 1.0)
        m_val = float(np.mean(rets_m))

        daily_ret = s.iloc[-(cfg.vol_window + 1) :].pct_change().dropna()
        rv60 = float(daily_ret.std(ddof=1) * np.sqrt(252.0))
        rv_eff = max(rv60, cfg.vol_floor)
        score = m_val / rv_eff

        # 绝对动量阈值检验
        if cfg.abs_filter_mode == "cash" and cash_hist is not None and len(cash_hist.dropna()) >= max_win + 1:
            cs = cash_hist.dropna()
            c_cur = float(cs.iloc[-1])
            c_rets = [c_cur / float(cs.iloc[-1 - w]) - 1.0 for w in cfg.momentum_windows]
            thresh = float(np.mean(c_rets))
            passed_abs = m_val > thresh
        elif cfg.abs_filter_mode == "ma200":
            ma200 = float(s.iloc[-200:].mean())
            passed_abs = (m_val > 0.0) and (cur_p > ma200)
        else:
            passed_abs = m_val > 0.0

        candidates.append((asset, score, m_val, rv_eff, passed_abs))

    if not candidates:
        return {cfg.safe_asset: 1.0}

    # 按风险调整得分从高到低选前 top_k
    candidates.sort(key=lambda x: x[1], reverse=True)
    top_selected = candidates[: cfg.top_k]
    positive = [c for c in top_selected if c[4]]  # 仅保留通过绝对动量过滤的标的

    weights: Dict[str, float] = {}
    if len(positive) == 0:
        weights[cfg.safe_asset] = 1.0
        return weights

    if len(positive) == 1 and cfg.top_k >= 2:
        asset, _, _, rv_eff, _ = positive[0]
        w_asset = cfg.single_pos_weight
        if asset in cfg.asset_caps:
            w_asset = min(w_asset, cfg.asset_caps[asset])
        weights[asset] = w_asset
        if 1.0 - w_asset > 1e-9:
            weights[cfg.safe_asset] = 1.0 - w_asset
        return weights

    # len(positive) >= 2 或 top_k == 1
    if cfg.weighting == "equal":
        raw_w = {c[0]: 1.0 / len(positive) for c in positive}
    else:
        inv_vols = {c[0]: 1.0 / c[3] for c in positive}
        total_iv = sum(inv_vols.values())
        raw_w = {k: v / total_iv for k, v in inv_vols.items()}

    # 应用单切片权重上限 (如对高波标的设 cap)，超出部分顺延补给其余正动量标的，若全触顶则入防御底仓
    if cfg.asset_caps:
        for _ in range(len(raw_w) + 1):
            excess = 0.0
            uncapped = []
            for k in list(raw_w.keys()):
                cap = cfg.asset_caps.get(k, 1.0)
                if raw_w[k] > cap + 1e-12:
                    excess += raw_w[k] - cap
                    raw_w[k] = cap
                elif raw_w[k] < cap - 1e-12:
                    uncapped.append(k)
            if excess <= 1e-12:
                break
            if uncapped:
                sub_sum = sum(raw_w[k] for k in uncapped)
                for k in uncapped:
                    raw_w[k] += excess * (raw_w[k] / sub_sum if sub_sum > 0 else 1.0 / len(uncapped))
            else:
                weights[cfg.safe_asset] = weights.get(cfg.safe_asset, 0.0) + excess
                break

    for k, v in raw_w.items():
        weights[k] = weights.get(k, 0.0) + v

    # 归一化防浮点漂移
    s_tot = sum(weights.values())
    return {k: v / s_tot for k, v in weights.items() if v > 1e-9}


def build_rebalance_schedule(dates: pd.DatetimeIndex, mode: str, slice_offset: int = 0) -> Dict[pd.Timestamp, int]:
    """
    生成调仓日历映射: {date: slice_id}。
    - dual_slice: 2 个切片 (0, 1)，每月第 (1+offset) 和第 (11+offset) 个交易日
    - monthly: 1 个切片 (0)，每月第 (1+offset) 个交易日
    - weekly_4slice: 4 个切片 (0, 1, 2, 3)，每周首个交易日轮流更新 25%
    - weekly_full: 1 个切片 (0)，每周首个交易日更新 100%
    """
    schedule: Dict[pd.Timestamp, int] = {}
    if mode in ("dual_slice", "monthly"):
        by_month: Dict[Tuple[int, int], List[pd.Timestamp]] = {}
        for d in dates:
            by_month.setdefault((d.year, d.month), []).append(d)
        for ym in sorted(by_month.keys()):
            mdates = by_month[ym]
            idx_a = min(slice_offset, len(mdates) - 1)
            schedule[mdates[idx_a]] = 0
            if mode == "dual_slice":
                idx_b = min(10 + slice_offset, len(mdates) - 1)
                if idx_b != idx_a:
                    schedule[mdates[idx_b]] = 1
    elif mode in ("weekly_4slice", "weekly_full"):
        seen_weeks = set()
        week_idx = 0
        for d in dates:
            iso = (d.isocalendar().year, d.isocalendar().week)
            if iso not in seen_weeks:
                seen_weeks.add(iso)
                schedule[d] = (week_idx % 4) if mode == "weekly_4slice" else 0
                week_idx += 1
    else:
        raise ValueError(f"Unknown rebalance_mode: {mode}")
    return schedule


def run_backtest(
    prices: pd.DataFrame,
    cash_index: pd.Series,
    cfg: StrategyConfig,
    start_date: str,
    end_date: Optional[str] = None,
) -> BacktestResult:
    """
    执行完整回测，严格无前视偏差。
    prices: 复权净值 DataFrame（索引为交易日 DatetimeIndex）
    cash_index: 货币基金/余额宝累计净值 Series（起始1.0，反映真实历史活期收益）
    """
    all_dates = prices.index.sort_values()
    if end_date is not None:
        all_dates = all_dates[all_dates <= pd.Timestamp(end_date)]
    prices = prices.loc[all_dates].copy()
    cash_index = cash_index.reindex(all_dates).ffill().bfill()
    cash_daily_ret = cash_index.pct_change().fillna(0.0)

    sim_dates = all_dates[all_dates >= pd.Timestamp(start_date)]
    if len(sim_dates) == 0:
        raise ValueError(f"No trading dates >= {start_date}")

    # 确定可投资产集合（不含 CASH）
    tradeable_assets = list(dict.fromkeys(cfg.risk_assets + ([cfg.safe_asset] if cfg.safe_asset != "CASH" else [])))

    # 切片状态初始化
    n_slices = 2 if cfg.rebalance_mode == "dual_slice" else (4 if cfg.rebalance_mode == "weekly_4slice" else 1)
    slice_weights: List[Dict[str, float]] = [{cfg.safe_asset: 1.0} for _ in range(n_slices)]
    schedule = build_rebalance_schedule(sim_dates, cfg.rebalance_mode, cfg.slice_offset)

    # 持仓状态
    cash_balance = float(cfg.initial_capital)
    # lots[asset]: deque of [buy_date: pd.Timestamp, shares: float]
    lots: Dict[str, deque] = {a: deque() for a in tradeable_assets}
    # 在途买入队列: list of (exec_idx, asset, rmb_amount)
    pending_buys: List[Tuple[int, str, float]] = []
    # 在途现金 (已卖出但等待买入日使用，期间不享货基收益，模拟资金在途0收益保守口径)
    transit_cash = 0.0

    # 记录容器
    nav_records: List[float] = []
    weight_records: List[Dict[str, float]] = []
    trades: List[Dict] = []

    penalty_7d_count = 0
    total_redemption_fees = 0.0
    total_turnover_rmb = 0.0
    is_initialized = False

    date_to_pos = {d: i for i, d in enumerate(all_dates)}
    sim_pos_map = {d: i for i, d in enumerate(sim_dates)}

    def total_shares(asset: str) -> float:
        return sum(lot[1] for lot in lots[asset])

    def portfolio_value(d: pd.Timestamp) -> Tuple[float, Dict[str, float]]:
        vals: Dict[str, float] = {}
        tot = cash_balance + transit_cash
        for a in tradeable_assets:
            sh = total_shares(a)
            if sh > 1e-10:
                px = float(prices.at[d, a])
                v = sh * px
                vals[a] = v
                tot += v
            else:
                vals[a] = 0.0
        vals["CASH"] = cash_balance + transit_cash
        return tot, vals

    for sim_i, d in enumerate(sim_dates):
        # 1) 现金/余额宝部分按当日真实货币基金收益计息（在途资金 transit_cash 不计息）
        if sim_i > 0:
            cash_balance *= 1.0 + float(cash_daily_ret.at[d])

        # 2) 执行当日到期的在途买单（按当日收盘净值成交）
        if pending_buys:
            still_pending = []
            for exec_i, asset, rmb_amt in pending_buys:
                if exec_i == sim_i:
                    px = float(prices.at[d, asset])
                    actual_amt = min(rmb_amt, transit_cash)
                    if actual_amt > 1.0 and np.isfinite(px) and px > 0:
                        sh = actual_amt / px
                        lots[asset].append([d, sh])
                        transit_cash -= actual_amt
                        total_turnover_rmb += actual_amt
                        trades.append(
                            {
                                "date": d,
                                "asset": asset,
                                "action": "BUY",
                                "amount": actual_amt,
                                "price": px,
                                "shares": sh,
                                "fee": 0.0,
                                "penalty_7d": False,
                            }
                        )
                else:
                    still_pending.append((exec_i, asset, rmb_amt))
            pending_buys = still_pending

        # 3) 检查是否为调仓日 (首次建仓也在 sim_i == 0 初始化所有切片，避免空等半个月)
        need_rebalance = False
        if not is_initialized:
            # 严格使用 d 之前 (<= pos-1) 的历史收盘数据初始化全部切片
            pos = date_to_pos[d]
            hist_prices = prices.iloc[:pos]
            hist_cash = cash_index.iloc[:pos]
            init_w = compute_slice_weights(hist_prices, hist_cash, cfg)
            slice_weights = [dict(init_w) for _ in range(n_slices)]
            need_rebalance = True
            first_init_flag = True
            is_initialized = True
        elif d in schedule:
            pos = date_to_pos[d]
            hist_prices = prices.iloc[:pos]
            hist_cash = cash_index.iloc[:pos]
            sid = schedule[d]
            slice_weights[sid] = compute_slice_weights(hist_prices, hist_cash, cfg)
            need_rebalance = True
            first_init_flag = False
        else:
            first_init_flag = False

        if need_rebalance:
            # 合并目标权重
            target_w: Dict[str, float] = {}
            for sw in slice_weights:
                for k, v in sw.items():
                    target_w[k] = target_w.get(k, 0.0) + v / n_slices

            # 严格因果性：调仓日 T 14:30 前下单时只能看到 T-1 收盘价 (prev_d)，
            # 用 prev_d 估值计算当前仓位偏离、判断是否突破缓冲区、并确定卖出份额与目标买入比例；
            # 晚间收盘后再按 T 日真实收盘净值 (d) 结算成交金额与买入份数！
            pos = date_to_pos[d]
            prev_d = all_dates[pos - 1] if pos > 0 else d
            est_tot, est_vals = portfolio_value(prev_d)

            if est_tot > 0:
                sells: List[Tuple[str, float]] = []  # (asset, shares_to_sell)
                buys: List[Tuple[str, float]] = []   # (asset, est_buy_rmb)

                for a in tradeable_assets:
                    w_tgt = target_w.get(a, 0.0)
                    cur_sh = total_shares(a)
                    w_cur = est_vals.get(a, 0.0) / est_tot
                    diff = w_tgt - w_cur

                    # 判断是否穿透缓冲区（严格基于 T-1 估值）
                    should_trade = False
                    if first_init_flag:
                        should_trade = abs(diff) > 1e-4
                    elif w_tgt <= 1e-9 and cur_sh > 1e-10:
                        should_trade = True  # 目标归零 -> 强制清仓全部份额
                    elif cur_sh <= 1e-10 and w_tgt > 1e-4:
                        should_trade = True  # 新入选建仓 -> 正常建仓
                    elif abs(diff) >= cfg.no_trade_band:
                        should_trade = True  # 偏离 >= 缓冲区 -> 按差额调仓

                    if should_trade:
                        if diff < 0:
                            if w_tgt <= 1e-9:
                                sells.append((a, cur_sh))
                            else:
                                px_prev = float(prices.at[prev_d, a])
                                if np.isfinite(px_prev) and px_prev > 0:
                                    sh_sell = min((-diff * est_tot) / px_prev, cur_sh)
                                    if sh_sell * px_prev > 1.0:
                                        sells.append((a, sh_sell))
                        else:
                            buy_rmb = diff * est_tot
                            if buy_rmb > 1.0:
                                buys.append((a, buy_rmb))

                # 先按 T 日收盘净值结算全部卖单（按 T-1 下达的精确卖出份额成交，严格 FIFO 核算赎回费）
                proceeds_from_sells = 0.0
                for a, req_shares in sells:
                    px = float(prices.at[d, a])
                    if not np.isfinite(px) or px <= 0:
                        continue
                    req_shares = min(req_shares, total_shares(a))
                    if req_shares <= 1e-10:
                        continue

                    rem = req_shares
                    gross_rmb = 0.0
                    fee_rmb = 0.0
                    hit_7d = False
                    fee_7_29 = cfg.fee_7_29_map.get(a, 0.0)

                    while rem > 1e-10 and lots[a]:
                        buy_date, lot_sh = lots[a][0]
                        take = min(rem, lot_sh)
                        held_days = (d - buy_date).days
                        if held_days < 7:
                            r_rate = 0.015
                            hit_7d = True
                        elif held_days < 30:
                            r_rate = fee_7_29
                        else:
                            r_rate = 0.0

                        part_gross = take * px
                        part_fee = part_gross * r_rate
                        gross_rmb += part_gross
                        fee_rmb += part_fee

                        if lot_sh - take <= 1e-10:
                            lots[a].popleft()
                        else:
                            lots[a][0][1] = lot_sh - take
                        rem -= take

                    net_rmb = gross_rmb - fee_rmb
                    proceeds_from_sells += net_rmb
                    total_redemption_fees += fee_rmb
                    total_turnover_rmb += gross_rmb
                    if hit_7d:
                        penalty_7d_count += 1

                    trades.append(
                        {
                            "date": d,
                            "asset": a,
                            "action": "SELL",
                            "amount": gross_rmb,
                            "price": px,
                            "shares": req_shares,
                            "fee": fee_rmb,
                            "penalty_7d": hit_7d,
                        }
                    )

                # 资金分配：按 T 日真实可用资金结算买单（全仓目标 CASH=0 时将转换/回款资金全额投入，防止 T-1/T 涨跌差导致现金碎片滞留）
                target_cash_w = target_w.get("CASH", 0.0)
                if buys:
                    total_buy_req = sum(amt for _, amt in buys)
                    if cfg.transit_days == 0:
                        # 0 天在途（同公司基金转换 / 备付金垫付）：卖出回款当日直接买入
                        cash_balance += proceeds_from_sells
                        avail = max(cash_balance, 0.0)
                        spend = avail if (cfg.sweep_idle_cash and target_cash_w <= 1e-6) else min(avail, total_buy_req)
                        scale = spend / total_buy_req if total_buy_req > 0 else 0.0
                        for a, buy_rmb in buys:
                            actual_amt = buy_rmb * scale
                            px = float(prices.at[d, a])
                            if actual_amt > 1.0 and np.isfinite(px) and px > 0:
                                sh = actual_amt / px
                                lots[a].append([d, sh])
                                cash_balance -= actual_amt
                                total_turnover_rmb += actual_amt
                                trades.append(
                                    {
                                        "date": d,
                                        "asset": a,
                                        "action": "BUY",
                                        "amount": actual_amt,
                                        "price": px,
                                        "shares": sh,
                                        "fee": 0.0,
                                        "penalty_7d": False,
                                    }
                                )
                    else:
                        # 先用现有 cash_balance 当日买，不足部分等待卖出回款经过 transit_days 后买入
                        imm_avail = max(cash_balance, 0.0)
                        imm_use = min(imm_avail, total_buy_req)
                        deferred_need = max(total_buy_req - imm_use, 0.0)
                        if cfg.sweep_idle_cash and target_cash_w <= 1e-6:
                            deferred_funded = proceeds_from_sells
                        else:
                            deferred_funded = min(deferred_need, proceeds_from_sells)
                        leftover_sell_cash = proceeds_from_sells - deferred_funded

                        # 立即用余额宝现金买入部分
                        if imm_use > 1.0:
                            scale_imm = imm_use / total_buy_req
                            for a, buy_rmb in buys:
                                actual_amt = buy_rmb * scale_imm
                                px = float(prices.at[d, a])
                                if actual_amt > 1.0 and np.isfinite(px) and px > 0:
                                    sh = actual_amt / px
                                    lots[a].append([d, sh])
                                    cash_balance -= actual_amt
                                    total_turnover_rmb += actual_amt
                                    trades.append(
                                        {
                                            "date": d,
                                            "asset": a,
                                            "action": "BUY",
                                            "amount": actual_amt,
                                            "price": px,
                                            "shares": sh,
                                            "fee": 0.0,
                                            "penalty_7d": False,
                                        }
                                    )

                        # 卖出回款中用于买新基的部分进入在途队列
                        if deferred_funded > 1.0:
                            exec_i = sim_i + cfg.transit_days
                            if exec_i < len(sim_dates):
                                transit_cash += deferred_funded
                                scale_def = deferred_funded / total_buy_req
                                for a, buy_rmb in buys:
                                    amt = buy_rmb * scale_def
                                    if amt > 1.0:
                                        pending_buys.append((exec_i, a, amt))
                            else:
                                cash_balance += deferred_funded

                        # 多余卖出回款留存余额宝
                        cash_balance += leftover_sell_cash
                else:
                    cash_balance += proceeds_from_sells

        # 4) 收盘估值记录
        tot_end, vals_end = portfolio_value(d)
        nav_records.append(tot_end)
        w_rec = {k: (v / tot_end if tot_end > 0 else 0.0) for k, v in vals_end.items()}
        weight_records.append(w_rec)

    nav_series = pd.Series(nav_records, index=sim_dates, name=cfg.name)
    w_df = pd.DataFrame(weight_records, index=sim_dates).fillna(0.0)
    trade_df = pd.DataFrame(trades)

    avg_nav = float(nav_series.mean())
    total_turnover = (total_turnover_rmb / 2.0) / avg_nav if avg_nav > 0 else 0.0
    safe_col = cfg.safe_asset
    avg_safe_w = float(w_df[safe_col].mean()) if safe_col in w_df.columns else 0.0

    return BacktestResult(
        config=cfg,
        nav=nav_series,
        weights_history=w_df,
        trade_log=trade_df,
        total_trades=len(trades),
        total_turnover=total_turnover,
        penalty_7d_count=penalty_7d_count,
        total_redemption_fees=total_redemption_fees,
        avg_safe_weight=avg_safe_w,
    )


def compute_metrics(nav: pd.Series, rf_series: Optional[pd.Series] = None) -> Dict[str, float]:
    """计算标准绩效指标：年化收益、年化波动、最大回撤、夏普比率、卡玛比率、总收益、期末金额。"""
    nav = nav.dropna()
    if len(nav) < 2:
        return {}
    n_days = (nav.index[-1] - nav.index[0]).days
    years = max(n_days / 365.25, 1e-6)
    total_ret = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    cagr = float((nav.iloc[-1] / nav.iloc[0]) ** (1.0 / years) - 1.0)

    daily_ret = nav.pct_change().dropna()
    ann_vol = float(daily_ret.std(ddof=1) * np.sqrt(252.0))

    if rf_series is not None:
        rf_aligned = rf_series.reindex(nav.index).ffill().bfill()
        rf_ret = rf_aligned.pct_change().dropna()
        excess = daily_ret - rf_ret.reindex(daily_ret.index).fillna(0.0)
        sharpe = float((excess.mean() / excess.std(ddof=1)) * np.sqrt(252.0)) if excess.std(ddof=1) > 0 else 0.0
    else:
        sharpe = float((daily_ret.mean() / daily_ret.std(ddof=1)) * np.sqrt(252.0)) if daily_ret.std(ddof=1) > 0 else 0.0

    running_max = nav.cummax()
    dd = nav / running_max - 1.0
    mdd = float(dd.min())
    calmar = cagr / abs(mdd) if abs(mdd) > 1e-9 else 0.0

    return {
        "years": years,
        "total_ret": total_ret,
        "cagr": cagr,
        "ann_vol": ann_vol,
        "mdd": mdd,
        "sharpe": sharpe,
        "calmar": calmar,
        "end_val": float(nav.iloc[-1]),
    }

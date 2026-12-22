"""
阶段 2.3：模型优化（税前口径）——组合波动率上限 + 权益合计上限

防过拟合的做法：
1. 选参规则事先固定：只看 2013-2019，在平均最大回撤不超过 15% 的方案中取年化最高者；2020-2026 只用于验证。
2. 每个方案都取 10 组调仓日偏移的平均值，避免挑中幸运日期。
3. 滚动样本外：每年只用此前数据重新选参，拼接出 2018-2026 的样本外净值。
4. 冲击重放：把 2015-06-12~07-08 的各资产跌幅套到历史每一天的仓位上，暴露"没赶上但可能发生"的损失。

搜索使用按调仓段向量化的快速模拟器（与 src/engine.py 的一致性由 tests/test_engine.py 保证），
最终方案再用正式引擎复核。下单规则与实盘 CLI/PWA 一致（sweep_idle_cash=False）。

运行：uv run python -m src.research_optimize   （约 1 分钟）
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, replace
from functools import lru_cache
from multiprocessing import Pool
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

from src.engine import StrategyConfig, build_rebalance_schedule, compute_metrics, run_backtest
from src.research_compare import LONG_START, PROC_DIR, load_data

ASSETS = ["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"]
EQUITY = ("CHINEXT", "DIV_LOWVOL")
N_EQ, BOND = len(EQUITY), ASSETS.index("LONG_BOND")
OFFSETS = range(10)
DESIGN_END, VALID_START = "2019-12-31", "2020-01-01"
MAX_DESIGN_DD = -0.15

PRICES, CASH = load_data()
P, C, DATES = PRICES[ASSETS].values, CASH.values, PRICES.index
RETS = np.vstack([np.zeros(len(ASSETS)), P[1:] / P[:-1] - 1.0])
START = int(np.searchsorted(DATES, pd.Timestamp(LONG_START)))


@dataclass(frozen=True)
class Params:
    top_k: int = 2
    vol_floor: float = 0.05
    vol_target: Optional[float] = None
    vol_target_windows: Tuple[int, ...] = (20,)  # 多个窗口时取较大的波动率
    momentum_windows: Tuple[int, ...] = (63, 126, 252)
    equity_cap: Optional[float] = None

    def engine_config(self, name: str, **overrides) -> StrategyConfig:
        kw = dict(
            top_k=self.top_k,
            vol_floor=self.vol_floor,
            vol_target=self.vol_target,
            vol_target_window=self.vol_target_windows[0],
            momentum_windows=self.momentum_windows,
            group_cap=self.equity_cap,
            group_cap_assets=EQUITY,
            overflow_asset="LONG_BOND",
            sweep_idle_cash=False,
        )
        return StrategyConfig(name, ASSETS, **{**kw, **overrides})


Model = Union[Params, Tuple[Params, ...]]  # 元组 = 等权混合

CN_A, CN_S = Params(top_k=2), Params(top_k=3)
CN_V12 = Params(top_k=2, vol_floor=0.08, vol_target=0.12, equity_cap=0.60)
CN_V08 = replace(CN_V12, vol_target=0.08)
FINALISTS: Dict[str, Model] = {"CN-A": CN_A, "CN-M": (CN_A, CN_S), "CN-Steady": CN_S, "CN-V12": CN_V12, "CN-V8": CN_V08}


# ---------------------------------------------------------------- 快速模拟器
@lru_cache(None)
def _momentum(windows: Tuple[int, ...]) -> np.ndarray:
    acc = np.zeros(P.shape)
    for w in windows:
        r = np.full(P.shape, np.nan)
        r[w:] = P[w:] / P[:-w] - 1.0
        acc += r
    return acc / len(windows)


@lru_cache(None)
def _vol60() -> np.ndarray:
    return pd.DataFrame(RETS).rolling(60).std().values * np.sqrt(252.0)


@lru_cache(None)
def _schedule(offset: int) -> Dict[int, int]:
    pos = {d: i for i, d in enumerate(DATES)}
    return {pos[d]: sid for d, sid in build_rebalance_schedule(DATES[START:], "dual_slice", offset).items()}


def slice_weights(i: int, model: Model) -> np.ndarray:
    """用截至第 i 日收盘的数据计算单切片目标权重（余量为现金）。"""
    if isinstance(model, tuple):
        return np.mean([slice_weights(i, m) for m in model], axis=0)
    mom, vol = _momentum(model.momentum_windows)[i], np.maximum(_vol60()[i], model.vol_floor)
    picks = [a for a in np.argsort(-(mom / vol))[: model.top_k] if mom[a] > 0]
    w = np.zeros(len(ASSETS))
    if len(picks) == 1:
        w[picks] = 0.5
    elif picks:
        w[picks] = (1.0 / vol[picks]) / (1.0 / vol[picks]).sum()

    freed, equity = 0.0, w[:N_EQ].sum()
    if model.equity_cap is not None and equity > model.equity_cap:
        w[:N_EQ] *= model.equity_cap / equity
        freed += equity - model.equity_cap
    if model.vol_target is not None:
        sigma = max(np.sqrt(w @ np.cov(RETS[i - q + 1 : i + 1].T) @ w * 252.0) for q in model.vol_target_windows)
        if sigma > model.vol_target:
            cut = w * (1.0 - model.vol_target / sigma)
            cut[BOND] = 0.0
            w -= cut
            freed += cut.sum()
    if mom[BOND] > 0:
        w[BOND] += freed
    return w


def simulate(model: Model, offset: int = 0, band: float = 0.05) -> Tuple[pd.Series, np.ndarray]:
    """T-1 信号与估值、T 日收盘成交、双切片、缓冲带。返回 (净值, 每日权重)。"""
    schedule, n = _schedule(offset), len(P)
    days = sorted(set(schedule) | {START})
    slices = [slice_weights(START - 1, model)] * 2
    shares, cash = np.zeros(len(ASSETS)), 200_000.0
    nav, weights = np.zeros(n - START), np.zeros((n - START, len(ASSETS)))
    for q, i in enumerate(days):
        if q > 0:
            cash *= C[i] / C[days[q - 1]]
            slices[schedule[i]] = slice_weights(i - 1, model)
        target = np.mean(slices, axis=0)
        held = shares * P[i - 1]
        total = held.sum() + cash
        diff = target - held / total
        if q == 0:
            trade = np.abs(diff) > 1e-4
        else:
            exits, entries = (target <= 1e-9) & (shares > 1e-10), (shares <= 1e-10) & (target > 1e-4)
            trade = exits | entries | (np.abs(diff) >= band)
        sold = np.where(target <= 1e-9, shares, np.minimum(-diff * total / P[i - 1], shares)) * (trade & (diff < 0))
        shares = shares - sold
        cash += (sold * P[i]).sum()
        want = diff * total * (trade & (diff > 0))
        if want.sum() > 1.0:
            spend = min(max(cash, 0.0), want.sum())
            shares = shares + want * spend / want.sum() / P[i]
            cash -= spend
        end = days[q + 1] if q + 1 < len(days) else n
        values = P[i:end] * shares
        nav[i - START : end - START] = values.sum(axis=1) + cash * C[i:end] / C[i]
        weights[i - START : end - START] = values / nav[i - START : end - START, None]
    return pd.Series(nav, index=DATES[START:]), weights


# ---------------------------------------------------------------- 评估
def _period_metrics(nav: pd.Series) -> Dict[str, float]:
    out = {}
    for tag, s, e in (("", None, None), ("设计期", None, DESIGN_END), ("验证期", VALID_START, None)):
        m = compute_metrics(nav.loc[s:e], rf_series=CASH)
        out.update({f"{tag}年化%": m["cagr"] * 100, f"{tag}回撤%": m["mdd"] * 100, f"{tag}夏普": m["sharpe"]})
    return out


def evaluate(model: Model) -> Dict[str, float]:
    """10 组调仓日偏移的平均表现。"""
    return pd.DataFrame([_period_metrics(simulate(model, o)[0]) for o in OFFSETS]).mean().to_dict()


def mean_daily_returns(model: Model) -> np.ndarray:
    return np.mean([simulate(model, o)[0].pct_change().fillna(0.0).values for o in OFFSETS], axis=0)


def shock_replay(model: Model) -> float:
    """2015 股灾跌幅套到历史任一天仓位上的最差损失（%）。"""
    shock = P[DATES.get_loc("2015-07-08")] / P[DATES.get_loc("2015-06-12")] - 1.0
    return min(float((simulate(model, o)[1] @ shock).min()) for o in OFFSETS) * 100


def build_grid() -> List[Params]:
    grid = []
    windows = ((63, 126, 252), (21, 63, 126, 252))
    for k, floor, target, mw in itertools.product((2, 3), (0.05, 0.08, 0.10, 0.12), (None, 0.08, 0.10, 0.12, 0.15), windows):
        for vw in ((20,), (60,), (20, 60)) if target else ((20,),):
            grid.append(Params(k, floor, target, vw, mw))
    return grid


def _engine_row(job: Tuple[str, Params, int, int]) -> Dict:
    name, params, offset, transit = job
    res = run_backtest(PRICES, CASH, params.engine_config(name, slice_offset=offset, transit_days=transit), LONG_START)
    m = compute_metrics(res.nav, rf_series=CASH)
    return {"方案": name, "偏移": offset, "在途天数": transit, "年化%": m["cagr"] * 100, "回撤%": m["mdd"] * 100, "夏普": m["sharpe"], "7天罚费次": res.penalty_7d_count}


def walk_forward(grid: Sequence[Params], daily: np.ndarray, years: range = range(2018, 2027)) -> np.ndarray:
    """每年初只用此前数据按同一规则选参，返回拼接后的样本外日收益。"""
    dates, out = DATES[START:], []
    for y in years:
        nav = np.cumprod(1.0 + daily[:, dates < f"{y}-01-01"], axis=1)
        dd = (nav / np.maximum.accumulate(nav, axis=1) - 1.0).min(axis=1)
        best = int(np.argmax(np.where(dd >= MAX_DESIGN_DD, nav[:, -1], -np.inf)))
        out.append(daily[best, dates.year == y])
    return np.concatenate(out)


def main() -> None:
    grid = build_grid()
    with Pool() as pool:
        table = pd.DataFrame(pool.map(evaluate, grid, chunksize=4))
        table.insert(0, "参数", [f"top{g.top_k} 下限{g.vol_floor:.0%} 上限{g.vol_target or 0:.0%} 波动窗{g.vol_target_windows} 动量{g.momentum_windows}" for g in grid])
        table = table.assign(合格=table["设计期回撤%"] >= MAX_DESIGN_DD * 100).sort_values(["合格", "设计期年化%"], ascending=False)
        print(f"\n=== 1. 网格 {len(grid)} 组，按设计期 (2013-2019) 规则排序的前 8 名 ===")
        print(table.head(8).round(2).to_markdown(index=False))

        final = pd.DataFrame(pool.map(evaluate, FINALISTS.values()), index=pd.Index(FINALISTS, name="方案"))
        final["冲击重放最差%"] = pool.map(shock_replay, FINALISTS.values())
        print("\n=== 2. 最终候选（10 组调仓日平均；CN-V 在选参结果上再加权益合计上限 60%）===")
        print(final.round(2).to_markdown())

        singles = [g for g in grid if g.vol_target_windows == (20,)]
        daily = np.array(pool.map(mean_daily_returns, singles + list(FINALISTS.values()), chunksize=2))
        dates = DATES[START:]
        series = {"每年重新选参": walk_forward(singles, daily[: len(singles)])}
        series.update({k: r[dates >= "2018-01-01"] for k, r in zip(FINALISTS, daily[len(singles) :])})
        wf = pd.DataFrame({k: compute_metrics(pd.Series(np.cumprod(1 + r), index=dates[dates >= "2018-01-01"]), CASH) for k, r in series.items()}).T
        print("\n=== 3. 滚动样本外 2018-2026 ===")
        print((wf[["cagr", "mdd"]] * 100).assign(sharpe=wf["sharpe"]).round(2).to_markdown())

        jobs = [(n, p, o, t) for n, p in (("CN-V12", CN_V12), ("CN-V8", CN_V08)) for o, t in [(o, 0) for o in OFFSETS] + [(0, 1), (0, 2)]]
        engine = pd.DataFrame(pool.map(_engine_row, jobs))
        print("\n=== 4. 正式引擎复核（含 1/2 天资金在途）===")
        print(engine.round(2).to_markdown(index=False))

    table.round(3).to_csv(PROC_DIR / "optimize_grid.csv", index=False)
    final.round(3).to_csv(PROC_DIR / "optimize_final.csv")
    engine.round(3).to_csv(PROC_DIR / "optimize_engine_check.csv", index=False)


if __name__ == "__main__":
    main()

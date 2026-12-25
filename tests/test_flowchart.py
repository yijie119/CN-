"""A4 流程图：每个方案一张，规则、算例与回测指标须与模型一致。"""

import json
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest

from scripts.generate_flowchart_a4 import SCHEMES, out_png, render_html
from src.engine import StrategyConfig, compute_metrics, run_backtest

ROOT = Path(__file__).resolve().parents[1]
ASSETS4 = ["CHINEXT", "DIV_LOWVOL", "GOLD", "LONG_BOND"]


@pytest.fixture()
def signal() -> dict:
    return json.loads((ROOT / "docs" / "signal_latest.json").read_text(encoding="utf-8"))


def _text(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html.split("<body>")[1])


def test_every_selectable_scheme_has_its_own_flowchart(signal):
    page = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    options = set(re.findall(r'<option value="(\w+)"', page))
    assert options == set(signal["presets"]) == set(SCHEMES)
    for key in options:
        assert out_png(key).exists(), f"缺少 {key} 的流程图，请运行 scripts/generate_flowchart_a4.py"


def test_flowchart_rules_follow_the_model(signal):
    texts = {k: _text(render_html(k, signal)) for k in SCHEMES}
    for key, text in texts.items():
        assert f"方案 {SCHEMES[key]['name']} ·" in text
        assert signal["generated_at_cst"] in text
        assert ("max(RV60, 8%)" in text) == (key == "CN_V12")
        assert ("max(RV60, 5%)" in text) == (key != "CN_V12")
        assert ("组合波动率 ≤ 12%" in text) == (key == "CN_V12")
        assert ("③+ 两组合成" in text) == (key == "CN_M")
        assert ("009803" in text) == (key != "CN_B")
        for code, w in signal["presets"][key]["target_weights"].items():
            if w >= 0.0005:
                assert f"{w * 200_000:,.0f} 元" in text, (key, code)


def test_flowchart_blocks_orders_only_while_rebalance_navs_are_pending(signal):
    assert "暂勿按本图下单" not in render_html("CN_M", signal)

    signal["waiting_nav"] = True
    signal["calendar"]["is_exec_rebal_day"] = False
    assert "暂勿按本图下单" not in render_html("CN_M", signal)

    signal["calendar"]["is_exec_rebal_day"] = True
    html = render_html("CN_M", signal)
    assert "暂勿按本图下单" in html and "首次建仓</div>" not in html


def _engine_metrics(job: tuple[str, str]) -> tuple:
    from src.research_compare import load_data
    from src.research_optimize import CN_V12

    key, start = job
    a, s = StrategyConfig("A", ASSETS4, top_k=2), StrategyConfig("S", ASSETS4, top_k=3)
    cfg = {
        "CN_A": a,
        "CN_STEADY": s,
        "CN_M": StrategyConfig("M", ASSETS4, top_k=2, blend_sub_configs=[a, s]),
        "CN_V12": CN_V12.engine_config("V12"),
        "CN_B": StrategyConfig("B", ASSETS4[:3], top_k=2),
    }[key]
    prices, cash = load_data()
    res = run_backtest(prices, cash, cfg, start_date=start)
    m = compute_metrics(res.nav, cash)
    year_end = [res.nav.iloc[0], *res.nav.resample("YE").last()]
    return (
        (round(m["cagr"] * 100, 2), round(m["mdd"] * 100, 1), round(m["sharpe"], 2), round(m["end_val"] / 1e4, 1)),
        sum(b > a for a, b in zip(year_end, year_end[1:])),
        str((res.nav / res.nav.cummax()).idxmin().date())[:7],
        round(res.total_trades / m["years"]),
        res.penalty_7d_count,
    )


def test_flowchart_metrics_match_engine():
    """体检卡里的数字是写死的文案，这里用正式引擎重算，防止模型改了而图没改。"""
    from src.research_compare import LIVE_START, LONG_START

    with ProcessPoolExecutor() as pool:
        full = pool.map(_engine_metrics, [(k, LONG_START) for k in SCHEMES])
        live = pool.map(_engine_metrics, [(k, LIVE_START) for k in SCHEMES])
        for (key, sc), f, lv in zip(SCHEMES.items(), full, live):
            metrics, positive_years, worst_month, trades, penalties = f
            assert sc["full"] == pytest.approx(metrics, abs=0.006), key
            assert sc["live"] == pytest.approx(lv[0], abs=0.006), key
            assert sc["positive_years"] == positive_years, key
            assert sc["worst"].startswith(worst_month), key
            assert sc["trades"] == trades, key
            assert penalties == lv[4] == 0, key

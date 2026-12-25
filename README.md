# CN- · 中国股市版双切片全天候多资产双动量策略（蚂蚁财富 20 万 C 类）

本项目将经典「双切片多资产双动量」模型本土化移植至中国股市（**蚂蚁财富 / 支付宝 场外 C 类 ETF 联接基金，0 申购费、满 7 自然日 0 赎回费、不含跨境 QDII**），包含完整免费开源数据管道、13.8 年全周期回测与 6 轮红队审计、定稿手册、300 DPI 高清图谱及本地实盘 CLI 脚本。

## 核心定稿方案速览（20 万 RMB 起始，截至 `2026-11-30`）

- **全天候四件套（全部 7 天免赎回 C 类 + 余额宝兜底）**：
  - `004744` 易方达创业板 ETF 联接 C（易方达系）
  - `020603` 易方达中证红利低波 ETF 联接 C（易方达系）
  - `008702` 华夏黄金 ETF 联接 C（华夏系）
  - `009803` 易方达中债 7–10 年国开债指数 C（易方达系）
  - `000198` 余额宝（全负动量终极兜底）

| 策略 | 13.8年全周期 (`2013-02~2026-11`) | 近11年 (`2016~2026`) | 5.75年纯实盘 (`2021-03~2026-11`) | 7天罚费 |
| :--- | :---: | :---: | :---: | :---: |
| **方案 CN-M（均衡推荐 · 50%A+50%S）** | **+10.54%** (`79.9万`), MDD **`-22.3%`**, Sh **`0.86`** | **+9.75%**, MDD **`-9.7%`**, Sh **`0.97`** | **+12.71%** (`39.8万`), MDD **`-9.7%`**, Sh **`1.32`** | 0 次 |
| **方案 CN-A（进攻主推 · 4选2）** | **+10.88%** (`83.4万`), MDD `-34.8%`, Sh `0.72` | +10.68%, MDD `-12.6%`, Sh `0.90` | **+14.15%** (`42.8万`), MDD `-12.6%`, Sh `1.20` | 0 次 |
| **方案 CN-Steady（低波稳健 · 4选3）** | **+9.86%** (`73.4万`), MDD **`-11.6%`**, Sh **`0.96`** | +8.57%, MDD **`-8.2%`**, Sh **`0.97`** | **+10.38%** (`35.3万`), MDD **`-8.2%`**, Sh **`1.29`** | 0 次 |
| 参照：沪深 300 (`007339`) | +4.93% (`38.9万`), MDD `-43.7%`, Sh `0.22` | +3.41%, MDD `-40.4%` | -2.22% (`17.6万`), MDD `-36.1%` | 0 次 |

### 模型优化候选：CN-V（CN-V12 已可在网页中选用，默认仍为 CN-M）

在 CN-A（4 选 2）基础上改三处：波动率下限 5% → 8%；A 股权益（创业板 + 红利低波）单切片合计不超过 60%；组合 20 日年化波动率超过上限时等比例减仓，减下的部分转入国开债（其动量为负则转余额宝）。`CN-V12` / `CN-V8` 的波动率上限分别为 12% / 8%。

10 组调仓日平均，税前，2013-02 ~ 2026-11：

| 方案 | 年化 | 最大回撤 | 夏普 | 2020 年后年化 / 回撤 | 2015 股灾冲击重放最差 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| CN-A | 11.44% | -34.5% | 0.78 | 14.19% / -12.7% | -36.2% |
| CN-M | 10.53% | -21.9% | 0.86 | 12.13% / -9.9% | -34.9% |
| CN-Steady | 9.46% | -12.5% | 0.90 | 10.00% / -8.7% | -34.9% |
| **CN-V12** | **12.06%** | **-14.3%** | **1.03** | 13.44% / -11.2% | **-23.3%** |
| **CN-V8** | **10.77%** | **-10.3%** | **1.07** | 11.70% / -9.0% | **-21.3%** |

局限：参数按 2013–2019 选出，改进主要来自压住 2015 年股灾；2018–2026 滚动样本外的夏普（1.03）与原方案（1.02–1.05）基本持平。复现：`uv run python -m src.research_optimize`。

网页接入范围：手机实盘页的方案下拉框和 13.8 年回测图都可切换到 CN-V12，信号由 `scripts/update_cn_signal.py` 每日生成，测试会在每个历史调仓日核对它与回测引擎的权重一致。命令行 `src/signal_cn.py` 与调仓日通知尚未支持 CN-V12。

## 快速开始

```bash
# 安装依赖
uv sync

# 1. 拉取免费开源数据并执行重叠期追踪误差校准
uv run python src/data_fetch.py

# 2. 复现全量横评、6轮红队审计、7大历史危机压力测试与高清图谱
uv run python -m src.research_compare
uv run python -m src.research_redteam
uv run python -m src.generate_charts

# 3. 实盘信号 CLI（蚂蚁财富 20 万首次建仓试算 / 日常调仓）
uv run python src/signal_cn.py --mode M --cash 200000 --init   # 折中均衡 50%A+50%Steady
uv run python src/signal_cn.py --cash 200000 --init            # 进攻 4选2 版
uv run python src/signal_cn.py --mode S --cash 200000 --init   # 低波稳健 4选3 版

# 4. 生成手机 PWA 公开信号 JSON 与 A4 高清流程图
uv run python scripts/update_cn_signal.py
uv run python scripts/generate_flowchart_a4.py

# 5. 运行单元测试
uv run pytest -v
```

## 手机实盘 PWA & A4 高清流程图（GitHub Pages 自动部署）
- **手机实盘 PWA**：`https://yijie119.github.io/CN-/`（合并至 `main` 并在仓库 **Settings → Pages → Source** 选择 **`GitHub Actions`** 即可上线）
- **A4 流程图高清直链**：`https://yijie119.github.io/CN-/scheme_cn_logic_flowchart_a4_CN_M.png`（每个方案一张，把末尾的 `CN_M` 换成 `CN_A` / `CN_V12` / `CN_STEADY` / `CN_B`）
- **13.8 年交互式净值与持仓回测图**：`https://yijie119.github.io/CN-/backtest_preview.html`
- **自动更新机制**：`.github/workflows/daily_cn_signal.yml` 每个周一至周五 **07:30 CST**（及 **08:15 CST** 备份）自动拉取昨晚收盘复权净值、更新 `docs/signal_latest.json` 并重新部署 GitHub Pages；你的持仓、余额宝现金与 FIFO 7 天批次仅存在本机浏览器，或你自愿开启同步后的 Secret Gist（不公开列出，但未加密），绝不进入公开仓库。

## 文档与图谱
- 定稿手册：`reports/方案CN_蚂蚁财富20万双切片双动量策略定稿手册.md`
- 手机实盘 PWA 源码：`docs/index.html`、`docs/manifest.json`、`docs/icon.svg`、`docs/signal_latest.json`
- A4 算法与操作全流程图：`docs/scheme_cn_logic_flowchart_a4_<方案键>.png`（生成脚本：`scripts/generate_flowchart_a4.py`；规则参数读自 `scripts/update_cn_signal.py`，算例读自 `docs/signal_latest.json`，每次部署前自动重新生成）
- 需求基线：`docs/requirements.md`
- 高清回测图谱：`reports/charts/`
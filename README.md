<div align="center">

<a href="https://www.modelscope.cn/studios/huilinlv/ai-ecosystem-radar">
  <img src="docs/assets/banner.svg" alt="AI Ecosystem Radar — 自动追踪大模型调价、API 下线与开源框架更新" width="100%" />
</a>

<br />
<br />

[![Live Demo](https://img.shields.io/badge/在线体验-免登录直接试玩-226247?style=for-the-badge&logo=vercel&logoColor=d7f67c)](https://www.modelscope.cn/studios/huilinlv/ai-ecosystem-radar)
[![CI](https://github.com/lhhhhhl/ai-ecosystem-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/lhhhhhl/ai-ecosystem-radar/actions/workflows/ci.yml)
[![MCP Server](https://img.shields.io/badge/MCP%20Server-7%20Tools%20%7C%20Cursor%20%26%20Claude-1f6f54)](CHANGELOG.md)
[![GitHub Action](https://img.shields.io/badge/GitHub%20Action-Fork%20%E5%8D%B3%E7%94%A8%20%7C%20CI%20%E5%B7%A1%E6%A3%80-24292F?logo=githubactions&logoColor=white)](action.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/自动化测试-44%20项通过-2EA44F?logo=pytest&logoColor=white)](services/python-agent/tests)
[![Real-LLM Eval](https://img.shields.io/badge/真实模型评测-127%20样本%20%7C%200%20例编造-05998B)](BENCHMARK.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

<p>
  <a href="https://www.modelscope.cn/studios/huilinlv/ai-ecosystem-radar"><strong>🚀 在线体验</strong></a> ·
  <a href="#-界面预览">🖼️ 界面预览</a> ·
  <a href="#-mcp-接入与代码库体检v020-新增">🔌 MCP &amp; 代码体检</a> ·
  <a href="#-零服务器-fork-即用与-github-action-巡检v030-新增">🤖 Fork 即用 &amp; Action</a> ·
  <a href="#-真实模型对比测试">📊 对比实测</a> ·
  <a href="#-抓外网踩过的真坑">🛠️ 真实踩坑</a> ·
  <a href="#-本地运行">⚡ 本地运行</a>
</p>

</div>

> [!TIP]
> **免登录直接试玩（不用装环境，也不用填 API Key）**：打开 **[魔搭创空间在线 Demo](https://www.modelscope.cn/studios/huilinlv/ai-ecosystem-radar)**，可以直接看到 DeepSeek 调价拆解、修改前后原文对比、各家模型月费用比价和评测面板。

---

## 📌 这是做什么的？

大模型厂商和开源框架几乎每周都在**调价、下线旧模型、改接口或修高危漏洞**，消息散在官网定价页、更新日志和 GitHub Release 里。人工挨个盯很耗时间；直接把网页全文丢给大模型处理，不仅每天要为大量页脚时间戳、排版微调白花 Token，还容易把价格或下线日期看错、编错。

**AI Ecosystem Radar** 自动盯住 **169 个主流官网与开源仓库**，把零散更新整理成一条条能直接落地的提醒：
1. **先用本地规则挡噪音**：页脚时间、网址跟踪参数、样式微调直接过滤，不花模型钱；
2. **大小模型分工解读**：小模型先挑出真正重要的变动，贵模型只负责细读，并合并多渠道重复消息；
3. **算清账 + 留原文证据**：自动算出业务每月省/多花多少钱，分别写好**研发、产品、运营**要做的事，每条数字都能回查原文。

### 实测数据（全部可在本地一键复现）

| 大家最关心的指标 | 实测结果 | 数据来源 |
|---|---|---|
| **贵模型调用减少** | **`-64.55%`**（从 `189` 次降到 `67` 次，总花费 **`-14.59%`**） | 阿里云百炼 `qwen-flash` + `qwen4-max` 四组实测 ([BENCHMARK.md](BENCHMARK.md)) |
| **本地规则拦掉的噪音** | **`81.0%`**（标准题集 **`88.5%`**），重要更新 **`0` 漏报** | 127 条样本实测，拦截阶段不花 Token ([eval/ablation_report.json](eval/ablation_report.json)) |
| **识别准确度与防编造** | **F1 `98.57%`** · 召回 **`100%`** · 分级 **`100%`** · **`0` 例编造** | 价格、下线日期、版本号全部对照原文核查 |
| **真实外网抓取与测试** | 覆盖 **`169`** 个信源 · **`44/44`** 项测试通过 · 揪出并修复 **`7`** 个空壳页面 | 连续 7 天实抓 53 个外网网站记录 ([docs/LIVE_BAD_CASES.md](docs/LIVE_BAD_CASES.md)) |

---

## 🖼️ 界面预览

### 1. 主工作台：优先队列、月费用变化与三角色行动建议
自动筛出跟自己技术栈相关的更新，算出每月省/多花多少钱，同屏列出 **研发、产品、运营** 各自要处理的事，并支持一键复制迁移工单：

![主工作台：优先队列与三角色建议](docs/screenshots/workbench-overview.png)

### 2. 修改前后原文对比与历史记录（防模型瞎编）
每条结论下面都附带**旧版本 vs 新版本单元格高亮对比**和历史调价时间线，点一下就能核对原文依据：

![修改前后原文对比与历史记录](docs/screenshots/tri-perspective-detail.png)

### 3. 全网模型横向比价与月费用试算
选好当前在用的模型、填上每月的输入/输出 Token 和缓存命中率，立刻对比换用其他模型每月能省多少钱：

![全网模型横向比价与月费用试算](docs/screenshots/finops-compare.png)

<details>
<summary><strong>🔍 展开查看：准确度评测台与过滤阈值对比界面</strong></summary>
<br />

![准确度评测台界面](docs/screenshots/eval-dashboard.png)

</details>

---

## 🔌 MCP 接入与代码库体检（v0.2.0 新增）

除了打开网页看看板，现在可以直接把雷达作为 **MCP Server** 接进 **Cursor / Claude Desktop / Claude Code**，或在命令行跑一行 `radar-audit`，直接扫出你代码仓库里写死的旧模型和 AI 依赖包，定位到 `文件:行号`，标出下线倒计时和同档位省钱替代方案（详见 [CHANGELOG.md](CHANGELOG.md)）。

### 1. 一键体检本地代码仓库（支持接入 CI 门禁）

```bash
# 扫描当前仓库里的模型 ID 与 AI SDK 依赖，输出 Markdown 风险报告
radar-audit .

# 接入 CI：非测试代码中检出即将下线的模型时返回非 0 退出码
radar-audit . --fail-on-critical
```

### 2. 接入 Cursor / Claude Desktop / Claude Code（标准 stdio MCP）

在客户端的 MCP 配置文件中加入以下几行即可直接对话调用（无需额外起 Web 服务，零新增第三方依赖）：

```json
{
  "mcpServers": {
    "ai-ecosystem-radar": {
      "command": "python",
      "args": ["-m", "radar_agent.mcp", "--db", "data/radar_local.db"]
    }
  }
}
```

### 内置 7 个 MCP 工具

| 工具名 | 能直接帮 Coding Agent 做什么 |
|---|---|
| `scan_repo_models` | 扫指定代码库里的模型名（含日期快照别名）和 SDK 依赖，标出 `文件:行号` 下线风险与省钱替代 |
| `research_ai_decision` | 运行多步 ReAct 调研 Agent（混合检索 + 比价 + 下线检查 + 历史时间线 + 防编造核查），输出完整决策与调用轨迹 |
| `check_model_deprecations` | 查即将下线的模型、剩余天数、红黄绿风险灯与迁移建议 |
| `compare_model_pricing` | 按月输入/输出 Token 和缓存命中率，横向比价算清换模型每月省多少钱 |
| `get_recent_ecosystem_events` | 按紧急级别、分类或关键词检索最新调价、下线和破坏性更新 |
| `ask_radar_kb` | 用自然语言查模型价格、历史变动和公告，返回带原文引用的回答 |
| `verify_fact_grounding` | 对照原文核查总结里的价格、日期和版本号，防止模型编造 |

---

## 🤖 零服务器 Fork 即用与 GitHub Action 巡检（v0.3.0 新增）

不想买服务器、也不想自己维护 Docker？`v0.3.0` 提供两种直接依托 GitHub Actions 的免费用法：

### 1. Fork 本仓库，30 秒免费开启每日定时简报
1. 点击右上角 **Fork** 本仓库到你的账号；
2. 按自己团队在用的模型修改 [configs/radar_watch.yaml](configs/radar_watch.yaml)（选厂商、模型和月用量）；
3. （可选）在仓库 `Settings → Secrets and variables → Actions` 填入 `FEISHU_WEBHOOK_URL`（或钉钉/邮件和可选的 `LLM_API_KEY`）；
4. 到仓库 **Actions** 页启用 **`Zero-Server Daily AI Radar Digest`**（[.github/workflows/scheduled-digest.yml](.github/workflows/scheduled-digest.yml)）：每天北京时间 09:00 自动抓取、缓存历史快照做跨天对比、输出 Markdown + 单文件 HTML 日报并自动推送。

### 2. 在你自己的项目里接入「AI 依赖巡检 GitHub Action」
把下面几行加到任意项目的 `.github/workflows/ai-audit.yml` 里，每次提 PR 或每周定时自动扫仓库里的旧模型和 AI 依赖，发现即将下线的模型时直接把体检表写进 Job Summary、卡住 CI，或自动创建/更新一条防重复的 GitHub Issue（定义见 [action.yml](action.yml)）：

```yaml
name: Weekly AI Model & SDK Audit
on:
  schedule:
    - cron: "0 2 * * 1"   # 每周一上午 10:00（北京时间）巡检一次
  workflow_dispatch:

permissions:
  contents: read
  issues: write           # 仅开启 create-issue 时需要

jobs:
  audit:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: lhhhhhl/ai-ecosystem-radar@v0.3.0
        with:
          repo-path: "."
          exclude-tests: "true"
          fail-on-critical: "false"
          create-issue: "true"
```

---

## ✨ 核心做法

### 1. 抓 169 个官网和仓库，遇到反爬和空页面能自己处理
- 内置 **169 个常用源**（52 个默认开启 + 8 个按方向拆的扩展包）和 **300+ 模型价格表**，涵盖 OpenAI、Anthropic、DeepSeek、Google、阿里百炼、vLLM、LangGraph、LiteLLM、Dify、MCP 等。
- 按域名限速，支持 HTTP `ETag / 304` 省流量；遇到官网 403 反爬或 GitHub 60 次/小时限流时，自动切到官方 Release Atom 源。
- 实抓时踩过“返回 HTTP 200 但页面靠 JS 渲染、抓下来是空壳”的坑，现在会主动检测正文是否为空，异常直接告警而不是假装抓取成功。

### 2. 能用代码挡掉的噪音，绝不花钱调模型
- 在调任何大模型前，先用纯代码去掉页脚时间、构建编号、URL 跟踪参数和纯空格/格式改动，再做表格单元格对比和 **64 位 SimHash** 近似去重。
- 专门加了**数字/价格/版本号保护**：避免把 `$0.27 → $0.14` 这种字数很少但很关键的调价当成拼写微调滤掉，实测挡掉 **`81.0%`** 噪音且重要更新 **`0` 漏报**。

### 3. 小模型初筛 + 贵模型细读，没填 Key 也能跑
- **两级分工**：便宜、快的小模型先判断是不是噪音、属于哪个紧急级别；只有真更新才交给强模型生成研发/产品/运营建议，把贵模型调用从 `189` 次压到 `67` 次（**`-64.55%`**）。
- **合并重复消息 + 记住历史**：72 小时内把官网、公告、GitHub 说的同一件事合成一条，并自动带上这家厂商以前的调价记录做对照。
- **不依赖 Key 也能用**：没配 `LLM_API_KEY` 或上游 API 报错时，自动切回本地规则模式（中位耗时 `0.7ms`），跑测试和演示都不受影响。

### 4. 直接算账、排期、搜代码，并对数字做原文核查
- **三种算账方式**：可以按当前月花费反推用量，也可以调缓存命中率/长文本/批量请求滑块，或者直接导入账单 CSV。
- **帮研发省事**：汇总模型下线倒计时日历，支持一键生成迁移工单和代码库排查命令（`rg`），并支持按角色发飞书、钉钉或邮件提醒。
- **防模型瞎编**：单独写了一层事实核查器，检查模型输出里的价格、截止日期和版本号是不是都能在原文里找到（127 条实测 **`0` 例编造**）；用户标错的案例也能回流评测集，用来重新挑更合适的过滤阈值。

---

## 🏗️ 流程图与技术取舍

```mermaid
flowchart TD
    S0["1. 定时抓取 (169 个官网/仓库 · 304 省流 · 限流切 Atom · 空壳检测)"]
    S1["2. 本地规则过滤 (去页脚与参数 · 表格单元格对比 · 64 位 SimHash)"]
    S2A["3. 小模型初筛 (判断是噪音，还是紧急 / 重要 / 一般)"]
    S2B["4. 72 小时合并重复消息 + 关联历史记录"]
    S2C["5. 贵模型细读 (拆研发 / 产品 / 运营建议 + 绑定原文对比)"]
    S3A["费用试算 · 同类比价 · 下线倒计时"]
    S3B["飞书 / 钉钉 / 邮件提醒 · 迁移工单与代码搜索命令"]
    S4["离线评测 + 原文数字核查 + 误报反馈调参"]

    S0 --> S1
    S1 -- "无关改动直接挡掉 (0 Token)" --> Drop["记录过滤日志"]
    S1 -- "真实变动" --> S2A
    S2A -- "语义噪音" --> Drop
    S2A -- "有效更新" --> S2B
    S2B --> S2C
    S2C --> S3A
    S2C --> S3B
    S2C -. "人工纠错与真实难例回流" .-> S4
    S4 -. "更新过滤阈值" .-> S1
```

### 为什么这么做？（几个关键取舍）

| 遇到的问题 | 我们的做法 | 为什么不用更简单的办法？ |
|---|---|---|
| **网页每次抓都有小变动** | 先用纯代码规则 + 表格对比 + SimHash 过滤 | 全丢给大模型既费钱又慢，还容易被页脚“2 分钟前更新”干扰判断 |
| **大模型又贵又容易撞限流** | 小模型初筛 + 贵模型只读有效更新 | 全用贵模型调用次数多出 `2.8` 倍，高并发容易触发限流 |
| **大模型偶尔会编造价格或日期** | 单独写核查逻辑，逐个核对价格、日期、版本号是否在原文出现 | 只在提示词里写“不要编造”没法保证稳定，也没法跑自动化测试 |
| **部署太重没人愿意试用** | 本地 SQLite 一条命令能跑；上生产再切 Docker (PostgreSQL + Redis) | 一上来就强依赖一堆中间件，开发调试、跑评测和挂在线 Demo 都很麻烦 |

---

## 📊 真实模型对比测试

为了确认这套拆法是不是真的省钱又好用，我整理了 **127 条测试样本**（`112` 条标准标注样本 [eval/golden_dataset.jsonl](eval/golden_dataset.jsonl) + `15` 条从真实外网抓出来的难题 [eval/real_world_hard_cases.jsonl](eval/real_world_hard_cases.jsonl)），用阿里云百炼真实接口（`qwen-flash` + `qwen4-max`）跑了 4 组对比：

![4 组方案真实模型对比实测](docs/assets/ablation-benchmark.svg)

| 方案 | 规则滤掉噪音 (漏报) | 贵模型调用 | 查准 / 查全 / **F1** | 分级准确度 | 真实总花费 | 原文核查 |
|---|---:|---:|---:|---:|---:|---:|
| ① 只跑本地规则（不用大模型） | `81.0%` (`0`) | `0` 次 | `100.0%` / `100.0%` / **`100.00%`** | `97.1%` | `$0.0000` (`0.7ms`) | `100%` (`0` 例编造) |
| ② 对照组（不过滤 + 全用贵模型） | 未开启 | `189` 次 | `100.0%` / `98.6%` / **`99.27%`** | `98.5%` | `$0.1337` (`150.2K` tok) | `100%` (`0` 例编造) |
| ③ 先规则过滤 + 全用贵模型 | `81.0%` (`0`) | `141` 次 (`-25.4%`) | `100.0%` / `98.6%` / **`99.27%`** | `98.5%` | `$0.1284` (`-3.99%`) | `100%` (`0` 例编造) |
| **④ 完整方案（规则 + 大小模型分工）** | **`81.0%` (`0`)** | **`67` 次 (`-64.55%`)** | **`97.2%` / `100.0%` / `98.57%`** | **`100.0%`** | **`$0.1142` (`-14.59%`)** | **`100%` (`0` 例编造)** |

> 每组详细的耗时、Token 数、以及具体错分了哪两条样本，见 **[BENCHMARK.md](BENCHMARK.md)** 和原始结果 **[eval/ablation_report.json](eval/ablation_report.json)**。

### 混合检索与多步 ReAct Agent 评测（v0.4.0 新增，20 题对照）

针对复杂选型与同义词查询（[eval/rag_eval_dataset.jsonl](eval/rag_eval_dataset.jsonl)），对比单路 BM25、单路向量检索与 **BM25 + 向量 RRF 混合检索**，并验证多步 ReAct Agent 的工具调用与防编造核查（结果见 [eval/rag_eval_report.json](eval/rag_eval_report.json)）：

| 检索方式 / 模块 | Hit@1（首条即中） | Recall@5 | MRR@5 | 说明 |
|---|---:|---:|---:|---|
| 仅 BM25 词法检索 | `90.0%` | `100.0%` | `0.9500` | 精确模型名与版本号很准，但中英文同义表述略弱 |
| 仅向量余弦检索 | `90.0%` | `100.0%` | `0.9375` | 语义泛化好，但精确型号排序略逊 |
| **Hybrid RRF（BM25 + 向量融合）** | **`95.0%` (`+5.0pp`)** | **`100.0%`** | **`0.9750`** | 兼顾精确型号命中与中文同义问法 |
| **多步 ReAct 调研 Agent** | 工具召回 **`100.0%`** | 平均 **`2.60` 步** | 原文核查 **`100.0%`** | 强制末步核对价格/日期/版本号，**`0` 例编造**，前端展示完整 Tool Trace |

---

## 🛠️ 抓外网踩过的真坑

在 `2026-12-02 ~ 2026-12-09` 连续实抓 **53 个外网网站**（存下 `124` 份快照、`115` 条真实事件）的过程中，碰到了 3 类典型问题，都已经修完并加进了回归测试（完整记录见 **[docs/LIVE_BAD_CASES.md](docs/LIVE_BAD_CASES.md)**）：

| 碰到的真实问题 | 当时的现象 | 怎么修的 |
|---|---|---|
| **返回 200 但抓下来是空页面** | 智谱、月之暗面、混元定价页和 Windsurf 等 7 个页面靠前端 JS 渲染，直接抓返回 `HTTP 200` 但提取正文 `0` 字节，旧代码误以为抓取正常 | 在 `collector.py` 加了空正文检查：收到 `200` 且原始 HTML ≥ 200 字节但正文为空时直接报错并提示降级 |
| **官网反爬与 GitHub 接口限流** | 官网遇到 Cloudflare 403 拦截；没配 `GITHUB_TOKEN` 时很容易撞 60 次/小时限流 | `8` 个官网自动切备用 RSS/Atom，`16` 个仓库限流后自动切 `github_atom`，配合 `HTTP 304` 减少重复拉取 |
| **真实网页里的奇怪误报** | OpenAI/Anthropic 状态页故障通告被当成新功能；GitHub Issue 模板、货币切换按钮漏过过滤；普通发版日志提到“废弃”二字被误标成紧急下线 | 补全噪音过滤规则、给服务故障单独归类，并把 5 条真实误报案例写进 `real_world_hard_cases.jsonl` 防以后再犯 |

---

## 🧰 技术栈

| 部分 | 用了什么 |
|---|---|
| **后端与接口** | Python 3.11+、Starlette、Uvicorn、Pydantic v2、HTTPX |
| **数据库与队列** | 本地/演示用 SQLite（免配置）；Docker 部署用 PostgreSQL 16 + Redis 7 |
| **大模型与评测** | OpenAI 兼容接口（已测阿里云百炼 Qwen / DeepSeek）+ 本地规则兜底 + 原文事实核查 |
| **前端页面** | 原生 HTML5 / CSS3 / JS（无构建步骤，打开即跑） |
| **测试与部署** | GitHub Actions 自动测试与 Composite Action、Pytest（44 项测试）、Docker Compose、BeautifulSoup4 |

---

## ⚡ 本地运行

### 方式 1：直接在线试玩（最快）
打开 **[魔搭创空间在线 Demo](https://www.modelscope.cn/studios/huilinlv/ai-ecosystem-radar)**，免登录即可体验。

### 方式 2：本地 Python 一键启动（SQLite，无需额外装数据库）

```bash
# 1. 安装依赖（需要 Python 3.11+）
python -m pip install -e "./services/python-agent[dev]"

# 2. （可选）填入大模型 API Key；不填也能直接以 $0 本地规则模式完整运行
cp .env.example .env

# 3. 启动服务
python run_local.py --host 127.0.0.1 --port 8080
```

打开浏览器访问 `http://127.0.0.1:8080/`（加上环境变量 `RADAR_DEMO_MODE=true` 就是和线上一样的只读演示模式）。

### 方式 3：Docker Compose 启动（带 PostgreSQL + Redis）

```bash
cp .env.example .env
docker compose up -d --build
# 页面: http://localhost:8080/  |  健康检查: http://localhost:8080/healthz
```

### 运行测试与复现对比实验

```bash
# 跑完 44 项单元和接口测试（含 MCP、代码库扫描、定时简报与多步 Agent）
PYTHONPATH=services/python-agent/src python -m pytest services/python-agent/tests -v

# 跑 20 题混合检索（BM25 vs 向量 vs RRF）与 ReAct Agent 评测
PYTHONPATH=services/python-agent/src python -m radar_agent.l4.rag_eval

# 离线试跑一次零服务器定时简报（输出 Markdown + 单文件 HTML 到 dist/digest/）
PYTHONPATH=services/python-agent/src python -m radar_agent.automation.digest_runner --offline --out-dir dist/digest

# 体检当前代码库的模型下线与费用风险
PYTHONPATH=services/python-agent/src python -m radar_agent.mcp.cli .

# 跑 112 条标准样本评测（本地规则基线）
PYTHONPATH=services/python-agent/src python -m radar_agent.l4.evaluator --tag l4-golden-v1

# 跑 4 组方案对比（--dry-run 为离线验证；配好 LLM_API_KEY 去掉 --dry-run 跑真实接口）
PYTHONPATH=services/python-agent/src python -m radar_agent.l4.ablation --dry-run
```

---

<details>
<summary><strong>📂 展开查看：项目目录结构</strong></summary>

```text
ai-ecosystem-radar/
├── .github/workflows/
│   ├── ci.yml                      # GitHub Actions 自动测试与评测配置
│   └── scheduled-digest.yml        # v0.3.0 Fork 即用零服务器每日定时简报工作流
├── action.yml                      # v0.3.0 可复用 GitHub Action（仓库旧模型巡检与自动提 Issue）
├── configs/
│   ├── sources.yaml                # 52 个默认开启的监控源
│   ├── source_packs.yaml           # 8 个按方向拆的扩展源包（合计 169 个不重复信源）
│   └── radar_watch.yaml            # Fork 用户关注栈与定时简报配置
├── docs/
│   ├── assets/                     # README 封面图、对比实测图和分享封面
│   ├── screenshots/                # 界面运行截图
│   └── LIVE_BAD_CASES.md           # 真实外网抓取排查与修复记录
├── eval/
│   ├── golden_dataset.jsonl        # 112 条标准标注测试样本
│   ├── real_world_hard_cases.jsonl # 15 条真实外网困难样本
│   ├── ablation_report.json        # 4 组对比实测原始数据
│   ├── rag_eval_dataset.jsonl      # v0.4.0 20 题混合检索与多步 Agent 评测集
│   └── rag_eval_report.json        # v0.4.0 混合检索与 Agent 评测实测结果
├── infra/postgres/init.sql         # PostgreSQL 建表脚本
├── services/python-agent/
│   ├── src/radar_agent/
│   │   ├── agent/                  # v0.4.0 BM25+向量 RRF 混合检索与多步 ReAct 调研 Agent
│   │   ├── automation/             # v0.3.0 零服务器定时简报与单文件 HTML 日报生成
│   │   ├── gateway/                # 网页抓取、费用试算、推送通知、API 网关与前端页面
│   │   ├── l1_mirror/              # 本地规则过滤、表格对比与 SimHash 去重
│   │   ├── l2/                     # 大小模型路由、72 小时合并重复消息与历史记录
│   │   ├── l4/                     # 离线评测、原文数字核查、RAG 评测与对比脚本
│   │   ├── mcp/                    # v0.2.0 MCP stdio 服务端（7 工具）、代码库扫描与 CLI
│   │   └── models/                 # 数据结构定义
│   └── tests/                      # 44 项单元、接口、MCP、自动化与 Agent 测试
├── app.py                          # 魔搭创空间启动入口
├── BENCHMARK.md                    # 4 组真实大模型对比报告
├── CHANGELOG.md                    # 版本更新日志（v0.1.0 ~ v0.4.0）
├── docker-compose.yml              # Docker 一键编排
├── Dockerfile                      # 公开演示镜像
├── LICENSE                         # MIT 协议
└── run_local.py                    # 本地一键启动脚本
```

</details>

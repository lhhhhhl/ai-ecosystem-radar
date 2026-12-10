# AI Ecosystem Radar

[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Framework: Starlette](https://img.shields.io/badge/Backend-Starlette%20%2B%20Uvicorn-05998B)](https://www.starlette.io/)
[![Docker Compose](https://img.shields.io/badge/Deploy-Docker%20Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yml)
[![Eval Benchmark](https://img.shields.io/badge/Eval-112%20Golden%20%2B%2015%20Hard%20Cases-2EA44F)](BENCHMARK.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **AI 生态异动归因与 FinOps 风控平台** —— 面向 AI 应用团队的模型/框架变更感知、成本影响测算与跨角色协同工作台。

---

## 1. 项目定位与核心痛点

大模型厂商、开源推理/Agent 框架与 AI 工具链处于高频周更甚至日更状态，工程团队在实际运维中长期面临四类问题：

1. **监测噪音极高**：官网文档页脚时间戳、构建 Hash、URL 追踪参数、格式微调与社区营销文案混杂在变更流中，人工巡检或全量丢给大模型处理都会造成极高的认知负担与 Token 浪费。
2. **暗中下线与破坏性变更风险**：模型弃用倒计时（Deprecation Sunset）、SDK Breaking Change、安全漏洞补丁往往分散在 Release Notes、GitHub Releases 与官网定价表，漏看一条就可能导致线上调用报错。
3. **API 调价与算力成本黑盒**：输入/输出调价、Prompt Caching 缓存命中折扣、长上下文阶梯定价变化后，团队很难第一时间换算出“我自己的业务账单每月会多花还是省多少钱”。
4. **跨部门信息断层**：研发关心兼容性与版本升级、产品关心能力替代与 ROI、运营关心用户侧公告与定价口径，原始英文更新日志无法直接转化为各角色可执行的决策建议。

**AI Ecosystem Radar** 通过「分层采集 → 零成本去噪 → 双模型三视角归因 → FinOps 测算与分群触达 → 离线评测飞轮」五层闭环，将杂乱的上游生态变更转化为可溯源、可量化、可协作的工程决策信号。

---

## 2. 核心特性与系统架构

### 系统数据流架构

```mermaid
flowchart TD
    L0["L0 分层采集与健康监控 (169 生态源 + 自定义订阅 / 304 省流 / Atom 与 Headless 降级)"]
    L1["L1 前置确定性零成本去噪 (模板与参数剥离 / 表格单元格 Diff / 64-bit SimHash)"]
    L2A["L2-1 轻量模型初筛路由 (P0 / P1 / P2 / Noise)"]
    L2B["L2-2 72h 跨源聚类去重 + 持久化时间线记忆"]
    L2C["L2-3 强模型三视角归因 (研发 / 产品 / 运营 + 原文 Diff 溯源锚点)"]
    L3A["FinOps 费用测算与同档位比价 + 下线倒计时"]
    L3B["飞书 / 钉钉 / 邮件分群推送 + 迁移工单与排查指令"]
    L4["L4 离线基准评测 + Grounding 幻觉校验 + 反馈飞轮寻优"]

    L0 --> L1
    L1 -- "无效噪声直接拦截 (0 Token)" --> Drop["归档过滤日志"]
    L1 -- "实质变更片段" --> L2A
    L2A -- "语义噪音" --> Drop
    L2A -- "有效信号" --> L2B
    L2B --> L2C
    L2C --> L3A
    L2C --> L3B
    L2C -. "人工反馈与生产 Bad Case 回流" .-> L4
    L4 -. "L1 阈值寻优热更新" .-> L1
```

### 核心模块亮点

- **分层信源覆盖与健康度可观测**：
  - 内置 **169 个生态源**（`52` 个默认高优源 + `8` 个按领域划分的专题扩展包），覆盖主流模型厂商、开源推理/Agent 框架（vLLM、LangGraph、LiteLLM、MCP、Dify 等）与 AI 产品；
  - 支持自定义网页 / GitHub 仓库订阅，自动识别并同步 **300+ 模型定价目录**（支持 LiteLLM `model_prices_and_context_window.json` 与 OpenRouter Models API）；
  - 采集层内置域名级并发限流、HTTP `ETag / If-Modified-Since` 304 条件请求、403/GitHub 限流自动降级 Atom，以及 **HTTP 200 SPA 空壳检测**与连续失败熔断统计。
- **前置确定性零成本去噪管线（L1）**：
  - 在不消耗任何 LLM Token 的前提下，先剥离时间线、版权、构建 Hash、UTM 参数与纯排版/错别字差异，结合 **64-bit SimHash** 近似去重与数字/价格敏感受保护规则，将绝大部分无效更新拦截在调用大模型之前。
- **跨渠道多源聚合 + 双模型路由 + 三视角溯源归因（L2）**：
  - 72 小时滑动窗口自动将同一事件在官网定价表、更新日志、GitHub Releases 的多条信息合并为一条 `CanonicalEvent`，并基于持久化时间线（`timeline_points`）输出历史对比上下文；
  - 采用「轻量模型初筛 + 强模型深度归因」架构（未配置 `LLM_API_KEY` 时可自动无缝降级为本地确定性规则引擎），输出**研发（R&D）/ 产品（PM）/ 运营（Ops）三视角**影响评估及原文前后对照高亮锚点。
- **FinOps 多模式费用测算、同档位比价与下线倒计时**：
  - 内置三模式成本测算引擎：**月花费反推**（例如按当前月预算与对话/Agent/RAG 负载比例反算 Token）、**缓存命中与长上下文/Batch 比例滑块调节**、**账单 CSV 一键导入**；
  - 结合模型目录提供**同档位替代模型横向比价**（如主力旗舰/轻量高并发/长推理场景）以及模型弃用下线日历（Deprecation Watchdog）。
- **轻量协作路由与闭环触达（L3 & L4）**：
  - 支持**研发 / 产品 / 运营**独立关注组订阅、飞书/钉钉签名 Webhook 分群推送、下线催办、事件认领状态流转及一键生成迁移工单/排查命令；
  - 配套 **Grounding 事实核查**（校验输出中的价格/日期/版本号是否均可回溯到原文）及人工反馈飞轮与阈值网格寻优。

---

## 3. 技术栈

| 层级 | 选型与说明 |
|---|---|
| **后端 API 与网关** | Python 3.11+、Starlette、Uvicorn、Pydantic v2、HTTPX |
| **存储与异步队列** | SQLite（零依赖开箱即用）/ PostgreSQL 16（Docker 生产化配置）、Redis 7 |
| **前端工作台** | 模块化原生 HTML5 / CSS3 / Vanilla JS（无重构建链路，支持响应式与 iframe 嵌入） |
| **AI 分析引擎** | OpenAI 兼容协议双模型路由（支持 DeepSeek、阿里云百炼 Qwen、OpenAI 等）+ 本地零成本启发式兜底 |
| **容器化与工程化** | Docker、Docker Compose、PyYAML、BeautifulSoup4、Pytest |

---

## 4. 核心评测表现（Eval Benchmarks）

在 **112 条人工标注基准评测集**（[eval/golden_dataset.jsonl](eval/golden_dataset.jsonl)，含 `60` 条真实信号 / `52` 条噪声干扰）上的自动化测试结果：

| 评测指标 | 基准评测表现 | 工程意义 |
|---|---:|---|
| **前置去噪噪音拦截率（L1）** | **88.5%**（重要变动 `0` 漏报） | 在 $0 Token 消耗下拦截近九成无效页面波动，无关键信号泄露 |
| **跨渠道重复信息去重率** | **≥ 91.7%**（当前基线实测 `100.0%`） | 官网/GitHub/博客多处同源通知自动折叠，避免重复告警与重复归因 |
| **单条有效异动 AI 分析成本** | **< $0.003**（较无去噪方案节省 **35.1%+**） | 仅对穿过 L1 且经初筛的有效变更触发深度三视角归因 |
| **端到端 Precision / Recall / F1** | **100.0% / 100.0% / 100.00%** | 精准区分技术性变更与非功能性干扰，保障告警信噪比 |
| **Grounding 幻觉校验通过率** | **100.0%** | 价格、日期、版本号等关键数值严格锚定原文摘录 |

> **扩展实测记录**：在引入外网生产爬虫抽样构建的 **127 样本全集**（112 基准 + 15 条真实外网困难样本）与 **阿里云百炼真实 API（`qwen-flash` + `qwen4-max`）四组消融实验**中，完整架构将强模型调用从 189 次降至 67 次（**-64.55%**）、Grounding 幻觉保持 `0` 例，详见 [BENCHMARK.md](BENCHMARK.md) 与真实爬虫 Bad Case 复盘 [docs/LIVE_BAD_CASES.md](docs/LIVE_BAD_CASES.md)。

---

## 5. 界面预览（Screenshots）

> 待补充高清运行截图，请将图片放入 [`docs/screenshots/`](docs/screenshots/) 目录即可生效：

### 主工作台：今日优先队列与异动收件箱
![主工作台监控看板](docs/screenshots/workbench-overview.png)

### 三视角影响归因与原文前后 Diff 溯源
![三视角归因详情](docs/screenshots/tri-perspective-detail.png)

### FinOps 三模式费用测算与同档位比价
![FinOps 费用测算页](docs/screenshots/finops-compare.png)

---

## 6. 快速开始（Quick Start）

### 环境要求
- **容器化部署**：Docker 与 Docker Compose v2
- **本地直连开发**：Python `3.11+`

### 1) 配置环境变量

```bash
cp .env.example .env
```

按需编辑 `.env`（若暂不填写 `LLM_API_KEY`，系统仍可在 **$0 本地启发式模式** 下完整运行所有功能与评测）：

```dotenv
# 示例：接入 DeepSeek 或阿里云百炼（OpenAI 兼容接口）
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=your_api_key_here
LLM_LIGHT_MODEL=deepseek-chat
LLM_STRONG_MODEL=deepseek-reasoner
```

### 2) 方式 A：Docker Compose 一键启动（含 PostgreSQL + Redis）

```bash
docker compose up -d --build
```

启动完成后访问：
- 主工作台：`http://localhost:8080/`
- 健康检查：`http://localhost:8080/healthz`

### 3) 方式 B：本地 SQLite 零依赖运行（推荐开发/演示）

```bash
python -m pip install -e "./services/python-agent[dev]"
python run_local.py --host 127.0.0.1 --port 8080
```

启动后访问 `http://127.0.0.1:8080/`（可选参数 `--db data/radar_local.db`；设置 `RADAR_DEMO_MODE=true` 可开启公开只读演示模式，用于简历作品集安全托管，详见 [app.py](app.py) 与根目录 [Dockerfile](Dockerfile)）。

### 4) 运行测试与评测

```bash
# 运行单元与集成回归测试
PYTHONPATH=services/python-agent/src python -m pytest services/python-agent/tests -v

# 运行 L4 112 条基准评测（离线规则基线）
PYTHONPATH=services/python-agent/src python -m radar_agent.l4.evaluator --tag l4-golden-v1

# 运行 4 组架构消融实验（加 --dry-run 离线验证；去掉 --dry-run 并设置 LLM_API_KEY 进行真实 API 消融）
PYTHONPATH=services/python-agent/src python -m radar_agent.l4.ablation --dry-run
```

---

## 7. 项目目录结构

```text
ai-ecosystem-radar/
├── configs/                        # 内置监控信源与专题包配置
│   ├── sources.yaml                # 52 个默认核心生态信源定义
│   └── source_packs.yaml           # 8 个扩展领域专题包（共含 169 个唯一信源）
├── docs/
│   ├── screenshots/                # README 界面预览截图存放目录
│   └── LIVE_BAD_CASES.md           # 真实外网采集审计与 Bad Case 修复记录
├── eval/                           # L4 黄金评测集、困难样本集与评估报告产出
│   ├── golden_dataset.jsonl        # 112 条标注基准评测样本
│   ├── real_world_hard_cases.jsonl # 15 条真实外网困难样本
│   └── ablation_report.json        # 4 组消融实验量化报告明细
├── infra/
│   └── postgres/init.sql           # PostgreSQL 初始化表结构
├── services/python-agent/
│   ├── pyproject.toml              # 包元信息与依赖声明
│   ├── Dockerfile                  # Docker Compose 服务端镜像定义
│   ├── src/radar_agent/
│   │   ├── gateway/                # L0 采集、L3 推送、FinOps 测算、Starlette 网关与静态前端
│   │   ├── l1_mirror/              # L1 零成本确定性 Diff 与 SimHash 去噪引擎
│   │   ├── l2/                     # L2 双模型路由、跨源聚类、时间线记忆与归因管线
│   │   ├── l4/                     # L4 基准评测、Grounding 核查、飞轮寻优与消融/采集审计工具
│   │   └── models/                 # Pydantic 数据模型定义
│   └── tests/                      # 网关 API、L1/L2/L4 单元测试与回归测试
├── .env.example                    # 环境变量配置模板（安全脱敏示例）
├── .gitignore                      # 忽略密钥、数据库、日志与本地临时产物
├── app.py                          # 云端公开演示入口（兼容 ModelScope Studio Gradio 容器）
├── BENCHMARK.md                    # L1/L2 真实大模型 4 组消融实验报告
├── docker-compose.yml              # Radar + PostgreSQL + Redis 一键编排
├── Dockerfile                      # 公开只读演示环境镜像（PORT=7860, RADAR_DEMO_MODE=true）
├── LICENSE                         # MIT 开源协议
├── README.md                       # 项目说明文档
├── requirements.txt                # 核心运行时依赖清单
└── run_local.py                    # 本地 SQLite 单命令启动入口
```

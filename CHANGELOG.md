# 更新日志（Changelog）

## [v0.4.0] - 2026-12-10

### 新增功能
- **混合检索（BM25 + 向量余弦 + RRF 融合）**：新增 `radar_agent.agent.hybrid_rag`，零新增依赖实现中英双语分词、Okapi BM25 词法检索 + 字符/概念子词 TF-IDF 余弦向量检索 + RRF 排名融合，支持同时返回每条引用的 BM25 与向量排名。
- **有界多步 ReAct 自主调研 Agent（最多 5 步）**：新增 `radar_agent.agent.research_agent`，支持原生 Function Calling 多步工具调用（未填 API Key 或演示模式自动切本地多步规划器），按需自主串联 `hybrid_search_kb`、`compare_model_costs`、`check_deprecations`、`get_vendor_timeline`，最后强制执行 `verify_answer_grounding` 防编造核查（真实模型模式支持检出未溯源数字后自动 1 轮自我纠错）。
- **全链路接入（前端 + API + MCP）**：
  - Web 工作台「比价与问答 → 有据问答」升级为多步调研 Agent，页面直接展示 **Agent 推理与工具调用轨迹（Tool Trace）**、**原文事实核查通过徽章**与混合检索排名；
  - 网关新增 `POST /api/v1/agent/research`（并向下兼容升级 `POST /api/v1/rag/ask`）；
  - MCP Server 升级至 `0.4.0` 并新增第 7 个工具 `research_ai_decision`。
- **检索与 Agent 离线基准评测**：新增 20 题多跳与同义词评测集 [eval/rag_eval_dataset.jsonl](eval/rag_eval_dataset.jsonl) 与 `radar-rag-eval` 脚本（输出 [eval/rag_eval_report.json](eval/rag_eval_report.json)）：
  - **Hybrid RRF** 实现 `Hit@1 = 95.0%`（较单路 BM25 / Vector 的 `90.0%` 提升 `+5.0pp`）、`Recall@5 = 100.0%`、`MRR@5 = 0.9750`；
  - **ReAct Agent** 实现 `Tool Recall = 100.0%`、原文事实核查 `100.0%`（`0` 例编造）。

### 质量与测试
- 新增 `tests/test_v04_hybrid_agent.py`，覆盖双路混合检索、4 步多跳 ReAct 轨迹与核查、网关接口、MCP 新工具及评测质量门禁，总自动化测试增至 **44 项**。

---

## [v0.3.0] - 2026-12-10

### 新增功能
- **零服务器「Fork 即用」定时简报模式**：
  - 新增 [configs/radar_watch.yaml](configs/radar_watch.yaml) 极简关注栈配置（Fork 用户修改模型/框架与月用量即可生效）；
  - 新增 `radar_agent.automation.digest_runner`（命令行入口 `radar-digest`），支持定时采集、自动输出 Markdown 简报 + 零外部依赖单文件 HTML 日报（可直接发布 GitHub Pages）+ 结构化 `summary.json`，自动写入 `$GITHUB_STEP_SUMMARY` 并在配置了飞书/钉钉/邮件 Secret 时自动推送；
  - 新增 [.github/workflows/scheduled-digest.yml](.github/workflows/scheduled-digest.yml)，利用 `actions/cache` 跨天持久化 SQLite 快照，无需买服务器即可每天北京时间 09:00 自动运行。
- **可复用 GitHub Action（仓库 AI 模型与依赖自动巡检）**：
  - 根目录新增 [action.yml](action.yml)（Composite Action），其他开发者用 4 行 YAML 即可接入 `lhhhhhl/ai-ecosystem-radar@v0.3.0`；
  - 支持将体检报告写入 Job Summary、配置 `fail-on-critical` 卡住含下线旧模型的 PR，以及开启 `create-issue` 在检出高危下线模型时自动创建或更新去重 GitHub Issue；
  - 增强 `radar-audit` CLI，新增 `--markdown-out`、`--json-out`、`--write-step-summary` 与 `--github-output` 指标导出参数。

### 质量与测试
- 新增 `tests/test_v03_automation.py`，覆盖关注栈配置加载、零服务器简报 Markdown/HTML/JSON/StepSummary 产出、`radar-audit` Actions 输出格式及 YAML 合法性校验，总自动化测试增至 **40 项**。

---

## [v0.2.0] - 2026-12-10

### 新增功能
- **内置 MCP Server（零新增依赖，标准 JSON-RPC 2.0 stdio 协议）**：新增 `radar_agent.mcp` 模块（命令行入口 `radar-mcp` / `python -m radar_agent.mcp`），可直接接入 Cursor、Claude Desktop、Claude Code 等客户端。
  - 提供 **6 个工具**：`scan_repo_models`（代码库模型与依赖体检）、`check_model_deprecations`（下线倒计时查询）、`compare_model_pricing`（月度比价测算）、`get_recent_ecosystem_events`（最新生态变更检索）、`ask_radar_kb`（带原文引用的知识库问答）、`verify_fact_grounding`（价格/日期/版本号事实核查）。
  - 提供 **3 个 MCP Resources**（`radar://deprecations`、`radar://catalog`、`radar://events/recent`）及 **1 个 Prompt 模板**（`audit_my_ai_stack`）。
- **代码库模型与 AI SDK 风险体检器（`radar-audit`）**：
  - 扫描本地代码仓库中的大模型 ID（自动归并日期快照与历史别名，如 `gpt-4-turbo-preview`、`claude-3-5-sonnet-20241022`）及 `requirements.txt` / `pyproject.toml` / `package.json` 中的 AI SDK 依赖；
  - 输出精确到 `文件:行号` 的 Markdown / JSON 风险报告，标注下线截止时间、关联破坏性动态及同档位月度省钱替代方案；
  - 支持 `--fail-on-critical` 参数（非测试代码中检出即将下线的模型时返回退出码 `2`，可直接接入 CI 门禁）。
- **本地网关接口**：新增 `POST /api/v1/audit/repo`（仅本地模式可用，公开只读 Demo 模式自动禁用以保障安全）。

### 质量与测试
- 新增 `tests/test_mcp_and_audit.py`，覆盖代码库扫描边界条件、MCP 协议全套 6 工具 + 3 资源 + 1 提示词、真实子进程 stdio 通信、CLI 退出码及网关权限隔离，总自动化测试增至 **37 项**。

---

## [v0.1.0] - 2026-12-10

- 首个开源版本发布：169 个内置生态源 + 300+ 模型价格目录、本地确定性规则去噪（单元格对比 + 64 位 SimHash）、轻重双模型分工路由、72 小时跨源合并与历史时间线记忆、研发/产品/运营三视角建议、三模式费用试算、原文事实核查、127 样本阿里云百炼 4 组真实对比实测报告（[BENCHMARK.md](BENCHMARK.md)）及 7 天真实外网采集排查记录（[docs/LIVE_BAD_CASES.md](docs/LIVE_BAD_CASES.md)）。

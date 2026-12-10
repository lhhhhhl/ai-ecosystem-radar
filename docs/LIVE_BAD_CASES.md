# 真实外网采集审计与生产 Bad Case 复盘（Live Crawl Audit）

- **审计时间**：`2026-12-09T08:19:10.417401+00:00`
- **数据来源**：真实外网采集库 `data\radar_local.db`（观测窗口：`2026-12-02T05:15:57.274794+00:00` ~ `2026-12-09T08:19:09.596278+00:00`）

## 1. 真实外网采集全景统计

| 维度 | 实测数据 | 工程意义 |
|---|---:|---|
| 实际触达信源数 / 总配置源 | **53 / 53** | 覆盖模型厂商、开源推理/Agent 框架与 AI 产品 |
| 落库真实快照数 | **124** 份（49 源） | 支持跨天快照 Diff 与内容哈希比对 |
| `HTTP 304 Not Modified` 命中源 | **5** 个 | ETag / If-Modified-Since 条件请求显著节省带宽与解析开销 |
| 反爬/SPA 自动降级 `fallback_rss` | **8** 个 | 官网 403/JS 盾自动切到官方 SDK Release Atom，保障可用性 |
| GitHub 限流自动降级 `github_atom` | **16** 个 | 无 `GITHUB_TOKEN` 触发 60/hr 限流时无缝降级 Atom 源 |
| 显性采集失败源（404 / TLS） | **8** 个 | 暴露失效文档链接与 TLS 握手异常 |
| **隐性空壳失败（HTTP 200 但 0 字节正文）** | **7** 个 | 真实 SPA 前端渲染陷阱（已新增检测与告警修复） |
| 真实线上事件 / 检出可疑误报 | **115** 条 / **8** 例 | 沉淀至 `eval/real_world_hard_cases.jsonl` 回归集 |

## 2. 真实翻车 Bad Case 复盘与工程修复

### Bad Case 1：HTTP 200 隐性空壳陷阱（SPA 客户端渲染「假健康」）

在真实抓取中，以下信源返回了 `HTTP 200 OK` 和数 KB~上百 KB 原始 HTML，但因为核心定价表/日志完全由前端 JS 异步渲染，静态 HTML 提取后 `normalized_md` 为 **0 字节**；旧版采集器将其误判为 `HEALTHY`（`consecutive_failures = 0`）：

| 信源 ID | 厂商 | 类型 | 原始响应字节 | 提取正文 | 命中次数 |
|---|---|---|---:|---:|---:|
| `litellm-regression-issues` | LiteLLM | `github_regression_issues` | 397,925 B | **0 B** | 2 |
| `windsurf-changelog` | Windsurf | `html_changelog` | 103,945 B | **0 B** | 2 |
| `vllm-regression-issues` | vLLM | `github_regression_issues` | 101,206 B | **0 B** | 2 |
| `dify-regression-issues` | Dify | `github_regression_issues` | 57,140 B | **0 B** | 2 |
| `zhipu-bigmodel-pricing` | Zhipu AI | `pricing_table` | 5,520 B | **0 B** | 1 |
| `moonshot-kimi-pricing` | Moonshot | `pricing_table` | 3,262 B | **0 B** | 2 |
| `tencent-hunyuan-pricing` | Tencent Hunyuan | `pricing_table` | 986 B | **0 B** | 2 |

- **根因**：仅依赖 HTTP 状态码判断健康度，忽略了「原始字节 > 0 但结构化正文为空」的 SPA 空壳现象。
- **落地修复**：在 `collector.py` 的 `_fetch_source_content` 增加空壳断言——对 `html_changelog` / `pricing_table` 收到 `HTTP 200` 且原始响应 `>= 200 B` 但正文为空时主动抛出 `SPA/JS empty shell detected` 异常，触发显性降级告警或交由 Headless/备用源接管。

### Bad Case 2：官网文档 URL 迁移 404 与 TLS 协议异常

| 信源 ID | 厂商 | 连续失败 | 真实报错摘要 |
|---|---|---:|---|
| `aws-bedrock-changelog` | AWS Bedrock | 3 | `Client error '404 Not Found' for url 'https://docs.aws.amazon.com/bedrock/latest/userguide/doc-history.rss' For more inf` |
| `azure-openai-changelog` | Azure OpenAI | 3 | `Client error '404 Not Found' for url 'https://raw.githubusercontent.com/MicrosoftDocs/azure-ai-docs/main/articles/ai-ser` |
| `deepseek-status` | DeepSeek | 3 | `EOF occurred in violation of protocol (_ssl.c:1002)` |
| `moonshot-kimi-pricing` | Moonshot | 1 | `SPA/JS empty shell detected: HTTP 200 returned 1926 raw bytes but 0 normalized text bytes (requires headless renderer or` |
| `perplexity-changelog` | Perplexity | 6 | `Client error '404 Not Found' for url 'https://github.com/pplx-api/docs/commits/main.atom' For more information check: ht` |
| `tencent-hunyuan-pricing` | Tencent Hunyuan | 1 | `SPA/JS empty shell detected: HTTP 200 returned 24554 raw bytes but 0 normalized text bytes (requires headless renderer o` |
| `windsurf-changelog` | Windsurf | 1 | `SPA/JS empty shell detected: HTTP 200 returned 104949 raw bytes but 0 normalized text bytes (requires headless renderer ` |
| `zhipu-bigmodel-pricing` | Zhipu AI | 1 | `SPA/JS empty shell detected: HTTP 200 returned 5465 raw bytes but 0 normalized text bytes (requires headless renderer or` |

- **工程启示**：文档站 URL 迁移（如 Perplexity/AWS/Azure 文档路径变更）和状态页 TLS EOF 在生产中高频发生，单靠人工维护不可持续，必须用 `consecutive_failures` 熔断指标 + 可观测健康面板暴露给维护者。

### Bad Case 3：反爬/SPA 与 GitHub API 限流的真实降级验证

- **Cloudflare / SPA 降级生效（8 源）**：`anthropic-changelog`, `anthropic-pricing`, `coze-changelog`, `gemini-changelog`, `gemini-pricing`, `openai-changelog`, `openai-deprecations`, `volcengine-ark-changelog`
- **GitHub 60/hr 限流降级 `github_atom`（16 源）**：`a2a-spec-releases`, `claude-code-changelog`, `coze-studio-releases`, `custom-sgl-project-sglang-42df`, `dify-releases`, `fastgpt-releases`, `langgraph-releases`, `litellm-releases`, `llamacpp-releases`, `mcp-spec-releases`, `n8n-releases`, `ollama-releases` 等

### Bad Case 4：真实抓取文本触发 L2 规则误报与错分（已回流 L4 回归集）

1. **`OpenAI`**（原判 `P2 / product_feature`）`OpenAI openai 新能力上线`  
   - 真实摘录：OpenAI API Status & Incidents Feed 在「Intermittent errors starting and resuming Codex Cloud tasks (2026-12-07T17:38)」更新：Status: Resolved All affected services are operating normally  
   - 复盘诊断：上游服务状态故障通告被误分类为 P2 product_feature（新能力上线）
2. **`n8n`**（原判 `P0 / deprecation`）`n8n N8N 下线/废弃通知（计划截止 2026-12-02）`  
   - 真实摘录：n8n 在「v2 (2026-12-02T08:21)」发布 N8N 废弃通知（计划截止 2026-12-02）：2.50.6 (2026-12-02) Bug Fixes core: Check display value types when resolving active credentials ( #45873 ) ( 4cc14f1 ) core  
   - 复盘诊断：常规版本发布说明因正文偶发提及废弃词，被规则误升级为 P0 紧急下线
3. **`Anthropic`**（原判 `P2 / product_feature`）`Anthropic claude-code 新能力上线`  
   - 真实摘录：Claude Code High-Signal Regression Monitor 在「Preflight Checklist - [x] I have searched [existing issues](https://github.com/anthropics/claude-code/issues?q=is%3Aissu」更新：Source: htt  
   - 复盘诊断：模板/导航/货币切换器文案漏过 L1 并被 L2 规则误判为有效信号
4. **`Notion`**（原判 `P2 / product_feature`）`Notion notion 新能力上线`  
   - 真实摘录：Notion AI Releases & Pricing Changes 在「What’s New」更新：Keep up with the latest releases, improvements, and fixes.  
   - 复盘诊断：模板/导航/货币切换器文案漏过 L1 并被 L2 规则误判为有效信号
5. **`LiteLLM`**（原判 `P0 / deprecation`）`LiteLLM responses api 下线/废弃通知`  
   - 真实摘录：LiteLLM 在「1.108.22 (LTS) (2026-12-02T00:23)」发布 responses api 废弃通知：Tip The lts image tag always points to the latest LTS release. Pull ghcr.io/berriai/litellm:lts to stay on the new  
   - 复盘诊断：常规版本发布说明因正文偶发提及废弃词，被规则误升级为 P0 紧急下线
6. **`Anthropic`**（原判 `P2 / product_feature`）`Anthropic anthropic 新能力上线`  
   - 真实摘录：Anthropic Claude API Status Feed 在「Delays in the arrival of purchased Claude credits (2026-12-02T05:10)」更新：Dec 2 , 05:10 UTC Resolved - The issue affecting purchased credits on cla  
   - 复盘诊断：上游服务状态故障通告被误分类为 P2 product_feature（新能力上线）
7. **`OpenAI`**（原判 `P2 / product_feature`）`OpenAI openai 新能力上线`  
   - 真实摘录：OpenAI API Status & Incidents Feed 在「Elevated errors with ChatGPT conversations (2026-12-02T01:38)」更新：Status: Resolved All affected services are operating normally again. Affected   
   - 复盘诊断：上游服务状态故障通告被误分类为 P2 product_feature（新能力上线）
8. **`Mistral`**（原判 `P1 / pricing`）`Mistral mistral 定价与计费调整`  
   - 真实摘录：Mistral AI API Pricing & Models 在「Pricing」更新：Pricing USD ($) EUR (€) France Free Your personal AI agent for everyday tasks. Test out Vibe’s capabilities. Access on web and mobile.   
   - 复盘诊断：模板/导航/货币切换器文案漏过 L1 并被 L2 规则误判为有效信号

- **落地修复**：
  1. 在 `llm_client.py` 扩展真实噪音规则（过滤 GitHub Issue `Preflight Checklist` 模板、门户通用标语 `Keep up with the latest releases...`、纯货币切换器 `USD ($) EUR (€)` 以及 Cloudflare `Just a moment` 拦截页）；
  2. 新增上游服务状态故障识别分支（`elevated errors` / `delays in the arrival` / `service outage` → `P1 / security` 可用性通告，不再误落入 `P2 product_feature`）；
  3. 将 5 个真实翻车案例固化写入 `eval/real_world_hard_cases.jsonl`（`rw-011` ~ `rw-015`），纳入 L4 回归测试防止回退。

## 3. 持续多天积累真实观测的运行方式

```powershell
# 每天在本地运行一次（或在后台跑 run_local.py 3~5 天），持续追加真实抓取快照并刷新本报告：
$env:PYTHONPATH = 'services/python-agent/src'
python -m radar_agent.l4.live_audit --collect --db data/radar_local.db
```

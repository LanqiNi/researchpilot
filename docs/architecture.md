# ResearchPilot AI 工作流与技术架构
2026-12-27｜MVP V0.4

## 1. 工程设计
以确定性 LLM Workflow 编排检索和评估；模型负责意图识别与摘要语义判断，程序负责真实数据查询、排序、证据校验、持久化和异常处理。

- 前端：HTML / CSS / JavaScript，课题工作台与状态轮询。
- 服务端：FastAPI / Pydantic / httpx，提供接口及任务编排。
- 数据：OpenAlex 学术题录，SQLite 本地持久化。
- 模型：DeepSeek 官方及 OpenAI 兼容接口，地址、模型与密钥独立配置。
- 运行：单用户本地服务，另设零密钥离线演示。

## 2. 数据源

| 数据源 | 产品选择 | 优势 |
|---|---|---|
| OpenAlex | MVP 主源 | 学术检索、可用摘要、作者、发表日期、DOI |
| Crossref | 扩展候选 | DOI 出版元数据 |
| Semantic Scholar | 扩展候选 | 文献检索与引用关系 |
| arXiv | 扩展候选 | 预印本及最新研究 |

OpenAlex 使用 /works 接口，字段包括 id、doi、display_name、publication_year、publication_date、authorships、primary_location、abstract_inverted_index。将倒排摘要恢复为文本，保留 DOI 或源标识和有效链接。

参考资料：[OpenAlex API](https://help.openalex.org/api/)、[Crossref API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)、[DeepSeek JSON Output](https://api-docs.deepseek.com/guides/json_mode/)。

## 3. 系统架构

```mermaid
flowchart TD
 A[浏览器课题工作台] --> B[FastAPI]
 B --> C[任务编排与状态轮询]
 C --> D[LLM 适配器]
 C --> E[OpenAlex 适配器]
 C --> F[规则引擎 RRF 与证据校验]
 B --> G[(SQLite)]
 C --> G
 D --> H[配置的模型 API]
 E --> I[OpenAlex API]
```

## 4. AI Workflow

| 阶段 | 输入 / 输出 | 实现 |
|---|---|---|
| 意图解析 | 研究问题 → 英文主题、关注点及检索式 | LLM 输出 JSON；Pydantic 解析；明确年份/排除条件由规则提取 |
| 策略确认 | 可编辑草案 → 确认计划 | 人工确认、可切换手动模式 |
| 候选召回 | 1–3组查询 → 每组30篇的候选规模 | OpenAlex，两路并发 |
| 规范化与融合 | 源题录 → 候选列表 | DOI/源ID去重，RRF排序、保守条件筛选 |
| AI评估 | 前8篇，每批4篇 → 相关标签、证据字段及引用 | 摘要2400字符处理预算，两批模型分析 |
| 证据校验 | 模型返回对象 → 有效条目 | 校验ID、枚举、证据字段一致性和引文子串 |
| 结果展示 | 基础候选、AI结果及状态 | 相关性重排、证据展示及异常降级 |
| 收藏和更新 | 用户操作及确认计划 → 课题记录 | SQLite持久化；以历史源标识识别新发现 |

## 5. Prompt与数据契约
意图输出主题、关注点和互补检索词，程序保留用户明确条件。用户确认后执行检索。

```json
{
  "topic": "wireless federated learning",
  "focus": ["client selection", "bandwidth allocation", "latency", "long-term fairness"],
  "queries": ["wireless federated learning client selection", "federated learning bandwidth allocation upload latency", "wireless federated learning long-term fairness"],
  "year_from": null,
  "exclude": [],
  "use_ai": true
}
```

相关性评价对象：

```json
{
  "paper_id": "<existing source id>",
  "label": "high",
  "evidence_scope": "abstract",
  "source_field": "abstract",
  "quote": "<exact excerpt from supplied abstract>"
}
```

标签枚举为 high、mid、low、insufficient。引用使用给定字段中的连续逐字片段；insufficient 表示证据不足，标题级证据采用相应等级。展示理由由程序基于标签、证据校验与关注词构建。

## 6. 排序规则
RRF：score(p) = Σᵢ 1/(60 + rankᵢ(p))，叠加同篇文献在各检索式中的排名贡献。AI 标签排序为高相关、部分相关、未分析、证据不足、低相关；同档保留 RRF 顺序。新发现独立于相关性，反映课题内首次出现的文献。

## 7. 接口与数据库

| 接口 | 职责 |
|---|---|
| GET /api/config、GET /api/metrics | 模型配置和本地统计 |
| GET/POST /api/projects | 课题列表与创建 |
| GET/PATCH/DELETE /api/projects/{pid} | 课题详情、编辑和删除 |
| POST /api/projects/{pid}/intent | 意图草案 |
| POST /api/projects/{pid}/runs | 确认检索与手动更新 |
| GET /api/runs/{rid} | 批次状态 |
| POST /api/runs/{rid}/cancel | 停止后续处理 |
| PUT /api/projects/{pid}/papers/{paper_id}/saved | 收藏 |
| PUT /api/projects/{pid}/papers/{paper_id}/feedback | 用户反馈 |

存储表：projects、papers、sources、runs、results、project_papers、api_attempts、product_events。题录数据与课题收藏/反馈分开存储，检索批次保留策略及结果快照。任务由单工作线程调度，独立检索并发配置2路。

## 8. 资源预算与安全设计
- 每次任务：3组检索、2次摘要分析及1次意图解析的任务预算。
- 官方模型意图/分析输出预算700/1600 Token；兼容模型采用适配预算（意图2100、分析4096）。
- 官方接口及学术接口读取超时15秒，兼容模型60秒；连接超时8秒。
- 每日模型请求尝试30次、学术请求尝试90次，SQLite持久化并以北京时间自然日重置。
- 服务端HTTPS接口地址配置、密钥隔离与环境变量管理；文献输入按数据处理，结构化校验及原文引用检查后展示。

## 9. 验证结果
完成19项离线自动化测试、真实 T01 API 联调及开发者网页验收。详见 [Final Evaluation](Final_Evaluation.md)；成本、Token和指标定义见 [Cost and Metrics](Cost_and_Metrics_V0.3.md)。

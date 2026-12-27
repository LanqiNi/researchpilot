# ResearchPilot

**面向科研初学者的 AI 文献发现与追踪工作台｜MVP V0.4**。ResearchPilot 将自然语言科研问题、真实学术检索、摘要级相关性分析、证据校验及课题管理连接为完整工作流，已完成产品设计、开发、19项自动化测试、个人网页验收及 GitHub 发布。**项目说明：**当前为本地单用户产品，GitHub 交付源码、文档及演示，未部署公众服务；用户调研为8份便利样本（第10题7份合规答卷），网页验收由项目开发者本人完成。真实评测覆盖一个任务T01，排序指标来自12篇候选的非盲AI辅助分级，候选增量及引用匹配率分别衡量检索规模及证据可追溯性，不等同于整体召回率或事实准确率。离线演示与离线评测采用合成题录及预设响应，演示不联网、不发生API调用费用；真实模式使用用户授权API，可能产生费用，研究问题及标题摘要会传给模型服务商，密钥应保存在本地环境变量，原始问卷、快照与本地数据不随仓库分发。本地请求次数与实际费用预算分开管理，具体费率以供应商账单为准。自动追踪、全文深读、导入导出和多人协作属于路线图；使用时核对文献原始来源及相关性。

## 产品价值

- **降低初筛负担**：从研究问题生成可编辑英文检索式，支持多查询去重与融合排名。
- **提高可核查性**：使用 OpenAlex 真实题录，模型基于标题与摘要评估；引文逐字匹配校验，保留 DOI/来源链接。
- **按课题积累**：收藏、相关性反馈、历史、手动更新及新发现标记。
- **可控的 AI 调用**：按需启用模型，前8篇摘要分批评估，基础检索结果支持降级展示；本地请求配额与Token记录可查看。

## 快速体验（无密钥）

使用 Python 3.10–3.12，在项目根目录执行（Windows PowerShell）：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run_demo.py
```

访问 http://127.0.0.1:8766 ，开启模拟AI后体验固定演示流程。演示模式采用独立示例数据库，提供完整的操作体验。macOS/Linux 可使用 `python3 -m venv .venv` 及 `.venv/bin/python` 替换 Python 路径。

## 真实模式

1. 新环境使用 `.env.example` 创建 `.env`；已有环境沿用配置。
2. 在本地环境文件配置 OpenAlex API Key，并选择官方 DeepSeek 或 OpenAI 兼容型文本模型。

官方接口：

```ini
OPENALEX_API_KEY=
DEEPSEEK_API_KEY=
DEEPSEEK_MODEL=deepseek-flash
```

兼容接口（使用自己的服务商实际地址与模型名）：

```ini
OPENALEX_API_KEY=
LLM_BASE_URL=https://your-authorized-gateway.example/v1
LLM_API_KEY=
LLM_MODEL=your-provider-model
LLM_JSON_MODE=1
RP_DAILY_MODEL_CALLS=30
RP_DAILY_SEARCH_CALLS=90
```

3. 运行 `.\.venv\Scripts\python.exe run.py`，访问 http://127.0.0.1:8765 。
4. 选择或创建课题，输入研究问题，按需启用AI，确认检索策略。查看候选、摘要与相关性证据，收藏、反馈并手动更新。

## 实现架构

```mermaid
flowchart TD
  A[自然语言或人工检索条件] --> B[可编辑检索策略]
  B --> C[OpenAlex 多检索式召回]
  C --> D[DOI / ID 去重与 RRF 融合]
  D --> E[可选 LLM 摘要级分析 - 前8篇]
  E --> F[结构与逐字引用校验]
  D --> G[基础文献结果]
  F --> G
  G --> H[收藏 / 反馈 / 手动更新]
  H --> I[(SQLite 本地存储)]
```

FastAPI · HTML/CSS/JavaScript · SQLite · httpx · OpenAI 兼容模型适配。

采用**确定性 LLM Workflow**：学术数据适配器负责真实题录，模型负责意图与摘要语义评估，规则引擎负责证据校验与基础结果降级展示。

## 真实联调与评测

T01 为一个无线联邦学习文献检索任务。固定人工检索策略下，单检索式召回30条，多检索式召回83条；兼容模型的结构化输出异常经迭代后，复测前8篇得到8条有效判断，8条引文均与摘要逐字匹配。分析耗时34.84秒，单独意图解析2.74秒。

检索效果以候选规模、排序质量和证据可追溯性为评测维度。T01 采用固定检索策略进行方案对照，另设意图解析测试；4 组离线任务覆盖 32 条合成测试题录。详见 [产品评测](docs/Final_Evaluation.md)。

运行离线测试：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

评测命令预览（添加 `--execute` 即可执行真实 API 评测）：

```powershell
.\.venv\Scripts\python.exe evaluation\collect_live.py --tasks T01 --ai --intent
```

## 产品文档

| 文件 | 内容 |
| --- | --- |
| [Portfolio Case](docs/Portfolio_Case.md) | 核心产品决策、迭代与项目成果 |
| [User Research](docs/Research_Summary.md) | 8份有效探索性问卷的匿名汇总与需求洞察 |
| [PRD](docs/PRD.md) | MVP 需求、优先级及验收要求 |
| [Architecture](docs/architecture.md) | AI工作流、数据流及异常处理 |
| [Interaction](docs/interaction.md) | 信息架构与交互设计 |
| [Final Evaluation](docs/Final_Evaluation.md) | 真实评测、性能及 Bad Case 优化 |

产品文档按需求、设计、实现和评测组织；版本迭代记录保留关键决策。

## 产品路线图与运行方式

- P0：课题工作台、文献发现与初筛、收藏反馈、手动更新。
- P1：自动追踪、按需深度分析与文献管理工具集成。
- 运行方式：本地单用户服务（127.0.0.1），环境变量管理密钥，SQLite 保存个人数据。
- 文献详情提供原始来源及 DOI，支持用户回查。

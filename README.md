# 企业内部知识问答系统（RAG）

知屿把企业文档、管理员维护的标准问答和个人历史问答放在同一个提问入口。用户只能检索自己有权读取的知识库，回答下方可查看本轮处理路径和引用。

[问答流程图（PDF）](知屿RAG问答流程图.pdf) · [项目介绍](项目介绍.md) · [接口文档](docs/API.md) · [前端说明](frontend/README.md) · [样例文档](data/README.md)

| 运行方式 | 适用场景 | 准备工作 |
| --- | --- | --- |
| 本地演示 · `npm run dev:demo` | 注册审批、权限、上传、原文摘录和跨库调研 | 安装前后端依赖即可。使用 SQLite、内存向量库和虚构资料，不运行 BERT 或 DeepSeek |
| 正式问答 · `npm run dev` | 验证五分类、DeepSeek 兜底、混合检索及生成 | MySQL、Milvus、DeepSeek 和通义密钥。Redis 和本地 BERT 均可独立降级 |

首次运行请先完成第四节的依赖安装。想观察 BERT 时，还需按第二节准备模型，并使用正式问答模式。

## 一、核心能力

| 模块 | 能力 |
| --- | --- |
| 账号体系 | 注册后默认待审批、登录（3 字段）、图形验证码（一次性、5 分钟有效）、JWT 登录态、**登录防爆破**（同一账号连续失败 5 次锁定 10 分钟，验证码错误不连坐） |
| 标准问答 | 管理员按库导入 Excel。规范化后精确命中时直接返回标准答案和所属库 |
| 个人问答 | Redis 缓存消息编号，MySQL 保存可复用问答关联。复用前重新核验引用 |
| 意图识别 | 本地 RBT3 五分类。预测不可用或置信度不足时，由 DeepSeek 分类并规划检索 |
| 权限体系（RBAC） | **角色-知识库授权**：`admin`/`staff`/`viewer` 系统角色 + 自定义角色；知识库三档可见范围（私有 / 角色共享 / 全员只读）+ 人员直授；不同身份只能检索自己可访问的知识库；管理员可统一管理角色与授权 |
| 知识库 | 多知识库；**名称关键字搜索**；文档列表；删除级联清理分块与向量；每库默认检索方式 |
| 文档解析 | PDF、PPTX、Markdown、TXT、DOC（Word 97–2003 正文及表格文字）、DOCX、图片（OCR）；按页/按标题保留来源位置；**批量上传**（单次最多 20 个，单文件失败不影响其它） |
| 切块 | 中文友好的句子级切块，可配置切块大小与重叠大小（100~2000 / 0 ≤ overlap < size） |
| 向量化 | 默认 DashScope `text-embedding-v4`；可切本地 BGE-M3；离线哈希向量（免密钥演示） |
| 检索 | 稠密检索与混合检索（向量 + BM25），支持直接检索、假设答案、子问题、回溯检索，父块去重后重排 |
| 知识检索 | **跨库分块搜索**：按内容关键字检索用户有权读取的全部（或指定）知识库的分块，结果可跳转文档 |
| 问答 | **DeepSeek** `deepseek-chat` 默认、`deepseek-reasoner` 可选，SSE 流式输出；支持温度 / topP / 最长输出 token / 历史对话轮数；多知识库同时检索 |
| 跨库调研 Agent | 将复合问题拆成最多 4 项，逐项检索并按需补查，列出原文、出处和未命中项。可展开调研记录，支持离线答辩 |
| 溯源 | 回答中的 `[1][2]` 与引用面板（文档名、页码、相似度、原文预览）一一对应 |
| 问答反馈 | 助手回答支持**点赞 / 点踩 / 取消**，反馈落库持久化 |
| 对话导出 | 一键导出会话为 **Markdown 文件**（含问答、引用来源清单与推理参数） |
| 统计面板 | **用量统计**：知识库 / 文档 / 分块 / 会话 / 消息 / 累计回答 / 今日回答（资料统计按可读库，会话统计按本人） |
| 知识维护 | 分块分页预览、关键字搜索、编辑（自动重新向量化）、启停（不参与检索）、删除 |
| 工程化 | YAML 集中配置 + `.env` 覆盖、控制台与文件双通道日志（按天滚动 + 错误单独留存）、统一响应结构、中文提示词与错误信息、**升级自动补列**（新增字段无需手工 ALTER TABLE） |

---

## 二、检索链路（RAG 流水线）

```
文档上传 → 提取文本 → 划分父块 → 切分重叠子块 → 子块向量写入 Milvus
                                             └→ 正文和父块编号写入 MySQL

用户提问 → 校验会话和知识库权限
  ├─ 跨库调研 → 拆成 1～4 个子问题 → 逐项检索与补查 → 汇总原文和缺失项
  └─ 普通问答（在线）
       ├─ 未选可读库 → DeepSeek 通用问答
       └─ 已选可读库 → 标准问答 → 符合条件时查 Redis、MySQL 高频问答
            ├─ 命中 → 直接返回已存答案与来源
            └─ 未命中 → 本地 BERT 分类，必要时由 DeepSeek 兜底
                 ├─ 通用问答 → 跳过检索
                 └─ 直接 / 假设答案 / 子问题 / 回溯 → 召回子块 → 合并排名
                      → 回查并去重父块 → 重排 → 取最多 5 块，按 6,000 字符预算组装上下文
                 → DeepSeek 生成回答 → SSE 返回 → 保存消息和处理路径
```

默认父块大小为子块的 3 倍，即 1,500 字符。子块默认 500 字符，重叠最多 50 字符。切分由本地程序完成，不消耗大模型 token。图片 OCR、向量化、重排和回答生成按配置调用外部服务。

多个知识库共用 Milvus 的 `rag_chunks` 集合，按可读的 `kb_id` 过滤。切换到本地 BERT 只改变提问时的分类方式，无需重建已有文档向量。

### LangChain 在问答流程中的作用

项目使用 [LangChain Core](https://pypi.org/project/langchain-core/) 的消息模板与 LCEL（LangChain 表达式语言）编排在线模型调用，不依赖 LangGraph。代码入口为 [chains.py](backend/app/services/chains.py) 和 [prompt.py](backend/app/services/prompt.py)。

| 调用时机 | 链的职责 |
| --- | --- |
| BERT 需要查询生成、DeepSeek 兜底或跨库调研拆题 | `plan_json` 将指令和问题组成消息，调用 DeepSeek 并严格解析 JSON。普通问答和调研分别校验结果，失败时各自按规则处理 |
| 打开查询改写开关 | `rewrite` 生成改写文本，默认关闭 |
| 在线生成回答 | `stream_answer` 按问题类型准备系统提示词、可用引用和已过滤的会话历史，返回原客户端的增量迭代器。前端仍通过 SSE 接收回答 |

标准问答和个人缓存命中时直接返回。权限过滤、BERT 五分类、召回、重排及调研补查仍由项目原有服务处理。链调用关闭 LangSmith 追踪，不需要另配密钥。升级时在项目根目录执行 `uv sync --frozen --extra dev --no-install-project`，重启后端即可，无需重新训练或重建向量。

### 从 Excel 导入标准问答

管理员在「系统管理 → 标准问答」下载模板，选择目标知识库并上传单工作表的 `.xlsx` 文件。第一行保留「问题」「标准答案」，从第二行起每行一对。每批最多 1000 行、2 MiB，问题不超过 512 字，答案不超过 8000 字。带前导零的编号请按文本填写。公式、缺项或同表重复问题会使整批取消，并显示错误行号。库内同题默认跳过，勾选更新后可替换答案，其他条目不变。

用户在普通问答中选中有阅读权限的库即可使用，无需先上传文档。忽略首尾空白、常见的“请问”前缀及结尾问号等标点后，问题一致便直接返回标准答案，不调用模型。多库同题会分库展示。未命中时继续个人高频问答和模型检索。跨库调研 Agent 仍按原文检索。

### 本地 BERT 五分类

普通问答选中可读知识库且未命中标准问答或个人缓存时，先对当前问题做本地分类。模型是基于 [HFL RBT3](https://huggingface.co/hfl/rbt3) 微调的三层中文 BERT，后端通过 ONNX Runtime 在 CPU 推理，无需显卡或联网下载。没有选库时直接使用通用问答，跨库调研和离线摘录保留原流程。

| 标签 | 示例 | 规划阶段的操作 |
|---|---|---|
| general | 你好，你是谁？ | 跳过检索，直接生成回答 |
| direct | 毕业论文的字数要求是多少？ | 原问题检索 |
| hyde | 人工智能在教育领域有哪些应用？ | DeepSeek 生成假设答案，与原问题分别检索 |
| subqueries | 论文的格式、字数和提交时间分别是什么？ | DeepSeek 拆为 2–4 个子问题 |
| step_back | 我的论文只有8000字，可以提交吗？ | DeepSeek 提炼上位问题，与原问题分别检索 |

置信度低于 0.80、输入超过 96 个分词（含特殊标记）、模型不可用时，DeepSeek 负责分类和检索规划。规划失败时，原有规则会尝试拆题或直接检索。普通回答正文仍由 DeepSeek 生成。回复下方及历史记录显示实际分类路径。例句“保修范围包括哪些部件”在本版模型中约为 71.1%，可用来观察兜底。演示前先确认没有命中缓存。

**模型与语料** 位于 D 盘 `D:/ai_demo/缓存/codex/RAG/intent-bert`，没有打包进 Git。迁移时复制其中的 `model` 目录（含 intent.onnx、tokenizer.json、config.json），将 `RAG_INTENT_DIR` 指向新目录，安装项目依赖后重启后端。若要关闭本地分类，可把 `rag.intent_dir` 设为空字符串。

**从 GitHub 克隆后启用模型**

1. 取得已训练的模型目录，确认其中有 `intent.onnx`、`tokenizer.json`、`config.json`。仓库包含推理和训练代码，未附带权重、数据生成脚本或训练集。
2. 在项目根目录的 `.env` 中设置 `RAG_INTENT_DIR` 为上述三个文件所在目录的绝对路径，重启后端。未配置时使用 `config.yaml` 中的本机路径。
3. 在正式模式下选择可读库，关闭跨库调研，开新会话提一个未命中标准问答或个人缓存的问题。查看回复下方的分类路径，或检查 SSE 的 `done.pipeline`。若 `fallback=unavailable`，先检查模型路径和依赖。

**使用本机训练材料复现** 使用独立训练环境 Python 3.12、torch 2.5.1+cu121、transformers 4.49.0、tokenizers 0.21.4、numpy 2.2.6、msgpack 1.2.4、onnx 1.19.1、onnxruntime 1.31.1。训练目录下的 `rbt3/` 需保留上游版本 `0aa0527ff4170f29e1dfd3eb6ef60dc67e1bf75c` 的 config.json、vocab.txt、flax_model.msgpack。数据由本机训练目录的 make_data.py 合成，dataset/ 内分 train.csv、validation.csv、test.csv，列名为 label、question。可复制到新目录后用下列命令训练，避免覆盖当前模型。

```powershell
$root = 'D:\ai_demo\缓存\codex\RAG\intent-bert'
$env:PYTHONPATH = "$root\train-deps"
$env:TEMP = $env:TMP = $root
$env:HF_HUB_OFFLINE = '1'
python -B scripts/train_intent.py $root
```

训练集 1,573 条，验证集 100 条，测试集 150 条。按验证集宏平均 F1 选取第 5 轮，温度系数 1.3。独立合成测试题上分类正确 141/150，宏平均 F1 为 0.9402。达到阈值的 145 条中正确 138 条，另有 5 条触发兜底。这些指标不包含 DeepSeek 兜底结果，也不能代表真实业务准确率。可在训练目录查看 metrics.json 和 predictions.csv。

### 普通问答演示

选中有文档的知识库，关闭跨库调研，使用混合检索。用文档中有明确答案的问题开新对话。回复下方会显示实际路径，刷新后仍可查看。可试用“入职材料和报销流程分别有哪些？”观察是否拆题，策略由模型选择。假设答案只用于检索，最终提示词只引用真实分块。

个人复用仅适用于不超过 256 字符、没有历史问题或历史问题均与本次相同的在线普通提问。在相同账号、库、检索模式、模型及采样设置下，独立问题产生两次带有效引用的完整回答后，第三次相同提问可命中 Redis。也可给首次回答点赞，再开新会话提同一问题，观察 BM25 命中。系统在当前范围最近 500 条可复用问答里匹配，归一化分数须大于 0.85，且仅允许标点、语气词和预设的同义说法有差异。Redis 只保存一小时的消息编号，读取时复查来源。资料变更、撤权、追问或调研模式会限制复用。升级前的历史消息不参与统计。

已有向量无需重建。旧文档按同文档同页每三个相邻子块推导父块。旧集合无原生 BM25 时，从授权范围读取已启用子块，在应用内计算 BM25 并按排名融合，耗时随分块数增加。重排服务不可用时保留原召回顺序。模型规划和重排会产生额外 API 调用。

### 跨库调研 Agent 答辩演示

在项目根目录运行 `npm run dev:demo`，登录后进入「对话」。离线模式使用 SQLite、内存向量库和内置的虚构培训资料，无需 Docker 或模型密钥。

1. 选择「人事与行政」「信息技术支持」「财务制度」，打开输入框下方的「跨库调研 Agent」。
2. 输入「入职当天要带什么？如何申请 VPN 权限？差旅报销需要哪些材料？」。点击「开始调研」，展开回答顶部的「调研过程」，核对每项的来源库和引用编号。点击引用文件名可定位原文。
3. 再问「请假如何申请？宠物托管有补贴吗？」。在初始样例库中，第一项能查到请假制度，第二项会触发关键词补查并标记未找到。可通过「导出对话」保存报告。

实现参考 [LlamaIndex 的子问题检索思路](https://github.com/run-llama/llama_index/blob/main/llama-index-core/llama_index/core/query_engine/sub_question_query_engine.py)，直接复用项目的检索器和权限校验。在线模式用所选模型规划本轮问题，离线模式或规划失败时按标点和并列词拆分。每项先检索，未匹配或检索服务异常时，在已选、可读且启用的分块内按关键词补查一次。两种模式都摘录匹配原句并对引用去重。匹配表示找到相关文字，仍需核对原文是否完整回答问题。调研记录随回答保存，普通问答默认关闭调研。

---

## 三、目录结构

```
rag实战/
├── config.yaml                 # 主配置文件（数据库/向量库/模型/RAG 参数/OCR/验证码）
├── .env.example                # 环境变量样例（API Key、MySQL 密码、Milvus 地址）
├── docker-compose.yml          # Redis 7 + MySQL 8 + Milvus 2.5（含 etcd / MinIO）
├── pyproject.toml              # 依赖与 pytest 配置
├── run.py                      # 后端启动脚本
├── package.json                # 根目录 npm 命令（dev/test/build，转发到前后端）
├── 知屿RAG问答流程图.pdf        # 在线问答、跨库调研和文档入库
├── docs/API.md                 # 前后端接口契约（唯一约定）
├── data/                       # 离线文档目录 + samples 样例文档
├── backend/app/
│   ├── main.py                 # FastAPI 入口：中间件、异常处理、路由、建表
│   ├── core/                   # 配置、日志、安全（密码/JWT）、验证码、统一异常
│   ├── db/                     # SQLAlchemy 模型与会话
│   ├── schemas/                # Pydantic 请求/响应契约
│   ├── api/                    # 依赖注入 + 路由（auth / kb / chat / admin / system）
│   └── services/               # 解析、切块、向量化、向量库、检索、重排、提示词、LLM、业务
├── frontend/
│   └── src/                    # Vue3：views + components + api + stores + styles
├── scripts/
│   ├── create_admin.py         # 正式环境初始化管理员
│   ├── train_intent.py         # 本地意图模型微调、评估与 ONNX 导出
│   ├── check_keys.py           # 两个 API Key 连通性自检（向量化 + 对话 + 推理模型）
│   ├── dev.js / py.js          # 跨平台一键启动 / Python 解析（供根目录 npm 命令使用）
│   ├── smoke_e2e.py            # 端到端冒烟：建库→上传→解析入库→检索→流式问答→引用
│   ├── smoke_new_features.py   # 新功能冒烟：统计/批量上传/跨库搜索/反馈/导出（真实服务）
│   ├── dev_local.py            # 本地演示模式启动（SQLite + 内存向量库，无需 Docker）
│   ├── dev.ps1                 # 一键启动前后端（Windows PowerShell，支持 -Demo/-Install）
│   ├── clean_orphans.py        # 清理数据库已无记录的上传文件（--dry-run 预演）
│   └── ui_flow_check.py        # 旧版注册登录自检，默认审批模式下无法直接登录
└── tests/                      # pytest 单元测试与接口测试（默认离线可跑）
```

---

## 四、快速开始

> 环境要求：Python ≥ 3.10（推荐 3.12）、uv、Node.js ≥ 18 和 npm。正式模式使用 Docker Compose 启动 MySQL、Milvus 和 Redis。

### 1. 准备配置并启动数据库

仅做离线演示时，跳到第 2 步，安装后端依赖后执行 `npm --prefix frontend ci` 和 `npm run dev:demo`。演示账号见第六节。

正式模式下，首次运行先将 `.env.example` 复制为 `.env`。已有配置请保留。先设置 `MYSQL_PASSWORD` 再初始化 MySQL 数据卷，已有数据卷需使用原密码。

```bash
docker compose up -d
docker compose ps             # 确认 redis、mysql、etcd、minio、milvus 健康
```

### 2. 安装后端依赖

```bash
uv sync --extra dev --no-install-project    # 本项目无可安装的 Python 包，跳过项目自身打包
```

> Windows 下用 `.venv\Scripts\python.exe` 执行后续命令；Linux/macOS 用 `.venv/bin/python`。

### 3. 安装前端依赖并填写模型配置

```bash
# 在项目根目录安装前端依赖，已安装可跳过
npm --prefix frontend ci
```

在 `.env` 中填写 `DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`，并为 `RAG_SECRET_KEY` 设置独立随机值。未设置签名密钥时，后端每次启动会生成新值，已有登录令牌会失效。不要将真实密钥写入 Git 跟踪的文件。

| 配置项 || 配置项 | 说明 |
| --- | --- |
| `llm.api_key` | **DeepSeek** API Key（也可用环境变量 `DEEPSEEK_API_KEY`） |
| `llm.base_url` | DeepSeek 兼容接口地址，默认 `https://api.deepseek.com/v1` |
| `llm.default_model` | 默认 `deepseek-chat`；`llm.models` 中同时提供 `deepseek-reasoner` |
| `embedding.api_key` / `embedding.base_url` | **DashScope** Key 与地址（向量化、重排、图片 OCR 共用，也可用 `DASHSCOPE_API_KEY`） |
| `mysql.*` | MySQL 连接信息（与 docker-compose 保持一致） |
| `milvus.host` / `milvus.port` | Milvus 地址，默认 `127.0.0.1:19530` |
| `embedding.provider` | `dashscope`（默认）/ `local_bge_m3` / `hash`（离线演示） |
| `milvus.provider` | `milvus`（默认）/ `memory`（无需 Milvus，本地演示与单测） |
| `rag.intent_dir` | 可用 `RAG_INTENT_DIR` 覆盖。模型缺失时使用 DeepSeek 规划 |
| `rag.redis_url` | 本机 Redis 默认使用 16379 端口，留空或不可用时回退到数据库高频问答 |
| `rerank.enabled` | 是否开启重排（项目配置默认开启 gte-rerank-v2） |
| `rag.chunk.*` / `rag.retrieval.*` | 默认切块与检索参数 |
| `captcha.debug_expose` | 仅调试用；生产请保持 `false` |

### 4. 启动后端

```bash
# 仅在正式库还没有管理员时运行，按提示输入新账号和 12～64 位密码
python scripts/create_admin.py

python run.py                 # http://127.0.0.1:8000/docs
```

首次启动会自动初始化数据库、数据表和运行目录。启动后可在 [本机接口文档](http://127.0.0.1:8000/docs) 查看路由，在 [健康检查](http://127.0.0.1:8000/api/health) 查看数据库与向量服务状态。

### 5. 启动前端

```bash
cd frontend
npm run dev                   # http://127.0.0.1:5173（/api 代理到 8000）
```

> 也可以**不切目录**，在项目根目录用 npm 统一操作（根目录 `package.json` 已内置转发脚本）：
>
> ```bash
> npm run dev            # 后端(8000) + 前端(5173) 同时启动，Ctrl+C 一起关闭
> npm run dev:backend    # 仅后端；npm run dev:frontend 仅前端；npm run dev:demo 演示模式
> npm test               # 跑单元测试（自动调用 .venv 里的 Python）
> npm run build          # 前端打包（等价于 cd frontend && npm run build）
> npm run smoke          # 真实环境端到端冒烟（需先启动服务）
> ```
>
> 根目录命令会自动定位 `.venv` 内的 Python，无需手动激活虚拟环境。

### 6. 体验

1. 使用已启用的账号登录。注册账号默认待审批，管理员在「系统管理 → 用户管理」通过申请后，用户才能登录。
2. 「知识库」→ 新建知识库 → 进入文档列表 → 上传 `data/samples/` 下的样例文档（可设置切块大小 / 重叠 / 稠密或混合检索）。
3. 解析完成后进入「对话」→ 勾选知识库 → 提问，答案右侧「引用来源」可查看命中的原文分块。

---

## 五、接口

常用接口见 [`docs/API.md`](docs/API.md)，统一响应：

```json
{ "code": 0, "message": "ok", "data": {} }
```

主要接口分组：

| 分组 | 路径 |
| --- | --- |
| 鉴权 | `GET /api/auth/captcha`、`POST /api/auth/register`、`POST /api/auth/login`、`GET /api/auth/me`、`POST /api/auth/logout` |
| 知识库 | `GET/POST /api/kb/`（支持 `?keyword=` 名称搜索）、`PUT/DELETE /api/kb/{id}` |
| 文档 | `GET/POST /api/kb/{id}/documents`、`POST /api/kb/{id}/documents/batch`（批量上传）、`GET /api/kb/documents/{id}/status`、`POST .../reparse`、`DELETE .../{id}` |
| 分块 | `GET /api/kb/documents/{id}/chunks`、`GET /api/kb/chunks/search`（跨库搜索）、`PUT/DELETE /api/kb/chunks/{id}`、`PUT /api/kb/chunks/{id}/enabled` |
| 对话 | `GET /api/chat/models`、`/api/chat/sessions...`、`POST /api/chat/stream`（SSE）、`GET /api/chat/sessions/{id}/export`（导出 Markdown）、`PUT /api/chat/messages/{id}/feedback`（赞/踩） |
| 标准问答 | `GET /api/admin/standard-qa/template`、`POST /api/admin/kb/{kb_id}/standard-qa/import` |
| 账号审批 | `PUT /api/admin/users/{user_id}/status` |
| 系统 | `GET /api/health`、`GET /api/system/stats`（用量统计） |
| 权限管理 | `GET/POST/PUT/DELETE /api/admin/roles`、`PUT /api/admin/roles/{id}/kbs`、`GET /api/admin/users`、`PUT /api/admin/users/{id}/roles`、`GET/PUT /api/admin/kb/{id}/permission`（详见 `docs/API.md` 第 9 节） |

SSE 正常顺序为 `start` → 调研时的 `agent` 进度 → 有引用时的 `retrieval` → `delta` 回答片段 → `done`。异常以 `error` 结束。普通问答的 `done.pipeline` 记录本轮分类和检索路径。

---

## 六、测试

```bash
.venv\Scripts\python.exe -m pytest tests/ -v          # Windows
python -m pytest tests/ -v                            # 全部用例（SQLite + 内存向量库 + 假大模型）
python -m pytest tests/ -v -m "not integration"       # 排除集成用例
```

接入 LangChain Core 后共收集 237 项测试，离线运行通过 235 项，跳过 2 项真实服务集成测试。测试数量与模型的分类准确率分别统计。

上线前的真实链路自检（会真实调用接口，消耗额度）：

```bash
.venv\Scripts\python.exe scripts/check_keys.py    # 校验 DashScope 向量化 + DeepSeek 对话 + reasoner
.venv\Scripts\python.exe scripts/smoke_e2e.py     # 建库→上传→解析入库→检索→流式问答→引用（SQLite + 内存向量库）
.venv\Scripts\python.exe scripts/smoke_new_features.py  # 新功能全链路：统计/批量上传/跨库搜索/流式问答/反馈/导出（需真实服务）
```

> `smoke_new_features.py` 需要本地测试环境开启 `captcha.debug_expose`。启用审批时还需通过环境变量 `RAG_SMOKE_ADMIN` 和 `RAG_SMOKE_PASSWORD` 指定测试管理员。不要在对外环境暴露验证码。

### 无 Docker 的本地演示模式

安装前后端依赖后，在项目根目录运行 `npm run dev:demo`，访问 <http://127.0.0.1:5173/>。初始演示账号见 [本机演示说明](docs/知屿-内部知识库毕设项目说明.html)（下载或在本地浏览器打开），仅用于本机虚构资料。演示库与正式库相互独立。

演示数据保存在 `RAG_DEMO_DIR` 指定目录的 SQLite 数据库中，启动时从已有分块恢复内存索引。演示模式仅接收 PDF、PPTX、DOCX、Markdown 和 TXT。普通提问可以命中管理员标准问答，未命中时按原文摘录，不做个人缓存复用、BERT 分类或 DeepSeek 生成。

测试覆盖：

| 文件 | 覆盖点 |
| --- | --- |
| `tests/test_security.py` | 密码哈希、JWT 签发/过期/非法密钥 |
| `tests/test_captcha.py` | 验证码生成、渲染、一次性校验、过期 |
| `tests/test_settings.py` | YAML 加载、环境变量展开（DeepSeek / DashScope 两套 Key）、占位 Key 识别、路径与连接串 |
| `tests/test_splitter.py` | 切块上限、重叠、页码保留、非法参数 |
| `tests/test_langchain.py` | 消息顺序、规划 JSON 校验、查询改写、流式传递与异常处理 |
| `tests/test_intent_bert.py` | 本地分类、置信度和降级路径 |
| `tests/test_answer_pipeline.py` | 查询规划、个人问答复用和父块检索 |
| `tests/test_standard_qa.py` | Excel 导入校验、权限与标准答案匹配 |
| `tests/test_parsers.py` | Markdown / TXT / PPTX / 破损 PDF / 不支持类型 |
| `tests/test_prompt.py` | 中文提示词结构、上下文拼接与截断、历史顺序 |
| `tests/test_retrieval.py` | 向量化、内存向量库增删、检索、阈值、禁用分块 |
| `tests/test_auth_api.py` | 注册/登录/验证码一次性/鉴权异常/当前用户 |
| `tests/test_kb_api.py` | 知识库 CRUD、上传入库、分块分页/编辑/启停/删除、越权隔离 |
| `tests/test_chat_api.py` | 模型参数、会话 CRUD、SSE 事件顺序、历史轮数、引用来源、404/422 |
| `tests/test_llm_client.py` | DeepSeek 请求体构造、推理模型省略采样参数、Key 占位识别、模型列表 |
| `tests/test_permission.py` | 权限矩阵：私有 404、全员只读、角色授权读/写、人员直授、admin 旁路、会话过滤越权 KB |
| `tests/test_kb_visibility.py` | 可见性隔离：知识库列表按权限过滤、只读用户上传 403、跨库搜索隔离、统计按可访问口径、/me 返回角色 |
| `tests/test_admin_rbac_api.py` | 管理接口：非 admin 403、角色 CRUD、内置角色禁删、用户角色分配、KB 授权明细 |
| `tests/test_rbac_migration.py` | 升级迁移：默认角色种子、存量用户回填 viewer、重复初始化幂等 |
| `tests/test_feedback_export.py` | 消息点赞/点踩/取消、反馈边界（用户消息/非法值/越权）、会话导出 Markdown 内容 |
| `tests/test_login_throttle.py` | 登录连续失败锁定、成功重置计数、验证码错误不连坐、锁定过期恢复 |
| `tests/test_system_stats.py` | 统计接口空数据/使用后计数、鉴权、按用户隔离 |
| `tests/test_batch_upload_search.py` | 批量上传（全部成功/部分失败/超量/参数非法）、跨库分块搜索（范围/分页/隔离）、知识库名称搜索 |
| `tests/test_clean_orphans.py` | 孤儿文件识别、空目录清理（含 dry-run） |
| `tests/test_db_migration.py` | 旧库自动补列（数据不丢失）、重复初始化幂等 |
| `tests/test_research_agent.py` | 调研规划、跨库引用、补查和权限隔离、历史记录与导出 |
| `tests/test_integration_e2e.py` | 真实 MySQL + Milvus + DeepSeek + DashScope 全链路（`RAG_E2E=1` 时启用） |

离线联调可运行 `npm run dev:demo`。仅将向量化改为 `hash`、向量库改为 `memory` 时，在线对话模型仍需要 API Key。

### 历史端到端样例（真实 DashScope 向量化 + 真实 DeepSeek 回答）

上传 `data/samples/产品保修政策.md`（切块 300 / 重叠 50 / 混合检索）后提问「产品保修期是多久？延保怎么买？」：

```
[ingest] status=success chunks=6
[stream] 事件顺序=['start', 'retrieval', 'delta']... 末事件=done，增量 135 段
[citations] 命中 3 条：延保服务(0.71) / 保修期限(0.62) / 保修政策总述(0.58)
[answer] **保修期**：公司所有电子产品自购买之日起提供一年（12 个月）免费保修服务[2]。
         **延保购买方式**：可在购买产品后 30 天内购买「安心延保」服务，延长至两年，费用为售价的 5%[1]。
```

### 历史前后端联通样例（经 Vite 代理 5173 → 后端 8000）

```
[1/5] 注册成功   [2/5] 登录成功   [3/5] 上传解析：status=success chunks=6
[4/5] SSE 流式：事件=['start','retrieval','delta']…['done']，增量 128 段，首段耗时 4.17s
      给出 5 条引用（产品保修政策.md #1~#5）
[5/5] 消息持久化：['user', 'assistant']
```

说明流式响应可正常穿过 Vite 代理逐段到达浏览器（未被缓冲）。

---

## 七、日志

- 控制台 + `logs/rag_qa.log`（按天滚动，保留 14 天）+ `logs/rag_qa_error.log`（错误单独留存）。
- 关键链路均记录：文档上传/解析耗时/分块数、向量化批次、检索命中数与最高分、大模型调用参数、异常堆栈。

---

## 八、常见问题

1. **向量维度不一致**：`config.yaml` 修改 `embedding.dimension` 后，请为新维度创建单独的集合并重新向量化文档。保留旧集合直至迁移验证完成。
2. **图片解析报 OCR 失败**：OCR 走 DashScope 云端 `qwen-vl-ocr-latest`，需要 `parser.ocr.api_key`（或 `DASHSCOPE_API_KEY`）有效；如本地已装 tesseract，可将 `parser.ocr.provider` 改为 `pytesseract`。
3. **对话报错「未配置 DeepSeek API Key」**：填写 `config.yaml -> llm.api_key` 或环境变量 `DEEPSEEK_API_KEY`。
4. **选择 deepseek-reasoner 后温度参数无效**：推理模型不支持 `temperature` / `top_p`，后端会自动忽略。
5. **`.ppt` 无法解析**：请另存为 `.pptx`（python-pptx 不支持旧二进制格式）。
6. **回答提示「未在知识库中找到相关内容」**：确认对话页已勾选知识库、文档解析状态为「已完成」、分块未被停用。
7. **流式回答不输出**：检查 `DEEPSEEK_API_KEY` 是否正确（对话）+ `DASHSCOPE_API_KEY` 是否有效（向量化）；接口会以 `error` 事件返回中文原因。
8. **上传后解析失败提示未配置 DashScope Key**。默认向量化、重排和图片 OCR 各自调用通义服务。仅修改 `embedding.provider` 不会改变后两者。纯离线体验请运行 `npm run dev:demo`。
9. **登录提示「登录失败次数过多，账号已锁定」**：同一账号连续输错 5 次密码会锁定 10 分钟（`config.yaml -> app.login_max_attempts` / `app.login_lock_minutes` 可调整，重启服务也会立即解锁）；验证码输错不计入失败次数。
10. **升级后启动报「Unknown column」**：新版本启动时会自动为已有数据表补充新增列（如 `chat_messages.feedback`、`knowledge_bases.visibility`），一般无需手工处理；若自动补列失败，可按日志中的表名/列名手工执行 `ALTER TABLE`。
11. **升级后看不到别人共享的知识库**：RBAC 升级后存量知识库默认 `private`（默认所有者和管理员可见），需所有者（或管理员）在知识库卡片「权限」中设置可见范围与角色授权。
12. **如何创建管理员**。正式库首次运行 `python scripts/create_admin.py` 创建新账号。已有账号由其他管理员在「系统管理 → 用户管理」授予 `admin`，注册时填写特定用户名不会获得管理权限。

---

## 九、后续可扩展方向

- 结构化知识（表格问答、SQL Agent）、Graph RAG（实体关系图谱检索）
- 多轮检索决策（Agentic RAG：检索-反思-再检索）
- 问答反馈闭环（点赞/纠错回流微调检索）

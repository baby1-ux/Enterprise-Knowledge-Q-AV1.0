# 企业内部知识问答系统（RAG）

基于 **企业自有内容知识库** 的检索增强问答系统：上传离线文档 → 自动解析切块 → 向量化入库 → 多知识库检索 → **DeepSeek 流式作答**，答案带引用来源。

- 场景价值：客服售后、产品手册、规章制度、培训资料等「企业内部知识多、查起来慢、答起来不一致」的问题，用一套可溯源的知识问答替代人工翻文档。
- 全栈实现：FastAPI + MySQL + Milvus + DeepSeek（后端）、Vue 3 + Vite + Element Plus（前端）、pytest（测试）。

> **模型分工**：对话生成使用 **DeepSeek**（`deepseek-chat` 默认，可选 `deepseek-reasoner`）；
> 文本向量化、重排与图片 OCR 使用 **DashScope**（DeepSeek 暂未提供向量化 / 多模态 OCR 接口）。
> 因此需要两个 Key：`DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`（也可把 `embedding.provider` 改为 `local_bge_m3` 或 `hash` 免掉后者）。

---

## 一、核心能力

| 模块 | 能力 |
| --- | --- |
| 账号体系 | 注册（4 字段：账号/密码/确认密码/图形验证码）、登录（3 字段）、图形验证码（一次性、5 分钟有效）、JWT 登录态、**登录防爆破**（同一账号连续失败 5 次锁定 10 分钟，验证码错误不连坐） |
| 权限体系（RBAC） | **角色-知识库授权**：`admin`/`staff`/`viewer` 系统角色 + 自定义角色；知识库三档可见范围（私有 / 角色共享 / 全员只读）+ 人员直授；不同身份只能检索自己可访问的知识库；管理员可统一管理角色与授权 |
| 知识库 | 多知识库；**名称关键字搜索**；文档列表；删除级联清理分块与向量；每库默认检索方式 |
| 文档解析 | PDF、PPTX、Markdown、TXT、DOC（Word 97–2003 正文及表格文字）、DOCX、图片（OCR）；按页/按标题保留来源位置；**批量上传**（单次最多 20 个，单文件失败不影响其它） |
| 切块 | 中文友好的句子级切块，可配置切块大小与重叠大小（100~2000 / 0 ≤ overlap < size） |
| 向量化 | 默认 DashScope `text-embedding-v4`（DeepSeek 无向量化接口）；可切本地 BGE-M3；离线哈希向量（免密钥演示） |
| 检索 | 稠密检索与混合检索（向量 + BM25），支持直接检索、假设答案、子问题、回溯检索，父块去重后重排 |
| 知识检索 | **跨库分块搜索**：按内容关键字检索用户名下全部（或指定）知识库的分块，结果可跳转文档 |
| 问答 | **DeepSeek** `deepseek-chat` 默认、`deepseek-reasoner` 可选，SSE 流式输出；支持温度 / topP / 最长输出 token / 历史对话轮数；多知识库同时检索 |
| 跨库调研 Agent | 将复合问题拆成最多 4 项，逐项检索并按需补查，列出原文、出处和未命中项。可展开调研记录，支持离线答辩 |
| 溯源 | 回答中的 `[1][2]` 与引用面板（文档名、页码、相似度、原文预览）一一对应 |
| 问答反馈 | 助手回答支持**点赞 / 点踩 / 取消**，反馈落库持久化 |
| 对话导出 | 一键导出会话为 **Markdown 文件**（含问答、引用来源清单与推理参数） |
| 统计面板 | **用量统计**：知识库 / 文档 / 分块 / 会话 / 消息 / 累计回答 / 今日回答（按用户隔离） |
| 知识维护 | 分块分页预览、关键字搜索、编辑（自动重新向量化）、启停（不参与检索）、删除 |
| 工程化 | YAML 集中配置 + `.env` 覆盖、控制台与文件双通道日志（按天滚动 + 错误单独留存）、统一响应结构、中文提示词与错误信息、**升级自动补列**（新增字段无需手工 ALTER TABLE） |

---

## 二、检索链路（RAG 流水线）

```
离线侧（知识入库）                              在线侧（问答生成）
─────────────────────────────                  ─────────────────────────────
上传文件 (PDF/PPT/MD/图片/DOC/DOCX/TXT)         用户问题
    │                                              │
    ├─ 根据格式解析文字                             ├─ 校验知识库权限，读取会话
    ├─ 在解析段落或页内切分父块                     ├─ 标准问答 → Redis → BM25 高频问题，命中则返回答案和来源
    ├─ 父块拆成带重叠的子块                         ├─ 本地 BERT 五分类 → 低置信度由 DeepSeek 规划
    ├─ 通义向量化子块并写入 Milvus                 ├─ 资料问题 → 直接 / 假设答案 / 子问题 / 回溯
    └─ MySQL 记录子块文字及父块编号                 ├─ 向量 + BM25 双路召回（也可以选择纯稠密）
                                                   ├─ 按父块编号回查有效正文、去重、用原问题重排
                                                   ├─ 取 Top 5，再按上下文预算裁剪引用列表
                                                   ├─ 组装中文提示词（角色规则 + 参考资料[1..n] + 历史轮数）
                                                   ├─ DeepSeek 流式生成（SSE: start/retrieval/delta/done）
                                                   └─ 落库答案 + 引用信息，前端逐字渲染并可展开引用
```

### 从 Excel 导入标准问答

管理员在「系统管理 → 标准问答」下载模板，选择目标知识库并上传单工作表的 `.xlsx` 文件。第一行保留「问题」「标准答案」，从第二行起每行一对。每批最多 1000 行、2 MB，问题不超过 512 字，答案不超过 8000 字。带前导零的编号请按文本填写。公式、缺项或同表重复问题会使整批取消，并显示错误行号。库内同题默认跳过，勾选更新后可替换答案，其他条目不变。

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

**训练复现** 使用独立训练环境 Python 3.12、torch 2.5.1+cu121、transformers 4.49.0、tokenizers 0.21.4、numpy 2.2.6、msgpack 1.2.4、onnx 1.19.1、onnxruntime 1.31.1。训练目录下的 `rbt3/` 需保留上游版本 `0aa0527ff4170f29e1dfd3eb6ef60dc67e1bf75c` 的 config.json、vocab.txt、flax_model.msgpack。数据由同目录的 make_data.py 合成，dataset/ 内分 train.csv、validation.csv、test.csv，列名为 label、question。可复制到新目录后用下列命令训练，避免覆盖当前模型。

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

在相同账号、库、模型及采样设置下，独立问题产生两次带有效引用的完整回答后，第三次相同提问可命中 Redis。也可给首次回答点赞，再开新会话提同一问题，观察 BM25 命中。系统在当前范围最近 500 条可复用问答里匹配，归一化分数须大于 0.85，且仅允许标点、语气词和预设的同义说法有差异。Redis 只保存一小时的消息编号，读取时复查来源。资料变更、撤权、追问或调研模式会限制复用。升级前的历史消息不参与统计。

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
├── docs/API.md                 # 前后端接口契约（唯一约定）
├── data/                       # 离线文档目录 + samples 样例文档
├── backend/app/
│   ├── main.py                 # FastAPI 入口：中间件、异常处理、路由、建表
│   ├── core/                   # 配置、日志、安全（密码/JWT）、验证码、统一异常
│   ├── db/                     # SQLAlchemy 模型与会话
│   ├── schemas/                # Pydantic 请求/响应契约
│   ├── api/                    # 依赖注入 + 路由（auth / kb / chat / system）
│   └── services/               # 解析、切块、向量化、向量库、检索、重排、提示词、LLM、业务
├── frontend/
│   └── src/                    # Vue3：views(6) + components(5) + api + stores + styles
├── scripts/
│   ├── check_keys.py           # 两个 API Key 连通性自检（向量化 + 对话 + 推理模型）
│   ├── dev.js / py.js          # 跨平台一键启动 / Python 解析（供根目录 npm 命令使用）
│   ├── smoke_e2e.py            # 端到端冒烟：建库→上传→解析入库→检索→流式问答→引用
│   ├── smoke_new_features.py   # 新功能冒烟：统计/批量上传/跨库搜索/反馈/导出（真实服务）
│   ├── dev_local.py            # 本地演示模式启动（SQLite + 内存向量库，无需 Docker）
│   ├── dev.ps1                 # 一键启动前后端（Windows PowerShell，支持 -Demo/-Install）
│   ├── clean_orphans.py        # 清理数据库已无记录的上传文件（--dry-run 预演）
│   └── ui_flow_check.py        # 前后端联调自检（经 Vite 代理跑完整业务流）
└── tests/                      # pytest 单元测试与接口测试（默认离线可跑）
```

---

## 四、快速开始

> 环境要求：Python ≥ 3.10（推荐 3.12/3.13）、Node ≥ 18、Docker（MySQL / Milvus）。

### 1. 启动 Redis、MySQL 与 Milvus

```bash
docker compose up -d          # 首次会拉取镜像
docker compose ps             # redis / mysql / etcd / minio / milvus 均为 healthy
```

### 2. 安装后端依赖

```bash
uv sync --extra dev --no-install-project    # 本项目无可安装的 Python 包，跳过项目自身打包
# 或在已激活的 venv 中：pip install ".[dev]" --no-build-isolation
```

> Windows 下用 `.venv\Scripts\python.exe` 执行后续命令；Linux/macOS 用 `.venv/bin/python`。

### 3. 填写配置

```bash
copy .env.example .env        # Windows；Linux/macOS 用 cp
```

编辑 `config.yaml`（或 `.env`）中的关键项：

| 配置项 | 说明 |
| --- | --- |
| `llm.api_key` | **DeepSeek** API Key（也可用环境变量 `DEEPSEEK_API_KEY`） |
| `llm.base_url` | DeepSeek 兼容接口地址，默认 `https://api.deepseek.com/v1` |
| `llm.default_model` | 默认 `deepseek-chat`；`llm.models` 中同时提供 `deepseek-reasoner` |
| `embedding.api_key` / `embedding.base_url` | **DashScope** Key 与地址（向量化、重排、图片 OCR 共用，也可用 `DASHSCOPE_API_KEY`） |
| `mysql.*` | MySQL 连接信息（与 docker-compose 保持一致） |
| `milvus.host` / `milvus.port` | Milvus 地址，默认 `127.0.0.1:19530` |
| `embedding.provider` | `dashscope`（默认）/ `local_bge_m3` / `hash`（离线演示） |
| `milvus.provider` | `milvus`（默认）/ `memory`（无需 Milvus，本地演示与单测） |
| `rag.redis_url` | 本机 Redis 默认使用 16379 端口，留空或不可用时回退到数据库高频问答 |
| `rerank.enabled` | 是否开启重排（项目配置默认开启 gte-rerank-v2） |
| `rag.chunk.*` / `rag.retrieval.*` | 默认切块与检索参数 |
| `captcha.debug_expose` | 仅调试用；生产请保持 `false` |

### 4. 启动后端

```bash
python run.py                 # http://127.0.0.1:8000/docs
```

首次启动会自动创建数据库、数据表、上传与日志目录。

### 5. 启动前端

```bash
cd frontend
npm install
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

1. 注册账号（需填图形验证码）→ 登录。
2. 「知识库」→ 新建知识库 → 进入文档列表 → 上传 `data/samples/` 下的样例文档（可设置切块大小 / 重叠 / 稠密或混合检索）。
3. 解析完成后进入「对话」→ 勾选知识库 → 提问，答案右侧「引用来源」可查看命中的原文分块。

---

## 五、接口

完整契约见 [`docs/API.md`](docs/API.md)，统一响应：

```json
{ "code": 0, "message": "ok", "data": {} }
```

主要接口分组：

| 分组 | 路径 |
| --- | --- |
| 鉴权 | `GET /api/auth/captcha`、`POST /api/auth/register`、`POST /api/auth/login`、`GET /api/auth/me` |
| 知识库 | `GET/POST /api/kb/`（支持 `?keyword=` 名称搜索）、`PUT/DELETE /api/kb/{id}` |
| 文档 | `GET/POST /api/kb/{id}/documents`、`POST /api/kb/{id}/documents/batch`（批量上传）、`GET /api/kb/documents/{id}/status`、`POST .../reparse`、`DELETE .../{id}` |
| 分块 | `GET /api/kb/documents/{id}/chunks`、`GET /api/kb/chunks/search`（跨库搜索）、`PUT/DELETE /api/kb/chunks/{id}`、`PUT /api/kb/chunks/{id}/enabled` |
| 对话 | `GET /api/chat/models`、`/api/chat/sessions...`、`POST /api/chat/stream`（SSE）、`GET /api/chat/sessions/{id}/export`（导出 Markdown）、`PUT /api/chat/messages/{id}/feedback`（赞/踩） |
| 系统 | `GET /api/health`、`GET /api/system/stats`（用量统计） |
| 权限管理 | `GET/POST/PUT/DELETE /api/admin/roles`、`PUT /api/admin/roles/{id}/kbs`、`GET /api/admin/users`、`PUT /api/admin/users/{id}/roles`、`GET/PUT /api/admin/kb/{id}/permission`（详见 `docs/API.md` 第 9 节） |

SSE 事件：`start` → `retrieval` → `delta`… → `done`（异常为 `error`）。

---

## 六、测试

```bash
.venv\Scripts\python.exe -m pytest tests/ -v          # Windows
python -m pytest tests/ -v                            # 全部用例（SQLite + 内存向量库 + 假大模型）
python -m pytest tests/ -v -m "not integration"       # 排除集成用例
```

**最近一次实测结果：195 个用例，193 passed、2 skipped（集成用例默认跳过），耗时约 85s。**

上线前的真实链路自检（会真实调用接口，消耗额度）：

```bash
.venv\Scripts\python.exe scripts/check_keys.py    # 校验 DashScope 向量化 + DeepSeek 对话 + reasoner
.venv\Scripts\python.exe scripts/smoke_e2e.py     # 建库→上传→解析入库→检索→流式问答→引用（SQLite + 内存向量库）
.venv\Scripts\python.exe scripts/smoke_new_features.py  # 新功能全链路：统计/批量上传/跨库搜索/流式问答/反馈/导出（需真实服务）
```

> `smoke_new_features.py` 需要后端以 `captcha.debug_expose: true` 启动（脚本化登录要读取验证码明文，仅限本地调试）。

### 无 Docker 的本地演示模式

没有 MySQL / Milvus 时，可用演示模式跑通全流程（业务数据落 SQLite，向量落内存）：

```bash
# 终端 1：后端（内存向量库，进程重启后需重新上传文档）
.venv\Scripts\python.exe scripts/dev_local.py

# 终端 2：前端
cd frontend && npm run dev      # http://127.0.0.1:5173

# 终端 3（可选）：自动跑一遍「注册→登录→建库→上传→流式问答」，确认前后端联通
$env:RAG_DEMO_EXPOSE_CAPTCHA = "1"   # 需用该环境变量重启后端，脚本才能读到验证码明文
.venv\Scripts\python.exe scripts/ui_flow_check.py --base http://127.0.0.1:5173
```

测试覆盖：

| 文件 | 覆盖点 |
| --- | --- |
| `tests/test_security.py` | 密码哈希、JWT 签发/过期/非法密钥 |
| `tests/test_captcha.py` | 验证码生成、渲染、一次性校验、过期 |
| `tests/test_settings.py` | YAML 加载、环境变量展开（DeepSeek / DashScope 两套 Key）、占位 Key 识别、路径与连接串 |
| `tests/test_splitter.py` | 切块上限、重叠、页码保留、非法参数 |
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

### 端到端实测样例（真实 DashScope 向量化 + 真实 DeepSeek 回答）

上传 `data/samples/产品保修政策.md`（切块 300 / 重叠 50 / 混合检索）后提问「产品保修期是多久？延保怎么买？」：

```
[ingest] status=success chunks=6
[stream] 事件顺序=['start', 'retrieval', 'delta']... 末事件=done，增量 135 段
[citations] 命中 3 条：延保服务(0.71) / 保修期限(0.62) / 保修政策总述(0.58)
[answer] **保修期**：公司所有电子产品自购买之日起提供一年（12 个月）免费保修服务[2]。
         **延保购买方式**：可在购买产品后 30 天内购买「安心延保」服务，延长至两年，费用为售价的 5%[1]。
```

### 前后端联通实测（经 Vite 代理 5173 → 后端 8000）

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

1. **向量维度不一致**：`config.yaml` 修改 `embedding.dimension` 后，请更换 `milvus.collection` 名称或清空集合，否则启动检索时会提示维度不匹配。
2. **图片解析报 OCR 失败**：OCR 走 DashScope 云端 `qwen-vl-ocr`，需要 `parser.ocr.api_key`（或 `DASHSCOPE_API_KEY`）有效；如本地已装 tesseract，可将 `parser.ocr.provider` 改为 `pytesseract`。
3. **对话报错「未配置 DeepSeek API Key」**：填写 `config.yaml -> llm.api_key` 或环境变量 `DEEPSEEK_API_KEY`。
4. **选择 deepseek-reasoner 后温度参数无效**：推理模型不支持 `temperature` / `top_p`，后端会自动忽略（官方行为，不是 bug）。
5. **`.ppt` 无法解析**：请另存为 `.pptx`（python-pptx 不支持旧二进制格式）。
6. **回答提示「未在知识库中找到相关内容」**：确认对话页已勾选知识库、文档解析状态为「已完成」、分块未被停用。
7. **流式回答不输出**：检查 `DEEPSEEK_API_KEY` 是否正确（对话）+ `DASHSCOPE_API_KEY` 是否有效（向量化）；接口会以 `error` 事件返回中文原因。
8. **上传后解析失败提示未配置 DashScope Key**：向量化仍依赖 DashScope；如只用 DeepSeek 一个 Key，可把 `embedding.provider` 改为 `local_bge_m3`（需下载模型）或 `hash`（仅演示，语义检索能力弱）。
9. **登录提示「登录失败次数过多，账号已锁定」**：同一账号连续输错 5 次密码会锁定 10 分钟（`config.yaml -> app.login_max_attempts` / `app.login_lock_minutes` 可调整，重启服务也会立即解锁）；验证码输错不计入失败次数。
10. **升级后启动报「Unknown column」**：新版本启动时会自动为已有数据表补充新增列（如 `chat_messages.feedback`、`knowledge_bases.visibility`），一般无需手工处理；若自动补列失败，可按日志中的表名/列名手工执行 `ALTER TABLE`。
11. **升级后看不到别人共享的知识库**：RBAC 升级后存量知识库默认 `private`（仅所有者可见），需所有者（或管理员）在知识库卡片「权限」中设置可见范围与角色授权。
12. **想给自己加管理员**：在 `config.yaml -> app.admin_usernames` 写入账号名后重启服务，该账号**重新注册**（或由已有管理员在「系统管理 → 用户管理」中授予 `admin` 角色）即可。

---

## 九、后续可扩展方向

- 结构化知识（表格问答、SQL Agent）、Graph RAG（实体关系图谱检索）
- 多轮检索决策（Agentic RAG：检索-反思-再检索）
- 权限隔离到知识库级共享、问答反馈闭环（点赞/纠错回流微调检索）

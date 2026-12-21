# 甲方 4×RTX 5090 本地大模型部署与双模块接入指南

本目录提供面向甲方 **4 张 NVIDIA GeForce RTX 5090（4 × 32 GB = 128 GB GDDR7 显存）** 服务器的本地 OpenAI 兼容推理服务编排模板，以及**知识库问答系统**与**食品安全风险预警模型**双模块共享调用的切换方案。

---

## 一、硬件与系统环境要求

1. **GPU 与驱动**：
   - 4 × NVIDIA GeForce RTX 5090（Blackwell 架构，`sm_120`）；
   - Linux 宿主机建议安装 **NVIDIA Driver ≥ 570.x**，支持 **CUDA 12.8+**；
   - 已安装 Docker Engine 与 `nvidia-container-toolkit`（执行 `docker run --rm --gpus all nvidia/cuda:12.8.0-base-ubuntu24.04 nvidia-smi` 可见 4 张 RTX 5090）。
2. **推荐模型规格（适配 4×32 GB 显存，`--tensor-parallel-size 4`）**：
   - **高精主力方案**：`Qwen2.5-72B-Instruct-AWQ` 或 `Qwen2.5-72B-Instruct-FP8`（4 卡 TP=4 权重约占 40~74 GB，剩余显存充足支持 `32K` 上下文并发 KV Cache，适合复杂法规多轮推理与预警多因素分析）；
   - **全精度方案**：`Qwen2.5-32B-Instruct`（BF16 原生精度约占 64 GB，4 卡 TP=4 吞吐高、延迟低）。

---

## 二、协议兼容机制说明

系统后端已内置标准 OpenAI Chat Completions 协议自适应逻辑：
- **问答系统（`app/main.py` → `build_chat_payload`）** 与 **预警系统（`warning-integration/prepare.mjs`）** 均会自动检测 `MODEL_BASE_URL` 域名；
- 仅当连接云端 `https://api.deepseek.com` 时才附带 DeepSeek 专有参数 `"thinking": {"type": "disabled"}`；
- 当 `MODEL_BASE_URL` 指向甲方本地 vLLM / SGLang / Ollama 服务（如 `http://vllm-5090:8000/v1` 或 `http://127.0.0.1:8001/v1`）时，自动发送标准 OpenAI 负载（仅含 `model`、`messages`、`max_tokens`、`stream`），不会触发本地推理引擎的未知字段校验错误（HTTP 400）。

---

## 三、部署与启动步骤

### 1. 准备本地模型权重与内部权限配置
将预先下载的模型权重放置于宿主机目录（例如 `/opt/models/Qwen2.5-72B-Instruct-AWQ`），并在项目根目录准备配置文件：

```bash
# 1. 复制本地 5090 共享模型配置到项目根目录 .model.env
cp deploy/local-5090/.model.env.local-5090.example .model.env

# 2. 生成随机本地推理鉴权密钥并同步写入环境变量或 .model.env
# （确保 LOCAL_VLLM_API_KEY 与 .model.env 中的 MODEL_API_KEY 一致）

# 3. 甲方内部封闭部署建议在 .env 中关闭公开员工自助注册，仅由管理员在后台分配账号：
# ALLOW_SELF_REGISTER=false
```

### 2. 一键启动 4×RTX 5090 推理服务 + 问答系统 + 预警系统
在仓库根目录执行：

```bash
export LOCAL_LLM_WEIGHTS_DIR=/opt/models/Qwen2.5-72B-Instruct-AWQ
export LOCAL_SERVED_MODEL_NAME=qwen2.5-72b-instruct
export LOCAL_VLLM_API_KEY=请替换为现场随机密钥

docker compose \
  -f compose.yaml \
  -f compose.warning.yaml \
  -f deploy/local-5090/compose.vllm-5090.yaml \
  up -d --build --wait
```

> **说明**：若推理服务已在甲方宿主机通过 systemd 独立运行于 `127.0.0.1:8001`，无需叠加 `compose.vllm-5090.yaml`；若问答与预警采用 `deploy/native/` 原生部署，直接在 `/etc/seasoning/model.env` 中将 `MODEL_BASE_URL` 设为 `http://127.0.0.1:8001/v1` 并执行 `systemctl restart seasoning-qa seasoning-warning` 即可。

---

## 四、双模块连通性验收与回退

1. **推理服务本机自检**：
   ```bash
   curl -sS http://127.0.0.1:8001/v1/models \
     -H "Authorization: Bearer $LOCAL_VLLM_API_KEY"
   ```
2. **业务后台一键双模块验证**：
   - 使用管理员账号登录系统，进入 **「开发者工作台 → 系统管理 → 模型管理」**；
   - 核对「标准问答」与「风险预警」面板显示的模型名称均为 `qwen2.5-72b-instruct`、接口地址为本地推理端点；
   - 分别点击两个面板的 **「测试已保存配置」**，均提示 `已保存的配置测试通过。` 即代表问答与预警双模块已成功切入本地 4×RTX 5090 推理集群。
3. **快速回退云端 API（应急预案）**：
   - 如需在硬件维护期间临时切回云端 API，只需将 `.model.env` 恢复为云端 `MODEL_BASE_URL`、`MODEL_NAME` 与 `MODEL_API_KEY`，执行 `docker compose -f compose.yaml -f compose.warning.yaml up -d` 重载环境变量即可，知识库数据与历史会话不受任何影响。

---

## 五、切换本地检索向量模型（`BAAI/bge-m3`）与可选重排器（Reranker）

在无独立显卡环境中，系统默认使用 `BAAI/bge-small-zh-v1.5`（CPU、512 维）配合 `CHUNK_MAX_CHARS=420` / `CHUNK_OVERLAP_CHARS=50` 运行，避免超过 512 token 截断窗口；待迁入甲方 **4×RTX 5090** 服务器后，可按需无缝升级为更强多语种长上下文向量模型（如 `BAAI/bge-m3`，1024 维、8192 token 上下文）与可选重排服务（如 `BAAI/bge-reranker-v2-m3`）。

### 1. 环境变量配置（写入 `.env`）

```env
# 1) 检索向量模型与切片参数
EMBEDDING_MODEL=/opt/models/bge-m3          # 或直接填 BAAI/bge-m3
EMBEDDING_DEVICE=cuda:0                     # GPU 节点可用 cuda:0，纯 CPU 保持 cpu
CHUNK_MAX_CHARS=420                         # bge-m3 场景可按业务需要调整至 420~800
CHUNK_OVERLAP_CHARS=50

# 2) 可选重排器（关闭时 RERANKER_ENABLED=false 零开销直通）
RERANKER_ENABLED=true
RERANKER_BASE_URL=http://127.0.0.1:8002/v1  # 兼容 vLLM / TEI / Jina / Cohere 的 /rerank 接口
RERANKER_MODEL=BAAI/bge-reranker-v2-m3
RERANKER_API_KEY=请替换为本地重排服务密钥
RERANKER_TIMEOUT=5.0
```

> **注意**：若在容器内直接使用 `EMBEDDING_DEVICE=cuda:0`，需确保 `app` 容器安装 CUDA 版 PyTorch 并配置 GPU 透传（或将 `EMBEDDING_DEVICE` 设为 `cpu`）。

### 2. 切换向量模型维度与全量重建索引步骤

从 `BAAI/bge-small-zh-v1.5`（512 维）切换至 `BAAI/bge-m3`（1024 维）前，请先备份数据库并执行维度升级与索引重建：

```bash
# 1. 备份 PostgreSQL 数据
docker exec seasoning-qa-system-postgres-1 pg_dump -U kb food_kb > backup_before_bge_m3.sql

# 2. 更新表结构向量维度（同步将 app/schema.sql 中 embedding vector(512) 调整为 vector(1024)）
docker exec seasoning-qa-system-postgres-1 psql -U kb -d food_kb -c \
  "ALTER TABLE kb_chunk ALTER COLUMN embedding TYPE vector(1024) USING NULL;"
# 若需暂存空值，先临时去掉 NOT NULL，重建完成后再恢复 NOT NULL 约束。

# 3. 重建服务并全量重算全部已发布切片的语义向量（自动完整保留人工审核放行切片正文与 reviewed_at 标记）
docker compose -f compose.yaml -f compose.warning.yaml up -d --build --wait
docker exec seasoning-qa-system-app-1 python scripts/rebuild_chunks_v2.py --reembed-all

# 4. 验收：体检 + 全套闭环回归
docker exec seasoning-qa-system-app-1 python scripts/kb_health_audit.py
python3 evals/foodmate_pdf_eval.py --suite all
```

### 3. 重排器服务启动与平稳降级
- 可在 5090 节点独立启动 vLLM / HuggingFace TEI 重排服务监听 `http://127.0.0.1:8002/v1/rerank`；
- 当 `RERANKER_ENABLED=false` 时，检索流程跳过重排逻辑、零额外延迟；
- 当 `RERANKER_ENABLED=true` 但重排服务超时或不可达时，`app/search.py` 的 `rerank_candidates()` 会自动记录警告并平稳回退至原混合检索排序，不影响正常问答。

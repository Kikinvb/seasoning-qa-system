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

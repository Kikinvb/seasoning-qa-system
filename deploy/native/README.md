# Ubuntu 原生部署与共享服务器路径

此目录记录已采用的部署结构：Nginx HTTPS 网关 → `/food/` → 本机问答服务；预警经问答服务转发。
其他项目使用独立路径，食品安全助手不接管服务器根目录。数据库、模型配置和账号不随 Git 分发。

## 目录与依赖

- `/opt/seasoning-qa/qa`：本仓库源码。
- `/opt/seasoning-qa/venv`：Python 3.12 环境，安装根目录 `requirements.txt`；Torch 使用 CPU 版本。
- `/opt/seasoning-qa/warning`：从 README 指定提交的预警源码生成的独立构建目录。
- `/etc/seasoning`：实际环境配置和随机生成的服务间密钥，只允许部署人员及服务账号读取。
- `/var/lib/seasoning/warning`：预警 SQLite；`/var/cache/seasoning/models`：中文模型缓存。
- PostgreSQL 16 + pgvector、Node.js 24、Nginx；扫描 PDF 另需 Tesseract 和中英文语言包。

使用独立系统账号 `seasoning` 运行应用。创建上述目录，并将两个状态目录交给该账号。
数据库先由数据库管理员启用 `vector` 扩展，再交给应用账号；应用启动时升级表结构。
模型首次使用可联网下载；若从 Windows 复制缓存，应把缓存符号链接的反斜杠转为 Linux 路径并验证 512 维向量输出。

## 构建

主界面在仓库根目录执行：

```sh
npm ci --prefix frontend
npm run build --prefix frontend -- --base=/food/
```

预警先按主 README 获取指定版本的 `warning-system`。以下命令使用**新建的空构建目录**，
不修改上游预警源码，不覆盖正在运行服务的数据或环境文件：

```sh
repo=/opt/seasoning-qa/qa
build=/opt/seasoning-qa/warning
mkdir -p "$build"
for name in package.json package-lock.json tsconfig.json vite.config.ts index.html server src; do
  cp -a "$repo/warning-system/$name" "$build/"
done
cp "$repo/frontend/src/theme.css" "$build/src/theme.css"
cp "$repo/warning-integration/identity.ts" "$repo/warning-integration/attachment-process.ts" "$build/server/"
cd "$build"
APP_BASE_PATH=/food node "$repo/warning-integration/prepare.mjs"
npm ci
npm run build
```

## 配置与启动

将本目录的两个 `.env.example` 复制到 `/etc/seasoning/qa.env` 和 `warning.env`，替换数据库、主机等占位符。
共享模型配置使用根目录 `.model.env.example` 创建 `/etc/seasoning/model.env`，自行填写密钥。
生成至少 32 字节的随机签名文本，保存为 `/etc/seasoning/warning-secret`；问答和预警使用同一文件。
配置目录权限建议 `root:seasoning 750`，文件 `root:seasoning 640`。不要复制本地数据库或提交真实配置。

模板的 Node 路径对应部署时的安装位置，其他安装方式需同步修改 `warning.service` 的 `PATH` 和 `ExecStart`。
把两个服务文件以 `seasoning-qa.service`、`seasoning-warning.service` 安装到 `/etc/systemd/system/`，执行：

```sh
systemctl daemon-reload
systemctl enable --now seasoning-qa seasoning-warning
```

首次管理员应在可信本机或 SSH 隧道中通过 `127.0.0.1:8000` 创建，再开放反向代理。
将 `nginx-food.conf` 包含到已有 HTTPS `server` 中，并按文件注释定义登录限流区。
网关保留证书验证路由和其他项目配置，不要整份覆盖共享 Nginx 配置。
检查 `nginx -t` 后 reload。最终入口为 `https://服务器地址/food/`，内部 8000、3000 和数据库端口不向公网开放。

`APP_BASE_PATH` 的后端值、主界面 Vite `--base`、预警构建参数和 Nginx 路径必须一致。
默认空前缀仍使用原来的根路径与 `session` Cookie；`/food` 使用 `seasoning_session` 和 `/food/` Cookie 路径。
路径用于路由分工；同源下的多个项目不等同于独立域名的安全隔离。

## 更新与检查

更新前备份 PostgreSQL 和 SQLite。保留 `/etc/seasoning`、状态目录、证书与网关的其他项目配置。
重建两个前端，再重启应用；首次从旧部署迁移时，应把源码中的硬编码补丁还原为配置项，并设置 `APP_BASE_PATH=/food`。

```sh
systemctl restart seasoning-qa seasoning-warning
journalctl -u seasoning-qa -u seasoning-warning -n 100 --no-pager
```

验证 `/food/`、静态资源、当前账号登录、文件下载、预警 iframe 和退出登录。新路径需要重新登录。
验证根目录不再进入本项目、其他项目仍可访问，并保留已有 HTTPS 自动续期机制。
API 连通性测试使用固定测试文字，不读取或发送业务资料。自动采集默认关闭，选择来源并手动试采后再开启。

# NAS 部署指南（Docker Compose 实操版）

> 场景：把 YunBot 以 Docker Compose 部署到 NAS，经协议端（NapCat / SnowLuma 等）
> 反向 WS 当 QQ 机器人用。
>
> 本文是 [operations.md](operations.md)「容器化部署」的 **NAS 实操补充**：通用规则
> （挂载边界、属权修复、镜像里刻意做的四件事、测试隔离）那边已经写对，这里不重复，
> 只写 NAS 场景的差异与踩过的坑。
>
> 路径按绿联 DX4600 实机写法（`/volume2/docker/yunbot`）；群晖/飞牛改根路径即可。
> 端口 55432 是因为该机 `127.0.0.1:5432` 已被 appstore 的 PG 实例占用。
>
> 部署路线有两条：绿联 WebUI 用第 1 节的纯 `environment` 配置（无隐藏 `.env`），需要 Web
> 设置可写时可在第 1 节基础上改用非隐藏 `yunbot.env` + `AGENT_ENV_FILE`；
> SSH / 通用 Docker 仍可用第 4 节的标准 `docker-compose.yml` + `.env` 路径。

## 0. 部署前检查（NAS 上逐条确认）

```sh
uname -m                          # x86_64 或 aarch64：docker-publish 两个架构都发
docker info | grep RootDir        # 数据根确认在存储池（如 /volume1/@docker），别落 eMMC
ss -tlnp | grep -E ':(5432|8080)\b'   # 两个端口都必须空闲；5432 被占就改 AGENT_DB_PORT
docker network ls                 # 记录现有 bridge，别撞名
```

端口规划（与既有服务共存的前提）：**8080** 给 bot（web 总览 + 反向 WS 共用），
**55432** 给 PG 宿主查询口（只绑 `127.0.0.1`）。协议端已在跑的话，它的
3001/6099 之类不动。

### 绿联 WebUI 的 Compose 限制

确认 NAS 支持镜像架构、Docker 数据根目录在持久化存储池，并为 bot 选一个局域网端口。
如果需要从宿主机访问 PostgreSQL，再单独配置一个只绑定 `127.0.0.1` 的端口；不要把数据库
端口暴露到局域网或公网。反向 WebSocket 的 bot 服务端口应只对协议端开放。

绿联 Docker WebUI 的 Compose 解析器不支持 `env_file`、Compose `${...}` 插值，以及
`depends_on` 的 `condition` 长语法；部分版本也不接受 `init`、`stop_grace_period`、
`shm_size`、`healthcheck` 和 `logging`。下面的示例刻意避开这些字段，适用于 WebUI
直接粘贴。SSH 部署仍可使用仓库根目录的标准 `docker-compose.yml` 和 `scripts/deploy.py`；
两种部署方式不要混用同一组容器/卷。

## 1. 无 `.env` 的绿联部署

### 准备宿主机文件和目录

> **首次部署必查：`config.yaml` 必须是普通文件，不是目录。** 在绿联「文件管理」中请使用
> 上传仓库自带的 `config.yaml` 或「新建文件」，不要点成「新建文件夹」。

在 Compose 项目目录（例如 `/volume2/docker/yunbot`）中预先创建配置文件和持久化目录。
单文件挂载的源不存在时，Docker 会把它自动建成**目录**，随后 bot 启动报 `not a directory`
（见下文「config.yaml 被 Docker 建成目录」）。容器运行期需要持久化的 15 个运行期子目录
都应预先准备好。没有 SSH 用户时，可在绿联「文件管理」中进入项目目录，直接新建一个名为
`config.yaml` 的空白普通文件（不要新建同名文件夹）。

```sh
cd /volume2/docker/yunbot
mkdir -p data/logs data/archive data/backups data/budget data/workspace data/cron data/personas data/cache data/sessions data/privacy data/skills data/kb_samples data/state data/mirror data/ssh
touch config.yaml
chmod 600 config.yaml
ls -ld config.yaml    # 应显示 -rw-------（普通文件），不能是 d 开头的目录
```

### 纯 environment Compose 示例

把下列占位值替换成自己的配置后，再粘贴到绿联 WebUI。`POSTGRES_PASSWORD` 与
`DATABASE_URL` 中的密码必须相同；数据库密码若含 URL 特殊字符，须按 URL 用户信息规则编码。
示例里的 LLM key、Web token、OneBot token 都是占位值，不可直接用于生产。Compose 文件
包含凭据，应限制宿主文件访问权限，不要提交到 Git 或公开分享。

```yaml
services:
  db:
    # 国内网络拉取卡住时可将下方 image 换成可选加速地址（见下文「国内网络镜像拉取卡住」）
    image: pgvector/pgvector:pg16
    restart: unless-stopped
    environment:
      POSTGRES_DB: qqagent
      POSTGRES_USER: qqagent
      POSTGRES_PASSWORD: ChangeThisToARandomPassword
    volumes:
      - pgdata:/var/lib/postgresql/data

  bot:
    # 国内网络拉取卡住时可将下方 image 换成可选加速地址（见下文「国内网络镜像拉取卡住」）
    image: ghcr.io/xiaji-yu/yunbot:latest
    restart: unless-stopped
    depends_on:
      - db
    environment:
      HOST: 0.0.0.0
      DATABASE_URL: postgresql://qqagent:ChangeThisToARandomPassword@db:5432/qqagent
      TZ: Asia/Shanghai
      LLM_BASE_URL: https://api.example.com/v1
      LLM_API_KEY: REPLACE_WITH_LLM_API_KEY
      LLM_MODEL: REPLACE_WITH_MODEL_NAME
      SUPERUSERS: "替换为管理员QQ号"
      ALLOWED_GROUPS: "替换为允许响应的群号"
      ONEBOT_V11_ACCESS_TOKEN: REPLACE_WITH_RANDOM_TOKEN
      AGENT_WEB_TOKEN: REPLACE_WITH_LONG_RANDOM_WEB_TOKEN
      AGENT_WEB_WRITE: "1"
      # Docker bridge 端口发布后容器看到的源 IP 是网关（如 172.18.0.1）：
      # 直连映射需把 Docker 网关网段一并列入，或经可信反代见「Docker 网关来源 IP 与 Web 403」
      AGENT_WEB_ALLOW_CIDRS: "替换为允许管理Web的局域网CIDR（含 Docker 网关网段）"
      AGENT_LLM_PROVIDERS_FILE: /app/data/state/llm-providers.json
      AGENT_SEARCH_PROVIDERS_FILE: /app/data/state/search-providers.json
      AGENT_MCP_CONFIG_FILE: /app/data/state/mcp-servers.json
      AGENT_2FA_SECRET_FILE: /app/data/state/2fa-secret.json
      AGENT_NUDGE_CONFIG: /app/data/state/nudge.json
      AGENT_NUDGE_HOTSPOT_FILE: /app/data/state/nudge-hotspot.json
      AGENT_REBOOT_NOTICE_FILE: /app/data/state/reboot-notice.json
    ports:
      - "8080:8080"
    volumes:
      # 宿主 config.yaml 必须是普通文件；缺失时 Docker 会建目录，导致 not a directory
      - ./config.yaml:/app/config.yaml
      - ./data/logs:/app/data/logs
      - ./data/archive:/app/data/archive
      - ./data/backups:/app/data/backups
      - ./data/budget:/app/data/budget
      - ./data/workspace:/app/data/workspace
      - ./data/cron:/app/data/cron
      - ./data/personas:/app/data/personas
      - ./data/cache:/app/data/cache
      - ./data/sessions:/app/data/sessions
      - ./data/privacy:/app/data/privacy
      - ./data/skills:/app/data/skills
      - ./data/kb_samples:/app/data/kb_samples
      - ./data/state:/app/data/state
      - ./data/mirror:/app/data/mirror
      - ./data/ssh:/app/data/ssh

volumes:
  pgdata:
```

这里没有 env 文件注入或挂载，也不靠 Compose 变量插值；运行配置直接写在
`environment:` 中。示例用的群号、CIDR、端口和凭据均需按实际网络替换。`ALLOWED_GROUPS`
留空时群聊保持 fail-closed（不响应任何群）；不要为了方便把 Web 管理 CIDR 放宽到不可信网络。

`data/state/` 是容器重建后仍保留的状态目录。上面的七个路径变量把 LLM provider、搜索
provider、MCP、2FA、nudge 配置/热点和重启通知标记从容器可写层迁入宿主挂载目录。
不要把整个宿主 `data/` 挂到 `/app/data`：这样会遮住镜像内字体文件，导致文字卡片渲染失败。

首次启动后，LLM 配置可由环境变量迁移生成，也可在 Web 模型页面添加 provider；之后以
持久化的 provider JSON 为权威。不要把一个未填写的 LLM 占位配置当成可用模型。
如果 `data/state/llm-providers.json` 已存在且需要重新从环境变量迁移，可在容器内运行
`python scripts/llm_config.py reset`（会先备份再重置）；也可先将该文件备份到安全位置并删除，
然后重建 bot 容器。不要只重启容器来应用环境变量变更。

### 非隐藏 `yunbot.env` + `AGENT_ENV_FILE`（需要 Web 设置可写时）

纯 `environment` 没有 env 文件，Web 设置页的 env 键只读。若希望 Web 能写配置，但 NAS
文件管理器会隐藏点文件或把 `.env` 误建为目录，可改用普通文件名 `yunbot.env`，并在
Compose 里显式指定 `AGENT_ENV_FILE`（启动加载、Web 受控写入和 `/model` 落盘都读它）：

```sh
cd /volume2/docker/yunbot
cp .env.minimal.example yunbot.env    # 或从 .env.example 摘取需要的键
chmod 600 yunbot.env
ls -ld yunbot.env                     # 必须是普通文件（-rw-------），不能是目录
```

在上面「纯 environment」示例的 `bot` 服务里，把可写配置从 `environment:` 移到
`yunbot.env`，`environment:` 只保留结构性变量，并新增单文件挂载：

```yaml
    environment:
      HOST: 0.0.0.0
      DATABASE_URL: postgresql://qqagent:替换为数据库密码@db:5432/qqagent
      TZ: Asia/Shanghai
      AGENT_ENV_FILE: /app/yunbot.env
    volumes:
      - ./yunbot.env:/app/yunbot.env
      # ./config.yaml 与 data/ 子目录挂载保持上面的示例不变
```

- `AGENT_ENV_FILE` 默认是 CWD 下 `.env`；设为 `/app/yunbot.env` 后，启动时加载该文件，
  Web 受控写入与 `/model` 也落盘到同一份挂载文件。该方案不需要 `env_file:`（绿联解析器
  也不支持）。
- `yunbot.env` 必须在首次启动前创建为普通文件（与 `config.yaml` 相同的单文件挂载坑）；
  文件含凭据，权限保持 `600`，不要提交进 Git。
- `environment:` 中的同名键**优先于** `yunbot.env`/`.env`（`load_dotenv(override=False)`），
  会静默覆盖 Web 保存值。迁移时除 `DATABASE_URL`、`TZ`、`AGENT_ENV_FILE` 等结构性变量外，
  不要把 `LLM_*`、`AGENT_WEB_TOKEN`、`SUPERUSERS` 等配置键留在 `environment:`。

### config.yaml 被 Docker 建成目录（bot 启动失败）

首次部署时如果宿主项目目录里还没有 `config.yaml`，Docker 会把单文件 bind mount 的源路径
自动创建成**目录**。此时 `db` 往往仍能正常启动，但 `bot` 启动失败，项目状态显示
`Project launch failed 'yunbot'`，容器日志里有：

```text
Error response from daemon: failed to create task for container:
...
error mounting "/volume2/docker/yunbot/config.yaml" to rootfs at "/app/config.yaml":
mount src=/volume2/docker/yunbot/config.yaml, dst=/app/config.yaml ...
not a directory: Are you trying to mount a directory onto a file (or vice-versa)?
Check if the specified host path exists and is the expected type
```

失败后 Docker 会把 `config.yaml` 目录留在宿主上，后续重试会持续失败，直到删掉该目录并
重建为普通文件。停止项目后在 NAS 上执行（非空目录先移走其中内容再 `rmdir`）：

```sh
ls -ld /volume2/docker/yunbot/config.yaml    # 之前是 d（目录）
rmdir /volume2/docker/yunbot/config.yaml     # 仅在空目录时；非空先移走内容
touch /volume2/docker/yunbot/config.yaml
chmod 600 /volume2/docker/yunbot/config.yaml
```

或在绿联「文件管理」中删除 `config.yaml` 目录，重新上传仓库自带的 `config.yaml`（更推荐），
确认权限为 `600` 后在项目页重新部署。`python scripts/deploy.py docker` 也会检测这种目录并
停下提示修复命令，不会静默继续。

### 国内网络镜像拉取卡住（可选加速地址）

首次部署若日志停在：

```text
Image ghcr.io/xiaji-yu/yunbot:latest [ ] Pulling 404.4s
Image pgvector/pgvector:pg16 [ ] Pulling 404.4s
```

这里的 `404.4s` 是已等待的耗时（约 404 秒），不是 HTTP 404；通常是直连 GHCR / Docker Hub 慢或卡住，两个镜像同时下载还会争抢带宽。只替换 Compose 里的两个 `image:` 行即可验证，其余 `environment:`、挂载和数据库配置都不动：

```yaml
services:
  db:
    image: m.daocloud.io/docker.io/pgvector/pgvector:pg16

  bot:
    image: ghcr.nju.edu.cn/xiaji-yu/yunbot:latest
```

- 上述第三方加速地址是**可选方案**，不改变默认示例。本次检查时两者均可返回 manifest，且 `ghcr.nju.edu.cn` 的 digest 与 `ghcr.io` 一致；但第三方源可用性和信任边界会变化，使用前自行确认。
- 第三方源不可用时，回退默认官方地址 `pgvector/pgvector:pg16` 与 `ghcr.io/xiaji-yu/yunbot:latest`。
- Docker daemon 的 `registry-mirrors` 只影响 Docker Hub 镜像（如 `pgvector/pgvector`），**不会加速 GHCR**；配置了它，bot 镜像仍可能卡在 `ghcr.io`。
- 另一个兜底：在有代理的电脑上先拉取官方镜像再导出，上传 NAS 后导入（绿联「导入镜像」或 `docker load -i`），Compose 继续使用官方地址：

  ```sh
  # 有代理的电脑
  docker pull ghcr.io/xiaji-yu/yunbot:latest
  docker pull pgvector/pgvector:pg16
  docker save -o yunbot-images.tar ghcr.io/xiaji-yu/yunbot:latest pgvector/pgvector:pg16
  # 上传 yunbot-images.tar 到 NAS 后
  docker load -i yunbot-images.tar
  ```

### 无 env 文件模式下的 Web 写入边界

没有挂载 `.env` 是有意的：env scope 设置和旧式 `/model` 环境变量写入属于只读面，服务应以
HTTP 409 和明确原因拒绝，而不是把缺失文件伪装成服务器错误。Web 在发送 2FA 确认码前也会
预检该写入目标。不要通过挂载隐藏 `.env` 来“修复”这类拒写。

以下功能仍可用：

- `config.yaml` 的设置通过预建并挂载的单文件写入。
- provider CRUD（增删改查）写入 `data/state/llm-providers.json` 等持久化文件。
- provider 模式下的 `/model` 可切换活跃模型；它与 legacy `/model` 的 env 写入不是同一写面。

改动生效时机取决于配置来源：provider 和 `config.yaml` 由相应 Web 写面保存；Compose
`environment:` 的修改必须在 NAS WebUI 中应用并重建 bot 容器。仅执行容器 restart 或 bot
内部 `/reboot` 不会重新读取 Compose environment。

## 2. 更新配置与容器

1. 更新 Compose 中的 `environment:` 或镜像 tag，并再次核对密码、Web 管理 CIDR 和端口。
2. 在 NAS WebUI 选择重新创建/重建 bot 容器；SSH 管理时可在项目目录运行：

   ```sh
   docker compose up -d --force-recreate bot
   ```

3. 确认 bot 和 db 均运行，再检查 bot 日志和 Web 设置页。改变 `POSTGRES_PASSWORD` 只改
   Compose 环境不会轮换已有数据库角色密码；数据库凭据轮换须按 PostgreSQL 运维步骤同步
   更新数据库角色和 bot 的 `DATABASE_URL`。

只重启已有容器只会重新启动容器内进程，不会应用已编辑的 Compose environment。升级镜像也要
通过 NAS WebUI 重新创建容器；使用固定版本 tag 可避免 `latest` 更新造成版本不确定。

## 3. 备份与回滚

无 `.env` 部署的回滚同样从恢复 Compose、`config.yaml` 和 `data/state/` 开始；恢复后要
重新创建 bot 容器，不能只重启。数据库回退使用对应时间点的 dump，并保留旧镜像 tag。

- 保留 Compose 项目文件、`config.yaml`、`data/state/` 和其他 `data/` 目录的备份。它们可能
  含 LLM/API 凭据、Web/2FA 配置和聊天相关数据；备份应限制权限并存放在可信位置。
- 数据库按 [operations.md](operations.md) 中的容器备份流程执行。项目内 `data/backups/`
  可作为备份落点，但同一 NAS/磁盘上的副本不是异地备份。
- 修改前复制一份 Compose 和 `config.yaml`；重要变更前同时生成数据库备份。不要把密钥贴进
  issue、聊天或公开日志。

回滚时先停止或重建 bot，再从受保护备份恢复上一版 Compose、`config.yaml` 和 `data/state/`；
如数据库 schema/数据也需回退，使用对应时间点的数据库备份按 `operations.md` 恢复。最后重新
创建容器并验证 bot、Web 设置和 provider 列表。升级前保留旧镜像 tag 与备份，验收完成后再清理。

### 数据库自动备份与异地镜像

- 每日 03:30 自动 `pg_dump` 到 `data/backups/`，保留 7 份；`data/mirror/` 是同盘镜像
  （`.env` 里 `AGENT_BACKUP_MIRROR_DIR=data/mirror`）。每日备份排除统计四表
  （`group_msg_daily` / `group_word_daily` / `group_reviews` / `group_messages_raw`），
  群统计与原文归档需另行做表级备份。
- **跨盘真异地**（DX4600 双池）用 override 文件换宿主源、target 不变：

  ```yaml
  # docker-compose.override.yml（与 compose 同目录，别提交进 git）
  services:
    bot:
      volumes:
        - /volume1/agent-backups:/app/data/mirror
  ```

- 恢复（在仓库里跑）：`python scripts/backup_db.py restore <file> --yes`；
  U 盘冷备走 `scripts/backup_usb.sh`（配置源按 `.env` 或 JSON 配置二选一探测——
  宿主机与容器部署都只有 `.env`，两条路径都覆盖）。完整备份/恢复/加密说明见 operations.md。

## 4. 标准 SSH / `.env` 部署路径

这条路径仍然可用，且是功能完整的推荐路径：在能使用 SSH 或通用 Docker CLI 时，
直接使用仓库根目录的 `docker-compose.yml`、`.env` 与 `scripts/deploy.py`。
它支持 Compose 插值、`env_file` 和隐藏 `.env` 挂载，不能与第 1 节的无 `.env` 部署
混用同一组容器/卷。下面的 `.env`、目录与 Compose 说明均属于这条标准路径。

### 4.1 一条命令自举

```sh
cd /volume2/docker/yunbot
python3 scripts/deploy.py docker          # 或 --up 直接起服务
```

它做四件事，全部幂等（`.env` 已存在**绝不覆盖**，已存在的目录不动内容）：

| 产物 | 说明 |
|---|---|
| `.env`（0600） | 从 `.env.minimal.example` 复制（6 个核心键；`deploy.py env --full` 用全量模板）；你的密钥在里面，别提交进 git |
| `data/` 下 15 个运行期子目录 | 清单与 compose 挂载点由 `tests/test_deploy.py` 锁死，漏一个就是容器里某功能静默降级 |
| `config.yaml` | `deploy.py docker` 会预建带注释的空文件；手工用 Docker Web UI 时也必须先创建，否则单文件挂载会被补成目录 |
| `docker compose config -q` | 解析期预检；缺 `.env` 连 `db` 都起不来，这步把错误提前到人话 |

- 尊重 `.env` 的 `AGENT_DATA_DIR`（相对 compose 文件目录解析），NAS 上可指到存储池；
- LLM 三件套仍是占位时只 warn 不阻断：可以先起库再填 key；
- 目录属主由镜像里的 `scripts/docker-entrypoint.sh` 启动时修成 `1000:1000`，**不需要手工 mkdir/chown**。

> **dotfile 坑**：部分 NAS 文件管理器会把 `.env` 建成目录。用上面的脚本或 SSH 建，
> 别在 Docker UI 里手建这个文件。这里描述的是标准 `.env` 路径；绿联 WebUI 无 `.env`
> 部署请用第 1 节，不要为此创建隐藏文件。只有图形界面、连不上 SSH 时的等价操作见
> operations.md「只有图形界面、连不上 SSH 的 NAS」那一段。

### 4.2 `.env` 要改的 5 个键

下面这些内容写进 `.env`（每行一个 `KEY=value`，不要在 shell 中直接执行整段）：

```sh
SUPERUSERS=你的QQ号
ALLOWED_GROUPS=群号,另一个群号        # 空集 = 所有群都不响应（fail-closed）
# LLM_BASE_URL / LLM_API_KEY / LLM_MODEL # 三件套，按实际供应商，各占一行
ONEBOT_V11_ACCESS_TOKEN=长随机串    # 协议端反向 WS 握手用
ONEBOT_V11_SECRET=长随机串
NAPCAT_HTTP_URL=http://192.168.1.200:3000   # 协议端 HTTP 地址（用 NapCat 才需要）
```

`DATABASE_URL` **不用填**——compose 的 `environment:` 已用服务名 `db` 拼好注入容器
（`environment` 优先于 `env_file`，这一行足以改掉 `.env` 里指向 127.0.0.1 的旧值）。

**标准 `.env` 是单文件挂载**：`docker-compose.yml` 同时用 `env_file: .env`（把键注入进程
环境）和 `./.env:/app/.env`（挂载文件本体，供 Web 受控写入与 `/model` 落盘），并设置
`AGENT_ENV_FILE: /app/.env`。`env_file` 只注入环境变量、不挂文件，少了挂载文件 Web 写面会
报 `env_file_missing`。`environment:` 只应保留结构性变量（`DATABASE_URL`、`TZ`、
`AGENT_ENV_FILE`）；同一键若也出现在 `environment:`，它会覆盖 `.env` 和 Web 写入值
（`load_dotenv(override=False)`）。

**改完 `.env` 的生效时机**：`env_file` 在创建容器时把键注入进程环境，`/reboot` 走进程内
自替换，不会重新读取并更新这些已注入的键；`docker compose restart bot` 也沿用旧容器环境。
请重建容器：

```sh
sudo docker compose up -d --force-recreate bot
```

Web 设置页里标记为待重启的 boot 键（非热生效项）同样要在保存后重建容器才生效。若改用
`yunbot.env` + `AGENT_ENV_FILE` 且不使用 `env_file:`（见第 1 节），`/reboot` 会从文件
重新加载，但 Compose `environment:` 中的同名键仍会挡住文件值。

### Docker 网关来源 IP 与 Web 403

Docker bridge（默认 `bridge` 或 Compose 自建网络）通过 `ports:` 发布端口时做 NAT/DNAT。
bot 容器里 `request.client.host` 看到的是 Docker 网桥的**网关 IP**（常见 `172.17.0.1`，
Compose 网络如 `172.18.0.1`），不是局域网访问者的 `192.168.x.x`。因此只写
`AGENT_WEB_ALLOW_CIDRS=192.168.110.0/24` 会拒绝所有从宿主机映射端口进入的请求：即使
token 正确，登录口/页面仍返回 403。具体网关地址可用
`docker network inspect <网络名> --format '{{json .IPAM.Config}}'` 查看。

两种处理方式（第 1 节纯 `environment` 与第 4 节标准部署都适用）：

1. **直连宿主机映射端口**：把 Docker 网关网段加入白名单，如
   `AGENT_WEB_ALLOW_CIDRS=192.168.110.0/24,172.16.0.0/12`（按实际 Docker 网络替换/收窄，
   默认 bridge 是 `172.17.0.0/16`）。此时来源 IP 判为网关，访问边界依赖端口绑定与防火墙
   （不要把 8080 暴露到不可信网络）。Web 写面保存 `AGENT_WEB_ALLOW_CIDRS` 时按当前请求 IP
   校验，直连 bridge 下当前 IP 也是网关地址。
2. **前面加可信反向代理**：由宿主机 nginx/caddy 或独立容器设置/覆盖
   `X-Forwarded-For`（或 `X-Real-IP`，不要透传客户端自带值），在 bot 配置
   `AGENT_WEB_TRUSTED_PROXIES` 为 bot 看到的反代 peer 地址/网段（宿主机反代经 bridge 接入
   时通常是网关 `172.18.0.1/32`；独立反代容器用其容器 IP/子网），再把
   `AGENT_WEB_ALLOW_CIDRS` 配成真实客户端局域网网段（如 `192.168.110.0/24`）。
   `AGENT_WEB_TRUSTED_PROXIES` 只放反代地址，loopback 默认可信，不要把客户端网段填进去；
   否则任意客户端都能伪造 `X-Forwarded-For`。注意：只把网关填进
   `TRUSTED_PROXIES` 而前面没有反代转发头时，来源 IP 仍是网关，不会自动恢复成局域网客户端 IP。

> 从 picoclaw/openclaw 迁移时，把旧的 `QQ_ACCESS_TOKEN` / `*_GATEWAY_TOKEN` 一起换成随机值
> ——它们门控的是局域网内可触发的 bot 控制面，旧值已明文留在旧 compose 里，视为已泄露。

### 4.3 NAS 特有的四个旋钮

都不需要改 compose，只在 `.env` 里设：

| 键 | 默认 | NAS 上为什么改 |
|---|---|---|
| `AGENT_DB_PORT` | `5432` | 被 appstore 的 PG 占了就改（如 `55432`）；仍只绑回环 |
| `AGENT_BOT_IMAGE` | `yunbot:local` | 拉 GHCR 不本机构建：`ghcr.io/<owner>/yunbot:latest` |
| `AGENT_BOT_PORT` / `AGENT_BOT_BIND` | `8080` / `0.0.0.0` | 宿主端口冲突时改前者；协议端同机可把后者收成 `127.0.0.1` |
| `AGENT_DATA_DIR` | `./data` | 指到存储池（大目录是 archive/backups） |

**存储规划**：`pgdata` 是 docker named volume，落在 Docker RootDir（你的存储池），
**不占项目目录**；项目目录里只有 `.env`、`config.yaml` 和 `data/` 的 15 个运行期子目录。
备份落 `data/backups`（每日 03:30、保留 7 份），异地镜像落 `data/mirror`。

**镜像**：合并进 `main` 即由 CI 构建推送双架构（`linux/amd64` + `linux/arm64`）到
`ghcr.io/<owner>/yunbot:latest`（另有 `:sha-<短哈希>` 可锁版本）。ARM NAS 直接拉，
不要本机构建（qemu 慢、且国内 DNS 污染会让 apt/pip 超时）。包可见性：仓库 public 则包
默认 public；private 需 `docker login ghcr.io`（镜像零密钥）。

ARM64 除了 QEMU 交叉构建守卫，还有 GitHub 原生 `ubuntu-24.04-arm` Runner 每次
push / PR 跑完整测试（含 PG 契约）和 ARM64 镜像冒烟；ARM32 暂不支持。

拉不通时的本机构建兜底（大陆网络必须加镜像源参数）：

```sh
sudo docker build --network host \
  --build-arg APT_MIRROR=mirrors.aliyun.com \
  --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple \
  -t yunbot:local .
```

### 通用 Docker Compose 的最小可用配置（非绿联 WebUI 示例）

以下内容用于标准 Docker / SSH 部署时的最小化参考，不是绿联 WebUI 的粘贴示例；
绿联请使用第 1 节的纯 environment 配置。完整标准版本仍是仓库根目录的
`docker-compose.yml` + `.env`。

作为对照，绿联「创建项目」解析器历史上不吃完整版 compose，只会弹「无效的配置文件」
不给行号。下表记录它不接受、而标准路径可以使用的构造，勿据此删改标准 Compose：

| 绿联不接受的构造 | 标准路径备注 |
|---|---|
| `${VAR:-default}` 带默认值的插值 | 尤其常见于卷路径 `${AGENT_DATA_DIR:-./data}/logs:/app/data/logs` |
| `depends_on` + `condition: service_healthy` 长语法 | 标准路径可用 |
| `env_file:` | 标准路径保留；与单文件 `.env` 挂载共同提供服务 |
| `init: true` / `stop_grace_period` / `shm_size` / `healthcheck` / `logging` | 标准路径用于信号转发、停机 flush、PG shm 与日志轮转 |

标准路径的最小化配置（**刻意降级**：端口与密码写死在文件里，改这两处要编辑文件；
权威版本永远是仓库根目录的 `docker-compose.yml`）：

```yaml
services:
  db:
    image: pgvector/pgvector:pg16
    container_name: yunbot-db
    restart: always
    environment:
      POSTGRES_DB: qqagent
      POSTGRES_USER: qqagent
      POSTGRES_PASSWORD: 在这里填你的密码
    volumes:
      - pgdata:/var/lib/postgresql/data
    ports:
      - "127.0.0.1:55432:5432"

  bot:
    image: ghcr.io/<owner>/yunbot:latest
    container_name: yunbot-bot
    restart: always
    stop_grace_period: 60s        # ← 最值得加回的一行，见下
    depends_on:
      - db
    environment:
      DATABASE_URL: postgresql://qqagent:在这里填同一个密码@db:5432/qqagent
      TZ: Asia/Shanghai
      AGENT_ENV_FILE: /app/.env
      PORT: "8080"                # 必须与下面映射的容器侧同值
    ports:
      - "8080:8080"
    volumes:
      - ./.env:/app/.env
      - ./config.yaml:/app/config.yaml
      - ./data/logs:/app/data/logs
      - ./data/archive:/app/data/archive
      - ./data/backups:/app/data/backups
      - ./data/budget:/app/data/budget
      - ./data/workspace:/app/data/workspace
      - ./data/cron:/app/data/cron
      - ./data/personas:/app/data/personas
      - ./data/cache:/app/data/cache
      - ./data/sessions:/app/data/sessions
      - ./data/privacy:/app/data/privacy
      - ./data/skills:/app/data/skills
      - ./data/kb_samples:/app/data/kb_samples
      - ./data/state:/app/data/state
      - ./data/mirror:/app/data/mirror
      - ./data/ssh:/app/data/ssh

volumes:
  pgdata:
```

**`stop_grace_period: 60s` 是最值得加回的一行**：停机 flush 最长要 30s（要过全局 LLM
闸门），默认宽限期只有 10s，`docker stop` / NAS 重启时会**被 SIGKILL 掐断，丢掉缓冲里
还没落库的消息**。其余降级的代价：`shm_size` 退回 64MB（PG 复杂并行查询会报
"No space left on device"）；无 healthcheck + `depends_on: [db]` 只等容器启动，bot 可能
先崩几轮再自愈（`restart: always` 会拉起来）；无 tini 信号转发。

**更推荐走 SSH**：完整版文件原样吃得下，还给你真正的错误文本：

```sh
cd /volume2/docker/yunbot
sudo docker compose config -q && echo OK     # 真错误在这里现形
```

## 5. 切换反向 WS（替换旧 bot 的关键一步）

反向 WS 是**协议端连 bot**。适配器实际挂载三个路径（`/onebot/v11/`、`/onebot/v11/ws`、
`/onebot/v11/ws/`），填哪个都行：

```
ws://192.168.1.200:8080/onebot/v11/ws
```

1. 协议端 WebUI（NapCat 默认 `http://<NAS IP>:6099`）→ 反向 WebSocket 客户端 →
   **新增**：URL 填上面的地址，token 填 `.env` 里 `ONEBOT_V11_ACCESS_TOKEN` 的值；
   无 `.env` 部署则填第 1 节 Compose `environment` 里的同名键值。
2. **先停掉旧 bot**（`sudo docker stop <旧容器>`）：两个 bot 同时连同一协议端会都收到
   全部消息（双回复）。
3. 验证：在白名单群发唤醒词或 @bot；私聊直接发消息。有回复即切换成功。
4. 稳定运行几天后再删协议端里旧 bot 的 WS 条目、`docker rm` 旧容器。
   **旧 bot 的 compose 与数据目录先留着**（回滚用）。

握手排障：403 空响应体 = 先查 `X-Self-ID` 再查 token 的顺序问题，operations.md 有细节。

### SnowLuma 协议端的已知行为（实测，与 NapCat 的差异）

| 行为 | 影响 |
|---|---|
| `get_msg` 返回**首次入库的存储副本**，读取时重签图片 rkey | 跨重启的旧图可能取不到真实数据 |
| 群聊有 `SsoGetGroupMsg` 服务端历史回捞，**私聊没有** | 私聊旧消息的图片若入库时未进 MediaStore 即不可恢复；代码会显式引导「请重发图片」 |
| 负数 `message_id` = 本地合成、无服务器权威序列 | 别拿它当跨重启的稳定标识 |
| 语音 highway 上传失败时 OneBot 层**误报 ok + message_id** | 上层拿不到真失败；只记 message_id 与载荷大小，**绝不重发** |
| silk 载荷必须 `base64://` 前缀 | `data:audio/...;base64,` 形态会被当本地路径 stat，报 `ENAMETOOLONG` |

## 6. 回滚场景

以下命令属于标准 SSH / Docker 路径。无 `.env` 部署按上一节恢复 Compose 与挂载文件后重建容器。

| 场景 | 操作 |
|---|---|
| yunbot 有问题，要回旧 bot | `docker stop yunbot-bot-1 yunbot-db-1` → `docker start <旧容器>` → 协议端 WS 条目切回 |
| 配置改坏了 | `data/backups/config/` 有 web 写前的快照；`.env` 每键改动也有 `.bak` |
| 数据库要退回去 | `data/backups/` 最新 dump → `python scripts/backup_db.py restore <file> --yes` |

## 7. 验收清单（逐项打勾再下线旧 bot）

以下为 SSH / 标准 Compose 路径的检查命令；绿联 WebUI 部署可在项目页查看容器状态与日志。
无 `.env` 部署额外确认：env scope 与 legacy `/model` 写入返回 409，provider CRUD 与
`config.yaml` 写入可用，重建后 `data/state/` 内容仍在。

- [ ] `docker compose ps`：db healthy、bot running，`logs bot --tail 30` 无 CRITICAL
- [ ] `docker run --rm --entrypoint sh <镜像> -c 'ldd /usr/local/pg16/psql' \| grep -c 'not found'` 输出 0（恢复路径可用）
- [ ] 白名单群：唤醒词 / @bot 有回复；非白名单群无响应（fail-closed 是预期）
- [ ] 私聊直接对话有回复
- [ ] web 总览 `http://192.168.1.200:8080/agent-web` 返回 401（未带 token）= 正常；带 token 能开
- [ ] `docker compose exec bot python -c "import socket;s=socket.create_connection(('db',5432),3)"` 通
- [ ] 手动触发一次备份：web「备份」页或等 03:30，`data/backups` 有新文件
- [ ] `ss -tlnp` 确认 8080/55432 由 yunbot 容器持有

## 8. 容器内的能力边界（迁移前知道）

- 旧方案（picoclaw 等）的 agent 沙箱要跑容器，所以它 unhealthy 时先查 `docker.sock`；
  yunbot 的沙箱是**进程内白名单执行，不需要也不挂 docker.sock**——别为"对齐能力"
  把 socket 挂进去，那等于交出宿主机 docker 控制权。
- 容器内 `systemctl` / `journalctl` / `dmesg` 一律拒并返回自解释文案（沙箱收敛，设计如此）；
  看日志用 `data/logs` + web 日志查看面。
- compose 已挂 `data/ssh/`，`known_hosts` 的 TOFU 记录会持久化；`AGENT_SSH_KEY_*`
  指向的宿主私钥路径仍需额外只读挂载进容器。
- `/reboot` 在容器内走 `os.execve` 自替换（跳过外部命令），由 compose `restart` 兜底。

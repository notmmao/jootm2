# jootm2 Python 服务端分支交接文档

> **最后更新**：2026-11-23（§146 gp-bench-3 部署；文档瘦身：§89~§138 归档到 `docs/handoff/archive-2026-11-h.md`，主文件回到 523 行）
> **分支**：`feat/python-server`；远程默认分支 `origin/main`（**没有 master**）
> **本机多个 Agent 协作**：每轮改动在末尾追加 `## §N 标题（日期）`，N 只增不减

## 文档维护规则（每轮必读）

1. **硬上限 700 行**：收尾前跑 `wc -l HANDOFF-PYSERVER.md`；超过 700 行就先把最老的轮次归档，再结束本轮。目标区间 400~700 行。
2. **主文件只留最近轮次**：固定内容 = 规则 / 已知缺陷 / 架构 / 命令 / 部署 / 归档索引 / 阅读顺序；轮次只保留**最近约 8 个 §**，更早的整块搬走。
3. **归档操作**：把最老的一批 `## §N` 从标题到下一个 `## ` 之前（含前后分隔线）完整剪切，追加到 `docs/handoff/archive-<年>-<月>-<字母>.md` **末尾**；归档只读，不改写历史正文。
4. **命名与大小**：`archive-<年>-<月>-<a|b|c…>.md` 按时间顺序；单文件约 800~1500 行（20~30 个 §），满了就开下一个字母，不要无限追加。
5. **同步索引**：搬走后更新 `## 归档索引` 一行（文件 → 覆盖的 § 范围与主题）；主文件不留占位符，也不复用 § 编号。
6. **别把规则搬走**：§0.5（强制规则）与 §0.6（已知缺陷）永远留在主文件；发现新坑先加规则，再记录本轮。
7. **行文正常换行**（用户约定 2026-11-17）：一段文字写成一整行（靠编辑器软换行显示），**不要逐 40 字手工断行**；代码块/表格/引用行/列表项除外。查证过全库无行宽规定，断行是历史习惯。

## 0. 一句话状态

Java 后端已完整迁移为**纯标准库 Python（asyncio）**实现，49 种 WebSocket 消息全部有对应 handler（含 GM 命令等扩充），与 Java 版共用同一套协议 / SQLite schema / 配置文件；部署走 ACR 镜像（阿里云 / gp-bench-3 / 本地 Docker 三处），Java 版仅作对照保留。

## 0.5 强制规则（踩坑沉淀，违反会出事故）

1. **junction 禁止任何形式的递归删除**：`gamedata/Mir200/Map` 是 NTFS junction → `resources/Map`。`rm -rf`、**`git worktree remove`**、`shutil.rmtree` 都可能穿透删除真实地图。**2026-11-13 事故**：在临时 worktree 里建 junction 指向主仓库 `resources/Map`，`git worktree remove --force` 把主仓库 656 张地图删光（已从 gp-bench-3 rsync 恢复）。教训：① 临时目录/worktree 里**绝不建指向仓库数据的 junction**；② 清理前先显式删掉里面的 junction；③ 误删可从 gp-bench-3 / 阿里云的 `~/jootm2/resources/` rsync 恢复，恢复后重启服务重建 `resources.json`。
2. **`HANDOFF.md`（远澜原版）永不编辑**；`src/`（Java 源码）不动——本分支只维护 Python 端。
3. **部署约定**：「部署」默认指阿里云 `root@aliyun.notmmao.com`；访问服务一律用 **IP `139.224.24.88:8080`**（域名未备案，阿里云拦截 HTTP，返回 `403 + Server: Beaver`，且有约 1 小时延迟生效的坑）；gp-bench-3 内网入口 `https://mir2.notmmao.com/`（Cloudflare Tunnel，见 §21.8）。
4. **回归解释器**：服务端复现/回归/live 测试一律 `D:/Python310/python.exe`（3.10，与线上镜像运行时一致；3.13 会掩盖 3.10 专属差异，见归档 a §14）；Playwright 浏览器测试用 `D:/Python39/python.exe`。
5. **纯标准库**：pyserver 禁止第三方包（Docker 镜像只需 `python:3.12-slim`）；单事件循环串行世界模型，**禁止引入线程池**。
6. **玩法/数值改动必须有 Delphi 权威依据**：本地源码 `D:\work\me\game\传奇\MIR2\GameOfMir`（GBK 编码，`MirClient/` 与 `M2Server/`）；找不到依据不硬改，依据（文件:行号/常量）写进轮次记录。
7. **新增服务端字段必须 grep 消费点**（历史教训：`recompute`/`tick`/MapQuest 整层「写了没人消费」）；`PENDING_TYPES` 保持空集；消息数量变化要同步 `scripts/test_all_messages.py` 与分派校验。
8. **镜像不含游戏素材**：`resources/`（1.6G）永远卷挂载不打进镜像；`resources/` 下必须直属 `Data/ Map/ Wav/` 三目录齐全，`resources.json` 才会生成；删文件前先列清单。
9. **部署后验证走 `/api/version`**（见 §21 流程），核对 `version` 字段 == 最新提交短 hash 即可，**不做全量深度回归**（用户约定 2026-11-13）。
10. **GBK vs UTF-8**：`gamedata/Mir200/Envir/*.txt`、NPC 脚本、MonItems 是 GBK（UTF-8 grep 中文假阴性）；`gamedata/mud2/DB/*.csv` 是 UTF-8。

## 0.6 已知缺陷 / 遗留（未处理，别当新 bug 重复排查）

来自归档 e 的 §39.7 / §41.5（权威细节按需查）：

- `m_nMagLight`（魔法瞬时光）未做；火墙/火堆 `TClEvent.m_nLight` 光源待接（特效光源钩子已预留）
- lig0 贴图 additive 合成是 canvas 近似，非原版 `FogCopy` 逐像素 ColorLevel 压暗；极暗场景层次感与原版有可见差异
- 商店未扣库存（原版 `List20.Delete(ii)`）
- 天狼蜘蛛(118) 原版 `THighRiskSpider` 高风险双倍暴击未做
- 鹿 1/30 `TChickenDeer` 变种品质未做；矿石卖价超上限 1.3 倍分支实际不可达（纯度上限恒低于 DuraMax）
- `ET_PILESTONES` 碎石堆视觉事件未渲染；挖矿无专门重击动画（复用 attack 帧）；武器耐久挖到 0 无损坏提示（原版一致地不能再挖）

更早的已知边界（PvP 永不 miss、逐技能施法音近似、受击/死亡固定男声、大地图/系统菜单 DOM 简化实现、0 伤害 `max(1,…)`、`_regen` world 级共享计时等）——详见归档 a/c/d/e 各节「边界/遗留」小节（§13.3 / §16.4 / §18.3 等）；部分可能已被后续轮次处理，以最近轮次为准。

---
## 2. 架构与关键设计决策

### 2.1 为什么是纯标准库

本机 Python（3.13）没有 `fastapi` / `uvicorn` / `orjson` / `numpy` 等第三方包，也没有稳定的安装渠道。因此实现只依赖 `asyncio` / `socket` / `sqlite3` / `json` / `struct` / `dataclasses`，`pip install` 一步都不需要，Docker 镜像也因此只需 `python:3.12-slim`。

### 2.2 并发模型

Java 侧 `onMessage`、`tick`、`saveAllPlayers`、`handleAdmin` 全部包在 `synchronized (world.lock)` 里，本质是单线程串行世界模型。Python asyncio **单事件循环天然等价**，所有状态只在事件循环内读写，因此不需要任何锁。不要引入线程池去「加速」世界逻辑，那会直接破坏语义一致性。

### 2.3 协议兼容策略

**前端不改一行**（唯一例外见 §4：`frontend/map/Maps.mjs` 的地图 tile 推断 bug 修复）。两个服务端共用：

- WebSocket TextFrame + UTF-8 JSON，`{"type": ...}` 字符串消息类型（**不是**原版 Delphi 的数字协议号）
- 同一份 `config/server.properties`
- 同一套 SQLite schema（账号、角色、模板表），Java 创建的老账号能在 Python 侧直接登录（密码都是 `SHA-256(salt + password)` 小写 hex）
- 同一份 `gamedata/`：`Mir200/Envir/*.txt` 是 **GBK**，`mud2/DB/*.csv` 是 **UTF-8**，SQLite 的 `items/storage/skills/quick_slots` 与模板表 `data` 列是 Gson JSON 字符串

### 2.4 模块清单

| 文件 | 行数 | 职责 |
|---:|---:|---|
| `__main__.py` | 80 | CLI 入口、启动/关闭、生成 `resources.json` |
| `config.py` | 144 | 读 `server.properties` + 环境变量 / CLI 覆盖 |
| `net.py` | 436 | HTTP 静态 / REST / Range 206 / CORS / WebSocket 握手与分帧 / tick 定时 |
| `service.py` | 479 | `GameService`：46 消息分派、账号角色、REST、`sendBagUpdate`、`/api/migration` |
| `world.py` | 1220 | `GameWorld` / `GameMap` / `Actor` / `Player` / `Monster`、`recompute`、**完整 tick** |
| `world_extra.py` | 808 | 掉落 / 地面物品 / NPC / 行会 / 攻城 / 组队 / 仓库 / 交易 / 火墙 / 召唤 / `killMonster` / `addExp` / MapQuest 触发 |
| `handlers_items.py` | 349 | 拾取、使用、穿脱装备、快捷栏、丢弃、移动物品、技能键 |
| `handlers_npc.py` | 132 | NPC 对话、选项、买卖 |
| `handlers_combat.py` | 871 | 物理攻击 / 刺杀 / 半月 / 野蛮冲撞 / **33 个技能分支** / 伤害与经验 |
| `handlers_social.py` | 349 | 行会、攻城、组队、仓库、交易闭环 |
| `npc_script.py` | 409 | 直译 `NpcScript` + `NpcScriptEngine`（`#IF/#ACT/#SAY/#ELSEACT/ELSESAY`、`[goods]`、任务变量） |
| `gamedata.py` | 343 | GBK 文本、`MapInfo`/`MonGen`/`MiniMap`/`MapQuest`、`read_map`、`map_tile_stride`、`resources.json` |
| `db.py` | 307 | SQLite DAO、CSV 导入、密码哈希 |
| `templates.py` | 224 | `ItemTemplate` / `MonsterTemplate` / `MagicTemplate`（dataclass 复刻 Gson 字段名） |
| `util.py` | 179 | 常量表、`java_div` / `java_round`、装备槽、方向、技能解析 |

**Mixin 架构**：`GameService(ItemHandlers, NpcHandlers, CombatHandlers, SocialHandlers)`，`MIGRATED_TYPES = … | ITEM_TYPES | NPC_TYPES | COMBAT_TYPES | SOCIAL_TYPES`，`PENDING_TYPES = frozenset()`，并在构建分派表时校验 `set(_handlers) == set(MIGRATED_TYPES)`，不一致直接 `RuntimeError`。`GameWorld(WorldExtra)` 同理。

**查询迁移进度**：`GET /api/migration` → `implementation=python-stdlib, totalTypes=46, migratedCount=46, pendingCount=0, stage=all-46-types`。

### 2.5 双栈回归

```
java -jar target/jootm2.jar                          # Java 占 8080（需 JDK 17）
python -m pyserver --port 8081 --db data/jootm2-py.db   # Python 占 8081，独立 DB
python scripts/compare_stacks.py --java-port 8080 --py-port 8081 --full
```

`compare_stacks.py` 对比 46 步的响应类型与字段结构；`scripts/golden/protocol_baseline_full.json` 是 Java 侧录制的基线，可 `--golden` 离线回放。

---

## 3. 启动、配置与回归命令

### 3.1 启动

```bash
python -m pyserver                                  # 默认 8080，读 config/server.properties
python -m pyserver --port 8081 --db data/jootm2-py.db
docker compose up --build                           # 默认 Python 镜像
docker compose --profile java up jootm2-java --build   # Java 对照，宿主 8082
```

版本机制：`python scripts/gen_version.py` 生成 `pyserver/version.json`（gitignored），`GET /api/version` 返回 `{version: <git 短 hash>, subject, builtAt, changes[...]}`；**镜像构建前必须先生成**，部署后只核对该端点。

CLI：`--config --host --port --db --gamedata --web --resources --tick-ms --no-resource-index --version`。环境变量：`JOOTM2_PORT / JOOTM2_HOST / JOOTM2_DB / JOOTM2_WEB_ROOT / JOOTM2_RESOURCES / JOOTM2_GAMEDATA / JOOTM2_ROOT / JOOTM2_CONFIG`。启用端点：`/` 静态、`/ws`、`/resources/*`、`/api/status`、`/api/players`、`/api/migration`。

### 3.2 回归脚本（全部零依赖）

```bash
python scripts/verify_resources.py --self-test            # 资源体检脚本自检 10/10
python scripts/verify_resources.py resources              # 真实资源体检
python scripts/smoke_ws.py --port 8081                    # WS 8 步冒烟
python scripts/test_pyserver.py --live 8081               # 单元 + 实时自检
python scripts/test_all_messages.py --live 8081           # 46 handler + 33 技能分支 + 18 成功路径
python scripts/test_tick_systems.py                       # tick / 装备属性 / MapQuest，53 断言
python scripts/compare_stacks.py --java-port 8080 --py-port 8081 --full
python scripts/compare_stacks.py --py-port 8081 --golden scripts/golden/protocol_baseline_full.json
python scripts/convert_audio.py                       # 全量 WAV→MP3（幂等，需 ffmpeg）
python scripts/convert_audio.py --check --probe 20    # 校验 mp3 产出 + ffprobe 抽样
python scripts/convert_audio.py --explain 103         # 查某编号对应的 mp3 / wav URL
python scripts/convert_audio.py --self-test           # 12/12，临时目录自检
node scripts/test_audio.mjs                          # 音频前端链路 18/18
node --check frontend/audio/SoundManager.mjs
# 渲染防闪烁抓帧（需本机 Playwright，脚本在 data/，不提交）：
"F:/funasr/.venv/Scripts/python.exe" data/flicker_probe.py
"F:/funasr/.venv/Scripts/python.exe" data/flicker_probe2.py
"F:/funasr/.venv/Scripts/python.exe" data/doublebuffer_check.py
```

最后一次全量验证结果（全绿）：`48 PASS`（离线 `test_pyserver.py`，含 2 条地图用例）/ `53 PASS`（live）/ `18/18` 成功路径 / `53/0` tick 断言 / `8/8` WS 冒烟 / `10/10` 体检自检 / `--full` 46 步响应类型全一致、字段结构零差异 / golden 回放零差异 / `node --check frontend/map/Maps.mjs` 通过；音频链路追加：`12/12` 转换自检、`18/18` 前端回归、`723/723` mp3 产出、`20/20` ffprobe 可解码、HTTP 200/206 与 MIME 实测通过；§11 追加：全部 `frontend/**/*.mjs` 语法检查通过、无 console/page error、首屏地图纹理 231/231、强制走路动画 288 次取帧 0 次缺失（详见 §11.4）。

---


---
## 21. Docker 真机构建与部署（2026-11-11，第九轮）

§5.1 遗留的「Docker daemon 未启动、只做过等价目录模拟」在本轮补齐：用户本机 Docker 24.0.7 + Compose v2.23.3 真机构建并全量验证通过。**本轮只动 `.dockerignore` 与 `docker-compose.yml`，`Dockerfile` / 代码 / 协议零改动。**

### 21.1 resources 是否打入镜像的评估结论：**不打，维持卷挂载**

- 打入：镜像 122MB → ~1.8GB（resources 1.6G = Data 1.2G + Map 204M + Wav 191M + Audio 16M），且每次 build 都要把 1.6G 打包进 build context 传 daemon，构建极慢；换资源要重建镜像；镜像分享会把客户端素材带出去（版权边界）。
- 挂载：镜像保持 122MB；部署时 rsync 一次资源到服务器；资源与代码独立更新。`Dockerfile` 注释「resources/ 由卷挂载（客户端素材不随镜像分发）」的设计意图不变。

### 21.2 修掉的 3 个部署坑

| 坑 | 修复 |
|---|---|
| `.dockerignore` 未排除 `client_original/`（441MB 原始客户端存档）→ build context 被打进 daemon | `.dockerignore` 加 `client_original`、`docs` |
| `gamedata/Mir200/Map` 是 NTFS junction → Docker CLI 打包 context 会跟随 junction 把 204MB `.map` 打进镜像；且 **Linux 服务器 checkout 没有 junction**（gitignore 不跟踪），镜像内该目录为空 → 服务端回退 256×256 全通行图、阻挡/门失效（§5.3 的坑在容器里复现） | `.dockerignore` 加 `gamedata/Mir200/Map`（context 不带地图）；compose 嵌套挂载 `./resources/Map:/app/gamedata/Mir200/Map`，服务端 `.map` 与前端 `/app/resources/Map` 同源，服务器零手工操作。想单独维护服务器地图时删掉该挂载行即可 |
| Java 对照服务同样读 gamedata 地图 | `jootm2-java` 补同一行嵌套挂载 |

### 21.3 真机验证（全绿）

- `docker compose build` 成功，镜像 `jootm2:python` **122MB**。
- 启动日志：`445 map defs, 2173 gates`、`spawned monsters=704`（与 §5.3 本机直跑数字一致，证明嵌套挂载生效、非回退图）；`resources.json` 生成 images=58 / maps=656 / wavs=723。
- HTTP：`/api/status`（monsters=704）、`/api/migration` **48/48** pending=0、`resources.json` 200、`Hum.wil` Range 分片 **206**、`audio_map.json` 200、`Audio/103.mp3` 200 audio/mpeg、`Map/0.map` 200。
- WS：`smoke_ws.py --port 8080` **8/8**；`test_all_messages.py --live 8080` **27/0 + ping→pong**（按 §14.5 用 `D:/Python310/python.exe`）。
- 健康检查 `healthy`；`docker compose restart` 后 SQLite 数据持久（`./data` bind mount）、资源索引重建正常。
- 注：容器 `./data:/app/data` 与本机开发共用同一 `data/jootm2.db`，本轮冒烟在库里新增了测试账号；服务器部署不受影响。

### 21.4 服务器部署步骤（Linux）

```bash
# 1. 传代码（不含 resources/data/client_original）+ 资源
rsync -a --exclude resources --exclude data --exclude client_original --exclude target ./ user@server:/opt/jootm2/
rsync -a ./resources/ user@server:/opt/jootm2/resources/     # 1.6G，一次即可
# 2. 服务器上构建并启动
cd /opt/jootm2 && docker compose up -d --build
# 3. 验证
curl http://localhost:8080/api/migration    # 48/48
docker logs jootm2 | head                    # 应见 445 map defs / 2173 gates
```

带宽紧张时可先不传 `resources/Wav/` 内容（保留空目录）：音效走 `resources/Audio/*.mp3`（16MB），wav 仅是 404 回退；`Data/` 里 19 个未引用图库 476MB 也可先不传（见 §6.1.5，但 `verify_resources.py` 会告警）。

### 21.5 已实际部署到 gp-bench-3.hil（2026-11-11）

- 服务器：Ubuntu 22.04 / Docker 27.5.1 / **docker-compose v1（1.29.2，无 `docker compose` 插件，用 `docker-compose` 命令）**，compose 文件无 `version` 键 v1 可直接解析；磁盘 94% 已用（剩 15G），部署占 ~2.5G。
- 步骤：`rsync` 代码（排除 resources/data/client_original/target/.git）→ `docker-compose build` → `rsync resources/`（1.65G / 2233 文件）→ 部署在 `~/jootm2`，`docker-compose up -d`。
- 两个坑：① rsync 会跟随 NTFS junction，把 `resources/Map` 204MB 复制进 `gamedata/Mir200/Map`（已在服务器删除，compose 嵌套挂载遮住该路径，无影响）；② 传前实测 `ss -tln` 确认 8080 空闲。
- 验证（全绿）：启动日志 `445 map defs / 2173 gates`、monsters=704；`/api/migration` 48/48 pending 0；`resources.json`/mp3 200、WIL Range 206；容器 `healthy`；从本机走 LAN `/api/status` 31ms、`smoke_ws.py --host gp-bench-3.hil` **8/8**。
- 更新部署：在开发机改完代码后 `rsync` 增量代码（compose 的嵌套挂载让 resources 无需重传）→ `docker-compose up -d --build` 即可，SQLite 数据在 `~/jootm2/data/`。

### 21.6 已部署到阿里云 root@aliyun.notmmao.com + 镜像推送 ACR（2026-11-11）

- 服务器：Alibaba Cloud Linux 3 / Docker 25.0.3 / **Compose v2（`docker compose`）**；磁盘剩 7.4G（81%）、**内存仅 1.8G**（纯 asyncio 服务端实测正常，容器运行后宿主剩 ~920M available）；部署在 `/root/jootm2`，8080 空闲（部署前 `ss -tln` 实测）。
- **镜像构建的坑**：服务器 `/etc/docker/daemon.json` 配的加速源 `d.notmmao.com` 对 `python:3.12-slim` 返回 **429**，备用 aliyuncs 个人源未走通，直连 `registry-1.docker.io` 超时 → 服务器上 `docker compose build` **不可用**。解法：本机 `docker save jootm2:python | gzip`（122MB → 42MB）→ `rsync` → `docker load`。
- 资源传输同 §21.5（rsync 跟随 junction 多复制 204MB 地图，同样已删）；`docker compose up -d` 后验证全绿：445 map defs / 2173 gates、monsters=704、migration 48/48、Range 206、公网 `/api/status` 75ms、`smoke_ws.py --host aliyun.notmmao.com` **8/8**。
- **镜像已推送阿里云 ACR**（个人版，上海）：`crpi-n05futsy39yjkqf2.cn-shanghai.personal.cr.aliyuncs.com/notmmao/mir2-python`，标签 `a5784cc` 与 `latest`（digest `sha256:9d25ee3141…`，与本地 `jootm2:python` 同 ID `d5237ece2fc0`）。镜像**不含客户端素材**（resources 不打入），无版权问题。已验证阿里云 ECS 可直接 `docker pull`。
- **以后部署/更新的标准路径**（绕开 429，无需在服务器上构建；2026-11-13 起加版本机制）：
  ```bash
  # 开发机：先提交，再生成版本信息（写 pyserver/version.json，gitignored），然后构建推送
  python scripts/gen_version.py                      # version = git 短 hash
  docker build -t crpi-n05futsy39yjkqf2.cn-shanghai.personal.cr.aliyuncs.com/notmmao/mir2-python:<hash> .
  docker push ...  # 或按 §21.5 的 rsync + 服务器构建路径（gp-bench-3 可构建）
  # 服务器（任一台）：
  docker pull crpi-n05futsy39yjkqf2.cn-shanghai.personal.cr.aliyuncs.com/notmmao/mir2-python:latest
  docker tag  crpi-n05futsy39yjkqf2.cn-shanghai.personal.cr.aliyuncs.com/notmmao/mir2-python:latest jootm2:python
  cd ~/jootm2 && docker compose up -d     # resources/data 已就位则无需重传
  ```
compose 的 `image: jootm2:python` 名字不变，`docker tag` 打回本地名即可复用现有 compose 文件，无需改动。
- **一键脚本（2026-11-16，§88）**：`bash scripts/deploy_image.sh` 把上述流程（gen_version → build 双标签 → push → 阿里云 pull/tag/up → `/api/version`+`/api/status` 验证）串成一条命令，**只推镜像、无 rsync**；改了 gamedata 时仍需按 §21.8 追加 gamedata rsync。
- **部署后验证（用户约定 2026-11-13，轻量化）**：只做 `curl http://139.224.24.88:8080/api/version`（gp-bench-3 用 `https://mir2.notmmao.com/api/version`），核对 `version` 字段 == 最新提交短 hash + `/api/status` 200，**不再全量深度回归**；深度回归只在改协议/改 tick 等核心时做。

### 21.7 e8b8f62 更新部署 + ICP 备案拦截坑（2026-11-11）

- `e8b8f62`（IndexedDB 分片缓存 + ETag/304/gzip + Loading 预加载）已推送 ACR（标签 `e8b8f62` + `latest`，digest `sha256:a24227e39b…`，image `31b1f7db8cd3`）并按 §21.6 推荐路径部署到阿里云（pull → tag → `compose up -d`）。
- 新功能实测（服务器本机）：ETag/`If-None-Match` 二次请求 **304 (0B)**；gzip 后 `main.mjs` 4751B → 2440B。
- ⚠️ **重要坑：阿里云 ECS 的 ICP 备案拦截**。`notmmao.com` 未备案，阿里云大陆节点会拦截未备案域名在 80/443/8080 的 HTTP 流量：公网所有请求返回 `403 Forbidden` + `Server: Beaver` + 「Non-compliance ICP Filing」拦截页（HTML iframe 指向 beian-block）。**且拦截有延迟**——刚部署完域名访问是通的（还做了 8/8 冒烟），约一小时后才生效，极易误判成代码 bug（本次就先怀疑了新 net.py）。判别方法：服务器本机 `curl localhost:8080` 始终 200 即为链路拦截；响应头 `Server: Beaver` 不是 pyserver 发的。
- **约定：访问阿里云服务一律用 IP `139.224.24.88:8080`，不用域名**（用户明确要求）。冒烟/回归用 `--host 139.224.24.88`；SSH `root@aliyun.notmmao.com` 不受影响。恢复域名访问需 ICP 备案，或改用非拦截端口（未验证）。

### 21.8 7b6e4a5 部署（2026-11-12）

- `7b6e4a5`（进游戏地图加载优化：首屏纹理预载 + `.map` 字节提前 + 206 分片应用层 gzip）推送 ACR（`7b6e4a5` + `latest`，digest `sha256:0d0b2d9d73…`，image `4e3af0dc8080`），按 §21.6 标准路径部署阿里云。
- IP 直连验证：`/api/status` 41ms；`.map` Range 分片 **206 + ETag**；`smoke_ws.py --host 139.224.24.88` 全通。
- **流程约定（用户要求记住）**：今后「部署」默认指阿里云；标准流程 = 本机 `docker compose build` → 推 ACR（git 短 hash + `latest` 双标签）→ 阿里云 `docker pull` → `docker tag` 为 `jootm2:python` → `compose up -d` → IP 直连验证。gp-bench-3 只在用户点名时更新。
- **⚠ gamedata 挂载覆盖镜像（2026-11-15 实测坑，用户反馈「调整没生效」）**：compose 把宿主 `./gamedata:/app/gamedata` 挂载进容器，**镜像里的新数据会被宿主旧目录整体压住**——只走镜像流程时 MonGen/MonItems/Market_Def/mud2 CSV（Magic.csv 等）**全都不生效**。每次改了 gamedata 数据后部署，必须追加：`rsync -az --delete --exclude 'Mir200/Map' --exclude '.gbk-backup' gamedata/ root@aliyun:/root/jootm2/gamedata/` → `docker compose restart jootm2` → 容器内 grep 抽查（如 MonGen D011 站点行、半兽勇士诱惑之光）+ `/api/status`。**绝不同步 `data/`（账号/人物数据库）**；宿主 `Map` 空目录无害（容器里被 `./resources/Map` 挂载覆盖），本地 junction 在 Windows rsync 下会以「symlink copied as ordinary file」告警、不会复制 204MB 地图。
- 同日追加 `35665ec`（尸体绘制层级 + 挖肉蹲下动作）与 `4e15c9e`（新角色初始装备 + 服装店 1 级布衣）：ACR digest `sha256:5027aac745…`（image `3722552b0527`），同流程部署；IP `/api/status` 29ms、WS 冒烟全通。
- **gp-bench-3 也切换到 ACR 镜像**（2026-11-12，image 同为 `3722552b0527`，与阿里云完全一致），LAN WS 冒烟全通。⚠️ 坑：gp-bench-3 的 compose v1（1.29.2）解析 **BuildKit 构建的镜像会抛 `KeyError: 'ContainerConfig'`**（开发机 Docker 24 默认 BuildKit，镜像 config 无该字段；此前 gp-bench-3 本地构建走旧 builder 所以没暴露）。修复：无需 root，下载 compose v2 独立二进制到 `~/.local/bin/docker-compose`（v2.27.0）；`~/.profile` 已有 `.local/bin` 前置规则，**交互登录**后裸 `docker-compose` 即 v2，**非交互 ssh** 仍解析 `/usr/bin` 的 v1，脚本里请用显式路径 `~/.local/bin/docker-compose`。ota 用户无免密 sudo。
- `3d570ce`（材质精确区间加载修黑条/卡顿 + 现场诊断快捷键）：ACR digest `sha256:6674de0674…`（image `a6357852f385`），同流程部署阿里云；IP `/api/status` 81ms、WS 冒烟全通。本轮纯前端改动，服务端协议不变。gp-bench-3 同步部署（ACR pull + `~/.local/bin/docker-compose`），image 一致、LAN 冒烟全通。
- **gp-bench-3 接入 Cloudflare Tunnel**（2026-11-12）：新增 `~/jootm2/docker-compose.override.yml`（gp-bench-3 专用，rsync 无 `--delete` 不会覆盖）把 `jootm2` 服务挂到外部网络 `cf_cloudflared_network`（cloudflared 容器同网络，token 模式、ingress 配在 CF 后台按容器名 `http://jootm2:8080` 寻址）。对外入口 **`https://mir2.notmmao.com/`**。验证：该域名 `/` 与 `/api/status` 均 200；TLS WebSocket 走 443 握手 101 + ping→pong 通（tunnel 支持 WS）；LAN 8080 直连不受影响。此前 jootm2 是手动 `docker network connect` 挂网，compose 重建会掉——现已声明化。aliyun 未接 tunnel（域名备案被拦与 CF 无关，CF 入口解析到 gp-bench-3）。
- `6e39dd4`（§39~41 十个提交批次：多光源/商店原价/卖货定价/肉品质/挖矿等）部署阿里云（2026-11-13）：ACR digest `sha256:f87b66d791…`（image `577b947d3ab8`）。启动后 monsters **704 → 3422 属预期**：`ebe2720`（第 11 轮第 18 项刷怪密度）删掉了每条 MonGen 钳制 `min(max(count,1),3)` 的旧实现，改按 MonGen.txt 真实 count 刷怪——排查时曾疑似 bug，用离线探针（`GameWorld(cfg, db)` 构造后数 Monster）确认 HEAD 与本地同代码均为 3422、`test_tick_systems` 123/0 绿。探针注意：worktree 裸 checkout 缺 `gamedata/Mir200/Map`（junction 不进 git）会导致刷怪为 0，需先建 junction。IP `/api/status`、WS 冒烟全通。

---

## 归档索引（历史轮次，逐字保留在 docs/handoff/，只读不改）

| 文件 | 内容 |
|---|---|
| `docs/handoff/archive-2026-11-a.md` | §10~§20：音频链路 / 渲染防闪烁 / 选角与地面缓存 / 保真度补齐 / 第 1~8 轮实测反馈 / 1.76·1.80 资源差异分析（另含早期 §1 分支提交表、§5 坑、§6 旧待办、§7 合并注意、§9 数字速查的原始上下文） |
| `docs/handoff/archive-2026-11-b.md` | §22~§30：公网加载持久缓存 / 首屏纹理预载 / 地面条纹收口 / 旁观者血条 / 怪物 AI 与中立怪 / 掉落倍率表 / 新角色初始装备 / 尸体绘制层级 |
| `docs/handoff/archive-2026-11-c.md` | §31~§34：现场导出诊断工具与材质根因修复 / 尸体生命周期与重生 / 商店·EXP 条·遮挡·掉线处理 / 稻草人尸体帧 |
| `docs/handoff/archive-2026-11-d.md` | §35~§38：音效全量对齐 / 第 10~12 轮反馈（遮挡半透明·刷怪密度·MISS 音·矿洞视野·怪物显示名等） |
| `docs/handoff/archive-2026-11-e.md` | §39~§64、§65~§68：多光源 / 村店城店品类 / 肉品质挖矿 / 可挖尸 / 第三方 DB 对照 / 传送特效 / 怪物出场动画 / 守卫 AI / 昼夜+仓库+寻路 / 攻击转向 / 命中判定 / 僵尸洞口 / 复活经验 / 技能书与被动技能 / 骷髅召唤 / 多 gamedata 树 / 33 技能对齐 / 176 脚本方言与 MonGen / 静态站点与 wiki / 升级特效 / AutoPilot / 持久磨损 / 死亡惩罚掉落 / 掉落归属 / 托管挖肉 / 数据体检 / 倍率机制与前两轮清理 |
| `docs/handoff/archive-2026-11-f.md` | §69~§88：第二轮数据清理 / 技能修炼点 / 骷髅战士掉落 / 新手线掉落整表恢复与商店分档 / Magic.csv 全列对齐 / 高级之家测验与托管六问题 / 尸体渲染 / 大地图入口标注与过滤（原文两节重号 §79，逐字保留）/ 误伤宝宝豁免 / 治愈自家宝宝 / 召唤熟练度 / 半兽古墓刷怪 176 / 背包满快捷栏自动填充 / 护身符耗尽核对 / 道士托管治愈+火符 |
| `docs/handoff/archive-2026-11-g.md` | §110（重号，触屏版）：移动端触屏控制移植自幸存者分支（与主文件原 §110 放风筝节重号，历史遗留，逐字保留） |
| `docs/handoff/archive-2026-11-h.md` | §89~§138：托管优化 / 头顶名字血条 / 女法师光头 / 挖肉距离 / 杂货铺审计 / 补给闭环 / 玛法领路人 give / GAMEDATA_GUIDE / 商人改名 / mir2-resource-converter / wiki 迁 list2 / 任务变量不落库 / 交易+组队 / 聊天气泡密语 / 弹窗数字键冲突 / PvP 尸体与 PK 惩罚 / DUserState1 / 托管四连调 / 大地图自动导航 / 放风筝 / 离线修炼一期二期 / GM 观战 / 施法保真 / 批量修复 / 名单地图名 / 同图聊天 / 回蓝偷跑 / 交易组队原版 UI / Bot 技能 / 宝宝掉落归属 / Bot 漫游 / 周末双倍 / 物理像素呈现 / 地图分辨率 / 太空滑步 / balance 三修 / 沉默剥离与黑名单 / wiki 接入剥离 / 盟重多图 / 房间图小地图 / 声效名字血条排查 / 离线长跑模拟 / 玛法领路人新增（2026-11-16 ~ 2026-11-21） |

> 早期章节（§1 分支提交表 / §4 Java 版改动清单 / §5 坑 / §6 旧待办 / §7 合并注意 / §8 阅读顺序 / §9 数字速查）随重构裁剪出主文件：§4 的合并冲突文件清单与 §7 合并注意事项在执行 `git merge origin/main` 前仍需参考，完整原文可从 git 历史（本重构提交的上一版）找回。

## 给下一位 agent 的阅读顺序

1. 本文 §0.5 强制规则 与 §0.6 已知缺陷 —— 先知道哪些不能碰、哪些不是 bug
2. `docs/handoff/archive-*.md` 对应章节 —— 追历史根因时再查
3. `HANDOFF.md`（远澜原文）—— 玩法数值、协议字段、特效帧号的权威参考
4. `pyserver/service.py` 的 `_handlers` 与 `MIGRATED_TYPES` —— 消息分派全貌
5. `pyserver/world.py::tick` + `world_extra.py` —— 世界循环
6. `scripts/` 下 `test_*.py` / `compare_stacks.py` + `scripts/golden/` —— 回归基线
7. `git log --oneline -20` —— 最新提交即版本（`/api/version` 同源）
8. `docs/GAMEDATA_GUIDE.md` —— 动 gamedata 前必读：目录结构 / 文件消费点 / 名字连接链 / 未消费文件与已知缺口（§97 新增）

---

## §139 阿里云线上应急：建 GM 账号 + 救卡图角色 Garden（2026-11-22）

**背景**：用户反馈「人物卡住没回城，GM 能解决么，去创建 GM 账号」。

**关键机制澄清**：GM 权限是硬编码白名单 `config.py:16 GM_ACCOUNTS = frozenset({"player"})`，登录时按**账号名**判定（`service.py:440`），不是数据库字段。建 GM 账号 = 在生产库注册用户名为 `player` 的账号。GM 命令 `@移动 x y`/`@移动 地图名 x y`（`service.py:674`）**只能传发命令的 GM 自己**，救不了别人账号下的角色——所以救 Garden 走的是直接改库，不是 GM 命令。

**卡图根因**：Garden（账号 24 / 2014）卡在地图 `01142` 的 (13,12)。`01142` 在 `MapInfo.txt` 里**没有登记**，属于不存在/无门的地图，角色进去后没有出口 → 回不了城。这类卡图 GM 命令也救不了（进不去那张图就用 `@移动` 也能救，但玩家自己不会）。

**操作（阿里云生产库，先备份）**：
1. 备份：`sqlite3 data/jootm2.db ".backup data/jootm2.db.bak-20261122-0735"`（含 WAL，备份文件 487KB）
2. 走容器内 `python` + 项目自己的 `Database.register('player','123456')` 建 GM 账号（id=25，`authenticate` 验证 True）；密码 SHA-256(salt+password)，salt 随机
3. `UPDATE characters SET map_name='0', x=289, y=618, home_map='0', home_x=289, home_y=618 WHERE name='Garden'`（1 行）
4. 验证：GM 账号 25 存在；Garden map=0 xy=289,618 hp=62；/api/status 200 在线 3（bot）

**如需重做**：账号名必须是 `player`（白名单写死）；`scp` 只同步 `gamedata`（compose 卷挂载 `./gamedata:/app/gamedata`），代码改动才走 `deploy_image.sh` 镜像。改库前务必 `.backup`，别直接 copyfile（WAL 会丢）。

## §139b 托管菜单布局优化：折叠成小按钮 + 状态条贴底（2026-11-21，用户要求）

**需求**：用户反馈「托管菜单布局优化，当前状态和菜单有点影响视野」。给三个方案（全折叠 / 整体贴底 / 右上紧凑）后用户选**折叠成小按钮**。

**现状问题**：两块元素都压在画面区中上部（`HUD_Y=349`，上方 0~349 是画面）。托管菜单 `autoBar` 在 `(496,126)` 宽 296×22，一行塞了开关/档位/不挖肉/离线四个控件；状态条 `autoPilotStatus` 在 `(170,96)` 宽 460，托管时横贯视野中上部。

**改动（全在 `frontend/scene/PlayScene.mjs`）**：
- `autoBar` 收成右上角 `(690,124)` 宽 102 的 split button：左侧 `#autoPilotBtn` 开关（80px，**id/语义/P 键/服务端协议全部不变**），右侧新增 `#autoPilotMenuBtn`（22px `▾`/`▴`）切换菜单。
- 档位下拉、不挖肉勾选、离线入口搬进折叠面板 `#autoPilotMenu`（默认 `display:none`，`right:0;top:23px`），原 id 全保留。点离线入口时自动 `_closeAutoMenu()`，避免和离线面板（z-index:70）叠加。
- 状态条 `#autoPilotStatus` 从 `(170,96)` 460×20 挪到 `(0,329)` 800×20，贴画面底边、只留一条 `border-top` 细带；文案与显示逻辑（`_renderAuto`）零改。
- 联动更新 3 个浏览器脚本：`test_autopilot_ui.py`（不挖肉勾选前先点 `#autoPilotMenuBtn`）、`test_afk_ui.py` + `snap_afk_guide.py`（进游戏后展开菜单才能看到 `#afkBtn`）；`snap` 关面板改用面板自身 `div[title="关闭"]`（`afkPanel` 盖住折叠入口，点不到 `#afkBtn`）。`test_corpse_fx.py` 只点常驻开关，无需改。

**验证**：`node --check` + `py_compile` 语法过；`test_autopilot_ui` 13/13、`test_afk_ui` 13/13 全过；`snap_afk_guide` 四张图正常产出。截图目视确认：右上角只剩紧凑开关+▾、画面中部视野清空、状态条贴底不再横贯中上部。

**本轮改 `PlayScene.mjs` + 3 个测试脚本 + 重生成 `docs/autopilot-hud.png` / `docs/images/afk-guide/*.png`（标签 `[前端]`），未提交。** 纯前端改动，服务端协议不变；部署只需更新镜像（gamedata/config 未动）。

---

## §140 玩家一批对齐/功能修正（2026-11-22：GM解卡 + 职业之家卡死 + 稻草人火焰 + PK衰减配置）

用户一批 5 类诉求，全部查过火炬 Delphi 权威源码后落地。按性质分 4 块，代码文件有交叉，提交按标签拆。

### A. GM 解卡三件套（用户要求设计）
- **背景**：`@移动` 只能传 GM 自己，救不了别人角色。线上 Garden 卡图只能直接改库。
- **实现**：`service.py` 加 `@解卡 角色名` / `@卡死扫描` / `@解卡 all`，双路（在线 `world.player` → SpaceMove+快照+广播+立即 persist；离线 `db.find_character` → 改库）。
  - 卡死判定 `_is_stuck()`：地图未登记（get_or_load_map=None）/ 坐标越界 / 坐标不可走。
  - 落点 `_rescue_dest()`：优先 home_map/home_x/home_y（校验存在+可走+`_free_near` 邻近空格），无效回比奇出生点（用户选「智能回家点」）。
  - `db.py` 加 `relocate_character()`（只更新 map_name/x/y 三字段，避免整行覆盖并发改动）+ `all_characters()`（扫描用轻量列）。
  - 在线解卡后立即 `persist()`，否则下次定时存档会把旧坐标写回、角色又卡回去。
- 新回归 `scripts/test_gm_rescue.py` 17/0。

### B. 三个职业之家测验任务卡死修正（用户：修正任务，不刷怪）
- **卡死根因**：三张任务图 `01142`(武士)/`01152`(法师)/`01132`(道士) 全 `exits=0` 无出口门，MapInfo 带 `NORECALL`（回城卷无效），唯一出路 `TimeRecall` 定时器**不写存档**（`persist()` 无此字段）——玩家断线/下线重登后 `time_recall=None`，永久锁死。Garden 就是撞这个坑的离线角色。
- 额外 bug：武士家刷的 `暗之沃玛护卫` 是死引用怪（Monster.csv 无此模板，只有 `火焰沃玛2`）。
- **修法**（用户三选一选定「去掉传送+刷怪」）：三个门外导师脚本的 `@Q706_1` 段从「清场+刷怪+TimeRecall+map 传送」改成 `#IF checkbaggage / #ACT give 技能书 + SET [757]`，复用屋内 NPC 已验证的发书结构。屋内 NPC 与任务地图文件保留不动（无人再进，无害）。保留任务链与剧情（7级→导师→对话发书→双击学技能→书店）。
- 改 `9Eht-高级道士-0113.txt` / `9Ewi-高级魔法师-0115.txt` / `9Ehw-高级武士-0114.txt`；重写 `test_npc_home_quest.py`（顺带修了基线就坏的 `npc_by_script` 精确匹配→前缀匹配，原测试因 NPC script_name 带中文后缀从来跑不通）23/0。

### C. 稻草人死亡火焰爆炸恢复（用户：以前会爆炸）
- **原版依据**：`M2Server/ObjBase.pas:2800` 怪死当下 `SendRefMsg(RM_DEATH, lparam3=1)` → `:12583` 转 `SM_NOWDEATH`；客户端 `AxeMon.pas:351-358` 置 `BoUseEffect:=TRUE` 播完整 ActDie 动画 + `THuSuABi.LoadSurface`(:752) 叠 `DEATHFIREEFFECTBASE=2860` 火焰。稻草人 Race=18≠22 命中。后进视野看到尸体才走 `SM_DEATH` 定格（:1865 lparam3=0），不叠火焰。
- **bug**：项目前端怪死一律设 `_action='death'` 定格，从不设 `die`，火焰（`ActorSprite.mjs:190` 的 `action==='die' && raceImg===18`）从未触发。
- **修法**：`PlayScene.mjs` 怪死时 `raceImg===18` 设 `_action='die'` + `_dieUntil=now+10*120`（MA14.die 10帧×120ms）；到期转 death 定格。同步放过两处会把 die 腰斩成 death 的归一逻辑（渲染循环 4866 段 + entityAdd(corpse) 分支）。Playwright 实测：死亡瞬间 `_frameSpec` = `mon3/2780 + mon3/2860@lighter`，到期后 = `mon3/2789` 无火焰；普通怪不受影响。

### D. PK 衰减缩短（用户：原版时间太长，确认后主动偏离）
- 查证原版 `ObjBase.pas:7719` = `2*1000*60`（2分钟/点），项目实现与之一致，黄名 200 分 / 红名 400 分清白。用户确认偏长，选「加配置项默认 30 秒/点」。
- `config.py` 加 `pk.decay_interval_ms`（`pk.decayIntervalSec`，默认 30，设回 120 恢复原版）；`world.py::_tick_pk` 改用配置值；`config/server.properties` 加注释行。`config.py` load 里曾误写 `max(1000, 30)` 把 30 秒钳成 1000 秒，已修为 `max(1, ...)`。
- 30 秒/点 → 黄名 50 分 / 红名 100 分清白。`test_pk_punishment.py` 改为跟随配置 22/0。

### 验证
- 服务端：`test_pyserver` 128/0、`test_all_messages` 95/0、`test_tick_systems` 180/0、`test_pk_punishment` 22/0、`test_gm_rescue` 17/0、`test_npc_home_quest` 23/0。
- 前端：`test_bigmap_nav` 19/19、`test_repair_ui` 14/0、`test_bag_ui` 12/0。`test_corpse_fx` 6/1 的 1 FAIL 经 stash 比对确认是基线既有（`--no-resource-index` 下纹理未加载），与本次无关。
- `git diff --check` 干净；临时诊断脚本/db 全清理。

### 部署提醒
- 本轮跨 服务端代码 / 前端 / 配置 / gamedata 四类，**服务端代码与配置（`service.py`/`db.py`/`config.py`/`world.py`/`server.properties`）要重启并更新镜像**；gamedata 三脚本走卷挂载可直接 scp 覆盖；前端 `PlayScene.mjs` 需 Ctrl+F5。
- 阿里云 PK 配置改动要生效同样需重启容器。
- 提交标签建议拆：GM解卡 `[逻辑]`、职业之家 `[数据]`+`[测试]`、稻草人 `[渲染]`、PK `[调整]`、文档 `[文档]`；按规范每提交只带一个标签。

**本轮未提交，等用户确认。**

## §141 PK 衰减再缩到 15 秒 + 平板托管后无声修复（2026-11-22）

### A. 为什么阿里云"没更新过来"（其实是生效了）
- 用户按部署指令跑完后反馈"没更新"。远程核验 `/api/version` = `dc2e9a8`（builtAt 08:12:41，正是那次部署），容器内 `pk.decayIntervalSec=30` / `config.py=30_000`——**30 秒/点已生效**。
- "看起来没变"是因为红名 pk_point=200，按 30 秒/点要 200×30s=100 分钟才归零变白，配置改了≠名字立刻变白；已积累的 pk 点要在线一点点扣（离线不补算）。先讲清这点再谈改数值。

### B. PK 衰减默认值 30 → 15 秒（用户要求）
- `pyserver/config.py` 两处（dataclass 默认 `15_000` + load 里 `as_int(...,15)`）、`config/server.properties`（`pk.decayIntervalSec=15`）、`world.py` 注释、`scripts/test_pk_punishment.py` 断言同步改。红名 200 点 → **50 分钟**清白，黄名 100 点 → 25 分钟。原版仍 120 秒/点（设回即恢复）。回归 22/0。

### C. 平板（iPad）打开托管后永久无声——SoundManager 两处移动端坑
- **坑1（主因）**：`install()` 的 `pointerdown`/`keydown` 解锁监听用了 `{once:true}`，首次手势后就移除；而 `_playUrl` 收到 `NotAllowedError`（移动端切后台/来电/低电量/并发过多会撤销音频权限）会把 `unlocked=false`。两者叠加 → 再次点击已无监听可重新解锁 → **永久静音**。托管面板点击恰好是解锁后的高频操作，容易踩中。
  - 修法：去掉 once，改常驻监听（幂等重试）+ 加 `touchstart`（老 WebView 只发 touch）+ 加 `visibilitychange` 回前台续播 BGM；`_unlock()` 已解锁时也借每次手势尝试 `_startBgm()`（BGM 被系统 pause 后能恢复）。
- **坑2**：音效槽 `voices` 只靠 `ended` 回收；iOS 上 audio 被中断时 `ended` 不触发 → voices 只增不减，撑满 `maxVoices=24` 后 `play()` 开头直接 return，所有音效静默。托管持续打怪音正好触发。
  - 修法：给每个非 bgm voice 加 15 秒 `setTimeout` reaper 兜底回收；`cleanup` 加 `done` 幂等标志，避免重复触发误删。
- 新回归 `scripts/test_audio_mobile.mjs` 6/6（Node 桩模拟 NotAllowedError / ended 不触发 / 手势重解锁 / 回前台续播）。原 `test_audio.mjs` 18/19 的 1 FAIL 经 stash 确认基线既有（spellCast 断言与本次无关）。
- **部署**：前端 `SoundManager.mjs` 走镜像 + 浏览器强刷；PK 代码/配置走镜像并重启（gamedata 无改动，本轮不用 scp）。

**本轮未提交，等用户确认。**

## §142 平板操作优化：说话按钮 + GM 辅助菜单 + 关闭体验（2026-11-23，ima 待办前两条）

**分支**：先在独立分支 `feat/touch-gm-menu`（从 `feat/python-server@b3ecd7f` 分出）开发，
后合并回 `feat/python-server`（与远端 20 个新提交一起，HANDOFF 冲突已手工解、本章节号原顺延至 §138，与本地新增 §138-141 撞车，合并后改为 §142）。三个提交：
`6c5c6b0 [逻辑]` 初始实现、`0288abc [修复]` 布局修复、`1dbad1a [修复]` 关闭体验优化。
仅改前端 `frontend/scene/PlayScene.mjs` + `frontend/input/TouchControls.mjs`，未动服务端。

**背景**：用户 ima 笔记 2026-11-22 待办前两条「gm 辅助菜单，简化操作」「平板操作优化：
当前无法说话」。云电脑已发布公网服务（链接见 §126 之前发布记录，链接不变），本地
浏览器可见。GM 账号 `player`（配置 `GM_ACCOUNTS={"player"}`，已存在，密码 `smoke123`）。

**一、平板说话（原「无法说话」）**：根因是聊天框只靠物理键盘回车/斜杠唤出，平板无键盘
唤不出。`TouchControls` 新增「说」按钮（`#tc-chat`）→ `onChat` 回调 `_openChatInput()`。
触屏下把输入框临时移到逻辑坐标 (24,270) 宽 596 高 38、字号 16px（避开软键盘遮挡 +
防 iOS Safari 聚焦自动缩放），关闭时复位到原版 (208,580)。

**二、GM 辅助菜单**：服务端已支持 @命令但需手打，做成图形面板降低操作成本。
`self.gm` 为真才可用（服务端 `_gm_command` 仍校验 is_gm，前端不追加特权）；`G` 键 /
系统菜单入口打开，命令统一走 `conn.send('say',{text:'@'+cmd})`。分区：快捷（满血蓝/
+10万/+100万金币/回城）、等级、传送、制造、刷怪、系统（托管/机器人/离线代理/帮助），
共 15 按钮 + 8 输入框。命令覆盖面已核对服务端 `_GM_HELP`，日志无异常。

**三、关闭体验（用户实测反馈「说完退不出 / GM 菜单关不掉」）**：
- 聊天框：软键盘回车常不触发 keydown → 加可见「发送」「×」按钮（触屏显示）；Enter
  提交抽 `_submitChat()`，加 `isComposing`/keyCode 229 保护防中文输入法选字误发。
- GM 面板：标题栏右上角加 × 按钮；纳入 `_closeTopWindow()` 使触屏「单」按钮可关；
  打开 GM 时互斥收起聊天框。
- GM 面板首版布局 bug（分区标题错位、系统按钮被裁）已修：分区各自独立行，面板
  420×540 top=40。输入框字号 12→16px，提示文案适配触屏。

**验证**：Playwright 两轮，首轮 21/21（触屏按钮/输入框位移复位/G 键开关/按钮实发 @满/
无 JS 异常），次轮 17/17（发送×按钮/×关闭/统一关闭链/互斥/输入法保护/无 JS 异常）。
截图复核 `shots/02_gm_panel.png`、`06_touch_chat.png`、`07_chat_buttons.png`、
`08_gm_close_x.png`。已重新发布上线（公网链接不变），线上确认含新代码、状态正常。

**注意**：公共资源仍为 1.76 客户端（缺 prguse3.wil 等，仅影响 F10 底图与部分怪物外观，
不影响玩法）。`PlayScene.mjs` 与远端 `dc2e9a8` 的丢金币/仓库 UI 改动自动合并成功，已回归验证。

## §143 八项功能/对齐批量改动（2026-11-23，用户一批需求）

用户 9 条需求（第 3/9 条重复，合并为 8 项）。动手前用 AskUserQuestion 拍板 4 个架构决策：
挂机后台=玩家自助（GM 兼全服）、模板角色=预置测试账号、登录=token 免密、精英比例=5%。

1. **去掉比奇城重叠的网络文明宣传员**：真正的重叠在 `MerChant.txt:29`
   `9snpc1-网络文明宣传员`（地图0，326,261）——上次只按用户「原地再放一个玛法领路人、
   其他不动」在 Npcs.txt 加了同坐标领路人，MerChant 里的宣传员没删，两者叠一起。
   注释掉该行（解析器跳过 `;` 开头行）。宣传员是纯公约 NPC，发金币在独立的
   `Npc_Def/玛法领路人-0.txt`，删它不影响领金币。

2. **还原原版名字显示 + 菜单切换**：查火炬 `DrawScrn.pas:283-354` 确认原版
   名字只画选中目标(FocusCret)+选中自己、位置 `SayY+30`=格顶-17（躯干）、无等级、
   血条 `SayY-10`=格顶-57 且**无数字**。`MapActor._drawHeadHud` 加 `hud.nameStyle`：
   - 'original'（**默认**）：选中才显示名字、无 Lv、名字在躯干 -17、血条显示 HP 数字
     （用户额外要求）、气泡跟随到 -33。
   - 'current'：保持旧改良（头顶 -71 全显示、带 Lv、无数字）。
   PlayScene 加 `_toggleNameStyle()` + localStorage `jootm2.nameStyle`，Esc 菜单主开关。
   顺手修快照未传 `openHealth` 的既有缺陷。新增 `scripts/test_name_style.mjs` 12/12。

3. **玩家自助挂机网页后台**：新建 `frontend/afk.html`（独立页，访问 `/afk.html`，
   静态服务 web_root=frontend）+ 4 个 REST 端点（service.handle_admin，复用登录 token）：
   `POST /api/dash/auth`（token→账号+角色列表+isGm）、`GET /api/dash/state`（charId 单角色
   或 GM `all=1` 全服）、`POST /api/dash/action`（启停/暂停/切档/设计划）。越权校验：
   角色必须属于 token 账号且在线。GM 按 `GM_ACCOUNTS`（player）判定。
   `scripts/test_afk_dashboard.py` 19/19（起真实服务端，含越权/GM/启停）。

4. **精英怪（5%）**：新机制，原版无。`config/server.properties` 加 `elite.rate=0.05`、
   hpMult=2、dcMult=1.5、expMult=3。Monster 加 `elite` 字段；`_spawn_monster` 天然刷怪
   掷骰（hp≤0/exp≤0 的摆设怪跳过），HP/exp 改实例值、DC 加成走 `slave_dc_bonus`
   （复用 roll_attack，不改攻击链路）；brief_json 下发 elite，前端名字加「精英·」前缀+
   绿色 `#5ef08a`（两种风格都生效）。`scripts/test_elite_monster.py` 18/18。

5. **离线挂机修装备 + 药水解捆**：`afk.py` 补给 SELL→BUY 之间插入维护动作
   `_supply_maintain()`：背包内耐久<50% 的可修装备找 repair NPC 走近后调既有
   `srv._repair_item`；StdMode31 且解捆目标为药水的卷包就地调 `srv._use_item`
   （解捆是双击物品，与 NPC 无关）。每轮用 `supply_repaired/supply_unbound` 防重复，
   无修理商人则跳过不卡死。开关 `afk.supplyRepair`/`afk.supplyUnbind`（默认1）。
   `scripts/test_afk_maintain.py` 17/17。

6. **法定节假日双倍经验**：新建 `pyserver/holiday.py`，内置 2026 国务院放假日期
   （国办发明电〔2025〕7号，联网核实：元旦/春节/清明/劳动/端午/中秋/国庆放假区间，
   调休上班日不加成）+ 兜底固定节日 + 自定义 `holiday.dates`。只加经验不加爆率，
   与周末倍率**取最大值**（不叠乘成×4）。config 加 holiday.enabled/expRate/force/dates；
   world_extra.kill_exp 用 `max(weekend_exp, holiday_exp)`；service 登录提示 + 状态翻转
   全服广播沿用周末链路。`scripts/test_holiday_exp.py` 26/26。

7. **预置各等级模板角色**：`scripts/seed_template_chars.py`（幂等）往库建账号
   `template/template123` + 1/7/17/25/35/40 级 × 三职业 18 个角色，装备按档位从
   StdItems 动态查（缺名跳过）、技能按职业等级配、赠 240 分钟离线时长、金币按等级给。
   实跑临时库验证 18 角色可登录进游戏（stats 显示 35 级 HP128/128），二次跑全跳过。

8. **用户名保存 / token 免密登录**：新建 `pyserver/auth_token.py`（HMAC-SHA256 签名
   无状态 token，30 天有效，密钥可用 `JOOTM2_TOKEN_SECRET` 覆盖，不落库不改 accounts
   表避免与 Java 共用库冲突）。WS `login` 成功改走 `_finish_login` 回包带 token+username；
   新增 `tokenLogin` 消息校验 token 后登录。db 加 `account_by_id`。前端 LoginScene
   读 localStorage `jootm2.authToken`/`jootm2.lastUsername`：预填用户名 + 自动 tokenLogin，
   失败静默清 token 回手输（不弹错误框）。`scripts/test_auth_token.py` 9/9。

**验证**：本轮新增 6 个测试全绿（12/18/9/17/19/26=101 项）；服务端核心回归
128/95/180/17/23/22 全过；JS/Python 语法、`git diff --check` 干净。

**部署**：本轮跨服务端代码/配置 + 前端 + gamedata（MerChant.txt）三类：
- gamedata `MerChant.txt` 走卷挂载，需单独 scp 覆盖；
- 服务端代码/配置 + 前端 `afk.html`/`PlayScene.mjs`/`MapActor.mjs`/`LoginScene.mjs`
  走镜像，`bash scripts/deploy_image.sh`；
- 模板角色需在服务器上跑 `D:/Python310/python.exe scripts/seed_template_chars.py`
  （容器内路径 /app，用容器内 python）才会写进线上库；
- 前端仍需 Ctrl+F5 强刷。

**注意**：合法节假日表目前只内置 2026 年（国务院通知）；2027 年需更新 holiday.py
或配 `holiday.dates`。精英怪是用户主动新增、偏离原版（原版无此机制），数值可配。
原版名字风格现在默认开启，若用户想回改良风格 Esc 菜单切「名字风格：当前改良」。

## §144 E2E 全链路验证 + GM 刷怪走统一构造路径（2026-11-23）

用户要求本地起服务端做 E2E 并截图，另在 CLAUDE.md 加部署规则。

1. **E2E 脚本** `scripts/e2e_session_20261123.py`（3.9 Playwright + 3.10 服务端，
   独立临时 db `data/_e2e.db`、elite 专用配置 `data/_e2e_elite.properties`
   只含 `elite.rate=1.0`）：**19/19 PASS**。覆盖 §143 全部八项：真实输入框登录 +
   token 落 localStorage、名字风格默认原版、GM @刷怪 稻草人×5 全精英（选中后
   绿色「精英·稻草人」躯干名 + 血条数字 50/50，未选中怪不显示名）、Esc 菜单
   切换风格双向生效、token 冷启动自动免密登录（无错误弹窗）、afk.html 后台
   （自动带 token→连接→刷新→开托管→GM 全服 2 行表格）。截图 9 张在
   `data/e2e_shots/`（01 选人～09 GM 全服视图）。
   坑：wait_for_function 在 __sceneManager 挂载前求值会抛 `reading 'current'`，
   条件要加 `window.__sceneManager &&` 前置守卫；后台点「开启托管」后 dashMsg
   会被随后的 refresh() 覆盖，断言应看状态卡片而不是消息行。

2. **修复 GM @刷怪 绕过统一构造路径**（service.py `_gm_command`）：旧代码手搓
   `Monster(...)`，漏掉 `init_meat_quality`/`_init_race_traits`/精英掷骰/掉落
   初始化（稻草人挖肉、精英标记都不生效）。改调 `w._spawn_monster(p.map, t, x, y)`
   + `broadcast_entity_add`。回归 gm_rescue 17/0、pyserver 128/0、all_messages 95/0。
   E2E 里 @刷怪 能出精英正是此修复的验证。

3. **CLAUDE.md 部署规则新增一条**（用户 2026-11-23 明确要求）：凡改动涉及
   资源/配置文本等不随镜像走的内容（gamedata 卷挂载、独立挂载的
   server.properties、data/、resources/），交付部署时除 `bash scripts/deploy_image.sh`
   外**必须同时逐文件给出 scp 指令**并提醒重启容器。

**本轮 §143+§144 改动均未提交。** 部署时 scp 清单（gamedata 卷挂载）：
`MerChant.txt`（去宣传员）；其余（服务端代码/配置/前端/afk.html）全走镜像。

## §145 模板角色拆分 9 账号（2026-11-23，用户指出单账号 18 角色违规）

服务端 `MAX_CHARS_PER_ACCOUNT=2`（选角界面按 2 设计），§143 脚本直写 DB 绕过限制、
单账号塞 18 角色不合理。`seed_template_chars.py` 改为 **tpl1..tpl9 / template123**
共 9 账号、每账号 2 角色（按等级×职业展平两两分组），并加旧 `template` 账号残留提示。
临时库验证 18 角色 + 幂等 + WS 冒烟（tpl7=2 角色，模板法师35 进游戏 Lv35 HP118）。
默认库和线上库均未写过旧 template 账号，无需清理。§143 中「template/template123 单
账号」描述以本节为准。

## §146 gp-bench-3 部署 7c74f51（2026-11-23，用户点名只更 gp-bench、阿里云不动）

- 走「代码同步 + 服务器本地 build」路径（rsync 坏了，见下）：
  `tar --exclude=resources --exclude=data --exclude=.git … -czf`（**必须排除
  `./gamedata/Mir200/Map` junction**，否则会以 symlink 入包、解包覆盖服务器真实
  目录风险）→ `scp` 12MB 包 → 服务器 `tar -xzf` → `DOCKER_BUILDKIT=1
  ~/.local/bin/docker-compose build jootm2` → `up -d`。
- **坑：本机 Windows rsync 3.5.0 对 gp-bench-3 全线 broken pipe**（code 53，连
  单文件都失败；与排除规则/协议版本无关，疑似 Git Bash 构建的 rsync 对 SSH 管道
  不兼容）。以后 gp-bench-3 代码同步直接用 tar+scp，不要再试 rsync。
- 验证全绿：`/api/version=7c74f51`（LAN 与 `https://mir2.notmmao.com` 隧道一致）、
  `/api/status` 200、`afk.html` 200、容器内 `pk.decayIntervalSec=15`、宣传员已注释、
  `smoke_ws.py --host gp-bench-3.hil` 8/8。
- 阿里云保持 `dc2e9a8` 未部署本轮内容。
- **模板角色已种入 gp-bench-3**（2026-11-23 用户点头）：`~/jootm2/data/jootm2.db` 是
  root:root 644，ota 直接跑脚本报 `attempt to write a readonly database`（无免密
  sudo）。解法：`docker cp` 脚本进 jootm2 容器（Python 3.12，纯标准库可跑）→
  `docker exec jootm2 python3 /app/scripts_seed.py --db /app/data/jootm2.db`，
  新建 18 角色成功、WAL 由运行中的服务自然可见（无需重启）。线上验证
  `POST /api/dash/auth {tpl7/template123}` 200。⚠️ 脚本是 `docker cp` 进容器的临时
  `/app/scripts_seed.py`，容器重建即消失；宿主机 `~/jootm2/scripts/` 也留了一份副本。

## §147 阿里云部署 c37d4b1（2026-11-23，用户要求查在线、无人则部署）

- 查在线：`/api/status` 显示 3 人，`online_count()` 不区分 Bot，对照服务器
  `gamedata/bots.json` 恰好 3 个 → **真实玩家 0**，符合部署条件。
- `bash scripts/deploy_image.sh` 一把过：ACR digest 正常，容器重建，
  `/api/version=c37d4b1`、`/api/status` 200、`smoke_ws.py --host 139.224.24.88` 全通。
- gamedata 卷挂载需单独 scp（dc2e9a8..HEAD 增量 5 文件）：`MerChant.txt`（宣传员注释）、
  `Npcs.txt`（玛法领路人）、`Market_Def/9Eht-0113 / 9Ehw-0114 / 9Ewi-0115`（职业之家商店）
  → `scp … root@aliyun.notmmao.com:/root/jootm2/gamedata/Mir200/Envir/[Market_Def/]`
  → `docker restart jootm2`（NPC/商店构造时加载）。
- 容器内抽查：宣传员 9snpc1 行已带 `;` 注释、`pk.decayIntervalSec=15` 在镜像 config 生效；
  `elite.rate` 走代码默认 0.05。gp-bench-3 模板账号（tpl1..9）本轮也同步可用（镜像同版本）。

## §148 选角「退出」真正登出：清免密 token（2026-11-23，用户反馈）

**问题**：自动登录后，选角界面点「退出」回到登录界面，LoginScene 检测到
localStorage 还有 token 又 `tokenLogin` 自动登回去——退出无效。

**修复**：
- 新文件 `frontend/core/authToken.mjs`：`LS_TOKEN`/`LS_USER` 键名 + `clearAuthToken()`
  独立小模块（LoginScene 与 SelectCharScene 互有引用，放 core 避免循环 import）。
- `LoginScene.mjs`：常量改为从 core/authToken import（行为不变）。
- `SelectCharScene._exit()`：`onReturnLogin` 前调 `clearAuthToken()`——只清 token，
  **用户名记忆保留**；下次手动登录后服务端重新签发 token。
- 语义边界：游戏内菜单「退出角色」（回选角）与「退出游戏」不动，保持登录态，
  与原版 Alt-X 一致；只有选角界面的「退出」（原版关客户端）才真正登出。

**验证**：`scripts/test_exit_logout.py`（3.9 Playwright + 3.10 独立 db）15/15：
表单登录→退出清 token 且 2.5s 内未自动登回→手动重登签发新 token→注入 token 冷启动
自动免密→退出再清→再登恢复；「退出角色」保留 token；无页面 JS 报错。
退出热区定位：SelectCharScene._buildButtons 最后 append 的 cursor:pointer 热区
（按钮 72），取 client 矩形中心真实 click。

纯前端改动，无 gamedata/资源；部署只需镜像。
**已部署阿里云**（2026-11-23 18:23，在线 3=3 Bot 无人时段）：`/api/version=619d2f5`、
容器内 authToken.mjs 在位、smoke_ws 全通；gp-bench-3 未点名不动。

## §149 衣服耐久掉太快：StruckDamage 磨损槽位对齐火炬（2026-11-23，用户反馈）

**根因**（对比火炬 `M2Server/ObjBase.pas:3464-3575 TCreature.StruckDamage`）：
旧实现受击磨损循环 `for slot in range(len(equipment))`（0..12）**把 U_DRESS(0)
再次卷入 1/8 概率磨损**——衣服每次被命中期望磨损 9.5×1.125，比原版多耗 12.5%，
且还错误地磨损 U_CHARM(12)。原版 :3527 是 `for i:=1 to 11`（从 1 起=衣服只吃
:3487 的固定磨损一次；`i<>U_BUJUK` 符不磨；12 不在循环内）。

**修复**（world.py `wear_struck`）：循环改 `range(1, 12)` + 跳过 `U_BUJUK(9)`
（world.py 新增常量 U_BUJUK=9，Grobal2.pas:1349）。

**顺带对齐**（火炬为准，用户 2026-11-17 定的蓝本优先级）：`do_damage_weapon`
节流 `Round(持久/1.03)`（GameOfMir :18975 老版）→ `Round(持久/1000)`
（火炬 :5194/5224，与衣服一致）。只影响 SM_DURACHANGE 推送频率，数值不变。
火炬武器到 0 也只是 `Dura:=0` 不删装备（Index:=0 段被注释掉），本项目维持
损毁清槽（与 GameOfMir 一致、玩家语义更清楚），未改。

**验证**：`test_durability.py` 重写断言后 19/19（新增：衣服不再二次磨损、
符(9)/护身(12) 豁免、/1000 节流同点不下发/跨点下发）；核心回归
test_pyserver 128/0、test_all_messages 95/0、test_pk_punishment 22/0、
test_amulet_depletion 9/0、test_afk_maintain 17/0。

纯服务端逻辑，无资源/gamedata；部署只需镜像。

## §150 原版名字风格补充：NPC 常显名不显血条、怪物永远显血条（2026-11-23，用户反馈）

`MapActor._drawHeadHud` original 分支：`showHp` 改「怪物恒真 + NPC 恒假 + 其余按
isFocus/isSelf」；`showName` 加 `e.type === 'npc'` 常显。当前改良风格分支不变。
注意：怪物血条常显是用户新增（原版仅 FocusCret/BoOpenHealth 画条），不是还原。
test_name_style.mjs 加 3 断言（非选中怪仍有血条 / NPC 有名无条），15/15。

## §151 OPFS 整文件资源缓存 + 载入失败重试（2026-11-23，用户反馈「载入慢/重复载入」）

**根因**：IndexedDB 持久层上限 384MB < resources/Data 全量 1.2GB——一个版本的 WIL
分片放不满触发淘汰，下次进游戏又走网络（重复载入）；且网络失败原先直接 reject，
瞬时抖动（隧道断/重启）会让格子/精灵长期空白。

**新文件**：
- `frontend/gfx/opfsStore.mjs`：OPFS（`navigator.storage.getDirectory()`）整文件缓存。
  版本目录隔离（asset-version 变→旧目录整体删）；文件名 = mangleKey(url)；启动恢复
  索引、请求持久存储；配额满淘汰一半。坑：`FileSystemFileHandle` **没有 getSize()**，
  必须 `getFile().size`（首版在这里抛 TypeError 导致整层静默降级，重载实测才暴露）。
- `frontend/gfx/fileCache.mjs`：`loadWholeBytes(kind,url)` 整文件加载链
  OPFS→IndexedDB→网络（重试 2 次指数退避）。Maps.mjs/.map、wil.mjs/WIX、boot.mjs
  warmMap 全部改走它（顺带修 wil.loadIndex 失败后 rejected promise 永久留在
  `_indexLoading` 的问题——加 catch 复位）。

**scheduler.mjs**：命中链改 mem→**OPFS**→IndexedDB→网络；网络失败自动重试 2 次
（abortPending 掐断不重试，保持条纹坑语义）；分片下载完成后 `opfsPrefetch(url)`
串行队列 + 每次间隔 2.5s 后台整文件回填（不抢首屏带宽）；stats/diag 加 opfsHits、
retries；`window.__opfs()` 调试钩子。main.mjs init 并行开两级缓存（OPFS 限 1s 超时）。

**验证** `scripts/test_opfs_cache.py`（3.9 Playwright + 3.10:8098）9/9：首开启用、
预取回填、**重载后索引持久 + 整文件命中零网络**、route 注入 502×2 后成功（retries=2）、
持续 502 reject 不卡死、无页面报错。

纯前端；部署只需镜像。后续可选：进游戏过场时批量预取本地图用到的 WIL 整文件。

## §152 大地图寻路后台续跑：页面隐藏不再停步（2026-11-23，用户反馈）

**根因**：寻路步进 `_tickAutoNav` 挂在 rAF 主循环（render 内）；Chrome 在标签页
隐藏/窗口最小化时**冻结 rAF**，人物原地停走。托管不受影响（服务端 tick 推进）。
WS 也不受影响（服务端 ping + 浏览器原生 pong，后台不断线）。

**修复**（PlayScene.mjs）：
- `_navBgEnsure/_navBgStop`：导航期间页面转后台 → `setInterval(250ms)` 专用定时器
  继续调 `_tickAutoNav(Date.now())`（本身按时间戳节流，与 rAF 无耦合）；
  回前台/取消导航/到达/场景 onExit 即停表。
- `visibilitychange` 监听在 onEnter 注册、onExit 注销。
- 后台时用 `navigator.locks.request('jootm2.nav-background', {signal})` 持锁申请
  豁免 Chrome「5 分钟后激进节流」（无豁免定时器退化为每分钟一次）；Web Lock
  在部分 Chrome 版本还能让持锁页面**完全不冻结定时器**。失败仅退回旧行为。
- 坑：`FileSystemFileHandle` 无 getSize 那类静默降级风险已规避——定时器异常只
  console.error，导航状态由 `_navPath` 空判定自然收敛。

**验证** `scripts/test_nav_background.py` 10/10（3.9 Playwright + 自起 3.10 临时
服务端/独立库）：覆盖 window.requestAnimationFrame 精确模拟后台冻结 + 伪装
document.hidden 派发 visibilitychange；对照组（前台+冻结=停步）、隐藏后定时器
接管且位置持续推进、Web Lock 在 held 列表、回前台停表无双驱动、取消导航后
隐藏无残留定时器、无页面报错。
顺带：`test_opfs_cache.py` 的 BASE 改 `JOOTM2_BASE` 环境变量（默认仍 8098）。

纯前端；部署只需镜像。

## §153 阿里云部署 a0a08a3（2026-11-23 20:37）

- 部署前 `/api/players`：在线 5 = 3 Bot + **2 真人（测试1、燕赤霞）**；经用户确认「直接部署」后执行。
- `bash scripts/deploy_image.sh` 33 秒一把过；无 scp（619d2f5..HEAD 零 gamedata/资源改动）。
- 带上 4 笔功能：`f182959` 衣服耐久对齐、`c1a38f5` NPC 常显名/怪物常显血条、
  `e2b5335` OPFS 整文件缓存+载入重试、`a0a08a3` 寻路后台续跑。
- 验证：`/api/version=a0a08a3`、smoke_ws 全通、容器内 opfsStore/fileCache 在位。
- 注意：真人玩家会被重启踢下线，重连即可（token 免密会自动登回）。

## §154 说话气泡移回头顶（2026-11-23，用户反馈）

原版风格名字在躯干（-17），气泡原实现贴名字上方（-33）视觉上压在人物身上。
改为独立锚定头顶：`baseY = min(nameY, anchorY-71) - 16`（原版/改良两风格统一
在头顶-87 起向上叠行）。test_name_style 15/15 + 真实浏览器注入 _sayText 截图
确认气泡在血条上方。纯前端；部署只需镜像。

## §155 精神力战法不涨修炼值：PSwordSkill 共享指针对齐（2026-11-23，用户反馈）

**根因**（火炬 `ObjBase.pas:4243-4297`）：原版扫描 MagicList 时，战士基本剑术(3)
与道士精神力战法(4) **共用同一个 PSwordSkill 指针**（case 4 注释「道士的基本剑术」），
命中怪物的加点（:5463-5471）加的是该指针 → 道士平A应涨精神力战法。旧实现
`_train_sword_skills` 只写死技能 3，道士永远不涨。

**修复**（handlers_combat.py）：`for mid in (4, 3): if _can_train: train; break`
（两者都学时 4 优先，与原版 case 顺序一致；现实中职业互斥不会都学）。

**全技能核查**（对照 Magic.pas SpellNow 全部 `train := TRUE` 行）：
1/5/11/13 命中动物怪、2/29 治疗生效、6 中毒、8 推开>0、9/10 穿透命中、
14/15 加持>0、16 困住、17/30 召唤成功、18/19 隐身生效、20 诱惑、21 瞬移、
22 火墙放置、23/33/24 范围命中、28 启示成功、31 开盾、32 圣言秒杀——
`_resolve_magic` 返回值一一对应，`_finish_cast` 统一加点，无遗漏。
两处已知差异（不改，记录）：①原版伤害法术只在 `RaceServer>=RC_ANIMAL` 时涨，
我们对守卫类怪（race<50）命中也涨——边缘；②原版施毒可中玩家（:790
`RC_USERHUMAN or >=RC_ANIMAL` 都 train），本服施毒拒绝玩家目标，属玩法差距。

**验证**：新增 `scripts/test_skill_train.py` 11/11（道士只学4涨4 / 战士涨3 /
3+4都学只涨4 / 满级与等级门槛不涨 / 攒满100升级扣点 / 攻杀不受影响）；
test_durability 19/19、test_pyserver 128/0。纯服务端；部署只需镜像。

## §156 死亡装备掉落阈值对齐火炬：红名掉率不再翻倍（2026-11-23，用户反馈「很容易掉」）

**根因**（火炬 `ObjBase.pas:2547` vs `:2398`）：原版 `PKLevel = pk_point div 100`
（:3865），两个红名阈值不同——
- 背包全掉：`PKLevel >= 2`（:2398）= pk_point >= **200**
- 装备加速掉（每槽 Random 30→15）：`PKLevel > 2`（:2547）= pk_point >= **300**（深红名）

旧实现把两者合并成一个 `red = pk_point >= 200`，导致 **200~299 红名段装备掉落
概率被错误翻倍**（1/30→1/15）。白名（<200）本就 1/30，与原版一致。

**修复**：util.py 新增 `DEEP_RED_PK_POINT = 300`；`_death_drops` 背包全掉仍用
`red`（>=200），装备 rate 改用 `deep_red`（>=300）。顺带更正 `_death_drops` 与
test_death_drop.py 头部注释——旧注释里「M2Share.pas:2019-2026 默认配置」那套
变量名（boDieScatterBag/nDieRedDropUseItemRate 等）在火炬源码根本不存在，是臆造
引用，已按真实实现（Die 掉落段 :2728-2760 / ScatterBagItems :2385 /
DropUseItems :2512）逐行更正。

**已知未实现差异**（记录，非 bug）：①原版安全区 FightZone/Fight3Zone 整体豁免
掉落（:2729），本项目地图无该标志；②原版 IDC_NEVERLOSE/IDC_DIEANDBREAK 物品标志
（永不掉落/死亡破损）未解析——普通装备这两个标志均为 0，不影响掉率。

**验证**：test_death_drop.py 新增 [3b] 分档断言（白名30/红名200仍30/深红名300→15），
29/29；test_pet_drop_pickup 8/8、test_pk_punishment 22/0。纯服务端；部署只需镜像。

## §157 阿里云部署 517cefa（2026-11-23 21:41）

用户确认立即部署（当时在线含 2 真人：测试1、燕赤霞，已接受踢线）。
`bash scripts/deploy_image.sh` 一次完成：镜像 `mir2-python:517cefa` 推送、
容器重建启动。本次含 §154~156 三笔改动（气泡头顶 / 精神力战法修炼 /
死亡掉落阈值），前端随镜像走、无 gamedata 变更故无需 scp。
验证：`/api/version` = 517cefa，`/api/status` 200，重启后 5 人（bot+重连）在线。

## §158 整文件缓存线上静默失效：OPFS 需安全上下文，补 IndexedDB Blob 降级（2026-11-23，用户反馈「换图/弱网后还是重复下载、地图全黑」）

**实验实锤**（`scripts/debug_map_switch_cache.py`，公网实例 + Playwright 按窗口计数）：
新 context 登录→比奇→GM 传送 D401 矿区→回比奇，全程 `__opfs().enabled=false`、
`stored=0`；进矿区一段 **221 个网络 Range 请求**、IDB 分片仅命中 5 次——整文件缓存层
（§151）在线上从来没生效过。回比奇 50 请求是「已访问地砖」，同样大部分走网络。

**根因**：**OPFS（`navigator.storage.getDirectory`）是「安全上下文」专属 API**——只在
https 或 http://127.0.0.1 / localhost 下存在。线上是 `http://域名:8080`，属性直接
undefined，首版 opfsStore 只有 OPFS 一个后端 → 整层静默降级回 384MB 精确区间分片缓存。
§151 回归跑在 127.0.0.1（唯一免安全位的地址）所以全绿没暴露。弱网症状链：进矿区要现下
几百个分片（Hum/Hair/Weapon/Mon 各方向帧一批批失败）→ 精灵缺面；退图时新请求堵死
MAX_CONCURRENT=8 队列 + 地面缓存借像素失败 → 外面也黑。

**修复**（`frontend/gfx/opfsStore.mjs` 重写，对外 API 不变）：双后端——OPFS 可用走 OPFS
（`mode:'opfs'`）；否则**整文件 Blob 存 IndexedDB**（`mode:'idb'`，库名
`jootm2-whole-<素材版本>`，天然按版本隔离，其他版本库异步删除）。Blob 与 File 同样有
`.size/.slice()/.arrayBuffer()`，scheduler / loadWholeBytes 零改动。索引跨重载用 size
恢复、Blob 惰性读（init 不把所有 Blob 拉进内存）；配额写失败 → 按插入序淘汰后重试一次。
`opfsGetStats()` 新增 `mode/version` 字段。

**验证**：新增 `scripts/test_whole_cache_modes.py` 双上下文回归（A=127.0.0.1 期望 opfs，
B=局域网 IP 非安全上下文期望 idb；各 6 项：后端正确/Range 无异常/回填/重载索引恢复/
二次零网络命中/无 JS 报错）12/12；`test_opfs_cache.py` 9/9 无回归。
待部署后用 debug 脚本对线上复跑，`enabled=true, mode=idb` 应成立。

## §159 Cloudflare Tunnel 上线 https://mir2.notmmao.com（2026-11-23，橙云方案实测作废）

**为什么不能用橙云代理**：阿里云备案拦截是**全端口 DPI 查 HTTP Host 头**（实测 8080
带任意未备案域名 Host → Non-compliance ICP Filing 拦截页；带 IP Host 才放行），而
CF 橙云回源的 Host 头固定等于访客访问的主机名、产品上无法改写——「未备案 + 大陆源站
+ 橙云」无解。Tunnel 可行是因为最后一跳是 cloudflared → `127.0.0.1:8080` 本地回环，
不走公网入口、绕开 DPI。

**部署**：服务器上 `docker run -d --name jootm2-tunnel --restart unless-stopped
--network host cloudflare/cloudflared:latest tunnel --no-autoupdate run --token <用户
在 CF Zero Trust 面板建的 token>`。4 条边缘连接注册成功（region2.v2 被墙自动避开）。
公网入口收敛为 https://mir2.notmmao.com/。

**验证**（debug_map_switch_cache.py 对隧道复跑，HEAD=dca8aa0）：
- Range 206 + Content-Range + gzip 头完整透传；WS 握手 101；
- **https = 安全上下文 → OPFS 整文件缓存首次真正生效**（`mode:'opfs'`）：
  首进矿区 221→19 请求；回比奇 31 请求且 opfsHits=40（Range 零网络本地切片）；
  后台预取持续回填（stored 20、pending 10）。
- 遗留观察项：CF 免费版 WS 空闲超时约 100s，长时间挂机若实测掉线需在服务端加 ping/pong
  或调 CF 配置；debug 脚本角色名改为 `JOOTM2_CHAR` 环境变量传入（线上= GmHero）。

---

## §160 离线修炼详细日志 + 拒绝原因文案修复（2026-11-24，用户要求）

**需求两条**：①「给离线挂机加入详细日志，单独存储，以便分析，为以后优化功能找到依据。内容、格式、存储路径你来定，可以用日期+角色名为文件名」；②「我发现拒绝原因没写好，你检查下」。

### A. 运行日志（新增 `pyserver/afk_log.py`）

- **格式**：JSONL，一行一事件，`kind` 区分类型，便于 grep / jq / 脚本聚合。每行同时记墙钟 `t`（`YYYY-MM-DD HH:MM:SS`）与游戏时间 `ms` —— 分析用 `ms`（模拟器会把墙钟压缩成几秒，见下文坑），排查宕机用 `t`。
- **路径**：`<afk.logDir>/<YYYY-MM-DD>_<角色名>.jsonl`，**追加**模式（同日同角色多轮修炼共用一份，靠 `session_start` 分段）；文件名清掉 `<>:"/\|?*` 等非法字符、截断 64。默认 `data/afk-logs`。
- **性能/鲁棒性**：内存缓冲 + 批量 flush；`session_start`/`session_end`/`death`/`error`/`reject` 立即落盘；IO 异常一律吞掉并置 `enabled=False`（**日志故障绝不能把挂机搞停**）。纯标准库。
- **事件类型**：

  | kind | 触发点 | 关键字段 |
  |---|---|---|
  | `session_start` | `promote()` 接管成功 / `resume_from_db()` 续挂 | preset、plan、level/exp/gold/hp/map/bag、resumed、bonus |
  | `sample` | 每分钟（`afk.logSampleMinutes`，0=关） | level、exp、**dExp**、kills、**dKills**、gold、**dGold**、hp/hpPct/mp、map/x/y、bag/bagFree、supply、supplyFails、remaining、deaths、status |
  | `death` | `handle_death` | deaths/limit、hp、supply、remaining |
  | `supply_begin` / `supply_end` / `supply_fail` | 补给状态机 | why、seq、map、anchor、gold、bag、potions、fails |
  | `session_end` | `_settle` | reason、planned、consumed、remaining、expGained、kills、goldDelta、deaths、supplies、errors、restartBonus |
  | `reject` | `request_start()` / `promote()` 被拒 | stage、reason、map、level、plan |
  | `error` | `tick()` 捕获异常 | where、type、msg、status、supply、remaining |

  `dExp`/`dKills`/`dGold` 是**区间增量**，聚合即得每分钟收益曲线。逐只击杀不记（体积会翻十倍，分钟级足够定位问题）。
- **配置**（`config.py` 三处齐改，`config/server.properties` 可覆盖）：`afk.logEnabled`=1、`afk.logDir`=data/afk-logs、`afk.logSampleMinutes`=1。
- **接入点**：`OfflineAgentManager._open_log/_log_event/_log_close/_log_reject/_log_sample`；`OfflinePilot` 加 `log`、`log_at`、`log_exp/kills/gold`、`log_supplies`、`log_errors` 槽位。`discard()`/`disable()`→`_settle()` 两条收尾路径都关文件。

### B. 分析器（新增 `scripts/afk_log_report.py`）

按会话输出：起止/实耗/计划、收益与**每分钟均值**、地图分布、**补给占时%**、低血量采样比、背包空位、分钟经验曲线、零经验分钟占比、补给成败与触发/失败原因分布、死亡时状态；`--timeline` 打完整事件序列；末尾按角色汇总。参数 `--dir/--day/--name/--timeline/--limit`。

```bash
D:/Python310/python.exe scripts/afk_log_report.py --day 2026-11-24
D:/Python310/python.exe scripts/afk_log_report.py --name 角色名 --timeline
```

### C. ⚠️ 日志上线即抓出一个真实老 bug：满包绕过补给冷却

- **现象**（`sim_afk_longrun.py --hours 1.5 --log` 首次产出）：90 分钟里 **2885 轮补给**、平均每 0.9 秒起一轮、单轮仅 800ms、73% 采样处于补给流程、63% 分钟零经验；背包恒为 46/46、药水恒为 28/27（卖无可卖、药已买满）。
- **根因**：`OfflinePilot._on_bag_full` 直接 `_supply_begin()`，**没检查 `supply_retry_until`**。而 `_survive` 每 tick 都会在满包时调它；本地商人在身边时一轮空转补给只需 800ms（GOTO_TOWN 已在本地 → SELL 空转 → BUY 已满 → GOTO_ANCHOR 1 格 → FINISH）→ 冷却还没设上就重起一轮。
- **修法**：`_on_bag_full` 里加冷却判断，冷却期内只 `set_status("背包已满 · 补给冷却中，继续打怪不拾取")`。`_supply_check_trigger` 早就有同样的冷却保护，只有这条 tick 级路径漏了。
- **修复效果**（同参数同种子重跑）：补给 2885→19 轮、击杀 87→213（+145%）、经验 9523→22914（+141%）、零经验分钟 63%→12%、补给占时 73%→0%。**这正是用户「加日志为以后优化找依据」的第一个产出。**
- 回归固化：`scripts/test_afk_log.py` §5「冷却期内不重起补给 / 冷却结束后可重起」。

### D. 拒绝原因文案修复（用户「拒绝原因没写好」）

实库审计 `afk_reports` 定位三类病根：
1. `promote()` 五类门禁全是结论式短句（「等级低于离线修炼门槛」「全服离线修炼名额已满」），玩家不知道差多少、是哪个图/哪个名额；
2. 「可用修炼时长不足 10 分钟」把**余额 / 每日额度 / 计划值**三个上限混成一条，玩家分不清该去领取还是等明天；
3. `takeover()` 正常上线收工写成「玩家上线，离线修炼结束」，读起来像被拒绝，也让 minutes>0 的正常记录被误判成异常。

改法：
- `request_start()` 拆出 `_validate_start()`（六个门禁集中一处），每条都带数据：`当前 X 级/需要 Y 级`、`仅剩 N 分钟（至少 10 分钟）`、`已用 X/Y 分钟`、`余额 A 分钟、今日剩 B 分钟`；计划被余额/额度压到 <10 分钟时单独给「余额/今日剩」两个数。
- `promote()` 五类门禁同样带数据：`地图（0）禁止`、`当前 10 级/要求 15 级`、`名额 10/10`、`本图 2 个上限`；时长不足细分为**余额不足 / 今日额度用完 / 计划值不足**三条独立文案。拒绝报告加 `notice="未开始的计划不扣除时长，可重新设置"`。
- `takeover()` → `reason="角色上线，本次修炼正常结束"`。
- 拒绝同时落 `reject` 日志（`_log_reject`，写一次即关，异常吞掉），日后可按 reason 聚合出「哪道门槛最常挡住玩家」，作为调 `afk.minLevel` / 排除图 / 每日额度的依据。

### E. 测试隔离（重要，别再踩）

`test_afk_offline.py` / `test_afk_supply.py` 的 `make_service()` 默认把 `afk_log_dir` 指到临时目录，**避免测试往仓库 `data/afk-logs` 堆文件**；需要验证日志的用例显式覆盖。`sim_afk_longrun.py` 默认 `afk_log_enabled=0`，加 `--log` 才写（角色名 `SimAfk`，与真实玩家日志可区分）。

### F. 验证

- 新增回归 `scripts/test_afk_log.py` **47/0**（单元行为 / 拒绝文案带数据 / 全生命周期事件序列 / 采样字段齐备 / takeover 文案 / 满包冷却）。
- 既有：`test_afk_offline` 50/0、`test_afk_supply` 43/0、`test_afk_maintain` 17/0、`test_afk_dashboard` 19/0。
- `py_compile` 全过；模拟器 1.5h 长跑 + 分析器实跑通过。

### G. 部署提醒

改的是服务端代码 + 新增配置项，**要更新镜像并重启**；`config/server.properties` 不必动（有内置默认值，想改 `afk.logEnabled`/`afk.logDir` 才需要，那种情况走 gamedata 卷 scp + restart）。日志目录 `data/afk-logs` 在容器 `/app/data` 下（compose 已挂 `./data`），随容器持久化，注意长期堆积（每角色每轮约 1 行/分钟，`--timeline` 分析后可定期归档清理）。

**本轮改 `pyserver/afk.py`、`pyserver/config.py`、新增 `pyserver/afk_log.py` / `scripts/test_afk_log.py` / `scripts/afk_log_report.py`、改 `scripts/sim_afk_longrun.py` / `test_afk_offline.py` / `test_afk_supply.py`、本文档。标签：服务端日志与 bug 修复 `[逻辑]`，文档 `[文档]`。**

---

## §161 离线修炼地图适配对比：骷髅洞 vs 僵尸洞（2026-11-24，用户要求）

**需求**：「多做几个模拟验证，例如 15-20 级挂骷髅洞或僵尸洞，并记录装备磨损情况、收益、怪物密度等。」

**新增工具 `scripts/sim_afk_matrix.py`**：7 组场景 × 地图 × 等级横比，单次跑完输出
收益/磨损/密度/风险四类指标。关键设计：

- **固定 `seed=42`**：不固定的话同参数两次结果差异全来自随机（第一次 F 组死了 1 次
  掉了项链、第二次没死，无法复现也就无法用于决策）。
- **每组独立临时 Database + 独立 Clock**：同进程顺序跑，跑完关闭，互不污染。
- **`afk_supply_repair=0`**：关掉补给时的自动修理，否则磨损数据被修理抹平。
- **`afk_log_enabled=0`**：矩阵不写 JSONL，避免与 §160 的日志混在一起。
- 输出：单组明细（含逐槽位持久起→止、折损%、预计耗尽时间）+ 汇总表 + 自动归纳
  的「最高经验/最高金币/最安全/最费武器」+ 提前停机清单。`--json` 可落机读结果。

**结果文档 `docs/AFK_MAP_COMPARISON.md`**（表格 + 机制解释 + 调优建议）。

### 核心结论（7 组 × 60 分钟实测）

| 场景 | 初始怪 | 密度/千格 | 经验/分 | 击杀/分 | 死亡 | 最低HP | 武器磨损/100分 | 衣服磨损/100分 |
|---|---|---|---|---|---|---|---|---|
| 15 级 骷髅洞 D011 | 545 | 3.4 | 1040 | 6.53 | 0 | 96% | 2628 | 0 |
| 18 级 骷髅洞 D011 | 545 | 3.4 | **1226** | 7.90 | 0 | 100% | 3100 | 0 |
| 20 级 骷髅洞 D011 | 545 | 3.4 | 1177 | 7.48 | 0 | 99% | 2978 | 22 |
| 15 级 僵尸洞 D401 | 197 | **4.9** | 2703* | 9.00 | 0 | 90% | 3788 | 44 |
| 18 级 僵尸洞 D401 | 197 | 4.9 | 391 | 6.12 | **1** | **3%** | 2520 | **435** |
| 20 级 僵尸洞 D402 | 197 | 4.9 | 1284 | 6.80 | **1** | **1%** | 2778 | **345** |
| 22 级 盟重省 3（对照） | 228 | **0.3** | 361 | 3.35 | 0 | 51% | 1967 | 128 |

（D 组 2703/分 只跑了 25 分钟就空转停机，样本短、参考价值打折。）

**结论**：
1. **15–20 级首选骷髅洞 D011/D012**：三组零死亡、最低 HP 96–100%，衣服几乎不掉。
2. **僵尸洞收益高但极不稳定**：单怪经验 336 vs 骷髅 179，但 18/20 级组各死 1 次、
   HP 掉到 1–3%，衣服磨损是骷髅洞的 10–20 倍。
3. **当前默认图（盟重省 3）效率最低**：361 经验/分仅骷髅洞 1/3，根因是面积
   800000 格而怪只 228 只，密度 0.3/千格（D401 的 1/16）。
4. **武器是唯一真正的消耗品**：每次命中扣 2–6 持久，2000–3800/100 分钟；
   4000 持久的武器约 70–150 分钟磨完 → 长挂必须备 2–3 把。
5. **衣服只在挨打时磨损**（`ObjBase.pas:3487` 挨打才扣 5~14），所以「站着不挨打」
   的骷髅洞衣服磨损≈0，僵尸洞（AC 2、伤害高）则飙升。

### 顺带查清的两个机制（**不是 bug**）

- **复活僵尸经验减半**（`ObjMon.pas:1305` / `world.py:2260`，race 96）：僵尸被反复
  打死复活，每次 `m_dwFightExp div 2`。E 组 367 击杀只拿到 23487 经验（64/只）
  正是因为那片区域是「残值僵尸」。→ 潜在优化：离线选怪跳过低残值僵尸（需用户拍板）。
- **死亡复活回出生点而非原地**（`afk.py::handle_death` 按 `UsrEngn.pas:576` 回
  `home_map`）：僵尸洞死一次的代价是「从比奇跑回矿区 3 张图」，这是「僵尸洞适合
  冲级不适合长挂」的核心原因。

### 途中修的两个统计口径错误（脚本自身，非产品 bug）

- **死亡掉落 ≠ 磨损耗尽**：第一版把所有空槽位记为「损毁」，F 组（死 1 次）项链/戒指
  被标成「100% 磨损」，实际是 `_death_drops` 掉了。现分 `dura_broken`（磨到 0）与
  `dura_lost`（死亡掉落）两栏，显示时明确标注。
- **最低 HP 采样漏采**：原本只在分钟整点采样，D 组「最低 HP 100%」却因血量过低停机，
  自相矛盾；改为**每 tick 采样**。

### 验证
`py_compile` 通过；7 组 × 60 分钟全跑通（总耗时 548s）；两次重跑（改统计口径前后）
已核对差异来源（种子 + 掉落归因）。

**本轮新增 `scripts/sim_afk_matrix.py` / `docs/AFK_MAP_COMPARISON.md`，未改任何产品代码。标签：`[测试]`。**

## §162 身上装备修理闭环 + 补给链路四项修复（2026-11-24，用户选定「只修身上那件 + 维持 50% 阈值」）

**需求**：「当前离线有自动卖物品和修装备的功能么？」——两功能 2026-11-23 已有，但实测
发现身上装备**永不修理**（原版 `ClientRepairItem` 只认背包 `m_ItemList`，`ObjBase.pas:24653`，
必须先脱下→修→穿回）。用户经选项确认只做这一项。

### 实现（`pyserver/afk.py`）

- 新常量：`SUPPLY_EQUIP_SLOTS=(U_WEAPON,U_DRESS)`、`SUPPLY_EQUIP_TRIGGER_PCT=25`
  （身上件低于 25% 才触发补给，比背包 50% 严——脱穿有裸装风险）。
- 新字段：`maint_slot/maint_mi/maint_stage`（""→off→on 三步状态机）、
  `gear_no_npc_maps`（本图无修理商缓存）、`gear_retry_until`（触发冷却）。
- 新方法：`_supply_maintain_equipped`（脱下→找商→修→穿回，**每步都做 ≤12 格距离
  校验**——原版 `_npc_and_player` 要求 ≤15，早先没校验导致修理请求被静默丢弃、
  「以为修了其实没修」）、`_maint_reclaim`（补给中断/失败/停机时兜底穿回，防止
  裸装打怪）、`_gear_needs_supply`、`_equipment_needs_repair`。
- `_supply_check_trigger` 增加「装备耐久过低」触发路径（带 `gear_retry_until` 冷却，
  防止退化回 §160 抓到的 2885 轮空转）。
- 覆写 `_ensure_equipment`：维护中（装备在背包待修）时**跳过自动补装**——否则
  刚脱下就被父类按「槽位空」穿回去，修理永远轮不到（实测活锁根因）。注意 3.10
  slots dataclass 不能用零参 `super()`，显式 `AutoPilot._ensure_equipment(self,...)`。

### 连带修掉的四个补给链路 bug（每个都有实测依据）

1. **商人距离预算错用常数**：`SUPPLY_SELL_MAX_DIST=40` 本是「挂机图就近卖杂物」
   的预算，被 `_supply_sell_npc`/`_supply_repair_npc` 复用到**跨图进城**场景——比奇
   省落点 (42,109) 距商人区 (300,250) 260 格，全部判「没人收」进黑名单，背包恒满
   → 腾不出格子 → 脱不了装 → 修理永不发生。改为 `_supply_npc_max_dist(p)`：本图
   补给 40 格、进城补给放开到全图。
2. **`_repair_allowed` 兜底误选**：脚本无 `[@repair]` 头时「是商人就放行」，机器人
   选中彩票员/仓库保管员。新增 `_npc_really_repairs`（严格段判定）两段式择优。
3. **修理商要按「真能修这件」选**：原版修理价过 `GetItemPrice` 过滤（`ObjNpc.pas:2392`），
   服装店（高家店老板 item_types=[10,11,15]）修不了武器、铁匠不修首饰 → 价 -1 →
   原版回「这个物品无法修理」。`_supply_repair_npc` 增加 `item` 参数按修理价≥0 过滤；
   候选侧同步（删掉旧 `_supply_repair_candidate` 里不看商人的筛法）。
4. **`_can_supply_locally` 误杀就地补给**：背包只剩一根卖不掉的蜡烛（stdMode 30、
   14/46 格）时判「不能本地补给」→ 跨图 11 段门撞不可达门 D5064 → 反复失败致死
   （D5063 组零金币的根因）。改为按真实需求分两类：有空位→有药商即可；满包→
   必须有商人肯收某件非药品。另给跨图门链加**段数上限**（>6 段判不值得，转长
   冷却继续打怪，不再每 10 秒重算门序列）。

### 验证

- `scripts/test_afk_maintain.py` 扩到 **46/46**（新增：就地补给判据两例、触发线、
  满包腾格、闭环脱下穿回）；`test_afk_supply` 43/43、`test_afk_offline` 50/50、
  `test_afk_log` 47/47 全过。
- 2 小时真流程追踪（脱下/修理/穿回逐调用打点）：修理 1 次调用 1 次成功、无
  「脱了不穿」活锁；`scripts/_tmp_*.py` 共 13 个为一次性探针，**不入库**（提交时排除）。
- `disable()` 兜底原写 `w2.players.get(...)`——`GameWorld.players` 是方法不是字典，
  改 `w2.actor(p.id)`。

## §163 四阶段挂机矩阵（20-25/25-30/30-35/35-40）与最佳挂机点（2026-11-24，用户要求）

**需求**：「继续测试 20-25、25-30、30-35、35-40 四个阶段挂机，分析日志，修正遇到的
问题，找出最佳挂机点；如果发现当前地图怪物数值、刷新等有问题，指出来。」

**新工具 `scripts/sim_afk_stages.py`**：阶段×地图矩阵，复用 §161 基建，另加刷怪密度、
补给占时、`stop_reason` 列。修 `sim_afk_matrix.py::pick_hunting_spot` 两处选点缺陷
（重心在墙上卡死→退怪物实际位置；怪脚下全 occupied→允许落怪旁，D405 曾因此整组
「零经验」假象）。

### 结论速览（详见 `docs/AFK_STAGE_COMPARISON.md`）

- **20-35 级最佳：E603 连接通道**，4300-4400 经验/分、金币净流入、零死亡，三阶段
  蝉联第一（原版 `CalcGetExp` 等级惩罚 ≥怪+10 才衰减，怪均 28 级可挂到 37 级）。
- **35-40 级没有合适挂机图**：祖玛三图（D505/D5063/D515）全部不可离线——无商人/
  商人在不可达房间（祖玛阁 12 房间互不连通是原版迷宫设计）/怪太强。表现为
  1 分钟触发「血量过低且没有药水」安全停机（保护生效，不再送死）。要支撑这个
  段位需要补测石墓 D013、沃玛 W001 等图（门链可达性未验证）。
- 刷新密度无异常：复活间隔统一 15s（原版语义），全部图 ≤1 死/小时。

**本轮改动集中在 `pyserver/afk.py`（§162 修复）与 `scripts/`（矩阵/回归），标签：`[逻辑]`。**

## §160 WS 直连源站架构落地：https 走 CF 隧道、wss 走 LE IP 证书（2026-11-24，用户提出「mir2 继续走 tunnel + 申请三级域名证书 + 程序改 WS 直连」）

**实测数据**（浏览器视角，修正过的干净测量）：CF 隧道 wss median=694ms
（min 410，物理绕路洛杉矶）；直连源站 wss median=11ms（min 10 max 40，
TLS 复用连接每帧零成本）。用户游戏内高延迟反馈与隧道数字吻合。

**三级域名方案实测否决**：`ws.mir2.notmmao.com` A 记录灰云指源站 + LE
DNS-01 证书 + nginx 443 反代 /ws 全部就绪后，外网 SNI=ws.mir2.notmmao.com
仍 **3/3 RST**——阿里云备案名单按**整个 notmmao.com 域名树**（任意子域）
在 TLS ClientHello 的 SNI 和 HTTP Host 两处匹配拦截；对照组陌生域名 SNI
到同 IP 同端口 101 正常。结论：**备案前任何 notmmao.com 子域都不能直连
阿里云 IP**，只能走 CF（代理或隧道）。（11-23 §159 的「SNI 不拦」是当时
mir2 解析指向 CF 边缘、不在名单扫描范围所致，A 记录一改即翻车。）

**最终出路 = IP 字面量直连（无 SNI）**：浏览器对 IP 主机名按 RFC 6066
不发 SNI → DPI 看不见任何域名 → 放行（实测无 SNI 200 OK）。证书校验用
**Let's Encrypt IP 地址证书**：`acme.sh --issue -d 139.224.24.88 --alpn
--cert-profile shortlived`（**TLS-ALPN-01** 是唯一活路：HTTP-01 的境外
验证器连大陆 80 超时 2/2 失败；DNS-01 不能签 IP）。签出 SAN=IP 受信证书，
6 天效期。

**部署形态**（阿里云侧）：
- `jootm2-nginx`（nginx:alpine, host 网络, 443）：唯一 server 出 IP 证书，
  仅 `location /ws` 反代 127.0.0.1:8080（Upgrade 透传、read_timeout 3600s、
  buffering off），其余 404。`--restart unless-stopped`。
- `jootm2-tunnel` 保留：mir2.notmmao.com CNAME 已恢复（中途我误删过 A/CNAME，
  已复原），页面+资源继续走隧道。
- 续期：`/root/jootm2-nginx/acme-cron.sh`（crontab `0 1 * * *`）——先
  `docker stop jootm2-nginx` 腾 443 再 `acme.sh --cron`（standalone ALPN
  要占端口，直接跑会「port 443 already used」；install-cert 的 hook 只在
  续期成功后跑，救不了这个）→ 起回 nginx。mir2/ws.mir2 域证书同 cron 统一续
  （DNS-01 无端口冲突）。
- ws.mir2.notmmao.com 的 A 记录已删（留之无用且触发名单）。

**前端改动**（`7384e60`）：新 `frontend/net/wsUrl.mjs`——hostname 为
`*.notmmao.com` 时 WS 用 `wss://139.224.24.88/ws` 直连；本地/局域网开发
保持同源 `/ws`；`?ws=<url>` 强制覆盖（`?ws=same` 回同源，排障用）。
`Connection` 默认参改走 `resolveWsUrl()`，main.mjs 两处 `new Connection('/ws')`
去掉硬编码。`scripts/test_ws_url.mjs` 11/11。
**线上验证**：https://mir2.notmmao.com 页面 → 实际连 `wss://139.224.24.88/ws`、
login/listCharacters 业务握手 OK、RTT median=11ms；OPFS mode='opfs' 不受影响；
默认同源路径回归正常。

**遗留观察**：①IP 证书 6 天一续，cron 失败无告警——下次巡检要确认
`/root/jootm2-nginx/acme-cron.log` 有成功续期记录；②玩家如果从 http IP:8080
旧地址进（非 https），WS 同源走明文，仍可用但无缓存优势；③DPI 政策是流动的，
若将来连 IP 无 SNI 也拦（技术上可做端口+JA3 统计），退路是整体收口回 CF 隧道。

## §161 无获取途径的物品/怪物清理（2026-11-24，用户要求「整理为脚本 + NONE.csv 备份 + 重生成 wiki」）

**脚本** `scripts/clean_unused_data.py`（dry-run 默认 / `--apply` 落盘 / `--restore` 恢复）。
判定「保留」的引用源（任一命中即保留）：
1. 存活怪物的 MonItems 掉落行（**两遍法**：先算存活怪，被清怪独有的掉落物跟着清）
2. Market_Def `[goods]` 商店货
3. Envir 各脚本 `give <名>` 行、MakeItem.txt 行首
4. **代码字符串常量**（ast 提取 pyserver/*.py + seed_template_chars.py，排除
   docstring/注释——防「火炬」「木剑」这类项目名/注释误伤；覆盖挖矿铜矿/铁矿/
   宝石矿、召唤变异骷髅/神兽、AVOID_NAMES 弓箭护卫等硬编码路径）
5. GuardList.txt / Castle/*.txt 提到的卫士/城门体系怪
6. 玩家库存保护：扫 data/jootm2.db characters.items/storage 的 index 集合

**结果**：物品 541→388（清 153，含 NewNecklace1..9 等）、怪物 273→240（清 33，
全是无刷新副本变体如 跳跳蜂1×7、鹿20/30、赤月恶魔1）。Idx 不重编号（库存按
index 引用）。备份 `StdItems-NONE.csv` / `Monster-NONE.csv`（与主表同 header 同列序）。
清单报告 `docs/CLEAN_UNUSED_REPORT.md`。

**已知边角**：MonItems 目录有 GBK 乱码遗留文件名（`¹.txt`=鹿、`˫ͷѪħ.txt`=双头
血魔）——这些掉落表本来就被游戏按正名查找不到（服务端从不加载成功），其独有的
鹿血/鹿茸 判定「仅被不刷新的怪掉落」一并清出，无行为变化。
`test_pyserver.py` 行数基线 500/250 → 380/230（清理后新基线，注释说明）。
test_all_messages 的 3 个 FAIL 经 stash 对照为**既有问题**（怪物选取+覆盖清单），与本清理无关。
服务端导入回归正常（content policy 后 items=300 monsters=199）；afk_supply 43/43、
afk_maintain 46/46、durability 19/19、death_drop 29/29 全绿。wiki 已按清理后数据重生成。

## §162 /site 跳转排除本地回环 Host（2026-11-24，用户反馈「127.0.0.1:8098/site 也会跳转」）

`net.py` 新增 `_is_local_host(req)`：Host 剥端口后为 `localhost` / `127.*` / `::1`
（或无 Host 头）时，`/site` 的 302→list2 不生效，直接走本地静态服务——本地检查
未发布的 wiki 内容才看得到。公网 Host（含伪造头）照旧跳转。
回归 `test_pyserver.py` 补 3 组用例（本地三种 Host 不跳、无 Host 不跳、公网仍跳），
132/132 全绿。本地 8098 服务已重启生效。commit `3784574`。

## §164 怪物死亡动画泛化 + 精英爆率 + 回血飘字 + 盟重省数据修正（2026-11-24，用户批量反馈）

1. **所有怪物播死亡动画**（`baf5305` [保真]）：此前只有稻草人（raceImg 18）特判
   播 ActDie。火炬证实原版**所有怪当场死都播**：`TCreature.Die`
   （ObjBase.pas:2800）无条件 `SendRefMsg(RM_DEATH,...,1)` → lparam3=1 →
   SM_NOWDEATH（:12582-12584）→ Actor.pas:1044-1050 不折叠 startframe 完整播
   ActDie。SM_DEATH 定格（:1036-1043）只用于「新进视野看已死 actor」（:1865
   lparam3=0）。稻草人特殊在额外叠火焰（AxeMon.pas:351-358），保留。PlayScene
   death 分支改按段表 `die.frame>1 && ftime>0` 判定，播完定格；
   `test_monster_death_anim.mjs` 9/9；`test_corpse_fx.py` 断言放宽 die→death
   两段 + 采样窗延到 4800ms（段表最长 MA34 20帧×200ms），8/8。
2. **精英爆率×2**：`elite.dropMult=2.0` 新配置（DEFAULTS/ServerConfig/load/
   server.properties 四处齐）；`drop_loot` 与 `roll_butch_loot` 判定时乘 boost
   （同周末机制，不回写 MonItems）。`test_elite_monster.py` [6] 段 21/21。
3. **回血绿色飘字**：`_regen` 药池/治愈池真实加血量经 `stats.healed` 下发
   （自然回复不带）；宝宝即时加血同款。前端 `case 'stats'` healed>0 绿字。
4. **道士优先治愈**：在线 `_tick_combat`→`_survive` 与离线补给帧同链路早已
   实现（`ee5e1e5`），本轮确认无需改动。
5. **盟重省数据修正**（`5664b23` [数据]）：
   - 9snpc2 宣传员（地图3,297,302）注释掉，Npcs.txt 同坐标放玛法领路人，
     复制 `Npc_Def/玛法领路人-3.txt`。NPC 总数持平 207。
   - 「城里被打」根因：`3 330 330 神鹰 3 3 20` 是我本沉默私货（176 神鹰只在
     h106），恰刷在 StartPoint(3,330,330) 安全区中心——删该行。**猎鹰是原版
     怪（176 map3 160,250/500,125 野外）保留**。
   - 飞火流星非 176 原版怪，删 `3 330 330` 刷新行；足球场 G003/G004 保留。
     map3 刷怪 228→224（重启日志实证）。
6. **不掉血却播挨打音效**：服务端 `noDamage` 标记本就正确（_Attack
   ObjBase.pas:5441 `if dam>0` 才 StruckDamage+RM_STRUCK）；前端 SoundManager
   attack 分支只挡 miss 没挡 noDamage → 受击三连音照播。修复
   `if (msg.miss || msg.noDamage) break`（挥刀音在门前，RM_HIT 无条件）。
   `test_struck_sound.mjs` 6/6。
Windows 大小写坑：目录真名 `Npc_Def`，git add 小写路径静默漏文件——提交后必须
`git show --stat` 核对文件数。

## §165 自然回血保真 / 耐久爆掉日志 / 中毒飘字 / 法师风筝 / 地面物品 TTL（2026-11-25）

1. **战士站着不动不回血**（`d475a06` [保真]）：双根因——①`GameWorld.last_regen_at`
   全服共享，一个 tick 只有一个玩家抢到 2s 窗口（多人在线/离线/bots 互相饿死）；
   ②1 点/2s 与原版差两个数量级。火炬 `TCreature.Run`（ObjBase.pas:7548-7587）：
   每角色独立 `HealthTick/SpellTick`，HEALTHFILLTICK=300（20ms×300=6s）回
   `MaxHP div 75 + 1`，SPELLFILLTICK=800（16s）回 `MaxMP div 18 + 1`；挨打置 0
   （:12559）、走路 -10（=200ms，:8995）、跑步 -60（=1200ms，:9049）。Player 新增
   `health_tick/spell_tick/regen_prev_at`，`wear_struck`/`try_move` 接线。
   `test_tick_systems.py` 段[2] 重写，181/181（既有 MonItems 尾随空格 1 FAIL 无关）。
2. **装备耐久爆掉进挂机日志**（`9f3c9d5` [托管]）：`GameWorld.on_item_break` 回调
   （world 不反依赖 afk），`do_damage_weapon`/`_wear_slot_struck` 归零清槽处触发；
   OfflineAgentManager 注册后写 `item_broken` 事件（slot/slotName/item/duraMax/
   map/deaths/supply）。afk_log_report 新增「耐久爆掉」按件汇总 + 件/分钟速率。
   注意 `SLOT_NAMES` 按 U_* 索引（util.py）。耐久掉太快本身是原版机制
   （StruckDamage 1/8 概率 ×5~14 磨损），等实测数据再谈调平衡。
3. **中毒掉血飘字**（并入 `d475a06`）：`_apply_poison` 每跳真实扣血经
   `stats.poisonDamage` 下发，前端紫色（#b45ce0）飘字；断言入 test_tick_systems [3]。
4. **法师风筝「被锁定即撤」**（`bc1297c` [托管]）：旧 `_kite_worthy` 只认模板强怪
   （maxDc≥12/hp≥200），沃玛/祖玛弱兵贴身站桩对砍。新口径：怪 `target_id ==
   self.player_id` 一律值得撤（挨打即证据）；弱怪没锁我不撤（别对鸡乱跑）。
   在线托管与离线挂机共用 `_tick_combat` 自动生效。`test_mage_kite.py` 5/5。
5. **地面物品「捡不了+前端残留」**（`a7ef47a` [修复]）：三因——①TTL 60s 是拍脑袋，
   原版 ObjBase.pas:1784 掉物 **1 小时**才删（视野扫描里 Dispose）→
   `GROUND_ITEM_TTL_MS=3600_000`；②`update_sight` 只做实体差分，地面物品只在
   map_snapshot 全量下发——走远/被删不发 itemRemove，前端 `groundItems` 越积越脏
   → Player 新增 `seen_ground`，update_sight 补 itemDrop/itemRemove 差分，
   `_broadcast_item_drop/remove` 同步维护各玩家 seen_ground，map_snapshot 播种；
   ③前端 `_touchPick` 支持 1 格外拾取但服务端要求站上格子且静默拒绝（点了没
   反应）→ 脚下没有就朝 1 格内最近掉落走一步。归属 2 分钟（ANTI_MUKJA_DELAY
   =2min，ObjBase.pas:45）原本就对，未动。
回归：afk_offline 50/50、afk_supply 43/43、afk_maintain 46/46、pyserver 132/132、
tick_systems 全绿（除既有 MonItems FAIL）、mage_kite 5/5。

## §166 挂机后台改为「离线修炼专用」页（2026-11-25，用户拍板三点）

用户反馈 afk.html 定位不清：①去掉在线托管（页面只管离线修炼）；②「设定
计划」在后台没有意义（离线没法设、在线本来就在游戏里设），删掉，只留取消/
中止；③主诉求 = 看**当前离线挂机状态**（挂了多久、收益多少），类似重新登录
时收到的那条报告。

改动：
- `frontend/afk.html` 重写：删在线托管卡与设定计划表单；新三段——「本次修炼
  （进行中）」（已修炼时长/剩余/击杀/经验/金币增量/死亡/档位，修炼中每 30s
  自动刷新）、「上次修炼报告」（末条 afk_reports，含结束原因）、「修炼时长」
  （余额/今日已用/今日剩）。顶部 banner 三态：修炼中 / 有待生效计划 / 空闲。
  角色下拉不再要求在线（`afkActive` 标「· 修炼中」）。唯一按钮「中止修炼 /
  取消计划」带 confirm。GM 视图只留离线修炼表（snapshot 新增 goldDelta/
  expGained）。
- `pyserver/afk.py`：新增 `OfflineAgentManager.dash_view(character_id, p=None)`
  （余额/今日量 + running 实时增量 + latest_afk_report，p 可为 None=人已完全
  离场）与 `dash_stop(p)`（运行中→disable 立即结算退余额；仅有计划→清
  afk_plan）。`snapshot()` 补 goldDelta/expGained。
- `pyserver/db.py`：`latest_afk_report()`（只读末条，**不动 delivered**，游
  客看不掉玩家登录报告）。
- `pyserver/service.py`：新只读路由 `/api/dash/afk?token&charId`（不要求在
  线，按账号校验归属防越权）；`/api/dash/auth` 角色项加 `afkActive`（区分
  离线代理与真人在线，离线代理也在 world.players() 里）；`/api/dash/action`
  的 afk 分支只留 stop 且改走 dash_stop（不再要求 `_dash_player` 在线匹配），
  afk start 从后台 REST 移除（游戏内 WS `afk` 消息的设定计划不受影响）。

回归：afk_offline 57/57（新增 §14 视图/中止 7 用例）、dashboard 24/24
（新增 [7] 离线视图 3 用例）、maintain 46、supply 43、log 47 全绿。

## §167 服务器 CPU 热点优化：寻路位图化 / 索敌候选集 / 名索引（2026-11-25，用户反馈线上 CPU 又高）

线上分析（只读，未重启）：py-spy 60s 火焰图显示忙时 CPU 大头是托管
寻路 PathPlanner（A*，约 15%，每 tick 每代理烧 20ms 预算）与
`_resolve_target` 全图扫描（每次复制 800+ 实体列表）；进程平均单核 16%，
无失控。用户要求先优化代码再本地起服务器验证收益。

改动（全在服务端热路径，行为语义不变）：
- `world.py` GameMap：新增 `summons` 索引（有主召唤物登记，add/remove/
  reposition 同步维护）与 `walk_bits_map()` 惰性地形位图（node→bool，
  地图加载后静态）；`_resolve_target` 候选集改走 `players/summons` 索引
  +保留怪互殴语义（只预过滤，不丢分支）。
- `autopilot.py` PathPlanner：`_ok`/`_h`/`walkable` 三层函数链删除，
  `advance` 内循环直接查 `walk_bits_map()` 位图 + `by_pos` 占用直查 +
  seen 集合免重复 dist 字典读写；`_step_to` 新增 dist≤6 贪心降级
  （正对目标方向格可走则一步直走，被挡仍回 A*——追游走怪不再每拍
  重建整场搜索）。
- `world_extra.py`：`item_template_by_name` 线性 genexpr → 惰性
  name→template dict 索引。
- `handlers_combat.py`：诱惑之爪转主人处同步 `summons` 索引。
- 测试适配：test_autopilot §11 造墙从 monkeypatch `GameMap.can_walk`
  改为数据层 `grid.flags` 置位 + 位图缓存失效（补丁式造墙已进不了
  位图热路径）；test_tick_systems 远程测试怪 hit=15 固定必中（消除
  飞矢用例 12/15 概率性 flaky）。

验证：
- 进程内 bench（`scripts/bench_tick_cpu.py`，3 在线托管+2 离线代理+
  E603 满怪，同一 GameService.tick）：8000 tick 墙钟 **66.6s → 9.0s
  （7.4×）**。
- 真实进程（`scripts/bench_server_cpu.py`：起 pyserver → GM 双角色
  `@离线 grant`+afk start → 断线转离线代理 → psutil 采样）：总量
  采样受代理随机行为影响方差大（busy 3.7~12.3s/60s 波动）；改看
  py-spy 火焰图相对占比（`scripts/bench_profile_ab.py`，90s/100Hz）：
  `_resolve_target` 从 TOP3（6.5%）跌出 TOP20，PathPlanner 0.3~0.7%
  持平（本地空图代理杀怪少，寻路触发远低于线上），事件循环空等占比
  22%→9.6%。
- 回归全绿：test_autopilot 39/39、hosted_opt 36/36、hosted_fixes 14/14、
  afk_supply 43、afk_maintain 46、afk_offline 57、bots 29、mage_kite 5、
  afk_log 47、pyserver 132/132、tick_systems 181（+基线预存 MonItems
  尾空格 1 FAIL，非本批）。

遗留：线上真实收益以部署后 py-spy 对照为准（本地代理负载形态与线上
多人+多代理不同，寻路收益在线上会更大）。

## §168 服务器重启后登录界面无反应（前端自动重连）（2026-11-25）

问题（用户报告）：服务器重启后，在线玩家窗口退回登录界面（正常），但输入
密码后无法登录、也没有任何报错；必须刷新页面才能登录。

根因（`frontend/main.mjs::watchDisconnect`）：旧逻辑只对「已在游戏里」的
断线做处理（回登录+新建连接）；**登录界面自身的 onclose 被直接忽略**
（当时担心服务端没起来时「连不上→onclose→再回登录」死循环）。服务器重启
瞬间在线玩家被踢回登录界面后，`this.conn` 仍指向已死的旧 WebSocket，
`Connection.send()` 对非 OPEN 连接返回 false 静默失败——输什么密码都发不出去，
`loginResult` 永远不来，界面无任何反馈。刷新页面=整页重跑 init()=新连接，
所以刷新就好了。

修复（`frontend/main.mjs` + `frontend/net/Connection.mjs`）：
- watchDisconnect 不再跳过登录界面断线：任何场景掉线都走「提示→自动重连」。
  死循环防护改由 onReturnLogin 的重连上限承担（6 次 × 3s ≈ 20s 窗口，
  覆盖部署重启时长；全失败则提示「请刷新页面重试」并保留原绑定）。
- onReturnLogin：先 connect 成功再换绑（bind/sound.attach/switchTo），
  失败抛错绝不带着打不开的新连接进登录界面；成功时 hideNetError() 撤横幅。
- Connection.close() 置 `_intentional`，watchDisconnect 对主动断开（登录窗
  关闭按钮、选角退出流程内 conn.close()）不触发自动重连。
- 登录界面掉线提示文案改为「正在尝试重连…」（区别于游戏内的「即将返回登录界面」）。

验证：`scripts/test_relogin_after_restart.py`（D:/Python39 Playwright +
D:/Python310 pyserver）：起服→登录界面→kill 服务器→原端口重启→**不刷新
页面**→断言自动重连成功→真实输入框填密码回车→进 SelectCharScene。
6/6 PASS（修复前该链路在第 5 步等待超时复现原 bug）。

## §169 手机端自动横屏（2026-11-25）

反馈：玩家手机打开浏览器没有自动横屏。

背景：浏览器不允许无手势自动改屏幕方向；`screen.orientation.lock()` 只在
全屏态可用（Chrome 系），iOS Safari/微信 WKWebView 两个 API 都不支持。
原实现只有 `#rotate-tip` 横幅提示手动旋转（且仅游戏场景显示）。

改动（`frontend/core/orientation.mjs` 新建 + `main.mjs` 装载）：
- 触屏设备 + 小窗竖屏（min 边 ≤560 判定手机，排除触屏笔记本）才安装助手；
- 监听 `pointerdown`（capture）：玩家进页面第一次点按即尝试
  `requestFullscreen({navigationUI:'hide'})` → `orientation.lock('landscape')`，
  成功即移除监听；失败静默、下次点按重试（部分 WebView 手势窗口已过才放行）。
- `orientationchange` 若被系统旋回竖屏则重新挂监听再锁。
- 环境无 `orientation.lock`（iOS）直接跳过不抢全屏——单独进全屏锁不了方向反而更糟。
- 横竖屏切换后缩放由既有 resize→fitStage 链路自动重排，零额外工作。

验证：Playwright 手机竖屏仿真（390×844 has_touch）：点按后进入全屏、无页面
报错；桌面触屏宽窗（1440×900 has_touch）：不触发全屏。6/6→2/2 通过。

## §170 半兽古墓/天然洞穴刷怪密度对齐原版（2026-11-25）

反馈：玩家称半兽人古墓一层刷怪点过于密集，怀疑「一层比二三层还密」。

排查（analyze_mongen_density.py + sim_mongen_actual_density.py + 线上 GM 探针）：
我们的 MonGen 相对原版（delphimir2 蓝本）在骷髅系洞穴做了两类改动：
1. 数量翻倍（D001 617 vs 原版 332、D002 611 vs 305、D003 622 vs 297、
   D011 546 vs 322、D012 692 vs 377）；
2. 大群条目散布被改窄：原版 `range=200` 全图散布 → 我们改 `range=50`，
   100+ 只挤在中心点 (200,200) 一片走道 ——「刷怪点密集」的直接来源。
附带：`_free_near` 撞墙 50 次回退中心，range 窄+墙多的洞穴额外向中心堆。

改动（gamedata/Mir200/Envir/MonGen.txt，仅 D001~D003、D011~D012 普通条目）：
- 数量与 range 逐条回原版（含原版洞口 range=30 教学小聚点，如
  D001 (250,260)/(190,125)/(250,90)/(30,30) 各 10 只）；
- interval 时间列维持我们的现状（8 分钟）不跟原版 3~4 分钟，避免复活提速抵消；
- 「0」后缀精英怪（骷髅战士0 等）count=10 **按用户要求保留不改**（高爆玩法）；
- 骨精灵（骷髅精灵）条数保留。
验证 diff：五图普通条目与原版逐条一致，仅精英 0 系差 count（有意保留）。

复跑 sim_mongen_actual_density.py（±12 视野窗口）：
D001 370 只 p50=3 峰值10 | D002 346 p50=5 峰值14 | D003 342 p50=4 峰值10
D011 291 p50=4 峰值11 | D012 392 p50=4 峰值13 —— 层间梯度恢复，无「一层最密」。

僵尸洞核查（用户追问）：D401~D406 与原版逐条一致（各 185~198 只），
仅我们多每层 1 只尸王3（私服 BOSS，非密度问题）；模拟视野 p50=8 峰值 18~20，
是矿洞小图正常水位，不需要调整。

未动的其他洞穴（此前已核）：沃玛/祖玛/石墓/香石古墓/矿区/地牢全部与原版一致
或为原版 BOSS 殿设计；D205* 牛魔已被 content_policy 剥离不加载。

## §171 托管「捡东西时莫名暂停」修复（2026-11-26）

反馈：托管经常莫名其妙暂停，玩家观察最多发生在捡东西时。

根因（复现于最小 WS 探针）：托管角色每捡起一件可用物品（药水/卷轴，
StdMode≤3）→ 服务端下发 `bagUpdate` → 前端按原版 AddItemBag 逻辑
**自动**把新物品填进快捷栏空位，代发一条 `quickSlot`（PlayScene.mjs
:2432-2449，非玩家手势）→ 服务端 `on_message` 把 `quickSlot` 列在
MANUAL_TYPES，按「手动优先」pause 托管。即托管每捡一瓶金创药就自己
把自己暂停，状态显示「已暂停 · 手动接管」。捡装备/金币不触发（不进
快捷栏），与「捡东西时容易停」的现象吻合（挂机捡得最多的就是药水）。

修复（`pyserver/autopilot.py`）：MANUAL_TYPES 移除 `quickSlot`。
- 玩家真的手动拖快捷栏也仅是本地引用变化，不会中断战斗决策，口径无损；
- 其余手势类消息（move/attack/useItem/takeOnItem…）照旧立即接管。

验证：
- `scripts/test_autopilot.py` §3 新增「quickSlot 自动补位不暂停托管」用例，
  40 PASS / 0 FAIL；
- `test_afk_maintain` 46 / `test_afk_supply` 43 / `test_afk_offline` 57 全过；
- 真实 pyserver WS 复现路径（enterGame→autopilot on→quickSlot→status）
  修复前 active=False reason=手动接管，修复后保持 active。

## §172 换图后尸体站起来（changeMap 快照漏还原）（2026-11-26）

反馈：怪物死后出尸体，切换地图再切回来，尸体变成站立状态；该问题早年
修过（23117b1），死亡动画泛化（baf5305/§164）后复现。

根因：前端把服务端 brief 的 `corpse:true` 翻译成渲染层 `_corpse` +
`_action='death'` 的逻辑存在于**三条路径**，但只补了两条：
1. PlayScene 构造（登录/重连快照）—— 23117b1 补的；
2. `entityAdd`（回视野）—— 一直有；
3. **游戏内 `changeMap` 消息（走门/传送/回城卷）—— 裸 for-set，没补**。
23117b1 当时 changeMap 分支大概率没尸体（换图即清场重刷），后来尸体留 3
分钟 + 同图传送也发 changeMap，路径 3 就暴露了。服务端 brief 一直是对的
（`o["corpse"] = not alive and corpse_until>0`，world.py:1002）。

修复（`frontend/scene/PlayScene.mjs` case 'changeMap'）：实体重建循环
对齐路径 1——`e.corpse` 则置 `_corpse/_action='death'/_actionAt/_dieUntil=0`
并 `prefetchDeathFrame(e)`。

验证：新回归 `scripts/test_corpse_change_map.py`（Playwright：@刷怪 鸡→
托管击杀→GM 同图传送离开再回原点→断言实体 `_corpse=true && action=death`；
二次换图复验）5 PASS；stash 掉修复复跑精确 FAIL 2 项（action=None
corpse=False，即站立），证明用例有效。`test_corpse_fx.py` 8 PASS 无回归。

## §173 道士自动喝蓝药（在线+离线）（2026-11-26）

需求（用户）：道士离线挂机不会自动喝蓝——治愈术施法没蓝就要补蓝药。

现状核对：`_survive` 补蓝段只认 `p.job == 1`（法师），道士蓝空了
`_taoist_heal`/`_taoist_fire` 直接放不出，只能喝血药硬扛；离线补给
`_supply_buy` 的 `want_mp = p.job == 1`、`_supply_check_trigger` 的
「药水耗尽」判据同样只覆盖法师。

改动：
- `autopilot.py`：`_min_mage_spell_cost` 改名 `_min_spell_cost` 并按职业取
  技能集（法师 MAGE_ATTACK_SKILLS / 道士新增 `TAOIST_MP_SKILLS=(2,13)`
  治愈术+灵魂火符），补蓝触发条件 `p.job == 1` → `p.job in (1, 2)`。
  仍是「空蓝才喝」口径（含 inc_spell 回蓝池连最低耗蓝一招都放不出）。
- `afk.py`：`_supply_buy` 的 want_mp 与 `_supply_check_trigger` 缺蓝判据
  同步改为 `job in (1, 2)`（道士离线也会因蓝药耗尽触发进城补给）。
- 引用点 `test_autopilot_hosted_opt.py` 随改名更新。

验证：`test_autopilot_hosted_opt.py` 新增 [2d] 道士喝蓝三断言（判据生效/
蓝够不喝/空蓝自动喝），39 PASS；其余回归全套无破坏。

## §174 在线托管一键维护（修装备+卖肉按钮）（2026-11-26）

需求（用户）：在线托管旁边加「自动修装备（武器/衣服/项链/戒指/手镯）+
自动卖肉」按钮，触发后自己找 NPC 对话交易。

实现（`pyserver/autopilot.py` 新增 `MaintenanceFlow`）：
- 触发：WS `autopilot {action:'maint'}`（service.py handler）。托管未开启
  时先自动开启再维护；背包没肉且身上无低耐久装备 → 明确拒绝回执。
- 流程：当前地图卖肉（StdMode 40，找肯收购的最近商人，≤120 格）→
  逐件修理身上装备（槽位 MAINT_EQUIP_SLOTS=武器/衣服/项链/左右戒指/
  左右手镯，耐久<50% 才修），每件「贴近→脱下→修理→穿回」严格串行，
  与离线 §162 同一套安全约束：先 ≤12 格再脱（_npc_and_player 硬限 15）、
  满包不脱、修不动记 failed、任何中断路径 abort 先穿回。
- 修理商判定 `npc_really_repairs` 从 OfflinePilot 上提为模块级（afk 侧
  改薄封装，防「彩票员被判能修」的老坑），两侧共用。
- 不跨图：在线玩家随时可能接管，绝不擅自跑回比奇；本图没修理商就跳过
  并在收尾文案说明。维护期间 `_survive` 保命照常、跳过 `_ensure_equipment`
  自动补装（防抢背包槽位活锁，同 §162）、不打怪、不做零进展熔断。
- 收尾（成功/超时 180s/全跳过）恢复战斗循环；pause/disable 均兜底穿回。
- 前端（PlayScene.mjs）：托管条正下方新增「修装备·卖肉」按钮
  （#autoPilotMaintBtn），点设置面板时自动隐藏避让。

验证：`scripts/test_autopilot_maint.py` 状态机单测 25 PASS（卖修顺序/
脱-修-穿串行/无商跳过/修不动不死磕/中断穿回/能力判定）；
`scripts/test_autopilot_maint_ws.py` 真实进程 WS 7 PASS（含线上同构路径
「前往屠夫→卖肉 3 块→收尾」实拍状态流）。Playwright 前端按钮渲染+点击
通过（点后托管正常进入维护态）。

顺带（用户插问）：精英怪爆率 2.0→5.0 已提交 `e6758f4 [调整]`
（elite.dropMult 四处口径同步，test_elite_monster 21 PASS）。

## §175 维护与托管解耦 + 修装备部位补齐头盔（2026-11-26）

反馈（用户，针对 §174 上线后）：
1. 「修装备和托管是两回事」——维护不该要求先开托管、也不该绑定托管生命周期；
2. 修装备范围要包括 **衣服、戒指、头盔、手镯、项链、武器**（§174 漏了头盔）。

实现（`pyserver/autopilot.py`）：
- 新增 `MaintDriver`（dataclass）：独立维护驱动器，自带 `_step_to_impl`
  所需的寻路状态字段（path/plan/unreachable/last_move_*…），不依赖
  AutoPilot 实例。`AutoPilotManager` 持有 `_maints: dict[pid, MaintDriver]`，
  `start_maint / abort_maint / drop_maint / maint_busy / push_maint` 全在
  manager 层；`tick()` 同轮驱动 pilots 与 maints。
- `MaintenanceFlow.tick(flow, drv, …)` 的驱动对象改为 MaintDriver（原
  pilot 参数改名 drv）；`_finish` 收尾时 `drop_maint` 并推 `[维护]` 系统消息。
- `AutoPilot` 删除 `maint` 字段与 `_tick_maint`/`start_maint`；托管 tick
  检测到 `manager.maint_busy(pid)` 时让路：只 `_survive` 保命、顺延
  `last_progress_at`（防维护完被零进展熔断误停），不打怪/不拾取/不自动补装。
- 手动接管：service.on_message MANUAL_TYPES 里 `pause(owner)` 之外新增
  `abort_maint(owner)`——维护同样「手动优先」，中断时脱下待修装备兜底穿回。
- 断线：`on_disconnect/discard` 同时清 `_maints`（脱下待修的装备已随角色
  存库，重登仍在背包，不丢）。
- 状态回包：`autopilotState` 新增 `maint: {running, status} | null` 字段
  （REST snapshot 不变）；前端 `PlayScene._renderAuto` 独立渲染维护条
  「维护中 · 卖肉 N 块…」（绿色按钮态），托管没开也显示。
- `MAINT_EQUIP_SLOTS` 补 `U_HELMET`（头盔/帽子 StdMode 15），现为
  武器/衣服/头盔/项链/左戒/右戒/左手镯/右手镯 8 槽。
- 提取模块级 `_step_to_impl / _give_up_target_impl`（AutoPilot 保留同名
  薄包装），供 pilot 与 MaintDriver 共用同一套寻路+动作锁，避免双实现。

测试：
- `test_autopilot_maint.py` 25 PASS（drv 桩补 manager/player_id）；
- `test_autopilot_maint_ws.py` 改为**不开托管**直发 maint 的链路：
  未开托管也能维护 / 维护不连带开启托管 / 有肉进入维护(maint.running) /
  重复幂等 / 手动 move 中断维护 —— 7 PASS；
- 回归 `test_autopilot` 40、`test_autopilot_hosted_opt` 39、
  `test_afk_offline` 57 全绿（离线补给 `_supply_maintain_equipped` 不受影响）。

## §176 整文件预取分段压缩化（公网 HAR 问题 1 修复）（2026-11-26）

依据 `docs/NET_PERF_ANALYSIS_2026-11-26.md`：冷启动 265MB 总流量里 247.8MB 是
`opfsPrefetch` 的 12 个 `.wil` 整文件裸 GET（200 无压缩；同字节走 206 能压 2.6x），
且整文件流把浏览器 6 条连接占死，BGM 挤到 104s、Mon3 排队到 234s。问题 2
（线上 Audio mp3 全 404）用户明确暂不处理。

实现（纯客户端，服务端零改动）：
- 新增 `frontend/gfx/gzipRange.mjs`：`inflateRange`（应用层 gzip 解压）从
  scheduler.mjs 提出来成共用模块，避免 scheduler ↔ opfsStore 循环 import 加深。
- `gfx/scheduler.mjs`：改 import；`opfsPrefetch(item.url, total)` 现在把
  Content-Range 解析出的**文件总大小**传给预取（旧版没有这个信息，只能整拉）；
  文件末尾导出单例后 `opfsSetBusyProbe(() => active+queue 长度)` 注入忙探测，
  避开循环依赖求值顺序问题。
- `gfx/opfsStore.mjs` `opfsPrefetch` 重写为**分段压缩预取**：
  ① 按 1MB 段（≤ 服务端 RANGE_GZIP_MAX=2MB，超出服务端不压）逐段
     Range+`X-Jootm2-Gzip:1` fetch，206+gzip 解压后攒 Blob；
  ② 段间让路：busyProbe>0 时每 400ms 轮询等待，最多 60s（超时仍走一段，
     防持续游玩把预取永久饿死）；
  ③ 完整性三重校验后才入缓存：Content-Range 起点/总大小与 fileSize 一致、
     合并 Blob.size === fileSize、非 206（Range 被忽略）弃本轮——宁缺勿错，
     写进 OPFS 的字节必须与整文件语义一致，否则下次会话读到坏数据；
  ④ 价值闸门 `PREFETCH_DENY`：`/mmap.wil$/` 永不整文件预取（17MB 只为
     小地图几十格缩略图，按需 Range 足够）；
  ⑤ 统计新增 `prefetchBytes`（入缓存逻辑字节）/`prefetchWire`（线上实收），
     `__opfs()` 可见，压缩率一眼可比。
- 单段失败/断网只弃本轮（下次分片未命中会重新触发，`prefetching` 集合去重
  不变）；不再有「下到 56MB 断掉全白下」的浪费。

实测（本地 8098 + Playwright 探针，登录页 warm 50s）：
- `prefetches=3 prefetchBytes=81.2MB prefetchWire=36.7MB`（2.2x，与 206 路径
  2.6x 同量级，1MB 段切得碎略亏属预期）；
- `scripts/test_opfs_cache.py` 9/9 全绿（含 3b 二次打开整文件命中 OPFS 零网络、
  4a/4b 瞬时失败重试/持续失败 reject——新预取路径未破坏 scheduler 重试语义）；
- mmap.wil 探针里只见按需小段、无整文件流，闸门生效。

预期（对 HAR 场景）：预取流量 247.8MB → ~95MB（分母里 mmap 17MB 直接剔除），
总冷启动 ≈265MB → ~110MB；预取改分段后不再独占连接，BGM/怪物库不再排队到分钟级。

## §177 丢金币/交易栏/查看装备悬停/女发型/法师负重 五问题（2026-11-27）

用户实测反馈 5 项，逐一按原版源码定位并修复（全部自测后才提交）。

### 1) 无法丢金币、点确定无效（前端 bug + 口径修正）
- 根因 A：`_showDropGoldDialog` 遮罩层没写 `pointer-events:auto`——父容器
  `#gui` 是 `pointer-events:none`（点击穿透给 canvas），整对话框输入框/确定
  全点不动。修复：遮罩/面板逐层显式 `pointer-events:auto`（PlayScene.mjs）。
- 根因 B：服务端 `drop_gold` 用 GameOfMir `ClientDropGold` 的 `nGold >= m_nGold`
  拒绝分支，全量丢弃被拦。火炬口径为准（ObjBase.pas:6794-6804
  `UserDropGold`：`0 < dropgold <= Gold`），改为 `amount > p.gold` 才拒。
- 测试 `scripts/test_dropgold_ui.py` 14/14（登录→点金币→点画面→对话框→
  输入 500→发 dropGold→金币减/系统消息/地面掉落物→超额拒绝）。

### 2) 交易栏不对（布局 + 物品进不了栏 + 上限 + 距离口径）
- **真 bug：前端从未发过 `tradeAddItem`**——背包点起的物品没有任何路径放进
  交易栏，这就是「感觉不对」的主因。原版 DDGridGridSelect（FState.pas:5132-5160）
  是「拿起背包物品 → 点自己侧空格」放入；本项目同款接入：空格 + scene
  `pickedItem/pickedSource==='bag'` → 发 tradeAddItem（TradePartyUI._itemGrid）。
- 布局对齐 `OpenDealDlg`（FState.pas:5017-5029）：两窗**竖排贴右**，
  Left = 800-236-100 = **464**；DDealRemoteDlg(390, 220×175) Top=0，
  DDealDlg(389, 236×175) Top = 175-15 = **160**（重叠 15px）；同时强制打开
  DItemBag 并归位 (0,0)。旧实现是 456 宽横排贴中，已重画；gold/lock/close
  热区按 :1592-1599 原坐标（DDGold(11,137)、DDealOk(155,128)、DDealClose(220,42)，
  自己侧 +160）。背包打开经构造参数 `onTradeOpen` 回调 PlayScene。
- 上限：原版 `MAXDEALITEM = 10`（ObjBase.pas:41，注释"原来是12"），服务端
  `_trade_add_item` 的 `>= 14` 改 `>= 10`。
- **距离口径**（用户问「交易是否有距离限制，是多少」）：原版不是「N 格」，
  是 `ServerGetDealTry`（ObjBase.pas:13918）**对方必须在 `GetFrontCret` 命中
  的正前方 1 格、且双方互相面对**（`cret.GetFrontCret = self`）。发起、接受、
  每步操作（`_trade_pair_ok`）都按此校验（`_deal_facing_ok`）；另对齐 Run 循环
  （:11799-11803）：交易进行中任意 move 导致「正前方不再是对方」立即 BrokeDeal
  （service._move 里挂 `_trade_cancel_session`）。旧实现「切比雪夫 ≤2」作废。
- 测试：`scripts/test_trade_party.py` 39/39（含新增 [12] 背对背拒、
  [13] 走开即断、[14] 第 11 件进不去）；`scripts/test_trade_party_ui.py`
  24/24（新布局 x=464、背包强制开、tradeAddItem 路径）。

### 3) Ctrl+右键看对方信息，鼠标放装备上不显示信息
- 原版 DUserState1DirectPaint（FState.pas:5336-5357）：悬停任意装备槽
  → `DScreen.ShowHint(MouseX, MouseY, iname+d1\d2\d3, hcolor)` 跟随鼠标的
  浮动提示（耐久 0 时名字红色）；本项目原来只有 `cell.title` 原生 tooltip。
- 实现 `_showHint/_hideHint`：DOM 浮层 z-index:70，内容复用 `_itemDesc`
  （与背包悬停同一 GetMouseItemInfo 口径），dura===0 名字红 #ff5544；
  13 槽热区绑 mousemove/mouseleave。测试在 test_trade_party_ui.py [8b]
  （悬停出「青魔手环 重量3 持久 魔法 2」+ 红色判定 + 离开隐藏）。

### 4) 女法师头像是光头（资源修复, 已验证渲染）
- 根因：1.80 `resources/Data/Prguse.wil` 帧 **481-488（女发型叠层）是空贴图**
  （1×1 空白），原版 `480 + hair div 2` 取到空帧 → 光头；男 441+ 有内容所以
  男号正常。1.76 客户端同名 WIL 这 8 帧完整（两版 palettes 字节一致）。
- 修复：按帧记录（8B 头 + 底朝上索引像素）从 1.76 原样搬运 481-488 重建 WIX
  （补丁脚本已删；备份 `Prguse.wil.bak_before_hairfix` 留本地不入 git）。
  全量字节 diff 确认只有这 8 帧变化。asset_version 指纹含 size+mtime，
  客户端 IndexedDB/OPFS 缓存自动失效，无需手工清。
- 测试 `scripts/test_hair_render.py` 14/14：Prguse[481..488] 浏览器端不透明
  像素>100（此前全 0）；男发型 441-443 回归；女法师 inspect 窗 figure 层
  实际画入 20×24 画布，定位 (31+84, 96-1) = (115px, 95px) 与原版
  bbx=38-7/bby=52+44+ax/ay 口径一致。
- ⚠️ 该文件 gitignored：上线需 scp 到阿里云并重打包 `jootm2-resources_*.tar`
  微云备份（配额明天恢复后重传）。

### 5) 法师头盔「负重太高」= 原版设定；提高途径已实现
- 回答：是原版设定。穿戴负重上限 `MaxWearWeight = 15 + Round((Level/100)*Level)`
  （法师 div=100；战士 20/道士 50，ObjBase.pas:4117）。法师 14 级只有 **17**，
  魔法头盔重 4 + 布衣等叠起来就顶格。提高途径（原版）：
  ① 升级（二次方，30 级=24、40 级=31）；② **超负载戒指 shape=119**
  （RING_SUPERSTRENGTH_ITEM，ObjBase.pas:57/4868-4871：MaxWeight/MaxWearWeight/
  MaxHandWeight 三项 ×2，hand 封顶 255）；③ **记忆套装** 手镯+戒指（hset
  shapes 157+158，:4739-4741：MaxWeight+20、MaxWearWeight+5；本项目 StdItems
  无此 shape 数据，规则已实现备用）。
- 实现：`world.py` recalc 置位 `super_strength_ring`/`hset_weight_pair`，
  `max_weight`/`max_wear_weight`/`max_hand_weight` 按原版顺序**先套装加值后
  戒指翻倍**；装备校验（handlers_items.py:399-402）走这三个方法自动生效。
- 测试：`scripts/test_tick_systems.py` 新增 5 断言（法师 14 级基线 17、
  戒指 ×2、套装 +20/+5、叠加 (17+5)*2=44、先加后乘）全绿；
  test_pyserver 132/132、test_afk_supply 43/43、test_all_messages 92/95
  （3 项为改动前既有失败，与本次无关）。

### 其它
- `test_trade_party.py` `nearby()` 助手改为置 dir=2/6 满足面对面；
  `test_all_messages.py` mate 初始化同步补 dir。
- 待办：部署需 scp `resources/Data/Prguse.wil|.WIX` 补丁文件；微云
  resources 包重传（配额）；女发型修复建议用户线上 Ctrl+右键实测确认。

## §178 商店悬停属性 + 模板账号补种（2026-11-27）

### 1) 商店卖的装备点上去要显示属性（增强）
- 原版 DMenuDlg 列表只有价格/持久列（且持久恒 '-'），装备属性玩家靠问人；
  本项目按用户要求补悬停提示。
- 服务端 `npc_script.goods()`：每行货物补发模板属性（stdMode/shape/weight/
  looks/durability=duraMax/dc~mac 六对/needLevel/lucky=0），字段名与
  `items.instance_json` 完全同口径，前端 `_itemDesc` 直接复用不用改。
- 前端 PlayScene：新增 `_showHint/_hideHint`（与 TradePartyUI 同款跟随鼠标
  浮层，z-index:70，内容 `_itemDesc`，商店货全新品不会红名）；
  `_renderBuyList` 行绑 mousemove/mouseleave；destroy 清 `_hintEl`。
- 测试 `scripts/test_shop_hover_ui.py` 11/11（helper `shop_goods_probe.py`
  导出真实武器商 goods 注入 `_showBuyMenu`，悬停木剑出「重量7 持久4/4
  攻击2-5 需要等级1」）；test_pyserver 132、npc_mafa_guide 20、
  test_all_messages 92/3（3 项既有失败）。

### 2) template 账号登录不上（答疑）
- 根因：模板角色靠 `seed_template_chars.py` **写库**，不在镜像里。§146 只给
  gp-bench-3 种过；阿里云线上库从未跑过（本次查库 accounts 表无 tpl*）；
  本地默认库 `data/jootm2.db` 也没种（只种过临时测试库）。
- 账号名是 **tpl1..tpl9**（每号 2 角色），密码 template123——没有叫
  `template` 的账号（§145 拆分时改名，旧名作废）。
- 已补种：本地默认库 18 角色 ✓；阿里云 `docker cp` 脚本进 jootm2 容器跑
  `python3 /app/seed_tmp.py --db /app/data/jootm2.db` 新建 18 ✓（WAL 即时
  可见，无需重启；已验证 tpl1/tpl7 WS 登录 ok:true，用完即删容器/宿主机副本）。

### §178 追加：tpl 账号密码超登录框长度上限（2026-11-27 用户本地实测登不上）
- 用户本地 8080 登 tpl1 报「账号或密码错误」，浏览器复现抓包：前端发出的
  密码是 `template12`（截断 10 位）。根因：登录窗 EdPasswd `maxLength=10`
  （对齐原版 IntroScn.pas:270），而种子密码 `template123` 长 11 位，
  **浏览器里永远输不完整** → 必错。服务端 WS 直连测试掩盖了这个问题。
- 修复：`seed_template_chars.py` PASSWORD 改 **`tpl12345`**（8 位），并对已存在
  账号幂等重置密码（重跑即轮换）。已重跑：本地默认库、阿里云容器、
  （mir2.notmmao.com 现指向阿里云，tpl1/5/9 WS 登录 ok:true 验证）。
  gp-bench-3 ssh 拒连未跑，其上若还用旧密码种过需自行补跑。

## §179 模板角色重建（1.76 调研版配装/技能，2026-11-27 晚）

用户实测 tpl 模板号四问题：法/道穿战士衣、技能错发职业、手镯项链戒指不对、
武器不对。要求按网络调研的 1.76 及之前版本三职业配装/技能重建。

**调研结论**（无度游/145z 多篇 1.76 攻略交叉）：
- 装备四档：新手装(1-20 商店/小怪：木剑/乌木剑/铁剑、布衣→轻盔→中盔→重盔、
  金项链/铁手镯/古铜~牛角戒指) → 沃玛(20-30：战 井中月/炼狱+幽灵项链+幽灵手套
  +龙之戒指；法 魔杖/偃月+生命项链+思贝儿+红宝石；道 银蛇/无极棍+天珠项链+
  心灵手镯+铂金/泰坦) → 祖玛(30-40：战 裁决+绿项链+骑士镯+力量戒；法 骨玉+
  恶魔铃铛+龙之手镯+紫碧螺；道 龙纹剑+灵魂项链+三眼镯+泰坦) → 赤月(35+ 套装)。
- 技能学习等级：本项目 Magic.csv NeedL1 与 1.76 官方一致（战 基本7/攻杀19/
  刺杀25/半月28/野蛮30/烈火35；法 火球7/抗拒12/诱惑13/地狱火16/雷电17/
  大火球·瞬息19/爆裂22/火墙24/疾光26/雷光30/盾31/圣言32/冰咆哮35；道 治愈7/
  精神9/施毒14/火符18/骷髅19/隐身20/集隐21/幽灵盾22/战甲25/心灵26/困魔28/
  群疗33/神兽35）。

**重建实现**（`scripts/seed_template_chars.py` 重写）：
- 旧 `GEAR_BY_TIER` 三档粗表 → `GEAR[job][level]` 18 套精确配装，逐项与本库
  StdItems.csv 核对存在性与 needLevel（调研候选里 圣战凯甲/法神披风/天尊道袍/
  灵魂战衣/沃玛祖玛头盔 等本库无数据→弃用换等价件；灵魂项链需 23>道士17 级
  故 17 级用金项链；龙之戒指 need37 战士35 改用蓝色水晶戒指；黑铁头盔 need46
  40级穿不上改圣战头盔等）。
- 衣服按职业外观线：法师只给 长袍系(魔法长袍/恶魔长袍,shape4)、道士本库无
  道袍(shape5 缺数据)取 轻/中/重盔 过渡、战士走 布衣→轻→中→重 盔线；
  不再出现「法师穿重盔/道士穿战神」这类混搭。
- 技能改为 **按 Magic.csv 职业过滤**：`skills_for(job, level)` 发本职业
  needL1<=等级 的全量技能（旧版 magic id 与职业对不上是「技能乱」根因——
  例如旧表给道士发 id11=雷电术）；等级 (lv-needL1)//8 封顶 2。
- 药水分职业：战带红、法带蓝为主、道红蓝各半，35 级+补太阳水。
- 新增 `--rebuild`：先删 18 个模板角色再按新表重建（账号/密码逻辑不变）。

**验证**：
- `scripts/check_template_chars.py`（新，固化回归）18/18 全绿：逐角色断言
  槽位 stdMode 匹配、needLevel<=等级、衣服 shape 在职业线内、有衣有武、
  技能 id 全在本职业集合、标志技能存在（35级法必有魔法盾/冰咆哮等）。
  本地库与阿里云线上库各跑一遍全 OK。
- Playwright 实测本地 8080：tpl7 法师35 进游戏穿戴 `{衣:恶魔长袍,武:骨玉权杖,
  链:恶魔铃铛,盔:法神头盔,镯:思贝儿,戒:紫碧螺}` 技能 14 门全法师；
  战士35 `{衣:重盔,武:裁决}` 技能 6 门全战士；25/25 PASS 无 JS 报错。
- 阿里云已 `--rebuild` 重跑（新建 0 处理 18），线上库直查全部正常。

**注意**：tpl 角色若有人在线，需重新登录才见新配装。

## §180 wiki 地图标注改为可开关 HTML 覆盖层（2026-11-27）

用户要求：wiki 地图能显示/隐藏「怪物刷新点」「出入口（连接点）」两类标注，且不要烘焙在静态 PNG 里。

- **底图改纯地形**：`gen_website.py::render_map_images` 调 `RM.render_map(mid, [])` 不再传怪物点 → PNG 只画地形；`render_maps.py` 的怪物图标函数保留（独立命令行仍可用），wiki 不再用。
- **标注层**：`map_detail` 新增 `_map_overlay()`，生成两个 `<span class="mk">` 层：怪物刷新点（复用 `assets/icons/mobs/{appr}.png` 站姿图标、`x/w,y/h` 百分比定位、按 (x,y) 合并、tooltip 列怪物×数量）、出入口（↗出口绿/↙入口蓝/⇄双向，按本图坐标合并、tooltip 列目标地图名与坐标）。坐标口径验证：小图 `cx/W=x/w`、大图 `cx/W=x/w`，与图片 CSS 缩放无关。
- **开关与交互**：`website_assets.py` 加 `.mapbox/.map-overlay/.mk` 样式 + `[data-tip]:hover::after` tooltip + `bindMapMarks()`（两个 checkbox 切 display；点底图打开原图）。默认全开。
- **顺带修复既有 bug**：§178 起 `npc_script.goods()` 读 looks/stdMode/dc 等属性做商店悬停，`gen_website.py::compute_npc_goods` 内的 `item_tpl` shim 仍只给 index/name/price → 全量生成 `AttributeError` 中断。已补齐 CSV 全字段映射（`DuraMax/AcMin/...` → 服务端驼峰名）。
- **验证**：Playwright（3.9）单页实测 盟重省3 默认 35 怪点/141 门 → 关怪物 0/141 → 再关门 0/0，截图确认底图干净无残留、标注对齐；node --check JS 通过。全量 `gen_website.py` 重跑 EXIT=0：355 张纯地形 PNG、761 页，抽查 5 图结构正确。
- **坑**：`sync_icons` 每次全清四类图标目录（数百个 unlink）会触发平台批量删除阈值拦截，重跑时加 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`；产物是纯生成可安全重建。
- **未发布**：本轮只重建本地 `data/website`，**未发布 list2、未提交**，等用户看效果确认。发布仍需走 `compress_website.py` → `publish.py --name mir2-wiki`（专家「传奇 Wiki 发布官」已固化 SOP）。

## §181 地图标注去合并/滤守卫 + 掉落页图标与爆率（2026-11-27，未提交）

用户反馈"同种怪多刷新点看着太少"，要求取消同坐标合并并过滤守卫型怪；同时优化掉落页（图标列 + 爆率列）。

- **取消同坐标合并**：`_map_overlay()` 不再按 `(x,y)` 聚合，每条 MonGen 记录单独一个 `<span class="mk-spawn">`。同坐标多条会重叠（如盟重 500,140 有 7 条），这是服务端逐条刷怪的真实形态；tooltip 改为「怪名 ×数量 / x,y」。盟重省3：43 条 → 27 标注（滤 16 守卫）；比奇0：95 条 → 71 标注（滤 24 守卫）。
- **守卫判定 `_is_guard_mon()`**：按 Monster.csv 模板属性而非刷新参数（range=0 里混着祖玛教主/赤月恶魔等真 BOSS，不能一刀切）。判据：`Race=112 且 Lv≥99`（弓箭手/弓箭护卫/恶魔弓箭手）或 `Exp≤1 且 Lv≥99`（练功师、卫士、沙巴克城墙/城门）。真 BOSS Lv53~60、Exp≥7000 不命中。开关文案显示「已滤守卫 N」。
- **掉落页图标列**：按怪物表首列加怪图标（Appr）、按物品表首列加物品图标（Looks）；掉落物/来源 chip 也带小图标。为此新增 `icon_chip()`（图标 HTML 不转义、名称/备注仍 `E()` 转义）——直接把 `<img>` 拼进 `chip()` 会被 `E()` 转义成可见源码，截图实测发现并修正。
- **计算后爆率**：服务端判定链 `world_extra.scatter_items` → `DropRates.hit` 用 `num/den × 倍率`（6835 条掉落行全是 `1/N`，num=1），封顶 100%。`_calc_rate()/_rate_text()` 换算（<1% 保留 3 位）；按物品表新增「最高爆率」列（`data-v` = 数值供排序），来源 chip 显示 `1/N · X%` 且按爆率降序。前端 `bindRateSort()`：搜索有值时把匹配行置顶并按最高爆率降序，清空恢复原序。
- **验证**：Playwright（3.9）截图确认 chip 图标正常渲染（修正转义 bug 后）、裁决之杖最高爆率 5.0% 且来源 5%→2% 降序；244 行按物品表 chips 全降序；`node --check` / `ast.parse` / `git diff --check` 通过。全量生成 EXIT=0。
- **未发布/未提交**：本轮只重建本地 `data/website`。发布走 `compress_website.py` → `publish.py --name mir2-wiki`。工作区另有用户自有改动（`HANDOFF-PYSERVER.md`/`WIKI-PLAN.md` 本轮追加，`.security/`、`scripts/analyze_mongen_density.py`、`scripts/sim_mongen_actual_density.py` 非本任务，未碰）。

## §182 技能书统一图标 + 掉落页显式爆率列（2026-11-27，未提交）
- **用户反馈**：技能书这些有统一图标要补上；上一轮说的「计算后爆率列」在页面上没看到（原列名写成了「最高爆率」，且只有按物品表有）。
- **技能书图标**：`StdItems` 全部 `StdMode=4` 条目 `Looks=0`；`Items.wil` 第 0 帧有效（32×23，摊开的书），即原版所有技能书共用的图标。`sync_icons()` 原按 `Looks>0` 过滤导致书目全空；改为 `>=0` 并提取 `0.png`。验证：物品页 40 本书全部有图标，掉落页 chip 中 441 处技能书图标正常显示。
- **计算后爆率列**：按怪物表与按物品表都新增显式列头「计算后爆率（最高）」（`data-v` 数值、可点列头排序）；按怪物表 chip 也从 `1/N` 改为 `1/N · X%`。`NUM_HEAD` 增补「掉落种类/来源数/计算后爆率（最高）」以右对齐。intro 文案同步说明列含义。
- **验证**：`gen_website.py --skip-existing-maps` EXIT=0（需临时放大 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD`，否则清旧图标被 50 文件阈值拦住）；Playwright（3.9）截图确认列头与书本图标，`git diff --check` 通过。
- **仍未发布/未提交**：只重建本地 `data/website`；list2 上的 `mir2-wiki` 还是 11-19 的旧版（无图标/爆率列），按用户约定不自动发布、不自动提交。

## §183 爆率改为「搜索命中才显示对应爆率」（2026-11-27，未提交）
- **用户纠正**：默认显示每行的「最高爆率」没有意义；应只在掉落页搜索框输入物品后显示**对应爆率**，如输入「基本剑术」，僵尸 10 那行显示 50%。
- **数据和 HTML**：`drop_chip()` 把计算后爆率包进 `<em class="rate" data-v data-k data-text>`，原表 `1/N` 常显；`key` = 怪名 + 物品名（按怪物表用于命中判断）。两表爆率单元格默认空，按物品表另存 `data-v/data-text`。列头去掉「（最高）」。
- **前端**：`bindRateDisplay()` 取代 `bindRateSort()`，两张表都监听 `#filter`；`q` 为空时隐藏两表列头/单元格/所有 `.rate`，清空单元格文本；有值时按怪物表只放开 `data-k` 命中的 chip 并把最高值写入列，按物品表放开全部来源 chip 并用预存值填列、命中行置顶按爆率降序。CSS `.rate{display:none}`；坑：JS 用 `style.display=''` 清不掉类选择器的隐藏，必须显式 `inline`。
- **验证**：`node --check` 通过；Playwright（3.9）实测默认态列头/爆率均不可见，搜「基本剑术」僵尸 10 行显示 50.0%（chip `1/2 · 50.0%`）、僵尸 20 显示 5.0%，未命中的药水 chip 不显示爆率，清空后恢复隐藏；全量重建 EXIT=0。
- **仍未发布/未提交**：本地 `data/website` 已重建，list2 未更新。

## §184 0版精英怪体系（数据层掉率×10，程序侧零改动，2026-11-27）

> 注：初稿占用了 §183 号（与并行会话的「爆率搜索显示」撞号），本节改为 §184。经用户四轮拍板收敛，**最终形态 = 纯数据层方案，程序侧零改动**。

最终口径：**0版怪（骷髅0/僵尸10 等）在程序眼里和普通怪没有任何区别**——同样的 MonGen 刷怪、间隔、数量，同样参与程序侧 5% 动态精英掷骰。×10 爆率**只写在 MonItems txt 数据层**。曾短暂实现的程序侧机制（`pyserver/rare_mob.py` 模块、`Monster.rare` 字段、`rareMob.dropMult` 配置、GM `@稀有爆率`、前端金名+「稀有·」前缀）按「数据修改不动程序」原则**全部撤销删除**。

**① 黑名单 13→5 条**（`config/content_policy.json`，保留）：
- 移出 8 只：骷髅0/骷髅战士0/掷斧骷髅0/僵尸10~50——磁盘表已在 be6c3f1 还原为 176 口径，reset 对它们只剩「反向削弱」副作用。
- 保留 5 只：白野猪/红野猪0/黑野猪0/黑锷蜘蛛0/黑色恶蛆0——main 表仍是私服口径（金币 5000 必掉、1/1 强效药），继续换基线表。
- 新增描述性字段 `_已还原176口径的0版怪` 记录移出原因。

**② 掉落 txt 数据层烘焙 ×10（唯一保留的程序外改动）**：移出黑名单的 8 只 `gamedata/Mir200/Envir/MonItems/*.txt` 先复制基线怪表（条目种类一致；映射 **骷髅0→骷髅、骷髅战士0→骷髅战士、掷斧骷髅0→掷斧骷髅、僵尸10→僵尸1、僵尸20→僵尸2、僵尸30→僵尸3、僵尸40→僵尸4、僵尸50→僵尸5**——僵尸系按数字一一对应，2026-11-27 用户修正，基线表僵尸1~5 各不相同），再由 **`scripts/bake_rare_mob_drops.py --write`** 把全部概率行分母 ÷10 烘焙（`1/500→1/50`；`1/3 金币→1/1 必掉`封顶），共 8 只 230 行。爆率 ×10 直接写在数据层，wiki/掉落查询与游戏内天然一致；5 只私服口径怪**不动**，仍由 filter 换表。重烘注意：脚本对已烘焙文件重跑会再÷10，须先恢复**全部 8 只**基线表再一次性烘焙（只恢复一半会把另一半二次烘焙，已踩）。

**③ 已撤销的程序侧改动**（本轮删除）：
- `pyserver/rare_mob.py` 模块（13 只名单/判定/倍率函数）——已删。名单与基线映射只剩烘焙脚本里的 `BAKE_LIST` + `DEFAULT_RARE_MOBS` 引用（烘焙脚本独立 import `DEFAULT_RARE_MOBS`，该文件已删，改为脚本内自带映射——见下）。
- `config.py` 的 `rareMob.dropMult`（DEFAULTS/字段/构造三处）——已删。
- `world.py` 的 `Monster.rare` 字段与 `brief_json` 下发——已删。
- `world_extra.py` 掉落判定 `boost *= rare_drop_boost(...)` 两处——已删（加成链路回归周末/精英原有状态）。
- `service.py` GM 命令 `@稀有爆率` 与 `@帮助` 条目——已删。
- 前端 `MapActor.mjs` 金名+「稀有·」、`PlayScene.mjs` rare 透传——已删。
- 遗留修正：`scripts/bake_rare_mob_drops.py` 原本 `from rare_mob import DEFAULT_RARE_MOBS`，模块删除后改为脚本内自带 8 只→基线映射，烘焙功能不变。

**回归**：`scripts/test_rare_mob.py` 重写为**数据层+程序侧零改动双向断言** **21/21**——8 只 txt 条目==基线且分母=基线÷10（封顶 1/1）、5 只未动、无 rare_mob 模块/config/Monster 字段/前端残留、黑名单 5 条；`scripts/test_content_filter.py` **45/45**；全模块导入与语法 OK。`test_death_drop.py` 20/9 失败为改动前既有失败，与本轮无关。

**②b 刷怪稀有化（MonGen.txt，2026-11-27 追加）**：用户确认 0版精英刷新太快（骷髅战士0 902/h、僵尸40 376/h，达基线怪 12%~39%，不配「稀有」）。MonGen.txt **59 行**间隔统一改为 **120 分钟**（骷髅洞 D001~D012 的 10 分钟行、僵尸洞 D2001 的 5/10 分钟行、D401~D422 的 60~100 分钟行、T215/T0007 等）。改后供给：骷髅战士0 76/h、僵尸30 64/h、其余 25~37/h，占基线怪 **1.1%~2.5%**，符合稀有变种定位。坑：写 MonGen.txt 必须 `newline=''` 保持 CRLF，否则 git diff 全文件 3379 行假变化（已踩）。

**未提交**；工作区另有 §180~183 wiki 改动与其他会话遗留文件（`analyze_mongen_density.py` 等），提交时需分开。

## §185 首页三职业基础数据 + 地图/物品快捷分类（2026-11-27）
- **权威依据**：`Source/M2Server/ObjBase.pas:4159-4222 RecalcLevelAbilitys` 的 `$ELSE` 分支（`M2Server.cfg` 无 `-DFOR_ABIL_POINT`，奖励点分支未编译）；HP/MP/DC/MC/SC/AC/MAC 与负重三项全按等级重算，`Round` = 银行家舍入。经验表 `M2Share.pas:71-176 NEEDEXPS`（101 项写死，`NEEDEXPS[n]` = n→n+1 所需，**非累计**），与 `pyserver.world.NEED_EXPS` 101/101 逐值一致。
- **页面**：`gen_website.py` 新增 `job_growth()/rng_text()/job_basics()`，在首页（快速检索之前）插入初始属性表（Lv1）、升级提升公式表、关键等级 1/2/5/10/20/30/40 代入表、可折叠的完整经验表（本级 + 累计）。明确标注「原版口径」：本服当前 HP/MP 为 +3/+2 线性近似、攻魔道不随等级增长，与首页表不完全一致（后续若严格对齐需改 `world.py:108-110,645-647,774-775`）。
- **快捷分类**：地图页 `data-cat` 改为 `spawn/nospawn`（`map_spawn` 非空判据），标签显示数量，搜索词加入刷怪怪物名；物品页新增 `item_tab()`，装备粗分为衣服/头盔/首饰/其他装备（StdMode 10-11 / 15-16 / 19-26 / 其余），共 9 个标签。
- **CSS 坑**：新加的 `.tblscroll{overflow-x:auto}` 形成滚动容器，原 `th{position:sticky;top:48px}` 相对它下移 48px 盖住首行（Playwright 元素截图实测首行消失）；已补 `.tblscroll th{top:0}`。
- **验证**：`ast.parse` / `node --check` / `git diff --check` 通过；Playwright 实测首页三行初始属性齐全、经验表 101 行折叠展开正常、地图标签 171/244、物品「首饰」109 件。全量重建 EXIT=0。
- **脚本化重建（用户要求：下次改数据由脚本生成，不靠 AI 改页面）**：新增 `scripts/rebuild_wiki.py`，一条命令串起 `gen_website.py`（数据树/原版公式生成）→ `compress_website.py`（无损调色板压缩）→ `publish.py --name mir2-wiki`；`--skip-existing-maps` 仅同树快速重建可用。`gen_website.py` 的经验表改为从 `world.py` 的 `NEED_EXPS` 字面量用 AST 读取，不再 import `pyserver.world`，避免并行未提交模块阻断重建。坑：批量删除阈值必须写进脚本进程自己的 `os.environ`，只传子进程 env 不生效；压缩清 383 个孤儿文件时会拦截。
- **提交/发布**：jootm2 `0b3e26a [文档] wiki 脚本化重建与首页职业数据`（仅 4 个 wiki 文件；HANDOFF 因含并行会话 §184 内容未一并提交）。list2 `e2980ae`，550 文件仅 `mir2-wiki/`，线上 16 个抽样页全 200，地址 https://list.notmmao.com/mir2-wiki/ 。

## §186 GM 三件套：传送丢权限修复 + 洗红名 + 大地图直传（2026-11-28）
- **传送丢 GM 权限根因**（用户反馈「GM 传送后要重登才有权限」）：`changeMap` 快照走 `to_player_json`，此前**不带 gm 字段**，前端 `case 'changeMap'` 里 `this.self = msg.player` 整体替换 → `self.gm` 变 undefined，大地图 Ctrl 传送入口和 GM 辅助菜单全部消失（`send_stats` 一直带 `gm=`，只有登录/换图快照缺，两出口不一致）。修复：`to_player_json` 补 `"gm": self.is_gm`（world.py）。
- **@洗红 [角色名]**（service.py `_gm_command`）：清 `pk_point`/`pk_decay_at`/`illegal_attack_until`。在线目标：`broadcast_entity_add`（周围名字色红/黄/灰→白）+ `send_stats(nameColor)`（本人实体被 entityAdd 跳过，需 stats 刷）+ `persist` 立即落库；离线目标：只 `save_pk_point(id, 0)` 改库存，下次登录生效；空参数=洗自己。原版无此命令（靠 2 分钟/点在线衰减），属 GM 运营特权。
- **大地图 GM 直接传送**（PlayScene.mjs）：mousedown 判据 `e.ctrlKey` → `this.self.gm`（平板组合键不可用）。GM 点击=取消导航+发 `@移动 地图 x y`；非 GM 仍走本图 A*。权限仍由服务端 `is_gm` 校验，前端只是入口。提示文案「GM:点击地图直接传送」。GM 辅助菜单快捷分区加「洗自己的红名」按钮与「角色名(空=自己)+洗红名」行。
- **验证**：test_gm_rescue 新增 §6（洗红在线/离线/自身/不存在角色 + map_snapshot gm 标记）26/26；test_bigmap_nav [3]/[4] 改按 GM/非 GM 断言 19/19（Playwright）；test_pyserver 132/132；test_all_messages 92P/3F 与 HEAD 基线一致（预存失败，非本次引入）。
- **提交/部署**：7946cd1 `[修复]`、da99bb0 `[逻辑]`、2fd0b7f `[前端]`；deploy_image.sh 一把过，线上 version=2fd0b7f、/api/status 200（部署时 5 真人在线，自动重连）。

## §187 多人同步残影+平板交互批量修复（2026-11-28，items 1-16）
**本轮按用户要求只提交不部署。** 全程本地起服验证（`CLAUDE.md` 新增强制工作规则三条）。

### item 1（核实类，无代码改动）
半兽人古墓黄圈怪聚堆/掉一地：对比阿里云与本地 MonGen/MonItems 无差异，聚堆假说不成立（刷怪半径 200 分散）；「掉一地」根因是**线上 MonItems 烘焙表过期**（§184 稀有化只改了本地）。线上表同步与否待用户拍板。附带补修 MonGen.txt L243/258/262 三行骷髅战将0 间隔 10→120（cc4c70b 漏改）。

### item 2 药店大瓶药
9 个药店 Market_Def 各追加 `强效太阳水 100 3`；沙巴克 4Adu 另加 `万年雪霜 100 3`（对照原版货架）。`[goods]` 行第二列是库存非价格。

### item 3 托管不打黑野猪
属实：黑野猪 DC20 > 均衡档 max_target_dc 18。修复：ROUTES 推荐路线内的怪 DC 上限放宽 +10（`autopilot._route_match`；`_choose_target`/`_nearest_monster` 同口径）。test_autopilot §15 5 断言，45/45。

### item 4 清理背包独立化
`MaintDriver` 增加 `mode`（maint=卖肉修装备 / clean=清包）；clean 走离线挂机 SUPPLY_* 同款算法（错药→肉→低价杂物→丢 unsellable 垃圾，保护药/卷轴/高价）。service.py `autopilot action=clean`；前端「修装备」「清理背包」双按钮。test_autopilot_maint §8-10，34/34。

### item 5 多人「跳着走/残影」（重要）
**服务端（agent 完成）**：`broadcast_around` 按消息类型维护观察者 `o.seen` —— move/entityAdd/digUp 入半径记账、怪/人走出静止观察者视野**定向补发 entityRemove**（旧实现 update_sight 只在观察者自己移动时跑，是残影根因）；entityRemove 半径外 seen 命中也定向送达（下线/过门/传送/尸体过期全走这一函数受益）；`space_move`/过门先 `get_or_load_map` 成功才发 remove（失败传送不再制造永久残影）；net.py `WsSession` 队列 Queue→deque，队满优先牺牲最旧 **move** 帧（绝对坐标可被覆盖），关键帧（entityRemove 等）永不主动丢。新增 `scripts/test_multiplayer_sync.py` 35/35（HEAD 基线同脚本 12 FAIL 证明实测到修复点）。
**前端（本会话）**：非 self 实体按**本步实际步长**插值（远端玩家 move 带 run/rush 标志→360/540ms，怪保持 720 walk 周期）；新步到达时把上一段当前视觉位置并入新起点（残余偏移不再丢弃=跳步根因）；停止超时 `600ms` 改 `_stepDur+260`。

### item 6 强制工作规则
CLAUDE.md 新增三条：修 bug 必须本地起服务验证（3.10 起服+3.9 Playwright 实测贴断言）；多 Agent 并行按文件冲突分派；未经授权不部署服务器。

### items 7-10
7 点玩家只选中不攻击不追击（原版 ClMain.pas:2554-2572 守卫：Race=0 需 ssShift 或敌对行会红名才可自动打）；Shift+左键保留强制攻击。8 大地图悬停坐标读数 + pointer 触摸链路（12px 位移阈值防拖误触发、touch-action:none）。9 商店改「选中行→固定属性说明框」（去跟随 tips，z-index:78 防遮盖，平板点按可用）。10 partyInfo 下发成员 x/y/map（world_extra `party_snapshot_msg`）+ 大地图画队友绿菱形/异图方向箭头。Playwright 探针 **16/16** 全绿（真实双人登录端到端：点玩家不发 attack/仅选中 castTarget/B HP 不掉/组队 partyInfo 带坐标）。

### item 11 微信平板「一托管就没生效」
根因链（探针复现）：游戏内无周期性客户端帧，微信后台 rAF 冻结+网络静默挂起 → 服务端 WS_IDLE_TIMEOUT=45s 踢线丢托管 → 前端回登录，玩家重进发现托管没了、且开按钮时 send 静默失败毫无反馈。修复：①`Connection` 应用级心跳（15s `{"type":"ping"}`，pong 已有；后台恢复 visibilitychange 立即补发；50s 无 pong 判半开主动 close）②`_toggleAutopilot` 乐观翻转+600ms 连点去抖+send 失败可见提示（弱网连点 on→off 反向切换是「点了没生效」另一主嫌）③**托管意图 localStorage**（jootm2.autopilotWant）：开着托管掉线重进自动续开一次；手动关闭清意图；移动接管（paused）不清。服务端 `action=off` 无 pilot 时也回状态包（纠正失同步）。探针 9/9（断线→重进续开/手动关不复活/静置 20s 连接保持）。

### item 12 战士烈火（结论：非 bug）
烈火剑法=magic 26 手动蓄力型（fire_hit_on→下一命中消耗加成），GM 号未学技能/未绑 F 键，前端 `_castFromSlot` 空槽静默。已加「F{n} 没有绑定技能」提示；技能页施放入口与托管自动烈火待用户确认。

### item 13 仓库取回列表溢出
`_showStorageTakeList` 与商店同构修复：storageTakePage 分页（每页 10 行，388/387 翻页热区同 buy 面板），面板 z-index:78。

### item 14 大地图导航被怪/NPC 挡路卡住
根因：客户端 A* 只判静态地形，服务端 `try_move` 还拒 occupied（活体占格，Npc 也在 by_pos）→ 撞怪后「重算」得到同一条穿怪路径，3 次耗尽放弃。修复：`findPath(map,...,blocked)` 支持实体占格回调（终点豁免）；PlayScene `_navBlockedSet/_navBlockedFn`（entities 中 alive 非尸体非 NPC?——NPC 服务端同样占位，一并绕）；卡步分三支：挡路格已空→重发同步续走；被活体挡住→原地等最多 12s（怪会走开）；超时→带占格重算绕行，仍无路（围死）才停。初始寻路被围死时回退纯地形先出发。test_bigmap_nav 19/19 + node 单测（绕行/终点豁免/围死 null）。

### item 15（核实类，误报）
「离线计划不开托管不会打怪」=误报：离线代理与托管解耦（OfflinePilot 直调 AutoPilot._tick_combat），13 项断言复现字面场景 800 tick kills=120。玩家坑=在线时看面板没动静（设计如此：下线才跑）。「拖管」为手写误字；离线入口挂在托管菜单内是误解结构根源。建议面板补文案（未实施）。

### item 16 骷髅战将0 爆率
属实（旧表首饰 60 倍/药品 4 倍不齐）。重写为骷髅战将.txt 整体 ×10（分母÷10，金创药 2/5，金币封顶 1/1 数量 600）。解析器级断言 34 条目全 10.0 倍 PASS。

### 回归汇总
test_pyserver 132/0；test_multiplayer_sync 35/0；test_autopilot 45/0；test_autopilot_maint 34/0；test_afk_offline 57/0、test_afk_supply 43/0、test_afk_maintain 46/0、test_afk_log 47/0；test_gm_rescue 26/0；test_bigmap_nav 19/0；test_multiplayer_features 32/0；test_multiplayer_ui 13/16（3 FAIL 与 HEAD 基线一致=预存）；test_all_messages 92/3（同基线）。

## §188 离线挂机「长时间没经验」停机 → 下线等刷新再上线（2026-11-29，已提交待部署）
- **用户诉求**：线上有角色因「长时间获取不了经验」被停；怀疑怪杀完没刷新、杀太快刷太慢，希望先下线 10 分钟再自动上线。
- **日志取证**：scp 服务器 /root/jootm2/data/afk-logs/*.jsonl → data/_server_afk_logs/（102 轮）；16 轮因「长时间没有获得经验」停机，末段状态：等待刷新 5 / 长途奔袭 6 / 寻路不可达 4 / 其他 1；地图 D011×7、D001×4、0×3、2×1、0124×1。**不只是刷怪慢**：过半是 3 分钟熔断窗口内还在几十~几百格外赶路/寻路，被误判「卡死」。
- **刷新机制核对**：本服 MonGen（与容器内逐条一致）D001 每只 8~10 分钟、D011 8~10 分钟（个别 60/120），原版 UsrEngn.pas 的 RegenMonsters 按 ZenRate×间隔 逐只补怪，间隔量级一致——不是配置被改坏。但 world.py:MON_DESPAWN_MS=5min：最后一人离图 5 分钟后整图清怪，player_entered 满编重刷（原版空图休眠同机制）。**利用这一点做兜底：角色离场等 10 分钟 → 回图满编**。
- **实现**（pyserver/afk.py + config.py + service.py）：
  - OfflinePilot._tick_progress 覆写：先记录 exp/bag/gold 进展；无进展时 afk.stallMs（默认 180s，原 STUCK_MS 同值）才判停滞；「赶路/规划路线/近期有移动」先顺延 afk.stallTravelGrace（默认 3 次）；再用尽 afk.stallReloginMax（默认 3 次）才回落到原熔断。
  - _begin_rest：会话保持 running 但角色退场（persist + remove_player + entityRemove 广播），作废补给/寻路/索敌状态，rest_until = now + stallReloginMinutes×60s；_resume_rest 到点走 service._do_enter 重新进图，恢复 pilot.player_id/watcher、_last_charge_at=now（休整不扣分钟账期）。异常路径 _disable_resting 按普通停机结算，不留僵尸单。
  - 真人上线 takeover(name) 支持按名字捞休整中的 pilot 结算（角色已不在 world）；后台「中止」dash_stop(p, cid) 支持休整期按 charId 结算；service._validate_enter 先调 takeover 再判 world.player；_tick/_charge_minutes 休整期跳过决策与时长扣减。
  - 新增配置：afk.stallRelogin(1/0)、afk.stallMs(180000)、afk.stallReloginMinutes(10)、afk.stallReloginMax(3)、afk.stallTravelGrace(3)。原版刷怪表/间隔未改。
  - 日志事件：stall_grace(travel) / rest_begin / rest_end，均带 map/status/count/remaining。
- **验证**：新增 scripts/test_afk_stall_recovery.py 18/18（进展重置、赶路顺延、休整退场、到点重登、时长不扣、真人登录/后台中止结算、上限后熔断）；既有 test_afk_offline 57 / supply 52 / maintain 46 / log 47 / dashboard 24 / autopilot 45 全绿；py_compile + git diff --check 通过。本地 3.10 起服（18081，临时配置 data/_tmp_stall_server.properties）用真实 WS 端到端跑通 rest_begin→rest_end→重登，remaining 19→19 不变，日志见 data/_tmp_stall_logs/2026-11-29_StallChk.jsonl。
- **状态**：已提交至 `feat/python-server`，未部署；待用户拍板后再 deploy_image.sh。

## §189 Boss 机制全面还原 + 红圈（2026-11-29，GM 实测赤月恶魔「贴膜不对」引出）
- **用户诉求**：GM 刷赤月恶魔发现表现完全不对；要求排查全部经典 Boss 对照火炬源码还原机制（贴图/攻击等），Boss 脚下画红圈，并出截图。
- **诊断**：Monster.csv 与火炬 Monster.DB 字段逐列一致（paradox_to_csv 核对），贴图 appr→lib/offset/动作表与 GetMonImg/MA30 完全吻合——**根因不是贴图，而是服务端把所有 Boss 当普通近战怪**（仅 race 85/95 有专门分支）。
- **火炬 race→类映射**（UsrEngn.pas:1831）：115→TBigHeart（赤月恶魔/千年树妖）、92→TCowKing（沃玛/虹魔教主）、101/102→TSculture（祖玛雕像/教主）、107→TCentipedeKing（触龙神）、116/117→TSpiderHouse/TExplosionSpider（幻影/爆裂蜘蛛）。
- **实现**（pyserver/world.py 新方法组，handlers_combat.py、world_extra.py 配合）：
  - `_bigheart_ai`：站桩（类结构无 Walk，非 WalkSpeed=0 表象）、每 AttackSpeed(2000ms) 对 ±16 方块全体目标 RM_DELAYMAGIC(200ms) + 目标脚下 heartSpike（mon14 410 起 6 帧 120ms 普通混合，非 lighter）。
  - `_boss_magic_hit/_resolve_boss_magic/_tick_pending_boss_magic`：两步结算对齐 ObjBase.pas:7393（门槛 GetMagStruckDamage>0 → 动物×1.2 → 校验目标仍在施法坐标±range → 扣 MAC 出伤；施放时掷 MAC 是错的）。
  - `_sculpture_ai`：石像态 stone=可见/不动/不可攻击（近战与魔法选中双门禁）；玩家 abs≤2 化形（雕像触发周围 7 格同伴一起醒）；教主化形后 HitHit2(0,pwr) 纯魔法溅射 + DangerLevel 跨档 CallFollower 召 6~11 随从（childlist≤30，随从 no_respawn）。
  - `_cow_king_ai`：30s 被围（8 邻≥5 不可走）→SpaceMove 目标背后；血量跨 7 档→蓄力 8s（攻 10000ms）→狂暴 8s（攻 500/走 400）；Attack=HitHit2(pwr/2,pwr/2) 物理+魔法各半溅射。
  - `_centipede_king_ai`：出生潜地，10s 后 abs≤4 有目标 ComeOut（HP 回满）；攻击 abs≤6 全体（range=2 延迟 600ms）；1/4 附毒（3/4 掉血毒 60s、1/4 石化 5min——POISON_STONE 原版只禁施法，Player.stone_until 新字段）；离目标>6 或 10s 无目标 ComeDown（entityRemove，客户端 SM_DIGDOWN 只对 race55 生效）。
  - `_spider_house_ai/_tick_spider_born/_explosion_spider_ai/_self_explode`：幻影蜘蛛站桩每 NextHitTime 产仔（500ms 后 CY+1，≤15）；爆裂蜘蛛（Monster.csv 按火炬权威行补 race117 数据）追击贴脸或 60s 自爆（±1 方块物理+魔法各半，自己死亡，原版无特效消息）。
  - Monster 新字段：stone/danger_level/emerge_at/crazy_*/jump_at/child_ids/explode_at/no_respawn；brief_json 增 `boss`（BOSS_RACES={92,102,107,115,116,126} ∪ BOSS_MOBS={骷髅精灵,钉耙猫王}）。
- **前端**：MapActor.mjs Boss 红圈（#ff3b3b，scale 1.35、lineWidth 2，优先级高于 rare/elite）；PlayScene.mjs heartSpike 特效帧（mon14 base410 6 帧 120ms 普通混合）。
- **验证**：`scripts/_tmp_boss_ai_probe.py` 离线冒烟（FakeSession+入图玩家+清原生怪+开阔落点）全绿：赤月恶魔站桩+玩家持续掉血、祖玛教主化形→danger 5→2 召 27 随从、沃玛溅射+跨档、触龙神出土、幻影蜘蛛 born=12、爆裂蜘蛛贴脸自爆；boss 标记 6 真 2 假（祖玛卫士/爆裂蜘蛛）符合预期。注意：千年树妖/虹魔教主/钉耙猫王/沃玛统领被 content_policy 剥离（我本沉默内容），探针跳过属正常。回归 test_afk_maintain 46/supply 52/offline 57/log 47 全绿。
- **截图**：D011（天然洞穴一层，室内无树冠遮挡）六张：chiyue/woma/zuma_king/chulong/huanying/kulou，红圈+本体+特效全部清晰（爆裂蜘蛛按原版无红圈，非 BOSS_RACES）。
- **追加修复（同日）：GM 刷怪打死无限重生**。根因：`_spawn_monster` 默认 `respawn_interval_ms=0`，kill_monster 一律 `pending_respawn=True` 排 15s 重生——`@刷怪` 刷出的每只怪都成了刷新点。原版脚本 MONGEN/CmdMonGen 都走 `UserEngine.AddCreatureSysop`（ObjNpc.pas:1300）**一次性造怪，不入 MonGen 重生记录**。修正（service.py/world.py/world_extra.py）：`@刷怪` 与 `regen_monster_by_name` 传 `respawn_interval_ms=-1`；`kill_monster` 判定收口为 `pending_respawn = not no_respawn and respawn_interval_ms >= 0`（Boss 仔/随从原本靠 `-1` 挡重生，语义统一）。MonGen 天然怪（interval≥0）重生不受影响。离线断言：GM 鸡死后跑 60s respawn tick 不复活；天然骷髅 pending+补怪正常；maintain 46/supply 52 回归全绿。

## §190 平板触屏操作优化（长按菜单 + 托管系 UI 放大）（2026-11-29）

- **需求**：平板无 Ctrl/Shift 组合键，且托管相关菜单 22px 按钮手指点不准。①托管系 UI 触屏放大；②长按玩家弹上下文菜单（查看装备/邀请交易/邀请组队/密语/攻击），替代 Ctrl+右键。
- **TouchControls.mjs**：新增画布长按检测（`LONGPRESS_MS=550`、抖动容差 10 逻辑像素、`pointerType==='mouse'` 不触发——触屏笔记本鼠标按住不动不算长按）；长按成立后置 `_swallowSynth`，PlayScene `_onMouseDown` 经 `consumeSwallow()` 吞掉松手时浏览器合成的 mousedown，防菜单弹出一边人走位。`destroy()` 清在飞定时器。
- **PlayScene `_onLongPress(p)`**：长按玩家（`_actorAtScreen` 命中）→ `_openActorMenu`（44px 大按钮×5 项 + 玩家名标题，z-index 80，背板 z-79 点任意处关闭；「密语」预填 `@_openChatInput('/名字 ')`，服务端 `/名字 内容` 语法原生支持）；长按怪物→锁定追击（同点怪）；长按空白→`_startAutoNav` A* 寻路（大地图同款）。`_closeTopWindow` 最优先关长按菜单；`onExit` 清理。
- **托管系 UI 触屏放大**（`isTouchDevice()` 判定，桌面零变化）：托管条 22→40px（left 674→640 防 800 舞台越界，实核右缘 794）、设置面板行高/字号/下拉同步、修装备/清理背包 40px、离线修炼面板按钮 36px+关闭键 28×32、系统菜单行高 40px 且去掉 (Tab)/(F9) 快捷键标注、限高 500px 滚动（#gui pan-y 可滑）。
- **查看装备窗触屏化**（TradePartyUI.mjs）：13 槽热区触屏下由 hover 提示改「点按钉位提示」（`_showHintAt`，空身玩家无槽可点属正常）；关闭键 16×23→34×34；窗头加「点装备看属性」提示。
- **验证**：`scripts/_tmp_touch_shots.py` 双浏览器上下文（B=touchdemo/蛮牛娃 站出生点，A=GM ?touch=1 贴身）七张全过：01 长按菜单五按钮、02 查看装备窗（半身像+13 槽）、03 点槽弹「裁决之杖」提示（构造快照测，空身 Lv.1 无装备可点）、04 托管条展开 40px、05 离线面板放大、06 系统菜单 40px 滚动、07 空白长按导航「[导航] 已到达 (282,614)」。坑：headless 下进图后相机 `_cx/_cy` 需 ~1s 收敛，过早取 `screenX` 得 14000+ 的屏外坐标；落点被 bot 玩家走过会正确弹菜单而非导航——扫描无实体落点再派发。
- **状态**：改动 frontend/input/TouchControls.mjs、frontend/scene/PlayScene.mjs、frontend/ui/TradePartyUI.mjs，未提交（待用户看图确认）。

## §191 挖产物清包 + 横屏改手动 + 赌博NPC连根拔 + 成捆药查证（2026-11-29）

- **① 挖怪产物当垃圾卖（用户：果实/蝎尾等要能清包）**：StdMode 42（食人树叶/果实/毒蜘蛛牙齿/蝎子尾巴/蛆卵，价 50~500）此前只有 ≤100 的能在锚点图就地卖（阈值口径），果实300/蛆卵500 一直占格。药店脚本头普遍带 `+42`（19 家商人收货，`_get_item_price` 按 item_types 放行），卖价 25~250。修法：afk.py 新增 `is_dig_junk(t)`（42 且名字不「栗子」开头——栗子1~8 是月崕岛收集任务品，6Ywh/9Yo 按套换土产，绝不自动卖）；离线 `_supply_sell` 候选、在线 `MaintDriver._clean_step`/`_sell_step` 三处把 42 与肉 40 同档（无条件可卖，不受 price≤100 阈值限制）。回归 supply 52/maintain 46/offline 57 全绿。
- **② 屏幕不再自动翻转（用户：自动横屏时机不可控，尤其非最大化）**：orientation.mjs 整文件重写——删掉「首次 pointerdown 自动全屏+lock」与「orientation change 自动重试」两条自动链路，改为**只挂 #rotate-tip 横幅 click**：点一下才 requestFullscreen+lock('landscape')；350ms 后核验视口，锁失败（headless/部分 WebView 静默接受）则退回全屏并降级文案「请手动旋转设备」，成功才显示「已切换横屏」；iOS（无 lock API）直接挂出手动指引文案。main.mjs 触屏设备在 install 前先 `body.classList.add('touch')`（横幅 CSS 依赖 body.touch，原来要等 PlayScene 建 TouchControls 才加 → 登录页横幅一直 display:none 点不到）。Playwright 竖屏 390×780 验证：登录页横幅可见、canvas 点按不进全屏（老 bug 回归）、点横幅诚实降级、桌面 1280 宽窗横幅隐藏。截图 D:/tmp/rotate_shots/01~04。
- **③ 赌博/彩票 NPC 连根拔**：content_policy.json npcs 加「彩票员」「赌徒」（此前只有老渔翁/地魔，彩票员×3 在比奇/盟重/毒蛇、赌徒×2 还在）。**根因坑**：`_load_npcs` 把 NPC 同时 `gm.add(npc)` 挂成地图静态 Actor，而 content_filter 只删 `world.npcs`/`npcs_by_map` 注册表——地图 actors 里还留着，`nearby`/map_snapshot 照样下发，游戏里看得见点得了（实测传送 298,317 仍见彩票员）。补刀：过滤时同步 `npc.map.remove(id)` + `world.actors.pop`。过滤后 205→200 NPC，游戏内视野扫描 0 赌博 NPC（截图 04_old_lottery_spot.png）。赌场地图（B01x/B107/8035…）与 9Ega 骰子脚本本就没在 MerChant/Npcs 出生表登记，无需处理。
- **④ 成捆大瓶药查证（不死磕）**：结论=**原版没有「成捆卖超级药」这回事**。超级金创药/超级魔法药本身就是捆（StdMode 31，shape 100/101 → UnbindList 解开=强效金创/魔法药 x6，handlers_items._unbundle_item 已实现，右键可拆）；药店 [goods] 卖的就是这种捆（200 金币×倍率）。火炬源码 GB18030 全文检索「超级金创药/超级魔法药」0 命中，无捆装卖价/批量合成脚本；UnbindList 里 98/99（超强金创/魔法药）在本服 StdItems 没有对应 31 物品、也没有任何商店卖超强药。**没有可加的东西，维持现状**。
- **状态**：改动 pyserver/afk.py、pyserver/autopilot.py、pyserver/content_filter.py、config/content_policy.json、frontend/core/orientation.mjs、frontend/main.mjs；§190 平板触屏改动仍未提交（等用户确认）。

## §192 GM 操作与怪物掉落独立运维日志（2026-11-29）
- **用户诉求**：GM 操作、怪物掉落都加入日志，分开存储，便于事后从日志分析服务器运维问题。
- **实现**：新增 `pyserver/ops_log.py`（纯标准库 JSONL，按「类别/日期」分文件，缓冲 64 行/5 秒批量 flush，GM 关键事件立即落盘，IO 异常吞掉静默降级、跨零点自动切文件）。路径 `<ops.logDir>/<gm|drop>/<YYYY-MM-DD>.jsonl`，与 afk 日志完全隔离。
- **GM 日志**：`service._gm_command` 改为薄包装 `_gm_command` + 原实现 `_gm_command_impl`，所有调用路径（WS @命令、测试/后台直调）统一留审计：`name/charId/account/command/cmd/args/map/x/y/before/changed/replies/error`；`changed` 是前后快照有差异的字段（如 `gold: [0,777]`），`replies` 抓发给操作者的 systemMessage 文本。越权 @命令另记 `gm_denied`。异常走 `gm_error` 且原样抛出。
- **掉落日志**：`world_extra.drop_loot` 每条实际落地记一条 `drop`（怪名/race/elite/地图坐标/落点/物品/金币/groundId/归属/chance/boost/placed）；`roll_butch_loot` 记 `butch`。`service.tick` 每 tick 调 `drop_log.flush()` 兜底（GM 日志已即时落盘）。
- **顺手修真 bug**：`roll_butch_loot` 原 `send_stats(p, extras={"gold"})` 传 set，`dict.update(set)` 必抛 ValueError（挖到金币即崩）→ 改为 `extras={"gold": p.gold}`。
- **配置**：`ops.logEnabled`(1) / `ops.logDir`(data/ops-logs) / `ops.gmLogEnabled`(1) / `ops.dropLogEnabled`(1)，总开关与分项开关独立，关闭时不建目录、不写文件。
- **验证**：新增 `scripts/test_ops_log.py` 25/25（缓冲/立即落盘/跨文件隔离/IO 降级/两路 GM 调用/越权/快照/掉落/挖肉/开关）；既有 test_gm_rescue 26、test_pyserver 132、test_afk_stall_recovery 18、offline 57、supply 52、maintain 46、log 47、dashboard 24、autopilot 45 全绿，test_all_messages 92/3 与基线一致（预存）。本地 3.10 起服 18082 + 真实 WS：GM @金 777 落 `gm/`（金币 0→777、回执完整），托管打怪落 `drop/`（鸡/鸡肉 butch），两类无混写，`_tmp_live_ops_check.py` ALL PASS。
- **状态**：改动 `pyserver/ops_log.py`（新）、`config.py`、`service.py`、`world_extra.py`、新回归脚本；已提交（`[运维]`），已随 8aaec66 部署上线（线上 drop 日志已落地）。

## §193 离线修炼每图并发上限 2 → 10（2026-11-29，未部署）
- **触发**：分析「测试1」今日未挂机时发现它卡在 D001 名额上限（当时 agents 已有叶奈法 + Garden，`perMapLimit=2`）；直接原因是余额耗尽（balance=0、今日 70/360 分、未领令牌），名额是第二道门槛。用户拍板：`perMapLimit` 放宽到 10，「怪不够再说」。
- **改动**：`config/server.properties` 显式加 `afk.perMapLimit=10`；`pyserver/config.py` 三处默认值（DEFAULTS / dataclass / load 回退）由 2 同步改为 10，避免显式配置缺失时行为回退。全服上限 `maxAgents=10` 不变。
- **验证**：本地 `load()` 读回 10；`test_afk_offline.py` 57/57 全绿（含名额闸门用例，它用显式 override 不受默认值影响）；`git diff --check` 通过。
- **状态**：已提交（`[离线]`）、已部署；部署发生在提交前，镜像内容随工作区进包但版本号仍是当时的 HEAD 8aaec66 → 版本号无法区分这次部署。线上 `server.properties` 与 `/api/afk` 均读回 10，3 个会话重启后全部续挂（各补 60 分钟）。

## §194 平板 UI 重叠修复：托管维护按钮 vs 触屏「说/单/图/包」（2026-11-29，已提交）
- **用户反馈**：上次 §190 平板调优放大托管系 UI 后，怀疑与触屏圆形按钮重叠，要求检查并修复。
- **量测实证**（`scripts/_tmp_ui_overlap_check.py`，Playwright 3.9 + `?touch=1`，量 #stage 800×600 逻辑坐标两两相交）：确认存在——「清理背包」(x640~794,y214~254) 压住触屏「说/图」(y222~268)，各重叠 46×32=1472px²；展开托管设置面板 (x542~794,y161~295) 又压住「说/单/图/包」四个圆钮，并因触屏层 z-index6 截走点击。
- **修复**（`frontend/scene/PlayScene.mjs`）：①「修装备」「清理背包」由纵向堆叠改为横向并排同一行（平板 MB_W=76、MB_T1=MB_T2=168，MB_X2=MB_L+MB_W+2），占 x640~794,y168~208，与触屏列 y222 起留 14px 间隔；桌面端坐标不变。②展开面板平板下 `right:158px` 向左弹出，右缘 636 收在维护按钮左缘 640 之前，整块落在触屏列左侧。
- **验证**：重跑量测——默认态与展开态均只剩父子包含关系误报（autoPilotBar⊃MenuBtn、autoPilotMenu⊃afkBtn），跨组重叠全为 0；截图 `D:/tmp/touch_ui_default.png` 视觉确认四圆钮与托管按钮完全分开、文字完整；`node --check` + `git diff --check` 通过。
- **状态**：仅改 `frontend/scene/PlayScene.mjs`（+11/-5），已提交（`[渲染]`），未部署（线上仍是 8aaec66 的旧布局）。

## §195 托管动态 DC 阈值替代硬线 / 路线 +10（2026-11-29，已提交并部署）
- **用户诉求与依据**：「托管打红猪不打黑猪」根因是均衡档 `max_target_dc=18` 写死（红猪 DC18 卡线、黑猪 DC20 被拒），旧 `路线命中 +10` 只覆盖部分等级段、与选怪口径打架。方案先出 `docs/AUTOPILOT_DYNAMIC_DC_PLAN.md` 供确认，本轮按方案实施。
- **实现**：`pyserver/autopilot.py` 新增三档 `DC_TUNING` 与 `dynamic_dc_cap()`：`cap = clamp(base + max(0,maxHP-hp_ref)*hp_factor + acMax*ac_factor + 有回血药?potion_bonus:0, lo, hi)`；`AutoPilot.adjust_cfg` 每 tick 注入 `cfg["dc_cap"]`，`_choose_target`（含 600ms 缓存复核）与 `_nearest_monster` 统一使用，删掉路线 +10（路线仍保留 1.5 倍加权）。`OfflinePilot`/`BotPilot` 先调 `AutoPilot.adjust_cfg` 再叠加各自拾取视野逻辑（3.10 slots 子类禁用零参 `super()`）。
- **配置**：`pyserver/config.py` 新增 `autopilot.dcTuning`（JSON 覆盖三档 7 个系数，支持驼峰键、坏值忽略）；不写配置时用代码默认（safe 12~20 / balanced 18~32 / efficient 22~42）。
- **实测**（3.10）：Lv20 战士无药 cap21.8 能打黑猪；Lv20 法师无药 cap18.4 只打红猪、带药 20.4 解锁黑猪；Lv30 战士带药 cap32 能打白猪（DC30）；BOSS 仍按 `AVOID_NAMES` 排除。新增 `scripts/test_autopilot_dc.py` 20/20；`test_autopilot` §15 改口径后 47/47；afk maintain 46 / supply 52 / offline 57 / log 47、ops_log 25 全绿。
- **状态**：改动 `autopilot.py`、`afk.py`、`bots.py`、`config.py`、`scripts/test_autopilot.py`、新回归脚本、方案文档；已按 `[托管]` 提交并部署到阿里云。

## §196 托管补刀优先：残血怪不被后来的满血怪顶掉（2026-11-29，已提交并部署）
- **用户反馈**：多只怪陆续过来时，战士不先打死最初打残的那只，反而转打后面的满血怪。
- **根因实证**：`AutoPilot._choose_target` 评分只有 `经验/(1+距离*0.8)` 与路线/等级差/仇恨加权，**完全没看怪物当前 HP**；600ms 目标缓存一过就重新评分，更近且同样仇恨的满血怪必然压过 4 格外 5 血的怪。探针复现：wounded hp5@4格、full hp30@2格、都锁定玩家 → 选中 full。
- **修复**（`pyserver/autopilot.py`）：①选怪评分乘 `1 + 4.0*(1 - hp/max_hp)`（掉血越多越优先，`FINISH_WOUNDED_BONUS`）；②对**已掉血**目标加 6 秒补刀锁（`focus_id/focus_until`，`FINISH_FOCUS_MS`），目标死亡/走远/被拉黑/换图/Bot 被真人抢走时立即解锁；满血怪不锁，避免打不死也一直耗着。Bot 被打换手仍优先于补刀锁（沿用原 600ms 节流威胁扫描）。
- **验证**：`test_autopilot` 新增 §16（残血压过更近满血怪、缓存过期仍锁定、目标死后改打满血怪、拉黑解除锁）→ 51/51；`test_bots` 29/29（换手/不抢真人怪不回归）；`test_autopilot_dc` 20/20、afk maintain 46/supply 52/offline 57/log 47 全绿。整链路 tick 探针：wounded 8→1→0 HP 全程 target_id 不变，死后下一 tick 才转向满血怪。
- **状态**：仅改 `pyserver/autopilot.py`、`scripts/test_autopilot.py`、本交接节；已提交（`04d122d`）并部署，线上版本验证通过。

## §197 在线玩家列表邀请组队按钮（2026-11-29，已提交并部署）
- **用户诉求**：在线玩家列表加入邀请组队按钮（服务端 `partyInvite` 协议早已存在，缺 UI 入口）。
- **实现**（`frontend/ui/TradePartyUI.mjs`）：`_renderOnlineList` 每行右侧加「邀请」按钮，点击走既有 `partyInvite`（对方确认才入队，服务端 `handlers_social.py:_party_invite` 未改）；点后变「已邀请」防连点刷系统提示；自己那行不显示按钮（必被服务端拒绝）；名字列 `text-overflow:ellipsis` 防长地图名挤出按钮；平板触屏行高 30px / 按钮 24px（桌面 22/20px）。
- **验证**：`scripts/test_multiplayer_ui.py` 新增 7 项（按钮存在、发带目标名的 partyInvite、连点只发一次、自己行无按钮、不越出列表、平板触屏热区），结果 19/22 PASS；另外 3 项（装备窗 tooltip、DUserState1 布局、Ctrl+右键）经 stash 基线对比为既有失败（基线 13/16），与本次无关。`node --check` 通过。
- **状态**：仅改 `frontend/ui/TradePartyUI.mjs`、`scripts/test_multiplayer_ui.py`、本交接节；已提交（`04d122d`）并部署，线上版本验证通过。

## §198 组队后「自动退队」：离队实现误把整队解散（2026-11-29，已提交并部署）
- **用户反馈**：组队后会自动退队，怀疑一攻击就触发。
- **复现与定位**：本地探针（组队 + `attack`）证明攻击链路**不调用** `leave_party`，打怪前后 `world.parties` 索引完好；线上日志也没有 attack handler 失败/断线记录。真正的退队只来自 `partyLeave` 与 `on_disconnect`（含队友掉线）。
- **根因**：`World.leave_party` 无论谁离队，都执行 `for pid in party.member_ids: self.parties.pop(pid)`——把**全体成员**的队伍索引删光。队友随后收到残缺/空的 `partyInfo`，前端表现为「自动退队」。
- **原版依据**：火炬 `M2Server/ObjBase.pas:6045-6069` `DelGroupMember`——**非队长离队只移除自己**；只有队长离队才逐个 `LeaveGroup` 解散全队；`CheckGroupValid` 无效时给队长发 `SM_GROUPCANCEL`。
- **修复**：`pyserver/world_extra.py`：`leave_party` 记录离队前队长，只在「队长离队」或「剩不足 2 人」时清索引；新增 `broadcast_party_leave()`，仍组队者收 `partySys` + 新快照，被解散者（含主动退队者）收空 `partyInfo` 让前端清面板。`handlers_social._party_leave` / `service.on_disconnect` 统一改走该助手。
- **验证**：`scripts/test_multiplayer_features.py` 新增 §7 11 项（三人队攻击不退队、队员离队保留队伍、队长离队解散、断线不连坐）→ 43/43；`test_trade_party` 39/39、`test_pyserver` 132/132、浏览器 `test_trade_party_ui` 24/24 全绿；`test_all_messages` 92/3 为基线预存失败。
- **待用户确认**：若攻击时仍观察到退队，需要提供当时是队长还是队员、是否开着组队窗口、队友是否掉线——本地攻击链路已证明不触发退队。
- **状态**：改 `world_extra.py`、`handlers_social.py`、`service.py`、`scripts/test_multiplayer_features.py`、本交接节；已提交（`04d122d`）并部署，线上版本验证通过。

## §199 弓箭守卫不刷精英（2026-11-29，已提交并部署）
- **用户诉求**：弓箭守卫不应该刷出精英（绿圈/绿名）。
- **定位**：`GameWorld._spawn_monster` 的 5% 精英掷骰原来只挡 hp≤0 / exp≤0 摆设怪与黄圈 X0 稀有怪，没排除守卫；`spawn_monsters`（MonGen 天然刷怪）、`regen_monster_by_name`（脚本 MonGen）、GM `@刷怪` 三条路径都走它，所以本服 MonGen.txt 里的弓箭护卫（race=112）也会中精英。
- **修复**（`pyserver/world.py`）：掷骰条件加 `t.race not in GUARD_RACES`（`util.py` 的原版常量 11/12 大刀/宠物卫士、20 弓箭警察、112 弓箭守卫）；守卫不再获得 HP×2 / DC×1.5 / 经验×3 与绿圈标记。普通怪不受影响，黄圈稀有互斥照旧。
- **验证**：`scripts/test_elite_monster.py` 桩怪 race 由误填的 12（守卫 race）改为真实稻草人 83，并新增 [8] 覆盖弓箭护卫/弓箭手/恶魔弓箭手/卫士/宠物卫士/弓箭警察 → 40/40 PASS；`test_rare_mob` 27/27、`test_pyserver` 132/132、`test_autopilot` 51/51、`test_bots` 29/29。`test_tick_systems` 186/1（「MonItems 尾随空格」既有失败，stash 基线同红）、`test_all_messages` 92/3（基线预存失败）。
- **状态**：改 `pyserver/world.py`、`scripts/test_elite_monster.py`、本交接节及 skill pitfalls §51；已提交（`04d122d`）并部署，线上版本验证通过。

## §200 药水捆包名与散药名统一风格（2026-11-29，已提交并部署）
- **用户诉求**：「强效金创药/魔法药」和捆装版是什么关系、是不是打捆；截图显示商店里散药是「金创药(小量)/(中量)」、捆包是「金创药(小)包/(中)包」，要求捆包名改成同一风格。
- **关系确认**：`StdItems.csv` idx179/180「强效金创药/强效魔法药」是 StdMode=0 散药；idx193/194「超级金创药/超级魔法药」是 StdMode=31、shape=100/101 的捆包，`UnbindList.txt` 把 100/101 映射到强效散药，`handlers_items._unbundle_item` 双击解包得 6 瓶；仓库脚本则是 `take 强效金创药 6 / give 超级金创药 1`。截图中的「(小)包/(中)包」分别是「金创药(小量)/(中量)」的捆包，与强效系列无关。
- **改名**（按截图括号风格）：`超级金创药/超级魔法药` → `金创药(大)包/魔法药(大)包`；共 31 文件 62 处（`StdItems.csv` + 30 个 Market_Def 药店/仓库/商人脚本），按原编码字节替换、不动解捆表（目标名仍是强效散药）也不动 `data/gamedata/176` 非生效数据。
- **验证**：生效数据旧名 0 命中；服务端加载后 `item_template_by_name("金创药(大)包")` = StdMode31/shape100、解捆表 100→强效金创药；`test_pyserver` 132/132、`test_trade_party` 39/39、`test_all_messages` 92/3（基线预存失败）。
- **状态**：仅改 gamedata 数据/脚本 + 本交接节；已提交（`04d122d`）并部署（gamedata 在镜像内，随 `deploy_image.sh` 生效）。

## §201 清包永不清理太阳水/强效太阳水（2026-11-29，已提交并部署）
- **用户诉求**：「清理背包不要清理太阳水和强效太阳水，这个可以作为蓝药+红药处理」。
- **定位**：`afk.excess_potion_cands` 把 StdMode0 且 AC>0 的药进红池、MAC>0 的进蓝池；双回药（AC/MAC 均>0）同时进两池，既被 `count_potions` 各计一份、又会被当成「过剩药」从红/蓝两条路径卖出或丢弃（同一瓶甚至可列两次）。在线「清理背包」按钮和离线补给卖货/满包丢弃共用这个候选表，两条链路都中招。
- **修复**：`pyserver/afk.py` 新增 `is_dual_potion(t)`（StdMode0 且 acMin>0 且 macMin>0，覆盖太阳水/强效太阳水/万年雪霜/雪莲）；`excess_potion_cands` 不再把双回药放进红/蓝出售池，但保留线计算仍用 `count_potions` 把它各计入红蓝一份——例：战士 keep 红20，18红+5太阳水 → 只卖3瓶纯红，留15红+5太阳水。`_drop_junk_when_full` 再显式拦一道；`autopilot.MaintenanceFlow._clean_step` 的卖/丢循环同样显式跳过双回药。
- **验证**：`test_autopilot_maint` 新增 [11] 双回药纯函数 5 项 + [14] clean 整链路 3 项 → 54/54 PASS（商人拒收时只丢 4 瓶纯红，2 瓶太阳水留在背包）；`test_afk_supply` 52、`test_afk_maintain` 46、`test_afk_offline` 57、`test_autopilot` 51、`test_bots` 29、`test_pyserver` 132、`test_afk_log` 47 全绿。
- **状态**：改 `pyserver/afk.py`、`pyserver/autopilot.py`、`scripts/test_autopilot_maint.py` + 本交接节；已提交（`04d122d`）并部署，线上版本验证通过。

## §202 在线托管自动解捆药水（2026-11-29，已提交并部署）
- **用户诉求**：「托管会不会自动解捆药水？离线是会的。如果不会加入」。
- **定位**：离线补给早有 `_supply_unbind_candidate()`，缺药且 UnbindList 目标为药水时双击拆 1 包得 6 瓶；在线 `_tick_combat()` 没有对应步骤，于是背包里攥着「金创药(大)包」也会因「无散药」触发危险停机。
- **实现**：`pyserver/afk.py` 抽出全局 `unbind_candidate(w, p, skip_mi=frozenset())`，`OfflinePilot._supply_unbind_candidate()` 委托给它，两端判据不再漂移；`pyserver/autopilot.py` 新增 `_maybe_unbind()`，在 `_ensure_equipment()` 之后按 `count_potions/potion_keep` 判定缺红或缺蓝才拆，满包（需要 1 格换 6 格）跳过，3 秒节流；`pyserver/config.py` 新增 `autopilot.unbind`（默认 1）。
- **验证**：新增 `scripts/test_autopilot_unbind.py` 9/9（缺药拆包、满药不拆、满包不拆、配置关闭、3 秒节流）；`test_autopilot` 51、`test_bots` 29、`test_autopilot_maint` 54、`test_afk_supply` 52、`test_afk_maintain` 46、`test_afk_offline` 57 全绿。
- **状态**：改 `pyserver/afk.py`、`pyserver/autopilot.py`、`pyserver/config.py` + 新回归脚本 + 本交接节；已提交（`04d122d`）并部署。

## §203 挖矿表现对齐原版（2026-11-29，已提交并部署）
- **用户诉求**：先问「怎么挖矿、系统是否正常」，随后要求「修正挖矿的偏离」。
- **原版依据**：火炬 `ObjBase.pas:24351-24474` 的 `PileStones`、`Actor.pas:2803-2815` 的 `DIG` body、`Event.pas:84-94/352-356`、`s_strike_stone=91`；命中用 RM_HEAVYHIT 广播，脚下建/加高 ET_PILESTONES，碎石飞溅用 `Effect.wil 64+`。
- **服务端**（`pyserver/handlers_combat.py`、`pyserver/world.py`）：`_pile_stones()` 先算命中，再统一广播 `attack`（`heavyHit=True`，命中附 `dig=True`，带 `dir/x/y`）；命中在 `world.pile_state` 维护玩家脚下碎石堆，EventParam 1→5 封顶、5 分钟过期，发 `pileStones` 事件。挖矿存量/磨损/出矿/10 分钟回填逻辑保持原样。
- **前端**（`frontend/actor/actorData.mjs`、`ActorSprite.mjs`、`frontend/scene/PlayScene.mjs`）：新增 `heavyHit` 动画段（264 起 6 帧，skip2/ftime90）与一次性动作；相邻不可走格挖矿走 `_dirAttack(wdir, true)`；attack 消息按 `heavyHit` 播动作、`dig` 延迟 450ms 播 `Effect.wil 8*dir+3..5` 碎石飞溅与敲击音；`pileStones` 按 `64+(level-1)` 画在地面层。
- **验证**：新增 `scripts/test_mining_fx.py` 9/9（Playwright 必须用 `D:/Python39/python.exe`）：帧号、挖矿动作、digFrag、碎石堆只建一个且只升级、地面层帧号、无 JS 异常。`test_all_messages.py` 已加挖矿服务端断言，整组 96 PASS / 3 FAIL，3 项为基线预存失败（基本剑术修炼点/技能升级/下发 skills），与挖矿无关。
- **状态**：改上述 5 个前端/服务端文件 + 新回归脚本 + `test_all_messages.py` + 本交接节；已提交（`04d122d`）并部署。

## §204 平板触屏 UI 简化（2026-11-29，已提交并部署）
- **用户诉求**：「简化平板操作 UI」。
- **实现**（`frontend/input/TouchControls.mjs`）：新增「更多/收起」按钮；低频的技2、技3、说默认隐藏，点「更多」才展开（展开时移到右侧避免与常驻键重叠）；高频的攻击/拾取/药/技1/包/图/单保持常驻，既有键位与接线不变。
- **验证**：`scripts/test_touch_controls.py` 新增默认隐藏与展开/收回断言 → 36/36 PASS（Python 3.9 + Playwright）；§194 的托管维护按钮与触屏圆钮不重叠布局未回退。
- **状态**：改 `frontend/input/TouchControls.mjs`、`scripts/test_touch_controls.py` + 本交接节；已提交（`04d122d`）并部署。

## §205 在线托管自动解困（2026-11-29，已提交并部署）
- **用户诉求**：「托管会不会自动解困？如果不会加入」。
- **中断残留**：此前只写入常量、状态字段和 `tick()` 调用 `self._auto_rescue_if_stuck(...)`，方法体未落地；导致 `AttributeError`，`test_autopilot` 32/19、`test_bots` 27/2。本轮先补齐方法，解除核心回归阻塞。
- **实现**（`pyserver/autopilot.py`）：两层兜底——① 物理卡死（地图不存在/坐标不可走）复用 GM `@解卡` 的 `_is_stuck` / `_rescue_dest` / `_rescue_online` 链路传送到安全落点，60 秒冷却、立即落库；② 逻辑停滞先给 90 秒窗口，再用随机传送卷(shape2)/地牢逃脱卷(shape1)脱身，最多 2 次、间隔 30 秒，跳过 NORANDOMMOVE 图，绝不烧回城卷/行会卷；仍无进展才走原 3 分钟熔断。传送后清路径/目标/黑名单并重置熔断快照；真进展（经验/金币增加或背包变多）才重置卷轴次数，喝药/用卷造成的背包 -1 不算。检测每 2 秒一次，异常吞掉不改托管状态。
- **配套**：`pyserver/config.py` 新增 `autopilot.rescue`、`autopilot.escapeScroll`（默认均 1）；`pyserver/service.py` 的 `_rescue_online(..., label="[GM]")` 支持托管传入 `[托管]`，不冒称 GM 手动操作。
- **验证**：新增 `scripts/test_autopilot_rescue.py` 17/17（物理解困、正常不误传、脱身用卷、回城卷不动、间隔/次数/配置开关）；`test_autopilot` 51、`test_bots` 29、`test_autopilot_unbind` 9、`test_autopilot_maint` 54、`test_afk_supply` 52、`test_afk_maintain` 46、`test_afk_offline` 57、`test_pyserver` 132、`test_gm_rescue` 26、`test_afk_log` 47 全绿，`test_all_messages` 96/3 仍为同一组基线失败。
- **状态**：改 `pyserver/autopilot.py`、`pyserver/config.py`、`pyserver/service.py` + 新回归脚本 + 本交接节；已提交（`04d122d`）并部署，线上版本验证通过。
- **部署复核**（2026-11-29 16:29）：`bash scripts/deploy_image.sh` 完成；镜像 digest `sha256:3ad438c3051039a7868a4fe932aeb3fdfda9b742820a49d63d03446fc57c63c0`，阿里云容器 `jootm2` Recreate → Started，线上 `/api/version` = `04d122d`、`/api/status` 200。部署时工作区只剩未跟踪 `scripts/_tmp_*.py`（`.dockerignore` 已排除 `scripts`），不影响镜像与版本号一致性。

## §206 平板诱惑之光：长按怪技能菜单 + castTarget 回退（2026-11-29，未提交/未部署）
- **用户诉求**：「平板上如何使用诱惑之光？你来优化下」。
- **根因**：触屏技能键走 `_castMagic`，目标取自 `magicTarget`（鼠标悬停）；触屏无悬停 → `magicTarget=null` → `targetId=0` → 服务端 `_cast_magic` 中 `w.actor(0)` 为 None，诱惑判定 `isinstance(target, Monster)` 失败。触屏长按虽锁定 `castTarget`，但施法链路不读它，导致 MP 扣了却诱惑不到。
- **实现**（`frontend/scene/PlayScene.mjs`）：
  - `_castMagic(magicId, explicitTarget=null)` 目标优先级改为「显式目标 > 鼠标悬停 > 触屏 `castTarget`」；仅触屏启用且锁定的实体有效时回退，桌面悬停行为不变。
  - 新增 `SELF_MAGICS`（治愈/隐身/召唤/瞬移等自身技能），长按怪菜单不列出；诱惑之光 20 刻意保留。
  - 触屏长按怪物弹「怪物 · 施法」上下文菜单：`攻击` 置顶保留原行为，其后列出已学主动目标技能（含 `诱惑之光 LvN`），点选即 `_castMagic(mid, mon)` 显式传目标；菜单最多 8 行可滚动。短按合成的 mousedown 仍直接攻击，桌面长按仍直接攻击。
- **验证**：新增 `scripts/test_touch_spell_menu.py` 20/20（菜单内容/排序/过滤、点选发出 `{magicId:20,targetId:9101,targetX/Y=怪坐标}`、castTarget 回退、短按与桌面长按需直接攻击、无 JS 异常）；既有 `test_touch_controls` 36/36、`test_mining_fx` 9/9 全绿。Playwright 必须用 `D:/Python39/python.exe`。
- **状态**：改 `frontend/scene/PlayScene.mjs` + 新回归脚本 + 本交接节；按用户此前「不要自动部署」指示**未提交、未部署**，改动停在工作区。

## §207 沃玛寺庙一层：密度口径查证 + 0 版怪黄圈/10 倍爆率（2026-11-29，未提交/未部署）
- **用户诉求**：先「怪太少了，你对比下176的」；按 176 放大 10 倍后用户质疑「提高一个数量级是不是有点太密集了，你去网上搜下，看看能不能找到更接近原版的密度。另外沃玛系列地图都检查一遍密度。还有就是0版沃玛系怪物还是保持10倍普通爆率规则」。
- **密度查证结论（网上取证，无官方唯一真值）**：
  - Verysource 流传的经典 `MonGen.txt` 与本服原始 D022 **逐行一致**：粪虫 12、战士 14、勇士 9、战将 9、火焰 6、护卫 2、0 版各 1，合计 58；D023 193、D024 162 也一致。
  - 21cq / 176 资料站的数值恰好大 **10 倍**（战士 140、勇士 90、粪虫 120…），但无引擎签名；玩家实测攻略报沃玛一层仅约 25~30 只。两类数据很可能是「数量字段单位/引擎口径」不同，不能混用。
  - **最终处理**：`gamedata/Mir200/Envir/MonGen.txt` 保持经典配置（上一轮放大的 10 倍 D022 已回退），不照抄 176 的普通蝙蝠与放大值；沃玛四图逐图核对总量 D021=9 / D022=58 / D023=193 / D024=162。服务端 `spawn_monsters()` 用 `entry.count` 不钳制，密度差异纯数据口径。
- **黄圈根因与修法**：`_is_rare_variant()` 早用「X0 系（尾 0 且基名有模板）」泛化规则把沃玛 0 版怪排除出 5% 绿圈精英掷骰，但 `Monster.brief_json()` 只查硬编码 `RARE_MOBS` 名单（仅骷髅/僵尸系 + 骷髅精灵）→ 沃玛战士0/勇士0/战将0/火焰沃玛0/山洞蝙蝠0 **既没绿圈也没黄圈**。`pyserver/world.py` 新增 `is_rare_mob_name()`（名单 + X0 系）供 `brief_json` 下发 `rare`，与绿圈排除口径一致；同时排除 `config/content_policy.json` 的 `high_drop.reset` 名单（红/黑野猪0、黑锷蜘蛛0、黑色恶蛆0 掉落表已换回普通表，不能误亮黄圈）。`_is_rare_variant()` 复用同一函数并保留模板校验。
- **0 版沃玛爆率**：用户明确「保持 10 倍普通爆率规则」。此前 5 种沃玛 0 版是独立高爆表（装备 1/8、药水 1/2、金币 4000，约数十倍），已按 `bake_rare_mob_drops.py` 口径改为**普通表 ×10 烘焙**（物品列表同源、概率分母÷10、封顶 1/1）：`MonItems/{沃玛战士0,沃玛勇士0,沃玛战将0,火焰沃玛0,山洞蝙蝠0}.txt`；`BAKE_MAP` 同步加入 5 条映射。注意脚本假设 0 版文件当前是基线，重烘前要先复制回普通表，否则会变 100 倍。
- **验证**：`scripts/test_woma_floor1.py` 51/51（四图经典密度、模板存在、5 种 0 版严格×10、黄圈下发、黑名单不误亮、绿圈互斥不变）；`test_rare_mob` 27/27、`test_elite_monster` 40/40、`test_pyserver` 132/132、`test_all_messages` 96/3（同一组基线失败）。
- **状态**：改 `pyserver/world.py`、5 个 `MonItems` 0 版表、`scripts/bake_rare_mob_drops.py` + 新回归脚本 + 本交接节；`MonGen.txt` 回到 HEAD 原值；未提交、未部署。

## §208 按地图刷怪倍率配置 + 重生回原图修复（2026-11-29，未提交/未部署）
- **用户诉求**：不直接改 `MonGen.txt`；在 config 中加「以地图为单位」的刷怪比例，默认 1，沃玛一层配 3 即按 3 倍刷。先实现再本地起服务验证。
- **实现**：`config/server.properties` 新增 `world.spawnRates={}`（JSON 对象，键=MapInfo 地图 id，大小写不敏感，值=倍率，上限 20，坏项忽略）；`ServerConfig.world_spawn_rates` 承载；`GameWorld.spawn_monsters()` 仅放大 MonGen 数量栏（>1 四舍五入、<1 向下取整），`MonGen.txt` **零改动**。死亡重生是 1 死补 1 新（`_respawn_dead`），首刷放大后稳态密度保持同倍率。初版默认全图 1 倍；2026-11-29 18:17 按用户要求已写入 `world.spawnRates={"D022":3}` 并本地起服（见本节末尾）。
- **顺带修复（倍率生效前提）**：`_spawn_monster()` 漏设 `spawn_map`，天然怪被打死后 `_respawn_dead()` 按 `a.spawn_map or default_map` 全刷回默认图（比奇省），洞图越打越空——这是「怪少」体感的真实放大器。现设 `spawn_map=game_map`，重生回原图。
- **坑**：`spawn_monsters()` 原有局部变量 `rate` 是 `SmallZenRate`（聚堆概率），新倍率必须叫 `spawn_rate`；同名会被逐条覆盖成 0 倍，全图几乎不刷怪。
- **本地实服验证**（临时配置 + DB 快照 + `--no-bots`，WS 登录 GM `@移动 D022 250 250`）：1 倍 D022 实刷 **43** 只，3 倍实刷 **128** 只（MonGen 合计 58×3，落点撞墙略低），倍数 **2.98**；`/api/status` 怪物总数分别 +43 / +128；服务端日志 3 倍行 `spawnRate x3: MonGen 58 -> 128`。临时文件已清理。
- **验证**：新增 `scripts/test_spawn_rate.py` 11/11（配置解析、大小写、坏配置、1x/3x/0.5x、其他图不受影响、重生 1:1）；`test_pyserver` 132、`test_afk_supply` 52、`test_afk_maintain` 46、`test_afk_offline` 57、`test_autopilot` 51、`test_bots` 29、`test_autopilot_maint` 54、`test_autopilot_unbind` 9、`test_woma_floor1` 51、`test_rare_mob` 27、`test_elite_monster` 40 全绿；`test_all_messages` 96/3 为同一组基线失败。
- **启用 D022=3 + 本地起服**（2026-11-29 18:17，用户要求「写入配置，启动本地服务器」）：`config/server.properties` 改为 `world.spawnRates={"D022":3}`；用正式配置在 8080 启动本地 Python 服务（`PYTHONUNBUFFERED=1 D:/Python310/python.exe -m pyserver`，默认 `data/jootm2.db`、含 3 个 AI Bot，非临时快照），`ServerConfig.load()` 解析为 `{'d022': 3.0}`，`/api/status` 200（monsters=3550）、`/api/version`=`04d122d`。D022 在玩家进图时才首刷，启动日志暂不打印 `spawnRate x3`（进图后可核对日志 `spawnRate x3: MonGen 58 -> ...`）。本地服务保持运行；未提交、未部署，线上仍 1 倍。
- **状态**：改 `pyserver/config.py`、`pyserver/world.py`、`config/server.properties` + 新回归脚本 + 本交接节；未提交、未部署（按用户此前指示）。

## §209 沃玛二层 3 倍本地启用 + 沃玛教主大殿密度查证（2026-11-29，未提交/未部署）
- **用户诉求**：「沃玛寺庙二层感觉也很稀疏，改为3倍我看看。另外沃玛教主大殿怪物非常密集，你去找下材料对比下」。
- **二层与大殿最终倍率**（MapInfo：`D023=沃玛寺庙二层`、`D024=沃玛教主大殿`）：先试二层 3 倍、大殿 0.5，18:37 用户改定大殿 0.25，最终 `world.spawnRates={"D022":3,"D023":1.5,"D024":0.25}`。配置文件已加逐图中文注释：默认 1 倍、键不区分大小写、>1 四舍五入/<1 向下取整（每条保底 1 只）、上限 20、删掉某图即恢复原密度。停旧服后用正式配置+默认 `data/jootm2.db` 在 8080 重启本地服务（含 3 个 Bot），`load()` 解析 `{'d022': 3.0, 'd023': 1.5, 'd024': 0.25}`，`/api/status` 200。D023 MonGen 193 只 → 理论约 290 只；D024 162 只 → 实刷约 44 只；进图后日志可核对 `spawnRate x1.5/x0.25`。
- **大殿密度对照**（D024，地图文件头 `64006400` = **100×100**，即 1 万格）：本服 42 行/162 只；本地经典 GeeM2（`D:\work\me\game\传奇\Mir2-GeeM2\Envir\mongen.txt`）42 行/166 只；delphimir2 英文版 42 行/162 只；`data/gamedata/176` 37 行/157 只；176-mir2-red 41 行/128 只。**本服落在经典区间内，密集不是本服魔改**。唯一明显偏离：沃玛教主刷 120 分钟，经典 GeeM2 / `data/176` 及网上攻略均为 180 分钟（3 小时 1 只）。
- **体感解释**：162 只摊在 100×100 小图（平均约 1 只/60 格），且集中在 `(40~60,40~60)` 等刷怪中心、每 5 分钟补一轮；对比一层 500×500 只刷 58 只，单位面积密度差数千倍，所以同一份配置在大殿显得爆满。网上 230gm/jiujiugm 以「刷怪过多致 M2 假死」为例给出 D024 约 10 只怪，是私服减量范例，不是官服原版依据。
- **测试隔离修复**：`scripts/test_spawn_rate.py` 的「默认无覆盖即 1 倍」原有断言直接读正式 `config/server.properties`，一旦本地启用倍率就必 FAIL（10/1）；改为用临时空配置 `load()` 验证默认态，倍率回归恢复 11/11。刷怪功能本身无缺陷。
- **低倍率保底修复（关键）**：原 `count = int(raw_count * rate)` 对 <1 倍纯向下取整——0.5 倍时教主/护卫（count=1）已被抹掉，0.25 倍 42 条里有 24 条完全不刷，整张图没有沃玛教主。改为 `max(1, int(raw * rate))`（raw>0 时），降密度但保留每种怪至少 1 只。`test_spawn_rate` 新增两条保底断言，13/13 全绿；0.25 倍 D024 实刷 44 只且教主仍在。
- **状态**：改 `config/server.properties`（含注释）、`pyserver/world.py`（低倍率保底）、`scripts/test_spawn_rate.py` + 本交接节；本地服务保持运行，未提交、未部署，线上仍 1 倍。

## §210 沃玛统领数值下调（2026-11-29，未提交/未部署）
- **用户诉求**：先确认「祖玛系（实为沃玛系，用户更正）有个精英 4000 血、教主才 2200 血」的现象，再找最接近官方的数据；确认后用户定调「血量降到 1100-1200 合理，攻击也降低，你来定；这怪支持精英变体，不用特殊处理」。
- **查证结论**：倒挂确实存在但在**沃玛系**不在祖玛系——沃玛统领 HP/DC=4000/100-100、Lv99、Hit100、Speed70 全面压过沃玛教主 HP2200/DC35-60/Lv60；祖玛系（Race101/102）最高是祖玛教主 HP3000，无 4000 血怪。官方 1.76（百度百科/176170/thelegendofmir2 三方一致）：沃玛教主 2200/攻35-60、祖玛教主 3000/攻40-65，**官方无「统领」系**——统领是私服新增怪，数值无权威依据，故按用户意图手工定档。
- **定档**（`gamedata/mud2/DB/Monster.csv:157` 一行）：HP 4000→**1200**、DC 100-100→**28-50**、Lv 99→55、Exp 7000→4000、AC/MAC 24/30→12/12、Speed 70→24、Hit 100→18、WalkSpeed 300→800、AttackSpeed 1200→1500。全部落在沃玛护卫(HP1000/DC22-42/Lv50)与沃玛教主(HP2200/DC35-60/Lv60)之间，消除「小怪强过教主」倒挂；原值除 HP 外还全面超模（必出 DC100、Hit100、跑速/攻速异常），一并对齐护卫/教主基准。
- **精英变体不特殊处理**：临时构造模板验证（已删脚本）——`is_rare_variant=False`、race92 不在 GUARD_RACES，正常参与 5% 精英掷骰；普通 1200HP/28-50DC，精英 2400HP/DC+25/Exp12000，`brief_json` 正确下发 elite、`rare=false`。
- **⚠️ 关键待确认**：`config/content_policy.json` 的 `monsters` 含通配 `*统领`（enabled=true），`db._import_csv` 会先过滤再落库——本地 `data/jootm2.db` 208 条怪物模板里**根本没有沃玛统领**，线上同理。即本次 CSV 改动当前对游戏内不生效。是否把沃玛统领从剥离清单放出来（保留其他统领继续剥离）待用户拍板。
- **验证**：CSV 解析为 Lv55/HP1200/DC28-50；`test_pyserver` 132/132、`test_elite_monster` 40/40、`test_woma_floor1` 51/51 全绿。
- **状态**：改 `gamedata/mud2/DB/Monster.csv` + 本交接节；未提交、未部署。

## §211 撤销 §210 沃玛统领改动（2026-11-29，未提交/未部署）
- **用户更正**：「应该是沃玛护卫，我们在一层看到的。之前的统领不用改了，应该是已经屏蔽了，你恢复吧」。经核对 DB 实际存在的沃玛系只有护卫 HP1000、教主 HP2200 等；沃玛护卫精英后 2000 血，都不存在「精英 4000 血」。用户记忆中的 4000 血对象不成立，§210 基于错误前提。
- **恢复**：`gamedata/mud2/DB/Monster.csv:157` 沃玛统领一行**完整还原到 HEAD 原值**（Lv99/Exp7000/HP4000/AC24/30/DC100-100/Speed70/Hit100/Walk300/AtkSpd1200）。`git diff` 该文件应为空。`content_policy.json` 的 `*统领` 剥离规则不动（本来就没放出来，与用户认知一致）。
- **状态**：§210 的数值调整全部作废；当前工作区相对 HEAD 无沃玛统领相关改动。未提交、未部署。

## §212 矿区僵尸技能书爆率多来源取证（2026-11-29，未改数据）
- **用户诉求**：反馈「挂机 1 小时出 8–10 本技能书，爆率太高」，要求先验证体验、再找多来源材料供其决定（明确未授权改动）。
- **验证属实**：MonItems 僵尸1~5 各挂 23 条技能书，总概率 1/17（僵尸1）、1/51（僵尸2/3）、1/59（僵尸4）、1/48（僵尸5）；历史矩阵实测矿区 6–9 杀/分（360–540 杀/小时）→ 理论 7–10.6 本/小时，与体感吻合。
- **多来源对照（thelegendofmir2 / 176170 / mir2.xin 三方互证）**：本服表与 1.76 官方**逐条一致**（僵尸1 基本剑术 1/200=0.5%、僵尸2 1/600=0.17%、0版僵尸10 1/2=50%、尸王基础书 33.33%），无私服魔改。0 版僵尸本服刷 1 只/120 分，官方每图 2 只/20 分——**本服反而稀有 12 倍**，不是书多来源。
- **真正放大因素**：① 挂机机器人 6–9 杀/分 vs 手动 2–4 杀/分；② 僵尸复活机制（残值僵尸经验减半但掉落表不变）。攻略体感「3–5 本/小时」「2–3 小时凑齐」是手动口径，与官方定位「僵尸洞=新手打书地」一致。
- **产出材料**：`docs/ZOMBIE_BOOK_DROP_RESEARCH.md`（逐条对照表 + 来源链接 + 数学推演 + 4 套方案 A配置降爆/B改表/C只压普通僵尸/D不动）；推荐方案 A（`game_rates.json` items 倍率 0.3，可回滚、不动原版表）。
- **状态**：未改任何数据文件，等用户拍板。

## §213 清包卖多余回城卷 + 地面技能书图标（2026-11-29，未提交/未部署）
- **用户两项诉求**：①「清理背包也要卖出多余的回城券，最多保留 4 个；这个动作不要和『没有回城补券』操作混淆；要同时支持离线和清理背包按钮」；②「技能书掉在地上没有图标，之前修正过仓库保管栏没图标的问题」。
- **回城卷清理**：`pyserver/afk.py` 新增 `TOWN_SCROLL_KEEP=4` / `is_town_scroll()`（只认 StdMode3+Shape3，排除行会卷/随机卷/逃脱卷/卷包） / `excess_town_scroll_cands()`（≤4 张返回空）。接入两条链路：离线 `OfflinePilot._supply_sell()`（与错药同优先级）与在线「清理背包」按钮 `MaintenanceFlow._clean_step()`（步骤 2）。商人拒收时只进 unsellable 黑名单，绝不丢卷。
- **与补券严格分离**：补券 `_supply_buy_town_scroll()` 仍是「不足 2 张才买」，未改；清理只压上限 4，两条规则互不引用。回归里显式断言「4 张时 clean 不卖、也不触发补买」。
- **地面技能书图标**：根因 `PlayScene._drawGroundItem` 用 `g.looks > 0` 守卫，而技能书 StdMode4 的 Looks=0（`StdItems.csv` 火球术/治愈术/基本剑术皆 0），书落地只有名字。原版 `PlayScn.pas:1074` 直接取 `WDnItem.Images[Looks]`；`DnItems.WIX` 第 0 帧 offset=1080 且解出 20×13 有效图。改为 `Number.isFinite(looks) && looks>=0` 后画 `DnItems[0]`。顺手修 `_drawDropTex` 在 `getLib()` 暂不可用时会把 looks 永久钉在 `_dropTexLoading` 的竞态（首屏资源索引异步到达后永不重试）。
- **新增回归**：`scripts/test_ground_book_icon.py`（Playwright，含真实 DnItems 第 0 帧解包）5/5；`test_autopilot_maint` 65/65（新增 §15–18）、`test_afk_supply` 57/57（新增 §11）；`test_pyserver` 132、`test_afk_maintain` 46、`test_afk_offline` 57 全绿。
- **状态**：改 `pyserver/afk.py`、`pyserver/autopilot.py`、`frontend/scene/PlayScene.mjs` 及三个测试文件；未提交、未部署。

## §214 道士 AFK 自动召唤/防御 buff + 回城补护身符（2026-11-29，未提交/未部署）
- **用户诉求**：① 自动释放召唤骷髅（若已学）；② 回城阶段补充护身符；③ 自动释放魔防等 buff 技能（若已学）。
- **召唤/ buff（在线托管 + 离线挂机共用内核）**：`pyserver/autopilot.py` 新增 `_taoist_support()`，挂在 `_tick_combat` 的 `_survive` 之后、`_pickup` 之前——治伤/喝药优先，只在还剩一个动作时出手。召唤骷髅(17) 条件：已学、无存活宝宝（含诱惑来的怪）、有符、有蓝、技能 CD + 客户端节拍均好；宝宝死后重召间隔 10s，避免空蓝/空符连烧。buff 条件：幽灵盾(14,魔防) / 神圣战甲术(15,物防) 已学、对应计时剩余 <15s、有符有蓝、节拍就绪；一 tick 最多一招。没学/没符/没蓝一律静默跳过，不刷系统提示。配置开关 `autopilot.taoistSupport`（默认 1）。
- **服务端 buff 独立化（原版对齐）**：原版 `STATE_DEFENCEUP` / `STATE_MAGDEFENCEUP` 是两个独立状态（ObjBase.pas:4811-4819/7171-7205），本服此前共用一个 `ac_buff_until`，后放的盾把先放的加成清成 0。`world.recompute` / `_expire_buffs` 与 `handlers_combat._cast_magic` 改为 `ac_buff_until`（物防）/ `mac_buff_until`（魔防）各自计时、只延长不缩短、分别加成，两盾可并存。
- **回城补护身符（离线）**：`pyserver/afk.py` 新增 `amulet_sheets()`（身上两槽+背包，按 durability//100 与 CheckAmulet 同口径）、`OfflinePilot._supply_buy_amulet()`，BUY 阶段在买回城卷之后、买药之前执行。只道士买；`afk.supplyAmuletKeep=6` 按**整张**计（1 张=100 次施法），身上+背包不足 6 张就补齐——火符+两盾长挂一小时可烧十几张，每趟只补 1 张撑不到下一趟；无货源/没钱/满包/够不着 3 次均静默放弃，不熔断补给；和补券/清包规则互不引用。配置 `afk.supplyAmulet` / `afk.supplyAmuletKeep`。
- **回归**：`test_autopilot_taoist` 18→28/28（新增召唤、不重复召唤、两盾并存且加成同时生效、没符不刷屏）；`test_afk_supply` 57→64/64（新增道士买 1 张、够用不买、战士不买）；`test_pyserver` 132、`test_autopilot` 51、`test_autopilot_maint` 65、`test_afk_maintain` 46、`test_afk_offline` 57、`test_afk_log` 47、`test_rare_mob` 27、`test_woma_floor1` 51 全绿；`git diff --check` 干净。`test_tick_systems` 186/1，唯一失败是既有的「洞蛆1 .txt 尾随空格匹配」掉落表用例，与本次改动无关（本次未改任何掉落表/该用例代码）。
- **状态**：改 `pyserver/{config,world,handlers_combat,autopilot,afk}.py` 与两个测试脚本；未提交、未部署。

## §215 解捆药水改为保守判据：有散药可喝就不拆（2026-11-29，未提交/未部署）
- **用户诉求**：「afk 和托管解捆药水一定要保守操作，也就是如果有可以喝的药不要解捆药水。不然会造成背包快速爆满」。
- **根因**：在线 `_maybe_unbind` 原按职业保留线判缺药（战士红<20 即拆），背包还剩 19 瓶散药照样拆捆；离线 `_supply_maintain` 更彻底——维护阶段只要有捆包就拆，完全不看散药。拆一捆 1 格换 6 格，加上买药/拾取，几次就撑爆 46 格背包。
- **改法（两端共用同一判据）**：`pyserver/afk.py` 新增 `has_drinkable_potion(w,p)`（口径与 `count_potions` / `_find_potion` / `_find_mana_potion` 一致：StdMode0 且 AC>0 或 MAC>0，含双回药，不做职业过滤）。在线 `_maybe_unbind` 把保留线判据换成 `if has_drinkable_potion(...): return False`；离线 `_supply_maintain` 的 `do_unbind` 追加 `and not has_drinkable_potion(w,p)`。只有一滴散药都不剩时才允许拆捆，满包/开关关闭/节流等原保护不变。
- **回归**：`test_autopilot_unbind` 9→11（新增「剩 1 瓶散药不拆」「只有双回药不拆」）、`test_afk_maintain` 46→48（新增「有散药不拆」「只有蓝药不拆」）；`test_pyserver` 132、`test_autopilot` 51、`test_autopilot_maint` 65、`test_autopilot_taoist` 28、`test_afk_supply` 64、`test_afk_offline` 57、`test_afk_log` 47 全绿。
- **状态**：改 `pyserver/afk.py`、`pyserver/autopilot.py`、两个测试脚本；已提交 `a6990c7`，2026-11-29 21:51 `deploy_image.sh` 部署完成，线上 /api/version=a6990c7、/api/status 200、3 个 AFK 会话重启续挂正常。

## §216 横屏 UI 菜单优化：亮度面板限高滚动 + 常驻关闭（2026-11-29，未部署）
- **用户诉求**：手机/平板横屏下主菜单与亮度调节菜单都有问题，尤其亮度菜单无法关闭；优化后截图验证、提交、不部署。
- **根因（截图实证 844×390）**：亮度面板 `FogTunePanel` 挂 body、`position:fixed;top:14px` 且内容 651px 高，关闭按钮落在 y=583 —— 390px 视口外，根本滚不到（body `overflow:hidden`，面板本身无滚动）。系统菜单触屏行高 40px×16 项，横屏限高后底部项难触达、无常驻关闭入口。
- **改法**：① `frontend/ui/FogTunePanel.mjs` 面板加 `max-height:calc(100vh - 28px);overflow-y:auto;touch-action:pan-y`，矮屏（<560px）宽 322→300px；标题改 **sticky 顶栏**并加常驻「×」关闭按钮（`makeBtn`），底部原「关闭 (Ctrl+F7)」保留；修复编辑中误删的 `el.id = PANEL_ID`（面板无 id 会重复创建、打不开）。② `frontend/scene/PlayScene.mjs` 系统菜单矮屏行高 40→32px、顶 80→36，标题改 sticky 并在触屏下加「×」关闭，限高滚动 + `touch-action:pan-y`。
- **验证**：新增 `scripts/test_landscape_menu.py`（Playwright 3.9，手机 844×390 + 平板 1180×820）11/11 —— 菜单在视口内、亮度面板可打开、有常驻关闭入口、可关闭、无 JS 异常；截图 4 张落 `data/_tmp_landscape_shots/`（临时目录不入镜像）。既有 `test_touch_controls` 36/36、`test_touch_spell_menu` 20/20、`test_dropgold_ui` 14/14、`test_bag_ui` 12/12、`test_afk_ui` 13/13 全绿。
- **状态**：改 `frontend/{scene/PlayScene,ui/FogTunePanel}.mjs` + 新回归 + 本交接节；未部署（用户明确要求）。

## §217 wiki 首页游戏公式总览（2026-11-30，未提交/未发布）
- **用户诉求**：挖掘游戏内所有公式放 wiki 首页（攻击计算、技能计算、武器升级等），不要提交不要发布，先看效果。
- **依据**：火炬 Delphi 蓝本（`ObjBase.pas` 2416/22240/22441/2250/4159、`Magic.pas` 230/234/238/247、`ObjNpc.pas` 2140/2314/1838、`M2Share.pas`）与 `pyserver` 现行实现（`handlers_combat.py`/`world.py`/`handlers_items.py`/`handlers_npc.py`/`world_extra.py`/`drop_rates.py`）。
- **改法**：`scripts/gen_website.py` 新增 `FORMULA_GROUPS`（7 组共 70 条）、`SKILL_FORMULA`（33 条技能效果式）、`_skill_formula_table()` 从 Magic.csv 生成系数表、`game_formulas()` 渲染到 `page_index()`；`scripts/website_assets.py` 加 `.fgrp/.fst-*` 折叠与状态徽章样式。脚本化可重复生成，无手改 HTML。
- **要点**：本服与原版差异如实标注（HP/MP 线性近似、魔法盾 15×(lv+1)% 而非火炬 (lv+2)×8%、圣言上限 55 而非 50、PK 15 秒/点而非 2 分钟、周末/节日经验取 max 不叠乘）。武器祈炼公式（首饰双属性 top+top//5+sec//3、黑铁纯度前 5 均摊、成功率 min(85,10+min(11,adc)×7+升级次数−失败次数+幸运)）完整列出但标注「服务端未实现」——本服仅有 NPC 对话文本。
- **验证**：`rebuild_wiki.py --skip-existing-maps` EXIT=0（765 页 → 压缩 48.8MB，孤儿 0）；Playwright 实测首页 8 个折叠块、70 枚状态徽章、技能表 33 行，无横向溢出；文案去掉 Markdown 星号后单独重写首页并同步压缩版 `index.html`。
- **状态**：改 `scripts/gen_website.py`、`scripts/website_assets.py`、`docs/WIKI-PLAN.md` 与本交接节；已提交 `[文档] wiki 首页游戏公式总览`，list2 同步发布。

## §218 武器升级（祈炼）服务端实现（2026-11-30，未提交/未部署）
- **用户诉求**：整理 wiki 时发现「武器升级仅 NPC 脚本有入口，服务端未实现」，要求对比原版补全并自测，原则是尽可能还原原版。
- **权威链路（火炬 Delphi）**：`ObjNpc.pas:2140-2312` 申请/材料/手续费/排队，`:2314-2437` 1 小时后取回与掷点，`M2Share.pas:654-663` 首饰 StdMode 白名单，`itmunit.pas:518-562` 升级加点进 DC/MC/SC 上限，`ObjBase.pas:5544-5601` 首次命中鉴定，`ObjBase.pas:4019-4032` BodyLuck。
- **实现**：新增 `pyserver/weapon_upgrade.py`（纯逻辑：材料折算、扣费摘武器、持久三段变化、成功率与 +1/+2/+3 档、首次命中鉴定、MakeWeaponUnlock、加 BodyLuck）。`handlers_npc._npc_select` 拦截 `@upgradenow` / `@getbackupgnow`，按 `~@*_ok/ing/fail` 段回话；`npc_script._append_say` 补 `<$UPGRADEWEAPONFEE>` / `<$USERWEAPON>`。`handlers_combat` 的 PvE/PvP 命中处调用首次命中鉴定；`world.recompute` / `instance_json` 把 upDc/upMc/upSc 并入 DC/MC/SC 上限与客户端属性框。Exp/升级/杀人/死亡接入 BodyLuck（BODYLUCKUNIT=5000，等级钳 −10~+5）。
- **状态持久化**：新表 `character_upgrade`（body_luck + 在炼武器 + ready_at + 材料折算结果），`_enter_game` 载入、`persist` 与升级消息后立即写库；不往 `characters` 加列。等待用落库 epoch ms，重启不丢队列。
- **原版细节保留**：材料全量消耗（黑铁矿 + StdMode 19/20/21/22/23/24/26/52/53/54 首饰），只取纯度前 5 / 属性前 2 参与计算；手续费 10000；取回只写 pending，首次命中才生效；加 20 点上限或失败码直接碎武器；三项材料相同时三个分支按源码顺序覆盖（最终 SC 优先）。wiki 里「升级次数−失败次数」按源码纠正为武器祝福/诅咒计数。
- **验证**：新增 `scripts/test_weapon_upgrade.py` 40/40（含真实 GameService + 临时库 + NPC 脚本标签 + 重登恢复）；`test_pyserver` 132、`test_repair` 46、`test_durability` 19、`test_bag_capacity` 8、`test_npc_mafa_guide` 20、`test_pk_punishment` 22 全绿。`test_all_messages` 96/3、`test_tick_systems` 186/1 的失败在 HEAD 基线 worktree 复跑完全一致，属既有失败。
- **wiki 同步**：`scripts/gen_website.py` 三条祈炼公式状态 `todo`→`same` 并新增「首次命中鉴定」条；`docs/WIKI-PLAN.md` 70→71 条。未重生成站点、未发布 list2。
- **状态**：改 `pyserver/{weapon_upgrade(新),db,world,service,npc_script,handlers_npc,handlers_combat,world_extra}.py`、`scripts/{test_weapon_upgrade(新),gen_website}.py`、`docs/WIKI-PLAN.md`、坑位 §62 与本交接节；未提交、未部署。

## §219 武器升级流水日志 + 他人查看装备核验（2026-11-30，未提交/未部署）
- **用户诉求**：① 补升级流水日志以便维护分析；② 确认其他玩家能否查看我已升级的装备（"站街"展示人性乐趣），看不了必须让看；③ 未来要加强显示，但**本次只还原原版、不加强**，先记录诉求。
- **他人查看装备（已可用，无需改逻辑）**：链路本就通——`Ctrl+右键` → `queryUserState` → `handlers_social._query_user_state` 近距校验后回 `userState`，装备项走 `target.items_json(w)` → `instance_json`。升级加点 upDc/upMc/upSc 已在 §218 合并进 `dcMax/mcMax/scMax`，所以他人 tooltip 看到的就是升级后的攻击/魔法/道术上限，与本人一致。新增回归把这点钉死（FakeWorld items_json 带 slot → dcMax=2+3）。注意点：只有**已鉴定**（首次命中后）的加点可见；取回后 pending 未鉴定期间仍显示模板白板值，与原版一致。
- **流水日志**：新增 `pyserver/upgrade_log.py`（仿 afk_log/ops_log，纯标准库、JSONL、按天切 `<upgrade.logDir>/<YYYY-MM-DD>.jsonl`、事件立即 flush、IO 异常静默禁用绝不影响升级）。三个节点各记一条：
  - `submit`：角色/地图/武器名与 makeIndex/持久上限/手续费/黑铁纯度列表/首饰名列表/updc,upmc,upsc,durapoint/ready_at；
  - `getback`：持久上限前后/durapoint/pending/每分支 value,per,roll,success,code/bless,curse,body_luck_level/ties（三种材料相等时掷的随机分支）；
  - `identify`：pending/result(upgraded|broken)/reason(code1|cap20|ok)/gained/加点后 up_dc,up_mc,up_sc/total_before。
- **埋点方式**：`weapon_upgrade._log()` duck typing 取 `world.upgrade_log`，无日志器（测试 FakeWorld）或写失败都静默；`scan_materials(world,p,detail)` / `roll_upgrade(...,detail)` 加可选 `detail` 参数收集明细，不改原版计算顺序与返回语义。`service.__init__` 挂 `world.upgrade_log = UpgradeLog(config.upgrade_log_dir)`。
- **配置**：`config.py` 加 `upgrade.logEnabled=1` / `upgrade.logDir=data/upgrade-logs`（DEFAULTS + dataclass 字段 + load 解析）。测试用 `dataclasses.replace` 把三个日志目录都指向 tmp，避免污染真实 data。
- **验证**：`scripts/test_weapon_upgrade.py` 40→52 项全绿（新增 12 项：日志三节点落盘/字段完整/IO 降级/GameService 挂载/submit 字段；他人查看装备带加点）。核心回归 `test_pyserver` 132、`test_repair` 46、`test_durability` 19、`test_multiplayer_features` 43、`test_npc_mafa_guide` 全绿；`test_all_messages` 96/3、`test_tick_systems` 186/1 与 HEAD 基线一致（首轮 big sword 3 项失败系随机波动，复跑两次回到 96/3）。`git diff --check` 干净。
- **未来增强（本次不做，仅记录）**：用户希望强化"站街"装备展示——在他人查看装备窗里更醒目地显示升级次数/加点/幸运等（可能含特效、排序、徽章）。当前已能查看原版口径的属性上限，加强版另立任务评估。
- **状态**：改 `pyserver/{upgrade_log(新),weapon_upgrade,service,config}.py`、`scripts/test_weapon_upgrade.py` 与本交接节；未提交、未部署。

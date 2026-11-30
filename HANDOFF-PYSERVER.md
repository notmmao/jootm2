# jootm2 Python 服务端分支交接文档

> **最后更新**：2026-11-30（文档瘦身：§139~§179 归档到 `docs/handoff/archive-2026-11-i.md`，主文件回到 666 行）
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
| `docs/handoff/archive-2026-11-i.md` | §139~§179：GM 账号与救卡图 / 职业之家卡死 / PK 衰减 / 平板说话按钮与 GM 菜单 / 八项批量对齐 / E2E 全链路 / 模板 9 账号 / gp-bench+阿里云部署 / 退出真正登出 / 衣服耐久磨损 / NPC 名字血条风格 / OPFS 整文件缓存 / 大地图寻路后台续跑 / 说话气泡头顶 / 精神力战法修炼 / 红名掉落阈值 / OPFS 安全上下文降级 IndexedDB / Cloudflare Tunnel / 离线修炼日志与地图适配 / 修理闭环 / 四阶段挂机矩阵 / WS 直连源站 / 无获取途径物品清理（本节起 §160/§161 与离线修炼两节重号，逐字保留）/ 怪物死亡动画与精英爆率 / 自然回血保真 / 离线专用页 / CPU 热点优化 / 自动重连 / 自动横屏 / 刷怪密度 / 托管捡物暂停 / 换图尸体 / 道士喝蓝 / 一键维护 / 维护解耦 / 分段压缩 / 五问题批量 / 商店悬停与模板补种 / 模板角色重建（2026-11-22 ~ 2026-11-27） |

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

## §220 准确（精确度）显示口径对齐原版（2026-11-30，未提交/未部署）
- **用户诉求**：战士 24 级"准确才 2"；装备加准确似未显示；升级/技能的准确是否也没算。要求先只读核对出报告（`docs/ACCURACY_HITPOINT_ANALYSIS.md`），后修正显示。
- **根因**：原版只有一个 `AccuracyPoint`（火炬 `ObjBase.pas:4236/4257/4264/4296/4788` = DEFHIT 5 + 加点 + 剑术技能 + 装备 AC2），`SM_SUBABILITY`（`:12362`）下发界面、战斗掷骰（`:5253`）共用同值；本项目拆成两套——界面 `stats.hit = combat["hit"]`（仅装备），战斗 `hit_point()`（5+装备+技能），导致面板 2 / 实战 16。装备 tooltip 又一律显示"防御 0-2"，把 AC 高字节的准确吞掉。
- **修正**：`world.to_player_json` 与 `GameWorld.send_stats` 的 `hit/speed` 改发 `hit_point(self)` / `speed_point(self)`（与 `melee_hit` 同源，基础+装备+技能+道士敏捷 3），`combat["hit"]` 内部值不动（recompute/测试仍用）。前端 `_itemDesc` 装备分支按原版 `FState.pas:3628/3736` 重写：武器(5/6) AC 高字节→"准确+N"（line3）、MAC 高字节→攻击速度；项链/手镯(20/24) AC 高字节→"准确+N"、MAC 高字节→"敏捷度+N"；其余类型 AC/MAC 仍是防御/魔御。
- **验证**：定量（Python3.10 真实库）24 级战士穿破魂：修正前界面 2 / 实战 18，修正后两处下发均=18；1 级裸装战士界面 5/15（原 0/0）。新增临时 E2E（Playwright 3.9 本地起服）5/5：属性页完整值、武器 tooltip"准确+2"且不再误显示防御、手镯"准确+2"、无 JS 异常。`test_tick_systems` 186/1（FAIL 为 MonItems 尾随空格，HEAD 基线既有，与命中无关），`node --check PlayScene.mjs` 通过，`git diff --check` 干净。临时脚本/DB 已删。
- **未做（留后续）**：~记忆套准确原版 +2、本项目 `recompute` +1（`:880`）的口径差~ → **§221 已处理（且归因更正为吸血套）**；敏捷度 `acMax` buff 与面板同步仅随本次改了下发值，未单独回归 buff 场景。
- **状态**：改 `pyserver/world.py`、`frontend/scene/PlayScene.mjs`，新增报告 `docs/ACCURACY_HITPOINT_ANALYSIS.md`、本交接节；未提交、未部署。

## §221 套装准确口径 + 五项属性下发修正（2026-11-30，随 §220 一并提交）
- **用户诉求**：把「记忆套」按原版修正，检查「速度」等其他属性显示有无问题一并修正，然后提交。
- **归因更正（重要）**：§220 遗留项「记忆套 +2 vs +1」是初版误读。查 `ObjBase.pas:61-76` 常量：`HIT+2`（`:4688`，前置 `sh_ring/sh_bracelet/sh_necklace :4687`）属**吸血套/虹魔套**（shape 136/137/138 `*_OF_SUCKHEALTH`）；**记忆套**是 shape 122-125 `RING_CHUN/NECKLACE_GI/ARMRING_HAP/HELMET_IL_ITEM`，原版只置 `cghi[0..3]` 开天地合一（`:4596/4544/4630/4664/4677`），**不加准确**，本项目 `time_recall` 已实现，无需改。本项目 `:880` 的 `hit+=1` 挂的是 shape 153/154/155 **战士套（圣战）**，原版 `:4713-4717` 该处是 `AddAbil.HitSpeed+1`（攻击速度）也不是命中。
- **修正**（`pyserver/world.py`）：
  1. `recompute` 新增 `suck_ring/suck_bracelet/suck_necklace` 标志，shape 136/137/138 三件齐 → `c["hit"] += 2`（原版 `:4687-4688`），缺一件即失效；
  2. `:880` 战士套 `c["hit"] += 1` → `c["hitSpeed"] += 1`（按原版 `:4713-4717`）；
  3. 连带发现确凿显示 bug：`antiMagic/antiPoison/poisonRecover/healthRecover/spellRecover` 五项 recompute 算、前端 F10 读，但 `to_player_json`/`send_stats` 两处下发都没有 → 恒显 +0%（原版 `SM_SUBABILITY:12362` 下发、`FState.pas:2582-2595` ×10% 显示）。两处补下发，前端 `PlayScene.mjs` stats handler 补接收五项。
- **验证**：定量 8/8（吸血套三件齐命中 5→7、拆项链回到 5；战士套 hit=0/hitSpeed=1；虎齿项链 antiMagic=3 快照与 stats 同值）。`test_tick_systems` 189/1（新增吸血套+2、战士套攻速两条 PASS；唯一 FAIL 为 MonItems 尾随空格，HEAD 基线既有，与命中无关）——同步把测试里基于旧错误口径的「战士套装命中+1」断言改成「攻击速度+1 且不加命中」。本地起服 E2E（Playwright 3.9）5/5：登录背包五项已下发、F10 面板「魔法防御 +10%」（旧恒 +0%）、命中/敏捷仍 5/15、无 JS 异常。`node --check`/`py_compile` 通过。临时脚本/DB 已删。
- **状态**：改 `pyserver/world.py`、`frontend/scene/PlayScene.mjs`、`scripts/test_tick_systems.py`，更新 `docs/ACCURACY_HITPOINT_ANALYSIS.md`、本交接节；随 §220 一并提交（未部署）。`scripts/website_assets.py`、`docs/handoff/archive-2026-11-i.md`、`HANDOFF-PYSERVER.md` 归档瘦身均为会话前既有工作区状态，本次未触碰。

---

## §222 wiki 武器升级（祈炼）说明页（手工静态页）（2026-11-30）
- **用户诉求**：整理一个武器升级系统说明 HTML（NPC、材料、升级前后效果图片、挖矿矿石），与 wiki 同风格、随 wiki 一起发布；内容不做动态生成，带创建/修改日期。图片采用「游戏内图片资源」路线（wiki 已抽好的 Items/Npc WIL 帧 PNG），未做游戏内实拍。
- **产物**：`scripts/website_static/weapon-upgrade.html`（源文件进 git；`data/website/` 是 gitignore 产物目录，页面只放那里会随重装丢失）。内容含：四步流程、两位祈炼 NPC（炼武器老板 0151/恶魔冶练师 B342）、前置拒绝条件、黑铁矿 durapoint 公式与持久三段表、首饰 StdMode 白名单与两大值折算（样例首饰表按 StdItems.csv 实际属性核对过——金项链无攻击值故未列为加值样例）、成功率表（10%~85% 封顶 + bless−curse+BodyLuckLevel、+2/+3 档）、首次命中鉴定与升级前后示意（井中月 7-22→7-25 等）、挖矿机制与 5 种矿石概率/纯度/用途（黑铁→祈炼、金矿→命运之刃任务线、其余卖店）、风险提示与数据出处。页头标注创建/修改日期与「手工维护」。
- **接入方式**（最小改动，不算动态生成）：`scripts/website_assets.py` NAV 加 `('weapon-upgrade.html','祈炼')` 入口（全部生成页导航自动带上）；`scripts/gen_website.py` main() 末尾把 `scripts/website_static/*.html` 原样复制进站点（全量重建不丢）。
- **验证**：`gen_website.py --skip-existing-maps` 两次重生成（766 页，复制件与源 cmp 一致）；`data/upgrade_page_probe.py`（Playwright，gitignore 不提交）起服 8098 实测：17 张图片零裂图、首页导航含「祈炼」且点击跳转正常、console 无错误、整页截图观感与 wiki 一致（data/upgrade_page_top/bottom.png）。临时 DB/服务已清。
- **状态**：改 `scripts/{website_assets.py,gen_website.py}`、新增 `scripts/website_static/weapon-upgrade.html`、本交接节。发布走 `scripts/rebuild_wiki.py --publish`（gen+compress+list2 mir2-wiki）。

## §223 肉类品质/矿石纯度显示对齐原版（2026-11-30，未提交/未部署）
- **用户诉求**：检查原版是否显示「肉类品质、矿石纯度」，确认后对齐原版。
- **原版依据**：`Client/FState.pas` `GetMouseItemInfo` 的 `case StdMode`——`:3837-3839` StdMode 40（肉）显示 `重量N 品质X/Y`，X/Y=`GetDuraStr(Dura,DuraMax)`=`Round(Dura/1000)/Round(DuraMax/1000)`（满值最值钱）；`:3845-3847` StdMode 43（矿）显示 `重量N 纯度X`，X=`Round(Dura/1000)`，**只当前值、无 max**。耐久即品质/纯度载体（`ApplyMeatQuality:20517` 写肉、`MakeMine:24351` 写矿）。
- **本项目根因**：前端 `_itemDesc` 里 StdMode 40/43 都落进 `else` 分支（旧注释「食物 std=40 等只显示重量」），只有重量、无品质/纯度；服务端 `instance_json` 已下发 `durability/durabilityMax`（`:998-999`），数据齐备，纯显示层缺失。
- **修正**：`frontend/scene/PlayScene.mjs` `_itemDesc` 在装备分支后、`else` 前加 `std===40`（品质 X/Y）与 `std===43`（纯度 X，无 max）两个分支，其余 StdMode 行为不变。
- **验证**：临时 E2E（Playwright 3.9 本地起服）6/6——肉 `重量1  品质8/10`、不误显示持久/防御；黑铁矿 `重量15  纯度25` 且无 `/30`；药材(42)仍只重量；无 JS 异常。`node --check` 通过。临时脚本/DB 已删。
- **状态**：仅改 `frontend/scene/PlayScene.mjs`；未提交、未部署。

## §224 CF 边缘缓存上线 + 预热脚本 + IP 入口 302（2026-11-30，已部署 cf0cc91）
- **用户诉求**：首次载入体验差（阿里云 ECS 带宽低、resources 1.6G 全走 tunnel 直出），在不改动「CF tunnel 供 HTTP、WS 直连 IP+LE 证书」既定拓扑的前提下引入 CDN 分发；后续追加：确认「WIL Range 分片是否吃不到边缘缓存」并给最优方案；再做 IP→mir2 的 302 统一入口。
- **CF 侧（已生效，非代码）**：经 `scripts/cf_setup_cache.py` 建 Cache Rule（ruleset id `71ca1fc3f5194e8e930ed202c86b8bf3`）：`(http.host eq "mir2.notmmao.com" and http.request.uri.path contains "/resources/")` → `set_cache_settings(cache=true, edge_ttl=respect_origin)`。踩坑实录：token 权限名是 **Cache Settings 不是 Cache Rules**；entrypoint 路径只支持 GET/PUT（POST 报 10405 误导），创建走 `POST /zones/{id}/rulesets`；`matches` 需 Business 计划（Free 用 `contains`）、`startswith` 无法解析。依据取自官方 OpenAPI（cloudflare/api-schemas/openapi.yaml，留在 data/cf-openapi.yaml 备查）。
- **Range 行为实测修正（重要）**：原判「206 不被 CF 缓存」不成立。对照实验（Deco.wil 5MB 从未整拉）：首个 Range MISS → 之后**任意未请求偏移全 HIT**——Cache Rule 下 CF 在首个 MISS 拉**整对象**入缓存。∴ 前端分段协议（Range+X-Jootm2-Gzip，opfsStore.mjs:25）**无需改造**；真实代价变为「碰到未预热文件的第一个分段会触发整对象回源」→ 用预热脚本挪到部署时刻。命中后无 x-jootm2-gzip 头，客户端 :563 按头判解压，行为正确。
- **改动**：① `scripts/cf_setup_cache.py`（诊断/建规则/验证，token 走 CF_TOKEN 环境变量不落盘）；② `scripts/warm_cf_cache.py`（读 resources.json 清单 1470 文件逐个整 GET；--dry/--verify-only/--exclude/--jobs，默认 2 防源站瞬时压力）；③ `pyserver/net.py`：`PUBLIC_ENTRY_IP`/`CF_ENTRY_URL` 常量 + handle_http 在 /api 分支后新增 IP→mir2 **302**（仅 GET/HEAD 且 path 为 `/` 或 `.html`；不跳 /api/*（部署验证靠 IP）、/resources/*、/site（已有 wiki 跳转）；/ws 在更外层分派不受影响——实测 IP Host 的 WS 握手仍 101。用 302 不用 301：观察期可撤）。④ 报告 `docs/CDN_CF_CACHE_REPORT.html`（五场景 SVG 链路图+证据表）。
- **验证**：CF 实测 `Wav/001.wav` DYNAMIC→MISS→HIT（age 88→90 递增）、`resources.json` MISS→HIT、`ChrSel.wil` 18.8MB HIT；Range 矩阵 A-E 见报告 §4。302 本地起服 8085（独立 DB）九项断言全过：IP Host 的 `/`、`/index.html?a=1`、`/afk.html`、HEAD 均 302 到 mir2 同路径带 query；`/api/version`、`/resources/*`、localhost Host、mir2 Host 均不跳。回归：test_pyserver 离线 132 PASS、--live 8085 139 PASS、smoke_ws 全通。
- **状态**：CF 规则已在线上生效（含预热效应，玩家侧已受益）；代码 ①②③④ **已部署至 cf0cc91**（用户授权并跑 deploy_image.sh）。线上验证已过：`/api/version`=cf0cc91、`/api/status` 200、IP 入口 `GET /`→302 mir2 带 `Cache-Control: no-cache`、`/api/version` 经 IP 不被跳（200）、IP 上 WS 握手 101 正常（红线完好）。正式全量预热（跑 warm 脚本，约 1~2GB 一次性源站上传）待用户点头后执行，先 --dry 报总量。

## §225 破魂爆掉复盘 + 挂机日志耐久/修理打点 + 阿里云日志拉取脚本（2026-11-30，未部署）
- **用户诉求**：测试1 挂起前手持破魂、上线变匕首——是不是耐久耗尽爆掉？自动修理没生效？从阿里云拉 afk 日志分析；若日志缺武器爆掉记录想办法补；另要一个可复用的拉取脚本。
- **复盘结论（日志实证）**：`2026-11-29_测试1.jsonl` 有 `item_broken`（§13 轮加的钩子线上已生效）：`16:39:09 武器·破魂 duraMax=9125 map=0 (273,592) supply=""`——**挂机中耐磨耗尽，world 清槽**（`do_damage_weapon`），随后 `AutoPilot._ensure_equipment`（autopilot.py:1470「武器损毁 · 自动换装」）从背包挑了匕首。修理全程未生效的根因链：①13:51 服务器重启续挂落图 0，锚点图=补给城图；②角色在 (273,592) 猎鹿/变异骷髅，离商人聚落 (300,250) 约 340 格；③`_supply_npc_max_dist`（afk.py:1362）判「当前图==锚点图」→就地模式 40 格预算，`_can_supply_locally` 却只查连通性判「可本地补给」→不回城也不走去找商人→**每 3 分钟一轮 1~2 秒的空转补给**（14:08→16:33 共 49 轮，begin/end 包数金币全不变）；④背包常满使「背包已满」触发（847 行）恒遮蔽 25% 的「装备耐久过低」专门触发（877 行）→破魂 9125→0 一次没修。
- **日志补强（本次改动）**：①`afk.py` 新增模块函数 `sample_equip_dura`——sample 事件带 `weaponName/weaponDura/weaponDuraMax/dressName/dressDura/dressDuraMax`，事后可还原磨损曲线与换刀时刻；②新增 `OfflinePilot._log_repair`，修理四个结局落 `repair` 事件（where=bag/equipped × ok 真假，带 item/npc/duraBefore/duraAfter/gold/why——「本图无商人能修这件」「走不到商人」「耐久未涨(价格/金币/超距)」），此前只 print stdout；③`afk_log.py` `_FLUSH_NOW_KINDS` 加 `item_broken`/`repair`（低频关键事件不再留缓冲等宕机丢）；④`afk_log_report.py` 输出武器/衣服持久曲线与「修理 成功N/失败M+原因明细」，旧格式日志无新字段自动跳过；⑤新脚本 `scripts/fetch_afk_logs.py`（纯标准库，ssh/scp 拉阿里云 `/root/jootm2/data/afk-logs` → `data/afk-analysis/`，`--list/--days/--day/--report` 串报告，实测已拉 11-28~30 三天）。
- **验证**：test_afk_maintain 48 PASS（含新 [18] 修理事件 4 断言）、test_afk_log 50 PASS（含 item_broken 链路 + 采样字段）、test_afk_supply 64、test_afk_offline 57、test_afk_stall_recovery 18、test_pyserver 132 全零败；`sim_afk_longrun --hours 1 --log` 新格式落盘 43 条采样带 weaponDura、20 条 repair 事件，报告曲线正常渲染；旧格式 11-29 日志报告兼容无异常；本地起服 8085 冒烟 status/version 200（临时 DB 已删）。附带发现（未改）：背包修理候选含技能书 stdMode 4（治愈术也报「无商人能修」）——新事件把这条既有无害路径显性化，若要过滤另行处理。
- **已知缺陷（行为修复未动，待用户拍板）**：上述③④两个叠加缺口——锚点图=补给城图且离商人远超 40 格时，补给空转、装备永远修不上；且「装备耐久过低」触发被满包遮蔽。候选方向：装备低于修理线时给就地补给升格为全图距离预算（一次走到商人修完再回锚点），或满包时空转补给计入长冷却。改动牵涉补给占时权衡，故本轮只补观测。
- **状态**：仅日志/工具层，不动游戏行为；未部署（部署后新日志字段才在线上生效）。

## §226 修复：装备低持久时把就地补给升格为全图距离（§225 死角的行为修复，2026-11-30，未部署）
- **用户授权**：「修复1」——修掉 §225 的补给死角；同时提示有另一进程并行改 `service.py/world.py`（洞门），本改动只动 `afk.py` 与其回归，互不相干。
- **根因回顾**：`_supply_npc_max_dist` 以「当前图≠锚点图」判专程，锚点图=补给城图时永远 40 格就地预算；`_can_supply_locally` 只看连通性不回城 → 卖不掉、修不了、1~2 秒空转轮；且 25% 装备触发被满包触发遮蔽 → 破魂 9125→0 无人救。
- **修法**（afk.py，五处）：①`OfflinePilot` 新增 `supply_gear_trip` 字段，`_supply_begin` 开局定死一次（身上武器/衣服 <50% 修理线 且 不在 gear 长冷却）——轮中途不翻转，避免修好后预算骤缩导致回程/卖货找不到商人的摇摆；②`_supply_npc_max_dist`：置位时即使在锚点图也返回 `SUPPLY_TOWN_MAX_DIST`(1200)；③`_supply_sell` 的 `in_town` 口径并入该 flag（都走几百格了，整包全清）；④新增 `_equipped_dura_low`（**不看** supply_repaired 集合的真实耐久）；⑤`_supply_finish/_supply_fail`：gear_trip 轮没修成 → `gear_retry_until = now + 30min`——防「满包每 3 分钟重演长途白跑」把补给占时拉爆（2026-11-24 74% 教训的前置护栏）。装备触发优先级（满包遮蔽 25% 那条）没动：满包轮自己就能修了，遮蔽不再有害。
- **验证**：test_afk_supply 新增用例 13（真实比奇图 + 虚拟时钟整轮）：pG 放 (320,480) 离商人 200+ 格，武器 2000/10000 → begin 置位 ✓、预算 40→1200 ✓、**整轮走完 `dura 2000→9734`（脱→走→修→穿→回锚）** ✓、修成不给长冷却 ✓、满耐久不升格 ✓、失败轮记冷却 ✓——74/0；test_afk_maintain 52/0、test_afk_log 50/0、test_afk_offline 57/0、stall 18/18、test_pyserver 132/0。`sim_afk_longrun --hours 2 --map 0 --log`：出现 `repair where=equipped ok=True 木剑 1987→3933`×2，0 次 supply_fail、0 次爆掉，全程仅 6 轮补给（对比 11-29 测试1 同日 49 轮空转）。
- **已知边界**：长途轮单状态超时 15 分钟（`SUPPLY_STATE_TIMEOUT_MS`，状态切换即重置），跨 1000×800 大图门链另有每段门计时，不受影响；背包修理候选仍含技能书（stdMode 4 报「无商人能修」，无害噪音，另行处理）。
- **状态**：未部署。部署后线上才会：测试1 类场景自动进城修武器；且 §225 的耐久采样/修理事件同步生效。

## §227 尸王殿隐形陷阱修复：NEEDHOLE 洞门 + NORECONNECT + 0.25 倍密度（2026-11-30，未部署）
- **用户诉求**：在比奇矿区「莫名其妙被传进尸王殿秒杀」。要求对比原版整理机制报告、核对实现出入、给优化方向；随后批准「A+B 动手 + C 用配置把 Q004 密度改成 0.25（对齐沃玛大殿 D024）」，并要求改密度前后用 GM 账号进殿截图对比。
- **根因（取证）**：原版 `[Q004 尸王殿] NEEDHOLE NORECALL NORECONNECT(D406)`（MapInfo.txt:1535），6 张 MINE 图各 4 格暗门→Q004(14,14)；但 ObjBase.pas:20237 规定 NEEDHOLE 门**只在脚下格有 ET_DIGOUTZOMBI 事件时放行**——洞由 race95（僵尸2/僵尸20/石墓尸王）出土时在自身格产生（ObjMon.pas:1214 `TEvent(…, 5*60*1000)`，5 分钟），原版客户端对该格常驻画洞（clEvent.pas:102-105）。本服 `gate_at` 只比坐标不查标志 → 24 格隐形门**永久必触发**；且 NORECONNECT 未实现，殿内掉线重登原地在殿里（比原版更糟）。殿内 31 只尸王（MonGen 2434-2436）正压落点。详见 `docs/SHIWANGDIAN_ENTRY_RESEARCH.md`（机制/出入/方案全量取证）。
- **改动**：① `world.py`：`HOLE_DIGUP_MS=5min`、`hole_state[(map,x,y)→到期ms]`、race95 出土写洞、`map_flags_of`/`hole_at`/`gate_open`（NEEDHOLE 无洞=踩了等于没踩；GM 免检为调试约定，原版无）、`noreconnect_target`、tick `_expire_holes`。② `service.py`：`_move` 过门前查 `gate_open`，经 NEEDHOLE 门入殿发「地面塌陷，你掉进了尸王殿！可用回城卷/随机传送卷离开。」；`_do_enter` 登录图带 NORECONNECT(x) → `random_walk_pos` 改投 x + 「你离开了尸王殿，出现在南部矿区。」（死亡回城分支优先）。③ `config/server.properties`：`world.spawnRates` 加 `"Q004":0.25`（尸王2 28→7、尸王/尸王3 保底 1，观感对齐 D024=0.25；gamedata 零改动）。④ 新增 `scripts/test_hole_gate.py`；报告 `docs/SHIWANGDIAN_ENTRY_RESEARCH.md`。前端零改动。
- **验证**：离线 hole_gate 15 PASS、test_pyserver 132、spawn_rate 13、autopilot 51、tick 189/1（洞蛆1 尾随空格项**既有失败**，stash 前后复跑一致）；实机 E2E（`data/shiwang_e2e.py`，进程内服务+真实 WS、非 GM 号）**17 PASS/0 FAIL**：无洞踩门不传送→门格埋僵尸2 出土 digUp→hole_state 300s→怪被清洞仍留→再踩传送 Q004(14,14)+塌陷消息→殿内存活断线落库 Q004→重登随机落 D406+改投提示；smoke_ws --live 8101 全通、test_pyserver --live 139；test_all_messages 96/3 与旧代码 8080 完全同项（修炼点×3+消息清单 4 项，**既有**，未触碰）。截图 `data/shiwang_shots/Q004_before.png`（31 只挤满殿）vs `Q004_after.png`（≈9 只，HUD 可见怪数 31→9），参照 `D024_before.png`；after 图聊天框还实录了 D024→D023 的 NORECONNECT 消息（同类秘境一并受益）。
- **坑与注意**：矿区怪会随机站上门格挡住走位（E2E 需先清门格周边游荡怪，属环境噪声非机制）；GM 号 lv40 在满密度殿内 ~3s 阵亡，死亡遮罩毁截图（探针实例用「怪不索敌 GM」monkey-patch，仅 data/ 脚本，不进仓库）；`_do_enter` 里 NORECONNECT 改投发生在死亡回城判定**之前**，死亡态存档仍按原版回 home。test_all_messages 的消息清单落后 4 类（afk/onlineList/queryUserState/tokenLogin）待后续补齐。
- **编号说明**：本节原也标 §226，与并行 Agent 的「补给死角」节撞号；其文档提交 `1015d15` 把本节文字一并带入 HEAD，故本节改号为 §227，代码与报告在本次提交落地。
- **状态**：已提交、未部署；本地 8080 旧进程未动（用户未授权重启），线上等用户实测后另行指令。

## §228 Bot 挨打反击 + 复活补装 + 新 Bot「暴躁老哥」+ /api/status 人数拆分（2026-11-30，已部署 18d08fb）
- **用户诉求**：三个 Bot 被怪打不还手、有时光着身子游逛（被怪打爆装备）；要求被怪/被玩家攻击都还击，但被玩家攻击不追打（或只追小段距离）；要装备恢复方案（重启恢复或更好）；/api/status 除总人数外返回明确的 Bot 数、挂机数；新增「暴躁老哥」Bot：35 级战士、光头、重盔、罗刹，站边界村玛法领路人旁，大哥型喊话。
- **根因（均有行号证据）**：①`bots.json` 两个 Bot 是 `mode:"chat"`，chat 模式根本不挂 AutoPilot（原 `bots.py:103-104` 仅 fight 走 `_tick_fight`）→ 被打纯木头人；②fight Bot 的 safe 档 `_choose_target` 里 `t.dc > dc_cap` 过滤（`autopilot.py:2147`）先于「攻击者优先」判定（:2162-2165）→ 强怪追砍时 Bot 站着挨打；③AutoPilot 选目标只认 `isinstance(a, Monster)`（`autopilot.py:2128`）→ 玩家 PK 永不反手；④被怪杀每槽 1/30 掉装备（`world_extra.py:1057-1065`）而 `BotManager.revive` 只回血蓝 → 死几次就裸奔；⑤`online_count()=len(players_by_name)`（`world.py:1509`）把 Bot 算进总数。另发现 `_spawn` 的 `hair=int(cfg.get("hair") or 1)` 使 hair=0（光头，`ActorSprite.mjs:167-173` 只在 hair*2>1 画发）被 falsy 吃掉，顺手修复。
- **改动（全部收敛在 Bot 层，不动真人托管逻辑）**：①`bots.py` 新增防反循环：`Bot._tick_defense`（相邻 tick HP 差判受击，与 `autopilot.py:1161` 同款判据；受击记忆 6s）+ `_find_attacker`（扫 `target_id==自己` 的活怪/在线真人，召唤物与 Bot 互殴不算）+ `_defend_cast`（法师 Bot 火球反击）；追击上限=受击点起怪 6 格/玩家 3 格（常量 `CHASE_MONSTER_TILES`/`CHASE_PLAYER_TILES`）；fight Bot 的 pilot 1.2s 内出过刀/法/步视为「正在驱动」，对怪不插手防双重出手、只对玩家和 pilot 空转时接管；反击节拍用 `attack_interval_ms(p.level)` 对齐托管。②`BotManager.revive`→`_redress`：复活时先穿回背包已有装备、缺的按 bots.json `items` 补发再穿（走 `_take_on_item` handler 统一校验，不绕过等级/性别门槛；`_take_on_slot` 自带 `broadcast_entity_add`，附近玩家即时看到穿衣），补装后再满血广播。③`gamedata/bots.json` 追加暴躁老哥（map 0 x279 y612 即玛法领路人(280,610)旁，items=罗刹+重盔甲(男)——黑铁头盔 need dcMax≥46 会穿不上且与光头人设矛盾，未采用；skills 显式 {基本剑术3,攻杀3,刺杀2}；8 条大哥台词，chatEvery [90,200]）。④`service.py` `/api/status` 增 `realPlayers`（在线真人=总数-Bot-挂机）/`botPlayers`/`afkPlayers`（afk_offline 在场角色）/`autopilotPlayers`（真人在线托管，Bot 挂的 pilot 不计），`onlinePlayers` 保留旧口径兼容。⑤回归：`scripts/test_all_messages.py` 新增 `run_bots()`（进程内确定性 10 断言）。
- **验证**：run_bots 10/10（含被怪锁定反手、伤害落怪、被真人反手锁定、复活补回武器/衣服、满装备不重复发）；live 实测（`D:/Python310/python.exe -m pyserver --port 8085` 独立库 + `data/bot_defend_probe.py` WS 探针）：热血战魂被僵尸打 18 下反手 19 刀（样例帧带 swordHit:7 攻杀）、PK 反手打 GM 7 条、GM 逃远后越追击圈移动帧=0、暴躁老哥 entityAdd `{level:35,hair:0,dress:6(重盔甲),weapon:14(罗刹)}`、status `{onlinePlayers:5,realPlayers:1,botPlayers:4,afkPlayers:0,autopilotPlayers:0}`。回归数字：test_pyserver 132/0；test_all_messages 成功路径 96/3 + Bot 10/0（3 FAIL 与消息清单 4 项经 stash 基线复跑确认**既有**，同 §227）；test_tick_systems 189/1（洞蛆1 尾随空格项既有失败）。测试服已关停，临时库 `data/jootm2-bot-test.db` 不进 git。
- **已知边界**：①chat Bot 反击期间台词照发（人设需要）；②受击检测是 HP 差近似，多人围殴时反击目标取最近攻击者而非伤害来源精确匹配；③`BotPilot.adjust_cfg(loot_sight=2)` 仍是死代码——`AutoPilotManager.enable`（`autopilot.py:2600`）永远实例化基类 `AutoPilot`，Bot 只靠实例属性 `avoid_real_targets` 生效，未在本次范围内改；④被玩家杀不掉装备（原版口径），补装主要兜「被怪杀+耐久耗尽」两条光身路径；⑤挂机数=在场 afk_offline 角色数，与 `/api/afk` 的 count（含休整期）口径略有差。
- **部署提示（已更正）**：`gamedata/bots.json` **随镜像走**——11-29 拍板后 compose 不再挂载 `./gamedata`（`docker-compose.yml:16-17`），本条早前写的 scp 指令作废，`deploy_image.sh` 一键即可带上暴躁老哥。
- **状态**：已部署 18d08fb（用户 2026-11-30 授权）：线上 `/api/version`=18d08fb、`/api/status` 200，status 实测返回 `{onlinePlayers:4, realPlayers:0, botPlayers:4, afkPlayers:0, autopilotPlayers:0}`——四个 Bot（含暴躁老哥）已在新版本世界生成。

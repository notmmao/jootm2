# jootm2 Python 服务端分支交接文档

> **最后更新**：2026-11-30（文档瘦身：§180~§210 归档到 `docs/handoff/archive-2026-11-j.md`，主文件回到 417 行）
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
- 攻击魔法对玩家 0 伤害：`_resolve_magic` 各攻击分支全有 `isinstance(target, Monster)` 闸门（承自 Java 基线 GameService.java:2241）；Delphi 原版支持魔法 PvP（Magic.pas:279-300/407-418），开启涉及 PK 旗标/安全区/击杀归属，需用户拍板（§229 取证）

更早的已知边界（PvP 永不 miss、逐技能施法音近似（§229 已改原版三段公式）、受击/死亡固定男声、大地图/系统菜单 DOM 简化实现、0 伤害 `max(1,…)`、`_regen` world 级共享计时等）——详见归档 a/c/d/e 各节「边界/遗留」小节（§13.3 / §16.4 / §18.3 等）；部分可能已被后续轮次处理，以最近轮次为准。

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
| `docs/handoff/archive-2026-11-j.md` | §180~§210：wiki 地图标注与掉落页图标爆率 / 0版精英怪体系 / 首页三职业 / GM 三件套 / 多人同步残影+平板 16 项 / 离线挂机停机 / Boss 机制红圈 / 平板触屏优化 / 挖产物清包+赌博NPC清理 / 运维日志 / 离线并发上限 / 托管动态DC+补刀 / 组队邀请与退队 / 弓箭守卫不刷精英 / 捆包名统一 / 清包太阳水豁免 / 托管解捆 / 挖矿对齐 / 托管解困 / 平板诱惑长按 / 沃玛一层密度与0版黄圈 / 刷怪倍率配置 / 沃玛二层3倍 / 沃玛统领数值（§211 已撤销）（2026-11-27 ~ 2026-11-29） |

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

## §229 用户反馈十三项批量：技能三段音 / Bot 面向 / 僵尸书率÷3 / 丢弃散射 / 传送快照 / 召唤上限 / 仓库tip / 书等级tip / 取消自动托管 / 宝宝区分 / 托管杀怪优先+风筝跑 / 按类型解捆 / 守卫还击召唤物（2026-11-30~12-01，未部署）
- **用户诉求（编号 1-13）**：①法师雷电术音效不对，查其他技能是否错位；②新 Bot 暴躁老哥总是背对玩家；③僵尸洞技能书掉率降到 1/3；④仓库选中物品要显示 tip（类似买东西）；⑤一块地应只能扔一件物品，对比原版查证；⑥技能书需求等级 tip 不对；⑦瞬息移动后镜头没跟过去；⑧选角进游戏不要自动开启托管；⑨（用户编号重 7）被诱惑之光抓的怪小地图颜色与名字要和野怪区分，查原版设定；⑩召唤骷髅可无限召唤；⑪法师托管身边有怪还去捡金币→杀怪优先，被近身回退要用跑的（现为走）；⑫托管战斗时魔法药不自动解捆；⑬弓箭守卫会不会主动攻击召唤物（骷髅），对比原版。
- **#1 技能施法音（根因+修复，Agent 实测）**：原版每技能三音（Actor.pas:2319-2321：Start=10000+serial*10、Fire=+1、Explosion=+2；Start 在 SM_SPELL 播 :2405-2408，Fire/Explosion 按 bofly 在施法发动帧播 :2605-2608，飞行弹道命中再播 Explosion magiceff.pas:822/1369）。本资源包 sound.lst:890-892 的 10110/10111（M11-1.wav）**文件缺失**、10112（M11-2.wav）有效；旧 `_magic` 只播 Start 且缺音回退 118 物品点击声 → 雷电术听成点击声、真雷声 10112 从无播放路径。修：`SoundManager.mjs` 缺音静默（fallback 模式保留点击保底）+ 新增 magicFire/magicExplode；`PlayScene.mjs` magicFire 特效处按 vfx.fly 播发射/爆炸音、飞行命中转爆炸时补 Explosion（撞墙不播）。33 技能全审计（两类错位：Start 缺失误播 118 的 11/14/15/19/25-27；Fire/Explosion 整体缺失）。验证：test_audio.mjs 19/19（基线 18/19，陈旧断言修正）；Playwright 法师 8 技能 hook play 断言全过（雷电=[10112]、火球=[10010,10011,10012] 等）。**遗留**：雷电起手吟唱音资源缺失无法补，观感需用户自测。
- **#2 暴躁老哥面向（根因+修复，Agent 实测）**：复现钉死——Bot 恒在 (279,607) dir=2 两分钟零朝向广播，真人绕西侧偏差 4=完全背对；主因是 `_tick_wander` 休息/撞墙期朝向冻结、无面向玩家逻辑。**先前「魔法 target_id 缺口致背对挨打」嫌疑被实测推翻**：法师 6 格外雷电 5 次 Bot HP 539→539、attack 消息=0——本服攻击魔法对玩家全 0 伤害（`_resolve_magic` 各分支 isinstance(target, Monster) 闸门，承自 Java GameService.java:2241），无挨打事件可言。修：`bots.py` 新增 `_tick_face`（chat 型、距真实迈步≥2×WALK_INTERVAL、1.5s 节流、≤2 格最近真人、direction_toward 不同才 broadcast_move；FACE_RANGE=2/FACE_THINK_MS=1500）。验证：五方位确定性断言 9/0、活服复测转向保持、近战还手无回归；test_pyserver 132/0。**遗留**：魔法 PvP 开启需用户拍板（开启时攻击者识别走受害者侧 SetLastHiter ObjBase.pas:5481，不改 caster target_id——Delphi 火球/雷电 case 不调 SetTargetCreat 且 summon 有共享消费点）；chat Bot 偶发卡墙空拍未动（非本投诉）。
- **#3 僵尸系技能书掉率÷3（用户拍板，数值待确认提交）**：§212 后续处置。用户先要求普通僵尸÷3，Agent 取证后黄圈×10 不变量破（test_rare_mob 22/5、test_content_filter 44/1），经 AskUserQuestion 用户拍板「黄圈跟着÷3 + 尸王也÷3」。改 11 个 MonItems 文件：僵尸1~5 各 23 条书行分母×3；僵尸10~50 各 23 条×3（**不跑 bake 脚本**——BAKE_MAP 含 13 映射会波及骷髅/沃玛 0 系，且对已烘焙表再除一次变 100 倍；手工×3 等价于新基线重烘，逐对核验 僵尸10==僵尸1÷10 等 5 组 True）；尸王 14 条书行×3（Σ1/N 0.623→0.208 即 1/1.6→1/4.8）。非书行/数量列零改动，CRLF/LF 各保持原样。普通僵尸加权（MonGen 刷怪量）7.9–11.9 本/h→2.6–4.0 本/h；黄圈相对普通仍 10 倍。验证：test_rare_mob 27/0、test_content_filter 45/0、test_pyserver 132/0；20 万次模拟比值 0.333；wiki 掉落页再生成+压缩（gen_website --skip-existing-maps + compress_website，66.8→48.8MB，未发布）。**上线走 deploy_image.sh（gamedata 随镜像走，5626a0f 起无 bind-mount，不需 scp）**；wiki 按约定 rsync data/website。
- **#5 丢弃一格一件（Delphi 取证支持用户，Agent 实测）**：原版 ClientDropItem→DropItemDown(UserItem,1,False)（ObjBase.pas:16265→:1620）走 GetDropPosition 半径 1；GetItemEx 的 bo2C 检查**不排除自己**（Envir.pas:1276-1310）→ 脚下格必被拒，物品落邻格第一块空格（确定性扫描序 (x-1,y-1) 起）；8 邻格全占才回退叠放（n24<8），AddToMap 5 件硬上限仍在；金币 DropGoldDown 半径 3（:2316）早已正确未动。修：`world_extra.py drop_instance` 改 scatter_pos(…,1)；`drop_item` 落格成功才弹背包（旧实现先 pop 后丢，被 5 件上限拒绝时**物品凭空消失**，一并堵上，对齐 ObjBase.pas:1622/1641-1644）。验证：连丢 4 件坐标序列与 Delphi 扫描序逐格吻合、金币两堆落不同格、满包拒绝物品留背包；test_all_messages 新增「丢弃不落脚下格」断言（走上落点格再捡）；托管/离线丢垃圾链路全绿（test_autopilot 51/0、test_afk_supply 74/0 等）。**手感变化**：丢弃物要走到邻格捡回（原版即如此）。
- **#7 瞬息移动镜头（根因+修复，Agent 实测）**：`_random_teleport`（handlers_combat.py）传送后只改服务端坐标、不给施法者下发任何地图快照——前端镜头只在收到 changeMap 时重置相机，故 self 视觉上停在旧坐标。修：`space_move` 失败即返回 False（不落空传送）；成功后单播 `map_snapshot(p,"changeMap")` + `broadcast_entity_add(p)` + spaceMoveShow 特效。验证：修复前 WS 基线复现「self 停旧坐标」，修复后 WS 31/0 + Playwright 17/0（镜头跟随收敛）。
- **#10 召唤骷髅上限（根因+修复，Agent 实测）**：`summon_ids[0]` 死条目永不清理——骷髅死后列表头永远堵着判存活，但召唤分支没剪枝，6 连点出 6 只骷髅（基线复现钉死）。修（handlers_combat.py 召唤分支）：遍历 summon_ids 剪死条目 + 按召唤物类别判存活上限（骷髅 1 / 神兽 1，原版 nSkeletonCount=1 M2Share.pas:2062、nDragonCount=1 :2066）；神兽召回按名字从尾部找（对齐 RecallSlave ObjBase.pas:21940 downto 0）；护身符先扣后判保持。验证：test_all_messages 第 24 轮召唤 16 断言（基线 6 只→修复后 1 只）、诱惑 lv+2 容量不回归（test_slave_protection 22/0）。**待拍板**：原版 MakeSlave（ObjBase.pas:7159-7185）骷髅/神兽/诱惑共用 m_SlaveList 单池——「有任何奴隶就召不出骷髅」；本服刻意保留按类上限以护住定制诱惑容量，改严格仅需把判存活一行换成 `len(live)>=nMaxMob`。
- **#11 托管杀怪优先+风筝改跑**：根因一：旧 `_nearby_threat`（autopilot.py:1972）只挡「已锁定我或 2 格内」的怪，怪逼近路上（未锁定）金币锁照牵人。修：重写为杀怪优先——锁定我/贴身≤1/战斗视野 cfg sight 内**能打**的怪（过滤口径与 _choose_target 硬条件一致：模板存在、非 AVOID_NAMES、未拉黑、dc≤dc_cap、非血牛高等级项；Bot 再排除真人锁定怪）即冻结金币拾取（_tick_combat 决策链 :1888）；自有/他人召唤物（master_id≥0）永不算威胁。根因二：`_kite_step` 走步。修：KITE_STEP_MS=RUN_INTERVAL_MS（:135）+ run:True（:1801）——服务端 run 只改动画节拍与回血惩罚（RUN_REGEN_PENALTY_MS 1200 vs 走 200，world.py try_move），一步仍 1 格，与手感「跑着退」一致。验证：新增杀怪优先用例 10/0、test_autopilot 66/0、test_mage_kite 5/0、test_mage_flee 8/0；test_hosted_fixes.py:127 因新签名崩溃已修（先移真怪再验宝宝，14/0）。
- **#12 魔法药按类型解捆（根因+修复，Agent 实测）**：根因 afk.py:328 `has_drinkable_potion`——背包里**任一**散药存在就永不拆捆，法师攥着散装红药打空 MP 也不拆蓝捆。修：删除换 `unbind_need(w,p)→"hp"/"mp"/"both"/""`（同类散药=0 **且** hp<max 或 mp<max 才触发）；`unbind_candidate` 加 need 参数按 UnbindList 目标 acMin/macMin 过滤拆对类型；在线 `_maybe_unbind`（autopilot.py:1308）与离线补给（afk.py:1526/1772）同口径。§215「解捆保守、散药没喝完不拆」本意完整保留。**语义变化（偏保守向，已知会用户）**：满血满蓝不预拆备用；双回药（太阳水）同时计入红蓝库存，攥着 1 瓶时两类捆都不拆。验证：活服场景 7/0（MP 打空→拆的正是蓝捆、拆出×6 续施法 kills=10；对照组散装蓝在不动捆）；test_autopilot_unbind 23/0（重写，旧断言按新语义反转）、test_afk_maintain 53/0、离线五件套全绿。
- **#4 仓库选中 tip（根因+修复，Agent Playwright 实测）**：根因在服务端——storageList 三处下发点用精简 `Player.storage_json`（world.py:1029，仅 makeIndex/index/name/looks/durability/durabilityMax 6 字段），`_itemDesc` 需要的 stdMode/needLevel 全缺，前端无从渲染。修：handlers_npc.py:152 与 handlers_social.py:256/276 改 `p.instance_json(w,it)`（与背包同款全量，handlers_social 是同款第二下发点、不改会两套口径）；孤儿 `Player.storage_json` 删除。前端：`_showStorageList` 加说明框 storageDescEl（位置样式照抄商店 :8/top 208）+ `_showStorageDesc`（=商店版去价格行），行点击/翻页/初始渲染同步，存入模式投放框同款；`_closeShopPanel` 清引用。验证：真链路 GM 造书→存仓→@getback→点行，说明框「雷电术/重量1/需要等级 17」、无金币行。
- **#6 书需求等级 tip（Delphi 取证+修复）**：原版门槛 = `Magic.TrainLevel[0]`（ObjBase.pas:23457 ReadBook，与本服 _learn_skill_book handlers_items.py:205 同源）；StdItems 书表 NeedLevel 全 0，客户端原版靠 DuraMax 编码书等级（FState.pas:4185-4207）本服数据不适用——故 tip 一直显示 0/错值。修：world.py `instance_json` 的 needLevel 对 StdMode 4/41 且按名字命中 magic 模板者取 `needLevel[0]`（雷电术 17/火球术 7），其余保持模板值（木剑 1、命运之书无同名 magic 保 0）；world_extra.py 新增 `magic_template_by_name` 惰性索引。消费点 grep：实例 needLevel 前端仅 _itemDesc 两处消费（书分支改、装备分支不受影响）；服务端学书门槛读模板不经 JSON。验证：5 级学书回「等级不足，需要 17 级。」与 tip 一致；Playwright 背包 tip PASS。
- **#8 取消进游戏自动开托管**：删 PlayScene.mjs `_onAutoState` 的 `jootm2.autopilotWant` localStorage 自动续开块（原 :1007-1017）及 `_loadAutoWant/_saveAutoWant`/`_autoResumeTried` 孤儿（原 :877-890 注释块一并）；:812-813 status 查询、手动开关/去抖/断线提示不动。验证：预置 autopilotWant=1 进游戏 1.5s 后 `_auto.active===false`、status autopilotPlayers=0。旧键残留浏览器无人读，无害，不加删除代码。
- **#9 宝宝名字与点色区分（Delphi 取证+修复）**：原版 `GetShowName`（ObjBase.pas:2654-2663）= FilterShowName(基名) + 有主人时拼 `(主人名)`（主人名不过滤）；小地图 `DrawMiniMap`（PlayScn.pas:852-891）解析显示名括号、主人名==自己→ **252 蓝点**（野怪 249 红、调色板实测 252=rgb(0,0,255)）；客户端靠括号识别宝宝不自动攻击（ClMain.pas:2870）。修：服务端 Monster 新增 `master_name`（spawn_summon 出生即写、world.py `_summon_ai` 每 tick 校准，变化补名并重播一次 entityAdd——幂等，诱惑成功下一 tick 生效），`brief_json` 有主人时按原版拼 `过滤基名(主人名)`；前端 MapActor 导出 `paletteFill`，PlayScene 小地图/大地图对 `e.masterId===self.id` 画 252 蓝点（他人宝宝与野怪仍红，同原版）。验证：实链诱惑鸡收到重播 entityAdd 名字=`鸡(诱惑验证士)`；Playwright 小地图逐像素自家宝宝 rgb(0,0,255) vs 野怪红；test_slave_protection 22/0；master_name 为空的旧夹具行为不变。**遗留**：他人宝宝红点（要严格区分可后续加档）；头顶名字/大地图括号观感需用户自测。
- **#13 弓箭守卫 vs 召唤物（Delphi 取证，结论：现状大方向即原版，补还击缺口）**：TGuardUnit.IsProperTarget 非城堡分支（ObjMon2.pas:875-881）**无 m_Master 排除**，TArcherGuard.Run（:941-954）每拍扫全部 VisibleActors 逐条判定——但召唤物永满足不了 :878 PKLevel≥2（杀人记 PK 时 LastHiter 被改指向主人，ObjBase.pas:20894-20899，召唤物 PkPoint 恒 0）；:876 的 112 = RC_ARCHERGUARD（Grobal2.pas:1106）即「当前锁定守卫者」条件。故原版=**不主动攻击静止召唤物**（用户观察的本服现状即正确），但召唤物 ①打过守卫 或 ②正锁定 race112 守卫 时必须还击。本服缺口：`_resolve_target` 缓存/扫描两分支 `not is_guard` 把召唤物整体排除——骷髅 target_id 缓存一断（出射程再回）守卫永远选不中它。修（world.py:4045/4077/4091-4115）：新增 `_guard_hostile_summon`（④hidden/stone 排除、①last_hiter_id、②目标指向 race112），缓存与扫描分支守卫候选逐个过判定。**遗留简化**：②对玩家方向（玩家锁守卫→守卫射玩家）未实现，沿用既有注释声明的简化（_hate 写 last_hiter 已覆盖实际场景）；野怪进守卫候选未扩（本服野怪从不以守卫为目标）。验证：修复前基线探针场景 B（骷髅锁守卫）/C（骷髅咬过守卫）_resolve_target→None、修复后均→骷髅，tick×120 飞矢≥1 且骷髅掉血 90→33；test_all_messages 新增「守卫-召唤物」区 8/0（含静止骷髅不被主动攻击的原版锁定断言）。
- **文档维护**：§180~§210 归档 `docs/handoff/archive-2026-11-j.md`（主文件 744→417 行）；CLAUDE.md 已知边界「施法音近似映射」更正为三段公式 + 增「攻击魔法对玩家 0 伤害」边界；CLAUDE.md 部署 scp 范围更正（gamedata/config 随镜像走，scp 仅 resources/ 与 data/，依据 docker-compose.yml 注释与 5626a0f/5deed0f）。
- **预存回归失败（基线证实，非本轮引入，未修）**：test_tick_systems 189/1（洞蛆1 .txt 尾随空格匹配）；test_death_drop 20/9（金币旧口径断言）；test_all_messages 修炼点×3 + 消息清单落后 4 类（§227/§228 已记录）；test_skill_books 自 d05e15a（11-24 无获取途径物品清理）起第 46 行 KeyError 崩溃——『书』条目被删而断言硬编码它，不在回归轮值内，待后续 [测试] 单独修。
- **收尾统一全量回归（8090 临时服，测毕已杀进程删库）**：test_pyserver 132/0；test_all_messages --live 113/3+Bot 10/0+守卫召唤物 8/0（3 FAIL 即预存 trio）；smoke_ws 全通；test_tick_systems 189/1；test_autopilot 66/0、test_autopilot_unbind 23/0、test_hosted_fixes 14/0、test_slave_protection 22/0、test_mage_kite 5/0、test_mage_flee 8/0、test_stick_monster_pet 4/0、test_pet_drop_pickup 8/0、test_elite_monster 40/0、test_bots 29/0；离线六件套 test_afk_maintain 53/0、supply 74/0、offline 57/0、stall_recovery 18/18、dashboard 24/0、log 50/0；test_rare_mob 27/0、test_content_filter 45/0；node --check 三个改动 .mjs 全过、test_audio.mjs 19/19。
- **状态**（12-01 收尾）：十二组已按标签拆提交——#1 [音频] 894ce14、#2 [机器人] 9546b8f、#4 [前端] 17410ee、#5 [保真] 616cc31、#6 [保真] c0fb2ea（含 #4 孤儿 storage_json 删除）、#7 [网络] 888141f、#8 [托管] a013832、#9 [保真] e0bc740、#10 [逻辑] adc7778、#11 [托管] bba3796、#12 [托管] 3c7a5dd、#13 [保真] 8faa213；#3 掉率÷3 的 11 个 gamedata 文件经用户 12-01「僵尸修改提交吧」指令后以 [调整] e2df41e 提交。**未部署**——上线走 deploy_image.sh 即可（gamedata 随镜像走），wiki 掉落页另 rsync data/website。

## §230 奴隶池还原原版共用单池（2026-12-01，用户拍板「两项都还原原版」第一批；魔法 PvP 还原见后续小节；蓝本勘误见 §242）

> **2026-12-03 勘误**：本节“诱惑固定 5”的直接行号来自 GameOfMir 旁支；火炬 `Magic.pas:109` 是 `2+shocklevel`。共池结论在两版成立；本服继续固定 5 是用户已拍板的当前实现，不再称“火炬原版固定 5”。
- **背景**：§229 #10 修复时本服保留了两处定制——骷髅/神兽/诱惑「各算各的名额」与诱惑容量 lv+2。用户 12-01 对开放问题「奴隶池严格度」拍板**还原原版**：m_SlaveList 单一共享池。
- **Delphi 取证（Agent 逐行复核）**：MakeSlave 入口 `m_SlaveList.Count < nMaxMob`（ObjBase.pas:7159/:7165），成功才 Add（:7181）；诱惑成功同池 Add（Magic.pas:853）→ 池里有任何存活奴隶就召不出骷髅/神兽，反之亦然。nMaxMob：骷髅 nSkeletonCount=1（M2Share.pas:2062）、神兽 nDragonCount=1（:2066）；诱惑容量实名 **nMagTammingCount=5 固定**（M2Share.pas:2084；判定原文 Magic.pas:812 `Count < g_Config.nMagTammingCount{(nMagicLevel+2)}`——行尾括号只是旧版注释，代码读固定配置，本服 lv+2 定制即误读此注释而来）。剔池三条件 m_boDeath/m_boGhost/m_Master<>Self（ObjBase.pas:4011-4018）。失败分支差异：骷髅失败什么都不做（Magic.pas:1411-1412）；神兽失败走 RecallSlave（:1381→ObjBase.pas:21940-21965，nFlag=1 从列表尾部找「神兽/神兽1」SpaceMove 召到面前；池满是别的奴隶时召回无对象、仅失败）。
- **改动**：handlers_combat.py 召唤分支 `if any(同类名)`→`if live:`（共池判满）；_tamming 剪枝补 `master_id == p.id`（易主条件）、容量 `lv+2`→固定 5；world.py summon_ids 字段/属性注释同步（纯注释）；test_all_messages 第 24 轮重写共池断言（骷髅占池召不出神兽 / 清池后可召 / **lv=0 池 4 只仍放行第 5 诱惑 = 固定 5 而非 lv+2 的判别式断言** / 满 5 拒绝 / 诱惑占池召不出骷髅），段末沿用套件既有 seed(20261113) 重播种——共池改动改变了本段全局随机流消费数，不重播则后续分段确定性挂（两变体交叉+4 组种子扫描证实）；test_skill_official_values [6] 段标题行、gen_website 诱惑公式页一行（wiki 文案与实现同步，A 类文档随行为变更更新）。托管/Bot 零改动：autopilot._taoist_support 与 arena.py 早已按「任意存活奴隶占池则跳过召唤」写，共池语义天然不空转。
- **实测（8091 活服，data/_slave_probe.py，修复前基线对照）**：S1 诱惑鸡后 5 连召骷髅 基线=召出1只→修复后=全拒；S2 骷髅在场召神兽 基线=出神兽→全拒；S3 神兽在场再召不造新（召回语义保留）；S4 骷髅存活 6 连放不堆积（adc7778 不回归）；S5 道士托管+池内诱惑怪 45s 零空转新召。探针 8/0。注：本数据集 Magic.csv 诱惑之光 Job=1（法师）、召唤 17/30 Job=2（道士），任何单角色无法书学双技——S1 靠探针临时库注入达成。**用户 12-01 拍板：诱惑之光在本服就是法师技能，Job 不改**；「原版诱惑是道士技能」仅作取证背景，后续 [保真] 巡检不要按原版把它「还原」给道士（本服共制：法师诱惑占池、道士召骷髅，两职业共用 m_SlaveList 单池语义）。
- **回归（我侧独立复跑）**：test_all_messages 115/3+Bot 10/0+守卫 8/0 ×2 次重跑确定（3 FAIL=预存 trio）；test_pyserver 132/0；test_slave_protection 22/0；test_skill_official_values 32/0；test_autopilot_taoist 28/0；test_hosted_fixes 14/0；活服 smoke_ws 全通、日志零 Traceback。测试服定向 PID 杀、临时库删。
- **状态**：[保真] 提交（见 git log）；与魔法 PvP 还原（§231）一起打镜像部署阿里云（用户 12-01 授权「改完后自动提交+部署」「全部验完一起部署」）。

## §231 魔法 PvP 还原原版（2026-12-01，用户拍板「两项都还原原版」第二批；奴隶池共池见 §230。两批合为一个 [保真] 提交见 git log）
- **用户诉求**：撤销 CLAUDE.md 已知边界「攻击魔法对玩家 0 伤害（全有 Monster 闸门，魔法 PvP 未实现）」——按 Delphi 原版语义开魔法 PvP。
- **闸门与记仇（取证）**：Magic.pas:282/408/438 与 MagBigExplosion :1182 的闸门只有 IsProperTarget，**无 race 过滤**；敌我全套判定在 IsAttackTarget/IsProtectTarget（HAM_PEACE :21395-21399 和平模式玩家打不了人、HAM_GROUP :21441-21450 队友、红名/等级压制 :21308-21330、打自己 :21341、自家宝宝 :21508-21513）。**受害者记仇方向钉死**：RM_DELAYMAGIC ObjBase.pas:4576 与 MagBigExplosion Magic.pas:1183 都是**施法者** SetTargetCreat（:1170 签名 BaseObject=参数 PlayObject，:511 调用证实——推翻「受害者转火」假设）；24 地狱雷光的对应行 :1209 原码就注释掉，不记目标。单发打玩家不涨熟练度（boTrain 要求 RC_ANIMAL，:293/:415/:444）；魔法伤害**无**近战 max(1,…) 保底（:22446 _MAX(0,…)）。玩家杀人默认不给经验（boKillHumanWinExp=False，M2Share.pas:1781）。旧注释里 :7393-7410/:7403 等行号是错的，本批全部改引实测行号。
- **施毒术对玩家（第二批补齐，用户「还原原版」范围内）**：闸门 Magic.pas:357 IsProperTarget（可毒人）；抵抗 :364 Random(AntiPoison+7)<=6；绿毒 :367 GetPower13(40)+GetRPow(SC)*2、红毒 :371 GetPower13(30)+…，经 :368/:372 RM_POISON（btLevel/3×nPower/nAmyOunsulPoint，0 级 point=0）；:378 SetTargetCreat 在抵抗判定**之外**（抵抗了也记目标）。**语义更正此前普遍误解**：红毒 POISON_DAMAGEARMOR 不是降 AC，而是受击伤害（含装备磨损）×1.2（ObjBase.pas:22472-22475，经 green_poison_bonus 挂 StruckDamage 时序）；**禁回血是绿毒**：每跳 m_nHealthTick/m_nSpellTick:=0（:4262-4263，2500ms/跳、每跳扣绿点数+1 :4255-4261）。双方皆玩家 → SetPKFlag+SetLastHiter（:4607-4611）→ 本服等价 mark_illegal_attack + 新增 Player.poison_hiter_id（slots dataclass 末尾最小字段，仅服务毒跳致死 PK 归因，_apply_poison 跳完即清）。中毒提示照原版只对玩家发（:22752-22753，文案 M2Share.pas:2972）。
- **改动**：world.py——pvp_block_reason 从 handlers 上收（近战 6 调用点薄委托行为不变，新增打自己/和平两条近战原本就先判后到故不可达；test_pk_punishment 22/0 佐证）、_tick_fire_walls 玩家目标放开（Event.pas:239-264 无 race 闸门）走 wear_struck+kill_player、_apply_poison 玩家分支（断回血+毒死归因）、Player.poison_hiter_id。handlers_combat.py——_magic_can_struck 统一入口；火球系/雷电/火符/穿透/23/33/6 各分支 Monster 闸门替换，玩家无 template 不吃不死系加成，23/33 AoE 施法者 last-wins 记目标、24 遵注释不记，_delayed/_direct 补红毒 ×1.2 调用点；拒绝文案回施法者（与近战同句）。孤儿 _is_teammate 与 RED_NAME_PK_POINT import 删除。test_all_messages 追加 run_magic_pvp 40 条（21→40 纯追加）。前端零改动（_attackHit/MAGIC_VFX 本就按 targetId 通用消费）。
- **实测（活服 8092 多 WS 会话，改前基线对照）**：单体打玩家 0→火球388/雷电451/冰咆哮469/火墙389 且施法者 target_id 置位、灰名置位；同队/和平拒绝带文案（离队立即恢复出伤）；击杀链完整（death 广播/「你杀了人。（恶意值 100）」/掉落 itemDrop×5）；Bot 挨单体魔法追近还手（7→5 格，§229 #2 当年被 0 伤害挡住的场景证实成立）；Bot 挨 AoE 归因——活服城市 Bot ~3格/s 漫游导致观察窗不可行（改动前就存在的近战对照组同样打空，属探针噪声非代码缺陷），确定性进程内三重取证补上（dmg=25→target_id 置位→Bot 出刀 damage=8，3 轮 2 轮全链）；施毒术绿毒 419→409 连续 10 跳、中毒期回血为零、毒毕恢复、红毒回执+提示；test_stick_monster_pet 4/0 转火不回归。
- **回归（我侧独立复跑）**：test_pyserver 132/0；test_all_messages 115/3+Bot 10/0+守卫 8/0+魔法PvP 40/0；test_pk_punishment 22/0；活服 8093 起服 smoke_ws 全通、零 Traceback；其余全套 Agent 净环境复跑不超基线（tick 189/1、death_drop 20/9 预存）。
- **近似点/遗留**：①安全区豁免（:21262）与换图 3 秒保护（:21327）本服地图无标志位，与近战一致未实现；②Player 无完整 last_hiter 槽，仅 poison_hiter_id 最小等价；③红毒的装备磨损 ×1.2 未单独再乘（差异=耐久少降几点，可忽略）；④**PvE 魔法对动物 ×1.2 疑点**：源码 :4578 是 Round(nPower/1.2)（动物**减**伤），本服（承自 Java）×1.2 且旧注释引用不存在行号——本批沿用现状，改它影响全局 PvE 手感，另案待拍板；⑤托管玩家被真人打（近战/魔法）不还手不逃跑——_nearby_threat/_nearest_enemy 只认 Monster，与改动前一致，是否给托管加「真人威胁」维度待用户实测后定；⑥数值未调：法师按原版可秒低级号（实测 30 级 2 发杀 7 级），今晚用户实测手感再定加不加本服保护。
- **状态**：与 §230 合为一个 [保真] 提交；CLAUDE.md 已知边界「攻击魔法对玩家 0 伤害」一条同提交撤除。部署授权：用户 12-01「改完后自动提交+部署」「全部验完一起部署」——本批提交后走 gen_version → deploy_image.sh → 阿里云 /api/version+/api/status 验证 → rsync data/website（含 §229 #3 掉率页与 §230 诱惑公式页两处 wiki 更新）。
- **部署状态（12-01 06:15）**：已部署 31a94ad（§229 十五提交 + §230 + §231 整包）——线上 `/api/version`=31a94ad、`/api/status` 200、容器 Up (healthy)、启动后零 Traceback；deploy_image.sh 末尾状态 curl 偶发退出码 23 属瞬时写失败，我侧独立复验通过。wiki（含 #3 掉率页与 §230 诱惑公式页，尸王页 1/240 复核在案）已 rsync 至 /root/jootm2/data/website。

## §232 PvE 魔法伤害采用 ÷1.2 + Agent soul 固化（2026-12-01，用户两项拍板；蓝本勘误见 §242）

> **2026-12-03 勘误**：本节当时把 GameOfMir `ObjBase.pas:4577-4578` 当成了权威蓝本；火炬 `ObjBase.pas:7403-7405` 实为 `Round(magpwr*1.2)`。因此当前 ÷1.2 保留为用户拍板的 `[实现: 本服定制]`，不是火炬原版还原；本轮不改伤害代码。
- **用户拍板**：①诱惑之光本服就是法师技能，Magic.csv Job 不改（已在 §230 注记，防后续保真巡检误改）；②「PvE 魔法确实太强了，按照原版修改」——即 §231 遗留④的 ×1.2 系数疑点，按原版改回 ÷1.2。
- **整链取证（不止系数）**：RC_ANIMAL=50（Grobal2.pas:1100-1106），本服 Monster.csv 除卫士系(race=11)外全部怪 race≥51 → ÷1.2 一侧≈全部怪+宝宝，玩家(0)/卫士(11)不受影响。RM_DELAYMAGIC 结算 ObjBase.pas:4565-4581 门槛 :4573、`Round(nPower/1.2)` :4577-4578、坐标±复核 :4579；延迟魔法发送端威力公式（Magic.pas:285/410-413/441/650-654/1077-1082）与本服 magic_power/taoist_power 逐式一致无自加放大；RM_MAGSTRUCK 主结算 :4500-4526 无 race 系数；直发/AoE（MagBigExplosion :1170-1189、MagElecBlizzard :1204-1206 div 10、火墙 Event.pas:239-264、穿透 :2536-2569）均无动物系数——全库仅两处 ×1.2（_delayed_magic、_resolve_boss_magic），一并修正；旧注释引用的 ObjBase.pas:7393-7410 实为 SETPASSWORD 代码（假行号，已纠）。红毒 ×1.2（StruckDamage :22472-22475）是另一机制，未动。
- **定量对照（data/magic_pve_probe.py，MC 钉死、MAC=0 目标）**：逐发伤害比值 雷电 0.686 / 火球 0.696 / 大火球 0.695，直发冰咆哮对照组逐发完全相同(1.0)；击杀 3000 血假怪雷电 33→47 发、火球 73→100+ 发；_delayed_magic 直测 72/144/288→50/100/200 与 Round(pwr/1.2) 逐点吻合；活服 8094 复验 lv1 法师追鹿伤害 [4,4,2,5,5] 落新口径区间（旧口径 4..8）。
- **改动**：handlers_combat.py:1310-1335、world.py:3215-3239 两处 ×1.2→÷1.2（delphi_round 四舍六入五取偶，即 Delphi ROUND）+ 假行号注释纠正；test_skill_official_values [3] 段按新口径修断言（硬编码 120 期望→83；stub 恒返 100 改透传使最终伤害断言有效）；gen_website 数值表「对怪魔法加成 ×1.2」→「折减 ÷1.2」；test_all_messages 魔法 PvP 段一行注释。回归（我侧抽验）：test_pyserver 132/0、test_skill_official_values 32/0、test_all_messages 115/3+10/0+8/0+40/0；Agent 全套不超基线（含 mage_kite/mage_flee/autopilot/taoist/hosted_fixes/spell_fx 等）。
- **留案待拍板（Agent 取证发现，未擅动）**：①**本服玩家施法无 RM_DELAYMAGIC 飞行队列**——原版 600/1200ms 后还要复核目标坐标 ±2（:4579），走位可躲弹道；本服即时结算，是 PvE 偏强第二来源（方向相同）。补齐需给玩家魔法建 pending 队列（可复用 Boss 侧 _tick_pending_boss_magic），属语义扩面，待用户点头；②疾光电影每目标固定 ×1.5 维持既有拍板（原版累乘，现口径偏削弱方向）；③装备 btUndead 对不死系加伤未实装（功能缺口非数值放大）；④wiki 灵魂火符行公式文案预存错误，待下轮 wiki 巡检。
- **Agent soul 固化（用户同日问「为何单子要 1h+」并拍板建定制 Agent）**：`.claude/agents/jootm2-fix.md`（修复-验证执行体：旧证据先查后读源码、基线复现先行、探针三原则、按影响面收敛回归、定向杀进程、<150 轮预算、五节报告禁止占位空文）与 `.claude/agents/jootm2-probe.md`（只读取证，<60 轮）；CLAUDE.md 工作规则 2 增「派单优先用这两个」、铁律 9 增「.claude 实体必须 junction 进 .workbuddy」（已建 `.workbuddy\agents → .claude\agents`，.workbuddy 被 gitignore 换机需重建）。每条规则均可追溯到本轮真实事故（占位空报告、pid 漂移 22 发打空、批杀被拦、scripts 残留临时文件）。
- **状态**：[保真]+[文档] 提交后整包重新部署（沿用 12-01「改完后自动提交+部署」授权）；wiki 需再重建 rsync（÷1.2 数值表行）。
- **部署状态（12-01 晚，更正上文「状态」行）**：已上线 0736f25——线上 `/api/version`=0736f25、`/api/status` 200、容器 Up 2min (healthy)。插曲：首次 deploy 死在本地 Docker Desktop 掉线（engine 管道不存在），拉起引擎（15s 就绪）后重跑即过。wiki 两处更新（÷1.2 数值表、共池诱惑文案）已重建并 rsync，服务器 index.html grep 复核在案。线上 7 在线（4 Bot+3 挂机）世界已重载。

## §233 玩家魔法飞行队列 + 灵魂火符双爆炸 + 首进 loading（2026-12-01，用户拍板「232 按原版还原；先修改，不部署」；其中 ÷1.2 的蓝本勘误见 §242）
- **派单形态**：两个 jootm2-fix 并行（A=服务端 8095，B=前端 8096），各 131/134 轮交付。B 的终态复跑已叠加 A 改动实测，两项天然兼容。
- **A｜飞行队列（§232 留案①，handlers_combat.py:1307-1420、service.py:1298-1304、world.py:3268-3270 注记）**：`_delayed_magic` 改为只入队 `combat_state["pending_player_magic"]`，`GameService.tick` 在 world.tick 后调 `_tick_pending_player_magic`（与 Boss 侧同构；挂 service 是因结算依赖 `_grant_exp/_kill_if_dead`，world 反向持 service 会成环）。延迟取 SendDelayMsg 实参：火球/大火球/雷电 600ms、灵魂火符 1200ms（Magic.pas:292/414/443 实锤，非估计值）。结算体 `_resolve_player_magic` 顺序照 ObjBase.pas:4565-4581：门槛(:4573)→**记仇(:4576，MISS 也记仇**——宿主简报「打空不记仇」有误，按源码行序实现并以断言固化)→÷1.2(:4577-4578)→逐轴 ±2 复核(:4579，跑出即 MISS 不广播)→伤害。作废：caster 下线/死亡/切图、目标死亡/换图。有意偏差一处：消费端补 `_magic_can_struck` 复核（原版持裸指针不复核，防飞行途中开和平的悬挂语义，docstring 注明）。
- **A 实测（活服 8095，探针 data/_flightqueue_probe.py + 进程内 _flightqueue_assert.py 18/18）**：施法→受击广播 0ms→**687ms**（PvP）/**672ms**（PvE）；逃跑 6 格改前命中→改后 MISS；÷1.2 系数不变（伤害比 0.69-0.70）。消息序 spellCast→magicFire(0ms)→attack(600/1200ms)。
- **B｜灵魂火符双爆炸（PlayScene.mjs `_attackHit` :3720-3731）**：根因是双路——服务端立结让 attack 与 magicFire 同毫秒到达（实测 9557/9559/9559），`_attackHit` 无条件播 `MAGIC_VFX[13].hit` 在怪身上先炸一次，fly 弹道落地（:6526-6531）又炸一次；配置表本身正确。修法=命中爆炸加弹道闸门 `vfxHit.hit && !vfxHit.fly`，fly 系归落地一路，非 fly 系（雷电/爆裂/冰咆哮）不变；与 A 的队列叠加后 attack 晚到也不补爆。实测 boomSoulfu 触发 2→**1**（时间戳吻合落地时刻）。§229 #1 施法音段（:2762/:6620）零改动。
- **B｜首进 loading（boot.mjs:106-205 新增 sceneGate/ensureLayer、PlayScene onEnter :348-494、mapPreload HUD_FRAMES 导出）**：进 PlayScene 时收集首批必需纹理（快照内实体全 8 向 stand/walk + 本人 hit/spell + HUD 常驻帧 + 已学技能特效帧，`_entryTextureJobs` 按 lib 去重，不铺全量 58 WIL）；**真实网络下载增量 ≥3 才弹条**（IndexedDB 本地读不计），全命中缓存零 loading 不闪烁；地图进度喂同一条；15s 超时兜底放行；`jootm2.preload='0'` 时返回 inert gate 走旧路径。Playwright 两态：无缓存 14.0s 黑屏 399 请求→**约 6s 且带进度条**；暖缓存复进**无 loading、进图 1.9s、新请求 2**。
- **arena 补线（balance/mirbal/arena.py:146/:215）**：模拟从不调 service.tick，弹道魔法伤害会静默丢失——两处 tick 循环各补 `srv._tick_pending_player_magic(now)`（A 留案②，宿主补）；定量数值待下次 balance 分析轮复跑。
- **回归（合并态，宿主复跑）**：test_pyserver 132/0、test_all_messages 115/3(预存 trio)+10/0+8/0+魔法PvP 40/0、test_skill_official_values 39/0（新增 7 条队列断言）、test_spell_fx 13/0、kite 5/0、flee 8/0、hosted_fixes 14/0、node --check 三文件 OK。
- **遗留**：①大火球击退仍施法瞬间执行（原版独立 RM_DELAYPUSHED 600ms，Magic.pas:1128；lv3 推≤1 格落在 ±2 内不矛盾），另案；②灭天火(45)/群体雷电(37)/结冰掌(44) 原版也走 RM_DELAYMAGIC，本服仍直结，接入=加 `_MAGIC_FLIGHT_MS` 条目+挪调用点；③非 fly 系（雷电/爆裂/冰咆哮）magicFire 直达分支与 `_attackHit` 仍有同位双 spawn（相差约 200ms 观感叠成一个），用户未反馈，未扩面；④服务端固定 600/1200ms vs 前端 fly 55ms/格，远距离施法飘字与爆炸可差 ~0.5s（原版即如此近似，未对齐）；⑤换图 changeMap 不弹门禁（派单只要求进 PlayScene）；⑥态 B 严格 100% 零弹条取决于缓存完整度（随机刷怪会产生少量新分片），代码侧无进一步动作。

## §234 竞技场（FIGHT 图）三道豁免闸门还原（2026-12-01，用户问「竞技场PK也加恶意值？」并拍板「都还原」）
- **用户疑问与结论**：本服竞技场杀人确实 +100 恶意值=保真缺口；「设定位置不对」的猜测**不成立**——MapInfo.txt:30-31 `[0137 竞技场] FIGHT`/`[0139 竞技场大厅] FIGHT` 与原版解析完全一致（LocalDB.pas:584/:589 token→Flag.boFIGHTZone/boFIGHT3Zone，布尔字段非位标志，原版无 ARENA/DUEL 名），错在 pyserver 此前无任何消费点（gamedata.py:145-157 早已收进 flags，同 NODRUG 补消费范式）。
- **原版三闸门（ObjBase.pas 本仓库修订版，宿主逐行核验；旧文档引用的 :2707-2718/:2894-2910 系另一修订版假行号，符号实为 IncPkPoint :2362，已勘正）**：
  * `:20884-20885` Die：FIGHT/FIGHT3 图 `boPK` 恒 False → `:20903` 包住全部加值路径（:20943-20945 IncPkPoint(100)、杀人者 BodyLuck-500、诅咒武器、提示）——**竞技场杀人零 PK 点**；
  * `:20983-20985` 同闸门包住整段 DropUseItems/ScatterBagItems/ScatterGolds **且含 :21014 死亡扣命运**（AddBodyLuck(-(50-(50-Level*5))) 实测在该 if 块 RC_PLAYOBJECT 分支内）——竞技场死亡零掉落、不扣 BodyLuck（含被怪杀）；
  * `:21224-21225` SetPKFlag 同闸门（接收者=被打者）——竞技场互砍不挂灰名，避免出图后污染 IsGoodKilling（:21251-21255）。IsProperTarget（:21495-21519）通篇无 FIGHT 检查：竞技场不解锁敌对判定，靠的是结算豁免。
- **改动**：world.py:1872 `FIGHT_ZONE_FLAGS` + :1903-1912 `in_fight_zone()`（map None 容错）+ :2284-2287 mark_illegal_attack 受击者图闸门；world_extra.py:1000 fight 判定（死者图）、:1003 加值短路、:1021-1025 死亡扣命运短路、:1039-1042 _death_drops 短路、:994-998/:1058-1062 注释勘正。消费点全查（铁律 5）：illegal_attack_until 唯一写入点汇入 mark_illegal_attack（近战/魔法/毒全覆盖），pk_point 唯一 += 点即 kill_player。
- **实测**：进程内基线（seed 20261201）改前 0137 击杀 pk=100/body_luck 6000→5940/地面+17/挂灰名 → 改后全 0、bag 60/60、出普通图对照恢复 +100/34 掉落；活服 8091 双 WS 15/15（近战/火球/0139 大厅三链路零提示零掉落，DB character_pk 时序旁证竞技场阶段仅 2 分钟衰减不加值）。
- **回归（宿主复跑）**：test_pyserver 132/0、test_all_messages 115/3(预存)+10/0+8/0+魔法PvP 40/0（普通图 pk 断言不受影响）、test_death_drop 20/9=预存持平、tick 189/1 预存、kite 5/0、flee 8/0、hosted 14/0。
- **遗留**：①FIGHT3 的 m_nFightZoneDieCount 计数/行会争夺（CmdStartContest ObjBase.pas:11226+、Guild.pas:771-797）本服未实装（0137 用 FIGHT 不涉及）；②SETMAPMODE 动态改标志（ObjNpc.pas:9598）未做；③SetPKFlag 一次性旗+RefNameColor 即时重发、灰名豁免不即时广播 nameColor（既有简化）；④原版发行包无 Envir/MapInfo 样例，0137 标志为引擎 token 解析+Java 基线 HANDOFF.md:525 旁证；⑤world_extra.py:1005 注释残留另一修订版行号 :2715/2717，留注释勘正轮。
- **部署状态（12-01 20:4x）**：af3ce8a 已上线阿里云——`/api/version`=af3ce8a、`/api/status` 200；本批七提交（§233 五项 + §234 两项）整包随镜像走，无 scp 项、无 wiki 改动（本批未动 gen_website）。deploy_image.sh 末尾又现 exit 23 瞬时写失败，独立 curl 复核通过。

## §235 托管近掉落豁免：脚下/≤3 格掉落先捡再打（2026-12-01，用户反馈「金币离我 2 格也是优先打 10 格外的怪，不合理」）
- **根因**：§229 #11「杀怪优先」把拾取冻结实现成了「视野（均衡档 sight=12）内任何一只可打的怪一律冻结主动拾取」（autopilot.py 旧 :1888 `loot = None if _nearby_threat(...) else _choose_loot(...)`），与掉落距离无关——2 格金币被 10 格外怪压制。用户不否定杀怪优先本身，否定的是近距离掉落也被压制。
- **修正（唯一改动文件 autopilot.py +63/-2，不回退 #11 杀怪优先/KITE 跑步/#12 解捆/#8 取消托管）**：新增 `LOOT_NEAR_DIST=3`（≈跑两步走一步全程 <2.5s）与 `CLOSE_FIGHT_DIST=2`（与 KITE_TRIGGER_DIST 同口径）；`_fight` 闸门改三分支——有威胁且最近怪 >2 格 → `_near_loot` 豁免（≤3 格掉落先捡再打，过滤/评分与 `_choose_loot` 完全一致，d=0 归 `_pickup` 不占移动权防转身）；怪 ≤2 格（`_close_combat`）或无掉落 → 维持怪优先。脚下拾取本就正常（_tick_combat 先于 _fight 无条件跑），未动。
- **实测（8093 活服 + data/_t_hosted_loot/probe.py 真 asyncio tick+WS，LEGACY=1 桩做改前基线）**：场景 A 改前 16s 内 2 格金币/物品全程未捡直冲 11 格怪（首伤 t=2.86）→ 改后 t<0.8s 双收（gold 0→140）再接敌（首伤 t=3.54，拾取 0.0 < 接敌 3.54）；场景 B 8 格金币+怪贴身仍先打（#11 保留）；场景 C 60s 长窗零震荡零方向翻转。金币与物品同池（world_extra.py:672 ground_items，GroundItem.gold>0 即金币堆）——「分池」系误区，两者都在拾取决策视野内。
- **回归（宿主复跑）**：test_autopilot 66/0、test_hosted_fixes 14/0、unbind 23/0、taoist 28/0、afk 53/0、pyserver 132/0、kite 5/0、flee 8/0。
- **注意**：OfflinePilot 继承同一入口，离线修炼同步获得 ≤3 格近掉落豁免（一致性收益）。权衡点：怪 ≤2 格豁免失效（转身必吃背身刀）——嫌保守改 CLOSE_FIGHT_DIST 一常量。遗留：法师 KITE 状态与豁免的联动未做（等夜间实测反馈）；托管对真人威胁仍不感知（§229 遗留⑤）。

## §236 修 sceneGate 重建层挂错父节点：手机上进度条「突然变大」（2026-12-01，用户手机实测反馈）
- **根因**：原生 #boot-layer 是 #stage 子元素（index.html:144），随舞台 `transform:scale(k)` 缩放；§233 的 `ensureLayer()` 却 `document.body.appendChild` 挂到 body——手机竖屏 k≈0.5（390px 宽），重建的 800×600 层以原始尺寸渲染，进度条视觉放大一倍且溢出屏幕。桌面端 k≈1 不可见，故 Playwright 桌面两态没抓到。
- **修法**：boot.mjs ensureLayer 改挂 `#stage`（不存在才退回 body），一行级改动。
- **验证（移动视口 390×844 + dpr2 + is_mobile）**：抢跑时序（趁预热未完进图 + NoticeScene 回 `noticeOk`）观测到门禁层 `parent='stage'`、layerW=400.0 == stageW=400.0（=800×0.5，修复前会是 800）；B 原探针 A-new 复跑 PASS（6.28s done 放行，行为不回归）。探针 data/_t_gate_parent_probe.py。
- **取证插曲**：门禁 localhost 不弹的两类假象——①后台预热把进图资源全暖完（进图 fetch 增量 <3 按设计不弹）；②新号进图先落 NoticeScene，需回 noticeOk 才进 PlayScene（B 探针 :89-90 有处理，复用时别漏）。
- **状态**：[渲染] 提交；随下次部署上线（当前线上 af3ce8a 未含此修复）。
- **部署状态更正（12-01 22:0x）**：da8e8a9 已上线——`/api/version`=da8e8a9、`/api/status` 200（§236 修复随本包上线，上文「随下次部署」作废）。

## §237 移动端黑边手势：左滑带调光照 / 右滑带调音量（2026-12-01，用户提出，游戏内控制非系统亮度/音量）
- **驱动点（全部既有）**：光照=fogConfig.setFogLevel(lv,'alpha')（:77，缓存+落盘 jootm2.fog，当前档=MapActor.darkLevel :181，darkLevel=0 白天→HUD 提示「当前无黑暗层」无操作）；音量=SoundManager.setVolume(:565)+setBgmVolume(:571) 同 delta 同调、各自 LS 落盘。
- **实现**：新增 `frontend/input/EdgeGesture.mjs`（~230 行）：stage getBoundingClientRect 判黑带（宽 ≥24px 且 start 落点在带内且 y 在舞台上下沿内才接管，document 级 capture——黑带落点本就到不了 TouchControls 管线，零劫持）；单指 identifier 跟踪；增量映射满量程=1.4×舞台高；上滑=变亮(alpha 0.95→0)/变大(0→1)；竖向胶囊 HUD（金系刻度轨，松手 800ms 淡出）；window.__edgeGesture.state() 调试句柄。PlayScene.onEnter 挂载/onExit destroy（仅 +5 行）。
- **实测（8097 活服，844×390 hasTouch 横屏 + 竖屏 + 桌面三视口）**：①左带 alpha 0.320→0.111 回滑复 0.320、LS 落盘一致、HUD 截图在案；②右带 v 0.800→0.983/bgm 0.450→0.633（delta 相等）回滑复原、落盘一致；③舞台内 tap #tc-menu 系统菜单照常（不劫持）；④竖屏零变化无报错；⑤桌面进图无 pageerror。暗层=0 提示路径实测。
- **探针坑（记档）**：手势模块在 onEnter 的 gate.promise **之后**创建——探针必须等 `window.__edgeGesture` 就绪再采证，仅等 map ready 会首发打空（沿用探针三原则的时序坑新例）。
- **遗留**：APK WebView 真机待用户实测（Chromium 模拟触摸 vs 真机多指差异）；竖屏上下黑带映射未做；手感三常量（MIN_BAR_PX=24/SWIPE_FACTOR=1.4/FADE_MS=800）在 EdgeGesture.mjs 顶部可调。
- **部署状态（12-01 24:1x）**：342b749 已上线——`/api/version`=342b749、`/api/status` 200（黑边手势随本包上线，待用户 APK 真机手感反馈）。

---

## §238 mod 系统第一期：可开关内容包（2026-12-01，用户提出「结构类似 gamedata、支持新图像资源、尽量少改现有代码」，并点名参考 jootm2-ddtl 的 PNG 图集方案）

> **mod 相关事实的活文档已移至 `HANDOFF-MODS.md`**（结构契约/号段/用法/二期候选）；本节是首轮落地记录，后续 mod 轮次记在 HANDOFF-MODS 的「轮次记录」。

- **目录与开关**：`mods/mods.json` `{"enabled": ["<id>", …]}`（顺序=加载顺序，重启生效，本期无热切换）；`mods/<id>/mod.json`（图库声明 + 外观表）；`mods/<id>/gamedata/` 与仓库 gamedata 同构（只放新增行）；`mods/<id>/Data/` PNG 图集 + JSON 帧表。`mods/*` 已 gitignore（示例 mod 用 `node scripts/make_sample_mod.mjs` 重新生成，需要 ddtl worktree 的 sharp）。
- **新模块 `pyserver/mods.py`**：`ModSet.load()`（非法/缺失 id 跳过、`../` 穿越被 `[A-Za-z0-9_-]{1,40}` 拦下）、`Mod.version()`（Data + Map 目录内容指纹，拼进 URL 的 `?v=`，**不并入全局 asset-version**——那个一变客户端清空全部 WIL 持久缓存）、`layered_csv`（同主键行在首次出现位置用最后一次的值替换）。config 新增 `mods_root` / `mods` 字段（`--mods` CLI 可覆盖）。
- **服务端分层（改动每个 1~3 行）**：CSV 三表 `db.py _import_csv`（实测 300→303 items、208→210 monsters）；MapInfo/MonGen/MiniMap `gamedata.py parse_*`（标题/标志后层覆盖、门与刷怪累加）；`.map` 解析 `map_file_path/read_map/scan_available_maps/map_size`（mod 目录优先、本体垫底，_MAP_FILE_CACHE 的 key 加了 mods 维度）；MonItems `load_drop_tables`（同名文件后启用覆盖：242→244）；NPC 登记 `load_npc_spawns`（207→208）；NPC 脚本 `npc_script.load_script`（多带 `sub` 参数在 mod 的同名 Envir 子目录里先找——**mod 的 name.txt 优先于本体 name-map.txt** 是有意的：本体 xxx-0.txt 是按图分版本，mod 全图通用版应顶掉）。QuestDiary #CALL 子脚本未分层（mod NPC 用 #CALL 会找不到 mod 自己的子脚本，二期再补）。
- **资源索引**：`generate_resources_index(root, mods)` 把 mod 图集并进 resources.json——新 key 条目 `{"a": "mods/<id>/Data/x.json?v=<指纹>"}`；续接原版库另带 `"from": <起点>` 与本体的 `x`/`l`（前端 `getTexture(i)`：`i<from` 交给内部 WIL，`>=from` 查图集第 `i-from` 帧，调用点零改动）。mod 地图并进 `maps`。外观表 `looks: {monsters: {appr: {lib, offset}}, npcs: …}`。`gen_pack_manifest.py`/`warm_cf_cache.py` 用 `entry.get("x")`/字符串递归读索引，mod 条目不炸它们（未逐脚本验证，待下次打包时确认）。
- **图像层**：新增 `frontend/gfx/atlas.mjs`（AtlasLib，移植 ddtl-legend 同名文件 **MIT, Copyright (c) 2026 林星 (linxing)**，保留声明注释）：`getTexture` 返回值与 WIL 同构 `{canvas,px,py,width,height}`；补齐 ddtl 没有的 `loadIndex/prefetch/indexLoaded/imageCount`（boot 预热③、mapPreload、诊断面板会调）与 `lastError`（不逐帧打日志）；画布用 `wil.mjs` 新导出的 `createCanvas`（**HTML canvas**——ddtl 用 OffscreenCanvas 优先，与 PlayScene `_libUrl`→`toDataURL` 链路冲突，wil.mjs §注释有教训）；PNG 加载走 `createImageBitmap`。`Images.mjs getLib` 按 `urls.atlas` 分支（续接库先建 WIL 垫底）。
- **号段（用户授权自定）**：怪物 Appr≥1000（现有最大 903 沙巴克城墙）、NPC Appr≥200（现有最大 45）、物品 Looks≥10000。`actorData.mjs` 的 `getMonImgLib/getMonOffset/getNpcOffset` 先查 `resource.mjs modLooks()`（resources.json 的 looks），原版号不受影响（实测 appr900→effect、appr19→mon2、NPC appr10 offset=600）。
- **静态路由**：`/resources/mods/<id>/...` → `mods_root/<id>/...`（net.py 复用 `_serve_file`，穿越防护同源；实测 200/404/穿越全对）。mod 的 .png/.json 命中既有 immutable/短缓存分档。
- **实测（8091 活服 + Playwright，`data/mod_e2e_probe.py` 16/16 PASS，截图 data/mod-*.png）**：图集真像素解码、续接库双向（10000 出 mod 图、117 木剑走 WIL）、号段注入与原版不受影响、`_libUrl` toDataURL、进游戏后场景里见 mod NPC 药师·老林（appr200）与角兽群（appr1000，25/25 血条正常渲染）、GM @制造 三种 mod 药进背包且粉红图标出格子（续接图库在真实背包 UI 生效）。**关 mod 回归**：`{}` 后索引回 58 库无 looks、CSV 300/208、掉落 242、NPC 207，全量消息回归失败项与开 mod 时逐条相同（基线既有：技能修炼 3 条 + 未覆盖 afk/onlineList/queryUserState/tokenLogin，非本分支引入）。
- **离线回归**：`test_pyserver.py` 新增 `[9] mod 系统` 21 断言（分层/覆盖/指纹/穿越/索引合并），全量 **149 PASS / 0 FAIL**；`test_tick_systems.py` 189 PASS / 1 FAIL（「MonItems 尾随空格」为基线既有，stash 对照确认，与本分支无关）。
- **遗留（二期候选）**：mod 自带动作表（现在必须套 MA14/MA50 等，每怪 440 帧）；QuestDiary 分层；运行期热开关；mod 美术版权与入库策略（当前 mods/ 不入 git）；关 mod 后玩家背包遗留 mod 物品的表现未测（模板查不到时的行为沿既有路径）；`gen_pack_manifest`/`warm_cf_cache` 对 mod 条目的处理未逐脚本验证。
- **未部署**（仅本地分支 feat/mod-system）；mods/ 目录不在镜像内——**部署时 mods/ 与 resources/ 同待遇，需 scp 或另行挂载**（部署机制二期定）。

## §239 八项反馈修复：视觉/托管补给/掉落极品与局部倍率/移动端智能施法（2026-12-03，用户一次提出 8 项，多 Agent 并行）

- **范围与依据**：本轮先只读对照 Delphi 原版取证，再按文件所有权分 A 视觉 / B 掉落 / C 托管 / D 触屏四路实施（A 完成后 D 接续 `PlayScene.mjs`；B 的 WeaponStrong 在 A 之后单独接 `handlers_combat.py`）。未改 `HANDOFF.md` 与 Java `src`，未部署，`mods/mods.json` 的本地改动未夹带。
- **雷电画面劈两次（声音正确）**：根因是 `magicFire`（非 fly 命中特效 + 唯一雷声）与延迟 `attack` 的 `_attackHit()` 各建一次命中特效（相差约 200ms）。改为非弹道视觉只由 `magicFire` 创建、弹道（火球/灵魂火符）仍由落地爆炸；`_attackHit` 只留受击动作与伤害飘字。不按时间/坐标去重。`PlayScene.mjs` `_attackHit`。
- **死亡怪轻微位移**：`move` 写的 `_fromX/_moveAt` 在 `death`、corpse `entityAdd`、`digUp/alive` 处未清，渲染仍对尸体应用插值。新增 `_clearMoveInterpolation()` 在死亡/尸体/出土/复活入口清理；渲染对 `_corpse||alive===false` 强制零 offset；`move` 对已死实体直接忽略。正常活怪/玩家插值不动。
- **僵尸出土未爬完就位移**：出土动画为 MA23 death 段 20 帧×100ms（`_deathSegMs` 按段表算，不硬编码），服务端原版节拍约 1000ms 允许移动（`world.py` 不改）。前端每实体加单槽 `_pendingMove` + `_actionUntil`：出土/复活期间 move 只覆盖缓存，到期转 stand 后把最新绝对坐标交回普通 move 路径；death/remove/新动作清槽，不建历史队列。
- **诱惑之光跟随**：原版 `PlayScn.pas:1459-1466` 特效绑 TargetActor，`magiceff.pas:803-815` 每帧读目标 `m_nRx/m_nRy` + 行走偏移。服务端 `magicFire` 增加可选 `targetId`（有有效目标才带，纯增量，不改伤害/耗蓝）；前端仅 `magicId===20` 的 hit 特效每帧取目标当前坐标与插值偏移，目标消失回退创建时固定点。
- **离线挂机买药档位**：实际采购在 `afk.py` 离线补给（在线托管只喝背包现有药）。原 `_supply_pick_offer` 按单瓶最低价，22 级法师（maxMP=323）会买小蓝。新增纯函数 `_pick_potion_grade`：红/蓝各自排除双回药，目标恢复量 = `max_hp/max_mp × 40%`，选达到目标的最小档、无档可达则选最强档；先定档再过滤 offers 后调 `_supply_pick_offer`（缓存商人只能同档命中，不串档）。职业红蓝数量/解捆/卖弱留强/熔断不变，无新配置。
- **托管「修装备」去耐久阈值**：用户确认保持一次性命令。`autopilot.py` 删除 `MAINT_REPAIR_DURA_PCT=50`，`_repair_pick` 与 `start_maint` 预检统一 `dmax>0 and dura<dmax`，满耐久跳过，文案改「磨损装备」。**不加 autoRepair、不持久化、不改离线 50%/25% 阈值**。
- **怪物掉落普通极品（原版有，已加）**：原版 `UsrEngn.pas:1578-1589` 每条适用掉落独立 `Random(10)=0` 后 `RandomUpgradeItem`；属性表 `ItmUnit.pas:183-369`，点数是 `GetRandomRange` 的 n 次 Bernoulli（非均匀）。`world_extra.monster_drop_instance` 为怪物掉落专用（普通死亡与挖尸共用），不走通用 `new_item_instance`（商店/GM/任务不产极品）；覆盖 StdMode 5/6/10/11/15/19/20/21/22/23/24/26 的 AC/MAC/DC/MC/SC 上限、攻速、准确、耐久与 Source。实例用独立 `add*` 字段（不复用 `upDc/upMc/upSc`），接入 `recompute`、`instance_json`、出售估价 n14、JSON 持久化。武器 `btValue[7]→Source` 正值经 `handlers_combat._weapon_strong()` 并入 WeaponStrong 减磨损（`wear>0` 闸门保证不反向加耐久）。
- **僵尸技能书恢复 + 局部倍率**：逐字节恢复 `e2df41e^` 的 11 个 MonItems（僵尸1-5/10-50/尸王），严禁重跑非幂等黄圈烘焙脚本。`config/game_rates.json` 新增 `local: [{name,monsters,stdModes,rate}]`，`DropRates.probability/hit` 末尾加可选 `std_mode`（旧调用兼容），普通死亡与挖尸都传模板 StdMode；顺序为全局/物品/怪物 → 唯一 local → 周末/精英 boost，封顶 100%；重叠/非法规则整份拒绝回退全 1.0。默认僵尸技能书 `rate=1.0`（即恢复后的原版），需要时改配置即可再调。
- **移动端智能选目标（用户拍板）**：仅触屏技能按钮传 smart（物理 F 键/桌面不传）。单体攻击（火球/大火球/施毒/雷电/灵魂火符/诱惑/圣言）：显式/悬停 > 有效 castTarget > 屏内最近活怪；**并额外要求距自己 ≤8 格**（服务端施法半径，避免屏内 9~11 格白扣蓝）；排除死怪/尸体/玩家/自家宝宝。治愈术：显式/悬停/castTarget 中的合法友方，否则自己（不搜最近友方）。无合法目标时在设 `spell` 动作之前提示并 return，零发包/零耗蓝/无动作锁；全程不写 chaseTargetId、不发 attack/move。其他技能保持原语义。
- **验证数字（Python 3.10 服务端 / 3.9 Playwright）**：视觉专项 `test_visual_fx.py` 21/0；`test_spell_fx.py` 20/0；掉落专项 `test_drop_extras.py` 69/0；触屏智能 `test_touch_smart_target.py` 32/0；`test_touch_controls` 36/0、`test_touch_spell_menu` 20/0、`test_ground_book_icon` 5/0；`test_corpse_fx` 8/0、`test_pvp_death_visual` 11/0、`test_multiplayer_sync` 35/0；托管 `test_afk_supply` 90/0、`test_afk_maintain` 53/0、`test_autopilot_maint` 78/0、`test_autopilot_maint_ws` 7/0、`test_autopilot` 66/0；掉落相邻 `test_elite_monster` 40/0、`test_rare_mob` 27/0、`test_weekend_boost` 31/0、`test_weapon_upgrade` 52/0、`test_slave_protection` 22/0；`test_durability` 19/0（新增 addSource 断言）。
- **离线总回归**：`test_pyserver.py` 149 PASS / 0 FAIL；`test_tick_systems.py` 189 PASS / 1 FAIL（「MonItems 尾随空格」基线既有）。**活服 8094/8095**：`test_pyserver.py --live` 156/0、`smoke_ws` 协议层全通、`test_all_messages.py --live` 115 PASS / 3 FAIL + 未覆盖 afk/onlineList/queryUserState/tokenLogin——均为 §3/§6 记录的基线既有。
- **已知非本轮问题**：`test_death_drop.py` 20/9 FAIL 为既有测试与实现口径不一致（测试仍按 GameOfMir `nGold>=m_nGold` 拒绝，实现自 2026-11-26 起按火炬口径允许全丢，见 `world_extra.drop_gold` 注释），本轮未触碰 `drop_gold`，未改该测试。`test_skill_books.py` 的 `KeyError: '书'` 属 balance 分析数据环境问题，非本轮改动导致。
- **未部署**；工作树含本轮全部改动与用户本地 `mods/mods.json`（未提交），提交需按 A/B/C/D 文件范围拆分并等用户确认（掉落恢复/极品属数值玩法变更）。

## §240 运维日志补全：AFK 买药明细 + 掉落极品字段（2026-12-03，用户要求；另查证原版极品面板标识）

- **AFK 买药日志**：此前 `data/afk-logs` 只有 `supply_begin/end/fail`、`scroll_buy`、`junk_drop`、`repair` 等，买的是什么药无从回溯。`afk.py _supply_buy_once` 实际下单处新增 `potion_buy`：`item/index/n/price/cost/goldBefore/gold/recover/resource(hp|mp)/npc`。回城卷仍走 `scroll_buy`；护身符未单独加事件。
- **掉落极品日志**：`world_extra.drop_loot` 与 `roll_butch_loot` 共用 `_precious_log_fields`，极品实例在既有 `drop`/`butch` JSONL 上追加 `precious:true`、`add:{addDcMax,...}`、`dura`/`duraMax`；白板不写这些字段，旧日志结构不变。真实 `OpsLog` 落盘验证：`{"kind":"drop","item":"裁决之杖","precious":true,"add":{"addDcMax":13,...}}`。
- **原版极品面板标识（只查证，未改实现）**：原版 `Client/FState.pas GetMouseItemInfo` 物品名 = 标准名 + 空格，无「极品」后缀；名字颜色正常 `clWhite`、耐久=0 时 `clRed`（:3449-3452）。属性由 `Item.GetItemAddValue`（`ItmUnit.pas:117-157`）并入 AC/MAC/DC/MC/SC 上限后显示，极品只表现为数值更高。`(*)` 前缀仅 `StdItem.Reserved & 1`（btValue[10]≠0 的未鉴定系统 `RandomUpgradeUnknownItem`，:4039-4040），普通 1/10 极品不触发。武器正 Source（btValue[7]）面板不显示（只显示负 Source 的强度/神圣）。本服 `_itemDesc` 同口径，无「极品」标识。
- **验证**：`test_afk_supply` 92/0、`test_drop_extras` 73/0、`test_ops_log` 25/0、`test_afk_log` 50/0、`test_afk_offline` 57/0、`test_pyserver` 149/0；掉落相邻 `test_death_drop` 32/0、`test_elite_monster` 40/0、`test_weekend_boost` 31/0、`test_rare_mob` 27/0、`test_repair` 46/0。
- **部署状态**：代码提交 `baadf2c` 未部署；线上运行版本仍为 `8ba41a4`。

## §241 挂机补给优先买药包并按负重限购（2026-12-03，用户反馈「法师耗药快，买几瓶很快没了」）

- **货源**：原 `_supply_potion_offers` 只收 StdMode 0 散药，药包（StdMode 31，shape 100-105）永远不买。新增 `_supply_pack_offers`，用 `potion_pack_target`（UnbindList shape→药水模板）识别「包→6 瓶」；`PACK_CONTENTS=6` 与 `handlers_items._unbundle_item` 一致。
- **选档与优先**：`_plan_potion_purchase` 把药包内容按 6 瓶并入 `_pick_potion_grade` 选档；同档同时有散药与药包时优先药包（缺口 ≥1 包），缺口 <1 包且散药有货则买散药（不为 1 瓶多花一包钱）；只有包时缺口 1 也买包。
- **负重**：原版 `ObjNpc.pas:1955 IsAddWeightAvailable`（`ObjBase.pas:2085-2090`）= 背包重量+新增 ≤ MaxWeight。药包比内容重（大包 20 / 6 瓶强效 18），按**包重**做预算；目标档放不下回退同档散药，再退「放得下的最强单回散药」，全放不下则 `_supply_fail('负重已满…')`。`_supply_buy_once` 再按 `bag_weight + n×weight <= max_weight` 限购（双保险）。
- **计数口径**：补给触发与买入目标都改为「散药 + 未拆包×6」(`count_packed_potions`)；只带包不会再被误判缺药而反复回城。实际喝药仍走散药，缺散药时 `AutoPilot._maybe_unbind` 会自动拆一包（离线战斗复用该逻辑，已验证）。
- **测试**：`test_afk_supply` 新增 3c/3d 与第 4 节改写，101 PASS / 0 FAIL（包优先、缺口 1 买散药、负重 19 回退散药/20 优先包/0 报负重、只带包不误触发、缺散蓝自动拆包 +6）；相邻 `test_afk_maintain` 53/0、`test_autopilot` 66/0、`test_autopilot_taoist` 28/0、`test_autopilot_maint` 78/0、`test_afk_offline` 57/0、`test_afk_log` 50/0、`test_bag_capacity` 8/0、`test_pyserver` 149/0。
- **已知差距**：服务端 `_buy_item` 仍未按 `IsAddWeightAvailable` 拦截超重购买（手动购买可超重）；本轮只让 AFK 自限，未改通用购买逻辑。
- **未提交、未部署**。

## §242 GAME 原版规格评审与文档职责分离（2026-12-03，用户拍板）

- **职责边界**：`GAME.md` 只维护稳定的原版行为、蓝本差异与证据，取得新原版证据时阶段性更新；`HANDOFF-PYSERVER.md` 维护当前实现、用户拍板、已知差异、每轮修改与验证数字。测试 PASS/FAIL、提交 hash、当前失败清单、消息/条目数量和修复进度不得写进 GAME。`CLAUDE.md` 已把该边界写成可执行规则。
- **蓝本纪律**：火炬 `Source/` 是本服原版对齐权威，GameOfMir 仅旁证；两套 `.pas` 行号不可混用。评审实测火炬 `ObjBase.pas` 14677 行、`M2Share.pas` 691 行，旧 GAME 大量 `ObjBase:20000+`/`M2Share:2000+` 实为 GameOfMir 行号。GAME 的 L1 表、正文引用与公式表已按“火炬/GameOfMir”拆分，未核火炬的条目明确保留待核，不再统称原版共同行为。
- **本轮直接源码纠正**：火炬走 1 格/跑 2 格（`ObjBase.pas:6202-6244/:6270-6345`），不是走跑均 1 格；魔法对动物 ×1.2（`:7403-7405`）；诱惑上限 `2+shocklevel`（`Magic.pas:109`）；耐久归零保留装备，删装备代码被注释（`ObjBase.pas:3492-3511/:3533-3555`）；安全区是 `Lawfull` + 红名点/StartPoints ±10 写死（`:3818-3839`）；小地图 249 与 252 分属 ActorList/ViewList 绘制路径（`Client/PlayScn.pas:668-703`），252 不能写成自家宝宝蓝点；`FilterShowName` 火炬零命中。完整稳定规则见 GAME，本节不复制公式表。
- **当前实现不变**：本轮是文档评审与修订，未改玩法代码。§230 的诱惑固定 5、§232 的魔法对动物 ÷1.2 均保留用户已拍板的 `[实现: 本服定制]`，但不再称为火炬原版；是否按火炬改跑步、耐久、宝宝小地图等需另立任务并做活服验证。
- **商店价格勘误**：火炬 `ObjNpc.pas:1931-1949` 实读确认，普通买入 `Round(Price/100*PriceRate)`；城堡管理商人卖给本行会成员时 `max(60,Round(PriceRate*0.8))` 是折扣费率下限，不是玩家卖价；玩家卖物通用入口为 `Round(Price/2)`。GAME 与 `docs/DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md` §3.3 已同步修正；本轮未改本服商店代码。
- **易变状态归位**：GAME 已删除 `test_death_drop` 当时失败数、46 类消息、提交级修复进度、当前 elite/周末数值及 `[实现:…]` 跟踪。评审时当前状态仅在此留档：`test_death_drop` 复跑 **32 PASS/0 FAIL**，`test_pyserver` **149 PASS/0 FAIL**，`MIGRATED_TYPES` 为 **63 类**；这些数字后续变化时只更新 HANDOFF，不回写 GAME。
- **验证边界**：本轮关键结论均由 GB18030 解码后的火炬 `.pas` 直接复核，GameOfMir 只作冲突旁证；没有运行原版实机，`VERIFIED=0` 不变。未核完的命中/幸运、魔法盾、升级回复、火炬极品与部分 tick/回复公式已列入 GAME `UNKNOWN`，不能因本轮未报错而视为通过。
- **未提交、未部署**；用户本地 `mods/mods.json` 改动未触碰、未夹带。

## §243 移动触屏 UI 外移到画面外控制栏（2026-12-03，用户要求「整体外移到两侧黑边，避免压原生 UI」，方案经 HTML 预览确认）

- **根因**：触屏控件原先全部 `stage.appendChild` 进 800×600 逻辑层，缩放后摇杆/攻击/技能/药/包/图/单/说压在游戏画面与原生 HUD 上；4:3 平板没有黑边，竖屏则直接无空间。
- **产品决策（用户拍板）**：4:3 平板也固定预留左右侧栏（主动缩舞台）；竖屏不做「请横屏」，改上下控制栏，同样保证控件不压画面。
- **舞台预留**：`core/viewport.mjs` 新增 `setInsetsProvider(fn)`；`fitStage` 用 `innerWidth/Height - insets` 计算可用区并在其中居中，insets 非零时自动倍率下限 0.5→**0.35**；insets 全零时公式与旧版逐字等价，桌面零变化。`main.mjs` 在 `fitStage()` 之前加 `body.touch` 并注册 `touchInsets`，登录/选角也预留，进游戏不跳变。
- **几何规则**：横屏 `rail = clamp(104, round(vh*0.18), 168)`，左右各一条；竖屏 `top = clamp(48, round(vh*0.08), 72)`、`bottom = clamp(120, round(vh*0.2), 190)`，并叠加 iOS `env(safe-area-inset-*)` 探针（零尺寸 div 读 computedStyle）。实测：844×390→栏 104、舞台 520×390（k=0.65）；1280×390→栏 104、舞台 520×390；1180×820→栏 148、舞台 884×663；390×844→上 67/下 169、舞台 390×292；320×568→上 48/下 120（§244 起下栏最小 160，舞台仍 320×240）、舞台 320×240。
- **DOM 与行为**：`TouchControls` 根节点改为 body 级 fixed 层 `#touch-ui`（z-index 60，pointer-events 仅按钮/摇杆开启），四个容器 `#touch-rail-left/right`、`#touch-bar-top/bottom`；按钮只建一次，`layout()` 按舞台矩形重排并互相 reparent，`onStageFit` 触发。保留全部既有 id（`#tc-attack` 等）、`#touch-move-zone`、新 `#touch-stick`，`direction()/running()/consumeSwallow()/enabled/destroy()` API 不变，`PlayScene` 未改。摇杆改固定底座，向量按 CSS px 计算（不再 `toLocal`），死区 0.24、跑步阈值 0.72 不变。
- **极矮横屏**：`vh<385` 时切 compact——功能键（包/图/单/说）移到左栏、技能+攻击留在右栏，避免右栏三组超屏；844×390 及以上维持预览确认的「右栏功能/技能/攻击」。
- **黑边手势**：`EdgeGesture._onStart` 对 `#touch-ui` 内起点直接 return，按钮/摇杆拖动不再误调亮度/音量；空白侧栏仍可手势。竖屏 `#rotate-tip` 横幅 CSS 移除（否则盖住上栏）。
- **测试**：新增 `scripts/test_touch_rails.py` **39/39**（五尺寸矩阵无控件交叠、舞台 4:3、back buffer 800×600、视口 800×445、横竖切换回收、按钮拖动不启手势、空白侧栏可调音量、截图 `data/touch-rails-*.png`）；既有 `test_touch_controls` **36/36**（摇杆常显断言已改）、`test_touch_spell_menu` **20/20**、`test_touch_smart_target` **32/32**；四个改动 `.mjs` `node --check` 通过。
- **已知边界**：iOS 真机刘海/地址栏伸缩只做了 env 探针，Chromium 无法完全模拟，需用户真机确认；320×568 等超小屏可玩但字小；背包/商店等临时弹窗仍在舞台内（本次只外移常驻控件）。
- **未部署**；`frontend/*`、`scripts/test_touch_*` 为本次范围，用户本地 `mods/mods.json` 未夹带。

## §244 触屏技能键常显并显示技能名，更多展开 4-6（2026-12-03，用户反馈「技能 1/2/3 默认都显示，绑定后显示名字，更多展开 4/5/6」）

- **常显与扩展**：技能 1/2/3 不再藏进「更多」，默认常驻；新增 `#tc-s4/#tc-s5/#tc-s6`，由「更多」与「说」一起展开/收起。`bind` 循环改为 1..6，F1-F6 均走既有 `_castFromSlot(n, true)`。
- **技能名**：`TouchControls.shortSkillName(magicId, fullName)` 内置 MagId→短名映射表（1 火球、2 治愈、3 剑术…31 魔盾、32 圣言、33 冰咆，共 33 条，最多 2 字）；未列出的技能回退服务端全名截前 2 个 Unicode 字符。未绑定槽仍显示「技N」，按钮 `title` 带全名与 F 键。
- **刷新链路**：PlayScene 构造 TouchControls 时传入 `skillAt(n)`（按 `self.skills[].key` 查 magicId/name）；`stats.skills` 更新处调用 `touch.refreshSkills()`，F11 改键/学新技能由服务端下发的 stats 自动刷新，无需轮询。
- **展开布局**：横屏右栏技能组默认纵向三键，展开后变 2 列网格（六键 + 更多仍放得下，844×390 不超屏）；竖屏下栏展开后技能行换行成两行，攻击键留在右下。竖屏下栏最小高度 120→**160**（320×568 舞台仍为 320×240，未被压缩），保证小屏展开也不裁切；技能/攻击在竖屏按 `--rail` 收敛尺寸。
- **测试**：`test_touch_rails` 增至 **49/49**（新增技能短名映射 `['火球','雷电','治愈','魔盾','技5','技6']`、真实 `stats` 消息触发刷新、展开态 844×390/390×844/320×568 六键无交叠与截图 `data/touch-rails-expanded-*.png`）；`test_touch_controls` **37/37**（断言改为 1-3 常显、4-6+说默认收起）、`test_touch_spell_menu` **20/20**、`test_touch_smart_target` **32/32**；`node --check` 通过。
- **已知边界**：竖屏 390×844 展开态两行技能 + 攻击刚好压进下栏（166/169），刘海与地址栏伸缩仍需真机确认。
- **未部署**。

## §245 召唤兽死亡不再变无主野怪刷回比奇城（2026-12-03，用户五项反馈只修第五项）

- **查证结论（另四项不动）**：比奇矿区 MonGen 与火炬原版逐条一致（唯一偏差是 22 条 0 系精英 ZenTime 被拉长到 120 分钟）；一层东传送员是原版付费 NPC（D402，20 万金币 + 东矿区凭证 → T215）；组队经验共享 12 格切比雪夫与原版 `ObjBase.pas:3640/3651` 一致；刺杀剑术是开关类不耗蓝（`ObjBase.pas:9408-9421`），本服早已对齐。
- **根因**：`spawn_summon()`（`world_extra.py:1292-1312`）造宝宝时既不设 `no_respawn` 也不设 `spawn_map`。召唤兽战斗死亡走 `kill_monster()`（`:991-992`）按野怪排 15 秒重生，`_respawn_dead()`（`world.py:2927-2968`）新建 **master_id=-1** 的无主同名怪，`home = spawn_map or default_map` 回落到默认图比奇省，且可无限循环。进程内探针复现：连杀 3 轮刷出 3 只无主变异骷髅，在 D515 召唤杀死后复活体仍落 map 0。
- **修复四处**：① `spawn_summon` 构造传 `no_respawn=True, spawn_map=owner.map`（并注释原版 MakeSlave/SlaveList 语义）；② `kill_monster` 的重生条件加 `m.master_id < 0`；③ `_respawn_dead` 对 `master_id >= 0` 兜底跳过；④ 诱惑兽路径 `handlers_combat.py:1923` 同步置 `no_respawn=True` 与 `spawn_map=target.map`。
- **原版依据**：`Magic.pas:916` MakeSlave 上限 1；`ObjBase.pas:7693-7696` 死亡出 SlaveList、`:7588-7591` 死尸 MakeGhost、`:6005-6013` 登出 ClearAllSlaves——召唤兽死亡不生成无主同名野怪。托管道士 10 秒重召（`autopilot.py:135`）是有意设计，未改。
- **回归**：`test_slave_protection` **27/27**（新增 [10] 召唤兽死后 15 秒无无主同名怪、[11] 普通野怪仍正常补刷）、`test_pyserver` 149/0、`test_all_messages` 全过、`test_autopilot_taoist` 28/0、`test_pet_drop_pickup` 8/0、`test_stick_monster_pet` 4/0。`test_tick_systems` 189/1，唯一失败是既有坑 §23 的「MonItems 文件名尾随空格（洞蛆1 .txt）」匹配，与本修复无关。
- **运维**：修复上线后比奇城已刷出的存量无主骷髅不会新增强，现存活体需 GM 定向清场（非代码问题）。
- **未部署、未提交**。

## §246 Wiki 地图刷新时间 + 组队邀请同队/队员拉人修复（2026-12-03，用户第 6/7 项）

- **第 6 项 wiki 刷新时间**：`scripts/gen_website.py` 的 `spawns` 元组第 6 位存 MonGen 第 7 列 ZenTime（分钟），新增 `map_spawn_iv[mid][mon]` 索引；`_apply_policy` 剥离后同步重建。地图列表 `maps.html` 加「刷新(分)」列（同图多档以 `/` 分隔），地图详情页刷怪表加同名列，地图覆盖层刷新点 tooltip 加「刷新 N 分钟」。已用 `gen_website.py --skip-existing-maps` 重建 `data/website`（766 页），核对 `maps.html` 与 `maps/D401.html` 均出现该列/提示。**未发布 list2**（用户未要求）。
- **第 7 项组队邀请**：查证确认主路径 `handlers_social.py:163` 已拒「目标已在队」、`join_party` 有幂等，用户观感来自 UI 无队伍状态 + 三处真实缺口：
  1. `_party_invite` 不查邀请人身份 → 队员也能拉人（原版 `ObjBase.pas:13847-13850` 仅队长可加人，GROUPMAX=11）。已补队长校验与人数上限。
  2. `_party_accept` 接受人已入队时走 `create_party` 直接覆盖 `parties` 索引 → 一人同属两队。已补「你已在队伍中，请先退队。」（`ObjBase.pas:13882-13885` -3）。
  3. `world_extra.create_party` 加幂等防御，任一方已在队返回 None；`service.on_disconnect` 清掉本人发出的未处理邀请。
  UI：`_online_list` 载荷带 `inParty`，`TradePartyUI._renderOnlineList` 对已入队者显示灰「队伍中」而非邀请按钮。
- **回归**：`test_trade_party` **48/0**（新增 [15] 队员邀请被拒、[16] 目标已在队、[17] 接受人已在队不覆盖索引）、`test_pyserver` 149/0、`test_all_messages` 全过、`test_multiplayer_features` 43/0、`test_trade_party_ui` 24/24（Playwright 3.9）、`node --check` 通过。`test_multiplayer_ui` 19/22，3 项失败在未改动的装备窗/Ctrl+右键路径（13 槽 tooltip、DUserState1 布局、queryUserState 合成命中），与本轮改动无关。
- **未部署、未提交**。

## §247 召唤兽升级：颜色即时刷新 + 白骷髅 race 映射修正（2026-12-03，用户第 8 项）

- **查证结论**：召唤兽与诱惑怪**都会升级**，本服链路完整——`world.py:4002-4011` 宝宝击杀后主人得经验、`_gain_slave_exp` 同时给宝宝 slave exp；上限 `slave_make_level*2+1`（原版 `ObjBase.pas:3681-3688`）。用户「体感不升级」来自两处对齐缺口，已修：
  1. **升级颜色不即时下发**：原版 `GainSlaveExp` 升级即 `ChangeNameColor → SM_CHANGENAMECOLOR` 广播（`ObjBase.pas:3687/3873-3875/12755-12760`）；本服 `_apply_slave_level` 原来只 `send_stats`，而 stats 怪物分支不含 nameColor，brief_json 的 nameColor 只在 entityAdd 时发 → 要等宝宝出视野再进才变色。`world.py:4103` 改为 `send_stats(slave, {"nameColor": SLAVE_COLORS[lv]})`（extras 通道 `:2198-2199` 已支持，前端零改动）。
  2. **白骷髅走错升级公式**：`_apply_slave_level` 原条件 `race in (86,113)`，86 是 RC_SKELETON（普通野怪骷髅），真正召唤的变异骷髅是 race=100=RC_WHITESKELETON（`Monster.csv:43`、`Grobal2.pas:1282`）→ 一直拿通用公式 `DC+=2*lv`。改为 `race in (100,113,114)`，并按原版 `:3705/:3709` 修正取整时点 `Round(base*(0.3+lv*0.1))*lv`。DC/HP 成长随之提高（道士战力增强，属对齐原版，不是拍脑袋调数值）。
- **保留未改的两处数值差异（需用户拍板）**：升级阈值 `NextExp` 原版用宝宝自身 `Abil.Level`（`ObjBase.pas:3676`），本服用被杀怪 `level`（`world.py:4084`）；原版 `MakeSlave` 初值 `SlaveExpLevel=slevel`（技能等级，`ObjBase.pas:5991-5992`），本服从 0 起步。两者都影响升级速度/初始战力，未获明确授权不动。
- **回归**：`test_tick_systems` **190 PASS / 1 FAIL**（新增断言「升级 stats 即时下发新名字颜色」通过；唯一失败仍是既有 MonItems 尾随空格坑 §23）、`test_slave_protection` 27/0、`test_autopilot_taoist` 28/0、`test_pyserver` 149/0、`test_all_messages` 全过。
- **未部署、未提交**。

## §248 触屏五项：摇杆反向 / 快捷键1-6 / 技能CD验证 / 瞬息移动 / 火球不打守卫（2026-12-03）

**用户报告五项，以下逐项结论与处理。未部署、未提交。**

1. **摇杆起步反向**（真 bug）：`TouchControls.mjs` 固定底座在 `pointerdown` 用落点相对几何中心的偏移立即算方向，手指按偏就先反向动一下。改为浮动原点——落点即基准、按下瞬间 dx=dy=0、knob 归位，`pointermove` 才按相对位移算方向。`test_touch_controls` 新增「按偏时按下瞬间无反向移动」断言。
2. **单药按钮 → 快捷栏 1-6**：移除 `tc-potion`（原只调 `useQuickSlot(0)`），新增 `tc-q1..tc-q6` 对应 `onQuickSlot(0..5)`，横屏挂左栏两列网格、竖屏顶栏一行六个；竖屏原功能键（拾/包/图/单/说）移到底栏独立行，底栏高度 ×1.18 并同步 `touchInsets()`。先试两行顶栏在 320×568 压画面（47/49），改单行顶栏+加高底栏后 49/49。
3. **技能 CD——用户要求验证，验证结论「CD 存在但未暴露」**：进程内实测火球 Delay=600ms、瞬移 500ms，同 tick 连发第二次零广播（CD 生效）；但 ① CD 内**静默丢弃**无提示、② 无原版全局跨技能 `LatestSpellTime`（火炬 `ObjBase.pas:9389-9406`，DelayTime+800ms）——火球后立刻雷电两发都出去。故「按多快放多快」的体感来自缺少全局节流与反馈，不是没有 CD。**本轮按用户「验证」要求未改施法节奏**；要补全局节流需同步放宽托管 `_spell_ready`（坑 §36/§43），另行拍板。
4. **法师瞬息移动放不出来**（两个叠加根因，已修）：
   - 自施技能却走鼠标落点：触屏 `_lastMouse=(0,0)` → `_gridFromXY` 算出十几格外，服务端 8 格半径（Magic.pas:266）拒收、白扣蓝。虽有 `SELF_MAGICS` 集合含 21，`_castMagic` 却没用它；现自施落点一律取自己脚下。
   - 随机传送失败（原版 `Random(11)<4+slevel*2`，lv0 失败率 36%）时 CD 已在掷骰前写入且静默吞；现失败撤销 CD 并广播 `spellFail`，`_finish_cast` 加 `keep_cd` 参数防止末尾重写。
5. **火球攻击弓箭手但不掉血**（用户定制，非原版保真）：弓箭护卫/弓箭手 race=112、MAC20/30，低级火球伤害被扣成 0；原版 `IsProperTarget` 对 race112 返回 TRUE，本服选敌链路一致。按用户要求改为不选守卫：前端 `GUARD_RACES={11,12,20,112}` 三处过滤（悬停 `_onMouseMove`、智能选敌 `_smartAttackValid`、显式/锁定目标），服务端 `handlers_combat.py` 权威兜底作废守卫 targetId（治疗系豁免）。正常怪（祖玛弓箭手 race104）与 PvP 不受影响。

- **改动文件**：`frontend/input/TouchControls.mjs`、`frontend/scene/PlayScene.mjs`、`pyserver/handlers_combat.py`、`scripts/test_touch_controls.py`、`scripts/test_touch_rails.py`、`scripts/test_touch_smart_target.py`、`scripts/test_spell_fx.py`。
- **回归**：`test_touch_controls` 38/0（新增摇杆按偏无反向）、`test_touch_rails` 49/49、`test_touch_smart_target` 37/37（新增守卫排除 + 瞬移自施落点）、`test_spell_fx` 25/0（新增守卫服务端作废 + 瞬移失败不吞 CD）、`test_pyserver` 149/0、`test_tick_systems` 190/1（既有尾随空格坑 §23）。`test_all_messages` 既有 3 FAIL + 消息未覆盖四类型（§549 基线确认与本轮无关）；另「施毒术毒怪不回归」用例原靶怪恰是弓箭护卫 race112，被守卫过滤误伤，已把该用例靶怪临时改 race83 稻草人（保持 PvE 毒链路验证意图）。守卫 AI 与 Bot 还手项偶现，重跑确认属随机抖动。`node --check` 两文件通过。临时 CD 探针已删。

## §249 提交与部署：§245–§248 上线（2026-12-04）

- **提交**：`e9335b9 [修复] 召唤兽复活升级、wiki刷怪时间、组队邀请与触屏五项`，18 文件 / +454 -70；§245–§248 一并入库。`mods/mods.json`（启用 `chenchen` / `chenchen5`）按用户指示**保留本地未提交**。
- **部署**：部署前本地 Docker daemon 未运行，启动 Docker Desktop 后执行 `scripts/deploy_image.sh`；短 hash + `latest` 双标签推 ACR，阿里云 pull/tag/compose up -d 成功。
- **验证**：线上 `GET /api/version` 的 version=`e9335b9`（builtAt `2026-12-04T02:48:23`），`GET /api/status` 返回 200；按约定未做全量深度回归。
- **注意**：本节在提交完成后追加且未再提交，以保持 HEAD 与线上 version 一致。

## §250 尸王经验上线、0 系精英 ZenTime 还原、按图刷新速度倍率（2026-12-04）

- **尸王经验（已提交+部署）**：`gamedata/mud2/DB/Monster.csv` 两行 Exp 补齐少写的 0（尸王 240→2400、尸王1 300→3000），提交 `baaca9b [调整] 尸王经验值补齐缺失的 0`，线上 `/api/version`=baaca9b、`/api/status` 200。
- **wiki 发布（已完成）**：`mir2-wiki/` 四次更新——`3e8698c`（HTML/资源批次1，180 文件）、`9b128de`/`5fc1c30`（地图 PNG 各约 150 文件，因脚本 60MB 上限拆两批，每批带一份 index.html 满足「产物须含 HTML」的校验）、`7b4c920`（ZenTime 还原后 26 个页面补发）。四次 commit 全部只改 `mir2-wiki/`，其他同级目录零改动；线上逐页 200，D001 显示「刷新 60 分钟」、D401 显示「刷新 80 分钟」。
- **0 系精英 ZenTime 还原（未提交）**：`gamedata/Mir200/Envir/MonGen.txt` 62 行从 120 分钟还原到历史原值——`cc4c70b`（59 行）与 `ce60adc`（3 行）的 git 历史逐行取证，原值 5/10 提到 60，60/80/100 保持，最终分布 60×35 / 80×4 / 100×23。一次性脚本已删除；CRLF/UTF-8 格式保留，`git diff` 仅 62 增 62 删。`docs/RARE_MOB_SYSTEM.md` 两处过时描述同步（爆率×10 烘焙不变）。
- **新增按图刷怪速度倍率（未提交）**：`config/server.properties` 新键 `world.spawnSpeedRates`（JSON 对象，默认 `{}`=全部 1 倍；键不区分大小写，上限 20、坏项忽略，0/负拒绝）。用户拍板 **>1 = 刷得更快**（ZenTime÷倍率，换算后下限 1 秒），且与既有 `world.spawnRates`（数量/密度）互不影响。`pyserver/config.py` 把 JSON 倍率解析抽成公共 `_json_rates(prop, minimum)`，`_spawn_rates()` 与 `_spawn_speed_rates()` 共用；`pyserver/world.py:1655-1711` 在 `spawn_monsters` 的 `iv = entry.interval_min * 60_000` 处单点注入，`speed==1` 时不进入任何分支、old 表达式逐字等价，`interval<=0` 的 0 哨兵不参与运算。因 `_respawn_dead`（`:2964`）继承 `respawn_interval_ms`，一处覆盖首刷、死后补怪、休眠图重进；没有加在 `world_extra.py:995` 或 `_spawn_monster`，避免波及 GM/脚本怪的 15 秒兜底与 -1 哨兵。
- **原版依据**：火炬 `LocalDB.pas:329` ZenTime×60×1000、`UsrEngn.pas:2233-2278` 补怪只认 `GetZenTime`，本服「刷新速度」唯一落点即 `respawn_interval_ms`。原版只有全局在线加速 `Config.ini Server/ZenFastStep`（`svMain.pas:483-484`，>30 分钟间隔不加速），**没有**按地图速度倍率——本键是本服自定义运维项，不宣称保真。
- **回归**：`test_spawn_rate` 22/0（新增 9 项：默认空字典、JSON 解析/小写/坏值、倍率 2 间隔减半、0.5 放慢、0 哨兵不被改写、其他图完全不变）、`test_pyserver` 149/0、`test_woma_floor1` 51/0、`test_rare_mob` 27/0、`test_tick_systems` 190/1（唯一失败仍是既有 MonItems 尾随空格坑 §23）。
- **注意**：本节所列改动已在 §251 提交并部署，以下「未提交、未部署」描述仅为当时的状态快照。

## §251 提交与部署：ZenTime 还原 + 按图刷新速度倍率（2026-12-04）

- **提交**：`035bd8f [调整] 0系精英ZenTime还原与按图刷怪速度倍率`，7 文件（上节所列 6 个文件 + 本交接文档）/ +180 -75；`mods/mods.json` 按用户要求**保留本地未提交**，`git diff --check` 通过。
- **部署**：`scripts/deploy_image.sh` 一次成功，`035bd8f` + `latest` 双标签推 ACR，阿里云 pull/tag/compose up -d 完成。脚本警告「工作区有未提交改动」仅来自保留的 `mods/mods.json`；Dockerfile 只 COPY `gamedata/`、`pyserver/`、`frontend/`、`config/`，mods 不进镜像，版本与内容一致。
- **验证**：线上 `/api/version`=`035bd8f`（builtAt `2026-12-04T03:34:09`），`/api/status` 200；`docker exec jootm2 grep -c ' 120$' /app/gamedata/Mir200/Envir/MonGen.txt` 返回 0，确认线上已无 120 分钟精英条目。
- **注意**：本节在提交完成后追加且未再提交，以保持 HEAD 与线上 version 一致。

## §252 怪物攻城 mod（本地实现，未提交/未部署，等用户点头）

- **用户需求**：周末下午固定时间大量怪涌入比奇城攻击玩家与弓箭守卫；最高沃玛级（含沃玛教主）、分批出现；配置放 mod 目录 TXT（带足注释）；GM 命令触发测试；**不提交当前分支，本地跑完点头再提交**。
- **一次性核心改造（只此一次，之后只改 TXT）**：
  - 新增 `pyserver/mod_logic.py`：`ModLogic.load(mods, service)` 读 `mod.json` 的 `"logic"` 字段动态 import，统一调 `setup(service)`、`on_tick(now)`、`on_gm(p,args)->bool`、`on_shutdown()`；任一 mod 抛异常只打印不停服；logic 路径越界拒绝；**Python 3.10 坑**：动态加载必须先 `sys.modules[spec.name]=module` 再 `exec_module`，否则 slots dataclass 装饰时按 `__module__` 反查 sys.modules 会 AttributeError。
  - `service.py:__init__` 在 BotManager 后构造 `self.mod_logic` 并 load；`tick()` 在 `world.tick(now)` **之前**调 `on_tick`（活动怪 target_id 先于 AI 就位，避免打守卫抖动）；`_gm_command_impl` 在「未知命令」兜底前调 `on_gm`，True 即消费。
  - **部署链路（用户 2026-12-04 拍板改为 scp + 挂载，mod 不进镜像）**：`Dockerfile` 只 `mkdir -p /app/mods`，`.dockerignore` 排除 `mods/`；`docker-compose.yml` 给 jootm2 加 `./mods:/app/mods`；`scripts/deploy_image.sh` 在 scp compose 前按 `mods/mods.server.json` 的 `enabled` 列表循环 `scp -r mods/<id>` 上传对应目录（含非法 id/缺目录校验），再把清单本身传成服务器上的 `mods/mods.json`。**服务器启用清单（用户 2026-12-04 拍板）：`chenchen` + `monster-siege`，`chenchen5` 不开**；以后增减 mod 只改 `mods.server.json`，不用动脚本。本地 `mods/mods.json`（chenchen/chenchen5）不上传、不提交，用户此前「mods 保留本地」约定继续有效；改 mod 配置走 scp + 重启容器，不用重建镜像。
- **活动 mod `mods/monster-siege/`**：`mod.json`（`"logic": "logic/siege.py"`）、`logic/siege.py`、`config/schedule.txt`、`config/waves.txt`（两 TXT 均带大段中文注释说明每项格式/取值/常用坐标/踩坑）。
- **机制**：状态机 idle/running + GM `forced`/`suppress`；周末窗口用服务器本地时间（同 `weekend.py`，支持跨午夜）；批次延迟相对活动开始，按 `maxAlive` 上限顺延，刷怪走 `_spawn_monster(..., respawn_interval_ms=-1, allow_elite=False)` + `broadcast_entity_add`，`no_respawn=True` 死不重生；结束用 `remove_actor` 清场（清场怪不掉落，玩家打死的照常掉）。
- **守卫攻击（无需改战斗核心）**：每 500ms 扫一次城内 `race in GUARD_RACES` 实体（2s 刷新缓存），给攻城怪设 `target_id=最近守卫`；`_acquire_target:4139-4144` 优先沿用缓存目标，`_monster_ai:3143-3226` 对 `Monster` 目标走通用近战结算，守卫打 race≥80 怪原本就支持。玩家比守卫更近时保留玩家仇恨；守卫死瞬即清悬空 target_id。沃玛教主 race=92 走 `_cow_king_ai`，其 target 取自 `m.target_id`，同一机制生效。
- **GM 命令**：`@攻城 start | stop | status | reload`（GM 权限由核心入口保证；reload 热读 TXT）；stop 置 `suppress` 防同窗口内被 tick 重新开启。
- **回归**：新增 `scripts/test_mod_siege.py` 45/0（加载器异常隔离/路径越界、配置解析与坏值容错、周末/跨午夜窗口、批次与上限、守卫锁定与死亡清 target、清场、GM 全命令、真实 mod 端到端）；`test_pyserver` 149/0、`test_tick_systems` 190/1（既有坑）、`test_all_messages` 115/3 既有基线 + 魔法 PvP 40/0 + Bot 10/0 + 守卫 8/0；`git diff --check` 通过。
- **起服冒烟**：本地 3.10 用 `--mods <临时根>` 启用攻城 mod 启动成功，日志见 `[mods] monster-siege: logic 已加载`、`[siege] 配置已读取`；**本地 mods.json 未改**（chenchen/chenchen5 保留本地），临时根已删。
- **状态（2026-12-04 最终）**：`dc0e171 [模组]` 提交核心改造与 mod 内容，随后 `5685a9f [构建]` 提交服务器启用清单（chenchen + monster-siege，chenchen5 不开）与按清单 scp 的部署脚本；`scripts/deploy_image.sh` 已执行部署。复核：线上 `/api/version`=`5685a9f`、`/api/status` 200；宿主 `/root/jootm2/mods/mods.json` 与容器内 `/app/mods/mods.json` 一致（只含 chenchen、monster-siege，无 chenchen5），日志 `[mods] enabled: chenchen, monster-siege`、`[siege] 配置已读取`、`logic 已加载`。本地 `mods/mods.json` 仍保留未提交。本节在部署后追加，不再提交，以保持 HEAD 与线上 version 一致。

## §253 CDN 缓存导致新增 NPC「只有名字」——清单 URL 版本化根治

- **现象**：琛琛 mod 新增 NPC 后，服务器只有名字、人物不绘制；本地正常。
- **取证**：服务端与 mod 文件、图集、HTTP 全正常；干净浏览器直连 IP 与域名入口均正常绘制。把浏览器资源索引换成旧版后精确复现「只剩名字」「精灵层 -1」。根因：源站 `resources.json` 是 `max-age=300`，但 CF Cache Rule 把 `/resources/*` 缓存成 `max-age=2678400`（30 天）、`cf-cache-status: HIT`；缓存过旧清单的客户端拿不到新增的 `looks` 表。APK WebView 加载远程前端（`mir2.notmmao.com`），清缓存不方便。
- **方案**：新增独立「清单内容指纹」，前端拉清单时带 `?v=`，URL 变化即绕开 CDN 缓存；与素材版本分离，不误清 IndexedDB。
  - `pyserver/net.py:428` 加 `_manifest_ver`；新增 `manifest_version()`（读 `resources.json` 字节算 sha1[:16]，缓存 60 秒，按内容不按 mtime，读不到回落 `default`）；`/api/asset-version` 响应加 `manifestVersion` 字段（该接口本就 `no-store`）。
  - `frontend/core/boot.mjs`：`bootInfo` 加 `manifestVersion`，`fetchAssetVersion()` 解析；`frontend/gfx/resource.mjs`：`loadResources(manifestPromise=null)` 等待指纹后请求 `/resources/resources.json?v=<指纹>`，传 null 时与旧行为一致；`frontend/main.mjs:135`：版本与清单请求同时发出，清单等版本回来后再带 `?v=` 发出（不增加启动串行等待）。
- **为何不动 asset_version()**：它决定 IndexedDB 素材命名空间，若把 mod 配置纳入，改一次攻城 TXT 就会清空玩家全部已缓存纹理，与「带宽窄」原则冲突。
- **CF 实测（部署前域名直测）**：无参数清单 `REVALIDATED`（旧缓存）；随机 `?v=` → `MISS`（回源）；同一 `?v=` 二次 → `HIT`。证明缓存键含 query，版本变化绕缓存、版本不变仍省带宽。
- **验证**：`test_pyserver` 152/0（新增清单指纹随内容变化、按内容不按 mtime、接口字段断言）；`test_mod_siege` 45/0、`test_tick_systems` 190/1（既有坑）；`node --check` 三个 mjs 通过；本地起服 `/api/asset-version` 返回 `manifestVersion=44669e38934afdd3`，浏览器实测请求 `resources.json?v=44669e38934afdd3`。
- **生效方式**：前端 mjs 经 CF 是 `DYNAMIC` + `max-age=300`，部署后 APK/Web 用户最迟约 5 分钟自动拿到新前端与带指纹的清单 URL，**无需清缓存**。

## §254 琛琛 NPC 对话丰富（纯对话，用户为小儿子定制）

- **需求**：琛琛（chenchen mod，appr=210，比奇城 290,616）对话太简单（原只有一句话）。角色：6 岁学前儿童、穿越来自知度为零、爱运动、妈妈让他下楼跳绳他就来了；说话天真、不合逻辑。玩家可提问：问爸爸→服务器机主、每两周回家一次；问在干什么→「我在这里跳绳，但是我哥哥不下来跟我一起跳」。非功能性 NPC，仅对话。
- **改动**：`mods/chenchen/gamedata/Mir200/Envir/Market_Def/chen_show-0.txt` 重写为 7 段对话树：`@main` 给 7 个提问按钮（在干什么/爸爸/名字/从哪来/几岁/喜欢什么/离开），各回答段自带 `<再问问/@main>` + `<离 开/@exit>`。台词按 6 岁口吻：自我纠正（六岁→快六岁）、数乱重来、语气词、穿越不自知（「好亮好亮的小格子」「有人头上顶着刀」）。去掉原 `%100`/`+30` 商品头 → 确认无 goods/能力/功能命令（give/map/goto），纯聊天。
- **TXT 可维护**：文件头写了改对话方法（加段+加按钮、`\` 换行、按钮格式别动），方便用户后续手动调。
- **入库**：`.gitignore` 给 chenchen 加精确白名单——只放行 `Market_Def/*.txt` 对话配置（纯文本需追踪），`Data/` 图集与 `art/` 出图（含人物照片衍生物）仍按约定不入库；部署脚本 scp 从本地目录上传，不依赖入库。
- **验证**：新增 `scripts/test_chenchen_dialog.py` **41/0**（纯对话结构、7 按钮、各段返回按钮、按钮跳转台词命中、6 岁口吻特征）；真实起服探针确认服务端从 mod 加载该脚本（7 段齐全、主界面 7 按钮、爸爸段台词命中）。
- **状态（2026-12-04 部署后）**：§253 + §254 一并提交 `b08fd14 [修复] CDN清单缓存根治与琛琛对话丰富`（9 文件 +291/-8），`mods/mods.json` 仍保留本地未提交。`scripts/deploy_image.sh` 已执行：镜像双标签推 ACR、scp `chenchen` + `monster-siege`、阿里云 pull 重启成功。复核：`/api/version`=`b08fd14`（builtAt 05:28:09）、`/api/status` 200；`/api/asset-version` 返回 `manifestVersion=bc5dfb89b46a1977`（清单指纹字段已上线）；容器内 chenchen 对话脚本含「机主/哥哥不下来/六岁」等台词。本节在部署后追加细节，不再提交，以保持 HEAD 与线上 version 一致。

## §255 瞬息移动「跨地图」排查：原版即回家地图，非 bug（2026-12-04）

- **用户现象**：法师从盟重省（地图 3）经门进入毒蛇山谷（地图 2），施放瞬息移动成功后落到盟重省，连试两次均复现，要求对比原版排查修复。
- **结论：当前实现与原版一致，不改代码。** 瞬息移动在原版就是「随机传送到家地图」而非「当前地图小范围闪现」，跨地图是设计行为。
- **原版取证（两版一致）**：
  - 权威火炬 `M2Server/Magic.pas:193-215` `TMagicManager.MagLightingSpaceMove`：`Random(11) < 4+slevel*2` 成功后 `TUserHuman(user).RandomSpaceMove(user.HomeMap, 1)`，并在 `oldenvir <> user.PEnvir` 时清 `BoTimeRecall`。
  - 旁支 GameOfMir `M2Server/Magic.pas:951-970` `MagSaceMove`（现实现注释引用的函数）：`BaseObject.MapRandomMove(BaseObject.m_sHomeMap, 1)`，同样传 `m_sHomeMap`，跨图清 `m_boTimeRecall`。
  - 火炬 `M2Server/ObjBase.pas:2967-2985` `RandomSpaceMove(mname,mtype)`：`nenvir := GrobalEnvir.GetEnvir(mname)`，边距按地图高度 2/20/50，目标地图由参数 `mname` 决定。
  - 「家」会动态搬家：火炬 `ObjBase.pas:13103-13121` `CheckHomePos`（本服 `world.py:2644-2660` 照搬）——站在 `StartPoint.txt` 登记点 ±50 格内即把 home 搬到该图。本服生效 `gamedata/Mir200/Envir/StartPoint.txt` 登记 `3 330 330`（盟重）与 `2 503 483`（毒蛇山谷），玩家在盟重安全区站过即 home=3。
  - 本服 `pyserver/handlers_combat.py:1059-1091` `_random_teleport` 取 `p.home_map`，与两版源码语义一致；`world.py:2003-2033` `space_move` 的 hide→changeMap→show 三段也与原版 SpaceMove 对齐（§248 已验证）。
- **进程内复现（临时探针已删）**：
  - 设 `home_map='3'`、人置于地图 2 的可走格，强制掷骰成功后落点地图 `3`、坐标 `(741,284)`，`changeMap` 携带地图 3 → 跨图行为与本服代码路径一致。
  - 人置于盟重 `(330,330)` 附近调 `check_home_pos` 后 `home_map` 由 0 变 3 → 用户在盟重停留后 home 变盟重的成因确认。
- **状态（用户已拍板）**：无代码改动、无提交。向用户说明「跨图回家图是原版设计」后，用户在三种落点方案中明确选择**保持原版**（不选「当前地图随机传送」/「回城点固定落点」两种自定义方案），本项关闭，不修改 `handlers_combat.py`。

## §256 UI 调整：其他玩家常显名字/血条 + 血球数字开关（2026-12-04）

- **需求**：① 看到其他玩家总是显示名字和血条；②自己左侧球形 HP/MP 指示器显示数字，菜单可开关。
- **① 其他玩家常显（`frontend/map/MapActor.mjs` `_drawHeadHud`）**：只在原版风格分支的显示**时机**上加入 `e.type === 'player'`——`showHp` 与 `showName` 都放行玩家，不碰「名字在躯干 anchorY-17 / 无 Lv / 血条带 HP 数字 / NPC 无血条 / 尸体不画」这些既有口径；`'current'` 改良风格不变。属用户定制，不宣称原版保真（原版 DrawScrn.pas:309-326 只画 FocusCret）。
- **② 血球数字（`frontend/scene/PlayScene.mjs`）**：
  - `_hudMode.showVitalNumbers` 默认 `true`（用户要看到数字，开箱即用），localStorage 键 `jootm2.showVitalNumbers`；`_setHudPref` 加映射与 `_syncVitalBtn` 刷新，`_toggleVitalNumbers` 为菜单回调。切换时强制 `_hudKey=null` 并调 `_renderHud()`——否则数值未变时判重会跳过重绘，数字要等下次掉血才出现。
  - `_renderVitals()` 末尾按开关调抽出的 `_drawVitalNumbers(ctx,p,w,h,warrior)`：普通球 Prguse[4] 左半 HP 中心 x=23 / 右半 MP 中心 x=69，武士 lv<26 单红球只标 HP 居中 x=48；`hp/maxHp`、`mp/maxMp`，10px SimSun 白字黑边 2px、`textBaseline='middle'` 纵向居中 y=h/2。不重新请求任何素材（原 HUD 纹理与尺寸不变），符合带宽窄原则。
  - 系统菜单新增「血球数字：开 / 关（原版）」按钮，位于「名字显示」之后。
- **改动文件**：`frontend/map/MapActor.mjs`、`frontend/scene/PlayScene.mjs`、`scripts/test_name_style.mjs`（新增 6 项玩家/尸体断言）、`scripts/test_vital_numbers.mjs`（新建，23 项）、`scripts/test_hud_prefs_ui.py`（新建，Playwright 端到端 11 项）。
- **验证（全 3.10/3.9 分工按约定）**：`node --check` 四个 mjs 全过；`test_name_style` **22/0**、`test_vital_numbers` **23/0**、`test_hud_prefs_ui`（Python39 Playwright 起临时服）**11/0**——含菜单点击后 localStorage 0/1 与内存状态同步、浏览器内 `_drawHeadHud` 实测其他玩家名字/血条/数字；既有 `test_pk_name_color_ui` **7/0**（白/黄/红/灰名着色未受影响）。
- **状态**：UI 改动已提交 `a9016fe [渲染]`，未部署；截图验证通过（见 `data/screenshots/ui_0*_362816.png`）。

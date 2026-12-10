# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

浏览器版传奇（Mir 2 / 热血传奇 1.80 风格）移植项目：Delphi 原版服务端 → Java 11 + Netty（`src/`，仅作对照，不再演进）→ **Python 3.10 纯标准库 asyncio**（`pyserver/`，当前默认）。前端为原生 Canvas 2D + DOM（ES Module，无框架）。当前分支 `feat/python-server` 的工作是：维护 Python 后端、修 bug、对照 Delphi 原版补齐未完成功能。

**个人学习/怀旧项目，不商用；资源文件（WIL/Map/Wav）因版权不分发，不在 git 内。**

## 必读文档与交接规则（最重要）

| 文档 | 角色 |
|---|---|
| `GAME.md` | **原版游戏行为规格（Game Behavior Specification）**：只记录相对稳定的原版行为、蓝本差异与证据，按 `VERIFIED`/`SOURCE`/`INFERRED`/`UNKNOWN` 标注证据等级，并给出明确蓝本的 Delphi 源码行号；取得新原版证据时阶段性更新，不随每次代码改动更新。涉及游戏机制的实现、评审与差异判定，先查这里 |
| `HANDOFF-PYSERVER.md` | **本分支的主交接文档（多个 Agent 协作，每次改动后必须更新）**：维护当前实现状态、用户拍板、已知缺陷、每轮改动与验证数字；测试 PASS/FAIL、消息/条目数量和修复进度只写这里。**轮次内禁止记录「已提交/未提交」状态与提交 hash**（2026-12-08 用户纠正：提交状态 git 本身可见，记了每次提交后还得再改一轮 HANDOFF）。每轮改动在末尾追加 `## §N 标题（日期）`，达到该文件「文档维护规则」的行数上限时把最老轮次整块移入 `docs/handoff/` 归档并同步索引 |
| `HANDOFF-MODS.md` | **mod 内容包系统的独立交接文档（mod 相关改动的唯一活文档）**：开关用法、目录/图集格式契约、外观号段、实现落点、已验证结论与二期候选。做任何 mod 相关任务**先读它**；每轮 mod 改动在其 `## 8. 轮次记录` 追加一条，与 HANDOFF-PYSERVER 的 §N 并行（PYSERVER 侧只放当轮指向链接，不重复内容） |
| `docs/handoff/archive-*.md` | 历史轮次的逐字归档（只读不改），追历史根因时查 |
| `HANDOFF.md` | 远澜原版 Java 交接文档，**保持与上游基线零改动、永不编辑**；玩法数值、协议语义、特效帧号的权威参考 |
| `README.md` | 运行方式与资源准备 |
| `docs/` | 客户端分析、GUI 系统等专题文档 |

改动收尾流程：跑回归 → 更新 `HANDOFF-PYSERVER.md`（新增一节记录根因/改动/验证结果）→ 提交。

## 原版游戏行为规格（GAME.md）

根目录 `GAME.md` 是原版游戏行为的主要参考依据，回答的问题是「原版究竟怎样运行」，不是策划案、技术架构或任务列表。它与 `HANDOFF.md`（Java 时代权威基线，永不编辑）、`HANDOFF-PYSERVER.md`（本分支轮次与工程决策）三者分工不同，不得互相替代。

所有涉及游戏机制的开发、修复与评审必须遵循：

1. 开始实现或改动某个游戏机制之前，先检查 `GAME.md` 的对应章节与其引用的 L1 Delphi 源码行号。
2. 规格为火炬 `SOURCE` 时按规格实现，不得为了让当前实现更简单而改变原版规则；若只有 GameOfMir 旁支 `SOURCE`，先查火炬对应实现，冲突时以火炬为准。
3. 规格为 `INFERRED` 或 `UNKNOWN` 时不得当作已确认事实；实现时须显式标注不确定性。
4. 缺少关键规格时优先调查原版行为——权威蓝本是 `D:\work\me\game\传奇\火炬源码+配套服务端\Source`，`D:\work\me\game\传奇\MIR2\GameOfMir` 只作旁证；引用必须标明蓝本，仍无法确定时明确提出假设并等待确认，不得为补齐文档编造规则。
5. 完成机制开发后，使用 `GAME.md` 中的规则设计验证；本项目的运行期验证仍按强制工作规则 1 起实服实测，两者不可互相替代。
6. 实现与原版行为不一致时，优先修正实现，而不是修改规格；如属用户拍板的本服定制，在 `HANDOFF-PYSERVER.md` 标 `[实现: 本服定制]` 并保留原版规格不改。
7. 实际调查发现 `GAME.md` 有误时，必须提供证据（明确蓝本的 `.pas` 行号、常量、截图或实验记录）再更新文档，并保留必要的变更说明。
8. 原版规格与重制版设计决策分开记录，不得混为一谈。`docs/GAME_DATA_REFERENCE/` 是 996/官服实测资料，**不是 Delphi 原版权威**，只能用于定位差异与生成假设，不得据此硬改数值。
9. 只有新增或纠正原版证据、解决 `UNKNOWN`、确认蓝本差异时才更新 `GAME.md`；测试数字、当前失败清单、消息/条目数量、实现进度与每轮修复结果只更新 `HANDOFF-PYSERVER.md`，不得复制进 `GAME.md`（提交状态与提交 hash 两边都不写）。
10. **凡对原服做出有意调整（数值 / 机制定制，用户拍板），落地时必须同步登记到 wiki「本服差异」页**：在 `wiki/data/differences.py` 的 `DIFF_ROWS` 最前追加一行（日期 / 对象 / 原版行为 / 本服调整 / 动机）。**登记后不要自动重跑生成**——只在交付汇报里提示用户「wiki 差异已登记，需要时说一声再生成」，由用户决定何时执行 `D:\Python310\python.exe wiki/gen_website.py --skip-existing-maps` 重建（用户 2026-12-10 拍板：重建耗时占会话，改为按需触发）。该页是本服与原版差异的唯一公开登记处；排查「与原版不一致」时先查它，查无登记才按 bug 处理。bug 修复与向原版对齐的改动不登记。**该页对外发布**：五个字段不得出现 HANDOFF 小节、提交 hash 等仓库内部引用，追根依据（HANDOFF 轮次）写在该条目的行内注释里。

**证据等级与实现状态的关系**：`GAME.md` 的 `VERIFIED`/`SOURCE`/`INFERRED`/`UNKNOWN` 只描述原版证据强度；`HANDOFF` 系文档的 `[数据]/[EXE]/[简化]`、`[实现: …]`、`TODO(规则核实)`、`MVP 暂定` 描述结论来源或当前实现状态。两者正交，不得用当前实现反向证明原版行为，也不得把每轮实现状态复制进 `GAME.md`。

**涉及游戏机制的任务，开始前应说明**：
- 对应的 `GAME.md` 章节与 L1 源码依据
- 已知的原版规则
- 尚未确定或存在争议的规则
- 本次实现范围

**完成后应说明**：
- 已实现的规则
- 尚未实现的规则
- 与原版存在的差异
- 对应的验证结果（按强制工作规则 1，含实服断言/截图）

**禁止事项**：
- 不得将常见游戏设计惯例或社区/私服实测当成原版规则。
- 不得为了让当前实现更简单而改变原版机制。
- 不得将未经验证的推测标记为 `SOURCE` 或 `VERIFIED`。
- 不得以 `GAME.md` 尚未记录为理由忽略已有的原版源码证据。
- 不得编辑 `HANDOFF.md` 来「消除」与 `GAME.md` 的差异（该文件永不编辑）；差异记入 `HANDOFF-PYSERVER.md` 轮次。

## 强制工作规则（用户约定 2026-11-28，2026-12-04 修订）

**前置（用户约定 2026-12-04）：未经用户明确授权，不改也不同步服务器上的 mod 配置**——服务器 `mods.json` 与 `mods/` 目录保持线上原样，不把本地 mod scp 上传/覆盖，也不把 mod 步骤塞进任何部署流程；本条先于下面各条与「部署」一节生效。

1. **修 bug 推荐本地起服务验证**。任何针对运行期行为的问题（尤其多人同步、
   移动、渲染、托管决策类），改完后推荐在本地 `D:/Python310/python.exe -m pyserver`
   起服务，用 Playwright（`D:/Python39/python.exe`）或多 WS 客户端实测复现问题消失，
   贴关键断言/截图为证；未起实服时要明确标注「仅单元测试/读码，未实服验证」，
   不得只靠单元测试或读代码就径直宣布修好。
2. **多需求尽量起多个 Agent 并行**。当一次请求含彼此不冲突、分属不同模块的
   独立任务时，用 Agent 工具并行派发（各自限定文件范围，避免同时改同一函数）；
   存在共享文件/相互依赖的改动则串行做，防止并发改动互相覆盖。派单优先用项目
   自定义 Agent（`.claude/agents/`：`jootm2-fix` 修复-验证执行体、`jootm2-probe`
   只读取证），任务明显不属于二者形态时才用 general-purpose
   （用户 2026-12-01 拍板，配 Jootm2 定制以固化取证/活服实测/收敛回归纪律）。
   并行派单时各 Agent 只跑与自身改动相关的回归，不全量；全部任务完成后
   推荐跑一次全量回归（套件见「常用命令」一节）。
3. 本条与上两条同时生效：**除非用户明确授权部署，否则任何改动都不自动上线服务器**
   （不跑 `scripts/deploy_image.sh`）。用户晚上实测、白天做定量验证的分工不变。
4. **规则类需求先问判据再动笔**（用户约定 2026-12-09，省时纪律）。凡分档、分级、
   分类、排序、「按 X 规则清理/保留」类需求，落笔前先确认**判据维度**（例：清包
   技能书按「哪个商人货架卖」分档，而不是按「职业可否学」），确认后再写方案；
   猜错维度整版重写是最贵的返工。方案文档只写规则 + 规则计算后的结果清单，
   不写实现细节（全局记忆「方案文档要简洁」同源）。
5. **线上取证先列事实清单、合并成一个探针脚本跑完**（用户约定 2026-12-09，省时
   纪律）。需要进线上容器查证（`ssh → docker exec`）时，动手前先把本轮要证的
   事实列全（背包、配置键、home、事件流对比、货架 goods……），写成一个 Python
   探针一次跑完全部输出，再回本地分析；不要逐条试错产生多次线上往返。探针放
   `data/tmp/`，用完删除，不入库。
6. **涉及 UI 变更的 E2E 测试必须留截图**（用户约定 2026-12-10）。凡是页面有可见
   变更（新界面、布局、交互态）并做了浏览器级 E2E（Playwright 等），测试脚本要
   支持在每个关键阶段 `page.screenshot(full_page=True)` 存档整页截图，供用户手动
   核对视觉效果；截图统一放 `data/shots/<用例名>/`（gitignored），命名带序号+阶段
   标签。汇报里给出截图目录路径。判定类 E2E（纯接口/无 UI 变更）可不留。
   参考实现：`scripts/test_afk_dash_adv_ui.py --shots`。

## Git 提交规范：分类标签（用户约定 2026-11-15）

**每个提交信息必须带且只带一个分类标签**，格式 `[标签] 简述`，如
`[渲染] 升级光效对齐角色脚底`、`[托管] 主动走向掉落物拾取`、`[调整] 攻杀发动率对齐原版`。

| 标签 | 适用范围 |
|---|---|
| `托管` | 用户新增功能：AutoPilot 在线托管的**全部**改动（内核、策略档、开关/HUD、背包/战斗/装备等托管行为及相关回归）。托管相关调整一律用本标签，不拆到 `逻辑`/`调整`/`修复` |
| `离线` | 用户新增功能：离线修炼（Offline AFK）的**全部**改动（afk.py、余额/会话/报告三表、玛法领路人令牌、重启续挂、补给闭环、离线 UI/报告弹窗及相关回归）。同托管例外，不拆分（用户约定 2026-11-18） |
| `机器人` | 用户新增功能：AI Bot 玩家（活跃气氛假人）的全部改动（bots.py、bots.json、@机器人命令、不抢怪策略及相关回归）。同托管例外，不拆分（用户约定 2026-11-18） |
| `活动` | 用户新增功能：限时运营活动（周末双倍等）的全部改动（weekend.py、活动配置、倍率接入、提示/广播及相关回归）。同托管例外，不拆分（用户约定 2026-11-19） |
| `模组` | 用户新增功能：mod 内容包系统（mods.py、mods/ 开关与分层加载、PNG 图集 atlas.mjs、外观号段、示例 mod 生成脚本及相关回归）。同托管例外，不拆分（用户约定 2026-12-01） |
| `渲染` | 画面绘制、特效帧与闪烁、纹理解码、死亡/尸体视效、UI 叠层显示 |
| `调整` | 数值平衡：经验/伤害/攻速/掉落率/技能参数/价格倍率 |
| `保真` | 对照 Delphi 原版的行为对齐（协议语义、帧号、动作时序、常量） |
| `逻辑` | 服务端玩法逻辑：战斗、技能、物品、NPC、地图、刷怪与复活 |
| `网络` | WebSocket / 会话 / 心跳 / REST / 消息类型与字段 |
| `数据` | gamedata 配置表、DB schema、资源清单、批量数据转换 |
| `音频` | BGM / 音效资源与播放链路 |
| `前端` | 前端交互：快捷键、按钮、HUD 结构（不涉及绘制） |
| `测试` | 仅回归脚本与测试设施 |
| `文档` | HANDOFF / 计划 / 本文件 / skill / README |
| `构建` | 部署、镜像、版本号、依赖与运行命令 |
| `分析` | GM 数据可玩性分析工具 `balance/`（独立于游戏代码，不进镜像，只读调用 pyserver）：模拟引擎、报告、GM 分析文档 |
| `运维` | 服务器运维日志与审计设施（GM 操作/怪物掉落等 JSONL 日志模块、打点、配置及相关回归） |
| `修复` | 兜底：跨多类且不便拆分的小型 bug 修复 |

选取原则：按**主体改动**选一个；一个提交同时含多类性质时优先拆成多个提交，
确实不便拆就在正文逐条列出其他性质。**托管例外**：托管是用户新增功能，凡涉及
托管功能（含其背包/战斗/装备行为）的调整统一用 `托管`，不再拆分或改归其他标签
（用户约定 2026-11-16）。后续出现新性质可自行新增标签，
但必须**同步更新本表**，保持这里是标签的唯一来源；不要造同义标签
（「画面」写 `渲染`，「挂机」写 `托管`，「数值」写 `调整`）。

**版本与部署验证机制**：构建镜像前先 `python scripts/gen_version.py`（生成 gitignored 的 `pyserver/version.json`，version = git 短 hash）；**部署后只验证 `GET /api/version` 的 version 字段 == 最新提交短 hash + `/api/status` 200，不做全量深度回归**（用户约定 2026-11-13）。

## 常用命令

```bash
python -m pyserver                                   # 启动（默认 8080，读 config/server.properties）
python -m pyserver --port 8081 --db data/jootm2-py.db

python scripts/gen_version.py                        # 生成 pyserver/version.json（构建镜像前必跑）

# 回归脚本（全部零第三方依赖）
python scripts/test_pyserver.py                      # 离线单元测试
python scripts/test_pyserver.py --live 8080          # 单元 + 对运行中服务的实时自检
python scripts/test_all_messages.py --live 8080      # 全部消息 handler + 技能分支
python scripts/test_tick_systems.py                  # tick / 装备属性 / MapQuest
python scripts/smoke_ws.py --port 8080               # WS 冒烟
python scripts/verify_resources.py resources         # 资源体检
python scripts/compare_stacks.py --java-port 8080 --py-port 8081 --full   # 双栈对照
python scripts/convert_audio.py --check --probe 20   # 音频产物校验
node scripts/test_audio.mjs                          # 音频前端链路

# Java 对照版（需要时）
"/d/bin/apache-maven-3.6.1/bin/mvn" -q -DskipTests package
"/d/bin/jdks/corretto-17.0.19/bin/java.exe" -jar target/jootm2.jar

# 前端语法检查（改任何 .mjs 后必做）
node --check frontend/<file>.mjs
```

浏览器测试必须 **Ctrl+F5 硬刷新**（`.mjs` 是 no-cache 但 ES module 有缓存）。

## 部署（三个部署点，镜像统一走 ACR）

- **「部署」默认指阿里云** `root@aliyun.notmmao.com`（部署目录 `/root/jootm2`，compose v2）；访问服务一律用 **IP `139.224.24.88:8080`**——域名 `notmmao.com` 未备案，阿里云拦截 HTTP（`403 + Server: Beaver`）。
- `gp-bench-3.hil`：内网 Ubuntu（SSH 用户 `ota`，无免密 sudo），目录 `~/jootm2`；compose v1 有 BuildKit 镜像兼容 bug，**非交互 ssh 用显式路径 `~/.local/bin/docker-compose`（v2）**；对外入口 `https://mir2.notmmao.com/`（Cloudflare Tunnel，容器挂在 `cf_cloudflared_network` 外部网络，由 `docker-compose.override.yml` 声明，rsync 不覆盖）。
- 本地 Docker：Windows Docker Desktop（可能没开，先 `docker version` 探测），负责构建 + 推 ACR + 本机回归。
- **ACR**：`crpi-n05futsy39yjkqf2.cn-shanghai.personal.cr.aliyuncs.com/notmmao/mir2-python`（公开仓库 pull 免登录；push 需 `docker login --username=notmmao@gmail.com`）。标签 = git 短 hash + `latest` 双标签。服务器更新 = pull → `docker tag` 成 `jootm2:python` → `compose up -d`。
- 标准流程：提交 → `python scripts/gen_version.py` → build/push ACR → 服务器 pull/tag/up → **只验证 `/api/version` version 字段 + `/api/status`**。
- **不随镜像走的文件改动必须额外给 scp 指令（用户约定 2026-11-23，范围 2026-11-29 更正）**：`gamedata/` 与 `config/` **随镜像走**（用户 2026-11-29 拍板删除 gamedata bind-mount，见 docker-compose.yml 注释与提交 5626a0f——挂载曾让宿主旧表覆盖镜像新表两周），改它们走 `deploy_image.sh` 重建即可，**不需要 scp**；唯一例外 `Map/*.map` 在 .dockerignore 里，由 `resources/Map` 挂载提供。**不随镜像走**的只有 `resources/`（美术音频/地图，卷挂载）与 `data/`（角色库/afk-logs/行会，卷挂载）——改动涉及时除了 `bash scripts/deploy_image.sh` 之外，**必须同时逐文件给出 `scp <本地路径> root@aliyun.notmmao.com:/root/jootm2/<对应路径>` 指令**，否则线上不更新。

## 微云备份同步（游戏运行必备素材，用户约定 2026-11-26）

**范围**：只备份「游戏能跑起来必需、但不在 git 里」的材料——`resources/`（前端美术/音频/地图，1.6G）、`gamedata/Mir200/{Notice,Envir}`（服务端配置文本）、`data/`（角色库 SQLite + afk-logs + 行会）。**不含**：`client_original/`（1.7G 外部客户端原版安装包，非本项目产物）、任何 `*_backup/`、`.bak` 副本。

**微云路径**：`/游戏/传奇/jootm2/`（pdir_key `9592d200394fe0d0b3f056d2132179d9`；不确定时用 `weiyun.list` 逐层确认到该目录取顶层 `pdir_key`）。

**备份（上传）**：`bash scripts/backup_to_weiyun.sh`（若不存在则按下列手工做）。三个包，文件名带 git 短 hash：
1. `tar --exclude='*.map.bak' -cf ../jootm2-backup/jootm2-resources_<sha>.tar resources`（**不压缩**：WIL/PNG 已压缩，gzip 徒增耗时；注意 `resources/Map` 是服务端地图与前端素材的共同来源，随本包一起走，`gamedata/Mir200/Map` 是指向它的 junction，不入 gamedata 包）。
2. `tar --exclude='gamedata/Mir200/Envir/GuildBase' -czf ../jootm2-backup/jootm2-gamedata_<sha>.tar.gz gamedata/Mir200/Notice gamedata/Mir200/Envir`（GuildBase 是 Java 时代运行时行会数据，行会现在走 `data/guilds`，不重复备份）。
3. 角色库必须先 `D:/Python310/python.exe -c "import sqlite3; s=sqlite3.connect('data/jootm2.db'); d=sqlite3.connect('data/_backup_snapshot.db'); s.backup(d); d.close(); s.close()"`（**WAL 模式，直接拷 .db 会缺 -wal 内容**），再 `tar -czf ../jootm2-backup/jootm2-data-core_<sha>.tar.gz data/_backup_snapshot.db data/afk-logs data/guilds data/pyserver_guilds`，打完删快照。
4. 上传：`D:/Python310/python.exe scripts/weiyun_backup.py <pdir_key> <包1> <包2> ...`（幂等：同名同大小跳过、内容相同秒传；1.6G 大包用后台跑）。分块 SHA1 走 ctypes+libcrypto 加速（~30MB/s），回退纯 Python。

**恢复（解包）——同步到别的机器/重装时按此顺序，务必注意解包坑**：
- 先停服、备份现有 `data/`，再解包，避免覆盖线上新数据。
- `tar -xf jootm2-resources_<sha>.tar`（还原到仓库根，得 `resources/`）。Windows 需**管理员或开发者模式**，否则符号链接/junction 报错；若报链接错误，`resources/` 内是普通文件不受影响，只有 `gamedata/Mir200/Map` 那个 junction 要手工重建：`mklink /J gamedata\Mir200\Map resources\Map`（cmd 管理员）。
- `tar -xzf jootm2-gamedata_<sha>.tar.gz`（还原 `gamedata/Mir200/{Notice,Envir}`；**不要解到 Map**，Map 靠上面的 junction，compose 里还单独挂了 `./resources/Map:/app/gamedata/Mir200/Map`）。
- `tar -xzf jootm2-data-core_<sha>.tar.gz -C .` 得到 `data/_backup_snapshot.db`，**必须改名回 `data/jootm2.db` 并删除残留 `-wal/-shm`**：`mv data/_backup_snapshot.db data/jootm2.db; rm -f data/jootm2.db-wal data/jootm2.db-shm`。afk-logs/guilds/pyserver_guilds 直接落在 `data/` 下。
- 解包后 `docker compose up -d`，验证 `/api/status` 在线、能进游戏。

## 解释器约定（关键）

- **服务端复现、回归、live 测试一律用 `D:/Python310/python.exe`（3.10）**——本机 8080 服务就是它。用 3.13 跑测试会掩盖 3.10 专属差异（曾因此漏检 `slots dataclass + 零参数 super()` 的 TypeError）。
- Playwright/浏览器 E2E 用 `D:/Python39/python.exe`。
- **临时文件一律放 `data/tmp/`（用户约定 2026-12-04）**：一次性探针/诊断脚本、临时 DB（连 `-wal/-shm` 一起）、日志、截图、中间产物都写 `data/tmp/`，任务收尾自行清理。`data/` 根只留运行时数据与有脚本/文档活引用的目录（判据：grep 全仓找 `data/<名>` 引用，命中即保留）。`data/tmp/` 已被 `data/*` gitignore，不在微云备份范围。

## 架构

### pyserver/（Python 后端，31 模块约 23000 行）

- **纯标准库**（asyncio/socket/sqlite3/struct/json），**禁止引入第三方包**——本机装不上，Docker 镜像因此只需 `python:3.12-slim`。
- **单事件循环串行世界模型**：Java 版用 `synchronized(world.lock)`，Python 的 asyncio 单循环天然等价，**不要引入线程池**。
- 入口 `__main__.py` → `net.py`（HTTP 静态/REST/Range 206/CORS/WS 握手）→ `service.py`（`GameService` 消息分派）→ `world.py`（`GameWorld`/`GameMap`/`Actor`/`Player`/`Monster` + 完整 tick）。
- **Mixin 架构**：`GameService(ItemHandlers, NpcHandlers, CombatHandlers, SocialHandlers)`；`GameWorld(WorldExtra)` 同理。构建分派表时校验 `set(_handlers) == set(MIGRATED_TYPES)`，不一致抛 `RuntimeError`。新增消息时同步更新 `MIGRATED_TYPES`、`scripts/test_all_messages.py` 的消息清单与执行顺序。
- 数据层：`db.py`（SQLite + CSV 导入）、`gamedata.py`（GBK 文本配置、`.map` 解析）、`templates.py`（dataclass 复刻 Gson 字段名）、`npc_script.py`（`#IF/#ACT/#SAY` 直译）。

### 前端 frontend/

`main.mjs`（入口 + 离屏双缓冲）→ `scene/PlayScene.mjs`（游戏主场景/HUD/快捷键）→ `map/MapActor.mjs`（地图三层渲染 + 地面离屏滚动缓存 + 增量预取）、`actor/ActorSprite.mjs`（动画帧回退）、`gfx/wil.mjs`（WIL/WIX 解码）、`audio/SoundManager.mjs`（音效/BGM，按 WS 消息本地映射，服务端不下发音效 id）。

### 协议与数据

- WS TextFrame + UTF-8 JSON，`{"type": "..."}` 字符串消息类型（**不是**原版 Delphi 的数字协议号；不兼容原版客户端）。
- 服务端只发必要字段，HP 走 `stats` 单播（与原版 `HealthSpellChanged()` 一致，原版 `SM_STRUCK` 里的 HP 更新是被注释掉的）。
- `gamedata/Mir200/Envir/*.txt`、NPC 脚本、MonItems、`gamedata/mud2/DB/*.csv` 已全部转为 **UTF-8**（2026-11 转换，592 个文件实测零 GBK 残留；服务端 `gamedata.py decode_text` 严格 UTF-8 优先、失败回退 GBK，两种编码都能读）。注意对照资料仍是 GBK：原版 Delphi 源码、外部私服包（如 ChineseDB）。
- SQLite 的 items/skills 等表 data 列是 Gson JSON 字符串；Java 建的账号可直接在 Python 侧登录（`SHA-256(salt+password)` 小写 hex）。
- `.map`：52 字节头 + tile，列优先 `i = x*height + y`，`0x8000` 阻挡；12/14 字节两种 tile 变体 + 66 张活动图带尾块，统一用 `map_tile_stride()`（前后端一致）。
- `MiniMap.txt` 索引是 **1-based**（取图要 `index - 1`）。

## 铁律与踩坑

1. **`HANDOFF.md` 永不编辑**；Java 源码 `src/` 不动（本分支只维护 Python 端）。
2. **`gamedata/Mir200/Map` 是 NTFS junction 指向 `resources/Map`——绝对不要递归删除**（`rm -rf` 会穿透删掉真实地图）。`resources/` 下必须直属 `Data/ Map/ Wav/` 三个目录且三者齐全，`resources.json` 才会生成。
3. **找不到 Delphi 权威依据不硬改**。原版 Delphi 源码在本地 `D:\work\me\game\传奇\MIR2\GameOfMir`（GBK 编码；`MirClient/` 与 `M2Server/`）。修玩法相关 bug 前先对照对应 `.pas` 的具体行号/常量，把依据写进 HANDOFF。
4. Java 数值语义：整数除法向零截断（`util.java_div`）、`Math.round = floor(x+0.5)`（`java_round`）、`getShort() & 0xFFFF` 无符号（struct 用 `H` 不用 `h`）。
5. 新增服务端字段时必须 grep 消费点——历史上出现过 `recompute`/`tick`/MapQuest 整层「写了但没人消费」的隐藏缺口。
6. `PENDING_TYPES` 必须保持为空集；63 个消息类型全部要有 handler。
7. 后端改动后按「常用命令」一节跑全量回归并记录数字；用户反馈类修复要给出量化验证（Playwright 像素对比 / 断言计数），观感问题标注「仍需用户自测确认」。
8. 对外部资源/版权保持边界：不代下载整包、不绕登录；WZL/WZX 加密格式解不了。
9. C 类实体（`.claude/agents/`、`.claude/skills/`）唯一实体在 `.claude/` 下，新增
   实体后必须在 `.workbuddy/` 内建同名 junction（cmd `mklink /J`，如
   `.workbuddy\agents → .claude\agents`），workbuddy 与 Claude Code 共用同一份；
   `.workbuddy/` 被 gitignore，换机器需重建（用户 2026-12-01 要求）。

## 已知边界（不要当 bug 重复排查）

**精英怪设定（用户 2026-11-29 定稿，绿圈精英 vs 黄圈精英）**：
- **黄圈精英** = 数据层高爆怪：MonItems 掉落表按基名 ×10（烘焙或本服自定义），
  名单 `world.py RARE_MOBS`（骷髅0/骷髅战士0/掷斧骷髅0/骷髅战将0/僵尸10-50 +
  骷髅精灵）；名字外观与普通怪相同，前端脚下金色光环，服务端下发 `rare`。
- **绿圈精英** = 程序生成 5% 精英（`elite.rate=0.05`，HP×2/DC×1.5/经验×3/爆率×5）；
  前端脚下绿色光环+绿名，**名字不带「精英·」前缀**（2026-11-29 起）。
- 两者互斥：`_is_rare_variant` 把黄圈名单与一切「X0 系」怪排除出精英掷骰，
  防止 10×5=50（周末再 ×2=100）倍率叠乘——玩家反馈「0版比 10 倍感觉高很多」
  的根因即旧实现允许 0版怪再中 5% 精英。
- 技能书清包口径（用户 2026-12-08 定稿，覆盖 12-07 与 11-29 规则）：**只有比奇城
  技能书店「陈家铺子老板」（脚本 `5Bbo-陈家铺子老板`，地图 0104）货架上的 7 本
  基础书**（火球术/治愈术/基本剑术/精神力战法/大火球/攻杀剑术/施毒术）可在自动
  卖货路径（在线清包按钮、离线补给、满包腾格）出售，且**背包每种保留 1 本、只有
  多余才卖**；其余技能书与命运之书(41) 绝不卖绝不丢，丢垃圾路径对一切书保持绝不
  丢。判据是货架 goods 而非 `_sell_price>0`（书店按 +4 分类收购一切书，稀有书会被
  半价误收）。⚠️ 不要再按「全服任一商人 goods 有售」判——探针核实 2026-12-08：
  除这 5 家基础书店外，其余挂技能书的商店全部不可用（静寂之城 28 与书店
  8014/8015 的 `.map` 缺失、恶魔学者 b343 无 MapInfo 定义/无门/无传送、
  `5Bichon_bookstore1-0.txt` 无 NPC 引用不加载、月崕岛流浪学者用户明确不计），
  旧口径会把灵魂火符/幽灵盾/召唤骷髅/集体隐身术等 16 本买不回来的书卖掉。
  保管/卖出投放框图标不判 `looks > 0`（技能书 Looks=0，画 Items.wil 第 0 帧）。

详见 `docs/handoff/` 归档：PvP 无独立命中判定（永不 miss）、施法音按原版三段公式（起手/发射/爆炸，资源缺编号静默）、受击/死亡固定男声、尸体只对可挖肉动物保留、大地图/系统菜单是 DOM 覆盖层简化实现、近战 0 伤害保留 `max(1,…)`（**魔法对玩家无此保底**，魔防高就是 0）、`_regen` 回血计时是 world 级共享、安全区豁免与换图 3 秒保护未实现（地图无标志位，近战魔法一致）。魔法 PvP 已按原版开放（用户 12-01 拍板）；奴隶池为原版共用单池；PvE 魔法对动物当前按用户 12-01 拍板采用 ÷1.2，属本服定制（火炬 ×1.2、GameOfMir ÷1.2，蓝本证据见 `GAME.md` §4.4）。

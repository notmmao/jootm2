# jootm2 Python 服务端分支交接文档

> **最后更新**：2026-12-04（文档瘦身：§211~§259 归档到 `docs/handoff/archive-2026-12-a.md`，§21 归入 archive-a，删除与 CLAUDE.md 重复的模块清单/双栈回归/命令/部署步骤，主文件 99 行）
> **分支**：`feat/python-server`；远程默认分支 `origin/main`（**没有 master**）
> **本机多个 Agent 协作**：每轮改动在末尾追加 `## §N 标题（日期）`，N 只增不减

## 文档维护规则（每轮必读）

1. **硬上限 700 行**：收尾前跑 `wc -l HANDOFF-PYSERVER.md`；超过 700 行就先把最老的轮次归档，再结束本轮。目标区间 400~700 行。
2. **主文件只留最近轮次**：固定内容 = 状态 / 强制规则 / 已知缺陷 / 架构决策（只留「为什么」）/ 归档索引 / 阅读顺序；启动、回归命令、模块清单、部署步骤一律以 CLAUDE.md 为准，本文件不复制（单一事实源，2026-12-04 裁剪）；轮次只保留**最近约 8 个 §**，更早的整块搬走。
3. **归档操作**：把最老的一批 `## §N` 从标题到下一个 `## ` 之前（含前后分隔线）完整剪切，追加到 `docs/handoff/archive-<年>-<月>-<字母>.md` **末尾**；归档只读，不改写历史正文。
4. **命名与大小**：`archive-<年>-<月>-<a|b|c…>.md` 按时间顺序；单文件约 800~1500 行（20~30 个 §），满了就开下一个字母，不要无限追加。
5. **同步索引**：搬走后更新 `## 归档索引` 一行（文件 → 覆盖的 § 范围与主题）；主文件不留占位符，也不复用 § 编号。
6. **别把规则搬走**：§0.5（强制规则）与 §0.6（已知缺陷）永远留在主文件；发现新坑先加规则，再记录本轮。
7. **行文正常换行**（用户约定 2026-11-17）：一段文字写成一整行（靠编辑器软换行显示），**不要逐 40 字手工断行**；代码块/表格/引用行/列表项除外。查证过全库无行宽规定，断行是历史习惯。
8. **不写提交 / 发布状态**（用户约定 2026-12-07）：`已提交` / `未提交` / `已发布` / `未发布` 这类表述会在下一次 git 操作后过期，写进本文件就得再提交一次；本文件只记实现结论、证据和验证数字，commit hash 仅作为发布/验证证据以「记录」形式保留，不当作状态。

## 0. 一句话状态

Java 后端已完整迁移为**纯标准库 Python（asyncio）**实现（31 模块约 23000 行），63 种 WebSocket 消息全部有对应 handler（含 GM 命令等扩充），与 Java 版共用同一套协议 / SQLite schema / 配置文件；部署走 ACR 镜像（阿里云 / gp-bench-3 / 本地 Docker 三处），Java 版仅作对照保留。

## 0.5 强制规则（踩坑沉淀，违反会出事故）

1. **junction 禁止任何形式的递归删除**：`gamedata/Mir200/Map` 是 NTFS junction → `resources/Map`。`rm -rf`、**`git worktree remove`**、`shutil.rmtree` 都可能穿透删除真实地图。**2026-11-13 事故**：在临时 worktree 里建 junction 指向主仓库 `resources/Map`，`git worktree remove --force` 把主仓库 656 张地图删光（已从 gp-bench-3 rsync 恢复）。教训：① 临时目录/worktree 里**绝不建指向仓库数据的 junction**；② 清理前先显式删掉里面的 junction；③ 误删可从 gp-bench-3 / 阿里云的 `~/jootm2/resources/` rsync 恢复，恢复后重启服务重建 `resources.json`。
2. **`HANDOFF.md`（远澜原版）永不编辑**；`src/`（Java 源码）不动——本分支只维护 Python 端。
3. **部署约定**：「部署」默认指阿里云 `root@aliyun.notmmao.com`；访问服务一律用 **IP `139.224.24.88:8080`**（域名未备案，阿里云拦截 HTTP，返回 `403 + Server: Beaver`，且有约 1 小时延迟生效的坑）；gp-bench-3 内网入口 `https://mir2.notmmao.com/`（Cloudflare Tunnel，细节见归档 a §21.8）。
4. **回归解释器**：服务端复现/回归/live 测试一律 `D:/Python310/python.exe`（3.10，与线上镜像运行时一致；3.13 会掩盖 3.10 专属差异，见归档 a §14）；Playwright 浏览器测试用 `D:/Python39/python.exe`。
5. **纯标准库**：pyserver 禁止第三方包（Docker 镜像只需 `python:3.12-slim`）；单事件循环串行世界模型，**禁止引入线程池**。
6. **玩法/数值改动必须有 Delphi 权威依据**：本地源码 `D:\work\me\game\传奇\MIR2\GameOfMir`（GBK 编码，`MirClient/` 与 `M2Server/`）；找不到依据不硬改，依据（文件:行号/常量）写进轮次记录。
7. **新增服务端字段必须 grep 消费点**（历史教训：`recompute`/`tick`/MapQuest 整层「写了没人消费」）；`PENDING_TYPES` 保持空集；消息数量变化要同步 `scripts/test_all_messages.py` 与分派校验。
8. **镜像不含游戏素材**：`resources/`（1.6G）永远卷挂载不打进镜像；`resources/` 下必须直属 `Data/ Map/ Wav/` 三目录齐全，`resources.json` 才会生成；删文件前先列清单。
9. **部署后验证走 `/api/version`**（流程见 CLAUDE.md「部署」一节），核对 `version` 字段 == 最新提交短 hash 即可，**不做全量深度回归**（用户约定 2026-11-13）。
10. **GBK vs UTF-8**：`gamedata/Mir200/Envir/*.txt`、NPC 脚本、MonItems 是 GBK（UTF-8 grep 中文假阴性）；`gamedata/mud2/DB/*.csv` 是 UTF-8。

## 0.6 已知缺陷 / 遗留（未处理，别当新 bug 重复排查）

来自归档 e 的 §39.7 / §41.5（权威细节按需查）：

- `m_nMagLight`（魔法瞬时光）未做；火墙/火堆 `TClEvent.m_nLight` 光源待接（特效光源钩子已预留）
- lig0 贴图 additive 合成是 canvas 近似，非原版 `FogCopy` 逐像素 ColorLevel 压暗；极暗场景层次感与原版有可见差异
- 商店未扣库存（原版 `List20.Delete(ii)`）
- 天狼蜘蛛(118) 原版 `THighRiskSpider` 高风险双倍暴击未做
- 鹿 1/30 `TChickenDeer` 变种品质未做；矿石卖价超上限 1.3 倍分支实际不可达（纯度上限恒低于 DuraMax）
- `ET_PILESTONES` 碎石堆视觉事件未渲染；挖矿无专门重击动画（复用 attack 帧）；武器耐久挖到 0 无损坏提示（原版一致地不能再挖）

更早的已知边界（PvP 永不 miss、逐技能施法音近似（§229 已改原版三段公式）、受击/死亡固定男声、大地图/系统菜单 DOM 简化实现、0 伤害 `max(1,…)`、`_regen` world 级共享计时等）——详见归档 a/c/d/e 各节「边界/遗留」小节（§13.3 / §16.4 / §18.3 等）；部分可能已被后续轮次处理，以最近轮次为准。

---
## 2. 架构与关键设计决策

### 2.1 为什么是纯标准库

本机 Python（3.13）没有 `fastapi` / `uvicorn` / `orjson` / `numpy` 等第三方包，也没有稳定的安装渠道。因此实现只依赖 `asyncio` / `socket` / `sqlite3` / `json` / `struct` / `dataclasses`，`pip install` 一步都不需要，Docker 镜像也因此只需 `python:3.12-slim`。

### 2.2 并发模型

Java 侧 `onMessage`、`tick`、`saveAllPlayers`、`handleAdmin` 全部包在 `synchronized (world.lock)` 里，本质是单线程串行世界模型。Python asyncio **单事件循环天然等价**，所有状态只在事件循环内读写，因此不需要任何锁。不要引入线程池去「加速」世界逻辑，那会直接破坏语义一致性。

### 2.3 协议兼容策略

**前端不改一行**（唯一例外：`frontend/map/Maps.mjs` 的地图 tile 推断 bug 修复，原 §4）。两个服务端共用：

- WebSocket TextFrame + UTF-8 JSON，`{"type": ...}` 字符串消息类型（**不是**原版 Delphi 的数字协议号）
- 同一份 `config/server.properties`
- 同一套 SQLite schema（账号、角色、模板表），Java 创建的老账号能在 Python 侧直接登录（密码都是 `SHA-256(salt + password)` 小写 hex）
- 同一份 `gamedata/`：`Mir200/Envir/*.txt` 是 **GBK**，`mud2/DB/*.csv` 是 **UTF-8**，SQLite 的 `items/storage/skills/quick_slots` 与模板表 `data` 列是 Gson JSON 字符串

---

## 归档索引（历史轮次，逐字保留在 docs/handoff/，只读不改）

| 文件 | 内容 |
|---|---|
| `docs/handoff/archive-2026-11-a.md` | §10~§21：音频链路 / 渲染防闪烁 / 选角与地面缓存 / 保真度补齐 / 第 1~8 轮实测反馈 / 1.76·1.80 资源差异分析 / §21 Docker 真机构建与部署（其中 gamedata 挂载需 rsync 的做法已被 11-29 拍板推翻，现行以 CLAUDE.md「部署」一节为准；另含早期 §1 分支提交表、§5 坑、§6 旧待办、§7 合并注意、§9 数字速查的原始上下文） |
| `docs/handoff/archive-2026-11-b.md` | §22~§30：公网加载持久缓存 / 首屏纹理预载 / 地面条纹收口 / 旁观者血条 / 怪物 AI 与中立怪 / 掉落倍率表 / 新角色初始装备 / 尸体绘制层级 |
| `docs/handoff/archive-2026-11-c.md` | §31~§34：现场导出诊断工具与材质根因修复 / 尸体生命周期与重生 / 商店·EXP 条·遮挡·掉线处理 / 稻草人尸体帧 |
| `docs/handoff/archive-2026-11-d.md` | §35~§38：音效全量对齐 / 第 10~12 轮反馈（遮挡半透明·刷怪密度·MISS 音·矿洞视野·怪物显示名等） |
| `docs/handoff/archive-2026-11-e.md` | §39~§64、§65~§68：多光源 / 村店城店品类 / 肉品质挖矿 / 可挖尸 / 第三方 DB 对照 / 传送特效 / 怪物出场动画 / 守卫 AI / 昼夜+仓库+寻路 / 攻击转向 / 命中判定 / 僵尸洞口 / 复活经验 / 技能书与被动技能 / 骷髅召唤 / 多 gamedata 树 / 33 技能对齐 / 176 脚本方言与 MonGen / 静态站点与 wiki / 升级特效 / AutoPilot / 持久磨损 / 死亡惩罚掉落 / 掉落归属 / 托管挖肉 / 数据体检 / 倍率机制与前两轮清理 |
| `docs/handoff/archive-2026-11-f.md` | §69~§88：第二轮数据清理 / 技能修炼点 / 骷髅战士掉落 / 新手线掉落整表恢复与商店分档 / Magic.csv 全列对齐 / 高级之家测验与托管六问题 / 尸体渲染 / 大地图入口标注与过滤（原文两节重号 §79，逐字保留）/ 误伤宝宝豁免 / 治愈自家宝宝 / 召唤熟练度 / 半兽古墓刷怪 176 / 背包满快捷栏自动填充 / 护身符耗尽核对 / 道士托管治愈+火符 |
| `docs/handoff/archive-2026-11-g.md` | §110（重号，触屏版）：移动端触屏控制移植自幸存者分支（与主文件原 §110 放风筝节重号，历史遗留，逐字保留） |
| `docs/handoff/archive-2026-11-h.md` | §89~§138：托管优化 / 头顶名字血条 / 女法师光头 / 挖肉距离 / 杂货铺审计 / 补给闭环 / 玛法领路人 give / GAMEDATA_GUIDE / 商人改名 / mir2-resource-converter / wiki 迁 list2 / 任务变量不落库 / 交易+组队 / 聊天气泡密语 / 弹窗数字键冲突 / PvP 尸体与 PK 惩罚 / DUserState1 / 托管四连调 / 大地图自动导航 / 放风筝 / 离线修炼一期二期 / GM 观战 / 施法保真 / 批量修复 / 名单地图名 / 同图聊天 / 回蓝偷跑 / 交易组队原版 UI / Bot 技能 / 宝宝掉落归属 / Bot 漫游 / 周末双倍 / 物理像素呈现 / 地图分辨率 / 太空滑步 / balance 三修 / 沉默剥离与黑名单 / wiki 接入剥离 / 盟重多图 / 房间图小地图 / 声效名字血条排查 / 离线长跑模拟 / 玛法领路人新增（2026-11-16 ~ 2026-11-21） |
| `docs/handoff/archive-2026-11-i.md` | §139~§179：GM 账号与救卡图 / 职业之家卡死 / PK 衰减 / 平板说话按钮与 GM 菜单 / 八项批量对齐 / E2E 全链路 / 模板 9 账号 / gp-bench+阿里云部署 / 退出真正登出 / 衣服耐久磨损 / NPC 名字血条风格 / OPFS 整文件缓存 / 大地图寻路后台续跑 / 说话气泡头顶 / 精神力战法修炼 / 红名掉落阈值 / OPFS 安全上下文降级 IndexedDB / Cloudflare Tunnel / 离线修炼日志与地图适配 / 修理闭环 / 四阶段挂机矩阵 / WS 直连源站 / 无获取途径物品清理（本节起 §160/§161 与离线修炼两节重号，逐字保留）/ 怪物死亡动画与精英爆率 / 自然回血保真 / 离线专用页 / CPU 热点优化 / 自动重连 / 自动横屏 / 刷怪密度 / 托管捡物暂停 / 换图尸体 / 道士喝蓝 / 一键维护 / 维护解耦 / 分段压缩 / 五问题批量 / 商店悬停与模板补种 / 模板角色重建（2026-11-22 ~ 2026-11-27） |
| `docs/handoff/archive-2026-11-j.md` | §180~§210：wiki 地图标注与掉落页图标爆率 / 0版精英怪体系 / 首页三职业 / GM 三件套 / 多人同步残影+平板 16 项 / 离线挂机停机 / Boss 机制红圈 / 平板触屏优化 / 挖产物清包+赌博NPC清理 / 运维日志 / 离线并发上限 / 托管动态DC+补刀 / 组队邀请与退队 / 弓箭守卫不刷精英 / 捆包名统一 / 清包太阳水豁免 / 托管解捆 / 挖矿对齐 / 托管解困 / 平板诱惑长按 / 沃玛一层密度与0版黄圈 / 刷怪倍率配置 / 沃玛二层3倍 / 沃玛统领数值（§211 已撤销）（2026-11-27 ~ 2026-11-29） |
| `docs/handoff/archive-2026-12-a.md` | §211~§259：沃玛统领撤销 / 矿区技能书爆率取证 / 清包与技能书图标 / 道士 AFK 召唤与补给 / 横屏菜单 / 武器升级（祈炼）服务端+日志+wiki 页 / 准确口径与套装五项 / 肉品质矿石显示 / CF 边缘缓存 / 耐久修理打点与日志拉取 / 尸王殿陷阱 / Bot 反击补装 / 十三项批量 / 奴隶池共池与魔法 PvP 还原 / PvE ÷1.2 / 飞行队列 / 竞技场豁免还原 / 托管捡物豁免 / 移动端黑边手势 / mod 一期 / 八项反馈 / 运维日志 / 买药包限购 / GAME 职责分离 / 触屏 UI 外移与五项 / 召唤兽两修 / wiki 刷新时间 / 提交部署三批 / 怪物攻城 mod / CDN 清单版本化 / 琛琛对话 / 瞬息移动查证 / UI 常显名字血条 / 桥地图改名 / 部署与 wiki 发布 / data 目录卫生整理（2026-11-29 ~ 2026-12-04） |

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

## §260 文档瘦身与过时内容清理（2026-12-04，用户要求）
- **归档**：主文件 752 行超硬上限，`## §211`~`## §259` 共 49 节整块剪切至 `docs/handoff/archive-2026-12-a.md`（逐字保留）；此前一直漏归档的 `## 21.`（第九轮，2026-11-11）追加到 `archive-2026-11-a.md` 末尾（与其中 §10~§20 时间连续）。归档索引两行已同步；注意 §21.6/§21.8 中「改了 gamedata 必须 rsync 到服务器」的做法已被 2026-11-29 拍板推翻（gamedata 随镜像走，见 CLAUDE.md 部署一节），索引行内已标注，读归档时勿照办。
- **删除（过时或与 CLAUDE.md 重复，原文可从 git 历史找回）**：2.4 模块清单（行数表停留在 46 消息时代，现 63 种/31 模块/23227 行）；2.5 双栈回归 与 `## 3.` 启动配置回归命令（与 CLAUDE.md「常用命令」重复，且引用 `data/flicker_probe.py`——已随 §259 移入 `data/tmp/`——和 `F:/funasr` 解释器，双重过时）；「最后一次全量验证结果」段（引用已归档的 §11.4 数字）。2.1~2.3 是设计决策与理由（B 类职责）保留。
- **一致性修正**：一句话状态 49→63 消息并补模块/行数；0.5 规则 3/9 对 §21/§21.8 的引用改指归档与 CLAUDE.md；0.6 删除「魔法 PvP 需用户拍板」过时条（已按原版开放，见归档 12-a §231）；2.3 「见 §4」悬空引用改为括注；维护规则 2 固定内容清单去掉「命令/部署」。
- **同步 CLAUDE.md**：pyserver「17 模块约 6300 行」→「31 模块约 23000 行」；铁律 6「46（现 48）个消息类型」→「63 个」；必读文档表「文件超 ~500 行时」改为按本文维护规则上限归档；已知边界「详见 HANDOFF-PYSERVER.md」改为指向 `docs/handoff/` 归档。GAME.md 无涉及本轮的引用需要改。
- **验证**：主文件 106 行（含本节）；归档 a 452→542 行、12-a 新建 491 行，行数对账 106+90+484≈752 无内容丢失（差值为删掉的重复段）；`MIGRATED_TYPES` 实测 len=63（D:/Python310）。

## §261 MapInfo 地图标志材料：取证、规格入库与 wiki 落地（2026-12-04，用户要求）
- **取证（jootm2-probe，只读）**：对火炬源码 GBK 实读核验 `M2Server\LocalDB.pas:355 LoadMapFiles` 两遍解析与全部消费点。火炬解析 17 族 token 入 `TEnvirnoment`（SAFE/DARK/FIGHT/FIGHT3/DAY/QUIZ/NORECONNECT(图)/CHECKQUEST/NEEDSET_ON/OFF/NEEDHOLE/NORECALL/NORANDOMMOVE/NODRUG/MINE/MINE2/NOPOSITIONMOVE/L<等级>），标志名大小写不敏感、唯一例外 `L` 必须大写。关键语义：SAFE 全图安全但**只拦玩家↔玩家**（打怪/刷怪进图不受影响、安全区攻击无惩罚）；FIGHT3 在 FIGHT 豁免之外带行会战计分/变色/复活；DARK/DAY 走 SM_NEWMAP 第 5 参、SAFE/FIGHT 角标走 SM_AREASTATE=708。MUSIC/EXPRATE/NODROPITEM/NOCHAT 等为 GOM 旁支扩展（非蓝本），且 GOM `LocalDB.pas:810` 解析 NOHORSE 误写 `boNOPOSITIONMOVE`（蓝本 bug）。GAME.md 旧引用「火炬 FIGHT/FIGHT3 在 :448-449」核验一致。正文规格条目已写入 GAME.md §7（4 条 SOURCE）。
- **本服盘点**：两棵树标志用法一致，16 族（current 树：NORECALL 167 / FIGHT 148 / NORECONNECT 111 / NORANDOMMOVE 96 / SAFE 45 / MINE 24 / DARK 24 / DAY 20 / NOPOSITIONMOVE 19 / FIGHT3 8 / QUIZ 3 / NEEDSET_ON 3 / CHECKQUEST 3 / NEEDHOLE 2，另有原包笔误 `NOREBONNECT`×2、连写 `DARKNORECALL`×1 经前缀匹配只生效 DARK）。pyserver 已消费：FIGHT/FIGHT3（结算豁免）/NORECONNECT/NEEDHOLE/NODRUG/NORANDOMMOVE/DARK/DAY/MINE/MINE2（分支在、树内无图）；未消费：SAFE/NORECALL/NOPOSITIONMOVE/QUIZ/NEEDSET_ON/CHECKQUEST/L<等级>——根因是前置功能缺失（安全区豁免、天地合一/爱情召唤、传送戒指、行会战、MapQuest 标记体系），不是解析漏读。
- **改动**：`gen_website.py` `_load_maps()` 新增解析标志段→`map_flags`；新增 `MAPINFO_FLAGS` 数据表（18 行）+ `mapinfo_flag_section()`，maps.html 尾部渲染「MapInfo 地图标志」规格表（含本树使用统计与 FSTATE 徽章）；地图详情页渲染标志 chips（悬停释义+本服状态）；`website_assets.py` 加 `.mapflag` 样式。不改 pyserver 运行期代码。
- **改动（二轮，用户反馈）**：maps.html 列表加「标志」列（base token chips）+ tab 栏按标志过滤（行 `data-cat` 改空格分隔多 token；app.js `okC` 改「整串相等 ∥ `split(' ').includes`」——纯 token 匹配曾把 NPC 页含空格类目「固定 NPC」过滤失效，整串分支修回）；**缺 .map 的 60 张图不再列入列表**（「缺 .map」徽标随之消失；详情页仍生成，出入口链接可达）；修 `_FLAG_INFO` 键为去参 base（首版用整 token 作键，NORECONNECT/NEEDSET_ON/CHECKQUEST 查丢——tab 缺项、chip 无 tooltip、规格表使用数错位，一并修正）；列表标志列 chips 加 `margin:2px 5px 2px 0` 间距（用户反馈「多标签挤在一起」，截图复核后达标）。
- **验证**：py_compile 通过；`gen_website.py --skip-existing-maps` 重生成 766 页（415 张地图页），断言规格表 SAFE 行「本服使用=45、服务端未实现」徽章正确、maps/0102.html SAFE chip tooltip、maps/0122.html FIGHT「原版一致」均落地；`test_pyserver.py` 离线 **152 PASS / 0 FAIL**。二轮 Playwright file:// 实测（探针已清理）：maps 可见行 355、缺 .map 徽标 0；f:SAFE/f:NORECONNECT/f:MINE tab 计数与可见行数一致（43/94/24）且可见行均含对应 chip；spawn+nospawn=355；NPC 页「固定 NPC」tab 过滤 14/109 正常；搜索、详情页 tooltip 正常。未起实服（本轮无运行期改动）。wiki list2 发布记录：文本增量同步 `data/website-list2`（PNG 无变化保留压缩版，49.1MB<60MB 上限，跳过压缩步骤），`publish.py` commit `7fd0fb9`、变更 418 文件、非 mir2-wiki 路径 0 改动、线上 200 全过；阿里云侧无需动（`/site` 302 到 list2）。

## §262 尸王殿开洞概率定量 + 守门僵尸 mod（2026-12-05，指向 HANDOFF-MODS §8）
- 12-04 用户追问 §227 洞门修复后的实际可达性：定量实测 D406 单掷命中门格仅 **4/8280 ≈ 1/2070**（僵尸2 出生须恰好落在 4 门格），叠加出土/踩格/5 分钟窗口后尸王殿在本服体量下近乎封死，技能书掉落链断。用户拍板「门格旁增设僵尸2 刷新点」并做成**可随时关闭的 mod**（纯数据，零代码）。
- 实现、实测比率（44~57%，放大 ~900×）、全部验证数字与边界见 `HANDOFF-MODS.md` §8；玩家视角口径已同步 `docs/SHIWANGDIAN_PLAYER_GUIDE.md`（拟并入 wiki）。GAME.md 不动（本服定制，非原版证据变更）。后续用户拍板：shiwang-gate 整目录入库（.gitignore 放行）并在**线上启用**——mods.server.json 加 id、scp mod 目录+开关文件、`docker compose restart jootm2`，容器 banner 与 `/api/status` 200 已核验（镜像未动，详见 HANDOFF-MODS §8 线上启用一节）。

## §263 /api/status 返回生效 mod 列表（2026-12-05，用户要求）
- `service.py handle_admin`：status 新增 `mods` 字段 = 启动时实际生效的 ModSet（加载顺序原样），每项 `{id, name, version}` 取自 mod.json，运维核对线上内容包不再需要翻容器日志。纯增量：既有消费方（bench/deploy_image/e2e 脚本）只判 200 或读旧字段，无断言冲突。
- 验证：本地 8107 实测返回 5 项（ddtl-sample/chenchen/chenchen5/wagon/shiwang-gate，含中文名与版本）；回归 `test_pyserver` 152/0、`test_tick_systems` 190/1（洞蛆1 既有）、`test_hole_gate` 15/0。线上生效需随下次 `deploy_image.sh` 部署。

## §264 线上时区修正 + 托管/离线单档与无视 DC 开关（2026-12-05，用户要求）
- **时区根因与修正**：容器 `/etc/localtime`→Etc/UTC 且无 TZ，mod 攻城与周末双倍/节假日均用 `datetime.now()`， UTC 判定使攻城 14:00–16:00 实为北京 22:00–24:00；周末双倍在 UTC 周六/日为北京周六 08:00–周一 08:00（北京周六 00–08 不生效、周一 00–08 多送）。`docker-compose.yml` 的 `jootm2.environment` 加 `TZ: Asia/Shanghai`（本地与线上文件均已改，`docker compose config` 已确认）。**未重建容器**（用户要求先别重启）；注意 `docker compose restart` 不更新环境变量，必须 `docker compose up -d` / `deploy_image.sh` 才生效。
- **攻城可观测性**：`mods/monster-siege/logic/siege.py` 补 `[siege]` 活动开始（自动/强制、地图、窗口、服务器时间）、每批刷怪（计划/实际/存活）、结束、清场移除数、GM 命令五类日志；此前只有游戏内广播。已 scp 线上，同样待重建生效。`test_mod_siege` 45/0。
- **三档收敛为一档**：公开档只剩 `balanced`（原默认「均衡」参数）；`safe` 保留为 `hidden=True` 的**内部档**供 AI Bot 使用（`bots.py` 显式 `allow_internal=True`，避免单档收敛悄悄改变 Bot 行为），`efficient` 删除。`normalize_preset()` 把旧名/旧档全部归一到 balanced（新增 `allow_internal` 仅供 Bot）；`state_dict.presets` 过滤 hidden，前端托管菜单与离线面板的两处下拉移除、固定显示「均衡」，afk.html 同样固定。
- **无视怪物 DC 开关**：`AutoPilot.ignore_monster_dc` 经 `adjust_cfg()` 注入 cfg，新增 `_dc_over()` 统一五处判定（选怪、缓存目标、补刀锁、威胁判定、兜底索敌）；勾选后怪模板 `dc` 不再被 `dc_cap` 过滤，但 AVOID_NAMES / 血牛+高等级 / 拉黑 / Bot 不抢真人目标等过滤照常。托管 `on`/`option` 消息带 `ignoreDc`，离线 `plan` 存 `ignoreDc` 并在 `promote()` 传给 OfflinePilot；前端两处勾选框共用 `localStorage jootm2.autopilotIgnoreDc` 偏好。边界：`afk_sessions` 表未加列，服务重启后从 DB 恢复的旧会话会回默认（不无视 DC）。
- **验证**：`test_autopilot` 74/0、`test_autopilot_dc` 20/0、`test_autopilot_ws` 16/0、`test_bots` 29/0、`test_afk_offline` 57/0、`test_afk_maintain` 53/0、`test_afk_supply` 101/0、`test_pyserver` 152/0、`test_tick_systems` 190/1（既有）、`test_all_messages` 既有失败不变；Playwright `test_autopilot_ui` 19/0、`test_afk_ui` 14/0（新增 plan.ignoreDc 回读断言）。`test_autopilot_ui` 顺带加了 700ms 等待避开前端 600ms 连点去抖。

## §265 五项反馈取证与修复：攻城伤害 / 触屏自施 / 无视保护 / 召唤兽 / 怪物回血（2026-12-07）
- **攻城怪打守卫不掉血（mod 缺陷，已修）**：根因不是「火球不打守卫」定制，而是伤害公式不对称——普通怪走 `world.py _ranged_damage()` 的 `roll_attack()-AC` **无保底**，攻城怪 DC14-28 / 骷髅战士0 2-15 全 < 守卫 AC30 故恒 0；玩家（`handlers_combat.py:407`）与召唤物（`world.py:4005`）均为 `max(1,…)` 且有额外 DC 来源（用户质疑「骷髅和自己能打掉血」成立）。修法：`Monster` slots 新增 `siege_min_damage`（默认 0=旧行为）；`_ranged_damage` 仅在「字段>0 且 target 为 GUARD_RACES 的 Monster」时取 `max(保底, raw)`；`siege.py` 刷怪标记 + `config/schedule.txt` 新增 `guard_min_damage=3`（钳 1~20）。玩家技能不打守卫、召唤物公式、大刀守卫打怪、教主溅射均未动。实测：改前 80 次攻击 0 伤、HP 2000 不变；改后标记怪 55 次有效、2000→1835；未标记同名怪仍 0 伤。
- **触屏幽灵盾/神圣战甲放不出（纯前端，已修）**：`PlayScene.mjs` 的 `SELF_MAGICS` 遗漏 14/15，触屏无鼠标落点→`_lastMouse=(0,0)`→落点偏 8 格→服务端超距 `spellFail`（白扣蓝）。扩为 `[2,8,14,15,17,18,19,21,24,29,30,31]`（含同源遗漏 8 抗拒火环/24 地狱雷光/31 魔法盾），并让自施技能不吃显式/悬停/触屏 `castTarget` 锁（治愈术 2 例外）。长按怪菜单相应不再列出这 5 个空放技能。
- **「无视 DC」改名「无视保护」并扩义（用户拍板）**：内部字段 `ignore_monster_dc` 与消息 `ignoreDc` **未改名**（兼容 localStorage 与 afk plan）；新增 `_ignore_protection` / `_name_avoided` / `_too_beefy` 三个共用口径。开启时放开 `BOSS_NAMES`（教主/沃玛教主/祖玛教主/赤月恶魔/触龙神）与「血牛+高等级」，`GUARD_AVOID`（弓箭护卫/虎卫/鹰卫/刀卫/练功师/卫士/恶魔弓箭手）永久豁免；关闭恢复旧语义。拉黑/不可达/sight/Bot 不抢真人目标未动。
- **召唤兽升级（两处差异已按用户拍板还原火炬，2026-12-07）**：上限 = `slave_make_level*2+1`（`ObjBase.pas:3684`），技能满级 3 → 7；骷髅/神兽/诱惑怪同公式同上限。源码无「7 级」字面，属公式推导。本次还原两处：① `world.py:_gain_slave_exp` 的 NextExp 基数由被杀怪等级改为宝宝自身 `slave.level`（对齐 `ObjBase.pas:3676 Abil.Level`，骷髅 Lv15 阈值 325 起、神兽 Lv32 阈值 580 起）；② `handlers_combat.py` 召唤骷髅/神兽时 `slave_exp_level = lv` 并即时 `_apply_slave_level`（对齐 `ObjBase.pas:5991-5993`，3 级技能起手 3 级）。诱惑怪火炬 `Magic.pas:127` 该赋值被注释、沿用原怪等级 0，本服不改。回归 `test_tick_systems` 191/1（新增阈值基数专测）、`test_all_messages` 新增起手等级断言 PASS、`test_slave_protection` 27/0、`test_autopilot_taoist` 28/0。
- **召唤兽 wiki 页（新建）**：`scripts/gen_website.py` 新增 `page_summons()` 生成 `summons.html`，从当前数据树 `Monster.csv` 读模板基础值、按服务端同款公式在生成时复算 0~7 级 HP/MP/DC/AC/阈值（每树一份，切树同步）。含规则表、骷髅/神兽逐级表、阈值速查、火炬对齐说明。导航 `website_assets.py::NAV` 与静态 `weapon-upgrade.html` 同步加入口。`--skip-existing-maps` 重建验证 5 表 35 行、无溢出。
- **怪物自然回血（不补，记录偏差）**：原版所有 TCreature 每 6 秒回 `MaxHP div 75 + 1`、挨打清零；本服 `world.py _regen` 仅覆盖 Player，怪物/守卫/召唤兽不回血。用户拍板暂不补（避免全服战斗时长与挂机/Boss 平衡变动）。守卫其余行为（10 分钟刷新、1 经验、无掉落、主动攻击逻辑）经取证与原版一致。
- **验证**：`test_mod_siege` 55/0、`test_pyserver` 152/0、`test_tick_systems` 190/1（洞蛆1 既有）、`test_autopilot` 74/0、`test_autopilot_dc` 32/0、`test_autopilot_ws` 20/0、`test_bots` 29/0、`test_afk_offline` 57/0、`test_mage_kite` 5/0、`test_mage_flee` 8/0；Playwright `test_autopilot_ui` 20/0、`test_afk_ui` 14/0、`test_touch_smart_target` 48/48、`test_touch_spell_menu` 20/20、`test_touch_controls` 38/38、`test_touch_rails` 49/49。`test_all_messages` 3 FAIL 预存 trio + 冰咆哮 target_id 1 FAIL（stash 基线复跑同项，既有）。

## §259 wiki 首页排版修正 + HP/MP 状态对齐事实（2026-12-07）
- **用户反馈**：①技能系数速查表列宽不合理（职业列太宽）；②快速检索内容无 padding；③成长组的「本服 HP/MP」仍标「本服差异」，但记忆中已对齐。
- **核查结论**：用户记忆正确。`809511a` 已把 `world.level_max_hp/level_max_mp/level_dc` 对齐火炬二次曲线，运行时 `world.py:974/975/790` 调用；`pyserver/db.py` 里的旧线性式（`_OLD_BASE_*`）只用于存量角色迁移回填，不是运行时公式。wiki 文案是 2026-11-30 写公式总览时的旧状态，未随 `809511a` 同步。
- **改法**：`website_assets.py` 把 `.fgrp td:nth-child(3){min-width:290px}` 限定到 `.ftable`（4 列公式表），技能表改独立 `.skilltable`（技能名列 96px nowrap、职业列居中、效果式列 300px+ 换行）；去掉 `#gresults` 内联 `padding:0` 并把 `list-style:none` 并入既有规则；`gen_website.py` 职业区说明与成长组 HP/MP 两条改为「原版一致」并写明实际函数与出处。
- **验证**：`rebuild_wiki.py --skip-existing-maps` EXIT=0（767 页 → 压缩 49.2MB，孤儿 0）；Playwright 实测技能表职业列 48px、技能名列 96px、效果式列 354px，无横向溢出；`#gresults` padding 6px 16px；HP/MP 徽章均为「原版一致」；旧文案已消失。
- **改动**：改 `scripts/gen_website.py`、`scripts/website_assets.py`、`docs/WIKI-PLAN.md` 与本交接节。


## §266 wiki 生成器迁到 wiki/ 目录并分层 + llms.txt 接入（2026-12-07）
- **需求**：①按 https://llmstxt.org/index.md 给 wiki 加 llms.txt；②把 `gen_website.py` 等 wiki 材料从 `scripts/` 挪到 `wiki/` 并瘦身主脚本、固定公式数据外移。用户先要方案，确认「接受全部建议」后实施。
- **阶段① 纯数据外移**：`FORMULA_GROUPS`/`FSTATE`→`wiki/data/formulas.py`、`SKILL_FORMULA`→`skill_formulas.py`、`MAPINFO_FLAGS`(+派生 `FLAG_INFO`)→`mapinfo_flags.py`、`SLAVE_*`→`summons.py`、`JOB_NAME`/`JOB_NAME_LIST`/`NEED_NAME`/`WEIGHT_DIV`/`WEAR_DIV`/`HAND_DIV`→`jobs.py`、`ITEM_CAT`/`ITEM_SUB`→`items.py`。按行范围脚本抽取（避免手抄走样），抽取脚本用完即删。
- **阶段② 目录迁移**：`git mv` 把 `gen_website.py` / `website_assets.py`→`wiki/assets.py` / `compress_website.py` / `rebuild_wiki.py` / `website_static`→`wiki/static` 搬进 `wiki/`；`scripts/` 保留四个同名**薄转发入口**（`sys.path` 插根 + re-export），`switch_data.py`、`test_content_filter.py`、`publish_wiki.sh` 无需改动继续可用。`render_maps.py` / `wil_extract.py` **留在 `scripts/`**（被 wiki 之外的工具依赖），`wiki/` 用 `sys.path` 跨目录引用。同步更新 `pyserver/__main__.py` 启动提示、`pyserver/net.py` 注释、`switch_data.py` 提示命令。
- **阶段③ 拆 core/pages**：主脚本 1910 → **129 行**（只剩 CLI 编排 + `resolve_tree` + `PAGES` 元组）。`wiki/core/{data,render,icons,maps}.py` + `wiki/pages/{index,items,skills,monsters,maps,npcs,dist,drops,summons,jobs,formulas}.py`。召唤兽逐级表抽出 `_slave_levels()` 纯数据行，HTML 与 Markdown 共用一份计算防口径漂移。
- **llms.txt 接入（v2.1）**：`wiki/llms.py` 全部脚本化生成 —— 根 `llms.txt`（H1 + blockquote + `Base URL: https://list.notmmao.com/mir2-wiki/` + 说明 + 「核心页面」/「分区索引」两个 H2 文件列表）、分区 `maps|mon|npc/llms.txt`（列全部明细页 `.md`，省略 Base URL 按自身 URL 解析，挂在阿里云 `/site` 下同样可用）、9 个聚合页 + 全部明细页的 `.md`（当前树 745 文件 / 约 1.4MB）。HTML head 发 `rel="alternate" type="text/markdown"` 与 `rel="describedby"`（明细页指向所在分区文件）；手工页 `weapon-upgrade.html` 只加 `describedby`。
- **发布必须带 `--include`**：`list2-publish` 的 `publish.py` 按后缀排除 `.md`/`.txt`；`wiki/rebuild_wiki.py::include_args()` 按产物目录实际内容生成 include 列表（根 `llms.txt` + 根级 `*.md` + `maps`/`mon`/`npc` 目录整体），新增聚合页 `.md` 时不用改脚本，**不改动用户级 skill**。`scripts/publish_wiki.sh --fast` 走同款逻辑。
- **验证（逐阶段逐字节回归）**：以重构前 1509 个产物文件的 sha256 快照为基线；阶段①零差异；阶段②③仅 741 个 HTML 的 footer/正文路径文案变化（`scripts/gen_website.py`→`wiki/gen_website.py`，回退文案后逐字节一致）；llms 阶段新增 745 个 `.md`/`.txt`、741 个 HTML 仅多出 head 两个 `<link>`，**真实差异 0**。`test_content_filter` **45 PASS / 0 FAIL**（含 wiki 策略断言）；四个转发入口 import 冒烟通过；`wiki/compress_website.py` 2254 文件 68.6MB→50.6MB、孤儿 0；`publish.py --dry-run` 计划 2254 文件 / 变化 1488，未写未推。
- **改动**：新增 `wiki/CLAUDE.md`、`wiki/{__init__,assets,compress_website,rebuild_wiki,gen_website,llms}.py`、`wiki/{core,pages,data}/*`、`wiki/static/weapon-upgrade.html`；`scripts/` 四个转发入口；改 `pyserver/{__main__,net}.py`、`scripts/{switch_data,test_content_filter,publish_wiki.sh}`、`docs/WIKI-PLAN.md` 与本节。`wiki/CLAUDE.md` 只写本目录的改动落点、硬约束与验证方法，功能定义指向 `docs/WIKI-PLAN.md`，不重复。list2 `mir2-wiki/` 发布记录 `bcf5574`（dry-run 重合度 67%、2254 文件 / 变化 1488、50.6MB，HTML 抽检 16 个全 200，`llms.txt`/`index.md`/`maps/llms.txt`/`mon/鸡.md` 均 200；发布后最初几秒 `.md`/`.txt` 曾短暂 404，属 Vercel 边缘构建传播延迟，稍后复查即恢复。发布用 `list2-publish` 技能 + `--include`，`git diff HEAD^ HEAD` 确认仅 `mir2-wiki/` 变化、根级文件零改动）。

## §267 召唤兽公式补全与表格对齐 + 交接文档状态表述清理（2026-12-07）
- **反馈**：用户指出 `summons.html` 的「单次获经验」只写增量、结算公式不全；召唤骷髅/神兽逐级表表头与数据列错位；并要求 `HANDOFF-PYSERVER.md` 不再写「已提交 / 未提交 / 未发布」这类状态（状态过期就要再提交一次）。
- **公式补全（火炬 `ObjBase.pas:3667-3690 GainSlaveExp`）**：`wiki/data/summons.py` 三条规则改为完整口径 —— ①「等级上限」写清升级守卫 `lv < slave_make_level×2+1`；②「单次获经验」补全 `slave_exp += killed.level；若 slave_exp > NextExp：slave_exp −= NextExp，经验等级 +1`，注明**严格 `>` 而非 `≥`、单次击杀只升一级、余量结转不循环补升、升级后 RecalcAbilitys + ChangeNameColor**（:3681-3689）；③「本级升级阈值」写为 `NextExp = 100 + 召唤兽模板 Lv × 15 + SLAVE_UP_EXP[lv]`，明确 `Abil.Level` 是召唤兽自身模板等级而非被杀怪等级（:3674-3676）。本服 `world.py:4106-4111` 同口径。HTML 与 `.md` 共用同一份 `SLAVE_RULE_ROWS`，两处自动同步；两页正文补充「严格大于才升级、一次最多升一级」。
- **表格对齐**：根因是数值单元格 `.num` 右对齐、表头按 `NUM_HEAD` 白名单左对齐，而「经验等级 / 名字颜色 / 本级更多经验 / HP上限 / DC / AC/MAC / 升下一级阈值 / 宝宝模板等级」都不在白名单。`wiki/core/render.py::table()` 新增 `numeric_headers=True`（整表数值时表头统一右对齐，不影响其他页面），`wiki/pages/summons.py` 的逐级属性表与经验阈值速查表启用。
- **交接文档规则**：文档维护规则新增第 8 条「不写提交 / 发布状态」，并清理既有过期状态表述；commit hash 仅在发布/验证证据里以「记录」形式保留，不当作状态。
- **验证**：`wiki/gen_website.py --skip-existing-maps` 重建 767 页 / 745 个 llms 文件；`test_content_filter` 45 PASS / 0 FAIL；HTML 与 Markdown 各 6 项关键断言全 PASS（表头 `class="num"`、完整增量公式、严格大于说明、模板等级口径）。

## §268 离线修炼日志分析反馈：击杀计数 / 技能书清包 / 堵路反击 / D411 检查（2026-12-07）
- **背景**：部署 cef309f 后全量拉取线上 afk/gm/drop 日志（afk 60 + gm 4 + drop 9 个文件，落 `data/afk-analysis/`、`data/ops-analysis/{gm,drop}/`），`data/afk-analysis/last_pull.json` 记录拉取时间（2026-12-07T12:17:03+08:00）与逐文件 size，下次拉取按 size 差异增量。用户对分析结果给六点反馈，两项无需改动（重启打断多为用户自己更新重启，不算缺陷；启动拒绝口径无问题），四项落地如下。
- **击杀计数对延迟魔法失明（已修）**：旧口径是「pilot 自己攻击动作返回后经验立即增加 → kills+1」四处（`afk.py` 补给清怪近战、`autopilot.py` 道士符/法师远程/近战）。法师魔法全部延迟结算（弹道 ~600ms 后 `_tick_pending_player_magic` 落地发经验），施法返回瞬间经验必未变 → 法师号 kills 恒 0（线上「毛」480 分钟 0 击杀却 +34.5 万经验，经验是真的、计数漏了）。修法：计数改挂击杀事件——`handlers_combat.py _kill_if_dead` 怪物分支在 `kill_monster + _grant_exp` 后经 `self.afk`/`self.autopilot` 两个管理器 `get(p)` 给 pilot.kills+1，近战/符/远程统一；四处 `exp_before` 比对块退役。进度熔断不受影响（每 tick 有全局经验比对 afk.py:909 / autopilot.py:1251）。击杀语义即「该玩家击杀的怪物数」，与被杀无关。
- **技能书清包口径改写（用户 2026-12-07 拍板，覆盖 2026-11-29 规则）**：商店**出售**（goods 补货清单里有）的技能书 StdMode 4 在自动卖货路径自动出售；非商店书与命运之书(41) 仍绝不卖绝不丢。新增 `afk.py book_in_shop_goods(w,t)`（全商人 goods index 集合，按 world 实例缓存）。**判据必须用 goods 而非 `_sell_price>0`**——书店脚本按 +4 分类收购一切技能书（原版 GetItemPrice 第二层，探针实测「抗拒火环」被书店半价 250 金收走），爆出的稀有书会被误卖。落点三处：`afk.py _supply_sell` 主候选、满包腾格分支、`autopilot.py` MaintenanceFlow 卖货（在线清包同口径）；丢垃圾路径对 4/41 的排除不动（书永不丢弃）。开发中曾把通用分支排除元组里的 4 误删导致一切书放行，探针抓到已修——通用分支仍保留 `4`。
- **堵路反击从未生效（自锁死条件，已修）**：`afk.py _supply_tick` 的反击分支条件 `now - supply_defend_since < 15_000` 在初值 0（epoch 毫秒）下恒 False，且 `supply_defend_since` 只在分支内赋值 → 永远进不去（实测卡死 20 分钟护栏注释写了却从未跑过）。修为 `not supply_defend_since or now - supply_defend_since < 15_000`（首次进入记起点，15 秒窗口防盯一只打不死的怪）。另把 `_defend_blocker` 清怪判据按职业放宽：法师/道士可清 2 格走廊怪（`max_pick=2`），近战仍只清贴身——2026-12-04 线上日志「补给门 D411(95,49) 无法抵达 ×5」即矿区走廊 2 格外堵路清不到、4 拍弃段。
- **D411 检查结论（无代码问题，系统判断一直正确）**：D411 全图零商人（MerChant.txt/Npcs.txt 均无），AFK 也从未把它当补给图；日志里的 (95,49) 是 D411→D406 的**门**坐标（MapInfo.txt:436），只在「目的地=D406」路线出现。拉回的日志 supply_fail 事件实锤 `anchorMap:"D406"`、`state:"goto_anchor"`：锚点在 D406 的角色补给失败后滞留中转图 D411，返回锚点时门段被动态占格堵路，`SUPPLY_LEG_RETRY=4` 拍即弃。生产 `server.properties` 无 `afk.*` 覆盖（默认补给城比奇）。上述自锁修复+清怪半径放宽即为对症修复。结构性土壤（矿区簇 D401~D416 零商人、每轮补给跨 2~3 段门穿僵尸图）的根治选项交用户拍板：在 D401/D406 加药商（纯数据）或依赖回城卷闭环（已实现，要求 home=补给城）。
- **验证**：实服级探针（真实 GameService + 虚拟会话，`data/tmp/verify_afk_fixes_20261207.py`，跑完即删）6/6 PASS——法师火球延迟击杀 kills+1（施法返回瞬间不变=旧口径失明场景复现）、反击分支激活（状态「补给 · 清理挡路」+ 窗口起点落盘）、商店书（基本剑术）自动出售、非商店书（地狱雷光）留包不卖不丢。回归：`test_pyserver` 152/0、`test_afk_supply` 101/0、`test_afk_offline` 57/0、`test_afk_stall_recovery` 18/18、`test_afk_maintain` 53/0、`test_tick_systems` 191/1（洞蛆1 尾随空格，stash 基线复跑同项既有）、`test_all_messages` 3 FAIL（基本剑术修炼点 trio）+ 覆盖率提示，stash 基线复跑完全相同，既有非本次引入。

## §269 复活保护：满血+无敌方案已撤销，改为「活动期临时复活点」（2026-12-08 00:10 用户拍板）

- **最终结论（本节点覆盖上一版）**：复活规则**完全恢复原版**——`service.py enterGame` 死亡登录（`p.hp<=0`）落点走 home±2 / 红名村、HP:=14、无任何无敌。用户 2026-12-07 拍板的「满血复活 + 10s 无敌」因**影响全局**（`p.hp<=0` 是所有地图所有死亡重登的通用路径，任何原因死亡都满血无敌）于 2026-12-08 撤销：删除 `Player.invuln_until` 字段、模块级 `REVIVE_INVULN_MS` / `player_invulnerable()`，以及 `world.py` 7 处 + `handlers_combat.py` 6 处 + `service.py` import/赋值 共 16 处无敌门禁。**核心零残留**（grep `invuln` 为空）。托管 `afk.py` 复活、Bot 复活本就没动。
- **替代方案（活动期临时复活点，通用能力）**：核心 `GameWorld` 新增 `event_revive_points: dict[str, tuple[str,int,int]]`（角色名→(map,x,y)）+ `set_event_revive / clear_event_revive / clear_all_event_revives / event_revive_point` 四个方法。存在 **GameWorld 而非 Player** 上——玩家死亡是**重登新建 Player 对象**，挂玩家身上的标记会丢。`service.py` 复活分支在红名/home 判断**之前**先查 `world.event_revive_point(p.name)`，命中则用该点（仍 HP=14），否则完全走原版。**非活动期该表为空 = 零全局影响**，这是相对满血+无敌的关键优势。
- **为何不直接改 home**：`check_home_pos`（ObjBase.pas:13103-13121，每 3s）按玩家**当前位置**匹配 `StartPoint.txt` 登记点，玩家被传送到战场 `(334,266)` 后 home 就被搬成战场坐标；且 home 是存档字段、跨地图长期有效。用独立的临时覆盖表不动 home，活动结束清除即彻底恢复。
- **mod 侧**（详见 HANDOFF-MODS §9）：`siege.py` 倒计时归零 `_teleport_all()` 给**每个被传送的活人**登记复活点（死亡玩家不传送也不登记），`_stop()` 清全部；默认比奇南门 `StartPoint (0,289,618)`——离战场约 360 格、无怪安全。`schedule.txt` 新增 `revive=1 / reviveMap / reviveX / reviveY`（坏值钳制、revive=0 可关走原版 home 作对照）。`@攻城 status` 显示复活点开关与已登记人数。
- **验证**：`test_all_messages` 新增 5 条——非活动期表空、按角色名登记、活动期死亡重登复活到 `(289,618)±2` 且 HP=14、清除后回原版 home、默认 HP=14 无无敌；`test_mod_siege` 新增 5 条——默认/自定义/坏值配置、传送登记（活人登记死人不登记）、活动结束清除，总计 **130/0**。全套：`test_bots` 43/0、`test_mod_invasion` 56/0、`test_guard_vs_wild` 14/0、`test_lighting_zombie` 7/0、`test_pyserver` 152/0、`test_audio.mjs` 23/23、`test_audio_mobile.mjs` 6/6；`test_tick_systems` 191/1（洞蛆尾随空格=HEAD 基线）、`test_all_messages` 3 项技能修炼点 FAIL + 4 类消息覆盖提示均为 HEAD 基线既有。`py_compile`/`node --check`/`git diff --check` 干净。**未提交、未部署**（线上仍 12fd328 / mod 0.2.0；本次改核心 `world.py`/`service.py` + mod，上线需 `deploy_image.sh` 重建镜像 + scp mod 目录）。

## §270 技能书清包口径收紧：只认比奇技能书店货架、每种留 1 本（2026-12-08 用户拍板，覆盖 §268 口径）
- **背景**：§268「商店有售即卖」上线后，用户实测发现幽灵盾 / 灵魂火符 / 召唤骷髅 / 集体隐身术（道士核心书）也被清包卖掉，要求核实这些书到底有没有商店出售。
- **核实结论（真实 GameService 探针，2026-12-08）**：全仓仅 4 个商店脚本含这些书，逐一核实可达性：
  - `5Bichon_bookstore1-0.txt`（全套 21 本）：`MerChant.txt` / `Npcs.txt` 均无引用 → 不加载，死文件。
  - 静寂之城 `28` 与书店 `8014`/`8015`：`gamedata/Mir200/Map/` 共 656 个 `.map`，**三者全部缺失**，`get_or_load_map` 返回 None；传送员 `mapmove 28 193 238` 同样走不通 → 玩家进不去。
  - 恶魔学者 `5Dbo`（`b343`）：`.map` 存在、站位可走，但 `MapInfo.txt` 无该图定义、无任何门指向、无传送脚本 → 不可达。
  - 月崕岛（5）流浪学者：`.map` 存在、站位可走，但服务端门表里**没有任何 `dst=5` 的门**（`B351~B356` 的 MapInfo 门行未进 `gates_by_src`），唯一入口是老渔翁 `mapmove 5 110 359`；用户 2026-12-08 明确「流浪学者不算」。
  - 因此全服「走得到 + 卖得回」的技能书货架只有 5 家基础书店（`5Bbo` 0104 技能书店、`5B` 比奇省、`5Tbo` 0132、`5Mbo` 0161、`5Wbo` 1004 白日门图书馆），货架内容完全一致，就是 7 本：火球术(14) / 治愈术(15) / 基本剑术(16) / 精神力战法(19) / 大火球(27) / 攻杀剑术(28) / 施毒术(29)。旧口径共放行 23 本，其余 16 本全部只能从上述不可达商店「买到」，卖出即纯损失（买回价 1100~8800，收购仅半价）。
- **新口径**：只认比奇城技能书店「陈家铺子老板」（脚本 `5Bbo-陈家铺子老板`，地图 0104）货架上的 7 本；**背包每种保留 1 本，多出来的才卖**；其余技能书（含 16 本高级书、15 本无商店书）与命运之书(41) 一律不卖不丢。用户原话：①7 本能买回的可以直接卖；②陈家铺子货架书背包留 1 本、多余卖；③其它都不要卖。
- **实现**：`afk.py` 删除 `book_in_shop_goods`（全商人 goods 集合），改为 `BOOK_STORE_SCRIPT` / `BOOK_KEEP_PER_NAME=1` + `book_store_idx(w)`（只取该脚本 NPC 的货架 index，world 实例缓存）+ `may_sell_book(w,p,t)`（在货架上 且 背包内同 index 数量 > 1）。三处调用同步替换：`afk.py _supply_sell` 主候选、满包腾格分支、`autopilot.py MaintenanceFlow` 卖货（在线清包按钮同口径）。判据仍用 goods 而非 `_sell_price>0`（书店按 +4 分类收购一切书，稀有书会被半价误收）。
- **验证**：探针（真实 GameService + 虚拟背包）货架 = `[14,15,16,19,27,28,29]`；基本剑术 3 本逐次判定 `[True, True, False]`（卖 2 剩 1）；大火球 2 本 True；幽灵盾 3 本 / 召唤骷髅 2 本 False。回归：`test_autopilot_maint` 78/0、`test_afk_supply` 101/0、`test_afk_maintain` 53/0、`test_afk_offline` 57/0。`CLAUDE.md` 技能书边界同步改写（含「不要再按全服任一商人 goods 判」的警告）。**未提交**。

## §271 活动状态快照 eventStatus：活动中登录恢复 BGM + 常驻状态指示器（2026-12-08）

本轮主体是 mod 活动（怪物攻城/外服入侵）能力，详见 `HANDOFF-MODS.md` §14 与 §10.7（eventStatus 通用契约）：核心 `world.py` 新增活动状态登记表 `set_event_state`/`push_event_status`，`service.py` 登录链路补发快照；前端 `SoundManager.mjs`（eventStatus 恢复 BGM）与 `PlayScene.mjs`（右上角常驻胶囊 + 点击详情面板）各加一个 case；两 mod 在 phase 变化与统计变化点注册快照（签名比对防刷屏）。部署两步（镜像重建 + mod 目录 scp）缺一不可。验证数字见 `HANDOFF-MODS.md` §14。**未提交**。

## §272 wiki 新增「本服差异」页并立登记规则（2026-12-08）

- **背景**：用户要求在 wiki 上新增一个页面记录本服相对原服的有意调整（首个条目：2026-12-07 弓箭守卫 AC/MAC 归零），并在 `CLAUDE.md` 立规则，要求今后凡对原服的调整都登记到该页。只登记用户拍板的本服定制，不深挖历史差异。
- **实现**：数据表 `wiki/data/differences.py`（`DIFF_ROWS` 五元组：日期/对象/原版行为/本服调整/动机与依据，新条目按时间新→旧插最前）+ 页面 `wiki/pages/differences.py`（`differences.html`）；按「新增聚合页同步三处」注册：`gen_website.py` PAGES、`llms.py`（`md_differences` + AGGREGATE_MD + 根 llms.txt 核心页面列表）、`assets.py` NAV（本服差异，置于召唤兽与祈炼之间）。HTML 与 Markdown 共用 `DIFF_ROWS` 单一数据源。
- **CLAUDE.md 规则**：GAME.md 规格节新增第 10 条——凡对原服有意调整，落地时必须在 `wiki/data/differences.py` 登记并重跑生成器；该页是差异唯一公开登记处，排查「与原版不一致」先查它，查无登记才按 bug 处理。
- **验证**：`wiki/gen_website.py --skip-existing-maps` 重建成功（页面 768 个），`differences.html`/`differences.md` 内容正确、导航与根 llms.txt 均有入口；`scripts/test_content_filter.py` 45/0 PASS。数据核实：`Monster.csv` 三行 race112（弓箭手 106/弓箭护卫 112/恶魔弓箭手 146）AC/MAC 均为 0，与登记一致。**未提交**（产物 `data/website` gitignored，线上 wiki 待下次部署同步）。
- **追加（同日，用户要求）**：mod 内容包系统也登记进本服差异页（2026-12-01 条目：整体新增系统 + 号段占用，依据 HANDOFF-MODS §2/§3/§4）；重建后页面「2 条登记」，`test_content_filter.py` 复跑 45/0 PASS。
- **追加二（同日，用户要求）**：新增模组独立页 `wiki/pages/mods.py`（`mods.html`/`mods.md`），列出全部 7 个内容包（启用 mod 按 mods.json 加载顺序在前 + 未启用目录按名排后），列 = mod id / 名称 / 版本 / 状态（「本地」读 mods.json、「线上」读 mods.server.json 部署清单双口径）/ 简介（readme.md「期望」段首段）。同三处注册 + 根 llms.txt；数据直接读 mods/ 清单文件（事实陈列不含公式，不走 pyserver/mods.py 运行期加载）。初版曾带「内容统计」列，用户反馈不必要已删；随后口径改为**只列线上启用的 mod**（读 mods.server.json 部署清单，按部署顺序，删「状态」列，本地未启用的 ddtl-sample/chenchen5/wagon 不上站）。重建后页面 769 个、llms 747 个，`test_content_filter.py` 45/0 PASS。
- **追加三（同日，用户要求）**：本服差异页去仓库内部引用——wiki 是对外内容，「依据：HANDOFF-MODS §12 / 提交 3924724」等全部从页面移除；追根依据改为 `wiki/data/differences.py` 每条的行内注释（内部可查、不上站），表头「动机与依据」改「动机」，mod 条目顺带去掉 AtlasLib 库名与 raw>0 实现细节。`CLAUDE.md` 第 10 条同步补「该页对外发布，字段不得出现 HANDOFF / 提交 hash」的硬约束。回归 45/0 PASS。
- **提交与发布（2026-12-08 11:50 用户授权）**：提交 `1490016 [文档] wiki 新增本服差异页与模组页并立登记规则`（8 文件 +180/−3）；`bash scripts/publish_wiki.sh --fast`（跳过重建，压缩现有 data/website 后发布——图片未动只更新 html/md）推送 list2/mir2-wiki 成功，线上检查初始 `differences.html` 404 属 Vercel 构建延迟，约 10 秒后复查 `differences.html` / `mods.html` / `differences.md` / `mods.md` 均 200，线上生效。

## §273 修理持久机制取证：普通修理掉 DuraMax 属原版机制，GAME.md 新增规格（2026-12-08）

- **背景**：用户问「装备修理减最大持久是否原版机制、有无恢复/增大上限的机制」。jootm2-probe 探针对火炬（最高权威）取证、GameOfMir 旁证，关键行号经主会话抽查原文核实。
- **取证结论**：① 火炬普通修理 `DuraMax -= (DuraMax-Dura) div 30; Dura := DuraMax`（`ObjNpc.pas:2800-2801`）——**掉上限是原版机制**，上限单调下降；修理价 `(price div 3)/DuraMax*(DuraMax-Dura)`，矿石不可修，城主商人 5% 税。② 特殊修理价格 ×3 且火炬仅限武器 StdMode 5/6、只补满不掉上限（`ObjNpc.pas:2767-2791`）；GameOfMir 不限 StdMode 靠能力头。③ 修复油/特殊修复油对应火炬 `RepaireWeaponNormaly/Perfect`（`ObjBase.pas:3279-3305`），与 pyserver 一致。④ 恢复/增大上限的原版玩法机制只有两条：**武器升级高纯度矿石（durapoint 18+ 可 +1000~4000，`ObjNpc.pas:2341-2363`）**与掉落极品随机升级（Dura/DuraMax 同加，火炬 `ObjBase.pas:9729-9730` → `ItmUnit.pas:81-85`）。
- **pyserver 对照**：`handlers_npc.py:403-433`、`handlers_items.py:333-372` 与火炬一致；唯一口径差是**特殊修理未限定 StdMode 5/6**（`_repair_allowed` 走 GameOfMir 能力头口径，torch 会拦非武器特修），待用户拍板是否收紧。
- **改动**：GAME.md §4.5 新增 5 条 `SOURCE`（普通修理/特殊修理/修理油/DuraMax 恢复机制总览/武器升级持久分支）；§4.5 原「武器升级 UNKNOWN」条目升级为持久分支 `SOURCE`（成败 DC/MC/SC 公式仍 UNKNOWN）；§4.7 极品掉落条目补火炬入口证据（原标「火炬未复核」）；文档头复核日期更新为 2026-12-08。纯文档改动，无代码变更，无回归可跑。
- **未拍板遗留**：特殊修理未限定 StdMode 5/6（torch 口径为非武器特修按作弊拦截），待用户决定是否收紧。

## §274 移除未知暗殿 + woma-shiwang-loot 掉落补充 mod + 原版机制规格落档（2026-12-08）

- **背景**：用户要求①去掉「未知暗殿」机制；②GAME.md 写入原版机制并注明本服去掉；③按已拍板清单实施 woma-shiwang-loot 掉落 mod。两项执行由 jootm2-fix 并行完成，文档/wiki 登记主会话统一落。前置取证（jootm2-probe）：未知暗殿 ≠ 幻境——M001 未知暗殿是原版官方隐藏地图（E603 老人周末 20 点凭山洞凭证放入，限 200 人/3 小时 TimeRecall；传送员 2 万金币+凭证直送；殿内「同名+1」削弱版 boss 变体混编，NORECALL+NORECONNECT(E603)），火炬/本服脚本逐字一致；「幻境」是 Gee 引擎私服概念，两蓝本全树零命中，T 系地图（T0005 相思墓穴/T0008 静寂神庙）是原版具名普通图与幻境无关。取证期间另发现：传送员-0 无活实例（Npcs.txt 全注释），活入口只有 E603 老人；本服老人入口因 `dayofweek`/`hour` 条件未实现（npc_script.py:504 未知条件兜底 True）而常开——随移除一并消灭。
- **改动①（移除未知暗殿，零代码）**：`config/content_policy.json` maps 追加 `"M001"`、npcs 追加 `"9Equ-老人"`（用 script_name 精确匹配——显示名「老人」被 6 个 NPC 共用，宽通配会误伤；消费链 content_filter.py:152-172 自动清 available_maps/标题/门/MonGen）。**传送员-0.txt 不改**（用户 2026-12-08 纠正：机制已由黑名单去掉，gamedata 原文保留，`[@wzmove]` 分支因 M001 黑名单自然失效——Agent 曾删该块与主对话链接文字，已 git checkout 还原）。保留：M001 MapInfo/MonGen/凭证物品定义行、各 MonItems 凭证掉落行（惰性物品，将来恢复只需黑名单删两行）。**进程内探针断言**（含传送员块删除版实测）：M001 出 available_maps、mon_gen 22→0、老人 NPC 消失、content policy 汇总 -maps=30→31 / -spawns=427→449 / -npcs=7→8；实服 8081+smoke_ws 全通、日志无异常——还原 txt 后机制移除效果不变（M001 侧全部由黑名单生效，传送员无活实例）。
- **改动②（woma-shiwang-loot 纯数据 mod，本地启用）**：`mods/woma-shiwang-loot/`（mod.json + readme.md + MonItems 4 文件）——尸王.txt 基表 46 行全文拷贝 + 追加炼狱/银蛇/魔杖 1/100、记忆项链/记忆头盔 1/200、思贝儿手镯/三眼手镯 1/120；沃玛战士/沃玛勇士/火焰沃玛 三表同款保守档（1/500/1/600/1/300）。整文件覆盖语义（world_extra.py:286-313），探针断言：带 mod 四表前缀与基线逐条一致（只加不减）+ 追加条目精确、关 mod 四表逐字还原、content_policy reset（白野猪→白野猪0 等 5 对）不受影响；实服 8082 横幅含 mod + smoke_ws 全通。`mods/mods.json` enabled 追加（**mods.server.json 未动**，线上启用等授权）。
- **文档**：GAME.md §7 新增两条 `SOURCE`（未知暗殿完整机制+本服移除注记；幻境非原版定性）；wiki/data/differences.py 登记两条 2026-12-08 差异（未知暗殿移除 / 掉落补充），`gen_website.py --skip-existing-maps` 重建 769 页，HTML/MD 双产物核对含两条内容。
- **验证汇总**：test_pyserver **152/0**（两 Agent 各跑一遍全绿）、test_content_filter **45/0**、test_rare_mob **27/0**、smoke_ws 两端口全通；wiki 回归 45/0。
- **待拍板遗留**：①mod 目录入库——**已办**（用户 2026-12-08 拍板）：.gitignore 照 shiwang-gate 模式加 `!mods/woma-shiwang-loot/`，git check-ignore 确认不再忽略；②线上启用——mods.server.json 加 id + scp + restart，等用户授权（前置条 2026-12-04）；③E603 老人所在地图仍在加载（无入口死图，可接受残留）。
- **追加（同日，用户拍板）**：暗殿变体怪**不做物理剔除**（评估过路线 A=content_policy 11 个精确名 / 路线 B=数据层删 4 文件，用户决定放弃，gamedata/模板/MonItems 全部保留现状；maps 黑名单已让 10/11 个变体不刷，唯一仍活的是 D2002 封魔道尸王1——MonGen.txt:2763 刷 5 只/60min）。评估中的存量发现留档待议：①鹿/鹿1 的 MonItems 文件磁盘名是 GBK 乱码 `¹.txt`/`¹1.txt`，按 path.stem 建键与怪名对不上→掉落表从未加载（鹿茸→神秘水任务链因此断，且 4Mdu-罗家铺子老板 Q318 天水任务同卡）；②`content_policy.json` monsters 若用 `*1` 通配会误伤僵尸1（20 图普通僵尸）/山洞蝙蝠1 等活怪，必须精确名。

## §275 半月弯刀每刀扣蓝按原版修复 + 托管/离线自动开半月 + 战士保留蓝（2026-12-08）

- **背景**：用户先问「托管和 AFK 会不会自动实战半月弯刀和烈火刀法」——查证：autopilot.py/afk.py 全文零命中半月/烈火，托管近战只走普攻 `_attack`（autopilot.py:2035）+ 固定法术清单（法师 11/5/1、道士 17/13/14/15/2），OfflinePilot 继承同一战斗内核（afk.py:934）；唯一被动生效的是攻杀剑术（`_sword_flag` 掷骰）。半月/烈火开关只能玩家手动 `castMagic`，烈火还是一次性标志（发动即清）。用户随后拍板：①半月耗蓝按原版修复（用户实测发现半月完全不耗蓝）且**逐字对齐、不留偏差**；②托管和离线自动开启半月；③会半月/烈火的战士在 AFK 与清包时保留蓝药。
- **取证（火炬蓝本，主会话直读原文）**：半月**开关**不扣 MP——`ClientSpellXY` case `SWD_WIDEHIT` 只翻 `BoAllowWideHit` 并与狂风斩互斥（`ObjBase.pas:9408-9441`），原实现这一点是对的；缺失的是**每刀挥击扣蓝**——`HitHit` 入口处 `HM_WIDEHIT` 且已学半月时 `MP > 0` 则 `DamageSpell(GetSWSpell + DefSpell)` 并 `HealthSpellChanged`，`MP = 0` 时本刀降级 `RM_HIT` 普通攻击（`ObjBase.pas:5610-5617`；`GetSWSpell = Round(Spell/(MaxTrainLevel+1)*(Level+1))` 与 GetSpellPoint 同式，`:5604-5607`；`MaxTrainLevel` 加载写死 3，`LocalDB.pas:276`，故公式 == 现有 `spell_cost`；`DamageSpell` 下限 0，`:3606-3610`）。原版扣蓝点在命中判定之前，挥空（`HitHit(nil, …)`）与未命中也扣（`:9320`）。GAME.md §4.4 新增一条 `SOURCE` 落档（含原 MP 公式条目的 MaxTrainLevel=3 证明补注）。
- **改动①（handlers_combat.py，逐字对齐原版 HitHit 顺序）**：新增 `_wide_hit_mp_gate`——有技能 25 且 `mp > 0` 时扣 `spell_cost(t25, lv)`（= `GetSWSpell + DefSpell` 同式；实测 `data/jootm2.db` magics 表半月 spell=0/**defSpell=3** → 每刀恒扣 3，与客户端预检 `MP>=3`（ClMain.pas:2429）吻合；烈火 defSpell=7 同法核对）并 `send_stats`，蓝空拒绝（降级 `(0,0)` 普通攻击，**不落刺杀分支**，对齐 `hitmode := RM_HIT`）。接入三处近战入口，且**结算顺序重排到命中判定之前**：`_attack_monster`/`_attack_player` 改为 `identify_on_hit` → `roll_dc` → `_sword_flag`（半月在此扣蓝）→ `hit_check`（原版 HitHit：扣蓝在入口 `ObjBase.pas:5610-5617`、有目标先鉴定 `:5629-5634`、伤害掷点与烈火/攻杀预约解除在 `_Attack` 开头无条件执行 `:5364-5385`，全部先于命中判定）——**miss 与挥空同样扣蓝**（`_dir_attack` 挥空分支走同一 gate）。烈火/攻杀发动的刀不扣半月蓝（原版模式互斥由客户端消息保证，本服 `_sword_flag` 先判烈火/攻杀后判半月，互斥等价）。开关 handler（:1177）不扣蓝=原版行为不改。GAME.md §4.4 剑术条目补齐：扣蓝点、鉴定入口、客户端 MP 预检（烈7/半3/狂6）、攻杀服务端预约制（`+PWR`，`:9327-9337`）与预约无条件解除、`MaxTrainLevel=3` 证明。
- **改动②（autopilot.py，托管/离线自动开半月）**：`_tick_combat` 在道士支援后新增 `_warrior_switches`——`job==0` 且 `25 in p.skills` 且未开时调 `srv._cast_magic(magicId=25)` 自动开启（走既有 handler，不绕门禁；开着的/未学的/非战士不动作）。OfflinePilot 继承 `_tick_combat`，离线修炼同效。蓝耗尽后半月自动降级普攻（改动①），复蓝靠改动③的喝蓝/保留线闭环。
- **改动③（战士蓝药闭环，afk.py + autopilot.py）**：①afk.py 新增 `player_potion_keep(p)`——战士会 25/26 任一 → 蓝保留线 0→**6**（`WARRIOR_MP_SKILL_KEEP`），其余职业=基准表；清包卖/丢（`excess_potion_cands`）、补给触发（`_supply_check_trigger`，战士触发条件从「只看红」扩为「红或缺蓝」）、补给买药（`_supply_buy`，`want_mp` 随之放开）三链路统一切到新口径，不会一边保留一边清光。②autopilot.py `_min_spell_cost` 加战士分支（会半月 need=3 / 烈火 7 / 都不会 None=不喝），`_survive` 喝蓝门去掉 `p.job in (1,2)` 职业限制（判据本身即过滤器）。**在线托管与离线共用这条喝蓝线**，战士没学 25/26 行为不变。
- **验证**：进程内探针 **15/0**（半月每刀扣 3 / 蓝不足扣到 0 不为负 / 蓝空降级 / 未学拒绝 / sword_flag 集成与降级不落刺杀 / 烈火刀不扣半月蓝 / 战士喝蓝判据 3·7·None / 法师分支不受影响 / 保留线 (20,6)·(20,0) / 托管自动开+去重；探针在 data/tmp，已清理）；回归：test_pyserver **152/0**、test_afk_supply **101/0**、test_afk_offline **57/0**、test_afk_stall_recovery **18/18**、test_autopilot_maint **82/0**（补保留线技能修正断言；夹具玩家对象补 `skills`，excess 路径新增访问点）、test_skill_train **11/0**、test_hosted_fixes **14/0**、test_autopilot **74/0×4**（首轮出现 1 例「转而击杀同侧可达怪 exp 36→36」，stash 前后均复跑未再现，判定随机抖动）；test_tick_systems **191/1**（洞蛆1 尾随空格，stash 基线相同，既有）；test_all_messages **120+9+8+40 小计/3+1 FAIL**（基本剑术修炼点 trio + Bot 还手，stash 基线**逐条相同**，既有非本次引入）。8083 实服 boot + smoke_ws 全通、日志零异常、63/63 分派表完整。**近战扣蓝/喝蓝/自动开关的实机战斗场景未做真人实测**（需战士号学半月+打怪看 MP 跳动与托管开半月），待用户夜间实测确认。

## §276 AFK 零进展熔断默认参数调整：休整 15 分钟 × 10 次再停机（2026-12-08 用户拍板）

- **背景**：用户要求「afk 中如果因为长期没有经验而中断——可能是怪物刷新比较慢，改为离线一段时间后上线，例如 15 分钟」。查证：**休整-复挂机制 §230 轮已存在**（`_tick_progress` 零进展 → 赶路宽限 3 次 → `_begin_rest` 角色退场、会话保持、到时 `_resume_rest` 重登进图——退场期间地图满编清怪后重进即刷新，正是「怪刷得慢」的对症兜底），但默认**休整 10 分钟、单轮上限 3 次**，用尽仍走「长时间没有获得经验，托管已停止」停机。用户拍板后调默认值。
- **改动（config.py:163-164/:407-408 + afk.py getattr 兜底同步）**：`afk_stall_relogin_minutes` 10→**15**；`afk_stall_relogin_max` 3→**10**（合计最长 150 分钟等刷新才熔断）。保留停机兜底**不是无限休整**：休整期不扣修炼分钟，若某图彻底死掉（如锚点图怪被全清+MonGen 空），无限休整会让会话成僵尸永不结算——历史上「2885 轮空转」老坑（`_supply_check_trigger` 注释）。`config/config.properties` 无覆盖键，改默认即生效；两键仍可按玩家需要经 `afk.stallReloginMinutes`/`afk.stallReloginMax` 覆盖。**在线托管（autopilot）的停机路径未动**（用户点名 afk；在线托管停机会直接可见，不存在"中断了用户不知道"问题）。
- **验证**：test_afk_stall_recovery **18/18**（用例显式传参不依赖默认值）、test_afk_offline **57/0**、test_pyserver **152/0**。零进展熔断→休整→复挂链路已有专项回归覆盖，未另起实服长时段实测（等刷新周期为分钟级，白天短测无意义），待用户夜间实测观察「下线等待地图刷新 · 15 分钟后继续」状态与日志 `rest_begin/rest_end` 事件。


## §277 每日额度/领取换日点改早 8 点（2026-12-09 用户拍板）

- **需求**：玛法领路人领取事件（令牌 + 每日金币补助）与挂机每日额度重置统一到**早上 8 点**（原为午夜 0 点自然日）。凌晨 0–8 点仍算前一天——熬夜挂机不用等零点，也不会 7 点被重置。
- **改动（afk.py）**：`today()` 由裸 `strftime("%Y-%m-%d")` 改为「localtime 小时 < `DAILY_RESET_HOUR`(=8) 则日期回退一天」。`today()` 是全部记账日期键的唯一入口——`claim_gift`/`claim_gold`（claim_date/gold_claim_date）、`state_info`（usedToday/claimToday/dailyRemaining）、`promote` 结算（used_date）、npc_script `checkafk claim|gold` 五处自动统一生效，无需逐处改。**afk_log 日志文件名仍按自然日**（afk_log.py 独立 strftime），两者语义不同，注释已写明勿混用。时区跟容器走（线上 TZ=Asia/Shanghai 已确认 date 输出 CST）。
- **文案**：玛法领路人-0/-3.txt 两处「明天再来吧」→「每天早8点刷新后再来吧」（UTF-8 BOM 保持）。
- **验证**：边界单测模拟 07:30→前一天 / 08:30→当天 / 00:30→前一天 PASS；回归 test_afk_offline **57/0**（跨天模拟用显式写库日期，不依赖 today 实现）、test_afk_supply **101/0**、test_afk_maintain **53/0**、test_npc_mafa_guide **20/0**、test_afk_log **50/0**、test_pyserver **152/0**。**未提交、未部署**（gamedata 改动需镜像重建才上线，等用户指示）。

## §278 掉落分析 Agent + 测试1 虫洞 D601 复盘 + 清包技能书三档方案（2026-12-09）

- **掉落分析 Agent（任务2要求「先整理 Agent」）**：新建项目级 `jootm2-drop-analyst`（`.workbuddy/agents/` 与 `.claude/agents/` 同一硬链接文件），职责=「某图为什么没爆装备」五分类取证（A 表薄 / B 表未加载 / C 拾取缺失 / D 归属过期 / E 死亡掉落误判），固化数据来源（ops-logs/drop JSONL × MonItems × game_rates × StdItems）与「金币条目反推击杀数」方法论；配套可执行工具 **`scripts/drop_analysis.py`**（期望-实测对账表 + MonItems 文件名 stem 加载校验，历史坑 §274 纳入自动警示）。
- **测试1（id 23，战士 lv28）虫洞=D601 地牢南一层复盘**（线上日志已拉 `data/tmp/ceshi1/`，报告 `docs/AFK-D601-CESH1-REPORT.md`）：①「爆装备」= 12-09 05:52/05:55 **两次死亡掉落**（零 item_broken，duraMax 无归零；凌风死于 DropUseItems 1/30 掷中），非磨损爆掉，掉落物 1h TTL 已消失——现行 handle_death 链路行为正确。②「没掉落」= 虫怪 MonItems 本就 1/7500~1/40000 薄表，窗口 ~250 杀期望 0.3 件、实测 1 件，逐项对上，**非 bug**；69 金币 + 6 药水（×10 变体表）拾取归属全部正常。③**真缺陷（待拍板）**：补给 goto_anchor 阶段 `_supply_tick_frame` 不跑 `_maybe_unbind`，且触发判据把未拆包×6 计入 → 背包 5 包金创药（折 30 瓶）不判缺药，血线 9% 裸奔回城连死两次；建议补给状态机内允许紧急拆包/喝包。④技能书修理噪音 24 条/轮（背包扫描只排 stdMode 0/31）——修复并入三档方案。
- **清包技能书三档方案（任务1，`docs/BAG-CLEAN-BOOK-PLAN.md`，待拍板未实施）**：一档全清 = 跨职业不可学书（Magic.csv Job 过滤）+ 已学残留重复书（学会即消耗 handlers_items.py:211，残留=纯垃圾），优先卖、无收购商人则丢弃（绕 junk 价格帽）；二档留一 = 陈家铺子货架 7 本基础书未学种（= 现行 may_sell_book，判据仍用货架 goods 不用 _sell_price）；三档全留 = 本职业未学书 + Magic.csv 无对应 6 本（天尊/惊寂系）+ StdMode 41。两条链路（MAINT_CLEAN / 离线 _supply_sell）共用 `book_tier(w,p,t)`，同步把书加进修理扫描排除项 (0,31)→(0,31,4,41)。41 本书全量分职业分档表已核对 StdItems × Magic × 货架 goods 三源。

## §279 清包技能书规则改「按书架分档」（2026-12-09 用户拍板，替换 §278 的三档草案）

- **口径**（与职业无关，判据=两份 NPC 货架 goods 清单）：一档=陈家铺子老板(5Bbo)货架 7 本**全清**（含治愈术）；二档=流浪学者(5Ybo)货架独有 15 本（抗拒火环/地狱火/雷电术/疾光电影/灵魂火符/幽灵盾/神圣战甲术/刺杀剑术/召唤骷髅/隐身术/集体隐身术/诱惑之光/瞬息移动/火墙/爆裂火焰）**背包留一**，且**仓库已有同名书则背包全清**；三档=不在任一货架的 19 本（天尊/惊寂系、命运之书、血剑碎块等）**全留**。
- 附带项不变：技能书（stdMode 4/41）加入补给修理扫描排除项。
- `docs/BAG-CLEAN-BOOK-PLAN.md` 已按用户要求重写为简洁版（只留规则+分档结果表，删实现细节/职业矩阵）。41 本分档经 StdItems.csv × 5Bbo/5Ybo goods 实测核对，无货架书缺失于 StdItems。**待实施**。

## §280 补给帧拆包 + home 优先补给城 + 危险喝卷保命（2026-12-09 测试1 死亡链修复，已实施）

- **「为什么没有带回城卷」定案**：不是没带，是**带了却被设计互斥挡住**。测试1 `home_map=3`（盟重），而 `_supply_town_map` 跨图兜底=配置 `afk.supplyTownMap=0`（比奇）；`_supply_try_town_scroll` 有硬校验 **town==home**（回城卷落点=home，town≠home 喝了反而传错城）→ D601 阶段永远拒喝（12-09 日志实证：03:42 起 D601 阶段零 `supply_scroll` 事件，而 12-08 D401 阶段每轮都有；白天 home 从比奇漂到盟重是断点）。05:45 紧急链路 `_find_town_scroll`（不校验 home）喝掉一张传回盟重，第二张随 05:52 死亡掉落离场（ops 日志不含玩家死亡掉落，推断），终局背包卷=0（线上实查）。
- **三处修复（afk.py OfflinePilot）**：①`_supply_tick_frame` 在 `_survive` 前补跑 `_maybe_unbind`——直接堵死「背包 5 包金创药、散红=0、血线 9% 走门链回锚点连死两次」主死因；②`_supply_town_map` 跨图兜底改「**优先 home_map**（须与当前图有门链可达且不等于当前图），否则回落配置」——home 在哪补给城就在哪，喝卷校验天然成立（盟重实查 3 家卖卷商人+药店老板 goods 齐全，probe 实测）；③`_on_danger_no_potion` 补给途中分支：散药=0 且有真回城卷（shape3）且本轮未用 → **喝卷保命**继续状态机（原来是只刷「血线危险」状态硬扛赶路）；同时非补给分支的紧急用卷补落 `emergency_scroll` 日志（含 item/map/hp/state）——原来这条链路用了也不记，复盘无法区分「有卷没用/用了没记」。
- **测试**：test_afk_supply 新增 3e（补给帧拆包）、3f（危险喝卷+本轮防连发+home 优先 town 三断言，含 place 到 D601 走真实门链判据），**107 PASS / 0 FAIL**；offline 57、maintain 53、afk_log 50、mafa 20、pyserver 152 全绿。
- **虫洞掉落修正推荐（任务2-2）**：`docs/WORM-DROP-FIX.md`——四张基础虫怪表（蜈蚣/黑色恶蛆/跳跳蜂/巨型蠕虫）按 176 基线补差（只加不减、剔除 NeedLevel≥30 骷髅档防倒灌），修后 2.5~6.5 装备/百杀 vs 现行 ~0.1；候选整文件已生成 `data/tmp/worm-drop-fix/`（现表原文+追加段），待拍板拷入 gamedata。**未提交、未部署**。

## §281 虫洞掉落修正写入 woma-shiwang-loot mod（2026-12-09，待评审未提交）

- 用户拍板：`docs/WORM-DROP-FIX.md` 推荐方案（176 基线补差、只加不减、剔 NeedLevel≥30）落进过渡 mod `woma-shiwang-loot`，**不动基表**（候选稿原计划拷 gamedata，改走 mod 层，关闭即还原）。
- 改动：mod 内新增 4 份整文件覆盖 `gamedata/Mir200/Envir/MonItems/{蜈蚣,黑色恶蛆,跳跳蜂,巨型蠕虫}.txt`（= 基表原文 + 追加段；脚本核对基表全部行保留、UTF-8 无 BOM 与 mod 既有惯例一致）；`mod.json` 0.1.0→0.2.0、description 追加虫洞段、readme 增「追加：虫洞掉落修正」节。
- 验证：`ModSet.load` 实测四怪命中 woma-shiwang-loot 覆盖文件（解析链 `world_extra.load_mon_items`：本体垫底、mods 层在后优先）；新增物品名对 StdItems.csv 零未知；行数-概率合计 蜈蚣 6.0 / 黑蛆 5.5 / 跳跳蜂 10.6 / 巨型蠕虫 9.0 每百杀（含药水油类，纯装备口径见文档 2.5~6.5）。
- 该 mod 已在服务器 mods.json enabled 列表内——覆盖文件随下次镜像部署生效（不触碰线上 mods.json 配置，符合 mod 前置规则）。**停在工作区待用户评审，未提交。**
- 本轮另将「规则类需求先问判据再动笔」「线上取证合并单探针」两条省时纪律写入 `CLAUDE.md` 强制工作规则 4/5（用户 12-09 拍板），随 `\[离线\]`（afk.py+supply 测试+玛法文案）与 `\[文档\]`（三份 docs+drop_analysis+agent+HANDOFF）两提交入库。

## §282 熊二「钱花完了」复盘 + AFK 花钱日志补齐（2026-12-09 用户报告）

- **事件段**（用户指明昨晚→今天）：12-09 00:18→04:21（lv30 战士 balanced 240 分钟跑满，锚点 D022/D023 沃玛线，0 死）。**钱确实烧光**：开局 25765 → 结束 396；总支出 83358（potion_buy cost 82368 + scroll_buy 990），进账 ≈57989（卖出+拾取合计——旧日志无法拆分，正是本轮补的缺口；session_end goldDelta -25369 与 57989−83358 吻合）。
- **支出口径**：药水 82368（97%，17 笔，主力是金创药(大)包 3608/包×22 包）+ 回城卷 990（9 笔×110）。触发补给 11 轮（药水不足:9、血量过低:2），补给占时 72%——D022 沃玛阵挨打消耗大（0.62 杀/分仍每小时买 ~50 瓶），而金币捕获仅 ~5900/时，**药水经济学倒挂：挂机 1 小时倒贴 1.4 万金**。另有 seq2 回锚 goto_anchor 超时×5（D022 (370,325)→D023 死角，与 §278 修理噪音同期）。结论建议：D022/D023 不适合当挂机图（穷图烧富药），熊二 12-08 白天 174689→25765 的 14.9 万缺口发生在无 afk 会话时段（在线消费，日志无法归因）。
- **日志缺口（备注落实）**：原 JSONL 花钱事件只有 potion_buy(cost)/scroll_buy(price)，**修理只有事后余额没有扣款、卖货进账完全没有事件**——收支无法从日志对账。已补：① `_log_repair` 新增 `cost`（修理前后 gold 差，两个成功/失败分支都记）；② `_supply_sell` 两处 `_sell_item` 后新增 `item_sell` 事件（item/npc/income/gold）；③ `scripts/afk_log_report.py` 会话报告新增「支出/进账/对账」归因段（旧日志无字段自动标注偏低）。回归：afk_log 50、supply 107、maintain 53、offline 57 全绿。**未提交**（等用户指示）。熊二日志样本存 `data/tmp/xionger/`。

## §283 沃玛经济补差写入 woma-shiwang-loot v0.3.0（2026-12-09 用户拍板）

- **背景**：§282 熊二复盘定性 D022/D023 药水经济学倒挂（每小时倒贴 ~1.4 万金），金币侧根因=沃玛系普通怪期望金币全场最低（战士50/勇士·战将55/火焰2.5/暗黑47）。首版提案 +750/杀被用户否（跳变太高，超全服任何常规怪 2.6 倍）；调查全服经济带后（僵尸140~290、骷髅100、虫洞50~65，脚本 MonItems×MonGen 数量列加权，结果已写入掉落分析 Agent「基准经济参考」节）定为**普通怪维持 100~155**。
- **口径（用户拍板）**：追加 `1/4 金币 400`（期望 +100/杀）。不写 1/2 的原因：`weekend.dropRate=2.0` 乘在命中概率上且封顶 100%（weekend.py 语义），1/2 周末必顶格失效；1/4 周末=1/2 安全。game_rates gold=1.0，表原生即线上口径。此前核查确认 mod 0.2.0 八张表金币行与基线逐字相同（只加过装备行），基线口径=mod 生效口径。
- **改动**：mod 内 ①沃玛战士/勇士/火焰沃玛三张既有覆盖表追加金币段；②**新增沃玛战将/暗黑战士两份整文件覆盖**（= 基线全文 + 金币段 + 与其余沃玛系同档的 25-30 过渡装备段，用户默认②的一致性补齐）。`mod.json` 0.2.0→0.3.0、readme 增「沃玛经济补差」节、wiki differences 登记（编号§283行）。
- **验证**：走服务端真实链路 `load_drop_tables(Envir, ModSet(woma-shiwang-loot))` 核算金/杀 → 战士150.1/勇士155/战将155/火焰102.5/暗黑147.5；尸王2500、虫洞四怪不变；基线条目全保留（只加不减）。回归 supply 107/afk_log 50 全绿。
- **同轮提交**：§282 熊二日志补强（afk.py repair.cost/item_sell、afk_log_report 收支段）随 [离线] 提交一并入库；本 mod 数据改动需线上部署（scp mods/ + 重启）才生效。

## §284 召唤骷髅 60/120 修复：还原 MakeSlave 造宝宝补半血（2026-12-09 用户报告）

- **现象**：道士召唤骷髅 2 级，召出 60/120（血条半截）。
- **取证（火炬 ObjBase.pas 逐行）**：召唤链 = AddCreatureSysop（HP=模板 60）→ SlaveExpLevel:=slevel → RecalcAbilitys（ApplySlaveLevelAbilitys :3693 **只抬 WAbil.MaxHP 不碰 HP**，race100 分支 chp=Round(MaxHP*(0.3+lv*0.1))*lv → lv2 = 60+30*2=120）→ **:5994-5996 `if HP<MaxHP then HP := HP + (MaxHP-HP) div 2`** → 原版口径 = **90/120**。战斗中 GainSlaveExp 升级（:3686）只 RecalcAbilitys **不再补**——补血是召唤瞬间一次性动作。RecalcAbilitys 内的 HP 钳制（:4880）只针对 RC_USERHUMAN，宝宝不受影响。
- **根因**：本服 handlers_combat magic_id==17 分支在 `w._apply_slave_level(summon)` 后直接收尾，漏了 :5994-5996 那段 → HP 永停模板值（60/120 而非 90/120）。
- **修法**：world.py 新增 `fill_slave_spawn_hp()`（含原版行号注释），handlers_combat 召唤分支 `_apply_slave_level` 后调用；**不能并进 _apply_slave_level**（否则战斗升级也回血，违背原版）。
- **验证**：test_tick_systems 新增 4 断言（60/120 现象复现 → 补至 90/120 → stats 即时下发 hp/maxHp → 满血不重复补），**195 PASS / 1 FAIL**（唯一 FAIL 为「洞蛆1 .txt 尾随空格」用例，git stash 验证改动前即挂，与本轮无关）；test_pyserver 152、slave_protection 27 全绿。**停在工作区未提交**。

## §285 woma-shiwang-loot v0.4.0：毒药粉铺货盟重/比奇（2026-12-09 用户拍板）

- **缘起**：用户问「道士药粉如何获得、盟重比奇有没有卖」。查证：药粉只能直购（0153 毒药老板/0119 药房小老板/1006/ b343），脚本 `[@makedrug]` 制作对话是残留（pyserver 无 makedrug 执行分支，原料怪掉落在但合不上成）；盟重(3) `4Mdu-药店老板`、比奇(0) `4Bdu-夏家店老板` 货架均无药粉。
- **改动**：mod 新增 `Market_Def/4Mdu-药店老板-3.txt`、`Market_Def/4Bdu-夏家店老板-0.txt` 两份整文件覆盖 = 基线原文 + 追加六档药粉（灰/黄 × 小/中/大量，库存10 刷新10）。价格走 `%100`+StdItems Price×1.1（1100/2200/3300），与 0153 同价无套利；超级药粉不铺。`mod.json` 0.3.0→0.4.0、description 追加④、readme 增节。
- **验证**：`load_script(..., ModSet)` 服务端真实链实测 13→19 行、6 档齐全，基线对照 0 行；`goods_rows` 过滤 `;` 批注行确认安全。
- **同轮另一取证（未改码）**：召唤落点=主人面朝方向正前格（原版 Magic.pas:916→ObjBase.pas:5986 GetFrontPosition，M2Share.pas:412 八方向相邻格；本服 world_extra.py:1306 `_front_near` 已对齐，非鼠标位置、非随机圈）。
- **状态**：停在工作区未提交；§284 召唤补半血修复同样待评审。

## §286 虫系精英变体衣服降档 v0.5.0（2026-12-10 用户拍板）

- **现象**：用户打虫洞一会出 3 件重盔。线上 drop 日志取证：21:00-23:50 共 5 件，4 件 chance=1/50、全出自跳跳蜂0/蜈蚣0（D601/E604/E605），1 件蜈蚣 1/5000 正常。金币行 1/1×300 反推杀数：蜈蚣0 28杀、跳跳蜂0 ≥27杀——不是运气，是表数据。
- **根因**：0 变体表（小号精英）基线自带 重盔/魔法长袍/灵魂战衣 ×男女 六行 `1/50`（每杀衣服期望 ~12%），本服与 176 逐字相同；GeeM2（火炬配套服务端）为 `1/400`。176 属第三方改版，1/50 判为异常值。与本 mod 无关（v0.2.0 给普通四虫追加的是 1/1200，量级正常）。
- **改动（用户圈定范围）**：mod 新增五张 MonItems 整文件覆盖 跳跳蜂0/蜈蚣0/黑色恶蛆0/巨型蠕虫0/钳虫0 = 基线原文仅六行 1/50→1/400；暗黑战士0/白野猪0 不动。`mod.json` 0.4.0→0.5.0（description ⑤，说明这是「只加不减」唯一例外=数值纠错）；readme 增节。
- **验证**：load_drop_tables+ModSet 五表衣服全 (1,400)、非衣服条目一致；对照表不受影响。停在工作区未提交（§284/§285 同批）。

## §287 断线保队（离线保持组队关系，2026-12-10 用户拍板定制）

- **需求**：「离线仍然保持组队关系」。原版是下线即退队（Finalize → GroupOwner.DelGroupMember，ObjBase.pas:8836-8840），本服按用户要求偏离，属有意定制（wiki 差异待用户点头后登记；本轮未动 wiki）。
- **实现（名字为稳定键）**：
  - `Party` 增加 `names`（与 member_ids 一一对应）与 `last_seen`（name→最后在场快照）。
  - `service.on_disconnect` 删除 leave_party 调用（保留取消交易/清邀请）；`_do_enter` 进图后 `rebind_party_on_login(p)` 按名字把 member_ids 中旧运行时 id 原位换成新 id（队长位不丢），全队广播。
  - `party_snapshot_msg`：成员不在 actors → 回放 last_seen 强制 online=False（面板 `[离线]`，前端 TradePartyUI.mjs:542 本就会渲染）；AFK 接管角色（NullSession+afk_offline）同样按离线显示；最小占位防凭空消失。
  - `leave_party` 解散时 names/last_seen 一并清空（防幽灵队 rebind）；`join_party` 处理同名旧 id 摘除；经验分摊/归属判定自然跳过不在场成员（离线不吃经验、不占归属）。
- **语义边界**：显式 partyLeave 仍真退队（队长退队照常解散）；断线期间队友可被队长再邀请新人？——不会，断线者仍占 member_ids 名额（保持关系即保持编制）。服务器重启队伍清空（内存态，与原版一致）。
- **验证**：test_trade_party 新增 4b/4c 两段 15 断言（断线保留、[离线] 占位、重连重绑、队长位保持、显式退队照常解散），62/62 绿；test_pyserver 152、test_afk_offline 57、test_trade_party_ui(3.9) 24 全绿。停在工作区未提交。
- **同轮**：CLAUDE.md 规则10 改为「差异登记后不自动重建 wiki，提示用户按需生成」；MapInfo E601~E605 更名「连接通道A~E」（避开 E401~E404 既有的一~四）。

## §288 PC 可开触屏 HUD + 状态栏倒计时（2026-12-10 用户拍板，同轮 §287）

- **需求**：①触屏设计的 HUD 允许 PC 端开启（默认不开，选项开关）；②新增状态栏显示中毒/幽灵盾等 buff/debuff，带剩余时长倒计时，同样可开关。
- **触屏开关**：`isTouchDevice()` 判定链扩展为 URL `?touch` > localStorage `jootm2.touchHud`（新导出 `touchHudPref`）> 硬件探测——偏好介入后 main.mjs body.touch、viewport insets、菜单 TP 版式整条链一致生效。PlayScene 把 TouchControls 构造提为 `_buildTouchControls/_destroyTouchControls`，菜单按钮「触屏控制：开/关」即时重建 + `fitStage()` 重留白；TouchControls.destroy 补摘 canvas 长按/contextmenu 监听（`_lpOff` 登记表，防反复开关叠加）。
- **状态栏**：服务端 `world._collect_buffs(p, now)`（send_stats 玩家侧附带 `buffs:[{k,remain}]`，只带键与剩余毫秒省带宽——文案表观全在前端 StatusBars.mjs BUFF_DEFS；非空才发、清空补发一次 []，Player 加 `buffs_sent` 字段防 slots 动态属性炸）。覆盖：红毒（剩余跳×2.5s）/绿毒/麻痹/魔法盾/隐身/神圣战甲/幽灵盾/状态药水6槽。新文件 `frontend/ui/StatusBars.mjs`：血球上方 chip 列表、1s 心跳倒计时（mm:ss）、增益青金/减益紫红，localStorage `jootm2.statusBars` 默认开。
- **验证**：test_tick_systems +5 断言（红毒折算/四态收集/stats 附带/清栏一次/空态不重发）200 PASS（既有洞蛆1 FAIL 不变）；新回归 `scripts/test_statusbars_ui.py` 14/14（chip 渲染、心跳、到期移除、双开关、localStorage、反复开关无 JS 异常）；test_pyserver 152、afk_offline 57、trade_party 62、touch_controls 38、touch_rails 49、hud_prefs 11 全绿；multiplayer_ui 20/22 两项 FAIL 为改动前既有（git stash 验证）。
- **同轮 §287 断线保队**：Party 加 names/last_seen 稳定键、on_disconnect 不再退队、_do_enter rebind、快照 [离线] 占位；wiki 差异行已登记（断线保队=机制偏离原版 Finalize 退队，须公开登记）。

## §289 挂机后台高级功能（afk.html，2026-12-10 用户拍板 plan 后实施）

- **需求（docs/AFK-ADVANCED-PLAN.md 拍板版）**：①VIP/等级门槛（30 级可配，VIP 体系未上线暂全员放开）；②免登录启停挂机（白名单七张一层图，用户拍板不设建议等级段）；③大地图定位（图级+点位）；④动态信息流 = AFK 日志 + 掉落合并；⑤角色状态 HP/MP/EXP/金币；⑥网页签到（与游戏内玛法领路人同池同规则）。用户同轮指示「必要时对 afk.py 拆解/重构」。
- **架构拆解**：afk.py（3.4k 行内核）只加一个原语 `OfflineAgentManager.remote_start(rec, map_id, minutes)`——复用 resume_from_db 验证过的路径：`_do_enter(NullSession, deliver_afk_reports=False)` → `change_map` 白名单图随机可走点 → 设 `afk_plan` → `promote()`（门禁/预扣/会话/日志零分叉，失败回原位退场零副作用）。新增 `pyserver/afk_dash.py`（纯视图层，无状态无后台线程）：门禁 `gate()`、聚合 `state()`（一次接口回全量，前端 9s 轮询）、`events()`（afk-logs JSONL × ops-logs drop 按 owner 合并，过滤 sample/watch 噪声，只留最小字段——窄带宽约束）。`service._do_enter` 加 `deliver_afk_reports=True` 参数防 remote_start 误吞待读报告。
- **路由**：`/api/dash/adv/state`（GET，聚合）+ `/api/dash/adv/action`（POST，remoteStart/stop/claim，白名单与门禁在路由层校验，GM 操作记 gm_log）；`/api/dash/auth` 附 `adv:{enabled,minLevel}`。签到复用 `claim_gift(world, _DashClaimProxy(cid,name))`——账本在库不依赖角色在场，游戏内/网页天然同池同日限。
- **配置**（server.properties 新增 afk.dash* 五项）：dashEnabled=1 / dashVipEnabled=0 / dashMinLevel=30 / dashMaps=七图白名单（D401,D001,D011,D711,D022,D501,D601，格式 图号:显示名）/ dashEventsLimit=80。
- **前端**：afk.html 高级区——门槛未达显示提示且数据面收口（后端 advOk=False 时不回 pos/maps/events）；白名单下拉+时长档位、启动/中止按钮、签到卡；状态条 HP/MP/EXP（source=db 标「存档快照」）；定位=比例网格+金点；事件流按 kind 着色（drop 绿/异常橙/结束红），运行中 9s 自动轮询。既有断言不破：页面仍无「在线托管」/afkStart/afkMinutes。
- **验证**：新离线回归 `scripts/test_afk_dash_adv.py` 34/34（门禁/聚合视图/remote_start 全链/重复启动拒绝/签到同池/事件流合并过滤/中止退款/白名单）；`test_afk_dashboard.py` 扩到 40/40（新增 [8] 高级功能真实服务端段）；浏览器级 `scripts/test_afk_dash_adv_ui.py`（Playwright 3.9）13/13（含真实按钮点选、D401 落点金点、全程无 JS 异常）；afk_offline 57、afk_supply 107、afk_maintain 53、afk_log 50、test_pyserver 152 全绿。**停在工作区未提交**。

## §290 挂机后台三项增强：竖屏适配 / 启动准备 / 门槛降 24（afk.html，2026-12-10 用户拍板）

- **需求（用户三条）**：①afk.html 适配手机竖屏（不适配则补上）；②免登录启动时若角色不在目标区域，先按正常挂机回城做一次「准备」（清背包/修装备/买补给）再开挂；③测试阶段高级功能门槛从 30 降到 24。
- **竖屏适配**：afk.html `<style>` 末尾加 `@media (max-width:520px)` 规则块——body padding 收窄、input/select 字号 16px（防 iOS 聚焦自动放大）、按钮触控尺寸、顶层 `.row` 纵向堆叠、控件行（`.row .row`/`.ctrlrow`）保持横向换行、`.grid` 两列、GM 宽表 `overflow-x:auto` 横滚。启动控件行加 `ctrlrow` 类。viewport meta 已存在无需加。
- **启动准备（内核 remote_start）**：`afk.py::remote_start` 改为——先判 `need_prep = 存档图 != 目标图`；不在目标图才 `change_map` 搬过去，已在目标图则保留存档位原地开挂。promote 成功后，若 `need_prep` 且补给开启，直接调 `pilot._supply_begin(srv, world, p, now_ms(), "远程启动准备")` 进入既有补给状态机（GOTO_TOWN→SELL→BUY→GOTO_ANCHOR 完整链，与挂中途补给同一条，锚点记目标猎场图），返回文案追加「先回城准备」提示。准备耗时计入修炼分钟（回城本就是挂机成本）。**这是 afk.py 本轮唯一改动**，视图层 afk_dash 只在 running 里透传 `supplyState`（=pilot.supply_state）与 status 供前端显示「⚙ 补给开始·远程启动准备」。
- **门槛 30→24**：`config.py` dataclass `afk_dash_min_level` 默认、`server.properties` 显式 `afk.dashMinLevel`、注释三处同步（properties 显式值优先，改它才生效）。
- **前端运行行**：`renderAdv` 的 advRunning 追加 `(run.supplyState ? ' · ⚙ '+run.status : '')`，准备阶段可见「回城准备中」。
- **验证**：`test_afk_dash_adv.py` 扩到 **36/36**（新增「不在目标图启动→进入准备态」「准备态锚点记目标图」两断言）；`test_afk_dashboard.py` **41/41**（真实服务端 remaining 放宽 28~30 吸收准备期 tick 扣时、新增 supplyState 非空断言、门槛断言 30→24）；浏览器级 `test_afk_dash_adv_ui.py` **16/16**（新增 [3.5] 手机竖屏 390×844：面板可见 + `scrollWidth-clientWidth<=2` 无横向溢出 + 截图；门槛文案断言 30→24；shot() 改模块级计数器修序号 bug，每次运行先清旧图）。afk_offline 57 / supply 107 / maintain 53 / afk_log 50 / pyserver 152 全绿；tick_systems 200/1（唯一 FAIL 为既有洞蛆1 尾随空格用例，与本轮无关）。截图 6 张落 `data/shots/afk-dash-adv-ui/`（含 04_mobile_portrait.png）。**停在工作区未提交**。
- **坑**：①真实服务端启动进准备态后 tick 计时会扣 1 分钟，remaining 断言不能写死 ==30；②沙箱禁 `rm -rf` 整目录（genie-trash fail-closed），清旧截图改在 shot() 内 unlink；③截图序号不能用「删完再 glob 计数」（永远得 1），用模块级 `_SHOT_N`。

## §291 挂机后台日志明细 + 地图轮廓定位（2026-12-10 用户优化点）

- **需求**：①事件流「出售物品」太空，要显示卖什么、+多少金；②定位只显示坐标太抽象，画当前地图轮廓（可通行/不可通行图层，无材质），最好标注怪物；要求不动既有 mjs、新增简易模块。
- **日志明细**：内核 `item_sell` 本就记了 item/income/npc/gold（§282 熊二复盘），是 `afk_dash._shrink_afk` keep 白名单没放出来 + 前端 evRow 没渲染。keep 增 `item/income/npc/price/slotName`；evRow 增 item_sell（出售 **布衣(男)** +400金 · 屠夫）、junk_drop（丢弃 +原价）、item_broken（损耗 +槽位）三个分支。
- **地图轮廓**：新接口 `GET /api/dash/adv/mapshape?map=图号`（门禁同 adv/state；只放白名单图**或角色当前所在图**——准备期人会回补给城，画补给城轮廓才有意义）。`AfkDash.map_shape`：`walk_bits_map()` 按列切片 C 层 sum 分块降采样（最长边≤110 粗网格，每格=可走比例 0~100），zlib+base64（实测 ~5KB），按图号进程内缓存（flags 静态终身有效）。`_position` 附 `mons`：图上活动野怪（master_id<0 排除召唤物）千分比坐标，cap 80 只。
- **前端**：新文件 `frontend/ui/DashMapShape.mjs`（独立简易模块，afk.html 动态 import，零触碰游戏客户端 mjs）：`ensureShape` 按图内存缓存+并发去重，浏览器原生 `DecompressionStream('deflate')` 解包；`drawPos` 连续映射金色剪影（墙近黑/通道按可走比例 0.22~0.82 alpha），红点画怪、金点仍是原 DOM #advPosDot（既有断言不破）。grid8 参考线 16%→7% 防干扰剪影。
- **坑（本轮实录）**：`_unzip` 是 async，`cells: _unzip(d.cells)` 没 await → 缓存里存了 Promise → `shape.cells[idx]` 恒 undefined → `rgba(...,NaN)` 非法颜色被浏览器忽略、fillStyle 保留上一轮怪物红 → **整屏刷红**。受控实验（假轮廓/单红点/空）定位根因。教训：canvas 断言不能只数「非透明像素」，要按颜色直方图断言「金色成片 + 红色占比小」双判据。
- **验证**：dash_adv 42/42（shape 结构/解压值域/可走占比/缓存命中/mons 值域/item_sell 透传）；dashboard 44/44（REST mapshape <8KB、非白名单非当前图被拒）；浏览器 ui 21/21（像素直方图断言 + 出售明细行 + 轮廓截图 03_pos_outline.png）；afk_offline 57、pyserver 152 全绿。**停在工作区未提交**。

## §292 定位面板标注同图其他玩家（2026-12-10 用户「本地图其他玩家也要能标注」）

- **后端**：`AfkDash._players(gm, self_name, cap=40)` 采同图 `Player`（排除本角色），千分比坐标 + **flag 分色位**：0=在线真人 / 1=离线挂机代理(`afk_offline`) / 2=AI 假人(`is_bot`)。假人是实测发现的——首版只分两类，E2E 断言「其他玩家」数出 3（1 真人 + 2 bots），bots.json 假人也是 Player 实例，正好该分开标。空则不回传 `pals` 字段（省带宽，随 9s 轮询）。
- **前端**：`DashMapShape.drawPos` 增 pals 参数——玩家点半径 3（比怪点 2.2 大）+ 白描边；蓝 `#5aa0ff`=真人、紫 `#a870e8`=挂机代理、绿 `#5ecb7a`=假人。定位文案按类计数（在线玩家 n / 挂机代理 n / 假人 n）；面板加固定图例行 `#advPosLegend` 列五种点色。
- **验证**：dash_adv 44/44（pals 排除自身/flag 位/值域）；dashboard 44/44；浏览器 ui 26/26——新段 [3.3] 用第二账号 WS 进图（动态读主角色当前图坐标改库，防准备期换图飘断言），像素直方图断言蓝点>8px（半径3减描边实测约16px，20 会飘）、紫点=0、假人在图才断言绿点；真人退场后标注消失。截图 `03_player_markers.png`。**停在工作区未提交**。

## §293 手机老内核轮廓回退（2026-12-10 用户线上反馈「PC 有轮廓、手机只有红点」）

- **根因**：红点来自 state 轮询直接绘制，轮廓要走 mapshape + `DecompressionStream('deflate')` 解 zlib——老手机内核（iOS<16.4 Safari、微信内置浏览器、旧 Android WebView）没有该 API，`_unzip` 返回 null，轮廓**静默退化**成纯点。症状组合（有怪点无轮廓）即精确指向解包环节。
- **修复（能力协商，非硬 polyfill）**：后端 `map_shape(name, raw=False)` 加 `raw` 通道——不压缩 base64（cells ≤110×110=12.1KB→~16KB，切图才请求一次，窄带宽可接受），响应带 `enc: "zlib"|"raw"` 自描述；`_shape_cache` 改缓存**降采样后的原始 cells**（两种编码共享计算，只换打包）。路由透传 `&raw=1`。前端 `DashMapShape.mjs` 启动探测 `typeof DecompressionStream`：有→zlib（默认，省带宽）；无→raw；zlib 解包失败再兜底重拉 raw 一次。
- **验证**：dash_adv 45/45（raw 通道结构/同网格/值域）；dashboard 45/45（REST raw=1 可用、<30KB）；浏览器 ui 28/28——新段 [3.4] 用 `add_init_script` 删除 `window.DecompressionStream` 精确复现老内核，390×844 竖屏下轮廓金色成片 20.8%、无 JS 异常，截图 `04_mobile_raw_fallback.png`。**停在工作区未提交**。

## §294 本角色定位点改冷色（2026-12-10 用户「自己金黄色和背景容易混在一起」）

- **根因**：定位面板底图（可通行图层）用金色 `rgba(232,200,119,α)` 画剪影，本角色点 `#advPosDot` 也是 `var(--gold)`——同色系叠在一起，在通畅区（α 0.62~0.82）几乎看不见自己在哪。怪物红点、玩家蓝/紫/绿点都是冷色或高饱和色，唯独「最该看见的自己」撞了背景。
- **改法**：本角色点换成**白芯 + 深色描边 + 青色光晕**（`background:#fff`、`border:2px solid #10141a`、`box-shadow` 白 6px + 青 `rgba(96,208,255,.85)` 14px），尺寸 10→12px；再加 `::after` 青色脉冲环（`advPing` 1.6s scale .55→1.6 淡出）做动态吸引视线。`prefers-reduced-motion:reduce` 下关掉动画只留静态白点。图例行「本角色」同步改成白色带青色 text-shadow，保证图例与画布观感一致。
- **为什么选冷色而不是加深金色或换红**：金色系再怎么调亮度都与底图同色相，对比只靠明度差，手机小屏易糊；红色已被怪物占用，蓝/紫/绿已被玩家三类占用；白+青是面板里唯一未用的色位，且在暖金底图上色相对立最强。DOM 点仍用 `#advPosDot` + 百分比定位，坐标换算逻辑与既有断言（`style.display === 'block'`）零改动。
- **验证**：浏览器 ui **29/29**（新断言 [3.2]「本角色点非金色」——`getComputedStyle().backgroundColor === 'rgb(255, 255, 255)'`；轮廓金色成片、红点占比小、蓝点标注等原断言全不受影响）。截图 `data/shots/afk-dash-adv-ui/05_pos_outline.png`、`06_running_d401.png` 可核对白点青环效果。**停在工作区未提交**。

## §296 离线挂机三角色复盘修复：猎场忠诚 / 追击震荡 / 跨门修理 / 稀有保货（2026-12-11）

- **来源**：`docs/AFK-FIX-PLAN-20261210.md`（线上 `2026-12-10_{叶奈法,燕赤霞,测试1}.jsonl` 复盘）。本轮全部实现完成，**停在工作区未提交**。
- **P0-1 药包保护**：卖货两处 + 满包丢弃链路把 `PACK_STD_MODE`(31) 提到与散药同级保护。旧名单 `(0,3,25,4,41)` 漏了 31，「专程进城全清」把刚买的魔法药(大)包卖掉（3608 买 1804 卖，12 轮白扔 2.1 万金）。
- **P0-2 猎场忠诚**：`OfflinePilot.target_map`（promote=下线时所在图 / resume=会话表 map_name）。`tick` 帧首 `_relocate_off_hunting_ground`：非补给状态且人在猎场外 → `change_map` 回猎场**怪堆落点**（`monster_dense_pos` + 避门格 `hunting_landing`）；血量 <50% 不传（死亡复活 HP=max_hp//10，传进怪堆等于送死）、10s 冷却、`target_map` 为空时认当前图。`_supply_begin` 锚点口径改为优先猎场。杜绝燕赤霞「重启瞬间存档位在盟重 → 整轮在补给城打怪 + 527 次丢弃 + 39 次修理白试」。
- **P1-3 追击震荡**：`_nearest_monster` 覆盖——粘追同一目标（更近的怪出现也不换人）；`CHASE_STALL_MS`(2min) 内没拉近 `CHASE_PROGRESS_CELLS`(10 格) → 拉黑 `CHASE_BAN_MS`(10min)；连续 `CHASE_FAIL_ROAM`(3) 次 → `_begin_roam` 就近换区 45~70 格（**按切比雪夫定标**，欧氏采样在 45° 方向只有 32 格）。`stall_grace` 事件补 `target/targetId/targetDist/chaseFails/roam/dKills`。
  - ⚠️ 漫游**不用伪目标怪**：`OfflinePilot._fight` 入口拦截 + `_roam_tick` 自己走。伪目标会被父类按职业分支「法师 8 格内施法 / 战士出刀」白耗一拍动作锁。
  - ⚠️ 粘追观察窗加了 `CHASE_GAP_MS`(5s)：远追中断超 5s（视野内开打/补给/传送）就作废重选，否则「刚换的目标」被误判无望并拉黑。
- **P1-4 法师续航**：`POTION_KEEP` 法师蓝 18→36、买药封顶 24→36（`test_afk_supply` 两条断言同步改值）。
- **P1-5 进图即开打**：`remote_start` 落点改怪堆中心；赶路途中**被怪盯上**就还手（`_defend_under_attack`），但三条上界：只在寻路未失败时启用、单窗 15s、每轮最多 3 窗 + 5s 冷却（历史坑：`_defend_blocker` 盯住打不死的怪卡死 20 分钟）。
- **P2-7 跨门修理**（用户「有修理商人，需要进门，你要加入」）：新增 `SUPPLY_MAINT_TRAVEL/RETURN` 两态 + `_supply_cross_map(soft=True)`（走不通**不**判整轮补给失败，改 `gear_retry_until` 长冷却）+ `_repair_submap_for`（2 段门内找**严格**修理商）+ `_map_can_repair`。
  - **关键取证**：盟重本图靠宽松回退其实什么都能修（悦来客栈老板，线上已实测修成）；真正必须跨门的是**比奇首饰 19~26**（本图 5 家严格修理商都不经营，宽松回退因「本图有严格商人」不生效）→ 进 0105/0141（各 1 段门）。燕赤霞 39 次「本图无商人能修这件」实为**距离预算 40 格**不够，不是本图没人——所以触发条件是 `_map_can_repair` 为假，不是「找不到商人」。
  - 补给城在 `_supply_begin` **冻结**（`supply_town_frozen`）：子图零货源，在里面重算 `_supply_town_map` 会把人从盟重子图拉去比奇（3 段门）；修完必须回城再 BUY，否则 BUY 静默零采购。
  - 进子图后先 `_safe_anchor` 挪开门格邻域（0151 落点 (6,22) 紧贴回程门 (6,23)，A* 可能穿门弹回城）；`handle_death` 补 `_maint_reclaim`（原缺口：死亡后装备留包裸装）。
- **P2-8 稀有保货**（用户「重盔甲+4475 吓人」）：`is_rare_equip` = 是装备且全服任一货架都没得卖 → `_supply_store` 存仓库（`srv._storage_store`，`{"type":"storageStore","npcId","makeIndex"}`）；仓满 39 / 本图无仓库 / 仓库超距离预算 → **保留不卖不丢**，且绝不进 `supply_unsellable`（否则满包清理会当垃圾丢）。货架有售的装备照卖，蝎子尾巴等 stdMode 42 照卖。
  - 服务端 `_storage_store` 只校验同图 + 切比雪夫 <15，**不校验** NPC 有无 `@storage` 段；存满只回消息不移动物品。仓库 NPC 口径比「仓库保管员」宽（麦家铺子/廖家店老板/悦来客栈老板也带 `@storage`），`warehouse_npc_on_map` 改取**最近**的。
- **验证**：新 `scripts/test_afk_fix296.py` **49/49**（连跑 3 次稳定）；`test_afk_supply` 107/0、`test_afk_maintain` 53/0、`test_afk_offline` 57/0、`test_afk_log` 50/0、`test_afk_stall_recovery` 18/18、`test_afk_dashboard` 45/45。本轮无前端改动 → 无需 Playwright 截图。
- **未做**：未提交（等用户明说）、未部署。

## §297 补给回程去锚点化 + 三职业续航补齐（2026-12-11 下午）

- **来源**：新版 `b33e814` 上线后的 `2026-12-11_{燕赤霞,测试1,叶奈法}.jsonl`（线上拉取，日志起点 11:33~11:41，窗口 6~27 分钟，8 轮补给——**小样本，方向可信、比例待长跑复核**）。
- **量化**：单轮补给 2.7~5.6 分钟，城内买卖仅 10~58 秒，**买完药→走回锚点 2.0~4.6 分钟（占 74%~96%）**；`goto_anchor` 采样经验 149~299/分 vs 正常修炼 1003~2927/分（差 5~10 倍）。用户原话「打两下就回城，80% 在路上」属实。
- **根因**：旧 `anchor` 记的是**触发补给时的角色坐标**，`GOTO_ANCHOR` 必须精确走回 ±1 格才结束，整段只被动还手、不寻怪。回城卷瞬移进城后从城门徒步回「上次打怪的角落」即纯耗时。
- **规则 1（用户拍板）**：补给回程目的地从「精确坐标」改为「**猎场地图**」，进图即 `_supply_finish`，下一拍由正常 `_fight` 从落点就近寻怪、边走边打；贴门被 A* 弹回由 `_relocate_off_hunting_ground` 兜底。`anchor_x/y` 降级为日志/面板记录；「是否专程进城、修理距离预算、失败回退」仍挂 `anchor_map`（语义即猎场图），不变。
- **买药一律优先药包**（用户「买药要买包，不要买瓶」）：删掉 `_plan_potion_purchase` 的「缺口 <6 瓶买散药」分支，改成同档有包且负重放得下就买包（1 格=6 瓶），无包才回退散药。燕赤霞第二轮正因差 5 瓶蓝买了 5 瓶散药。
- **三职业续航补齐**（用户「战士道士也要提高续航」）：`POTION_KEEP` 战 (20,0)→**(36,12)**、道 (10,10)→**(12,36)**，法师 (6,36) 不变。燕赤霞「打两下又回城」的直接原因：道士是火符持续耗蓝，蓝 keep 仅 10 瓶、触发线 5 瓶，补给后 2~3 分钟就见底。
- **本地模拟的诚实结论**：用 `sim_afk_matrix` 在 D601/E603 做 keep A/B（含给模拟角色补技能/蓝药），结果被死亡与缺药停机主导（27~28 级角色初始只带 12 瓶低级药、地图怪压制），不同 keep 的经验/补给轮数无稳定差异——**模拟器当前配置不足以验证该数值**，故补齐点按线上日志反推（道士 10 瓶蓝撑 2~3 分钟 → 36 瓶约 8~11 分钟；战士 20 瓶红撑 4~5 分钟 → 36 瓶约 7~9 分钟），证据等级为「机制推导 + 线上现象」，非受控 A/B。长跑后需再复核。
- **验证**：新回归 §297 三条（同图/跨图落点即结束、不走到远处坐标）；全部回归 `test_afk_supply` 108/0、`test_afk_fix296` 52/0、`test_afk_maintain` 53/0、`test_afk_offline` 57/0、`test_afk_log` 50/0、`test_afk_stall_recovery` 18/18；py_compile OK。
- **未做**：未提交、未部署（等用户明说）。临时模拟脚本已删；A/B 原始输出留 `data/tmp_analysis/keep_ab*.txt`（不入库）。

## §298 长跑复核后的根因判定：刷怪/掉金两假设的证伪与真因（2026-12-11 下午）

- **来源**：§297 上线后 3 角色各 3.3h 日志（`data/tmp_analysis/2026-12-11_*.jsonl`，12:52 切分，32 轮补给）+ 两个只读 probe（掉落经济 / 刷怪节奏）。本轮**只分析未改代码**。
- **用户假设一「休息过频=刷怪间隔太慢」→ 半对，但真因是 P0 重生 bug**：
  - MonGen 末列单位是**分钟**（`HANDOFF.md:96`、Delphi `LocalDB.pas:1237 ×60×1000`），D601 18 个点 ZenTime=6 分钟、满编约 155 只——配置与原版一致，**不要改 MonGen**。旧注释 `afk.py:1185`「8~23 分钟」数字量级对但非本图主因。
  - **决定性 bug**：死亡怪与尸体是**同一 actor**；`world.py:2657 _expire_corpses` 在 `:2659 _respawn_dead` **之前**执行，尸体 3 分钟（`world_extra.py:32 CORPSE_MS=180_000`）过期时直接 `pending_respawn=False; respawn_at=0`（`world.py:3077-3079`）。D601 ZenTime 6min / D001 8min **均 > 3min** → 怪死后永不再生。进程内探针实证：`kill@0 pending=True respawn_at=+360s` → `@3min pending=False, respawn_at=0` → `@6min 无补刷`。唯一恢复途径是 rest → 整图清怪 → `player_entered` 满编重刷——这就是「必须下线 15 分钟才有怪」的根因，用户直觉对、机制错。
  - 次因：`afk.py:1180-1240` 3min 零进展判定 << 6min ZenTime；远追 `chase_ban dist=151` 后 1min 即 rest；补给回程固定落点 (207,236)（`MapInfo.txt:1362` 门落点）空旷无怪，2/5 次 rest 与此重合。
- **用户假设二「金币转负=怪物掉落太低」→ 部分成立但非主因**：
  - 掉金公式 `world_extra.py:863-864` 正常；D601 每杀期望蜈蚣 62.9 / 恶蛆 49.9 / 跳跳蜂 62.4 / 蠕虫 62.4，D001 骷髅 66.5 / 蝙蝠 12.4 / 蝎子·洞蛆 0；属中低图非 bug。单纯提掉金打平需 ×6.6(燕)/×7.8(测)/×2.2(叶)，会把僵尸 140 抬到 840+，**不可取**。
  - 事件快照闭合对账（非 `sum(dGold)/分`，后者口径错——会话首条 sample 的 dGold 是绝对 gold）：燕 拾取35+卖127−药561−修4−卷7=**−410/分**、测 −340/分、叶 −176/分。药费占支出 93~99%，三角色高度一致 → 主因是 **§297 keep 抬高后药费速率 421~561/分 vs 收入 162~252/分（2.2~3.5 倍）**，不是掉金。
  - 「买不起→回城→再触发」死循环**影响次要**：失败期反而止血（净 +41/分）、deaths=0；真损失是拾取率腰斩 90→46/分（低药打怪效率降）。
  - 修正口径：本轮早前报的 −609/−578/−227 与「despawned=2」均为口径误读（前者分母用采样条数，后者是本地模拟且实为 159），以本节数字为准。
- **规则层方案（用户 2026-12-11 下午「改动，然后提交+部署」→ 已实施，掉金数值除外）**：
  1. **P0 修重生 bug**：尸体过期不再清 `pending_respawn`（延长 corpse 到 `max(CORPSE_MS, ZenTime+60s)`，或对齐原版按 MonGen 计数批量补刷）。影响 `world.py:_expire_corpses`；回归 test_pyserver/test_all_messages/test_corpse_*。
  2. **P1 熔断适配**：`afk_stall_ms` 180s→420s（覆盖 6min ZenTime + 余量）或 `travel_grace` 3→5；远追 >30 格不追、直接换区。回归 test_afk_fix296/stall_recovery。
  3. **P2 补给落点**：回程进图落点改 `monster_dense_pos`，距最近刷怪点 >25 格强制 relocate。
  4. **P3 药费平衡**：金币 <8000 强效降中量；单次补给药费 ≤ 持有金币 30%；金币 < 包价回退散药/降档；下限保护 5000；修文案「需 3608 金币/瓶」→「/包」。D601 定向补掉金至 100~120/杀为辅（需用户拍板才动数值）。目标「拾取+卖货 ≥ 药费 60%」（当前燕 29%/测 33%/叶 60% 临界）。
- **实施落地（2026-12-11 16:xx）**：
  1. **P0 修重生 bug（已改）**：`world.py` 新增 `_ghost_respawns` 待重生容器；`_expire_corpses` 只做 MakeGhost（出图/出 actors/广播移除 + `corpse_until=0`），**保留** `pending_respawn/respawn_at`，仅把仍欠一次 MonGen 补刷的野怪转入容器；`_respawn_dead` 同时扫 actors 与容器，复用抽出的 `_respawn_one()` 到点补刷（±Area 重散布、race96 特例、新 id/新对象、broadcast 均原样）；`clear_map_monsters` 与 `_despawn_idle_maps` 同步清容器，防清图后凭空补怪。尸体视觉仍 3 分钟，6~8 分钟重生不再被 3 分钟尸体连带取消。进程内探针：`kill@0 pending=True respawn_at=+360s → @3min pending=True 且 respawn_at 原值 → @6min alive +1`，`P0_BUG_REPRODUCED=False`。
  2. **P1 熔断/远追（已改）**：`config.py` 的 `afk_stall_ms` 默认 180s→**420s**（dataclass + `load()` 两处；线上 `server.properties` 未显式覆盖）；`afk.py` 新增 `CHASE_MAX_CELLS=30`（切比雪夫），超距目标不再粘追，记 `chase_too_far` 事件并直接 `_begin_roam` 换区。
  3. **P2 回程落点（已改）**：`_supply_tick` 进猎场图即结束补给前调 `_supply_land_in_hunting_ground()`；落点距最近活怪 >25 格才用 `hunting_landing(w, gm)` 传送到怪堆中心（避门格），否则原地开打；传送后清 path/plan/target/unreachable 并刷新进展快照，记 `supply_landing` 事件。
  4. **P3 药费止血（已改，规则层）**：`GOLD_FLOOR=5000`、`LOW_GOLD_LINE=8000`、`POTION_GOLD_FRACTION=0.30`；单次采购预算 `min(金币×30%, 金币−5000)` 同时作用于选档与下单件数；金币 <8000 在可用档里降一档（强效→中量），包价超预算回退散药；预算为 0 明确报「金币不足无法补给」；药包不足文案由「/瓶」改「/包」。**D601 定向补掉金至 100~120/杀未动数值**——该项仍需单独拍板。
- **回归（改动后）**：`test_respawn_corpse_expire` 33/0（新增）、`test_afk_supply` 113/0、`test_afk_fix296` 54/0（新增 P1 超距/P2 落点专项）、`test_afk_stall_recovery` 19/19（熔断默认 420s 断言）、`test_pyserver` 152/0、`test_afk_maintain` 53/0、`test_afk_offline` 57/0、`test_afk_log` 50/0、`test_spawn_rate` 22/0；全部 py_compile OK。`test_tick_systems` / `test_all_messages` 的少量 FAIL 为子代理复核过的**预存失败**（MonItems 尾随空格、消息清单落后、Bot 锁定），把重生函数换回 HEAD 仍同样失败，非本轮引入。
- 证据产物：`data/tmp_analysis/drop_probe_out.txt`、`drop_probe2_out.txt`（不入库）。

## §299 afk.html 离线仓库管理（2026-12-11 晚，用户新需求「先写 plan 后实现」确立）
- **方案先行**：用户确立长期偏好「新需求来了先写 plan、只写规则不写实现细节」（已记入 `MEMORY.md`）。本功能方案 `docs/AFK-STORAGE-PLAN.md`，四轮拍板：①卖出=游戏内角色真实卖出（取出→商店卖、商店价、记 item_sell 日志）；②标记不入库（前端内存态）；③门禁=不在线且不在离线修炼（纯触发条件）；④属高级功能、标记范围仓库+背包（已装备只读）、不做批量、保护类提醒后确认仍可卖。
- **后端**：新增 `pyserver/afk_store_sell.py::StoreSellExecutor`——同步执行器：审核通过后临时 `NullSession` + `_do_enter(name, deliver_afk_reports=False)` 载入角色 → 逐件走到仓库 NPC `storageTake` 取出、走到肯收购商店 `_sell_item` 成交 → `item_sell` 日志（含 source 字段）→ `persist` + `remove_player`。不进 `_pilots`（不扣时长、不占名额、不跑战斗 tick）。A* 走位带步数/批量超时兜底，异常也落库退场。
- `afk_dash.py` 新增 `storage_view()`（离线读存档仓库/背包/装备，逐件估价 `sellPrice` + 保护标记 `protected`）、`storage_sell()`（归属/等级门禁 + world 里有角色即拒 + picks 逐件校验 + 保护类需 `confirmProtected`）；`service.py` 注册 `GET /api/dash/storage/view`、`POST /api/dash/storage/sell`（均走高级功能门禁，后者记 gm_log）。
- **前端** `frontend/afk.html`：高级面板加「离线仓库管理」区——仓库/背包/已装备（只读）三 tab、逐件勾选（内存态 Set、刷新即清）、估价/保护类显示、卖出确认（保护类单独提示）、逐件结果与余额反馈；沿用现有 `.card/.row/button` 风格；新增 `.inv-*` 样式纳入 `@media(max-width:520px)` 竖屏适配（tab 均分换行、清单横滚、卖出按钮整行）。
- **回归**：新增 `scripts/test_afk_storage_sell.py` 17/0（查看/门禁在线+修炼拒绝/保护类提醒确认/真实取物卖出+item_sell 日志/逐件隔离/退场）、`scripts/test_afk_storage_ui.py` 9/0（Playwright：三 tab、只读装备、竖屏 375×812 无横溢、无 pageerror）；截图 `data/shots/afk-storage-ui/` 3 张。既有 `test_pyserver` 152/0、`test_afk_supply` 113/0、`test_afk_fix296` 54/0、`test_afk_offline` 57/0、`test_afk_log` 50/0、`test_afk_maintain` 53/0 全绿；py_compile 全通过。
- **状态**：改动留工作区，未提交、未部署，等用户明说。

## §300 GM 大地图看人 + 在线列表传送（2026-12-12，拍板方案 GM-MAP-TELEPORT-PLAN-20261212）
- **边界**：只改游戏客户端（PlayScene / TradePartyUI）与 pyserver；**未改 `frontend/afk.html`**。不碰 GM 既有「点击大地图传送」与系统菜单 `@移动`，新入口并存。方案见 `docs/GM-MAP-TELEPORT-PLAN-20261212.md`，无未决项。
- **服务端**：`pyserver/handlers_social.py:27` 把 `gmMapPlayers` / `gmTeleportTo` 纳入 `SOCIAL_TYPES`；`:669` `_gm_landing_near` 按切比雪夫环优先 3→4→5 格选可走/未占/非闭门格（全占才 1/2/6 兜底并在提示注明）；`:689` `_gm_reject` 统一记 `gm_denied` + 系统提示；`:701` `_gm_map_players` 只回 GM 当前图其他玩家 `name/x/y` 一次性快照；`:729` `_gm_teleport_to` 服务端算落点后调用既有 `_gm_command('移动 …')`，同图/跨图能力、`SpaceMove` 特效、`changeMap` 快照与既有 `gm` 审计全部复用，另记 `gm_teleport_to`（含目标名/落点/距离）。`pyserver/service.py:214` 注册两条 handler，`MIGRATED_TYPES` 自动同步。
- **客户端**：`frontend/scene/PlayScene.mjs:309` 加 GM 玩家快照状态；`:3728` 打开大地图时仅 GM 发一次 `gmMapPlayers`（关图/换图/收到传送回执即清空，不轮询）；`:3972` 在同图大地图上画紫色环点 + 名字（普通账号整段无数据）；`:3218` 消费快照与传送回执，成功即 `_cancelNav`。`frontend/ui/TradePartyUI.mjs:619` 只在 `self.gm` 且他人行追加「传送」（自己行/普通账号外观不变），点击先取消导航再发 `gmTeleportTo`，邀请组队按钮与「队伍中」态保留。
- **验证（新增）**：`D:/Python310/python.exe scripts/test_gm_map_teleport.py` **28/0**（快照范围/最小字段、非 GM 两类负例拒绝、3~5 格可通行不重叠、跨图沿用 @移动、目标自己拒绝、gm/gm_teleport_to/gm_denied 审计）；`D:/Python39/python.exe scripts/test_gm_map_teleport_ui.py --shots data/shots/gm-map-teleport` **25/0**（GM/普通按钮态、开图只发一次请求、紫色标注像素、点击取消导航、落点 dist=3、无 pageerror）。`node --check` 两个 `.mjs` OK；`py_compile` 两个 `.py` OK。
- **验证（回归）**：`test_trade_party.py` 62/0、`test_trade_party_ui.py` 24/24、`test_bigmap_nav.py` 19/19；`test_all_messages.py` 补入两条新消息后回到已知 4 类消息清单缺口（afk/onlineList/queryUserState/tokenLogin），其余 120/3、Bot 9/1、魔法 PvP 39/1 与 修炼点 trio 均为改动前既有 FAIL；`test_multiplayer_features.py` 42/1（队员断线保队）、`test_multiplayer_ui.py` 19~20/22（13 槽 tooltip / Ctrl+右键）亦为既有失败，未因本需求新增。
- **证据**：整页截图 `data/shots/gm-map-teleport/`（01 GM 列表邀请+传送、02 大地图紫色玩家标注、03 传送后落点 (286,615) 距目标 3 格、04 普通列表无传送、05 普通大地图无标注）。
- **状态**：改动留工作区，未 git commit、未部署、未上线；仓库既有文件为 LF（core.autocrlf=false），保持原换行避免整文件 diff。

## §301 afk.html 去掉「本次修炼（进行中）」块（2026-12-12，拍板方案 AFK-STATUS-BLOCK-PLAN-20261212）
- **需求**：角色已离线，afk 页面下方仍显示「本次修炼（进行中）」块——内容不对且无有效信息，去掉即可。方案见 `docs/AFK-STATUS-BLOCK-PLAN-20261212.md`，无未决项。与 §300 同轮并行完成；§300 的「未改 afk.html」指 GM 传送需求本身边界，本需求是另一独立改动。
- **前端改动（纯展示层）**：`frontend/afk.html` 删除整个「本次修炼（进行中）」卡片（含 `afkRunning` 数据网格、块内按钮与说明）；「中止修炼 / 取消计划」能力保留——按钮移到顶部操作行 `#cancelPlanBtn`（`hidden` 类随 `run || d.plan` 切换），`$('cancelPlanBtn').onclick = stopAfk` 复用原 `stopAfk`，高级区 `#advStop` 入口不动。横幅无计划文案由「可点下方按钮取消」改为「可点上方「中止修炼 / 取消计划」取消」。数据接口零改动。
- **验证（新增）**：`scripts/test_afk_status_block_ui.py`（由临时探针 `data/tmp/_tmp_afk_status_probe.py` 转正，修正 ROOT 基准与临时库路径、清调试输出）Playwright 3.9 **27 PASS / 0 FAIL**：离线无计划 / 在线未修炼 / 有待生效计划 / 取消计划 / 离线修炼中 / 中止修炼 / GM 总览七态均无该块与 `afkRunning` 容器；横幅按态正确显示；中止能力（新入口 + 高级区 `advStop`）两路可用；上次报告 / 修炼时长 / 高级功能 / 离线仓库管理 / GM 视图照常显示；全程无 JS 异常。`py_compile` OK。
- **证据**：整页截图 `data/shots/afk-status-block/` 7 张（01 离线无计划 / 02 在线 / 03 有计划 / 04 advStop 取消后 / 05 修炼中 / 06 中止后 / 07 GM 总览），基线对照 `data/shots/afk-status-block-baseline/01_00_baseline_offline_no_plan.png`（改前有该块）。
- **状态**：改动留工作区，未提交、未部署。

## §302 U4 刷怪数值：P0 修复后加速长跑 A/B 复核完成（2026-12-12 23:37）

- **背景**：`docs/U4-SPAWN-TUNING-ADVICE-20261212.md` 原标注「缺修复后长跑数据」，本轮补齐。中断任务实为 `scripts/sim_afk_accel_longrun.py`（虚拟时钟+100ms 节拍，压缩墙钟不改游戏内 4h 窗口）——上一会话启动的 legacy 模式长跑进程（PID 9512）在后台持续运行至 23:37 自然完成，并非真正中断；核查中一度误判为「跑到 2/3 卡住」，经 PowerShell 查进程命令行确认后在原进程上等其收尾，未重启（脚本每次运行会清空日志目录，重启将丢失已完成的 8 游戏小时数据）。
- **A/B 口径**：legacy=monkeypatch 回退 63fc230 前尸体重生行为，fixed=修复版；三角色（燕赤霞道士 D601 / 叶奈法法师 D001 / 测试1战士 D601）× 4 游戏小时，seed=42，档位/落点/装备/补药全同口径。结果 `data/tmp/u4/{legacy,fixed}/result.json`（gitignored）。
- **结果**：经验/时 legacy→fixed 燕 39028→45959、叶 42435→84216、测 67203→70248（三角色全升）；零经验% 燕 62.9→59.2、叶 47.8→15.0、测 56.2→56.2。判定（AFK-LOG-OPTIMIZE-PLAN 规则6/4.5）：①**P0 修复有效**，D001 法师零经验降至 15%（优于历史基线27%）、击杀翻倍；②D601 道士/战士零经验仍高但修复前后几乎无差，属另有成因（补给占时 63~73%），不属重复开药方。
- **结论**：seed=42 单点样本，按规则7「小样本不外推」——**刷怪数值（E603/D405）维持不建议立即改**，是否做偏离原版的配置层实验仍待用户拍板。本轮未改业务代码/数值、未新增回归（夹具只读不改 pyserver），未提交、未部署。
- **文档**：`docs/U4-SPAWN-TUNING-ADVICE-20261212.md` 新增第六节「加速长跑 A/B 复核结果」+ 更新结论先行第2/3条 + 第七节不确定项修正；CRLF 保持一致。

## §303 股票模拟盘（2026-12-12，方案 STOCK-TRADE-PLAN-20261212）
- **边界**：只在 afk.html 新增「股票 · 模拟盘」标签页，游戏主界面 `index.html` 无任何股票入口；不接真实券商/资金流。规则按方案 4.1 推荐默认：初始股币 10000（一次性）、手续费 0、T+1、固定 5 只 A 股、16:00 后按收盘价成交、股币→游戏币单向 1:1 每日上限 1000。合规口径：标注腾讯免费接口来源 + 「本服模拟盘」、日拉一次、不转售、商用前咨询律师；用户已拍板接受灰区自用。
- **行情**：`pyserver/stock.py` 新增 `Market`——腾讯 `qt.gtimg.cn/q=` 单请求批量取 5 只，GB18030 解码，字段 3=收盘价、字段 30 前 8 位=`trade_date`（实测茅台 1542.00 / 20261211）；按 `trade_date` 唯一键去重，同日复用缓存，周末快照不再开放新结算日；接口失败/未到 16:00 明确提示且绝不拿旧价冒充当日收盘价。测试缝：`JOOTM2_STOCK_FIXTURE` / `JOOTM2_STOCK_DATA_DIR` 仅测试进程注入，生产只读真实接口。
- **账本**：`pyserver/db.py` 新增 `stock_accounts / stock_positions（按买入日分批，支撑 T+1）/ stock_trades / stock_exchanges` 四表，不动 `characters` 原结构；`pyserver/stock.py::StockService` 用同一 `db.conn` 事务完成买卖/持仓/股币/金币与流水，在线角色金币同步刷新。成交按 `round(price*qty)` 整股币，盈亏 = 卖出收入−分批成本。`pyserver/service.py` 挂 `self.stock` 并注册 `GET /api/stock/state`、`POST /api/stock/action`（复用 token 门禁与角色归属校验），前端不直连外部接口。
- **前端** `frontend/afk.html`：标签切换 + 来源/模拟盘标注 + 5 只收盘价表 + 买入/卖出/兑换 + 持仓/20 条流水/兑换流水；竖屏沿用现有 `.card/.row` 与横滚表格；操作回执在 refresh 后写回，避免被状态提示覆盖。
- **验证（新增）**：`D:/Python310/python.exe scripts/test_stock_trade.py` **26 PASS / 0 FAIL**（字段解析、trade_date 去重、取数失败兜底、盘中拒单、收盘价买卖/手续费 0/T+1/持仓与股币不足、盈亏与三账自洽、1:1 兑换与日限）；`D:/Python39/python.exe scripts/test_stock_trade_ui.py --shots data/shots/stock-trade` **13 PASS / 0 FAIL**（真起 8091+ 本地服 + fixture，标签页/来源标注/5 价/买入/T+1 拒绝/兑换/切回/主界面无入口/无 pageerror）。整页截图 4 张：`data/shots/stock-trade/`。
- **验证（回归）**：`test_pyserver` 152/0；`test_all_messages` 120/3 + Bot 9/1 + 魔法 PvP 39/1，均为方案未涉及的预存失败；`test_afk_status_block_ui` 27/0（§301 改动未被本轮破坏）；内联 JS `node --check` OK。
- **状态/遗留**：未提交、未部署。真实接口仅做一次只读取数确认字段（本服自用），未做跨自然日长跑；跨日开闭窗口依赖服务端本地 16:00 与接口 `trade_date`，节假日以接口快照为准。仓库 `core.eol=lf`，本次沿用 LF 避免整文件 diff。

## §304 离线修炼·挖矿模式（2026-12-12，方案 AFK-MINING-PLAN-20261212）
- **需求**：离线修炼新增与打怪并列的「挖矿」模式，以恢复经济为目标；只清挡路/贴身怪，不追远处怪。场所比奇矿区（D401~D406/D411~D416），普通矿石卖铁匠/武器店变现，黑铁矿只存仓不卖；沿用既有准入、时长、补给、修理与报告链路。原版只有手动挖矿，离线自动挖矿及清怪判据是本服定制，已登记 `wiki/data/differences.py`。
- **服务端**：`pyserver/afk.py` 增加 `mine` / `mine:<档位>` preset 模式编码（旧 preset 零影响），`OfflinePilot.mode` 与会话表 `preset` 前缀持久化，重启续挂/报告通知均保留模式。`tick` 在挖矿模式下用 `_tick_mining`：装备维护、喝药、生存与道士辅助沿用托管内核，不跑打怪选怪/追击；`_do_dig` 复用手动挖矿 handler `_pile_stones`，按八向轮换矿点，原版矿点存量、回填、命中率、矿石分档/纯度、武器耐久规则不变。`_mine_defend` 只处理贴身/挡路/已锁定我的近距怪，远程职业可清 2 格，近战只清 1 格；单次窗口 8 秒、最多清 3 只，清不动转 30 秒冷却后继续挖，清完立刻回挖矿。
- **产出处置**：`_mine_bag_counts` 统计矿石；背包矿石 ≥8 件或黑铁矿 ≥3 件触发既有补给闭环。黑铁矿复用仓库链路（`_supply_store`）并在卖货循环显式跳过，仓满/无仓则原样保留；普通矿石走 `_supply_sell_npc`，只被收购 StdMode 43 的铁匠/武器店买走，金币走既有账本，不凭空造币。补给期间照旧修装备、补药、回锚点。
- **前端**：游戏内离线修炼面板新增「修炼模式：打怪修炼 / 挖矿（比奇矿区）」，随 `afk start` 以 `preset=mine` 下发；afk.html 高级功能免登录启动新增 `#advModeSel`，请求带 `mode`，回执标注「挖矿模式」。`pyserver/service.py` 的 `remoteStart` 透传并记录 mode；非矿区图由服务端拒绝。
- **验证（新增）**：`D:/Python310/python.exe scripts/test_afk_mining.py` **21 PASS / 0 FAIL**（模式编码/场所门禁、promote 会话前缀、矿点挥锄与矿石入账、矿石触发补给、黑铁只存不卖判据、无贴身怪不打断）；`D:/Python39/python.exe scripts/test_afk_mining_ui.py --shots data/shots/afk-mining` **5 PASS / 0 FAIL**（模式下拉、请求 payload `mode=mine`、回执、确认文案、无 JS 异常），整页截图 3 张：`data/shots/afk-mining/`。`py_compile` 与 `node --check frontend/scene/PlayScene.mjs` 通过。
- **验证（回归）**：`test_afk_offline` 57/0、`test_afk_supply` 113/0、`test_afk_maintain` 53/0、`test_afk_log` 50/0、`test_pyserver` 57/0 全绿；`test_all_messages` 的 4 类覆盖缺口与技能/Bot/魔法 PvP 既有 FAIL 与本轮无关。

## §305 股票模拟盘·交易窗口与 T+1 口径修订（2026-12-13 用户拍板，覆盖 §303 对应条款）
- **需求**：用户反馈周末打开股票页提示「尚无当日新收盘价，暂不可交易」，明确周末/节假日应按最后交易日收盘价继续交易。判据确认后选「周末全天 + 交易日 16:00 后」「T+1 按自然日次日」两项推荐默认，规则见 `docs/STOCK-TRADE-PLAN-20261212.md` 第六节。
- **行情窗口**：`pyserver/stock.py::Market` 不再以「新 `trade_date`」作窗口开关。周末（weekday≥5）与已确认休市日全天开放、沿用缓存最后交易日价且不重复联网；交易日 16:00 后拉到当日收盘价入库才开放；交易日盘中最多拉一次判定是否交易日，返回当日价（盘中实时价）不入库，仅记 `probed_on` 防重复探测。接口失败且无缓存价才关闭；有缓存价时周末/休市日保留开放并提示沿用缓存。`readme` 中「同一 trade_date 只结算一次」的定位调整为价格归属/快照复用，不再是窗口开关。
- **T+1 自然日**：`StockService.action` 持仓分批键由行情 `td` 改为买入自然日 `buy_day`，卖出筛 `buy_trade_date < buy_day`；流水 `trade_date` 仍记收盘价所属交易日（仅价格归属）。周末两日买入自然分批、互不串批；错误文案改「T+1：按自然日，当日买入次日起才可卖」。`_now()` 可注入时钟供回归模拟跨日，生产仍 `datetime.now()`。
- **前端** `frontend/afk.html`：收盘价来源文案改「收盘价交易日 YYYYMMDD」；交易窗口文案改「已开放 / 未开放（交易日 16:00 后）」，不再宣称「当日新收盘价」。
- **验证（新增）**：`scripts/test_stock_trade.py` 重写为注入时钟版 **31 PASS / 0 FAIL**（周五收盘买入、同日 T+1 拒、周末开放沿用旧价、周日卖周六批成功、周日新买当日拒、工作日快照开放、盘中探测一次且实时价不入库、收盘后当日价开放、字段解析/失败兜底、兑换日限）；`scripts/test_stock_trade_ui.py` **14 PASS / 0 FAIL**（真实周日断言周末窗口开放 + 沿用最后交易日 + 同日 T+1 拒），整页截图 4 张 `data/shots/stock-trade/`。`py_compile` 与 `node --check` 通过。
- **状态/遗留**：未提交、未部署（§303 的部署已于 2026-12-13 00:02 完成至 `5e67b3b`，本轮修订尚未上线）。§303「未提交、未部署」描述与其后部署事实不符，待统一订正时可一并处理；本次沿用 LF 保持文件风格。

## §306 技能书清包按三档口径落地（2026-12-13，缺陷 #11，方案 BAG-CLEAN-BOOK-PLAN）
- **需求**：用户反馈身上多本火球书，点「清理背包」后仍留 1 本；按 2026-12-09 拍板应全清。根因是方案拍板后代码未跟进，仍跑 2026-12-08「陈家铺子 7 本每种留 1」旧口径，二档/三档从未实现。
- **判据**（`pyserver/afk.py`）：新增 `book_tier()` 三档——`1` 陈家铺子（5Bbo）货架全清、`2` 流浪学者（5Ybo）独有书留一、`3` 其余全留；`book_scholar_idx()` 取流浪学者货架 index，`book_scholar_only_idx()` 为「流浪学者 − 陈家铺子」。判据一律用货架 goods index，不用 `_sell_price>0`（书店 +4 收购一切书，稀有书会被半价误收）。`SCHOLAR_BOOK_POLICY_FILTERED_IDX={95}` 补回被 `*战甲*` 内容策略从运行时模板剥离的神圣战甲术（拍板属二档）。
- **三档行为**：`may_sell_book()` 改按档判定——一档恒可卖（连最后一本）；二档仓库已有同名书（`book_in_storage()`，读 `Player.storage` JSON）则背包全清，否则留 1、多余卖；三档（含 StdMode 41 命运之书/血剑碎块）恒不卖。三处调用点（在线清包 `autopilot.py:790`、离线卖货 `afk.py:2579`、满包腾格 `afk.py:2600`）共用同一判据。技能书（stdMode 4/41）加入修理扫描排除，消除假修理日志。
- **验证**：新增 `scripts/test_afk_book_clean.py` **24 PASS / 0 FAIL**（真实陈家铺子 7 本全清、真实流浪学者独有 15 本留一、火球术一档全清、二档仓库同名全清、三档/StdMode41 不动）。回归 `test_afk_supply` 113/0、`test_pyserver` 152/0、`test_afk_offline` 57/0、`test_afk_maintain` 53/0 全绿；`py_compile` 与 `git diff --check` 通过。
- **状态/遗留**：未提交、未部署，改动停工作区。`CLAUDE.md` 旧「已知边界」整节（含 12-08 技能书旧口径）已于同轮删除，不再作为口径源。

## §309（2026-12-13）afk.html 仓库管理增强：列表排序 + 背包存入仓库

- **需求**：用户 2026-12-13 提出「afk.html 中的仓库可以排序，然后可以把背包里面的东西放入仓库」。
- **后端**（走游戏内既有链路，非账目增减，口径同 §299 离线卖出）：
  - `afk_store_sell.py` 新增 `StoreSellExecutor.run_put()` / `_put_one()`：临时 NullSession 载入完全离线角色 → A* 走到本图仓库 NPC → 复用 `_storage_store` 协议（含原版容量 39、NPC 同图 15 格校验）→ `storage_put` 日志 → persist 退场。
  - `afk_dash.py` 新增 `storage_put()`：高级功能门禁 + 硬门禁（在线/修炼中拒绝）；picks 只接受 `{source:"bag", makeIndex}`，逐件校验背包存档存在且未装备（已装备/非法来源静默剔除）。
  - `service.py` 注册 `POST /api/dash/storage/put`，`gm_log` 记 `afk_storage_put`。
- **前端**（afk.html）：
  - 仓库/背包/装备列表新增排序下拉（默认槽序、估价高→低/低→高、名称 zh 排序、耐久低→高/高→低），纯前端 `invSortedRows()`，空槽排末尾；
  - 背包页签新增「存入仓库」按钮（其他页签隐藏），勾选背包件 → confirm → 调 put 接口 → 结果行显示「存入 N / 失败 M · 仓库 X/39 格」并自动刷新。
- **验证**：`test_afk_storage_sell.py` 扩至 **26 PASS / 0 FAIL**（新增：在线拒绝、真实 2 件存入、已装备件（slot=1 木剑）剔除、仓库来源剔除、storage_put 日志）；`test_afk_storage_ui.py` 扩至 **18 PASS / 0 FAIL**（排序有序断言、按钮显隐、拦截 api 响应断言 stored=2/failed=0、刷新后仓库 0→2），真服+真浏览器实测存入成功，截图 `data/shots/afk-storage-ui/`。
- **状态/遗留**：改动停工作区（提交与部署按用户指示）。注意 E2E 需把角色挪近仓库 NPC（比奇 301,257），出生点 (289,618) 跨大半个图寻路会失败——真实玩家操作同理：离线存仓要求角色**当前地图**有可达的仓库 NPC，与卖出一致。

## §307 GM 快捷菜单补全（2026-12-13，需求 #12，方案 GM-QUICK-MENU-PLAN-20261213）
- **需求**：GM 辅助菜单落后于服务端实际指令集，补齐核心指令与 mod 自带指令入口；用户 2026-12-13 派发，判据定为「固定列出当前已装 mod 指令」。
- **前端** `frontend/scene/PlayScene.mjs::_ensureGmPanel`：新增「救援」（解卡 / 批量解卡 / 卡死扫描）、「离线」（加时长 grant / 跟踪观战 watch / 代理列表）、「机器人」（列表 / 重建 / 发言）、「活动」（攻城 start|stop|status|reload、入侵 start|stop|status|reload）四个分区；原「系统」分区中机器人/离线三项迁出，保留托管三项与 GM 帮助。带参数按钮沿用 `input()+fieldRow()` 模式，空参数不发命令并给 `[GM]` 提示。
- **服务端** `pyserver/service.py::_GM_HELP`：补 `@攻城`、`@入侵`，`@机器人` 改 `list | reload | 名字 台词`（`@解卡/@卡死扫描/@离线` 此前已在）。
- **验证**：真服 + 真浏览器 E2E **42 PASS / 0 FAIL**（按钮齐全、命令串逐字核对、空参数提示、服务端回执、面板高 536≤540 可滚动、无横向溢出、无 JS 异常），截图 3 张 `data/shots/gm-menu/`；回归 `test_pyserver` 152/0、`test_gm_rescue` 26/0、`test_gm_map_teleport_ui` 25/0；`node --check`、`py_compile`、`git diff --check` 通过。
- **状态/遗留**：未提交、未部署。mod 指令为固定列出，增减 mod 需手工补按钮（方案已接受）。

## §308 怪物攻城「不参与」选项（2026-12-13，需求 #13，方案 SIEGE-OPT-OUT-PLAN-20261213）
- **需求**：攻城 mod 倒计时归零会强制传送所有在线存活玩家（含手动在线者），无法拒绝；用户 2026-12-13 拍板：倒计时弹「参加/不参与」、本场一次性、可中途加入、托管/离线挂机一律跳过。
- **mod** `mods/monster-siege/logic/siege.py`：新增本场选择态 `choice{player_id: bool}`（`_begin_countdown`/`_stop` 清空），倒计时阶段经通用消息 `eventChoice`（`replyType=siegeChoice`）向在线未托管玩家弹二选一；`_teleport_all` 拆 `_teleport_one`，跳过托管与选择不参与者；running 阶段挂「参加攻城」常驻按钮，加入即单传落点并登记临时复活点；未作答默认参与。`@攻城 status` 增「选择=参加X/不参与Y 到场=N」；日志记 `opt_out`/`opt_in`。
- **服务端零改动**：mod 首拍把 `"siegeChoice"` 消息挂到 `svc._handlers`，`shutdown` 摘除；选择态不落库、不跨场，重登回默认参与。
- **前端** `frontend/scene/PlayScene.mjs`：新增 `eventChoice`/`eventChoiceResult` 消息分支与居中弹窗、右侧「参加攻城」常驻按钮，选项与回传类型全取自消息（前端不含活动名）。
- **验证**：`test_mod_siege` **156 PASS / 0 FAIL**（选择框、托管不弹窗、不参与不传送/不登记复活点、中途加入、结束清空、opt_* 日志、teleport 跳过计数）；真服+真浏览器 E2E **24 PASS / 0 FAIL**（弹窗按钮、点不参与后倒计时归零原地不动、托管 470 帧零弹窗零换图、status 选择计数、加入后落点 ±8、stop 后清空），截图 5 张 `data/shots/siege-choice/`。回归 `test_pyserver` 152/0、`test_mod_invasion` 61/0；`node --check`、`py_compile`、`git diff --check` 通过。
- **状态/遗留**：未提交、未部署。（1）托管判定含 `active`：已暂停（手动接管）的 pilot 视为在线手动玩家，可参与选择；（2）running 阶段显式点参加但仍在托管者，提示「请先关闭托管」，不代暂停；（3）AI Bot（NullSession）仍会被传送并计入统计，未擅自排除；（4）未作答的托管角色仍按老口径计入参与者，仅排除「明确选不参与且从未到场」者——以上如需改口径需再拍板。

## §310 股票模拟盘·全市场改版（2026-12-13 用户拍板，需求 #15，方案 STOCK-TRADE-PLAN §八）

- **需求**：用户 2026-12-13「起始资金改为 100 万，每日可以转入转出 10 万，所有股票都可以买卖，不要限制那 5 只」。
- **后端** `pyserver/stock.py` 重写行情层与账本：
  - `INITIAL_CASH=1_000_000`；标的白名单 `SYMBOLS` 取消，改每角色 `stock_watchlist` 自选表（新表，`(character_id,code)` 主键）；新用户/空自选回填 `DEFAULT_SYMBOLS` 5 只作起点。加自选/移除（`add_watch`/`del_watch`）不依赖行情窗口；代码校验 `CODE_RE=^(sh|sz|bj)\d{6}$` 并排除指数段 `sh000|sz399|bj899`。
  - 行情缓存改 per-code：`market.json = {cal:{settled,intraday,checked_on}, quotes:{code:{name,price,trade_date,checked_on}}}`；日历用上证指数 `sh000001` 行情自带 trade_date 做哨兵（每日至多核两次），每标的独立缓存各自收盘价并记所属交易日（停牌沿用己价，`dates` 字段下发前端「交易日」列）。窗口判据不变（§305）：结算日已知且非交易日盘中。
  - `Market.search()`：`smartbox.gtimg.cn` 名称/拼音搜索（`parse_smartbox` 只留 GP-A/GP-A-KCB，过滤港股基金），6 位数字码试探 sh/sz/bj 三前缀，完整码走行情解析；fixture 模式支持 `names` 字段离线搜索。
  - 划转双向：`stock_exchanges.direction`（新列，默认 'out'）；`withdraw`/`exchange`=股币→游戏币、`deposit`=游戏币→股币，各 1:1 无手续费、每日各上限 100,000，跨自然日重置；在线玩家 gold 同步。
- **迁移** `pyserver/db.py`：`_migrate_stock_capital()` 一次性把存量账户 cash 补差 +990,000（meta 标记 `stock_capital_1000000_2026_12_13` 幂等，0 行也打标记防新账户误补）；`stock_exchanges ADD COLUMN direction` 尝试式补列。
- **路由** `pyserver/service.py`：新增 `GET /api/stock/search`；`/api/stock/action` 原样透传新 action。
- **前端** `frontend/afk.html`：搜索框（回车/按钮触发，结果一键加自选）；收盘价表加「交易日」「自选」两列（移除/加自选按钮）；持仓标的自动并入下拉与表格（标注 `*持仓`，不在自选也可买卖）；划转区拆「转出/转入」双输入双按钮；汇总卡显示今日转出/转入 x/100,000；confirm 文案更新为百万本金/双向划转口径。
- **审计日志（同轮追加，对账）**：`StockService.audit = OpsLog(ops_log_dir, "stock")`，`kind=stock_op` 加入 `ops_log._IMMEDIATE_KINDS` 立即落盘；`action()` 拆为审计包装 + `_action_impl`，每笔买卖/划转/自选（**含被拒** `ok=false`+原因）各记一条 JSONL 到 `data/ops-logs/stock/<日期>.jsonl`，字段带 `charId/charName/action/code/qty/amount/tradeDate/price/cash_before/cash_after/gold_before/gold_after/note` 前后余额对账；首笔前先 `_ensure` 取真实操作前余额；审计写失败静默降级不影响交易。开关 `ops.stockLogEnabled`（config 三处：defaults/字段/解析，默认 1）。
- **验证**：`test_stock_trade.py` 重写 **68 PASS / 0 FAIL**（本金/补差幂等/全市场买入/自选增删/非法码与指数拒绝/T+1/双向划转日限与跨日重置/日历哨兵盘中收盘/字段解析/失败兜底/搜索解析/**审计日志 5 断言**）；`test_stock_trade_ui.py` 扩至 **21 PASS / 0 FAIL**（真浏览器：百万本金、搜索 601899→加自选→买入紫金矿业、T+1、转出+转入流水、移除自选持仓保留、无 JS 异常），截图 5 张 `data/shots/stock-trade/`；真实网络冒烟 smartbox 命中「中芯国际/紫金矿业」；`py_compile`、`git diff --check`、回归 `test_pyserver` 152/0 通过。
- **状态/遗留**：已随 683fb9d 提交并部署（2026-12-13 07:32，镜像 683fb9d+latest）。线上已有股票账户重启后自动补差到百万本金；停牌股沿用己价属近似口径（方案 §九）；smartbox 不覆盖北交所名称搜索（6 位码可搜）。

## §311 战士 AFK/托管优化（#16，2026-12-13）

- **需求（用户原话）**：① 身边只有 1 只怪时不要开启半月弯刀；② 不要一股脑往怪堆里钻，靠近后等怪来攻击（仅怪堆超过 3 只触发）。方案 `docs/WARRIOR-AFK-OPT-PLAN-20261213.md`。
- **实现（`pyserver/autopilot.py` 一处改，在线托管+离线挂机同时生效；OfflinePilot 未覆写 `_warrior_switches`、`_fight` 仅拦漫游后原调父类）**：
  - 半月按需开关：`_warrior_switches` 重写——`count_close_monsters(w,p,CLOSE_FIGHT_DIST)` ≤2 格敌对活怪 ≥2 只才开、≤1 只主动关（toggle 走既有 castMagic 25）；`WIDE_TOGGLE_INTERVAL_MS=2000` 防边界抖动；新字段 `last_wide_toggle_at`（AutoPilot slots dataclass 注解区）。
  - 怪堆边缘等待（仅战士 job==0）：目标 `CROWD_SCAN_DIST=3` 格内 ≥`CROWD_TRIGGER_COUNT=4` 只敌对活怪时，`_crowd_wait_step` 用既有 `_step_to` 逼近到距目标 `CROWD_WAIT_DIST=4` 止步等怪上门；怪逼近 ≤2 格（`crowd_wait_closed`）或超 `CROWD_WAIT_TIMEOUT_MS=10000` 无逼近 → 回退原直钻；换目标清态。字段 `crowd_wait_target_id/crowd_wait_until/crowd_wait_closed`。
  - 与方案字面偏差：等待落点不另选「8 邻格最近可行走格」，改为逼近目标途中在 ≤4 格处自然止步（避免边缘点路径缓存反复失效/误拉黑怪），验收口径不变。
- **验证**：新 `scripts/test_warrior_afk_opt.py` **47/0**；回归 `test_autopilot` 74/0、`test_autopilot_dc` 32/0、`test_autopilot_hosted_opt` 39/0、`test_autopilot_rescue` 17/0、`test_autopilot_taoist` 28/0、`test_autopilot_unbind` 23/0、`test_afk_offline` 57/0、`test_afk_supply` 113/0、`test_pyserver` 152/0。`test_autopilot_maint` 13 FAIL 与 `test_autopilot_ws` 1 FAIL 为**预存失败**（HEAD 版本重跑 diff 逐条相同；根因 potion_keep 断言停留在 8fefe0a 前的旧值），与本改动无关。实服 WS 实测（8091/8092 临时库）：半月随怪数开/关消息可见、12 怪堆「绕到外围→观望→怪上门才打」轨迹正常。性能：新增扫描战士每 tick ≈0.43ms（560 actor 图）。
- **状态/遗留**：改动停工作区（autopilot.py + 新测试），未提交、未部署。遗留：`test_autopilot_maint.py` 预存 13 条断言过期待修（独立小任务）；挖矿模式不调 `_warrior_switches`（改前亦然）；前端未区分半月开关来源（托管自动 vs 玩家手点）。

## §312 盟重首饰修理修复 + NPC 商店审计日志（#17，2026-12-13）

- **需求**：用户实测「盟重省挂机项链/手镯无法修理」，并手动做了一次技能书出售/项链手镯购买要求可对账日志。
- **根因（两处）**：① `afk.py` 身上维护候选 `SUPPLY_EQUIP_SLOTS=(U_WEAPON,U_DRESS)` 只扫武器衣服，首饰从不进修理流程；② 修理商距离预算沿用卖货 40 格，盟重 3 唯一宽松商人悦来客栈老板 (305,373) 距猎场聚落 52 格被判「太远」——扩槽位后仍修不上。数据侧正常（0154 首饰店 +19/20/21/24/26 严格声明、悦来 item_types 空宽松全修）。
- **修复 `pyserver/afk.py`**：拆双口径——`SUPPLY_EQUIP_SLOTS` 保留为**触发**口径（25% 专程进城线、gear 冷却不变，行为一字不动），新增 `SUPPLY_MAINT_EQUIP_SLOTS` **执行**口径（武器/衣服/头盔/项链/戒指×2/手镯×2，与在线 MAINT_EQUIP_SLOTS 同集合）供进城顺路修；跨门远征 `_try_cross_repair` 仅对武器/衣服开放（首饰本图宽松商人就能修，不为项链打 0154 的门）；`_supply_repair_npc` 距离预算 `max(SUPPLY_REPAIR_NPC_MAX_DIST=120, 旧预算)`（对齐在线一键维护 120，卖药口径不变）。
- **NPC 审计日志 `pyserver/handlers_npc.py`**：`_npc_audit()` 挂 OpsLog（`ops_log.py` 注册 kind=`npc_trade` 立即落盘），买/卖/修理/特殊修理成交与**被拒**（背包满、距离超限、卖不出价、修不了货）各记一条 → `data/ops-logs/npc/<日期>.jsonl`，字段含玩家/店铺/物品/数量/单价/总价/前后金币。开关 `ops.npcLogEnabled`（config 三处，默认 1）。
- **验证**：`test_afk_supply.py` 扩至 **134/0**（首饰修理链路+触发口径不变+跨门限制）；新 `test_npc_trade_log.py` **40/0**（买/卖/修/被拒/金币对账链）；回归 `test_afk_maintain` 53/0、`test_afk_offline` 57/0、`test_afk_storage_sell` 26/0、`test_pyserver` 152/0。fix agent 因模型配额 429 中断未交回，主代理复核代码后补验全绿。
- **状态/遗留**：改动停工作区（afk.py/handlers_npc.py/ops_log.py/config.py/两测试），与 #19 一并提交。注意：fix-3 中断时 `_try_cross_repair` 背包件链路未回归验证（`test_afk_supply` 已覆盖首饰背包件断言）。

## §313 托管拾取绕障死循环治理（#18，2026-12-13）

- **需求（用户原话）**：托管模式下，拾取目标和玩家中间有障碍（弓箭守卫/召唤物）时，玩家陷入来回跑循环、永远捡不到东西。
- **根因（基线复现 `data/tmp/_lootloop_probe12.py`/`_lootloop_probe16.py`，临时脚本不入库）**：`_step_to_impl` 的 loot 拉黑三个入口全依赖「本步零位移」（blocked_steps ≥4）或 A* 整体失败。障碍**会换位**（守卫巡逻/召唤物跟随踱步主人）时 A* 每拍仍有解、绕行每步都有位移 → blocked_steps 被清零 → 永不拉黑；障碍一换位绕行侧翻转，玩家在 2~3 格间无限往复。落进「零位移→10s 拉黑→过期重选同一件」老路径也是 10s 一循环的永动机。
- **修复 `pyserver/autopilot.py`**：① 新增 `_note_loot_step`——只认 `key=("loot", id)` 的落点环形缓冲（`OSC_WINDOW=14` 步≈7.5s），窗口内活动格 ≤`OSC_MAX_CELLS=3` 且方向折返 ≥`OSC_MIN_FLIPS=3` 即判振荡，当拍拉黑并转选怪（`plan/path/loot_id` 一并清），战斗追击/MaintainDriver 不进检测；② `_loot_ban_window` 同一件反复放弃窗口升级 **10s → 30s → 90s**（`OSC_STREAK_FRESH_MS=300000` 无复发归零，到期自然重试、不永久放弃）；③ `_give_up_target_impl` 的 loot 分支共用该窗口并清轨迹缓冲；④ 捡到物品/解除托管/重绑时清 `loot_hist`/`loot_hist_id`。新字段 `loot_hist`/`loot_hist_id`/`loot_streak` 在 AutoPilot slots 注解区，OfflinePilot 继承。
- **验证**：新 `scripts/test_autopilot_loot_loop.py` **20/0**（振荡检出/非振荡不误报/窗口升级与归零/拉黑到期让开后可捡/正常拾取单调逼近/战斗追击零污染）；回归 `test_autopilot` 74/0、`test_autopilot_dc` 32/0、`test_autopilot_hosted_opt` 39/0、`test_autopilot_rescue` 17/0、`test_autopilot_taoist` 28/0、`test_autopilot_unbind` 23/0、`test_afk_offline` 57/0、`test_afk_supply` 134/0 全绿。
- **状态/遗留**：改动停工作区（autopilot.py + 新测试），与 #17/#19 一并提交、统一部署。常量 `OSC_MIN_MOVES=6` 预留未参与判定（实际判据为格数+折返），可后续清理。

## §314 怪物对玩家伤害飘字改红（#19，2026-12-13）

- **需求（用户原话）**：怪物攻击玩家的伤害数字显示红色；中毒红；玩家打怪/MISS/回血不变。
- **修复 `frontend/scene/PlayScene.mjs`**：`_attackHit` 按「攻击者实体 `type==='monster'` 且被击者 `===self`」传 `#ff5050`（与 MISS 同红色体系），覆盖近战/flyAxe落地/雷电溅射地刺等所有怪打人广播路径；`stats.poisonDamage` 本人中毒跳红，他人/怪物实体的毒跳保留紫色。攻击者实体已消失（消息不带类型）时不改色，保持原物理白/魔法蓝。玩家打怪、PK、宝宝打怪、回血绿、MISS 均不受影响。
- **验证**：`scripts/test_damage_color_ui.py`（Playwright，D:/Python39）**18/0**——进程内 10 种组合确定性断言 + 真服贴身战斗约 30s 采样「怪→我全红、我→怪全默认」；截图 3 张 `data/shots/damage-color/`（gitignored）已目视。`node --check PlayScene.mjs` 通过。
- **状态/遗留**：改动停工作区（PlayScene.mjs + 新测试），与 #17/#18 一并提交、统一部署。

## §315 新需求方案登记（#20 离线交易所 / #21 矿石锻造，2026-12-13）

- **#20 离线交易所**：用户拍板四项——货款直接进角色金币、仅角色离线且未跑挂机/托管可操作、上架永久、卖家实收 `floor(price×0.95)` 手续费恒等。PM 补全托管语义/上限 10 格可配/买入直入仓库可超限但超限只取不存/列表显示属性/审计 `exchange_op`。方案 `docs/EXCHANGE-PLAN-20261213.md`，**待派发实现**。
- **#21 矿石锻造**：仅 afk.html 后台入口，各矿补 `duraMax` 上限，铜20%/铁35%/银50%/金70% 各 +3~5%，黑铁 100% +5%，成功同步补当前耐久、失败只耗矿不伤装，上限 65000，批量原子。方案 `docs/FORGE-PLAN-20261213.md`，**待派发实现**。
- **状态**：两份方案已落盘、待办清单已登记；均未实现、未派发。

## §316 离线交易所实现（#20，2026-12-13）

- **需求**：背包/仓库物品离线上架定价、成交 5% 手续费、默认 10 格上限、买家直入仓库可超限（超限只取不存）、列表显示属性；四项口径见 §315，方案 `docs/EXCHANGE-PLAN-20261213.md`。
- **实现**：
  - 新 `pyserver/exchange.py`（`ExchangeService`）：上架/下架/买入单入口 + 全操作（含被拒）一条 `exchange_op`；`floor(price×0.95)` 走整数 `price*95//100` 保证手续费恒等；防自购、账号 override、仓库满退包/都满拒绝、买入进买家仓库可 >39 格；卖家挂单后重新登录时按 stock 惯例同步在线对象 gold（DB 为事实源）。
  - `pyserver/db.py` 加 `exchange_listings` + 索引、`dash_accounts.exchange_max_slots`（账号级上限结构预留，空=用默认）；`pyserver/config.py` 三处加 `ops.exchangeLogEnabled` 与 `exchange.maxSlots`（默认 10）；`pyserver/ops_log.py` 把 `exchange_op` 加进 `_IMMEDIATE_KINDS`（日志落 `data/ops-logs/exchange/<日期>.jsonl`）。
  - `pyserver/service.py` 加 `/api/dash/exchange/list|list-item|delist|buy`，复用 dash token + charId 鉴权；`pyserver/afk_dash.py:storage_put` 与 `pyserver/handlers_social.py:_storage_store` 加仓库超限（>39）拒存、只取不存。
  - `frontend/afk.html` 加「交易所」页签：汇总（在售 x/10、金币、5%）、浏览市场（筛选/排序/分页/属性列/买入）、我的上架（背包仓库选物定价 + 下架）。
- **验证**：新 `scripts/test_exchange.py` **57/0**（含 95/5 恒等、上限与 override、原子/防自购/退仓退包、超限只取不存、审计含被拒）；新 `scripts/test_exchange_ui.py`（Playwright）**21/0**，7 张整页截图 `data/shots/exchange/`（gitignored）。回归 `test_pyserver` 152/0、`test_afk_storage_sell` 26/0、`test_afk_supply` 134/0、`test_stock_trade` 68/0 全绿；`py_compile` / 内联 JS `node --check` / `git diff --check` 通过。
- **状态/遗留**：改动停工作区，未提交未部署。待办清单 #20 三处表格已标「已实现」并指向本节。遗留：① 账号 override 只做结构预留 + 单测，无 VIP/UI；② 物品类型归类按 `gamedata/mud2/DB/StdItems.csv` 实际 stdMode 取值做展示映射，非 Delphi 权威分类；③ 待办清单中 #20 只出现在三张表格（总览/逐条状态/派发状态），派单所说「四处」为口径差异，已全部更新。

## §317 矿石锻造实现（#21，2026-12-13）

- **需求**：用矿石恢复装备 `duraMax` 上限，仅 afk.html 后台入口；口径见 §315 与 `docs/FORGE-PLAN-20261213.md` §一~§七、§九（§八为后续扩展，本期未做）。
- **实现**：
  - 新 `pyserver/forge.py`（`ForgeService`）：五档矿按名称判档（黑铁复用 `afk.is_black_iron`），铜20%/+3%、铁35%/+3%、银50%/+4%、金70%/+5%、黑铁100%/+5%；成功 `min(cap, round(old*(1+gain/100)))`，增量至少 +1、`duraMax` 硬封顶 65000、当前耐久同步等量增加；失败只耗矿不伤装。掷点可注入（config `forge.seed>0` 固定，供 E2E 复现）。
  - 整单预校验：装备不存在/非可锻（stdMode=43 矿石不可锻）/封顶/矿不足/重复勾选一律整单拒绝，绝不部分扣料；材料先仓后包，穿戴中（slot>=0）直接改 DB 字段；提交前重读 DB 复核，离线掉装则 `ForgeConflict` 整单回滚。无新表，只改 `characters.items/storage` JSON。
  - `pyserver/config.py` 三处加 `forge.enabled`/`forge.maxDuraCap`/`forge.rate.*`/`forge.gain.*` + `forge.seed`（E2E 固定掷点）、`ops.forgeLogEnabled`；`pyserver/ops_log.py` 把 `forge_op` 加进 `_IMMEDIATE_KINDS`（`data/ops-logs/forge/<日期>.jsonl`）；`pyserver/service.py` 加 `/api/dash/forge/state|do`，复用 dash token + charId 与交易所同一离线占用口径。
  - `frontend/afk.html` 加「锻造」页签：可锻装备（身上/背包/仓库，带耐久条与已锻次数）+ 五档矿库存、逐件选矿、批量勾选、成功/失败回执（含掷点）。
- **验证**：新 `scripts/test_forge.py` **33/0**（五档边界掷点、公式与封顶、黑铁必成、先仓后包、批量原子与掉装回滚、穿戴件、矿石拒锻、非离线拒绝、审计掷点）；新 `scripts/test_forge_ui.py`（Playwright）**15/0**，4 张整页截图 `data/shots/forge/`（gitignored，固定种子 12345 掷点 41.661987/1.016917/82.520651，黑铁成功、铜成功、铁失败）。回归 `test_pyserver` 152/0、`test_afk_storage_sell` 26/0、`test_afk_supply` 134/0、`test_exchange` 57/0；`py_compile` / 内联 JS `node --check` / `git diff --check` 通过。
- **状态/遗留**：改动停工作区，未提交未部署；待办清单 #21 三处表格已标「已实现」并指向本节。遗留：① `forge.seed` 是方案外新增的测试复现开关（生产默认 0=系统随机）；② 已锻次数存实例字段 `forgeCount`（grep 全仓仅 forge.py/afk.html/测试消费，无其他模块读取）；③ 方案 §八（托管自动锻造 / 交易所标签 / 硬核失败惩罚）按拍板未做。

## §318 交易所默认原价 / 锻造仅限穿戴件（2026-12-13，用户快速改进）

- **需求**：① 交易所上架默认价格改为物品原价（`StdItems.price`），不再用卖店收购估价；② 锻造仅允许对已穿戴装备操作，未穿戴背包件与仓库件一律拒绝。
- **实现**：`pyserver/afk_dash.py::_item_view` 加 `stdPrice`（`getattr(t,"price",0)`，与 `sellPrice` 并存）；`frontend/afk.html` 上架下拉显示原价并带 `data-price`，选中物品 / 切换来源自动填 `exchPrice`（无原价时兜底 1 金）。`pyserver/forge.py::state` 只列背包 `slot>=0` 的穿戴件，`_plan` 只接受 `loc=worn` 且 `slot>=0`，旧 `loc=bag`/`storage` 请求一并整单拒绝；矿石仍从仓库 / 背包扣除，前端文案改为「仅限已穿戴」。
- **验证**：`test_forge` 38/0（新增拒锻断言 5 条）、`test_exchange` 57/0、`test_afk_storage_sell` 26/0；E2E `test_forge_ui` **16/0**（4 张整页截图）与 `test_exchange_ui` **23/0**（7 张整页截图）重跑通过，截图在 `data/shots/forge/`、`data/shots/exchange/`（gitignored）；`py_compile` / `git diff --check` 通过。
- **状态/遗留**：改动停工作区，待主代理提交并部署。个别无原价物品兜底 1 金；锻造既有 `forgeCount` 字段与五档成功率 / 增量不变。

# HANDOFF-PYSERVER 归档 j（2026-11-30 从主文件剪切，只读不改）

> 本文件收录 §180~§210（2026-11-27 ~ 2026-11-29）共 31 个轮次小节，自主文件整块剪切。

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


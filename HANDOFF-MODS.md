# jootm2 mod 系统交接文档

> **最后更新**：2026-12-07（§9 怪物攻城观感五件套、§10 通用事件通道「§10.6 mod 自带音频资产」、§11 外服入侵 mod；§11 已完成本地端到端实测并修复 3 个通用缺陷；用户授权线上启用 foreign-invasion，随本次镜像部署生效；两个 mod 均已支持自带 assets/ 音频）
> **定位**：mod 内容包系统的**唯一活文档**——结构契约、开关用法、号段、验证结论、待办都记这里。
> mod 相关轮次（§238 起）已随主文件瘦身归档至 `docs/handoff/archive-2026-12-a.md`（节号不变，只读归档性质）；两者冲突时以本文档为准。

## 1. 一句话状态

第一期已可用：`mods/<id>/` 内容包可开关（重启生效），服务端 gamedata 分层加载 + 前端 PNG 图集加载，
上层代码零改动；示例 mod `ddtl-sample`（2 怪 / 3 物品 / 1 商人 NPC）可一键重新生成并已活服实测。

## 2. 使用方法（机械步骤）

1. 生成示例 mod（产物 `mods/ddtl-sample/`，gitignored，不生成也可以自己手写一个）：
   ```bash
   node scripts/make_sample_mod.mjs        # 需要 ../jootm2-ddtl worktree（用其 node_modules 里的 sharp）
   ```
2. 开关：编辑 `mods/mods.json`（此文件**入库**，其余 mods/* 不入库）：
   ```json
   {"enabled": ["ddtl-sample"]}
   ```
3. 重启服务端 `python -m pyserver`，启动横幅出现 `[mods] enabled: ddtl-sample` 即生效。
4. 进游戏验证：出生点旁 3 格有 mod NPC **药师·老林**（黑衣新图集），出生点南偏东 ~16 格
   （约 298,632）有**角兽**群（appr 1000）；GM `@制造 小回血药 5` 看背包新图标。

关闭 = `mods.json` 改回 `{}` 重启，服务端数据与资源索引完全还原（已实测）。

## 3. 目录与格式契约

```
mods/
  mods.json                    {"enabled": ["<id>", ...]} 顺序=加载顺序，重启生效
  <id>/
    mod.json                   清单（见下）
    gamedata/                  与仓库 gamedata/ 同构，只放新增的行/文件
      mud2/DB/*.csv            只含新增物品/怪物行（带表头，UTF-8）
      Mir200/Envir/*.txt       MonGen / MonItems/ / MerChant / Market_Def/ 等
      Mir200/Map/*.map         mod 新地图
    Data/                      PNG 图集 + JSON 帧表：<库名>.json + <库名>.png
```

`mod.json`：

```json
{
  "id": "ddtl-sample", "name": "...", "version": "0.1.0",
  "images": {
    "mon_ddtl": {"a": "Data/mon_ddtl.json"},                  // 新图库 key
    "items":    {"a": "Data/items.json", "from": 10000}       // 续接原版库：looks>=10000 查图集
  },
  "monsters": {"1000": {"lib": "mon_ddtl", "offset": 0}},     // Appr → 图库 + 帧偏移
  "npcs":     {"200": {"lib": "npc_ddtl", "offset": 0}}
}
```

图集 JSON：`{"image": "<文件名>.png", "frames": {"<库内帧号>": [x, y, w, h, px, py]}}`
（格式取自 ddtl-legend 的 AtlasLib，**MIT, Copyright (c) 2026 林星 (linxing)**，atlas.mjs 顶部保留声明）。
帧号 = 原版库内帧号；mod 怪必须套现有动作表（MA14 每怪 440 帧、NPC MA50 32 帧），
`scripts/make_sample_mod.mjs` 里有排帧参照。

**两条硬规格（UI 按原尺寸绘制，超了会溢出/变形）：**

1. 背包/快捷栏物品图标 ≤ **32×29**（`items` 库；快捷栏格子 32×29 原始像素居中，背包 CSS 上限 34×30）。
2. 怪物/NPC 各动作的画幅要一致——GPT 出图常见「攻击帧整体缩小」，生成脚本已做归一（见轮次 §2），自绘 mod 走同一脚本打包即可。

## 4. 号段（用户 2026-12-01 授权自定，占用了就不要再用原版语义）

| 资源 | mod 号段 | 本体现状 |
|---|---|---|
| 怪物 Appr | ≥ 1000 | 最大 903（沙巴克城墙） |
| NPC Appr | ≥ 200 | 最大 45 |
| 物品 Looks | ≥ 10000 | 地面/背包图标索引 |

外观解析在 `frontend/actor/actorData.mjs`：`getMonImgLib/getMonOffset/getNpcOffset`
先查 resources.json 的 `looks` 表，未命中走原版公式——原版号永远不受影响。

## 5. 实现落点（改哪些文件，做二期前必读）

- `pyserver/mods.py`：ModSet/Mod/layered_csv/内容指纹（`Mod.version()` 只喂 `?v=` URL，
  **不得并入全局 asset-version**——那个一变客户端清空全部 WIL 持久缓存）。
- 服务端分层接入点（均已收口，新增加载点照抄同款）：`db._import_csv`（CSV）、
  `gamedata.parse_map_info/parse_mon_gen/parse_mini_map/map_file_path/read_map/
  scan_available_maps/map_size`、`world_extra.load_drop_tables/load_npc_spawns`、
  `npc_script.load_script`（多了 `sub` 参数：mod 的 `name.txt` 优先于本体 `name-map.txt`）。
- 资源索引：`gamedata.generate_resources_index(root, mods)` 并图集/地图/外观表；
  路由 `/resources/mods/<id>/...`（net.py，复用 `_serve_file` 穿越防护）。
- 前端：`frontend/gfx/atlas.mjs`（AtlasLib，接口与 WIL 同构含 loadIndex/prefetch）、
  `Images.mjs getLib` 按 `urls.atlas` 分支、`resource.mjs`（imageUrls/modLooks）、
  `actorData.mjs`（号段查表）。

## 6. 已验证（2026-12-01，勿重复排查）

- 离线回归 `scripts/test_pyserver.py` `[9] mod 系统` 21 断言，全量 149 PASS / 0 FAIL。
- 活服 + Playwright `data/mod_e2e_probe.py` 16/16：图集真像素、续接库双向、
  号段注入与原版不受影响、toDataURL、场景见 mod 怪/NPC、背包 mod 图标（截图 data/mod-*.png）。
- 关 mod 全量还原：索引/CSV/掉落/NPC 数与无 mod 完全一致。
- `test_all_messages --live` 的 3+4 条失败（技能修炼、afk/onlineList/queryUserState/tokenLogin
  未覆盖）为**基线既有**，与本系统无关。

## 7. 已知边界与二期候选

1. mod 怪必须套现有动作表（MA14/MA50…），mod 自带动作表未做。
2. QuestDiary `#CALL` 子脚本未分层——mod NPC 脚本 #CALL mod 自己的子脚本会找不到。
3. 运行期热开关未做（改 mods.json 必须重启）。
4. 关 mod 后玩家背包/仓库遗留 mod 物品的表现未测（模板查不到走既有路径）。
5. 部署机制未定：`mods/` 不进镜像（类比 `resources/`），上线时需 scp/挂载方案；
   `gen_pack_manifest.py` / `warm_cf_cache.py` 对 mod 条目未逐脚本验证。
6. mod 美术版权与入库策略未拍板（当前 mods/ 内容不入 git，只入库 mods.json）。

## 8. 轮次记录

> **约定（mod 美术人工微调，2026-12-02 起生效）**：逐帧锚点微调只用入库独立工具
> `tools/mod_frame_editor.html`——Chrome/Edge 打开、选择 `mods/<id>` 目录、直接保存
> `Data/<lib>.json` 的 px/py（不动 PNG、不需要重跑打包）。图集 JSON 是唯一事实来源，
> **禁止再造生成器、导出中间修正文件之类第二套机制**。重跑 `mod_pack.mjs` 会从原始
> 美术重建图集、抹掉人工微调，所以微调必须在最后一次打包之后做。

- **§1 第一期（2026-12-01，1a2f4b6）**：全量落地 + 上述验证；详细根因与取舍见
  `docs/handoff/archive-2026-12-a.md` §238。示例 mod 生成脚本 `scripts/make_sample_mod.mjs`
  （幂等，可重跑覆盖；ddtl worktree 不在时会报缺 sharp）。
- **§2 首轮用户实测两处观感修复（2026-12-01）**：①「角兽攻击时变小」——GPT 原图攻击帧整体缩水 ~23%（宽高同比例，条带内还有一帧高举姿势顶着条带基准），`make_sample_mod.mjs` 双层归一：条带级（整体画幅偏小的条带按同方向 stand 内容高校正）+ 攻击按帧归一（`ref.normH`，锚点用该帧自己的脚底/中心，k 夹 [0.5,2]，die 倒地不归一）；实测攻击帧高 70~71 与 stand 一致、py 稳定 -44；遗留：高举武器那帧身体在框内仍偏小 ~15%，属原图姿势问题，用户接受不改。②「药水快捷栏偏大」——快捷栏 32×29 按**原始像素**居中（原版图标本就 ≤32×29），mod 图标 48px 溢出；用户拍板不改 PlayScene、从原材料下手：`items` 图标生成规格 48→**29**（对齐原版 UI 格子），dnitems 34 不变。**由此立规：mod 的背包图标必须 ≤32×29。**
- **§3 素材生产链路 + 第一个真实生图 mod「琛琛」（2026-12-02）**：scripts 三件套——`mod_pack_lib.mjs`（去底/取帧/排帧/图集/自检预览公共库）、`mod_split_sheet.mjs`（生图整图 → 动作横条，按内容行列识别）、`mod_pack.mjs`（按 pack.json 打包 NPC 循环/怪物 MA14/图标并整节改写 mod.json）；流程与提示词沉淀为 skill `.claude/skills/mir2-mod-asset/`。NPC 表演循环：mod.json 的 npcs 可带 stand 段（frame/ftime），前端对 mod NPC 一次播完整条循环，8 方向共用帧图集去重存储；并修掉第一期遗留 bug——mod NPC 图库 key 在 ActorSprite/PlayScene 4 处写死 `'npc'` 导致一直画原版 npc.wil 的帧，新增 `actorData.getNpcImgLib()`。琛琛（appr 210，跳绳/呼啦圈/拍球，54 帧循环）全链路活服实测通过。坑：①拆条依赖「行间格间有空白」，模型画格线或内容越格只能回退等分并报错退出码 1——不要改脚本迁就，按提示词验收清单重出图；②Playwright 取证精灵帧前必须 `lib.prefetch` 全部帧——精灵按需懒加载，只读 `sp._tex` 会漏一半；③生图原图存 `assets/`（gitignore，不入库），多张生成必须换输出目录——tuzi 脚本按运行内序号命名，同名直接覆盖。
- **§4 影子与对齐：多轮迭代收敛到「宣告常量 + 人工微调」（2026-12-02）**：最终路线＝影子由生图模型画进原图（实测原版影子是人物剪影朝画面右下的**斜投影**、调色板 18 号棋盘格网点，**不是椭圆**；提示词钉死暗绿 + 斜投影 + 逐格对齐段，见 prompts.md §1），锚点全用宣告常量——sheet.cell={size,ax,ay} 纯几何切片、actor.cell.mh 定缩放，px/py 全由常量算、零检测；量化 alpha 三档（<40 透明 / 40~180 影子档压 100 / >180 不透明）是半透明影子活过量化的关键，透明生图本体 alpha 封顶 254、背景残留 1~3 也归档正确。对齐残差由帧管理器人工微调兜底（见顶部**约定**）。**中途废弃路线与踩坑（勿回头）**：①程序合成影子（半透明椭圆）用户否决——效果差，且影子必须跟人分离（跳跃帧影留地面）；②模型会把影子画成中性灰，颜色判据吃不到 → 不透明影子混进本体框与底部锚带（影子比脚宽）→ 锚偏且逐帧抖动——影子颜色必须在提示词钉死，拆条保留漏网告警（底部带中性暗色像素过多即提示重出）；③锚点在 lanczos 缩放后的图上重测会把脚部连通段打碎、「最宽段」误判到贴地道具（系统性左偏 9~16px）——锚点检测只能在全分辨率条带做一次再线性携带；④逐帧脚底锚放大站姿宽窄/贴地道具的噪声（「左右晃更厉害」）——横向至少用整条恒定轴线，最终交给宣告常量 + 人工微调；⑤bboxOf 返回 cell 本地坐标，拿绝对格心对比会得出 -228/-468 这类逐格宽度的假偏差；⑥小个子 NPC 压脸：名字行是 HUD 固定线（原版风格格顶-17），targetH 用 84 对齐原版 NPC 即解，不改绘制代码；⑦画风突兀的解法是打包时量化到原版 256 色调色板（`quantizePalette`，palette:false 可关）。
- **§5 帧管理器 + 节奏对齐（2026-12-02）**：①自动对齐仍有少量偏差，人工微调工具与流程见顶部**约定**（`tools/mod_frame_editor.html` 直接读写图集 JSON，同步 loop 重复段与 8 方向，重读不叠加；Playwright 虚拟目录句柄实测同步与不叠加通过，用户已实测生效）。②用户反馈动作节奏过快，ftime 110→200 对齐原版 stand 节奏（actorData HA.stand ftime=200）：pack.json 已改，mod.json 因不可重打包（会抹掉人工微调）直接手改生效。
- **§6 v5 素材：头身比 + 影子修正，独立对照 mod（2026-12-02）**：用户游戏截图反馈 v4 两问题——头身比太大（偏 Q 版）、影子偏小且光源位置不对。提示词新增【头身比例】段（写实 6 岁儿童约 1:5.5，站立 200px 时头顶到下巴约 36px、禁止 Q 版/大头），影子段改量化描述（光源左上 45°、剪影朝右下斜投影、长≈身高一半约 100px、宽与剪影等宽），全文存 `data/_tuzi_p5.txt`（gitignored）。v5 出图实测两项均达标。**用户拍板：v4 保留、新建独立 mod 对照**——`mods/chenchen5/`（appr 211，名字「琛琛V5」，站 291,616 与 v4 的 290,616 相邻，ftime 200），已加入 mods.json enabled。离线回归 149/0。待用户进游戏对比两 NPC 观感后拍板用哪版。**第二轮：定妆图才是比例的根因（用户指出 v5 与 v4 几乎一样）**——图生图对参考图的服从远高于文字，旧定妆图本身头大（~1:4）、影子小，文字写 1:5.5 拉不回来；重走两步：①从原始照片重出定妆图（提示词写死 1:5.5 + 标准斜投影影子，绿底版 v6 作废，用户要求统一透明底 → v7 定妆图真透明）；②从新定妆图重出精灵表 v7/02.png，头身比 ~1:5、影子达标。chenchen5 已换 v7 素材重打包。**坑：定妆图必须与目标比例一致，只改文字提示词无效；且定妆图背景统一透明（绿底可能给轮廓带绿边/把影子往绿带）**。已知瑕疵：v7 跳绳行的绳画得很细很淡（几乎看不见），待用户权衡是否接受。提示词存 `data/_tuzi_p5_ding.txt`（绿底版）/`data/_tuzi_p6_ding.txt`（透明版）/`data/_tuzi_p5.txt`（精灵表版）。
- **§7 修正值唯一保存路径 + 游戏端自动应用 + 修图 API 修绳（2026-12-03，用户拍板推翻 §6 的「图集+修正值」双轨制）**：①**图集 JSON 永远保持打包基线，人工调整只存修正值**——帧管理器删掉「直接保存到图集」与「载入修正值」按钮，只剩「保存修正值」；打开 mod 自动加载 `Data/<库名>.fixes.json`（格式 `{version:1,lib,count,frames:{"图集绝对帧号":[dx,dy]}}`，8 方向全展开；`count`≠当前帧数即 loop 变过 → 拒绝应用并提示）。②游戏端 `atlas.mjs` loadIndex 加载帧表后自动 fetch 同目录 `.fixes.json`（404 静默跳过），把差值加到帧 px/py，纹理与预取一致生效；放 `Data/` 下所以 `Mod.version()` 的 Data 全目录指纹自动覆盖它——改修正值即换 `?v=` URL，不读浏览器旧缓存。坑：**fixes 文件名要从帧表 URL 取（`npc_x.json`→`npc_x.fixes.json`），不能用 `data.image`（那是 PNG 名）**。验证：Playwright 虚拟目录全流程（图集零写入、8 方向展开、自动加载、count 校验拒绝）+ 活服 AtlasLib 实测帧0 -30→-26。编辑器另记住上次目录：句柄存 IndexedDB（结构化克隆），重开页面权限仍在则静默续用，否则显示「继续上次：&lt;目录名&gt;」按钮点击授权；「打开」对话框带 `id`+`startIn` 让浏览器默认定位上次目录（IDB 不可用时静默降级，不折腾）。已知边界：修正值按帧号对应打包产物，改 pack.json 的 loop/换精灵表后旧差值会落到错位帧上——编辑器用 count 拦 loop 变化，换图需人工清空重调。③兔子 edits 端点当修图用：发整表+文字描述（绳太细→加粗 8px 换蓝色），实测修好且网格守住（逐格锚与修前差 ≤4px）；坑：**edits 重绘整图，画布可能差 1px（1535≠1536），用前补边对齐网格**。chenchen5 已换 v7/03 重打包。**坑：mod 图集 lib key 是全局扁平命名空间**（`gamedata.py generate_resources_index` 按 key `images.update` 合并，lib 缺省 = `npc_<actor.name>`）——两个 mod 的 actor 同名会互相覆盖，表现为「两个 NPC 画的是同一张图」（本轮 210/211 都画了 v5 即此因）；多 mod 共存时 actor.name 必须唯一，chenchen5 已改名 `chen5`（图库 `npc_chen5`）。8092 实例实测：索引 `npc_chen`/`npc_chen5` 两条目分开、looks 210/211 各指其库、`/resources/mods/<id>/Data/` 双文件均 200。
- **§8 「尸王守门僵尸」纯数据 mod（shiwang-gate，2026-12-05，已上线启用）**：背景——11-30 洞门保真修复（archive-2026-12-a §227）后入殿概率实测单掷仅 1/2070（race95 出生恰中门格），本服体量下尸王殿近乎永久封死；用户拍板在六组门格旁增设专属僵尸2 刷新点拉回「低频但可守到」，并要求**做成可随时关闭的 mod**。
  - **落点（零代码，走 MonGen 登记表分层）**：`mods/shiwang-gate/mod.json` + `mods/shiwang-gate/gamedata/Mir200/Envir/MonGen.txt` 六行 `图号 X Y 僵尸2 1 1 30`（X,Y=门簇左下角：D401 148,88 / D402 137,107 / D403 106,182 / D406 60,132 / D421 141,346 / D422 239,68）；`mods/mods.json` enabled 追加 `shiwang-gate`。**本 mod 整目录入库**（用户 2026-12-05 拍板：`.gitignore` 加 `!mods/shiwang-gate/`，先例同 monster-siege——线上启用、scp 依赖，纯文本必须可追溯）。只加僵尸2 不加僵尸20（黄圈 ×10 爆率会造出门口宝穴，用户 2026-12-05 认可）；洞门判定/出土/5 分钟/NORECONNECT 代码零改动。
  - **实测比率（真实 `world._mon_gen_pos` 代码路径 + 真实 .map 网格，每图 50000 掷）**：D401 44.6% / D402 **56.8%**（门格旁 3×3 箱只有 7 格可走）/ D403 44.5% / D406 44.4% / D421 44.3% / D422 44.3%，落点失败率 0%；理论值 4/箱内可走格全部吻合。对比修复后原版偶遇 0.05%（1/2070），命中放大约 **900×**。
  - **验证**：进程内全链路探针（已清）14 项断言全 PASS：mod 分层含 6 条/关 mod 全无（2989↔2981）、开服六图各刷出 1 只守门僵尸、真实 tick 出土在门格登记洞+digUp 广播、真实 `_move` 有洞踩门传送 Q004 并收到「地面塌陷」、无洞踩门=平地站上不传送。实服 `--port 8105` 带 mod 启动横幅正确 + `smoke_ws` 全通；改 `mods.json` 去掉 id 重启（8106）banner 无 shiwang-gate、服务正常，随后已还原 enabled。回归：`test_hole_gate` 15/0、`test_pyserver` 152/0、`test_tick_systems` 190/1（洞蛆1 尾随空格既有失败）、`test_autopilot` 66/0。
  - **线上启用（2026-12-05，用户授权）**：`mods/mods.server.json` enabled 追加 `shiwang-gate` 并 scp 成服务器 `mods/mods.json`（原文件已备份 `mods.json.bak-20261205`）、scp mod 目录、`docker compose restart jootm2`；容器日志 banner 实测 `[mods] enabled: chenchen, monster-siege, shiwang-gate`、`/api/status` 200。镜像未动；后续 `deploy_image.sh` 会按 mods.server.json 清单自动重传（脚本 3a 节现成逻辑，零改动）。
  - **边界**：①`gen_website.py` 不读 mod 分层——wiki 地图页暂不会标注守门僵尸刷点（要标注需给生成器接 ModSet，另议）；②mods/ 仍不进镜像（本文 §7 边界 5 依旧成立），本 mod 因入库+scp 清单化而可复现；③关 mod 需重启（热开关未做），本地关=改 mods.json、线上关=改 mods.server.json 后 scp+重启；④守门僵尸仍走 5% 绿圈精英掷骰（僵尸2 不在豁免名单），门口偶出精英属彩蛋非 bug。
- **§9 怪物攻城观感五件套（2026-12-07，用户拍板 4 项范围）**：预告加强 / 专属 BGM / 倒计时+到点传送 / 结算通报 / mod 自有持久日志，全部落地。范围决策：①传送＝**全部在线且未死亡**（含托管/离线挂机角色，传送后清旧路径），②BGM 曲目**留空挖坑**由用户自备素材（两个 mod 现均支持自带 `assets/` URL，见 §10.6），③结算统计走 **A 方案轮询（零核心改动）**，④预告 5 分钟 + 倒计时 60 秒。
  - **架构决策**：mod 系统前端零 hook，因此没有在核心写 `if type=='siege'`，而是新增 3 条**与活动无关的通用消息**——`eventNotice`（横幅+屏闪+音效，预告/结算共用）、`eventBgm`（key=null 回落 `play`）、`eventCountdown`（只发一条 + 本地时钟自走）。服务端 `pyserver/` **零改动**（复用 `world.broadcast_all` 发结构化 dict）；前端改动只在 `PlayScene.mjs`（DOM 覆盖层 + 3 个 case）与 `SoundManager.mjs`（含 `preloadBgm()`）。其他 mod 可直接复用这套通道。
  - **阶段机**：`idle → notice → countdown → running → idle`；`_seconds_to_start()` 按周窗口算最近开始时刻，`noticeLeadMinutes`、`countdownSeconds` 可配。坑：**预告→倒计时不能在 on_tick 的非窗口分支复位 phase**，否则每 500ms 重播一次倒计时；该分支只处理 `running` 的 `_stop()`，阶段推进全交 `_prestart()`。GM `start` 从任意阶段直跳 running 且**不触发传送**（手动调试用），`stop` 置 suppress 本窗口不再自动开。
  - **传送**：`world.space_move` → 本人 `map_snapshot(changeMap)` → `broadcast_entity_add` → `space_move_show`，照回城卷序列；落点 `StartPoint.txt` 比奇第一条 `(0,289,618)` ±8 找空位。`_reset_pilot_path()` 同时清 `service.autopilot` / `service.afk` 的 `path/path_key/target_id/last_progress_at`，避免换图后照旧图坐标空转。死亡玩家按 `p.alive` 排除。
  - **统计**：`_poll_stats()` 每 500ms 扫 `spawned_ids` 的 `alive` 真→假，击杀者取 `m.last_hiter_id`（召唤兽经 `master_id` 归一到主人），参与者取活动地图出现过的玩家；玩家阵亡扫 `alive` 跃迁。**中途登录的玩家基线默认 True**（否则其活动期间阵亡漏记），活动开始前就死的玩家基线在 `_start()` 快照为 False。死怪 id 记完 5 分钟才从索引移除，避免 `_alive_count()` 顺手删集合导致结算漏记（`_alive_count()` 已改为只读）。
  - **日志**：`mods/monster-siege/logic/siege.py` 内 `SiegeLog`（照 `pyserver/ops_log.py` 范式，纯标准库、缓冲批量 flush、IO 异常吞掉、按天切文件），写 `data/siege-logs/<YYYY-MM-DD>.jsonl`（compose 挂卷，重启不丢）。`logDir` 在构造/reload 时生效；`log=0` 可关。`kind`：`config_load/notice/countdown_start/teleport/wave_spawn/wave_skipped/kill/player_death/settle/gm/stop/error`。
  - **BGM 坑（用户自填，2026-12-07 改为自带素材）**：`schedule.txt` 的 `bgm=` 默认空，未配置时服务端不发消息、前端零下载。启用步骤：MP3 放进 `mods/monster-siege/assets/` → `bgm=siege-v1.mp3` → `@攻城 reload`。服务端下发 `/resources/mods/monster-siege/assets/siege-v1.mp3`，前端 URL 直传、不经 `audio_map.json`；倒计时带 `bgmUrl` 静默预取满 60 秒（池上限 4 条、URL 只取一次），开战 `eventBgm.url` 只切播放不下载——**带宽窄，宁可慢慢填缓存也不能开战瞬间抢通道**。换素材必须改文件名加版本后缀（`immutable` 一年缓存）。活动结束发 `key=null` 回落原版主场景曲 `play`。详见 §10.6。
  - **验证**：`D:/Python310/python.exe scripts/test_mod_siege.py` **90 PASS / 0 FAIL**（预告/倒计时单次广播与 bgmUrl/传送含死亡排除/托管路径复位/轮询击杀阵亡/结算回落/日志/自带音频 URL 下发与安全校验）。前端 `node --check` 通过。
  - **部署分两步**：①`mods/` 不进镜像——scp `mods/monster-siege/`（含新 schedule.txt）+ `docker compose restart jootm2`；②前端 `PlayScene.mjs`/`SoundManager.mjs` 进镜像——改完必须 `deploy_image.sh` 重建。只做①时新消息对旧前端无效（会被忽略，游戏照常跑），只做②时旧 mod 不发新消息（无横幅/BGM/传送），需两步都做完才是完整效果。未自动 commit。

## 10. 引擎通用能力：活动事件通道（后续 mod 复用契约）

> 2026-12-07 随 §9 落地。**这是引擎层能力，不属于怪物攻城私有**。后续任何 mod 要做全服公告 / BGM / 倒计时，直接发消息即可；**禁止**在核心写 `if type=='siege'` 之类的活动分支。

### 10.1 三条消息（服务端 → 前端，统一走 `world.broadcast_all(dict)`）

| type | 字段 | 前端行为 |
|---|---|---|
| `eventNotice` | `id`(mod id)、`title`、`text`、`level`: `warn`/`result`、`seconds`(2~60，默认 8)、`sfx`(音效**编号或 URL 字符串**)、`flash`(可选 true) | 屏幕上方金色横幅 + 聊天板留痕；`flash=true` 叠一次红色屏闪；`sfx` 数字走编号表、字符串走 URL 直传；`level=result` 换绿底（攻城结算用 `seconds=16` 延长停留） |
| `eventCountdown` | `id`、`title` 或 `label`、`seconds`(剩余秒)、`cancel`(true 立即收掉)、`bgm`(可选 BGM key)、`bgmUrl`(可选自带素材 URL) | 屏幕中上 `MM:SS`，**本地时钟自走**，服务端只发一条；带 `bgm`/`bgmUrl` 时静默预取、**不播放**，`bgmUrl` 优先 |
| `eventBgm` | `id`、`key`(audio_map.json 的 bgm key 或 `null`)、`url`(可选自带素材 URL) | `url` 存在 → 直传播放；否则 key → 切换并播放；`null` → 回落主场景曲 `play` |

- `id` 目前仅用于日志/排查，**前端不按 id 过滤**：后到的公告会覆盖同一层横幅/倒计时。多个 mod 同时用需自行错峰，或扩展前端通用渲染器（仍不要写活动名分支）。
- 这三条都是协议追加，不动 `scripts/golden/protocol_baseline_full.json`；旧前端静默忽略，游戏照常运行。

### 10.2 服务端调用模板（mod 内）

```python
# 公告（预告 / 结算共用）
self.w.broadcast_all({"type": "eventNotice", "id": "<mod-id>",
                      "level": "warn", "title": "…", "text": "…",
                      "seconds": 8, "sfx": 100, "flash": True})
# 倒计时：只发一次；seconds 是剩余秒数，不是 deadline
self.w.broadcast_all({"type": "eventCountdown", "id": "<mod-id>",
                      "title": "…", "seconds": secs, "bgm": "<key>"})
# 取消倒计时（GM 手动开/停、窗口中断）
self.w.broadcast_all({"type": "eventCountdown", "id": "<mod-id>",
                      "seconds": 0, "cancel": True})
# 开战 / 收场（编号表）
self.w.broadcast_all({"type": "eventBgm", "id": "<mod-id>", "key": "<key>"})
self.w.broadcast_all({"type": "eventBgm", "id": "<mod-id>", "key": None})

# mod 自带素材（见 §10.6）：URL 来自 /resources/mods/<id>/assets/
self.w.broadcast_all({"type": "eventNotice", "id": "<mod-id>", "sfx":
                      "/resources/mods/<id>/assets/alert-v1.mp3"})
self.w.broadcast_all({"type": "eventCountdown", "id": "<mod-id>", "seconds": secs,
                      "bgmUrl": "/resources/mods/<id>/assets/bgm-v1.mp3"})
self.w.broadcast_all({"type": "eventBgm", "id": "<mod-id>", "key": None,
                      "url": "/resources/mods/<id>/assets/bgm-v1.mp3"})
```

事件通道本身**不要求核心改动**：只复用 `world.broadcast_all`，`pyserver/` 里没有任何攻城分支；是否广播由 mod 自己按 `announce` 配置决定。（本地实测另外发现并修复了 GM 分发与 PvP 归因两个通用核心缺陷，见 §11 坑⑤⑥，与事件通道无关。）

### 10.3 前端落点与约束

- `frontend/scene/PlayScene.mjs`：3 个 case + 3 个 DOM 覆盖层（`eventFlashEl` z25 / `eventBannerEl` z30 / `eventCountdownEl` z30），`pointer-events:none`，**不进 canvas 渲染热路径**；`onExit()` 清定时器。
- `frontend/audio/SoundManager.mjs`：`sound.install(conn)` 已在 `main.mjs` 全局挂接（换线用 `attach`），mod 无需接线；`preloadBgm()` / `preloadBgmUrl()` 共用池（上限 4 条、同一 URL 只取一次）；`setBgmUrl()` 与 `play(0, {url, fallbackUrl})` 走 URL 直传，不查编号表。`PlayScene.mjs` 无需改动——音频处理全在全局监听。
- **带宽纪律（最高优先级）**：倒计时只发一条消息、客户端本地计时，绝不每秒轮询网络；BGM 预取必须在倒计时窗口内完成，不得在开战瞬间下载。用户服务器带宽窄，宁可慢慢填缓存，也不能让同一字节下两遍或与实时请求抢通道。
- 两条音频路径并存：①编号 key 必须登记在 `frontend/audio/audio_map.json` 的 `bgm` 表，未登记时 `preloadBgm()` 仅 `console.warn`、`setBgm()` 静默 no-op，不会崩；②mod 自带素材走 URL 直传（§10.6），不经编号表。两个现有 mod 的 `bgm=` 都默认留空，素材由用户自备。

### 10.4 其他可照抄的范式

- **到点传送**：`world.space_move` → 本人 `map_snapshot("changeMap")` → `broadcast_entity_add` → `space_move_show`（照回城卷序列，`world_extra.py:1414-1421`）。落点用 `_free_near` 找空位避免叠人，死亡玩家排除；传送后**必须清托管/离线挂机旧路径**（`autopilot`/`afk` 的 `path/path_key/target_id/last_progress_at`），否则玩家照旧图坐标空转。
- **轮询式统计**：没有核心 hook 时，每 tick 扫 `spawned_ids` 的 `alive` 真→假，击杀者取 `last_hiter_id`（召唤兽经 `master_id` 归一到主人）；中途加入玩家的状态基线默认存活，否则其活动期间阵亡会漏记；死怪 id 保留 5 分钟再移除，避免结算漏记。
- **mod 自有持久日志**：照 `pyserver/ops_log.py` 范式在 mod 内写 JSONL（纯标准库、缓冲批量 flush、IO 异常吞掉、按天切文件），落在 `data/` 挂卷目录。§9 的 `SiegeLog` 可直接照抄。

### 10.5 部署

`PlayScene.mjs` / `SoundManager.mjs` 在镜像内，必须 `deploy_image.sh` 重建；mod 目录靠 scp + restart。两步缺一不可：旧前端会忽略新消息（游戏照常但看不到效果），旧 mod 则根本不发新消息。

### 10.6 公共能力：mod 自带音频资产（2026-12-07，后续 mod 照此办理）

**这是引擎层通用能力，不属于任何单个 mod 私有**。任何 mod 都可以把 BGM / 音效放在自己的目录下，不必塞进 `resources/Audio/`、也不必登记 `frontend/audio/audio_map.json`。**现有两个 mod 均已按此规范改造**：`mods/monster-siege/`（§9）与 `mods/foreign-invasion/`（§11）。

- **静态路由现成，服务端零改动**：`pyserver/net.py:617-622` 把 `/resources/mods/<id>/...` 映射到 `mods_root/<id>/...`，支持 Range 分片、gzip 协商、ETag；`.mp3` 由 `cache_control()` 返回 `audio/mpeg` + `public, max-age=31536000, immutable`。`mods/` 已由 compose 挂进容器，`deploy_image.sh` 按 enabled 清单整目录 scp。
- **前端 URL 直传**（`frontend/audio/SoundManager.mjs`）：`setBgmUrl(url)` / `preloadBgmUrl(url)` / `play(0, {url, fallbackUrl})` 与编号表路径并存；`_startBgm()` 取 URL 优先于 `bgm[key]`，`onerror` 回落到 `fallbackUrl` 或原 WAV。`setBgm(key)` 会清掉 URL 覆盖，所以活动结束的 `key:null` 仍能回落到主场景曲 `play`。三个入口都做了去重与节流，预取仍共用 4 条上限的池。
- **mod 侧规范**（两个 mod 的 `logic/invasion.py` / `logic/siege.py` 同构）：`assets/` 放素材与 `README.txt`；`schedule.txt` 用 `bgm=<文件名>`、`sfx=<文件名或编号>`；各自的 `_asset_url()` 把文件名拼成 `/resources/mods/<id>/assets/<file>`，并拒绝路径穿越、空格、非 ASCII 名。事件消息分别带 `eventCountdown.bgmUrl`、`eventBgm.url`、`eventNotice.sfx`（字符串）。照抄时只需替换 `MOD_ID`，不要改前端。
- **入库例外**：`.gitignore` 的全局 `assets/` 规则针对生图存档（用户 2026-12-02 要求）；已仅为这两个 mod 的 `assets/` 开白名单，用户放入的素材可随 mod 目录入库与 scp，其他 `assets/` 仍不入库。
- **缓存坑（最高优先级）**：`.mp3` 是 `immutable` 一年缓存，**同名覆盖后浏览器不会重新下载**。换素材必须改文件名并递增版本后缀（`bgm-v1.mp3` → `bgm-v2.mp3`），同步改配置；`.json` 只有 300 秒缓存。
- **转码参数**（与 `scripts/convert_audio.py` 一致）：BGM `ffmpeg -ar 44100 -b:a 96k -codec:a libmp3lame`；SFX `-ac 1 -ar 22050 -b:a 64k`。不要跑 `convert_audio.py`——它硬编码 `/resources/` 与 723 个原版 WAV 的全量转换。文件名只用 ASCII 字母/数字/下划线/连字符/点。
- **带宽纪律不变**：`bgmUrl` 在倒计时 60 秒窗口静默预取，开战只切播放；`immutable` 保证第二次起零流量。
- **向后兼容**：旧 mod 不发 URL 字段（仍用编号 key），旧前端忽略 URL 字段——两种混合部署都安全，只是看不到新效果。新前端收到 `sfx` 字符串才走 URL，数字仍走编号表。消费 `eventNotice.sfx` 的其他代码需注意该字段现在可能是字符串。
- **验证**：`scripts/test_mod_invasion.py` §11（50/0）与 `scripts/test_mod_siege.py` 自带音频段（90/0）均覆盖文件名安全校验、非法名回落、三类 URL 下发、收场回落无 URL、旧配置零 URL；前端 `node --check` 通过。**部署仍需两步**：前端改动进镜像，两个 mod 的 `assets/` 随 mod 目录 scp。

## 11. 外服入侵 mod（foreign-invasion，2026-12-07，已授权上线）

设计意图与全部参数见 **`docs/FOREIGN_INVASION_PLAN.md`**（活文档，后续调参/积分玩法先改它）。用户拍板：掉装备照原版但入侵者不拾取、积分只记录不兑换、复活补满药、自动周排期 + GM 手动测试、击杀全服播报、药水/装备全部配置化（默认**强效金创药**而非小量）。

- **引擎新增通用能力**（`pyserver/bots.py`，不含活动名）：`mode="invader"` 状态机——据点漫游 → `nearby()` 锁定真人（过滤 bot/死亡/禁区/`pvp_block_reason`）→ 近身 `srv._attack` + 低血喝自带药 → 药尽 10 秒撤退嘲讽 → 死亡躺尸可配（默认 5 分钟）→ 据点随机点复活并补满血/药/装。**不挂 AutoPilot**（`avoid_real_targets=True` 且会自动补给/捡物，与有限药、不拾取冲突）。`BotManager.spawn/despawn` 供 mod 动态增删；`origin="mod"` 的 bot 在 `@bot reload` 时不被清掉。
- **正当防卫自然成立**：bot 先命中玩家会走 `wear_struck → mark_illegal_attack` 变灰名，玩家反击击杀它不加 PK 点——原版机制，未改核心。玩家被 bot 杀则照 `kill_player` 掉装备，掉落留地面（bot 不捡），靠原版 TTL 回收。
- **mod 侧**：`mods/foreign-invasion/{mod.json,logic/invasion.py,config/{schedule.txt,invaders.txt}}`。默认 12 名「光头帮众」(28~30 战士，罗刹+重盔甲，强效金创药×6) + 1 名帮主 (32 级，炼狱+重盔甲，药×10)；4 个据点 `(250,650)/(620,600)/(330,300)/(400,230)` 各 3 名；三个复活点半径 12 为禁区。全部可在 `invaders.txt` 手改后 `@入侵 reload`。
- **排期/播报/日志**：`schedule.txt` 默认每周六 20:00–20:30；复用 §10 的 `eventNotice`/`eventCountdown`/`eventBgm`（BGM 坑留空）。GM `@入侵 start|stop|status|reload`。轮询统计击杀/倒地/积分（普通 +1、帮主 +5，只展示），全服 `systemMessage` 播报 + 同城 `chat` 垃圾话/嘲讽；`data/invasion-logs/<日期>.jsonl` 落盘，IO 异常吞掉。
- **坑**：①初始药必须在 `BotManager._spawn()` 里调 `_restock`，只在 `revive()` 补会导致开局空手；②`world.broadcast_around(map, msg, x, y, r)` 第一个参数是地图，测试截获时别把 map 当 msg；③启用逻辑 mod 后 `test_mod_siege` 的「纯数据 mod 不加载逻辑」断言改为「白名单纯数据 mod 不在已加载逻辑里」；④GM stop 必须传真实玩家（`send_system(p,...)` 不接受 None）；⑤积分归因用「目标锁 + 2 格内」/「bot 最近攻击时间戳 3 秒内」，玩家侧另有权威字段（坑⑦）；⑥本地实测发现的核心 bug：`service._gm_command_impl` 把 `args=parts[1:]` 交给 mod，而 `mod_logic` 契约要求含命令词，导致**所有 mod GM 命令（含怪物攻城）都落到「未知命令」**——已改为传 `parts`，并加真实 `_say` 路径回归；⑦GM 强制开始时 `on_tick` 仍按排期窗口判定，下一拍立即清场——`Invasion.forced_until` 让强制场次跨窗口运行并按窗口时长自动收场；玩家被 bot 击杀后 bot 的目标锁已清空，轮询归因漏记——`Player.last_killer_id`（`kill_player` 写入）成为权威归因，mod 优先读它；两处裸 `w.send_system`（应为 `self.w`）会让 `status`/用法分支抛 `NameError` 被钩子吞掉，表现为「未知命令」。
- **本地端到端实测**（2026-12-07，独立端口 8081 + 独立库，未碰正式库）：真实 WS 走完 注册→登录→进游戏→`@机器人 list`→`@入侵 start`→传送到入侵者身边→被杀→`@入侵 status`→`@入侵 stop`。结果：13 名 invader（12 众+1 帮主）全部生成、垃圾话与击杀嘲讽触发、全服播报带双方名字、阵亡 1/参战 1 入账、清场 13、结算横幅与 JSONL 一致；BGM 未配置时零下载。日志样本保留在 `data/invasion-logs/2026-12-07.jsonl`（113 行，最后一轮 28 行，事件分布见文件）。
- **验证**：`scripts/test_mod_invasion.py` **39 PASS / 0 FAIL**；`scripts/test_bots.py` 29/0；`scripts/test_mod_siege.py` 81/0；`scripts/test_pyserver.py` 152/0；`git diff --check` 干净。临时探针与验证库已删除。
- **部署（2026-12-07 用户授权上线）**：`mods/mods.server.json` enabled 追加 `foreign-invasion`；`deploy_image.sh` 一步完成——核心改动（`bots.py`/`service.py`/`world.py`/`world_extra.py`）进镜像，脚本按 server 清单自动 scp mod 目录并 `docker compose up -d`。本地 `mods/mods.json` 与线上 `mods.server.json` 均已启用。`.gitignore` 已为 foreign-invasion 开整目录白名单。首次上线后可用 `@入侵 start` 立即开一场 GM 测试（强制场次不被排期窗口终止），测完 `@入侵 stop` 清场。

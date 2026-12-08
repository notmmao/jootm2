# jootm2 mod 系统交接文档

> **最后更新**：2026-12-08（§15 每 mod 建 readme 门禁、§13 mods/CLAUDE.md 与部署门禁、§16 woma-shiwang-loot 掉落补充 mod 本地启用）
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
  - **阶段机**：`idle → notice → countdown → running → idle`；`_seconds_to_start()` 按周窗口算最近开始时刻，`noticeLeadMinutes`、`countdownSeconds` 可配。坑：**预告→倒计时不能在 on_tick 的非窗口分支复位 phase**，否则每 500ms 重播一次倒计时；该分支只处理 `running` 的 `_stop()`，阶段推进全交 `_prestart()`。GM `start` 在 `countdown=1` 时**也走完整倒计时**（`countdown_until` 字段 + `gm_pending_start` 标记，下发 `eventCountdown`/`bgmUrl`，到点才 `_start(forced=True)` 并传送）；`countdown=0` 时保持旧的直跳 running。`stop` 置 suppress 本窗口不再自动开。**坑（用户 2026-12-07 晚实测）**：GM 强制开启时 `in_window()` 仍为 False，下一拍非窗口分支立刻 `_stop()` 清场结算（日志「活动开始…窗口=False」紧接「活动结束…存活清场=0」）；已加 `self.forced_until = now + 窗口时长`（`_forced_window_ms()` 从 `start_min/end_min` 算，跨午夜加 24h），`on_tick` 在 `now < forced_until` 时跳过 `_stop()` 与 `_prestart()`、照常刷波次与统计，到期自然收场；与外服入侵坑⑦同款。
  - **传送**：`world.space_move` → 本人 `map_snapshot(changeMap)` → `broadcast_entity_add` → `space_move_show`，照回城卷序列；落点为**比奇城中心守卫附近 `(0,334,266)`** ±8 找空位。**坑（2026-12-07 用户实测「就近传送出生点」）**：旧配置误用 `StartPoint.txt` 第一条 `(0,289,618)`——那是比奇省**南门出生安全点**，离战场 `(334,272)` 约 360 格，传过去等于没到场；改配置 `teleportX/Y` + `status` 现显示传送开关与落点。`_reset_pilot_path()` 同时清 `service.autopilot` / `service.afk` 的 `path/path_key/target_id/last_progress_at`，避免换图后照旧图坐标空转。死亡玩家按 `p.alive` 排除。**已知行为（用户认可）**：外服入侵 bot 用 `NullSession`（非 None），`_teleport_all` 会连它一起传送；两 mod 时间窗基本不重叠，不做过滤。
  - **统计**：`_poll_stats()` 每 500ms 扫 `spawned_ids` 的 `alive` 真→假，击杀者取 `m.last_hiter_id`（召唤兽经 `master_id` 归一到主人），参与者取活动地图出现过的玩家；玩家阵亡扫 `alive` 跃迁。**中途登录的玩家基线默认 True**（否则其活动期间阵亡漏记），活动开始前就死的玩家基线在 `_start()` 快照为 False。死怪 id 记完 5 分钟才从索引移除，避免 `_alive_count()` 顺手删集合导致结算漏记（`_alive_count()` 已改为只读）。
  - **坑（2026-12-07 23:03 用户实测「怪物没杀完就出战报」）**：死怪索引回收的 5 分钟判断**必须加 `not m.alive`**。旧代码不判存活，活怪刷出满 300s 就被踢出 `spawned_ids` → `_alive_count()` 误报 0 → `wave_index>=len(waves)` 时提前自动结算；又因 `_cleanup()` 只遍历索引，活怪实体永久残留比奇城（日志 `cleanup=0` 正是因为索引已空，不是场上没怪）。日志证据：22:57:54 开局刷 60+45+1 只，23:03:54 结算 `kills=32 cleanup=0`，恰为满 5 分钟时刻。修复：①索引回收只针对死怪；②`_cleanup()` 改为按 `event_tag==MOD_ID` 扫地图实体（索引记录的额外补清，跨图残留兜底），`remove_actor` 只从实体表移除不改 `alive`，测试须按 `actor(id) is None` 判定。回归 `test_mod_siege` **107/0**（新增 `[stale-index-live-monster]` 段）。
  - **日志**：`mods/monster-siege/logic/siege.py` 内 `SiegeLog`（照 `pyserver/ops_log.py` 范式，纯标准库、缓冲批量 flush、IO 异常吞掉、按天切文件），写 `data/siege-logs/<YYYY-MM-DD>.jsonl`（compose 挂卷，重启不丢）。`logDir` 在构造/reload 时生效；`log=0` 可关。`kind`：`config_load/notice/countdown_start/teleport/wave_spawn/wave_skipped/kill/player_death/settle/gm/stop/error`。
  - **BGM 坑（用户自填，2026-12-07 改为自带素材）**：`schedule.txt` 的 `bgm=` 默认空，未配置时服务端不发消息、前端零下载。启用步骤：MP3 放进 `mods/monster-siege/assets/` → `bgm=siege-v1.mp3` → `@攻城 reload`。服务端下发 `/resources/mods/monster-siege/assets/siege-v1.mp3`，前端 URL 直传、不经 `audio_map.json`；倒计时带 `bgmUrl` 静默预取满 60 秒（池上限 4 条、URL 只取一次），开战 `eventBgm.url` 只切播放不下载——**带宽窄，宁可慢慢填缓存也不能开战瞬间抢通道**。换素材必须改文件名加版本后缀（`immutable` 一年缓存）。活动结束发 `key=null` 回落原版主场景曲 `play`。详见 §10.6。
  - **2026-12-07 晚二次实测四项**：①用户嫌守卫太强（3 批怪打不过 1 只弓箭护卫）→ 40 场逐 tick 推演：`guard_min_damage=3` 时守卫平均存活 170 秒、40 场里 20 场活到最后；8→41.6 秒、12→28.1 秒（存活怪 17.8 只）、20→18 秒。取 **12**（配置 `schedule.txt`，`@攻城 reload` 热生效，代码钳制 1~20）。守卫 DC30~50/攻速 1200ms/射程 7/100% 命中 ≈31 DPS 是碾压根源，不动原版数值。②沃玛教主打守卫恒 0：原版 `TCowKingMonster.Attack = HitHit2(pwr div 2, pwr div 2)`（ObjMon.pas:865，**对半拆是原版明文，不要改**），两段各自减 AC30/MAC30 恒 ≤0，且 `_hit_hit2_splash` 绕过 `_ranged_damage` 的保底；`_proper_targets_around` 又因 `master_id<0` 把守卫整体排除。修复：该函数对 `m.siege_min_damage>0` 且目标守卫时 `dmg=max(floor,dmg)`，并仅对 mod 攻城怪放开守卫进溅射列表（其他 Boss/野怪不变）。③`@攻城 start` 看不到倒计时 → 如上 GM 分支走完整 countdown。④怪全灭后空场挂到窗口结束 → `on_tick` 在 `wave_index>=len(waves)` 且 `_alive_count()==0` 时自动 `_stop()`（复用既有 `_settle` + `eventBgm(key=null)` 回落主场景曲），`suppress=True` 防止同窗口重开、非窗口分支自动复位。
  - **电僵尸还原（2026-12-07 晚，核心 `world.py` + `PlayScene.mjs`）**：用户反馈比奇矿区电僵尸在扔飞镖。原版 `TLightingZombi.LightingAttack`（ObjMon.pas:938-955）发 `RM_LIGHTING` + `MagPassThroughMagic(...,TRUE)` 沿朝向 1~9 格贯穿、每目标固定 ×1.5、走 `GetMagStruckDamage`（只减 MAC）；本服 race94 原落在 `RANGED_RACES` 统一走 `flyAxe` 飞斧 + 单体 DC−AC，特效与伤害模型都错。修复：`_monster_lightning_attack()` + race94 专用分支（abs<6 放电、attackSpeed 冷却，本服 AGGRO=8/射程 7 更宽故手写 5 格），新增 `lightning` 消息，前端复用 `jgdy` 的 magic.wil 970+Dir16×10 帧射线；同格优先怪、玩家兜底（与 `_find_target_at` 同口径，否则玩家挡住怪会漏打）。新测 `scripts/test_lighting_zombie.py` **7/0**（连跑 3 次稳定）。
  - **守卫还击攻城怪（2026-12-07 晚实测，核心 `world.py` 通用对齐）**：原版 `TArcherGuard.Run`（ObjMon2.pas:852-885）扫 `VisibleActors` 对 `IsProperTarget` 取最近射箭，`TGuardUnit.IsProperTarget` 非城堡分支（:795-803）= ①`LastHiter=对象` ②对象锁定 112 守卫 ③红名。本服两处缺口：`_resolve_target` 候选只有玩家+有主召唤物、**野怪（`master_id<0`）不在内**，攻城怪永远扫不到；且怪打怪命中不写守卫 `last_hiter_id/target_id`，缓存目标为空。修复在 `pyserver/world.py`：`_resolve_target` 增加守卫专用野怪分支（复用 `_guard_hostile_summon` 三条件、`MON_SCAN_MS=600` 节流内、按 `AGGRO_RANGE` 距离过滤，静止无关野怪仍不选）；`_tick_pending_ranged_hits` 放开守卫吃/射野怪的远程结算并写仇恨；`_monster_ai` 近战命中守卫同样写仇恨。**口径差异留案**：原版视野 12，本服 `AGGRO_RANGE=8` 未改（改全局会影响所有怪索敌，需另案拍板）。新测 `scripts/test_guard_vs_wild.py` **11/0**（含真实 tick 链路 flyAxe 还击 + 双向扣血），`test_all_messages.py` 守卫-召唤物 8/0 无回归；未做活服 WS（禁止部署）。
  - **倒计时提示增强（2026-12-07 晚）**：用户反馈「倒计时提示太少」。服务端 `eventCountdown` 新增通用 `hint` 字段（按 `teleport` 配置生成常驻说明「倒计时结束后将全员传送至比奇城战场 (0:334,266)，死亡角色不传送。」，未开传送时给通用文案）；前端 `PlayScene._onEventCountdown` 在 `MM:SS` 大字下渲染第二行 14px 说明，`replaceChildren` 只建一次、200ms 刷新只改数字。`hint` 是引擎通用能力，前端不含活动名判断。
  - **验证（2026-12-07 晚最终）**：`scripts/test_mod_siege.py` **107 PASS / 0 FAIL**（预告/倒计时单次广播与 bgmUrl/传送含死亡排除/托管路径复位/轮询击杀阵亡/结算回落/日志/自带音频 URL 下发与安全校验/强制场次不结算/GM start 倒计时/怪全灭自动结算回落 BGM/活怪满 5 分钟不回收/清场兜底）；`test_guard_vs_wild.py` **14/0**；`test_lighting_zombie.py` **7/0**（连跑 3 次稳定）；`test_bots` 43/0、`test_mod_invasion` 52/0、`test_pyserver` 152/0。前端 `node --check`、`py_compile`、`git diff --check` 通过。均为进程内集成断言，未起 WS 实服、未部署。
  - **复活被秒：避让废弃 → 满血+无敌也撤销 → 活动期临时复活点（2026-12-08 00:10 用户拍板终版）**：演进链——①A 方案把波次中心挪到 `(370,300)` 避让复活点 `(334,266)` → 玩家传送后看不到怪（视野仅 `±11×±9` 格）；②改「满血复活 + 10s 无敌」→ 用户指出**影响全局**（所有地图所有死亡重登都满血无敌），**已全部撤销**，核心零 `invuln` 残留，复活规则恢复原版（HP=14、home±2、无无敌）；③终版 = **活动期临时复活点**（详见 HANDOFF-PYSERVER §269）：核心 `GameWorld` 新增 `event_revive_points` 表 + `set_event_revive/clear_event_revive/clear_all_event_revives/event_revive_point`，`service.py` 复活分支优先查它。**存 GameWorld 不存 Player**——死亡是重登新建对象，玩家身上的标记会丢；**非活动期表为空 = 零全局影响**。本 mod：`_teleport_all()` 给每个被传送的活人登记复活点（默认比奇南门 `(0,289,618)`，离战场 360 格、无怪），`_stop()` 清全部；`schedule.txt` 新增 `revive=1/reviveMap/reviveX/reviveY`（坏值钳制、revive=0 可关）；`@攻城 status` 显示开关与登记人数。不直接改 home 是因为 `check_home_pos` 每 3s 按当前位置把 home 搬到战场 `StartPoint`，且 home 是存档字段长期有效。`waves.txt` 五批中心保持传送落点 `(334,266)` 附近（东门波 `(649,646)` 保留），`spawnSafeRadius` 默认 0（避让功能保留作对照）。**验证**：siege 130/0（新增 5 条复活点用例）、bots 43/0、invasion 56/0、guard 14/0、lighting 7/0、pyserver 152/0、audio 23/23、audio-mobile 6/6；all_messages 新增 5 条复活点用例全 PASS（基线 FAIL：消息覆盖 4 类、技能修炼点 3 项；tick 尾随空格 1 项，均 HEAD 基线既有）。**未提交、未部署**。
  - **部署分两步**：①`mods/` 不进镜像——scp `mods/monster-siege/`（含新 schedule.txt + 新 waves.txt）+ `docker compose restart jootm2`；②前端 `PlayScene.mjs`/`SoundManager.mjs` 进镜像——改完必须 `deploy_image.sh` 重建。只做①时新消息对旧前端无效（会被忽略，游戏照常跑），只做②时旧 mod 不发新消息（无横幅/BGM/传送），需两步都做完才是完整效果。未自动 commit。
  - **坑（2026-12-07 23:35 用户实测「不刷怪了」+「BGM 没播完就重播」）**：①**不刷怪 = 版本错配**：mod 里 `m.event_tag = MOD_ID` 硬赋值，而 `event_tag` 是**未部署核心改动**新增的 slot；线上 `12fd328` 的 `Monster`（slots dataclass）无此字段，只 scp mod 未重建镜像时刷第一只怪就抛 `AttributeError`，被 `mod_logic._call` 吞掉 → `spawned_ids` 空 → `on_tick` 误判「怪全灭」立刻结算清场。本地核心有字段所以复现正常，容易误判。修复：mod 侧 `try: m.event_tag = MOD_ID except AttributeError: pass` 兜底，旧核心降级为不打标（invader 联动失效）但刷怪照常；核心其他读取点本就用 `getattr(...,"")`。②**BGM 重播 = key 污染**：`setBgmUrl` 旧写法 `opts.key || this.bgmKey || 'event'` 在服务端下发 `key:null` 时沿用主场景 `'play'`，`_startBgm` 判 `timed=true` → `loop=false` + 46 秒周期重播定时器，长曲播一小段被掐断。修复：活动曲用独立 key `'event'`。③**用户指令：倒计时直接播放 BGM、不要预加载**——`eventCountdown` 收到 `bgmUrl` 改 `setBgmUrl()` 直接播（内部同 URL 幂等，开战 `eventBgm` 不掐断），不再 `preloadBgmUrl()`；服务端注释同步。验证：`test_audio.mjs` **23/23**（新增 4 条 BGM 专项）、`test_mod_siege` 125/0、`test_bots` 43/0、`test_mod_invasion` 56/0、`test_guard_vs_wild` 14/0、`test_lighting_zombie` 7/0、`test_pyserver` 152/0、`test_audio_mobile` 6/6；py_compile/node --check/git diff --check 干净。**未提交、未部署**——线上要真正恢复需两步：重建镜像（核心 event_tag + 前端 SoundManager）+ scp 两 mod 目录。

## 10. 引擎通用能力：活动事件通道（后续 mod 复用契约）

> 2026-12-07 随 §9 落地。**这是引擎层能力，不属于怪物攻城私有**。后续任何 mod 要做全服公告 / BGM / 倒计时，直接发消息即可；**禁止**在核心写 `if type=='siege'` 之类的活动分支。

### 10.1 三条消息（服务端 → 前端，统一走 `world.broadcast_all(dict)`）

| type | 字段 | 前端行为 |
|---|---|---|
| `eventNotice` | `id`(mod id)、`title`、`text`、`level`: `warn`/`result`、`seconds`(2~60，默认 8)、`sfx`(音效**编号或 URL 字符串**)、`flash`(可选 true) | 屏幕上方金色横幅 + 聊天板留痕；`flash=true` 叠一次红色屏闪；`sfx` 数字走编号表、字符串走 URL 直传；`level=result` 换绿底（攻城结算用 `seconds=16` 延长停留） |
| `eventCountdown` | `id`、`title` 或 `label`、`seconds`(剩余秒)、`cancel`(true 立即收掉)、`hint`(可选常驻说明文字)、`bgm`(可选 BGM key)、`bgmUrl`(可选自带素材 URL) | 屏幕中上 `MM:SS`（**本地时钟自走**，服务端只发一条），`hint` 在第二行小字常驻显示到倒计时结束；带 `bgm`/`bgmUrl` 时**直接播放 BGM**（2026-12-07 用户指令，不再静默预取），`bgmUrl` 优先，开战 `eventBgm` 同 URL 幂等不掐断 |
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
- **带宽纪律（最高优先级）**：倒计时只发一条消息、客户端本地计时，绝不每秒轮询网络；BGM 在倒计时 60 秒窗口就开始下载（2026-12-07 起改为**边下边播**，不再静默预取后等开战），避免在开战瞬间才开始下载抢通道。`immutable` 一年缓存保证第二次起零流量，仍不得让同一字节下两遍。
- 两条音频路径并存：①编号 key 必须登记在 `frontend/audio/audio_map.json` 的 `bgm` 表，未登记时 `preloadBgm()` 仅 `console.warn`、`setBgm()` 静默 no-op，不会崩；②mod 自带素材走 URL 直传（§10.6），不经编号表。两个现有 mod 的 `bgm=` 都默认留空，素材由用户自备。

### 10.4 其他可照抄的范式

- **到点传送**：`world.space_move` → 本人 `map_snapshot("changeMap")` → `broadcast_entity_add` → `space_move_show`（照回城卷序列，`world_extra.py:1414-1421`）。落点用 `_free_near` 找空位避免叠人，死亡玩家排除；传送后**必须清托管/离线挂机旧路径**（`autopilot`/`afk` 的 `path/path_key/target_id/last_progress_at`），否则玩家照旧图坐标空转。
- **轮询式统计**：没有核心 hook 时，每 tick 扫 `spawned_ids` 的 `alive` 真→假，击杀者取 `last_hiter_id`（召唤兽经 `master_id` 归一到主人）；中途加入玩家的状态基线默认存活，否则其活动期间阵亡会漏记；死怪 id 保留 5 分钟再移除，避免结算漏记。
- **mod 自有持久日志**：照 `pyserver/ops_log.py` 范式在 mod 内写 JSONL（纯标准库、缓冲批量 flush、IO 异常吞掉、按天切文件），落在 `data/` 挂卷目录。§9 的 `SiegeLog` 可直接照抄。
- **玩家聚集点的刷怪安全（2026-12-08 最终口径）**：演进——①避让复活点/传送落点（`_safe_points()`，默认 8 格）**废弃**：拉远怪会让传送到落点的玩家看不到（视野仅 ±11×±9 格），与「落地即接战」冲突；②满血+10s 无敌**也废弃**：影响全局（所有死亡重登），已撤销。`spawnSafeRadius` 仅保留对照（默认 0）。**当前通用方案 = 活动期临时复活点**：核心 `GameWorld.set_event_revive(name, map, x, y)` / `clear_all_event_revives()`，mod 在把玩家送进战场时登记一个安全复活点、活动结束清除；`service.py` 复活分支优先用它（HP 仍原版 14），非活动期表空零全局影响。**必须存 GameWorld 不存 Player**（死亡重登新建对象会丢标记），也不要改 home（`check_home_pos` 每 3s 按当前位置搬运，且是存档字段）。后续 mod 照抄这套，别自己造无敌/避让。地图/视野核算：`MapActor.visibleRange` halfW=ceil(viewW/2/48)+2、halfH=ceil(viewH/2/32)+2；800×445 下约 ±11×±9 格，波次中心必须落在玩家这个范围内。

### 10.5 部署

`PlayScene.mjs` / `SoundManager.mjs` 在镜像内，必须 `deploy_image.sh` 重建；mod 目录靠 scp + restart。两步缺一不可：旧前端会忽略新消息（游戏照常但看不到效果），旧 mod 则根本不发新消息。

### 10.6 公共能力：mod 自带音频资产（2026-12-07，后续 mod 照此办理）

**这是引擎层通用能力，不属于任何单个 mod 私有**。任何 mod 都可以把 BGM / 音效放在自己的目录下，不必塞进 `resources/Audio/`、也不必登记 `frontend/audio/audio_map.json`。**现有两个 mod 均已按此规范改造**：`mods/monster-siege/`（§9）与 `mods/foreign-invasion/`（§11）。

- **静态路由现成，服务端零改动**：`pyserver/net.py:617-622` 把 `/resources/mods/<id>/...` 映射到 `mods_root/<id>/...`，支持 Range 分片、gzip 协商、ETag；`.mp3` 由 `cache_control()` 返回 `audio/mpeg` + `public, max-age=31536000, immutable`。`mods/` 已由 compose 挂进容器，`deploy_image.sh` 按 enabled 清单整目录 scp。
- **前端 URL 直传**（`frontend/audio/SoundManager.mjs`）：`setBgmUrl(url)` / `preloadBgmUrl(url)` / `play(0, {url, fallbackUrl})` 与编号表路径并存；`_startBgm()` 取 URL 优先于 `bgm[key]`，`onerror` 回落到 `fallbackUrl` 或原 WAV。`setBgm(key)` 会清掉 URL 覆盖，所以活动结束的 `key:null` 仍能回落到主场景曲 `play`。三个入口都做了去重与节流，预取仍共用 4 条上限的池。
- **mod 侧规范**（两个 mod 的 `logic/invasion.py` / `logic/siege.py` 同构）：`assets/` 放素材与 `README.txt`；`schedule.txt` 用 `bgm=<文件名>`、`sfx=<文件名或编号>`；各自的 `_asset_url()` 把文件名做 `quote(name, safe="")` percent 编码后拼成 `/resources/mods/<id>/assets/<encoded>`，拒绝路径穿越（`..` `/` `\`）、`?` `#` 与控制字符，**允许中文与空格**（`net.py:498` 静态路由已有 `unquote`，编码路径能还原文件名）。事件消息分别带 `eventCountdown.bgmUrl`、`eventBgm.url`、`eventNotice.sfx`（字符串）。照抄时只需替换 `MOD_ID`，不要改前端。
- **入库例外**：`.gitignore` 的全局 `assets/` 规则针对生图存档（用户 2026-12-02 要求）；已仅为这两个 mod 的 `assets/` 开白名单，用户放入的素材可随 mod 目录入库与 scp，其他 `assets/` 仍不入库。
- **缓存坑（最高优先级）**：`.mp3` 是 `immutable` 一年缓存，**同名覆盖后浏览器不会重新下载**。换素材必须改文件名并递增版本后缀（`bgm-v1.mp3` → `bgm-v2.mp3`），同步改配置；`.json` 只有 300 秒缓存。
- **转码参数**（与 `scripts/convert_audio.py` 一致）：BGM `ffmpeg -ar 44100 -b:a 96k -codec:a libmp3lame`；SFX `-ac 1 -ar 22050 -b:a 64k`。不要跑 `convert_audio.py`——它硬编码 `/resources/` 与 723 个原版 WAV 的全量转换。文件名可用中文与空格（`_asset_url()` 自动 percent 编码）；仍要避免 `?` `#` 与路径分隔符。
- **带宽纪律不变（2026-12-07 23:35 用户改口径）**：`bgmUrl` 在倒计时 60 秒窗口**直接播放**（边下边播，不再静默预取）；`immutable` 保证第二次起零流量；开战 `eventBgm` 同 URL 幂等不掐断。另修 `setBgmUrl` 沿用主场景 `bgmKey='play'` 触发原版 46 秒周期重播的坑——活动曲改用独立 key `'event'`（loop 无缝），`test_audio.mjs` 补 4 条断言 23/23。
- **向后兼容**：旧 mod 不发 URL 字段（仍用编号 key），旧前端忽略 URL 字段——两种混合部署都安全，只是看不到新效果。新前端收到 `sfx` 字符串才走 URL，数字仍走编号表。消费 `eventNotice.sfx` 的其他代码需注意该字段现在可能是字符串。
- **中文/空格文件名（2026-12-07 晚实测补修）**：用户放入 `_人类文明的征途将是星辰大海_-_S_T_A_Y_Delta Heavy Tribute__.mp3` 却无声——旧 ASCII 白名单直接拒绝，BGM 配置被回落成空、服务端零 URL。两个 mod 的 `_asset_url()` 已同构改为「拒绝 `.. / \ ? #` + 控制字符、允许中文/空格、`quote(safe="")` 编码」；测试覆盖真实文件名端到端与 `unquote` 还原。**验证**：`test_mod_invasion.py` 52/0、`test_mod_siege.py` 93/0；前端 `node --check` 通过。**部署仍需两步**：前端改动进镜像，两个 mod 的 `assets/` 随 mod 目录 scp。
## 11. 外服入侵 mod（foreign-invasion，2026-12-07，已授权上线）

设计意图与全部参数见 **`docs/FOREIGN_INVASION_PLAN.md`**（活文档，后续调参/积分玩法先改它）。用户拍板：掉装备照原版但入侵者不拾取、积分只记录不兑换、复活补满药、自动周排期 + GM 手动测试、击杀全服播报、药水/装备全部配置化（默认**强效金创药**而非小量）。

- **引擎新增通用能力**（`pyserver/bots.py`，不含活动名）：`mode="invader"` 状态机——据点漫游 → `nearby()` 锁定真人（过滤 bot/死亡/禁区/`pvp_block_reason`）→ 近身 `srv._attack` + 低血喝自带药 → 药尽 10 秒撤退嘲讽 → 死亡躺尸可配（默认 5 分钟）→ 据点随机点复活并补满血/药/装。**不挂 AutoPilot**（`avoid_real_targets=True` 且会自动补给/捡物，与有限药、不拾取冲突）。`BotManager.spawn/despawn` 供 mod 动态增删；`origin="mod"` 的 bot 在 `@bot reload` 时不被清掉。
- **正当防卫自然成立**：bot 先命中玩家会走 `wear_struck → mark_illegal_attack` 变灰名，玩家反击击杀它不加 PK 点——原版机制，未改核心。玩家被 bot 杀则照 `kill_player` 掉装备，掉落留地面（bot 不捡），靠原版 TTL 回收。
- **mod 侧**：`mods/foreign-invasion/{mod.json,logic/invasion.py,config/{schedule.txt,invaders.txt}}`。默认 12 名「光头帮众」(28~30 战士，罗刹+重盔甲，强效金创药×6) + 1 名帮主 (32 级，炼狱+重盔甲，药×10)；4 个据点 `(250,650)/(620,600)/(330,300)/(400,230)` 各 3 名；三个复活点半径 12 为禁区。全部可在 `invaders.txt` 手改后 `@入侵 reload`。
- **排期/播报/日志**：`schedule.txt` 默认每周六 20:00–20:30；复用 §10 的 `eventNotice`/`eventCountdown`/`eventBgm`（BGM 坑留空）。GM `@入侵 start|stop|status|reload`。轮询统计击杀/倒地/积分（普通 +1、帮主 +5，只展示），全服 `systemMessage` 播报 + 同城 `chat` 垃圾话/嘲讽；`data/invasion-logs/<日期>.jsonl` 落盘，IO 异常吞掉。
- **据点分散（2026-12-07 晚实测）**：`invaders.txt` 原 4 据点×3 人、半径 8，同点三只即使有 `spawnSpacing=2`（不相邻格）视觉上仍挤成一堆；改为 **12 据点×1 人、半径 3**（比奇省坐标已逐一验证可走），13 只全部生成、实测最小间距 6 格、零同格零相邻。同点扎堆的根治是物理分散到全图，不要只依赖间距参数。
- **坑**：①初始药必须在 `BotManager._spawn()` 里调 `_restock`，只在 `revive()` 补会导致开局空手；②`world.broadcast_around(map, msg, x, y, r)` 第一个参数是地图，测试截获时别把 map 当 msg；③启用逻辑 mod 后 `test_mod_siege` 的「纯数据 mod 不加载逻辑」断言改为「白名单纯数据 mod 不在已加载逻辑里」；④GM stop 必须传真实玩家（`send_system(p,...)` 不接受 None）；⑤积分归因用「目标锁 + 2 格内」/「bot 最近攻击时间戳 3 秒内」，玩家侧另有权威字段（坑⑦）；⑥本地实测发现的核心 bug：`service._gm_command_impl` 把 `args=parts[1:]` 交给 mod，而 `mod_logic` 契约要求含命令词，导致**所有 mod GM 命令（含怪物攻城）都落到「未知命令」**——已改为传 `parts`，并加真实 `_say` 路径回归；⑦GM 强制开始时 `on_tick` 仍按排期窗口判定，下一拍立即清场——`Invasion.forced_until` 让强制场次跨窗口运行并按窗口时长自动收场；玩家被 bot 击杀后 bot 的目标锁已清空，轮询归因漏记——`Player.last_killer_id`（`kill_player` 写入）成为权威归因，mod 优先读它；两处裸 `w.send_system`（应为 `self.w`）会让 `status`/用法分支抛 `NameError` 被钩子吞掉，表现为「未知命令」；⑧用户实测四个行为问题同源修复：**(a)** `_tick_invader` 原用 `d<=2` 就出手并 `return`，但服务端 `_attack` 对玩家仅 `dist<=1` 结算（2 格需 `long_hit_on`，bot 默认关）→ 全部空挥，观感就是「走到 2 格站着不动」，且多只 bot 只有恰好贴到 1 格的那只在打；已改 `d<=1` 才攻击、2 格继续贴近，与 `_tick_defense` 口径一致。**(b)** `_invader_step` 原只算一个方向，前方被墙/活物占住就 `return` → 多 bot 追同一真人时后者全卡住、逃跑时追兵堵住正后方永久卡死；已改为 8 方向按接近/远离度打分 + 随机打散 + 逐个试探，逃跑先筛「真正拉开距离」的方向，全堵时退回任意可走格。**(c)** 同一据点 `count=3` 纯 `_free_near` 随机撒点会挤成一小片；`BotManager._spawn` 新增可选 `spawnSpacing`（切比雪夫最小间距，默认 0 不影响其他 bot），`invaders.txt` 配 `spawnSpacing=2`，重试 80 次后退回普通寻位保证不少人。
- **本地端到端实测**（2026-12-07，独立端口 8081 + 独立库，未碰正式库）：真实 WS 走完 注册→登录→进游戏→`@机器人 list`→`@入侵 start`→传送到入侵者身边→被杀→`@入侵 status`→`@入侵 stop`。结果：13 名 invader（12 众+1 帮主）全部生成、垃圾话与击杀嘲讽触发、全服播报带双方名字、阵亡 1/参战 1 入账、清场 13、结算横幅与 JSONL 一致；BGM 未配置时零下载。日志样本保留在 `data/invasion-logs/2026-12-07.jsonl`（113 行，最后一轮 28 行，事件分布见文件）。
- **光头帮遇活动怪先打怪（2026-12-07 晚，跨 mod 通用联动）**：用户要「光头帮遇怪物入侵会先打怪，再说『咱们的事先放一放』」。核心**不含活动名**：`Monster` 加通用 `event_tag: str`，攻城刷怪时置 `MOD_ID`；invader bot 加 `priorityEventTag` 配置——视野内有该标记的怪就优先打（**绕过 sanctuary 禁区**，否则攻城把 bot 传进城中心后功能失效），切目标时 `say_event("eventFight")`，怪没了自动回落打真人。台词在 `invaders.txt` 配 `line.eventFight=…`（{name}=怪名），默认空=关闭。**坑**：配置解析把 key 全 `.lower()`，驼峰 `line.eventFight` 变成 `eventfight`，而 `say_event("eventFight")` 查驼峰 → 台词永不播；解析器已对已知驼峰名 `eventfight→eventFight` 做还原映射（其余 spot/low/retreat 小写事件不受影响）。验证 `test_bots` 43/0、`test_mod_invasion` **56/0**。
- **用户实测行为修复（2026-12-07 晚，坑⑧）**：`scripts/test_bots.py` 新增 3 段共 10 条断言——距 2 格不出手且继续贴近 / 贴 1 格才挥刀；正后方被占仍连续走 8 步且方向均远离；同据点 6 只生成互不相邻。当前验证：`test_bots.py` **43/0**、`test_mod_invasion.py` **56/0**、`test_mod_siege.py` **107/0**、`test_pyserver.py` **152/0**，`py_compile`/`git diff --check` 干净。
- **部署（2026-12-07 用户授权上线）**：`mods/mods.server.json` enabled 追加 `foreign-invasion`；`deploy_image.sh` 一步完成——核心改动（`bots.py`/`service.py`/`world.py`/`world_extra.py`）进镜像，脚本按 server 清单自动 scp mod 目录并 `docker compose up -d`。本地 `mods/mods.json` 与线上 `mods.server.json` 均已启用。`.gitignore` 已为 foreign-invasion 开整目录白名单。首次上线后可用 `@入侵 start` 立即开一场 GM 测试（强制场次不被排期窗口终止），测完 `@入侵 stop` 清场。

## 12. 用户拍板的「与原版不一致」决定（2026-12-08，务必长期保留）

用户明确说「这些跟原版不一致，需要记住这个决定」。以下三项均为**有意定制**，不是待修 bug；后续任何人做「原版对齐」清理时必须跳过它们，**不要「修回原版」**。涉及文件：`gamedata/mud2/DB/Monster.csv`、`pyserver/world.py`、`frontend/scene/PlayScene.mjs`。

1. **弓箭手守卫去掉 AC/MAC（原版弓箭护卫 AC30/MAC30）**。`Monster.csv` 三行 race112（弓箭手 / 弓箭护卫 / 恶魔弓箭手）AC 与 MAC 均改为 0。动机：原版 AC30 让攻城怪的 DC 掷点恒 ≤0，守卫 2000HP 一点血都掉不了，之前靠 mod 的 `siege_min_damage` 保底伤害绕过；现在从数据层根治。影响：守城怪能被正常打掉血，玩家火球/魔法也不再被 MAC 扣成 0。`guard_min_damage` 保底仍保留（`raw>0` 时 `max` 不生效，无副作用）。
2. **弓箭守卫主动攻击视野内无主野怪**（`pyserver/world.py::_resolve_target` 守卫分支）。原版 `TGuardUnit.IsProperTarget` 只认「被打 / 对方锁定 112 守卫 / PKLevel≥2」，静止野怪不会被主动打。本服改为：守卫额外主动锁定 `race≥80`、非守卫类、`exp>1`（排除练功师/城门/栗子树摆设）、非潜地石化的无主野怪。**保留**原版三条件还击分支；**有主召唤物仍按原版三条件**（城里的守卫不会主动打玩家宝宝）。测试 `scripts/test_guard_vs_wild.py` 20/0 覆盖。
3. **守卫小地图不画红点**（`frontend/scene/PlayScene.mjs::_renderMiniMap`）。`e.race ∈ GUARD_RACES{11,12,20,112}` 的实体画黄色友方点（与 NPC 同色），与真正攻城怪的红点区分；自家宝宝仍是蓝点。基于服务端 `brief_json().race`。注：race112 的栗子树（摆设）也会显示成黄点，符合「友方设施」语义。

**测试基线（本轮）**：守卫 20/0、攻城 mod 131/0、bots 43/0、入侵 56/0、pyserver 152/0、tick_systems 191/1（MonItems 尾随空格为 HEAD 既有失败）、all_messages 120/3+bot 9/1（技能修炼点/消息覆盖/Bot 还手均为 HEAD 既有失败）、`node --check frontend/scene/PlayScene.mjs` 通过。

**结算坑（2026-12-08 用户实测「怪杀完了不结算」）**：本地日志显示活动共刷 56 只、只记到 41 只击杀——第 2 波 15 只沃玛勇士落在 `(649,646)` 东门，离主战场 `(334,266)` 400+ 格，玩家杀完城里的怪仍有活怪，`wave_index` 到末尾但 `_alive_count()≠0`，自动结算一直不触发。已把第 2 波落点挪回主战场 `(334,266)`（与「波次中心必须等于传送落点」拍板一致），并给 GM `@攻城 status` 增加「漏怪=名字(坐标)」前 3 只诊断。**排查口径**：结算条件是「全部批次刷完 且 全部活动怪死亡」，缺一不可；玩家说「杀完了」先用 status 的存活/漏怪字段核实，别直接改结算判定。

## 13. mods/CLAUDE.md 与部署门禁（2026-12-08）

新增 `mods/CLAUDE.md`（mod 目录 Agent 规则，C 类）：文档/草稿只放 `mods/` 根、绝不进 mod 子目录（`deploy_image.sh` §3a 对 enabled mod 整目录 scp），本地 `mods.json` 与 `mods.server.json` 的分工，未经授权不同步服务器 mod 配置。配套在 `deploy_image.sh` §3a 加机械门禁：任一 enabled mod 目录内出现 `*.md` 即报错中止，防止 Agent 文档被整目录带上服务器（现有 7 个 mod 目录实测无 .md，不误伤）。本轮未提交、未部署。

### 10.7 活动状态快照 eventStatus（2026-12-08，登录恢复 + 常驻指示器）

**引擎层通用能力**。解决「BGM/公告只在活动开始的瞬间广播，掉线重连或活动中上线的玩家什么都收不到」的问题。核心新增活动状态登记表，mod 注册快照，核心负责登录单播；前端新增常驻胶囊指示器。任何 mod 想要「活动中可加入」都照此接入。

- **核心 API（`pyserver/world.py`）**：`GameWorld.set_event_state(event_id, snapshot | None)` 注册/覆盖/注销快照（注销时广播收态 `{"type":"eventStatus","id","active":false}`，且只在真的删掉时才广播）；`push_event_status(p)` 登录/重连时把全部快照单发给该玩家（`service.py` enterGame 在 `afk.on_login` 之后调用）。快照字段全通用：`{id, title, phase("notice"/"countdown"/"running"), ends_at_ms, bgm, bgmUrl, hint, details:[{label,value}]}`——**`ends_at_ms` 在发送时刻换算成 `remaining` 秒**，晚登录的玩家拿到的剩余时间永远新鲜，客户端按本地时钟自走，绝不轮询网络。
- **消息 `eventStatus`（服务端→前端）**：`set_event_state` 每次调用都全服广播（调用方必须只在真变化时调）；`remaining>0` 前端显示 MM:SS，`phase=running` 阶段色点红色。`bgm`/`bgmUrl` 存在时 SoundManager 走 `setBgmUrl`/`setBgm` 幂等播放（同 URL 不重播）——**BGM 恢复就靠这条**。收态（`active:false`）只收指示器，BGM 回落仍由 mod 的 `eventBgm(key:null)` 负责。旧前端静默忽略。
- **前端落点**：`SoundManager.mjs` 加 `case 'eventStatus'`（只管音频）；`PlayScene.mjs` 加 `case 'eventStatus'` + 右上角常驻胶囊 `eventStatusEl`（`right:130px top:4px`，避开小地图；阶段色点+标题+MM:SS）+ 点击展开详情面板 `eventStatusPanelEl`（阶段/剩余/`details` 逐行/`hint`），`textContent` 构建不拼 HTML，`onExit()` 清定时器。与 `eventCountdown`（预告大字倒计时）互补并存。
- **mod 义务（两个现有 mod 同构，`logic/siege.py` / `logic/invasion.py` 各约 30 行）**：①`_push_state(snapshot|None)` 薄封装（旧核心 `AttributeError` 静默降级）；②notice/countdown/running 转变点注册快照，`_stop` 注销；③running 期用**签名比对**（攻城=`(wave_index, alive)`、入侵=`(alive, losses, kills)`）只在真变化时更新；④**running 快照必须带 `bgmUrl`**——它整份覆盖 countdown 快照，中途登录的玩家只拿得到 running 版，缺了就恢复不了活动曲（本轮实测踩坑）；⑤窗口结束时刻 `_window_end_ms()`：强制场次按窗口时长，自动场次按 `end_min` 当天换算（跨午夜 +24h）。
- **拍板（2026-12-08 用户）**：详情面板仅公共数据（批次/存活/战果统计），个人击杀列二期候选；指示器形态=常驻胶囊+点击展开。
- **验证**：`test_mod_siege` 139/0、`test_mod_invasion` 61/0（新增 8+6 条断言：countdown/running 快照、登录单播恢复、无变化不重复广播、结束注销收态、结束后登录无消息）；实服 E2E 双客户端 10/0（GM 开活动→A 胶囊出现/详情展开/BGM 切曲；B 活动中上线→胶囊自动出现+面板数据完整+**浏览器实际把活动曲切到 SoundManager**；@攻城 stop 两端胶囊收掉、无脚本错误）。

## 14. 活动中登录恢复 BGM + 常驻状态指示器（2026-12-08）

**根因**：事件通道三条消息（§10.1）都是「广播即忘」——`broadcast_all` 发完不留状态；登录链路（`service.py`）也没有任何活动快照补发。玩家掉线重连或活动开始后才上线，收不到 `eventCountdown`/`eventBgm`，既不切 BGM 也没有任何提示（用户报障原话：活动开始后上线「就没有触发，也没有提示」）。战斗期（running）此前没有任何 HUD 展示。

**改动**：
- **核心**：`world.py` 登记表 `event_states` + `set_event_state`/`push_event_state`（契约见 §10.7）；`service.py:570` 登录链路在 `afk.on_login` 后补发快照。
- **前端**：`SoundManager.mjs` `case 'eventStatus'` 恢复 BGM；`PlayScene.mjs` 常驻胶囊 + 点击详情面板（§10.7 前端落点）。
- **mod**：`siege.py`/`invasion.py` 同构接入（§10.7 mod 义务④ 的 bgmUrl 覆盖坑是本轮实测发现并当场修复的）。
- **向后兼容**：`eventStatus` 是纯追加消息，旧前端忽略、旧 mod 不注册——混合部署安全。核心与前端在镜像内，mod 目录走 scp，部署两步缺一不可（§10.5）。

**测试基线（本轮）**：`test_mod_siege` 139/0（+8 条）、`test_mod_invasion` 61/0（+6 条）、`test_pyserver` 152/0、`test_tick_systems` 191/1（MonItems 尾随空格为 HEAD 既有失败）、`test_all_messages` 120/3+bot 9/1（均为 HEAD 既有失败）、`test_guard_vs_wild` 20/0、`test_audio.mjs` 23/23、`py_compile` + `node --check` 干净；实服 E2E（Playwright 双客户端，探针与临时 DB 已按规清理）**10/0**，关键断言：B 活动中上线后 `window.__sound.bgmAudio.src` 已指向 mod 自带 mp3（登录恢复切曲的浏览器级证据）。**未提交、未部署**——上线需：①镜像重建（核心+前端）；②scp 两 mod 目录；③`docker compose restart`。

## 15. 每个 mod 建需求说明 readme.md（2026-12-08，用户要求）

**口径**：每个 mod 目录内建一份 `readme.md`，只写该 mod 的期望与原始需求、不写任何实现细节（实现说明仍在 HANDOFF-MODS.md）；新建 mod 必须先有它——用户没说清第一性需求时先提问确认，不得编造。7 个现有 mod（chenchen/chenchen5/ddtl-sample/foreign-invasion/monster-siege/shiwang-gate/wagon）已按用户口述润色建齐。

**门禁**：规则与判据的唯一实体在 `mods/CLAUDE.md`（第 3、4 条）；配套改动：①`scripts/deploy_image.sh` §3a 门禁放行 `readme.md`、其余 `.md` 混入仍中止，整目录 scp 后统一 `find … -name readme.md -delete`（需求文档入库不上服务器）；②`.gitignore` 为被整目录排除的三个实验 mod（chenchen5/ddtl-sample/wagon）加「放行目录→排除内容→放行 readme」三段式，chenchen 补一行，7 个 readme 全部可入库（`git check-ignore` 实测）。**未提交**。

## 16. woma-shiwang-loot 掉落补充 mod（2026-12-08，本地启用，未上线）

**需求**：25-30 级过渡吃力——25+ 装备集中在盟重虫洞/猪洞/祖玛系与沃玛教主身上。用户拍板：目标怪=沃玛系普通怪（沃玛战士/勇士/火焰沃玛，lv30-31，现零 25+ 掉落）+ 尸王（矿区 lv40）；**只加不减**；只投过渡档（NeedLevel ≤26），NeedLevel ≥30 档（骷髅头盔等，40 级人物的装备带）与 boss 味重装备（天尊四件套/天珠项链/幽灵手套）不投，保打 boss 意义；概率分层防倒灌（每件装备保持 教主 > 尸王 > 白野猪统领 > 沃玛小怪）。前期调查结论：白野猪0 在石墓七层量产 28 只/120min 且与本体白野猪共用一张表（content_policy reset 白野猪→白野猪0），故白野猪**不加 buff**（否则小怪数量×boss 掉率）；尸王头/尸王殿/石墓尸王等变体表不动。

- **落点（零代码，MonItems 整文件覆盖分层）**：`mods/woma-shiwang-loot/{mod.json,readme.md,gamedata/Mir200/Envir/MonItems/}`——尸王.txt（基表 46 行全文拷贝+追加 7 条目）与沃玛战士/沃玛勇士/火焰沃玛（基表 19/10/4 行+同款追加）。尸王追加：炼狱/银蛇/魔杖各 1/100、记忆项链/记忆头盔各 1/200、思贝儿/三眼各 1/120；沃玛三小怪：三武 1/500、记忆 1/600、思贝儿/三眼 1/300。`mods/mods.json` enabled 追加（mods.server.json 未动，等授权）。掉落判定链不受 content_policy 影响（reset 名单 5 对不含目标怪，探针已断言）。
- **验证**：`test_pyserver` 152/0；进程内探针 4 项 PASS（带 mod 四表前缀逐条一致+追加精确 / 关 mod 逐字还原 / 基线四表无目标物品 / policy 不误伤）；实服 8082 横幅含 mod、smoke_ws 全通。详细数字与探针脚本留存（`data/tmp/wsl_probe.py`）见 HANDOFF-PYSERVER §274。
- **边界与待拍板**：①**已入库**（用户 2026-12-08 拍板）：.gitignore 照 shiwang-gate 模式整目录放行 `!mods/woma-shiwang-loot/`；②上线=mods.server.json 追加 id + scp mod 目录 + `docker compose restart`，等用户授权；③基表将来本体改动不会自动流进 mod（整文件覆盖），改基表时需人工同步 mod 拷贝；④概率为初值，上线后按掉落 JSONL（world_extra.py:865）实测再调。

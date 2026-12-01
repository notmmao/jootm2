# jootm2 mod 系统交接文档

> **最后更新**：2026-12-01（第一期落地，提交 1a2f4b6，分支 `feat/mod-system`，未部署）
> **定位**：mod 内容包系统的**唯一活文档**——结构契约、开关用法、号段、验证结论、待办都记这里。
> 历史轮次记录在 `HANDOFF-PYSERVER.md` §238 起的相关小节（只读归档性质）；两者冲突时以本文档为准。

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
2. 怪物/NPC 各动作的画幅要一致——GPT 出图常见「攻击帧整体缩小」，生成脚本已做归一（见 §8 §2），自绘 mod 走同一脚本打包即可。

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

- **§1 第一期（2026-12-01，1a2f4b6）**：全量落地 + 上述验证；详细根因与取舍见
  `HANDOFF-PYSERVER.md` §238。示例 mod 生成脚本 `scripts/make_sample_mod.mjs`
  （幂等，可重跑覆盖；ddtl worktree 不在时会报缺 sharp）。
- **§2 首轮用户实测两处观感修复（2026-12-01）**：①「角兽攻击时变小」——GPT 原图攻击帧整体缩水 ~23%（宽高同比例，条带内还有一帧高举姿势顶着条带基准），`make_sample_mod.mjs` 双层归一：条带级（整体画幅偏小的条带按同方向 stand 内容高校正）+ 攻击按帧归一（`ref.normH`，锚点用该帧自己的脚底/中心，k 夹 [0.5,2]，die 倒地不归一）；实测攻击帧高 70~71 与 stand 一致、py 稳定 -44；遗留：高举武器那帧身体在框内仍偏小 ~15%，属原图姿势问题，用户接受不改。②「药水快捷栏偏大」——快捷栏 32×29 按**原始像素**居中（原版图标本就 ≤32×29），mod 图标 48px 溢出；用户拍板不改 PlayScene、从原材料下手：`items` 图标生成规格 48→**29**（对齐原版 UI 格子），dnitems 34 不变。**由此立规：mod 的背包图标必须 ≤32×29。**

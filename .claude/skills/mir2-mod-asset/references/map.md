# AI 生成地图：从出图到进游戏（已实测 2026-12-04）

本文只写**地图**这条支线。NPC / 怪物 / 物品仍走 `SKILL.md` 主流程与 `spec.md`。

运行时契约（`mod.json` 分层、图集 JSON 格式）以仓库根 `HANDOFF-MODS.md` 为准。本文记录的是「AI 出图 → `.map` → mod → 游戏内看见」这条链路里已经跑通的机制与判据。

## 0. 先认清一个硬事实：生图模型不出指定尺寸

实测 ChatGPT 两轮（0410 原图、`V2/木质车厢红毯内景.png`）都固定输出 **1536×1024**，且 second 轮画的是**透视场景参考图**，不是逐格对齐的 40×40 网格图。写提示词要求「每格 48×32、严格对齐」没有用。

因此有两条可行路线，**不要试图让模型直接吐出逐格 tile 索引**：

| 路线 | 真值来源 | 产物 | 适用 |
|---|---|---|---|
| **A. 整图直切**（实测可用，推荐） | PNG 为真值；JSON 只提供尺寸/可行走/出生点等元数据 | `.map` 的 obj 帧号指向**自定义图库**，每格 48×32 拼回原图 | 视觉优先，想直接用 AI 的画 |
| **B. 语义网格烘焙**（链路通，材质近似） | JSON 的 `grid` 为真值；PNG 只作视觉参考 | `.map` 的 obj 帧号指向**现有 objects.wil** | 想与原版素材风格统一、复用现有图库 |

路线 A 就是用户说的「全图烘焙」思路的落地形态：功夫花在预处理（切图 + 写 `.map`），引擎零改动。路线 B 的材质是近似替代（红毯→红砖、长椅→柜台），需要人工扩充材质→帧号表才能贴近参考图。

**关键设计**：让 AI 只输出「人看的参考图 + 机器读的语义 JSON」，索引/帧号这类精确数字绝不交给模型生成。

## 1. 两条路线共用的输入 JSON

实例：`data/map/远行马车/V2/v2.json`。字段：

```json
{
  "name": "远行马车", "width": 40, "height": 40,
  "palette": { ".": {"tile":"木地板","walkable":true,"layer":"floor"}, "...": {} },
  "grid": ["每行 40 个字符，共 40 行", "..."],
  "spawn": {"x":20,"y":20},
  "portals": [], "monsterSpots": [], "npcSpots": []
}
```

判据（不过就不要往下走）：
- `grid` 行数 == `height`，每行长度 == `width`，字符全部出现在 `palette` 中。
- `spawn` 落在 `walkable=true` 的格上。
- 路线 A 中 `palette` 的 `walkable` 决定 `.map` 的阻挡位，即使图片里看起来能走也以 JSON 为准。

给生图模型的提示词要点（实测后修正版）：

```
【画布】宽 1920 像素、高 1280 像素（= 40×48 × 40×32）。
【画面】平视矩形场景，不要透视、不要网格线、边框、坐标、编号、文字、水印。
【图例】只使用下列材质：. 木地板 / , 中央红毯 / # 墙壁 / B 长椅 / C 行李箱 / W 车窗 / L 壁灯 / D 车门。
【输出】同时给出 JSON：grid 40 行 × 40 字符，每格字符与该格画面内容一致。
```

说明：模型多半仍会画成透视参考图，这不影响路线 A——PNG 会被脚本强行缩放铺满到 1920×1280 再切格。

## 2. 路线 A：整图直切进游戏（零引擎改动）

### 2.1 链路原理（这是整套方案的核心，不要改动）

`.map` 每格 12 字节，列优先 `(x*height + y) * 12 + 52`。偏移含义：

| 偏移 | 字段 | 本方案取值 |
|---|---|---|
| +0,+2,+4 | bng / mid / obj（u16） | bng=mid=0；obj = 帧序号+1 |
| +6 | doorIdx（i8） | `D` 格写 `0x81`，其余 0 |
| +10 | **objFileIdx（i8）** | **写 105 → 前端选 `objects106` 图库** |
| +11 | light（i8） | 0 = 默认视野黑，见 §2.5 |

三个关键机制，均已在代码中核实：
1. `frontend/map/Maps.mjs`：tile 偏移 +10 的字节 N → `objFile = N+1`（0 → `objects`）。
2. `frontend/map/MapActor.mjs:_libKey('objects', objFile)` → 图库 key `objects(N+1)`；48×32 纹理走小对象通道，按格对齐铺满（`sy(gy)+32-32`）。
3. `pyserver/gamedata.py:read_map` 只读 bng/mid/obj/doorIdx，`objFileIdx` 被 padding 跳过 → **服务端零改动**。

`mod.json` 声明该 key 指向 AI 图集即可，无需 `from`/`base`：

```json
{"images": {"objects106": {"a": "Data/wagon.json"}}}
```

### 2.2 槽位选择：不能随便挑 `objectsN`

对全部 656 张地图扫描 `objFileIdx` 字节的结果：正常游戏地图只占用 `objects2`–`objects10`（字节 1–9、12）；`objects106`（字节 105）只在 `EV003` 活动模板图里出现 1 次。因此选 **105**。

换槽位前重跑扫描确认空闲；不要占用 1–9、12。EV003 若进入会有约 1 格串图，可接受。

### 2.3 执行命令

```bash
# 1) 切图：PNG → 1600 帧 48×32 图集 + .map（objFileIdx=105）
D:/Python310/python.exe scripts/map_cut_direct.py \
  --png "data/map/远行马车/V2/木质车厢红毯内景.png" \
  --json "data/map/远行马车/V2/v2.json" \
  --out "data/map/远行马车/V2/direct" \
  --name 远行马车 --id MCH02 --objfile 105

# 2) 手工搭 mod（产物在 data/ 下，需复制进 mods/<id>/）
#    mod.json 的 images.objects106 指向 Data/wagon.json
#    atlas 的 image 字段改 ASCII 文件名（中文名会遇到 URL 编码问题）
#    gamedata/Mir200/Map/MCH02.map + Envir/MapInfo.txt 写 [MCH02\t远行马车]

# 3) 校验注册（脚本探针：ModSet.load → map_entries / resource_entries / read_map）
# 4) 预览：tools/map_preview.html 选目录，atlas.mode=direct + map.cells 自动逐格贴图
# 5) 本地进游戏验证
D:/Python310/python.exe -m pyserver --port 8080 --db data/wagon-test.db --no-bots
```

`mods/wagon/` 是现成的完整实例（本地未入库）：`mod.json`、`Data/wagon.png|.json`、`gamedata/Mir200/Map/MCH02.map`、`Envir/MapInfo.txt`。

### 2.4 预览工具（`tools/map_preview.html`）

单文件、原生 JS、File System Access API 选目录。读 `map.json` + `Data/<name>.json/png`：
- 普通模式：字符画 + 图集，等距/平面双视图、缩放平移、图例、spawn/portal/monster 标记。
- **逐格贴图模式**：检测到 `atlas.mode === 'direct'` 且 `map.cells` 存在时自动切平面视图，每格直接 `drawImage` 对应帧，跳过对象层——这是验证路线 A 切格是否正确的必备环节。

自动化验证用 Playwright（**只在 `D:/Python39/python.exe` 安装**）：起本地 `http.server`，注入 mock 目录句柄绕过文件选择框，再截图。

### 2.5 两个必须记住的边界

1. **迷雾**：AI 切出来的格 `light=0`，进游戏默认视野全黑（第一版截图全黑，一度误判为纹理没加载）。诊断判据：中心像素是木色 `[91,41,30]` 说明图已渲染，只是被迷雾盖住。调试用 `localStorage.jootm2.noFog=1` 后重载；正式使用要在 `map_cut_direct.py` 里给每格写 `light` 字节（偏移 +11），这是尚未实施的待办。
2. **遮挡**：AI 图作为 obj 层绘制在角色之下，角色不会被画进图里的长椅、墙壁遮挡。这是零引擎改动方案的固有代价；要恢复遮挡必须回到 obj 贴片方案（即路线 B 或人工拆物件层）。
3. **进入方式**：当前靠管理员 `@移动 MCH02 20 20` 进入（`MapInfo.txt` 只登记标题）。要玩家从主城正常进入需补门连接行。

验证取数的正确姿势：管理员账号 `player`；测试库需先注册角色；传送后截图四角度（中央/前/后/侧）。诊断可查 `window.__getLib`：`getLib('objects106')` 应有 1600 帧，纹理 48×32，`_texCache` 有约 971 项。唯一 404 是可选的 `fixes.json`，无害。

## 3. 路线 B：语义网格烘焙

```bash
D:/Python310/python.exe scripts/map_bake.py \
  --json "data/map/远行马车/V2/v2.json" --id MCH01 \
  --out "data/map/远行马车/V2/out" \
  --frames "data/map/远行马车/V2/out/frames.json"
```

- 默认材质表在脚本内，`--frames` 用 JSON 覆盖，例如 `{"B":3706,"C":3719,"#":4586}`。
- 产物：标准 `.map` + `MapInfo.txt` + 用真实 objects.wil 帧合成的 `*_preview.png`。
- 材质帧号从 `scripts/wil_extract.py` 导出的候选联系表里人工挑；这一步是唯一需要人眼把关的环节。
- 地面材质要写在 `mid`（smtiles 逐格 48×32），bng 留 0——`MapActor.mjs` 的 bng 按 2×2 块左上角取索引、四格共享一帧。

## 4. 另一种 AI 出图：固定尺寸 sprite sheet

如果用户给的是「4 列 × 2 行、每件物件占满一格」的透明底图（如 `data/map/远行马车/map.png`），用 `scripts/map_sheet_convert.mjs`：

```bash
node scripts/map_sheet_convert.mjs "data/map/远行马车" --cols 4 --cell 128
```

按 alpha 包围盒归一化到统一 128×128 格，产出 `Data/<name>.png|.json`。这与 NPC 拆条同理，但产物是**装饰物件图集**，还不是 `.map`。

## 5. 提交约定（用户 2026-12-04 明确）

- 脚本与预览工具入库（`scripts/map_*.py|mjs`、`tools/map_preview.html`），提交标签用 `[数据]`。
- **mod 内容（`mods/<id>/`）不提交**，留在工作区；与未提交 mod 绑定的回归脚本也不要先行提交（会因断言的是工作区版本而失败）。
- 切图产物在 `data/` 下，被 git 忽略；要随 mod 交付必须复制到 `mods/<id>/`。

# CLAUDE.md（wiki/ 目录）

本文件约束**在 `wiki/` 内改代码时必须遵守的规则**。功能定义、历史决策、服务端 `/site` 挂载、
部署同步、已知边界等内容**不在此重复**，见下表指向的文档。

| 想知道 | 去哪查 |
|---|---|
| wiki 是什么、每期做了什么决策、已知边界 | `docs/WIKI-PLAN.md`（该功能的唯一活文档） |
| 轮次记录、验证数字、提交 hash | `HANDOFF-PYSERVER.md`（末尾追加 `## §N`） |
| 原版游戏行为与 Delphi 蓝本行号 | `GAME.md` |

## 定位

把一棵 gamedata 树一键生成纯静态数据库站（HTML + assets + llms.txt + `.md`），无动态后端。
**产物是生成物，禁止手改**：`data/website` / `data/website-list2` 已被 `data/*` 忽略，
要改站只改 `wiki/` 源码后重跑脚本。

## 分层与改动落点

| 路径 | 职责 | 改什么来这里 |
|---|---|---|
| `gen_website.py` | **只做 CLI 编排**（`resolve_tree` / `PAGES` / `main`），当前 132 行 | 新增页面域时在 `PAGES` 注册；不要往这里塞渲染逻辑 |
| `data/*.py` | 纯数据表，零渲染（公式 / 技能系数 / MapInfo 标志 / 召唤兽规则 / 职业 / 物品分类） | 改数值、改文案 |
| `core/data.py` | 装载 + content_policy 剥离 + 派生索引 | 改数据口径、增派生字段 |
| `core/render.py` | HTML 片段构造器（`table` / `chip` / `toolbar` / `map_link` / `mon_link` / `_frow` / 爆率换算） | 改通用组件 |
| `core/icons.py` | WIL 图标提取 + 地图底图渲染 | 改图标/底图规则 |
| `core/maps.py` | 地图标注覆盖层（环形展开 / 守卫过滤 / MapInfo 标志 chip） | 改标注行为 |
| `pages/*.py` | 页面域，签名统一 `page_xxx(d: Data, out: Path) -> None` | 改具体页面；首页区块拆在 `pages/jobs.py`、`pages/formulas.py` |
| `assets.py` | `CSS` / `JS` / `NAV` / `page()` 页面外壳 | 改样式、导航、head 声明 |
| `llms.py` | 根 `llms.txt` + 分区 `maps|mon|npc/llms.txt` + 各页 `.md` | 改 llms 产物 |
| `compress_website.py` | 无损调色板压缩 | 改体积优化 |
| `rebuild_wiki.py` | 一键 gen → compress →（可选）发布 | 改发布链路 |
| `static/*.html` | 手工维护页，生成时原样复制 | 手写内容（唯一允许不脚本生成的页面） |

## 硬约束

1. **口径必须与游戏同源，不得在生成器里重造公式**：NPC 售价复用 `pyserver/npc_script.py`；
   剥离复用 `pyserver/content_filter.py`；舍入用 `pyserver.util` 的 `delphi_round` / `java_round`。
2. **不 import `pyserver.world`**：会连带加载 DB / rare_mob 等运行期模块，阻断重建。
   经验表用 `core/data.py::load_need_exps()` 以 `ast` 读 `world.py` 字面量。
3. **压缩必须无损**：精确调色板（图像实际 RGB 集合排序）+ 转 P 后回读逐字节校验；
   禁用 `Image.quantize(colors=256, method=ADAPTIVE)`（会重新量化改色）。
4. **`scripts/render_maps.py` 与 `scripts/wil_extract.py` 留在 `scripts/`**（被 wiki 之外的工具依赖），
   `wiki/` 用 `sys.path` 跨目录引用，不要迁进来。
5. **`scripts/` 下四个同名薄转发入口必须保留**（`gen_website.py` / `website_assets.py` /
   `compress_website.py` / `rebuild_wiki.py`）—— `switch_data.py`、`test_content_filter.py`、
   `publish_wiki.sh` 依赖它们。
6. **发布必须带 `--include`**：`list2-publish` 的 `publish.py` 按后缀排除 `.md` / `.txt`。
   用 `rebuild_wiki.include_args()`（按产物目录实际内容生成），`publish_wiki.sh --fast` 走同款逻辑；
   **不改动用户级 skill**。
7. **批量删除保护**：`sync_icons` 全清图标、`compress_website` 清孤儿是数百次 unlink，
   必须把 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD` 写进**本进程** `os.environ`
   （只传子进程 `env=` 不生效）。
8. **`--skip-existing-maps` 只用于同树快速重建**（约 3 分钟 → 4 秒）；切树必须全量重画地图底图，
   否则会留下另一棵树的底图。

## 实现坑（勿重复踩）

- **地图方向**：`.map` 是列优先 `i = x*height + y`，PNG 行优先 `idx[y*width + x]`；写反就是整图转置。
- **地图 PNG 只画纯地形**，怪物刷新点与出入口走详情页 HTML 覆盖层；同坐标的多条 MonGen
  必须环形展开，否则会叠成一个点只露出最上层（`core/maps.py::_map_overlay`）。
- **守卫过滤不是 bug**：`_is_guard_mon`（Race=112 且 Lv≥99，或 Exp≤1 且 Lv≥99）按约定不标注；
  地图无标注只有「缺 `.map`」与「全守卫」两种成因。
- **HTML 与 Markdown 共用一份计算**：如召唤兽逐级表走 `pages/summons.py::_slave_levels()`，
  `llms.py` 只做渲染，不要各算一遍导致口径漂移。
- **新增聚合页要同步三处**：`PAGES` 注册、`llms.py` 的 `md_xxx` + 根 `llms.txt` 列表、`NAV`（若需入口）。
- **Windows 换行**：`Path.write_text()` 默认写 CRLF，会把 `.md` / `.py` 的 diff 变成整文件行尾变化；
  需要保持 LF 时显式 `newline='\n'`。

## 验证

- 解释器与工作目录：一律 `D:\Python310\python.exe`，cwd = 仓库根。
- 回归：`D:\Python310\python.exe scripts/test_content_filter.py`（含 wiki 策略断言）。
- 重构/大改：对 `data/website` 全部产物做 sha256 快照 → 重建 → **逐字节**比对，
  只允许预期的文案/head 差异。比对必须用 `read_bytes().decode()`；
  用 `read_text()` 会吞掉 CR 导致哈希全不匹配。
- 完整链路：`wiki/rebuild_wiki.py`（gen → compress）。`--publish` 前先跑
  `publish.py --dry-run` 核对文件数与体积（上限 60MB）。

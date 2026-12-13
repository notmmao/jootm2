# 离线交易所（#20）方案

> 状态：判据 2026-12-13 用户拍板 + PM 补全默认，待实现。
> 入口：`frontend/afk.html` 新「交易所」页签；后端新模块 `pyserver/exchange.py`。

## 一、需求（用户 2026-12-13 原话要点）

- 可把**背包、仓库**的物品上架交易所，设定交易价格。
- 交易成功扣 **5% 手续费**。
- 最大上架 **10 格**物品（可配置；后续高级账号/VIP 可单独配置）。
- 买入成功后**自动进入仓库**，不受仓库最大容量限制——但超限期间仓库**只能取不能存**。
- 浏览列表要显示**物品属性**。

## 二、已拍板口径

1. **货款去向**：成交后直接进卖家**角色金币**（无中间钱包）。
2. **操作前提**：角色**离线时才能**上架/下架/买入（PM 补充：还须**未在跑离线挂机/托管**——AFK 代理会实时改背包，两边同时动包必出账目错乱；在线或挂机中一律拒绝并提示）。
3. **上架期限**：永久，直到售出或主动下架。
4. **手续费口径**：卖家实收 95%（成交价 100 → 卖家到账 95，平台收 5）。卖家到账 `floor(price×0.95)`，手续费 = price − 到账，保证两数相加恒等于成交价。

## 三、PM 补全默认（用户说"其他的你帮我完善"）

- **托管语义**：上架 = 物品从背包/仓库**移除**、序列化 JSON 存入交易所表（复用 storage 的 UserItem blob 格式）；下架 = 原对象退回**仓库优先、仓库满退背包、都满则拒绝下架**（物品不丢、不复制）。
- **可上架范围**：背包与仓库中任意单件物品（含装备/药品/矿石/技能书）；**身上穿戴中不可**（不碰装备栏）；按件上架，不做合堆。
- **上限**：默认每角色 10 个在售（config `exchange.maxSlots` 默认 10）；账号级预留 override 字段（`dash_accounts.exchange_max_slots`，空=用默认，后续 VIP 单独配），本次只做**结构预留**不做 VIP UI。
- **买入原子性**：买家金币足额校验 → 扣买家金币 → 标记售出 → 卖家入账（卖家此刻离线直接 DB 加 gold，在线走会话同步；上线时以 DB 为准）→ 物品进买家仓库（**允许超过 39 格上限**）。全程单事务，任何一步失败整体回滚。
- **仓库超限规则**：交易所入仓可突破容量上限；超限期间**其他存仓入口**（含 §309 离线存仓 `StorePutExecutor`、游戏内存仓 handler）拒绝存入、只允许取出。判定 = 当前仓库件数 > 上限。游戏内存仓入口本次仅在 handler 加一个超限拒绝（小改动）。
- **浏览列表**：字段 = 物品名、类型（stdMode 归类：武器/防具/头盔/项链/手镯/戒指/药品/矿石/书/其他）、**属性**（模板 dc/mc/sc/ac/mac/min-max + 实例 add* 极品词条，非空才显示）、耐久（当前/上限）、价格、卖家名、上架时间。排序（价格↑↓、时间新→旧）、筛选（类型、名称关键字）、分页。自己上架的商品标「我的」并给下架按钮。
- **防自购**：不能买自己上架的物品。
- **禁止重复上架同一件**：上架后物品唯一存于交易所行，无竞态。
- **审计日志**：`data/ops-logs/exchange/<日期>.jsonl`，kind=`exchange_op`，立即落盘（同股票 stock_op 惯例）。每笔上架/下架/买入/被拒各一条，字段：操作、双方角色、物品快照（名/index/price/dura/add*）、标价、手续费、卖家到账、买家扣款、双方成交前后金币。
- **路由**（复用 dash token + charId 校验体系，同 storage）：
  - `GET /api/exchange/list?token=&charId=`（列表+我的在售+上限状态）
  - `POST /api/exchange/list-item`（上架：from=bag|storage, makeIndex, price）
  - `POST /api/exchange/delist`（listingId）
  - `POST /api/exchange/buy`（listingId）
  - `GET /api/exchange/search?q=`（可选：属性明细已由 list 内联，此路由可省）
- **前端**：afk.html 新页签——上半部「浏览市场」（列表+筛选排序+买按钮，属性悬浮/展开显示），下半部「我的上架」（背包/仓库选物 → 定价 → 上架；在售列表 + 下架）；汇总卡显示「在售 x/10」「金币」「手续费率 5%」。

## 四、数据表（pyserver/db.py 建表，随 init 幂等）

```sql
CREATE TABLE IF NOT EXISTS exchange_listings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  seller_cid INTEGER NOT NULL,          -- 卖家角色 id
  seller_name TEXT NOT NULL,
  item_blob TEXT NOT NULL,              -- UserItem JSON（同 storage 格式）
  item_index INTEGER NOT NULL,          -- 模板 index（列表联查属性用）
  price INTEGER NOT NULL,               -- 标价（金币）>0
  status TEXT NOT NULL DEFAULT 'on',    -- on|sold|delisted
  listed_at INTEGER NOT NULL,           -- epoch ms
  sold_at INTEGER, buyer_cid INTEGER, buyer_name TEXT,
  fee INTEGER, credited INTEGER         -- 售出时记账
);
CREATE INDEX IF NOT EXISTS idx_exch_status ON exchange_listings(status);
```

## 五、验收

1. 单测（`scripts/test_exchange.py`）：上架（背包/仓库来源）、非离线/挂机中拒绝、价格非法（≤0/非整数）拒绝、超 10 格拒绝、账号 override 生效、买入原子（金币不足拒绝/足额成功）、手续费 95/5 恒等、防自购、下架退仓/退包/都满拒绝、仓库超限只能取不能存、卖家离线入账、列表属性字段齐、jsonl 审计每操作一条含被拒。
2. UI E2E（`scripts/test_exchange_ui.py`，Playwright）：挂两角色（离线），A 背包件上架 + 仓库件上架 → B 浏览看到属性 → B 买入 → A 金币 +95%、物品进 B 仓库（仓库塞到超限仍可买、存仓入口被拒）→ 下架流程 → 截图 `data/shots/exchange/`。
3. 回归：`test_pyserver`、`test_afk_storage_sell`（存仓受超限影响的断言更新）、`test_afk_storage_ui` 全绿；`py_compile`、`node --check`、`git diff --check`。

## 六、遗留/风险

- 物品 blob 与 DB 内 MakeIndex 冲突：入交易所后 MakeIndex 保留原值可能与背包/仓库新物品重号——**交易所表按 listing.id 寻物，MakeIndex 仅作展示快照**，退回时重新走 `give_item` 式分配新 MakeIndex（实现时核 storage 退回同款做法）。
- 在线卖家入账同步：本次实现「离线 DB 加 gold、在线走 send gold 消息」两分支，需核 world 的 gold 变更惯例。
- VIP/高级账号差异化上限仅预留字段，无 UI。

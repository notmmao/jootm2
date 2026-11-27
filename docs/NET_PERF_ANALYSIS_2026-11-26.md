# 冷启动网络流量分析与优化方案（2026-11-26 HAR 实录）

来源：`a5e43289cd16dc335.app.workbuddy.host_Archive [26-11-26 13-12-27].har`
场景：Firefox 152，**冷缓存首开**（分享链接域名），打开页面 → 登录 → 选角 → 进入游戏走几步，全程 4 分 17 秒。

## 一、总量画像

| 指标 | 数值 |
|---|---|
| 请求总数 | 839（GET 全部，无 OPTIONS） |
| 累计下载 | **265.3 MB** |
| `.wil` 整文件 200（无 Range） | **12 个文件 / 247.8 MB（93.4%）** |
| `.wil` Range 206 | 570 次 / 线上传输 3.2 MB（原始 8.5 MB，gzip 2.62x，工作正常） |
| WAV 音频 | 10 次 / 16.3 MB |
| MP3 音频 | **105 次全部 404**（4.mp3 试了 45 次、3.mp3 试了 40 次） |
| 页面/JS/JSON/map | ~190 KB（全部 gzip），正常 |

时间线关键点：

```
 0~2.6s  HTML+40个mjs+resources.json+0.map(603KB)+WS          ✅ 健康
 3~10s   选角/UI 纹理按需 Range（gzip）                        ✅ 健康
 5.7s    Prguse.wil 整文件预取 4.2MB（200 无压缩）
 9.3s    ChrSel.wil 整文件预取 18.4MB
18.4s    Tiles.wil  整文件预取 28.5MB   ← 15~20s 窗口下载 29MB
34.9s    Objects.wil 整文件预取 57.2MB  ← 30~55s 窗口下载 56MB，管道被独占
58~69s   Objects6(21MB)、mmap(17MB) 继续整文件预取
104s     BGM wav 才开始下（Game over2 5.9MB，因 mp3 404 回退）
152~234s Hum(38.6MB)/Mon17(16.5MB)/npc(18MB)/Mon3(27.4MB) 预取排队到会话结束
```

结论：**首屏交互链路（Range+gzip+缓存）是健康的；93% 的流量来自 `opfsStore.opfsPrefetch` 的整文件预取，且这些 200 响应完全没有压缩。** 它虽然串行、延迟 2.5s 发队，但一旦开跑就把浏览器 6 条连接长时间占死——BGM、怪物库、走路要用的纹理全被挤到 100 秒以后。

## 二、问题清单（按影响排序）

### P0-1 整文件预取不带压缩（247.8MB → 约 95MB 的现成空间）

- Range 206 有应用层协商压缩（`X-Jootm2-Gzip`，服务端 `pyserver/net.py:481`，实测 2.62x）；
- 但 `opfsPrefetch` 用裸 `fetch(url)` 拉整文件，且服务端整文件路径只对「可压缩文本类型」做 gzip，`.wil` 原样回传；HAR 证实 12 个整文件 200 全部 `content-encoding: none`；
- 同一个文件，切片走 206 是压缩的，整拉走 200 反而膨胀 2.6 倍。

**方案（客户端即可闭环，零服务端改动）**：`opfsPrefetch` 改为**分片压缩预取**——
1. 用已知文件大小（首片 206 的 `Content-Range` 总长已缓存于 `WIL.fileSize` / `assetCache` 记录）把整文件切成 ≤ `RANGE_GZIP_MAX`（2MB）的 Range 段；
2. 每段带 `X-Jootm2-Gzip: 1` 走既有 `scheduler.schedule()`（自动享受 gzip+去重+缓存+让路）；
3. 逐段 `inflateRange` 后 `Blob([...parts])` 合并写 OPFS/IDB。
好处：单段可中断可续（现有 `prefetching` 集合语义不变）；不新增服务端路径；下载量 ÷2.6。
备选（改服务端）：素材打包时离线预生成 `<file>.wil.gz`，整文件 GET 且客户端声明支持时直接回传 `.gz`（省运行时 CPU，双核机不能实时压 57MB，进程内 gzip 缓存也装不下）。分片方案不需要它。

### P0-2 Audio mp3 全量 404 → 回退下载 10 倍体积的 wav

- 线上 `/resources/Audio/*.mp3` 105 次请求**全部 404**；但仓库 `resources/Audio/` 有全部 723 个 mp3（含 1.mp3/3.mp3/102.mp3 等涉事文件）→ **线上 resources 卷挂载缺 Audio 目录**（Dockerfile 注明 `resources/ 由卷挂载`，卷是旧版本，没同步新目录）；
- 后果链：每次音效 `mp3 404 → onError → 回退 wav`。索引实测 mp3 全量 14.2MB vs wav 198MB（13.9x）；本次 BGM 三首裸 wav 就 15.9MB，且 3.mp3/4.mp3 这种高频脚步声被**反复试错 40+ 次**。

**方案**：
1. **部署侧（根治）**：把 `resources/Audio/` 同步进线上卷；`scripts/deploy_image.sh` 增加校验——`resources/Audio` 文件数与 `audio_map.json` 的 `stats.mp3Files` 对不上就中止部署并报「素材卷不完整」。
2. **客户端防御**：`SoundManager._template()` 里对「primary 失败且已回退成功」的 URL 记入 `deadMp3:Set`（会话级），同一 URL 不再发第二次请求、直接用 wav。杜绝 45 次重复 404。
3. 索引一致性：`audio_map.json` 的 `missing`（15 个编号）保持静默跳过（现有逻辑已如此），但 mp3 表项与实际文件的一致性应由 `convert_audio.py` 生成时校验。

### P1-1 预取不分价值：mmap.wil 17MB 只为一格小地图

本次 12 个整文件预取里，性价比最差的一批：

| 文件 | 整文件预取 | 会话内 Range 实际需求 |
|---|---|---|
| mmap.wil（小地图库） | 17.0 MB | 1 次 ≈0.4MB（小地图缩略图只用几十格） |
| Objects6.wil | 21.2 MB | 2 次 |
| Mon17.wil | 16.5 MB | 24 次（零散小图） |
| Hair.wil | 0.55MB 预取 + **89 次 Range 共 0.65MB 重复流量** | — |

**方案**：预取加「价值闸门」，按素材包分层：
- 整文件 > 8MB 的库（Objects/Tiles/Hum/Mon3/npc…）：仅当**空闲**（见 P1-2）才预取，且优先级按 `resources.json` 里该库被地图引用的广度排序；
- mmap.wil / 小地图专用库：**永不整文件预取**（小地图按需 Range 即够，整库 17MB 换几十张 64×64 小图不值）；
- 整文件 < 1MB 的小库（Hair/SmTiles/Prguse2…）：命中分片后立刻预取（本来就是零头，还能消掉 Hair 那种 89 次重复 Range——预取完成后 `scheduler._run` 一级 OPFS 命中即零网络）。

### P1-2 预取不与游戏进程抢带宽（串行 ≠ 让路）

`opfsPrefetch` 只有「链式串行 + 2.5s 延迟」，没有暂停概念：进图后走路要拉的 Hum/Mon 分片，排在 Objects.wil 57MB 大背景流后面等队。HAR 里 Mon3.wil 到 t=234s 才开始预取、且**会话结束时队列仍未清空**。

**方案**：给预取链加门控——
- `scheduler` 暴露 `isBusy()`（queue.length>0 或有 priority 在飞）；预取每段间隙检查，忙则挂起等待 `idle` 事件；
- 进入 PlayScene / `cancelWarm()` 时暂停预取链（与 `warmState.cancelled` 对齐），场景稳定 10s 无新分片请求后再恢复；
- 已分片化的预取（P0-1 方案天然切段）可在任意段边界暂停/续传，不需要 abort 整个文件。

### P2 次要项（记录在案，暂不动）

- **favicon.ico 404**：加一个 1KB 图标即可，消除每次会话一个 404。
- **`/Wav/*.wav` 用 Range `bytes=0-` 拉全量**：是 `<audio>` 元素行为，无法改压缩；治本靠 P0-2 让 mp3 可用后此路径自然消失。
- **.mjs 40 个模块逐个请求**：合计 gzip 后仅 ~190KB 且 HTTP/2 多路复用，无合并收益，不值得上打包器。
- **206 不进浏览器缓存**是 Chromium 规范行为，`assetCache`+`opfsStore` 两级兜底设计正确，保持。
- HAR 文件本身 383MB 是因为导出时勾选了「包含响应内容」，与线上流量无关；复测导出可不勾选内容（本次分析需要内容头信息，保留无妨）。

## 三、预期效果

| 项 | 现状 | 优化后 |
|---|---|---|
| 冷启动总流量 | 265 MB | **≈100 MB**（预取 247.8→~95，音频 16.3→~1.5） |
| BGM 起播延迟 | t=104s（被预取挤后） | <20s（mp3 命中 + 预取让路） |
| 音频 404 噪声 | 105 次 | 0 |
| 进图后纹理等待 | 排在 57MB 大流后 | 分片段间让路，优先级恢复 |
| 服务端改动 | — | 仅部署校验脚本；（可选）离线 .gz 预生成 |

## 四、落地顺序建议

1. **P0-2 部署修卷 + deploy_image.sh 校验**（当天可做，收益立现）；
2. **P0-1 opfsPrefetch 分片压缩化**（纯客户端，`gfx/opfsStore.mjs` + `gfx/scheduler.mjs` 两处）；
3. **P1-2 预取门控**（与 2 同批做，切段后才有暂停点）；
4. **P1-1 价值闸门**（mmap 名单 + 8MB 阈值，改 `resources.json` 消费侧）；
5. P2 按需。

验证方式：改造后重录同流程 HAR（不勾选响应内容），对比指标 = 总字节、full-200 字节的 content-encoding、Audio 404 计数、首个 BGM/进图时间戳；另用 `window.__diag`/`scheduler.stats()` 与 `opfsGetStats()` 做二次打开零网络回归。

## 五、线上验证（2026-11-27，mir2.notmmao.com）

部署后用 `scripts/probe_cold_start_net.py`（全新浏览器上下文，冷缓存）走
「登录 → 选角 → 进图 → 走动 → 等预取 120s」全流程，**8/8 断言通过**：

- 会话累计下载 **9.4MB**（同场景 HAR 基线 265MB，且那次还没走完预取队列）；
- A：零「整文件裸 GET .wil」——旧 247.8MB 大头路径已不存在；
- B：426/426 WIL 分片全部 X-Jootm2-Gzip，压缩率 2.60x；
- C：mmap.wil 价值闸门生效（仅 1 次 393KB 按需段，无 17MB 整库流）；
- D：分段压缩预取正常发生（Prguse/ChrSel/Objects 按 1MB 段拉取）；
- 段间让路生效：走动期间首屏分片优先完成，预取排后（pending 稳定推进）。

意外收获：线上 `/resources/Audio/*.mp3` 已返回 206 正常播放（零 404、零 WAV
回退）——同步卷时问题 2 一并解决，验证了原分析对「卷缺 Audio 目录」的判断。

// 启动加载层：Loading 界面控制 + 分阶段资源预加载
//
// 目标：公网首次打开时不要黑屏干等，把「必须的等待」显式化成进度条；
// 已缓存的素材全部从 IndexedDB 读，二次打开几乎瞬间完成。
//
// 分层：
//  阻塞阶段  —— 资源清单 / 素材版本 / 缓存初始化 / WS / 音频索引 / 登录+选角首屏纹理
//  后台阶段  —— 登录后延迟低优先级预热全部 WIX 索引 + 出生地图字节（不解析、不抢交互）

import { getLib } from '../image/Images.mjs';
import { imageKeys, mapUrl } from '../gfx/resource.mjs';
import { assetCache } from '../gfx/assetCache.mjs';
import { loadWholeBytes } from '../gfx/fileCache.mjs';
import { scheduler } from '../gfx/scheduler.mjs';
import { preloadMapTextures, waitIdle, onPreloadProgress } from './mapPreload.mjs';

const ID_ROOT = 'boot-layer';
const ID_FILL = 'boot-fill';
const ID_STATUS = 'boot-status';
const ID_TIP = 'boot-tip';
const ID_PCT = 'boot-pct';

// 登录首屏（TLoginScene）+ 选角首屏（TSelectChrScene）立刻要用的帧。
// 这些帧本来就会在场景渲染时懒加载，这里只是把等待提前到有进度条的阶段。
const LOGIN_FRAMES = [22, 50, 52, 53, 60, 61, 62, 63, 64];       // chrsel 背景 + prguse 窗口/按钮
const DOOR_FRAMES = Array.from({ length: 10 }, (_, i) => 23 + i);  // 开门 10 帧
const SELECT_BUTTONS = [65, 66, 67, 68, 69, 70, 71, 72, 73];      // 选角背景 + 按钮
// 武士男/女各一组站立帧（建角/无角色时的默认立绘）。其他职业由
// SelectCharScene._ensurePortraits 在 characterList 到达后按需补。
const PORTRAITS = [];
for (const sex of [0, 1]) {
    const base = 40 + sex * 120;
    for (let f = 0; f < 10; f++) PORTRAITS.push(base + f);
    PORTRAITS.push(60 + sex * 120);
}

// 阻塞阶段只等「登录界面第一帧真正要画的东西」：ChrSel[22] 背景 +
// Prguse 窗口/按钮。开门动画的 10 张 800×600 大图每张都独占一个 512KB
// 分片，放在启动阶段会让冷启动多下 4MB（模拟公网实测 9s）；它们只在
// 登录成功后才用，交给后台最优先预热即可，输账号的几秒完全够。
const ESSENTIAL = [
    ['prguse', LOGIN_FRAMES.filter(n => n >= 50)],
    ['chrsel', [22]],
];
const BACKGROUND_TEXTURES = [
    ['chrsel', DOOR_FRAMES],      // ① 开门动画（登录成功后立刻要用）
    ['prguse', SELECT_BUTTONS],  // ② 选角按钮
    ['chrsel', PORTRAITS],       // ③ 默认立绘
];

function $(id) { return document.getElementById(id); }

/** 后台预取的完成信号（调试 / 自动化验证用）：window.__warmDone */
export const warmState = { done: Promise.resolve(), started: false, cancelled: false };

/** 取消后台预热（进游戏时调用，把带宽让给首屏地面/对象纹理）。 */
export function cancelWarm() {
    warmState.cancelled = true;
    return warmState.cancelled;
}

// 地图纹理预载进度（调试接口 window.__mapPreload，选角界面也用它显示等待原因）
onPreloadProgress((done, total, label) => {
    if (typeof window !== 'undefined') window.__mapPreload = { done, total, label };
});

export const boot = {
    shown: false,

    begin() {
        this.shown = true;
        this.progress('正在连接服务器…', 0, 1);
    },

    progress(label, done, total) {
        if (!this.shown) this.begin();
        const pct = total > 0 ? Math.max(0, Math.min(100, Math.round(done / total * 100))) : 0;
        const fill = $(ID_FILL), status = $(ID_STATUS), num = $(ID_PCT);
        if (fill) fill.style.width = pct + '%';
        if (status) status.textContent = label || '正在载入…';
        if (num) num.textContent = pct + '%';
    },

    step(label) {
        const fill = $(ID_FILL), status = $(ID_STATUS);
        if (status) status.textContent = label;
        if (fill && parseInt(fill.style.width, 10) < 10) fill.style.width = '10%';
    },

    finish() {
        this.progress('准备就绪', 1, 1);
        const root = $(ID_ROOT);
        if (!root) return;
        root.classList.add('done');
        setTimeout(() => root.remove(), 500);
    },

    fail(message) {
        const root = $(ID_ROOT), status = $(ID_STATUS), tip = $(ID_TIP);
        if (root) root.classList.add('error');
        if (status) status.textContent = message;
        if (tip) tip.textContent = '请检查网络后刷新页面重试（Ctrl+F5 可强制刷新）';
    },
};

// ---- 进场景 Loading 门禁（需求④，2026-12-01） ----
// boot.finish() 会把 Loading DOM 从页面移除；进 PlayScene 时若资源没缓存齐，
// 要把同一条进度条再挂回来。ensureLayer 负责从零重建（样式在 index.html 的
// <style> 里，重建同 id 元素即继承同款外观）。
function ensureLayer() {
    let root = $(ID_ROOT);
    if (root) return root;
    root = document.createElement('div');
    root.id = ID_ROOT;
    root.innerHTML =
        '<div id="boot-title">传奇 MIR2</div>'
        + '<div id="boot-sub">LEGEND OF MIR · 1.80</div>'
        + '<div id="boot-bar"><div id="boot-fill"></div></div>'
        + '<div id="boot-line"><span id="boot-status">正在载入…</span>'
        + '<span id="boot-pct">0%</span></div>'
        + '<div id="boot-tip">首次加载需下载客户端素材，之后自动使用本地缓存</div>';
    // 原生层是 #stage 的子元素（index.html :144），随舞台 transform:scale(k)
    // 缩放；重建层必须挂回同一父节点，否则手机上（k≈0.5）800×600 会以原始
    // 尺寸直接渲染，进度条「突然变大」。stage 不存在时才退回 body。
    const host = document.getElementById('stage') || document.body;
    host.appendChild(root);
    return root;
}

/**
 * 进游戏场景的资源门禁。用法（PlayScene.onEnter）：
 *   const gate = sceneGate('正在载入游戏资源…');
 *   gate.track(lib, indices);                    // 注册一批纹理预取
 *   gate.beginMap(); gate.mapProgress(d, t); gate.endMap();
 *   await gate.promise;                          // 'done' | 'timeout'
 * 语义：
 *  - 宽限期 graceMs 后若仍未就绪、且真实网络 fetch（scheduler.totalRequests
 *    增量）≥ 3，才挂进度条——缓存全命中（内存/IndexedDB/OPFS 本地读，解码稍慢
 *    也不算）永不出现 loading，这正是需求「缓存都在就不显示」；一两个 LRU 尾块
 *    的零星补载不弹条（与旧懒加载行为一致）；
 *  - 全部就绪后淡出放行；
 *  - 硬超时 timeoutMs 直接放行：未取到的帧退回 ActorSprite/MapActor 原有懒加载
 *    兜底，绝不死等；
 *  - localStorage jootm2.preload='0'（关了批量预载）→ 门禁整体跳过，进图走
 *    原懒加载路径，与开关语义一致。
 */
export function sceneGate(label, opts = {}) {
    try {
        if (localStorage.getItem('jootm2.preload') === '0') {
            const noop = () => {};
            return { promise: Promise.resolve('skip'), track: noop,
                     beginMap: noop, mapProgress: noop, endMap: noop };
        }
    } catch { /* 隐私模式：照常启用门禁 */ }
    const graceMs = opts.graceMs === undefined ? 350 : opts.graceMs;
    const timeoutMs = opts.timeoutMs === undefined ? 15000 : opts.timeoutMs;
    let pending = 0, done = 0, total = 0;
    let mapDone = 0, mapTotal = 0, mapOpen = false;
    let shown = false, over = false;
    let settle;
    const promise = new Promise((r) => { settle = r; });
    const paint = () => {
        if (shown) boot.progress(label, done + mapDone, (total + mapTotal) || 1);
    };
    const finish = (how) => {
        if (over) return;
        over = true;
        clearTimeout(timer);
        clearInterval(tick);
        // 立刻把这批新下的分片落盘（与后台预热同口径）。不指望 pagehide：
        // 进完图很快关标签页的会话会丢掉写队列，下次冷启又重下一遍。
        try { assetCache.flush().catch(() => {}); } catch { /* 隐私模式 */ }
        if (shown) boot.finish();
        console.info('[boot] 场景资源门禁放行:', how,
            `(纹理批 ${done}/${total}, 地图 ${mapDone}/${mapTotal})`);
        settle(how);
    };
    const reqs0 = scheduler.totalRequests;   // 真实网络 fetch 基线
    const check = () => {
        if (over) return;
        if (pending === 0 && !mapOpen) { finish('done'); return; }
        // 弹条判据 = 宽限期到了还没就绪，且门禁创建以来真实发起的网络 fetch
        // ≥ 3。注意不能用 active+queue：scheduler 把「OPFS/IndexedDB 本地读」
        // 的 schedule 任务也算在飞，暖缓存下同样有几十条排队，会被误判成要下载。
        // 阈值 3：允许 LRU 尾块的零星补载（一两个分片、几十毫秒完事）不惊动
        // 界面；冷缓存一次进图动辄上百个 fetch，必然弹条。
        if (!shown && performance.now() - t0 >= graceMs
            && scheduler.totalRequests - reqs0 >= 3) {
            shown = true;
            ensureLayer();
        }
        paint();
    };
    const t0 = performance.now();
    const timer = setTimeout(() => finish('timeout'), timeoutMs);
    // 完成判定不能只靠回调（prefetch 的 onProgress 稀疏）：100ms 兜底轮询，
    // 全部任务自然收尾时同样触发 check → 'done'。
    const tick = setInterval(check, 100);
    return {
        promise,
        track(lib, indices) {
            const w = getLib(lib);
            if (!w || !indices || !indices.length) return;
            pending++; total++;
            const step = () => { done++; pending--; check(); };
            w.prefetch(indices).then(step, step);   // 单库失败不拖门禁（懒加载兜底）
        },
        beginMap() { mapOpen = true; check(); },
        mapProgress(d, t) { mapDone = d; mapTotal = t; check(); },
        endMap() { mapOpen = false; if (mapTotal) { mapDone = mapTotal; } check(); },
    };
}

/** 服务端素材指纹 + 清单内容指纹 + 默认出生点；Java 版或接口不可用时退回固定命名空间。 */
export const bootInfo = { version: 'default', manifestVersion: 'default', start: null };

export function getBootInfo() { return bootInfo; }

export async function fetchAssetVersion() {
    try {
        const resp = await fetch('/api/asset-version', { cache: 'no-store' });
        if (!resp.ok) return 'default';
        const data = await resp.json();
        bootInfo.version = data && data.version ? String(data.version) : 'default';
        // 清单指纹单独存：resources.json 经 CDN 缓存 30 天，前端拿它当 ?v= 换 URL。
        bootInfo.manifestVersion = data && data.manifestVersion
            ? String(data.manifestVersion) : 'default';
        if (data && data.start && data.start.map != null) bootInfo.start = data.start;
        return bootInfo.version;
    } catch {
        return 'default';
    }
}

/**
 * 阻塞阶段的必要纹理预取。逐项回报进度，但 DOM 更新做节流，
 * 避免几十个纹理同时完成时反复触发布局。
 * @param {(done:number,total:number,label:string)=>void} onProgress
 */
export async function preloadEssentials(onProgress) {
    const tasks = [];
    for (const [lib, ids] of ESSENTIAL) {
        for (const id of new Set(ids)) tasks.push({ lib, id });
    }
    const total = tasks.length;
    let done = 0;
    const label = '正在载入界面素材…';
    onProgress(0, total, label);
    await Promise.all(tasks.map(async ({ lib, id }) => {
        try {
            const image = getLib(lib);
            if (image) await image.getTexture(id);
        } catch { /* 单张纹理失败不阻塞启动，场景里还有帧回退兜底 */ }
        done++;
        if (done === total || done % 4 === 0) onProgress(done, total, label);
    }));
    onProgress(total, total, label);
    return total;
}

/** 并发受限的小任务池（后台预热用，避免占满浏览器 6 条 HTTP/1.1 连接）。 */
async function pool(items, limit, worker) {
    let cursor = 0;
    const runners = Array.from({ length: Math.min(limit, items.length) }, async () => {
        while (cursor < items.length) {
            const i = cursor++;
            try { await worker(items[i]); } catch { /* 单项失败忽略 */ }
        }
    });
    await Promise.all(runners);
}

/** 只下载并缓存 .map 字节，绝不解析：700×700 的 tile 对象会卡住登录界面主线程。 */
async function warmMap(mapId) {
    const url = mapUrl(mapId);
    if (!url) return;
    await loadWholeBytes('MAP', url);   // 缓存链命中则零网络；失败上抛由调用方静默
}

let mapBytesPromise = Promise.resolve();

/**
 * Loading 阶段就发起 .map 字节下载（不 await，不拖慢首屏）。
 * 公网上 0.map gzip 后约 600KB，却常因与几十个 WIL 分片抢带宽拖到 6~14 秒；
 * 进游戏时 loadMap() 若现下这份字节，就会白等这么久。
 */
export function warmMapBytes(mapId) {
    if (mapId == null) return mapBytesPromise;
    mapBytesPromise = warmMap(String(mapId)).catch(() => {});
    return mapBytesPromise;
}

/**
 * 登录界面显示后延迟执行：58 个 WIX 索引合计不到 1MB，预热后进游戏可省 50+ 个 RTT；
 * 出生地图（0.map ~5.9MB，gzip 后小得多）只暖字节不解析。
 * 用 localStorage['jootm2.preload'] = '0' 可关闭。
 */
export function warmInBackground(delayMs = 400) {
    let disabled = false;
    try { disabled = localStorage.getItem('jootm2.preload') === '0'; } catch { /* 隐私模式 */ }
    if (disabled) return;
    warmState.started = true;
    warmState.done = new Promise((resolve) => {
        setTimeout(async () => {
            try {
                // ① 开门 / 选角界面纹理（登录成功后 3 秒动画立刻要用，先抢完）
                for (const [lib, ids] of BACKGROUND_TEXTURES) {
                    if (warmState.cancelled) return;
                    const image = getLib(lib);
                    if (!image) continue;
                    await pool(ids, 6, async (id) => { await image.getTexture(id); });
                }
                if (warmState.cancelled) return;
                // ② 首屏地图纹理：进游戏最大的一块下载（~16 个 512KB 分片）。
                //    必须紧跟在开门帧之后，不能排在全量 WIX 之后——公网上那 58 个
                //    请求足以把窗口期吃光，导致进游戏时纹理一张都没预热。
                //    .map 字节在 Loading 阶段已并行开下，这里等它落缓存再解析。
                const start = getBootInfo().start;
                if (start && !warmState.cancelled) {
                    await mapBytesPromise;
                    await preloadMapTextures(start.map, start.x, start.y,
                        { miniMapIndex: start.miniMapIndex });
                } else {
                    await warmMapBytes('0');   // 老服务端：至少把 0.map 字节暖进缓存
                }
                // ③ 补齐全量 WIX 索引（合计 <1MB），换了地图也不必再等 RTT
                if (warmState.cancelled) return;
                await pool(imageKeys(), 2, async (key) => {
                    const lib = getLib(key);
                    if (lib) await lib.loadIndex();
                });
                await waitIdle();   // 角色位置触发的精确预载也跑完
                try { await assetCache.flush(); } catch { /* 落盘失败下次再下 */ }
            } catch (e) {
                console.warn('[boot] 后台预热失败', e);
            } finally {
                resolve(true);
            }
        }, delayMs);
    });
}

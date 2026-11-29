// 整文件素材缓存（两级后端：OPFS → IndexedDB Blob）
//
// 为什么在 IndexedDB 分片缓存（assetCache.mjs）之外再加一层整文件缓存：
// - 分片缓存的 key 是精确 Range 区间，换个坐标就是新 key，跨会话命中率很低
//   （实测换图一次仅命中 5 个分片，其余全走网络）；
// - 整文件缓存命中后，任意 Range 直接 blob.slice() 本地取，零网络；
// - IndexedDB 分片层上限 384MB 是刻意保守的（分片小、可淘汰），整文件层
//   交给浏览器配额管理（桌面 Chrome 通常给数十 GB），装得下全量素材。
//
// 后端选择（2026-11-23 修正，重要教训）：
// - **OPFS（navigator.storage.getDirectory）是「安全上下文」专属 API**——
//   https 或 http://127.0.0.1 / localhost 才存在。线上是 http://域名:8080，
//   getDirectory 直接 undefined，首版只实现了 OPFS 后端，导致整层在线上
//   静默失效（__opfs().enabled=false），「载入一遍后直接读」根本没发生过。
//   回归测试跑在 127.0.0.1 恰好是唯一免安全位的地址，所以测试全绿没暴露。
// - 现在 OPFS 不可用/初始化失败 → 自动降级 IndexedDB 存整文件 Blob。
//   Blob 与 File 一样有 .size / .slice() / .arrayBuffer()，调用方零改动。
//
// 设计：
// - 缓存单位是**整文件**（一个 .wil/.wix/.map 一个条目），不是分片；
// - 版本隔离：OPFS 目录名 / IDB 库版本号后缀 = 服务端素材指纹
//   （/api/asset-version）。换资源后旧数据整体删除，不会读到旧字节；
// - 首次访问某 URL 时照常走分片请求（保证首帧快），空闲后**后台整文件预取**
//   写入缓存——本次会话可能用不上，下次打开页就是纯本地读；
// - 预取用 **Range 分段 + X-Jootm2-Gzip 协商压缩**（2026-11-26 公网 HAR 实测：
//   旧版整文件裸 GET 一个不压缩，12 个 .wil 整拉 247.8MB、占 93% 流量，还把
//   浏览器 6 条连接长时间占死，BGM 被挤到 104s 才起播）。同一段字节走 206
//   能压 2.6 倍；切成分段还获得「段间可让路」的暂停点。
// - 两个后端都失败（隐私模式、配额耗尽）才静默降级为纯网络，绝不阻塞游戏。

import { inflateRange } from './gzipRange.mjs';

const ROOT_DIR = 'assets';
let enabled = false;
let mode = null;             // 'opfs' | 'idb' | null
let root = null;             // 当前版本的 assets/<ver>/ 目录句柄（opfs 模式）
let idb = null;              // IDB 数据库连接（idb 模式）
let version = 'default';
const fileIndex = new Map();   // mangleKey(url) -> { name, size, file?: Promise<File|Blob>, dirty }
const prefetching = new Set(); // url（去重后台预取）

// 预取分段大小：对齐服务端 RANGE_GZIP_MAX（2MB，超过则不压）并留一半余量，
// 单段响应 gzip 后约 0.4~0.8MB，够小可比、又不至于段数爆炸。
const PREFETCH_SEGMENT = 1 << 20;
// 段间让路：busyProbe() 返回在飞+排队的分片请求数；忙时最多等这么久，
// 超时后仍走一段（保证活跃游玩期间预取不被永久饿死，只是放慢）。
const PREFETCH_WAIT_MS = 60000;
const PREFETCH_POLL_MS = 400;
// 价值闸门：这几个库整文件对「下次打开页」几乎无用（按需 Range 即够），
// 不值得为它们拉几十 MB。mmap.wil 17MB 只为小地图缩略图的几十格（2026-11-26 HAR）。
const PREFETCH_DENY = [/\/mmap\.wil$/i];

export const opfsStats = { hits: 0, misses: 0, stored: 0, storedBytes: 0,
    prefetches: 0, prefetchBytes: 0, prefetchWire: 0, errors: 0,
    resumedSegments: 0, partialHits: 0 };

// OPFS/IDB 条目名不允许奇怪字符，统一转义；长度截断 + 尾挂 url 哈希防碰撞。
function mangleKey(url) {
    const clean = String(url).split('?')[0];
    let h = 5381;
    for (let i = 0; i < clean.length; i++) h = ((h << 5) + h + clean.charCodeAt(i)) | 0;
    return encodeURIComponent(clean.replace(/^https?:\/\/[^/]+/, '')).slice(0, 150)
        + '.' + (h >>> 0).toString(36);
}

function versionDir(ver) {
    return String(ver || 'default').replace(/[^a-zA-Z0-9._-]/g, '_').slice(0, 60) || 'default';
}

function recount() {
    opfsStats.stored = fileIndex.size;
    let bytes = 0;
    for (const v of fileIndex.values()) bytes += v.size || 0;
    opfsStats.storedBytes = bytes;
}

// ---- 启动：先试 OPFS，失败降级 IDB。无论成败都 resolve，不抛。 ----
export async function opfsInit(ver) {
    version = versionDir(ver);
    let ok = false;
    if (await opfsTryInit(ver)) { mode = 'opfs'; ok = true; }
    else if (await idbTryInit()) { mode = 'idb'; ok = true; }
    if (!ok) {
        console.warn('[wholeCache] OPFS 与 IndexedDB 整文件层均不可用，降级纯网络');
        enabled = false;
        mode = null;
        return false;
    }
    enabled = true;
    // 断点续传：初始化段库、清旧版本半成品、把未完成段恢复到内存供本次会话复用。
    await partsEnsure();
    if (partDb) {
        await partsCleanupOld(version);
        await partsRestore();
    }
    return true;
}

/** 从段库恢复未完成的整文件到 partialFiles（跨会话续传的关键一步）。 */
function partsRestore() {
    return new Promise((resolve) => {
        if (!partDb) { resolve(); return; }
        try {
            const prefix = version + '|';
            const cur = partDb.transaction(PART_STORE, 'readonly')
                .objectStore(PART_STORE).openCursor(IDBKeyRange.bound(prefix, prefix + '\uffff'));
            cur.onsuccess = () => {
                const c = cur.result;
                if (!c) { resolve(); return; }
                const rest = String(c.key).slice(prefix.length);
                const bar = rest.indexOf('|');
                const key = rest.slice(0, bar);
                const start = Number(rest.slice(bar + 1));
                const buf = c.value && c.value.v;
                if (key && Number.isFinite(start) && buf) {
                    let p = partialFiles.get(key);
                    if (!p) { p = { size: 0, parts: new Map() }; partialFiles.set(key, p); }
                    p.parts.set(start, buf);
                    // 段末端即当前已知文件下界；全齐时正好等于 fileSize。
                    p.size = Math.max(p.size, start + buf.byteLength);
                }
                c.continue();
            };
            cur.onerror = () => resolve();
        } catch { resolve(); }
    });
}

async function opfsTryInit(ver) {
    if (typeof navigator === 'undefined' || !navigator.storage || !navigator.storage.getDirectory) {
        return false;   // 非安全上下文（http://域名）——最常见路径，直接走 IDB
    }
    try {
        const base = await navigator.storage.getDirectory();
        const assets = await base.getDirectoryHandle(ROOT_DIR, { create: true });
        // 清掉其他版本的目录（换资源包 = 全量失效，语义与 assetCache 的 version 一致）
        const names = [];
        for await (const [name, handle] of assets.entries()) {
            if (handle.kind === 'directory' && name !== version) names.push(name);
        }
        for (const name of names) {
            try { await assets.removeEntry(name, { recursive: true }); } catch { /* 占用中 */ }
        }
        root = await assets.getDirectoryHandle(version, { create: true });
        // 恢复已有索引（同版本重开页面直接命中）。文件名即 mangleKey 产物，
        // 反查时也用同名 key，无需还原 url。
        // 注意：FileSystemFileHandle 没有 getSize()（那是同步访问句柄的方法），
        // 必须先 getFile() 再读 .size——曾在这里抛 TypeError 导致整层静默降级。
        for await (const [name, handle] of root.entries()) {
            if (handle.kind !== 'file') continue;
            const f = await handle.getFile().catch(() => null);
            if (!f) continue;
            fileIndex.set(name, { name, size: f.size,
                file: handle.getFile().catch(() => null) });
        }
        recount();
        // 请求持久存储（不主动清），失败也无妨
        try { navigator.storage.persist?.().catch(() => {}); } catch { /* noop */ }
        return true;
    } catch (e) {
        console.warn('[wholeCache] OPFS 初始化失败，尝试 IndexedDB', e);
        root = null;
        return false;
    }
}

// ---- IndexedDB 整文件后端（HTTP 域名等非安全上下文下的主路径） ----
const IDB_STORE = 'whole';

function idbOpen() {
    return new Promise((resolve, reject) => {
        if (typeof indexedDB === 'undefined') { reject(new Error('no indexedDB')); return; }
        // 库名带素材版本：换资源包 = 整库失效（与 OPFS 目录版本隔离同语义）。
        // 其他版本库稍后异步删除，不阻塞启动。
        const req = indexedDB.open('jootm2-whole-' + version, 1);
        req.onupgradeneeded = () => {
            const db = req.result;
            if (!db.objectStoreNames.contains(IDB_STORE)) db.createObjectStore(IDB_STORE);
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
        req.onblocked = () => reject(new Error('indexedDB blocked'));
    });
}

async function idbTryInit() {
    try {
        idb = await idbOpen();
        // 清掉其他版本的库（异步、失败无所谓）。databases() 仅 Chrome 有，
        // 没有就只漏一个旧库，不影响正确性（当前库名已按版本隔离）。
        try {
            const all = await indexedDB.databases?.();
            for (const d of all || []) {
                if (d.name && d.name.startsWith('jootm2-whole-') && d.name !== 'jootm2-whole-' + version) {
                    indexedDB.deleteDatabase(d.name);
                }
            }
        } catch { /* noop */ }
        // 只读 key 列表恢复索引；size 在记录里存一份 {b, size} 包装，
        // 避免 init 时把每个 Blob 都拉进内存。
        const tx = idb.transaction(IDB_STORE, 'readonly').objectStore(IDB_STORE);
        await new Promise((resolve) => {
            const cur = tx.openCursor();
            cur.onsuccess = () => {
                const c = cur.result;
                if (!c) { resolve(); return; }
                const v = c.value;
                if (v && v.b) {
                    fileIndex.set(String(c.key), {
                        name: String(c.key), size: v.size || (v.b && v.b.size) || 0,
                        file: Promise.resolve(v.b),
                    });
                }
                c.continue();
            };
            cur.onerror = () => resolve();
        });
        recount();
        try { navigator.storage?.persist?.().catch(() => {}); } catch { /* noop */ }
        return true;
    } catch (e) {
        console.warn('[wholeCache] IndexedDB 整文件层不可用', e);
        idb = null;
        return false;
    }
}

function idbGetBlob(key) {
    return new Promise((resolve) => {
        try {
            const r = idb.transaction(IDB_STORE, 'readonly').objectStore(IDB_STORE).get(key);
            r.onsuccess = () => resolve(r.result ? r.result.b : null);
            r.onerror = () => resolve(null);
        } catch { resolve(null); }
    });
}

function idbPutBlob(key, blob) {
    return new Promise((resolve) => {
        try {
            const tx = idb.transaction(IDB_STORE, 'readwrite');
            tx.objectStore(IDB_STORE).put({ b: blob, size: blob.size }, key);
            tx.oncomplete = () => resolve(true);
            tx.onerror = () => resolve(false);
            tx.onabort = () => resolve(false);
        } catch { resolve(false); }
    });
}

function idbDeleteKeys(keys) {
    return new Promise((resolve) => {
        try {
            const tx = idb.transaction(IDB_STORE, 'readwrite');
            for (const k of keys) tx.objectStore(IDB_STORE).delete(k);
            tx.oncomplete = () => resolve(true);
            tx.onerror = () => resolve(false);
            tx.onabort = () => resolve(false);
        } catch { resolve(false); }
    });
}

function idbAllKeys() {
    return new Promise((resolve) => {
        try {
            const r = idb.transaction(IDB_STORE, 'readonly').objectStore(IDB_STORE).getAllKeys();
            r.onsuccess = () => resolve(r.result.map(String));
            r.onerror = () => resolve([]);
        } catch { resolve([]); }
    });
}

// ---- 预取分段持久化（断点续传） ----
// 服务器带宽窄是核心约束：一次整文件预取动辄几十 MB，中途切后台/刷新/断网
// 若整轮丢弃，下次从头再下 = 同一字节重复烧带宽（2026-11-29 实测缺陷）。
// 现在每段下载成功立即落盘，重开页面跳过已下段；全齐才合并成整文件。
// 库不带版本（避免每次换版重建库），版本前缀放在 key 里，清理按前缀做。
const PART_DB = 'jootm2-prefetch-parts';
const PART_STORE = 'segments';
let partDb = null;

function partDbOpen() {
    return new Promise((resolve, reject) => {
        if (typeof indexedDB === 'undefined') { reject(new Error('no indexedDB')); return; }
        const req = indexedDB.open(PART_DB, 1);
        req.onupgradeneeded = () => {
            const db = req.result;
            if (!db.objectStoreNames.contains(PART_STORE)) {
                db.createObjectStore(PART_STORE, { keyPath: 'k' });
            }
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
        req.onblocked = () => reject(new Error('part db blocked'));
    });
}

async function partsEnsure() {
    if (partDb) return partDb;
    try { partDb = await partDbOpen(); } catch { partDb = null; }
    return partDb;
}

function partPrefix(ver, url) { return ver + '|' + mangleKey(url) + '|'; }

/** 读回某 URL 已落盘的段：Map<start, ArrayBuffer>。 */
function partsLoad(ver, url) {
    return new Promise((resolve) => {
        const out = new Map();
        if (!partDb) { resolve(out); return; }
        try {
            const prefix = partPrefix(ver, url);
            const range = IDBKeyRange.bound(prefix, prefix + '\uffff');
            const cur = partDb.transaction(PART_STORE, 'readonly')
                .objectStore(PART_STORE).openCursor(range);
            cur.onsuccess = () => {
                const c = cur.result;
                if (!c) { resolve(out); return; }
                const start = Number(String(c.key).slice(prefix.length));
                if (Number.isFinite(start) && c.value && c.value.v) out.set(start, c.value.v);
                c.continue();
            };
            cur.onerror = () => resolve(out);
        } catch { resolve(out); }
    });
}

/** 单段落盘。失败返回 false（本段下次仍会重下，但其他段不受影响）。 */
function partsPut(key, buf) {
    return new Promise((resolve) => {
        if (!partDb) { resolve(false); return; }
        try {
            const tx = partDb.transaction(PART_STORE, 'readwrite');
            tx.objectStore(PART_STORE).put({ k: key, v: buf });
            tx.oncomplete = () => resolve(true);
            tx.onerror = () => resolve(false);
            tx.onabort = () => resolve(false);
        } catch { resolve(false); }
    });
}

/** 删掉某 URL 的全部段（整文件合并成功后调用）。 */
function partsDelete(prefix) {
    return new Promise((resolve) => {
        if (!partDb) { resolve(false); return; }
        try {
            const tx = partDb.transaction(PART_STORE, 'readwrite');
            const store = tx.objectStore(PART_STORE);
            const cur = store.openCursor(IDBKeyRange.bound(prefix, prefix + '\uffff'));
            cur.onsuccess = () => {
                const c = cur.result;
                if (!c) return;
                c.delete();
                c.continue();
            };
            tx.oncomplete = () => resolve(true);
            tx.onerror = () => resolve(false);
            tx.onabort = () => resolve(false);
        } catch { resolve(false); }
    });
}

/** 启动时清掉非当前版本的半成品段（换资源后旧段毫无价值）。 */
function partsCleanupOld(ver) {
    return new Promise((resolve) => {
        if (!partDb) { resolve(); return; }
        try {
            const tx = partDb.transaction(PART_STORE, 'readwrite');
            const store = tx.objectStore(PART_STORE);
            const cur = store.openCursor();
            cur.onsuccess = () => {
                const c = cur.result;
                if (!c) return;
                if (!String(c.key).startsWith(ver + '|')) c.delete();
                c.continue();
            };
            tx.oncomplete = () => resolve();
            tx.onerror = () => resolve();
        } catch { resolve(); }
    });
}

// 本次会话内已落盘的段（含历史恢复的），供 scheduler 直接按区间取用。
// 只在内存维护：跨会话的段仍在 IDB 里，opfsPrefetch 启动时读回。
const partialFiles = new Map();   // mangleKey(url) -> { size, parts: Map<start, ArrayBuffer> }

/**
 * 部分整文件命中：请求区间 [start,end] 完全落在已下段内则本地拼出，零网络。
 * 返回 { buffer, total } 或 null。带宽窄时这能让「正在预取中的文件」也被复用。
 */
export function opfsPartialGet(url, start, end) {
    if (!enabled) return null;
    const p = partialFiles.get(mangleKey(url));
    if (!p || start >= p.size) return null;
    const last = Math.min(end, p.size - 1);
    const chunks = [];
    let cursor = start;
    while (cursor <= last) {
        const segStart = Math.floor(cursor / PREFETCH_SEGMENT) * PREFETCH_SEGMENT;
        const seg = p.parts.get(segStart);
        if (!seg) return null;
        const offset = cursor - segStart;
        if (offset >= seg.byteLength) return null;
        const take = Math.min(last - cursor + 1, seg.byteLength - offset);
        chunks.push(new Uint8Array(seg, offset, take));
        cursor += take;
    }
    const out = new Uint8Array(last - start + 1);
    let off = 0;
    for (const c of chunks) { out.set(c, off); off += c.byteLength; }
    opfsStats.partialHits++;
    return { buffer: out.buffer, total: p.size };
}

export function opfsSupported() {
    if (typeof navigator !== 'undefined' && navigator.storage?.getDirectory) return true;
    return typeof indexedDB !== 'undefined';
}

/** 取整文件（Promise<File|Blob>）。未缓存返回 null。 */
export function opfsGet(url) {
    if (!enabled) return null;
    const hit = fileIndex.get(mangleKey(url));
    if (!hit) { opfsStats.misses++; return null; }
    opfsStats.hits++;
    if (!hit.file) hit.file = idbGetBlob(hit.name);   // IDB 惰性读（同一 key 只读一次）
    return hit.file;
}

/** 用整 Blob 填充缓存（幂等：已有则覆盖）。 */
export async function opfsPut(url, blob) {
    if (!enabled || !blob) return false;
    const key = mangleKey(url);
    if (mode === 'opfs') {
        try {
            const old = fileIndex.get(key);
            if (old) { try { await root.removeEntry(old.name); } catch { /* 已没了 */ } }
            const handle = await root.getFileHandle(key, { create: true });
            const w = await handle.createWritable();
            await w.write(blob);
            await w.close();
            fileIndex.set(key, { name: key, size: blob.size,
                file: handle.getFile().catch(() => null) });
            recount();
            return true;
        } catch (e) {
            opfsStats.errors++;
            // 配额满：按插入序清一半，下次再试
            try { await evictSome(Math.ceil(blob.size * 1.5)); } catch { /* 尽力 */ }
            return false;
        }
    }
    // IDB 后端
    if (await idbPutBlob(key, blob)) {
        fileIndex.set(key, { name: key, size: blob.size, file: Promise.resolve(blob) });
        recount();
        return true;
    }
    opfsStats.errors++;
    try { await evictSome(Math.ceil(blob.size * 1.5)); } catch { /* 尽力 */ }
    // 淘汰后重试一次（写失败常见原因就剩配额）
    if (await idbPutBlob(key, blob)) {
        fileIndex.set(key, { name: key, size: blob.size, file: Promise.resolve(blob) });
        recount();
        return true;
    }
    return false;
}

/** 释放约 needBytes（按 Map 插入序 ≈ 最早预取优先）。 */
async function evictSome(needBytes) {
    let freed = 0;
    const doomed = [];
    for (const [key, v] of fileIndex) {
        doomed.push(key);
        freed += v.size || 0;
        if (freed >= needBytes) break;
    }
    if (mode === 'opfs') {
        for (const k of doomed) {
            try { await root.removeEntry(k); } catch { /* 占用中 */ }
            fileIndex.delete(k);
        }
    } else {
        await idbDeleteKeys(doomed);
        for (const k of doomed) fileIndex.delete(k);
    }
    recount();
}

/**
 * 空闲时整文件预取（分段压缩版）：只在下过某 URL 的分片（说明文件确实要用）
 * 且尚未入缓存时发起。
 *
 * 与旧版裸 GET 整文件的三个区别（2026-11-26 公网 HAR 实测驱动）：
 * ① 每段带 Range + X-Jootm2-Gzip，走服务端 206 压缩路径（实测 2.6x），
 *    全量素材预取从 247.8MB 降到 ~95MB；
 * ② 段间有让路点：busyProbe()（scheduler 注入的在飞+排队分片数）非零时等待，
 *    进图首屏/走路拉纹理不再排在 57MB 大背景流后面；等待超过上限仍继续，
 *    保证持续游玩时预取不被永久饿死；
 * ③ 单段失败只丢这次预取（下次分片未命中会再触发），不像整文件那样
 *    断在 56MB 处全白下。
 *
 * @param url       素材 URL
 * @param fileSize  文件总字节（来自触发分片的 Content-Range），<=0 时本轮跳过
 */
let prefetchChain = Promise.resolve();
let busyProbe = null;

/** scheduler 构造时注入：() => 在飞 + 排队中的分片请求数。 */
export function opfsSetBusyProbe(fn) {
    busyProbe = typeof fn === 'function' ? fn : null;
}

function denied(url) {
    const p = String(url).split('?')[0];
    return PREFETCH_DENY.some(re => re.test(p));
}

export function opfsPrefetch(url, fileSize = 0) {
    if (!enabled || !url) return;
    if (fileSize <= 0) return;                 // 不知道大小：等下一次带 total 的分片触发
    if (denied(url)) return;                   // 价值闸门：整库不值得拉
    if (prefetching.has(url) || fileIndex.has(mangleKey(url))) return;
    prefetching.add(url);
    prefetchChain = prefetchChain.then(async () => {
        try {
            await new Promise(r => setTimeout(r, 2500));   // 让首屏分片先走完
            const mk = mangleKey(url);
            // 断点续传：读回上次已落盘的段，已下的直接跳过，绝不重复烧带宽。
            const restored = await partsLoad(version, url);
            let have = partialFiles.get(mk);
            if (!have) { have = { size: 0, parts: new Map() }; partialFiles.set(mk, have); }
            for (const [start, buf] of restored) {
                if (!have.parts.has(start)) {
                    have.parts.set(start, buf);
                    have.size = Math.max(have.size, start + buf.byteLength);
                }
            }
            const prefix = partPrefix(version, url);
            let wireBytes = 0;
            for (let start = 0; start < fileSize; start += PREFETCH_SEGMENT) {
                if (fileIndex.has(mk)) return;   // 等期间被别的路径写入整文件了
                if (have.parts.has(start)) {     // 已落盘：零网络跳过
                    opfsStats.resumedSegments++;
                    continue;
                }
                // ---- 段间让路：游戏分片在飞/排队时等一等 ----
                // 带宽窄：等待上限刻意保持 60s，不缩短去和实时请求抢带宽。
                const waitUntil = Date.now() + PREFETCH_WAIT_MS;
                while (busyProbe && busyProbe() > 0 && Date.now() < waitUntil) {
                    await new Promise(r => setTimeout(r, PREFETCH_POLL_MS));
                }
                const end = Math.min(start + PREFETCH_SEGMENT, fileSize) - 1;
                const headers = { Range: `bytes=${start}-${end}` };
                try {
                    if (typeof DecompressionStream !== 'undefined') headers['X-Jootm2-Gzip'] = '1';
                    const resp = await fetch(url, { headers });
                    // 服务端把越界段钳到 EOF；200 说明 Range 被忽略（异常环境），弃本轮
                    if (resp.status !== 206) return;
                    const body = await resp.arrayBuffer();
                    wireBytes += body.byteLength;
                    let buf = body;
                    if (resp.headers.get('x-jootm2-gzip') === '1') {
                        buf = await inflateRange(body);
                    }
                    // 用 Content-Range 校验段位置，错位（并发替换文件等）宁可弃
                    const cr = /bytes (\d+)-(\d+)\/(\d+)/.exec(resp.headers.get('content-range') || '');
                    if (cr) {
                        if (parseInt(cr[1], 10) !== start) return;
                        if (parseInt(cr[3], 10) !== fileSize) return;
                    }
                    // **立即落盘**：这一段不再依赖后续段成功，切后台/断网也不丢。
                    const ok = await partsPut(prefix + start, buf);
                    if (ok) {
                        have.parts.set(start, buf);
                        have.size = Math.max(have.size, start + buf.byteLength);
                    }
                    // 让出一次事件循环：几百段不至于长时间占住链
                    await new Promise(r => setTimeout(r, 0));
                } catch { return; }   // 断网/掐断：本轮到此为止，已落盘的段下次跳过
            }
            // 全齐才合并成整文件。缺任一段就不入正式缓存，但已落盘段保留待续。
            const parts = [];
            for (let start = 0; start < fileSize; start += PREFETCH_SEGMENT) {
                const b = have.parts.get(start);
                if (!b) return;
                parts.push(b);
            }
            const blob = new Blob(parts);
            if (blob.size !== fileSize) return;   // 不完整不入缓存（宁缺勿错）
            if (await opfsPut(url, blob)) {
                opfsStats.prefetches++;
                opfsStats.prefetchBytes += blob.size;
                opfsStats.prefetchWire += wireBytes;
                await partsDelete(prefix);
                partialFiles.delete(mk);          // 已升级为整文件，释放内存副本
            }
        } catch { /* 任何异常静默，下轮再试 */ }
        finally { prefetching.delete(url); }
    }).catch(() => {});
}

/** 手动清空当前版本缓存（调试 / 用户点「清除资源缓存」）。 */
export async function opfsClear() {
    if (!enabled) return false;
    try {
        if (mode === 'opfs') {
            const names = [];
            for await (const [name, handle] of root.entries()) {
                if (handle.kind === 'file') names.push(name);
            }
            for (const n of names) { try { await root.removeEntry(n); } catch { /* 占用中 */ } }
        } else {
            const keys = await idbAllKeys();
            await idbDeleteKeys(keys);
        }
        // 半成品段一并清掉（Ctrl+F11 深度刷新要真正清空）
        if (partDb) {
            try {
                const tx = partDb.transaction(PART_STORE, 'readwrite');
                tx.objectStore(PART_STORE).clear();
                await new Promise(r => { tx.oncomplete = r; tx.onerror = r; tx.onabort = r; });
            } catch { /* noop */ }
        }
        partialFiles.clear();
        fileIndex.clear();
        recount();
        return true;
    } catch { return false; }
}

export function opfsGetStats() {
    return {
        enabled, mode, version,
        stored: opfsStats.stored, storedBytes: opfsStats.storedBytes,
        hits: opfsStats.hits, misses: opfsStats.misses,
        prefetches: opfsStats.prefetches, errors: opfsStats.errors,
        prefetchBytes: opfsStats.prefetchBytes,
        prefetchWire: opfsStats.prefetchWire,
        resumedSegments: opfsStats.resumedSegments,
        partialHits: opfsStats.partialHits,
        partialFiles: partialFiles.size,
        pending: prefetching.size,
    };
}

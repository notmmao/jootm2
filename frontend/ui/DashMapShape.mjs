// 挂机后台定位面板的「地图轮廓」渲染（无材质，只画可通行图层）。
// 用户 2026-12-10：只显示坐标点太抽象，要体现可通行/不可通行 + 怪物标注。
// 独立简易模块，不依赖游戏客户端的任何 mjs；afk.html 按图缓存调用。
//
// 数据契约（/api/dash/adv/mapshape）：cells = zlib+base64 的 cols*rows 字节串，
// 每字节 = 该降采样块内可走格数百分比（0~100）。怪物点来自 /adv/state 的
// pos.mons（千分比 [[x,y],...]），随 9s 轮询更新。

const _cache = new Map();          // mapId -> shape（切图才请求，省带宽）
const _pending = new Map();        // mapId -> Promise（并发去重）

// 老手机内核（iOS<16.4 Safari、旧 Android WebView/微信内置）没有
// DecompressionStream，轮廓会静默退化成纯点（2026-12-10 用户线上反馈：
// PC 有轮廓、手机只有红点）。探测能力：有则走 zlib（~5KB），无则带
// raw=1 走不压缩 base64（~16KB，切图才请求一次，窄带宽可接受）。
const CAN_DEFLATE = typeof DecompressionStream !== 'undefined';

/** 取某张图的轮廓（内存缓存）。失败返回 null（定位面板退化为纯坐标点）。 */
export async function ensureShape(mapId, token, cid) {
    const hit = _cache.get(mapId);
    if (hit) return hit;
    let p = _pending.get(mapId);
    if (!p) {
        p = _fetchShape(mapId, token, cid, !CAN_DEFLATE)
            .then(shape => {
                if (shape) _cache.set(mapId, shape);
                return shape;
            })
            .catch(() => null)
            .finally(() => _pending.delete(mapId));
        _pending.set(mapId, p);
    }
    return p;
}

async function _fetchShape(mapId, token, cid, useRaw) {
    const q = `token=${encodeURIComponent(token)}` +
        `&charId=${encodeURIComponent(cid)}&map=${encodeURIComponent(mapId)}` +
        (useRaw ? '&raw=1' : '');
    const d = await fetch(`/api/dash/adv/mapshape?${q}`).then(r => r.json());
    if (!d || !d.ok) return null;
    let cells = null;
    if (d.enc === 'raw') {
        cells = Uint8Array.from(atob(d.cells), c => c.charCodeAt(0));
    } else {
        cells = await _unzip(d.cells);
        if (!cells && !useRaw)                    // 解包失败兜底：换不压缩通道重试
            return _fetchShape(mapId, token, cid, true);
    }
    if (!cells) return null;          // 定位退化为纯坐标点
    return { ...d, cells, enc: undefined };
}

// 浏览器原生解 zlib：DecompressionStream('deflate')（Chrome 103+/Safari 16.4+）。
// 后端 zlib.compress 输出是 zlib 封装，'deflate' 正好对应；不支持时回 null。
async function _unzip(b64) {
    try {
        const raw = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
        const ds = new DecompressionStream('deflate');
        const buf = await new Response(
            new Blob([raw]).stream().pipeThrough(ds)).arrayBuffer();
        return new Uint8Array(buf);
    } catch (e) {
        return null;
    }
}

/**
 * 画一帧：轮廓底图 + 怪物红点 + 同图玩家点（本角色金点仍是 DOM #advPosDot，
 * 保持既有断言）。用户 2026-12-10「本地图其他玩家也要能标注」——
 * 蓝点=在线真人，紫点=离线挂机代理；pals 项为 [x, y, afk] 千分比。
 * 与 dot 相同的拉伸比例（y 向下），坐标系一致不会错位。
 */
export function drawPos(canvas, shape, mons, pals) {
    if (!canvas) return;
    const box = canvas.parentElement;
    if (!box) return;
    const cw = Math.max(40, box.clientWidth), ch = Math.max(40, box.clientHeight);
    if (canvas.width !== cw || canvas.height !== ch) {
        canvas.width = cw; canvas.height = ch;
    }
    const g = canvas.getContext('2d');
    g.clearRect(0, 0, cw, ch);
    if (shape && shape.cells) {
        const cw_ = cw / shape.cols, ch_ = ch / shape.rows;
        for (let cx = 0; cx < shape.cols; cx++) {
            for (let ry = 0; ry < shape.rows; ry++) {
                const v = shape.cells[cx * shape.rows + ry];
                // 墙（可走比例 0）= 近黑；可通行 = 金色，越通畅越亮。
                // 通道降采样后多在 25~100 档，用连续映射拉出剪影对比。
                if (v <= 0) {
                    g.fillStyle = 'rgba(14,12,10,1)';
                } else {
                    const a = 0.22 + Math.min(1, v / 100) * 0.60;
                    g.fillStyle = `rgba(232,200,119,${a.toFixed(3)})`;
                }
                g.fillRect(cx * cw_, ry * ch_, Math.ceil(cw_), Math.ceil(ch_));
            }
        }
    }
    if (mons && mons.length) {
        g.fillStyle = '#e87070';
        for (const [mx, my] of mons) {
            g.beginPath();
            g.arc(mx / 1000 * cw, my / 1000 * ch, 2.2, 0, Math.PI * 2);
            g.fill();
        }
    }
    if (pals && pals.length) {
        // 玩家点比怪点略大并描边，方便在怪堆里一眼找出。
        // flag：0=在线真人(蓝) 1=离线挂机代理(紫) 2=AI假人(绿)
        for (const [px, py, flag] of pals) {
            g.fillStyle = flag === 2 ? '#5ecb7a' : flag === 1 ? '#a870e8' : '#5aa0ff';
            g.beginPath();
            g.arc(px / 1000 * cw, py / 1000 * ch, 3, 0, Math.PI * 2);
            g.fill();
            g.strokeStyle = 'rgba(255,255,255,0.7)';
            g.lineWidth = 1;
            g.stroke();
        }
    }
}

/** 便捷入口：确保轮廓就绪并画当前帧（轮廓未到时会先只画怪点占位）。 */
export async function renderPosLayer(canvas, mapId, token, cid, mons, pals) {
    drawPos(canvas, _cache.get(mapId) || null, mons, pals);   // 先画已有缓存
    const shape = await ensureShape(mapId, token, cid);
    if (shape) drawPos(canvas, shape, mons, pals);            // 轮廓到达后重绘
}

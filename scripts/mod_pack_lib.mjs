// mod 美术打包公共库：去底、取帧、排帧、写图集。供 make_sample_mod.mjs（示例 mod）、
// mod_split_sheet.mjs（生图整图拆条）、mod_pack.mjs（按 pack.json 打包）共用。
import { createRequire } from 'node:module';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

// ---- 动作表（frontend/actor/actorData.mjs 的 MA14 / MA50）------------------
// [起始帧, 帧数, 方向内 skip, 源动作]。方向 d 的第 f 帧 = start + d*(count+skip) + f。
export const MA14 = { stand: [0, 4, 6, 'stand'], walk: [80, 6, 4, 'walk'], attack: [160, 6, 4, 'atk'], struck: [240, 2, 0, 'struck'], die: [260, 10, 0, 'die'], death: [340, 10, 0, 'dead'] };
export const MA50 = { stand: [0, 4, 6, 'stand'] };   // NPC：只有站立待机
export const MON_SLOT = 440;
// 原版方向：0 上 1 右上 2 右 3 右下 4 下 5 左下 6 左 7 左上
export const DIRS = ['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw'];
export const MIRROR = { w: 'e', sw: 'se', nw: 'ne', e: 'w', se: 'sw', ne: 'nw' };
// 锚点：格子中心偏下一点。帧的 (px,py) = 角色脚底落在 48x48 格里的位置
export const CELL_X = 24; export const FOOT_Y = 26;

// sharp 不是本项目依赖：按 pack.json 的 sharp 字段 / SHARP_ROOT / 仓库 node_modules /
// 相邻 ddtl worktree 的顺序找一个能用，供下面的脚本共用。
export function loadSharp(hint) {
  const bases = [hint && resolve(ROOT, hint), process.env.SHARP_ROOT, join(ROOT, 'node_modules'), join(ROOT, '..', 'jootm2-ddtl', 'tools')];
  for (const b of bases) {
    if (b && existsSync(join(b, 'node_modules', 'sharp', 'package.json'))) return createRequire(join(b, 'package.json'))('sharp');
  }
  throw new Error('找不到 sharp（PNG 处理库）：在 pack.json 的 "sharp" 字段或环境变量 SHARP_ROOT 指向含 node_modules/sharp 的目录');
}

// ---- 横条 PNG 处理（照搬 ddtl pack-actor.mjs）------------------------------
export async function loadStrip(sharp, file) {
  const img = sharp(file); const { width, height } = await img.metadata();
  const n = Math.max(1, Math.round(width / height));
  const raw = await img.ensureAlpha().raw().toBuffer();
  keyEdgeBg(raw, width, height);
  return { raw, width, height, n };
}
// GPT 偶尔给不透明纯色底（常见黑底）：四角都不透明且颜色相近时，从边缘泛洪抠掉。
// matt>0 时再把紧贴抠掉区域的一圈像素按「离底色多远」算半透明并扣掉底色（去色边）；
// holes>0 时连不与边缘连通的同色封闭块（镂空）一起抠。
export function keyEdgeBg(d, W, H, matt = 0, tol = 48, holes = 0) {
  const at = (i) => [d[i * 4], d[i * 4 + 1], d[i * 4 + 2], d[i * 4 + 3]];
  const corners = [0, W - 1, (H - 1) * W, H * W - 1].map(at);
  if (corners.some((c) => c[3] < 200)) return false;
  const [r0, g0, b0] = corners[0];
  if (corners.some((c) => Math.abs(c[0] - r0) + Math.abs(c[1] - g0) + Math.abs(c[2] - b0) > 40)) return false;
  const diff = (i) => Math.abs(d[i * 4] - r0) + Math.abs(d[i * 4 + 1] - g0) + Math.abs(d[i * 4 + 2] - b0);
  const near = (i) => diff(i) < tol;
  const seen = new Uint8Array(W * H); const st = [];
  for (let x = 0; x < W; x++) st.push(x, (H - 1) * W + x);
  for (let y = 0; y < H; y++) st.push(y * W, y * W + W - 1);
  while (st.length) {
    const i = st.pop(); if (seen[i]) continue; seen[i] = 1; if (!near(i)) continue;
    d[i * 4 + 3] = 0; const x = i % W; const y = (i / W) | 0;
    if (x > 0) st.push(i - 1); if (x < W - 1) st.push(i + 1); if (y > 0) st.push(i - W); if (y < H - 1) st.push(i + W);
  }
  if (holes) {
    // 镂空（手叉腰、呼啦圈围出的洞）不与边缘连通，泛洪够不到：面积 ≥ holes 的同色封闭块一并抠掉
    for (let s = 0; s < W * H; s++) {
      if (seen[s] || !d[s * 4 + 3] || !near(s)) continue;
      const comp = []; const q = [s]; seen[s] = 1;
      while (q.length) {
        const i = q.pop(); comp.push(i); const x = i % W; const y = (i / W) | 0;
        for (const j of [x > 0 ? i - 1 : -1, x < W - 1 ? i + 1 : -1, y > 0 ? i - W : -1, y < H - 1 ? i + W : -1]) {
          if (j < 0 || seen[j] || !d[j * 4 + 3] || !near(j)) continue; seen[j] = 1; q.push(j);
        }
      }
      if (comp.length >= holes) for (const i of comp) d[i * 4 + 3] = 0;
    }
  }
  if (!matt) return true;
  const bg = [r0, g0, b0]; const keyed = new Uint8Array(W * H);
  for (let i = 0; i < W * H; i++) keyed[i] = d[i * 4 + 3] ? 0 : 1;
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const i = y * W + x; if (keyed[i]) continue;
    let edge = false;
    for (let dy = -1; dy <= 1 && !edge; dy++) for (let dx = -1; dx <= 1; dx++) {
      const nx = x + dx, ny = y + dy;
      if (nx < 0 || ny < 0 || nx >= W || ny >= H) continue;
      if (keyed[ny * W + nx]) { edge = true; break; }
    }
    if (!edge) continue;
    const t = Math.min(1, diff(i) / matt);
    if (t < 0.08) { d[i * 4 + 3] = 0; continue; }
    for (let c = 0; c < 3; c++) d[i * 4 + c] = Math.max(0, Math.min(255, Math.round((d[i * 4 + c] - (1 - t) * bg[c]) / t)));
    d[i * 4 + 3] = Math.round(d[i * 4 + 3] * t);
  }
  return true;
}
export function bboxOf(raw, W, x0, w, h, thr = 24) {
  let minx = w, miny = h, maxx = -1, maxy = -1;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (raw[(y * W + x0 + x) * 4 + 3] > thr) { if (x < minx) minx = x; if (x > maxx) maxx = x; if (y < miny) miny = y; if (y > maxy) maxy = y; }
  return maxx < 0 ? null : { minx, miny, maxx, maxy };
}
// 横向锚 = 脚底接触段中心：bbox 底部 15% 高度里，找「最宽的连续实体列段」（alpha>140，
// 影子 alpha 110 已排除；贴地的道具如篮球是独立窄段，取最宽段即回到双脚中心）。
// 原版锚点画在帧数据里、语义就是「双脚踩在格子中心」；用内容外框中心会被单侧道具
// （拍球的球在右、跳绳的手柄偏一侧）推向左/右（用户 2026-12-02 实测身体左偏）。
export function feetCx(raw, W, bb) {
  const h = bb.maxy - bb.miny + 1;
  const y0 = Math.max(bb.miny, bb.maxy - Math.max(2, Math.round(h * 0.15)) + 1);
  const col = [];
  for (let x = bb.minx; x <= bb.maxx; x++) {
    let any = false;
    for (let y = y0; y <= bb.maxy; y++) if (raw[(y * W + x) * 4 + 3] > 140) { any = true; break; }
    col.push(any);
  }
  let bestS = -1, bestE = -1, s = -1;
  for (let i = 0; i <= col.length; i++) {
    if (i < col.length && col[i]) { if (s < 0) s = i; continue; }
    if (s >= 0) { const e = i - 1; if (bestS < 0 || e - s > bestE - bestS) { bestS = s; bestE = e; } s = -1; }
  }
  if (bestS < 0) return (bb.minx + bb.maxx + 1) / 2;
  return bb.minx + (bestS + bestE + 1) / 2;
}
const stripCache = new Map();
export async function strip(sharp, rawDir, pre, act, dir) {
  const key = [rawDir, pre, act, dir].join('|'); if (stripCache.has(key)) return stripCache.get(key);
  const file = (name) => join(rawDir, name);
  let res = null; let flip = false;
  if (existsSync(file(`${pre}_${act}_${dir}.png`))) res = await loadStrip(sharp, file(`${pre}_${act}_${dir}.png`));
  else if (MIRROR[dir] && existsSync(file(`${pre}_${act}_${MIRROR[dir]}.png`))) { res = await loadStrip(sharp, file(`${pre}_${act}_${MIRROR[dir]}.png`)); flip = true; }
  else if (act === 'die' && existsSync(file(`${pre}_die_se.png`))) res = await loadStrip(sharp, file(`${pre}_die_se.png`));
  else if (pre.startsWith('n_') && act === 'stand' && existsSync(file(`${pre}.png`))) res = await loadStrip(sharp, file(`${pre}.png`)); // NPC 单图，各方向共用
  const out = res ? { ...res, flip } : null; stripCache.set(key, out); return out;
}
// ---- 影子与调色板（原版观感的两项标配）--------------------------------------
// 影子来自生图原图（提示词要求模型在每格脚下画椭圆影，跳跃帧影留地面）：
// 绿幕上的影子是「暗绿色」，抠底后由 mod_split_sheet 的 shadowize 转成半透明黑。
// 这里不再程序合成影子（用户 2026-12-02 实测程序影观感差，弃用）。
// 量化：alpha 三档——<40 透明，40~180 影子档（压到 100），>180 不透明；前端 drawImage
// 直接支持 PNG 半透明，WIL 帧本身只有 0/255 两档，mod 图集多一档影子档没有兼容问题。
export async function quantizePalette(sharp, png) {
  const { data, info } = await sharp(png).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  const pal = palette(); const cache = new Map();
  for (let i = 0; i < data.length; i += 4) {
    const a = data[i + 3];
    if (a < 40) { data[i + 3] = 0; continue; }
    const key = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2];
    let best = cache.get(key);
    if (best === undefined) {
      let bd = 1e9; best = 0;
      for (let p = 0; p < pal.length; p++) {
        const dr = data[i] - pal[p][0], dg = data[i + 1] - pal[p][1], db = data[i + 2] - pal[p][2];
        const d = dr * dr + dg * dg + db * db;
        if (d < bd) { bd = d; best = p; }
      }
      cache.set(key, best);
    }
    data[i] = pal[best][0]; data[i + 1] = pal[best][1]; data[i + 2] = pal[best][2];
    data[i + 3] = a > 180 ? 255 : 100;
  }
  return sharp(data, { raw: { width: info.width, height: info.height, channels: 4 } }).png().toBuffer();
}

// 原版 256 色调色板（frontend/gfx/palette.mjs 的快照，index0 = 透明）：WIL 帧就是索引色，
// mod 帧量化到同一色域，GPT 的鲜亮配色才不会从原版画面里跳出来。alpha 三档：
// <40 全透明，40~180 是影子档（保 alpha 100，生图提示词画的地面影，前端 drawImage 支持），
// >180 全不透明（人物主体，最近邻映射调色板色）。
let _palette = null;
function palette() {
  if (!_palette) {
    const raw = Buffer.from(JSON.parse(readFileSync(join(ROOT, '.claude', 'skills', 'mir2-resource-converter', 'references', 'palette.json'), 'utf8')).data, 'base64');
    _palette = [];
    for (let i = 1; i < 256; i++) _palette.push([raw[i * 4], raw[i * 4 + 1], raw[i * 4 + 2]]);
  }
  return _palette;
}

export async function frameOf(sharp, s, i, scale, ref, opt = {}) {
  const fw = s.height; const x0 = i * fw;
  let img = sharp(s.raw, { raw: { width: s.width, height: s.height, channels: 4 } }).extract({ left: x0, top: 0, width: fw, height: s.height });
  if (s.flip) img = img.flop();
  const size = Math.max(1, Math.round(fw * scale));
  let buf = await img.resize(size, size, { kernel: 'lanczos3' }).raw().toBuffer();
  let cur = size;   // buf 当前边长（normH 二次缩放后会变，sharp 的 raw 元数据必须跟着走）
  if (opt.flash) for (let k = 0; k < buf.length; k += 4) if (buf[k + 3]) { buf[k] = Math.min(255, buf[k] + 90); buf[k + 1] = Math.min(255, buf[k + 1] + 70); buf[k + 2] = Math.min(255, buf[k + 2] + 70); }
  let bb = bboxOf(buf, cur, 0, cur, cur); if (!bb) return null;
  // 横向锚 = 整条恒定（refOf 在全分辨率条带上测得的各帧脚底中心均值 cx，cell 内本地坐标），
  // 缩放只做线性映射，不在缩放图上重测——lanczos 重采样会打碎脚部连通段。
  // 不用逐帧脚底中心：站姿宽窄/道具贴地会让逐帧锚点左右摆（用户 2026-12-02 实测晃动加剧），
  // 一条动作必须共用一条身体轴线，原版锚点也是这么画的。
  let feetLocal = ref.cx;
  if (s.flip) feetLocal = fw - feetLocal;
  let feetScaled = feetLocal * (size / fw);
  // 按帧画幅归一（ref.normH = 同方向 stand 内容高）：GPT 出图同一动作里各帧把角色
  // 画得忽大忽小（角兽攻击帧整体缩水 ~23%，宽高同比例——不是姿势而是画幅不一致），
  // 按帧缩放回 stand 高度；锚点线性跟随，缩放后脚点不漂移。k 夹到 [0.5,2] 防退化帧爆掉。
  if (ref.normH) {
    // normH 是原图像素高，buf 已按 strip 的 scale 缩过，目标高要同坐标系换算
    const k = Math.min(2, Math.max(0.5, (ref.normH * scale) / (bb.maxy - bb.miny + 1)));
    if (k < 0.999 || k > 1.001) {
      const ns = Math.max(1, Math.round(cur * k));
      const prev = cur;
      buf = await sharp(buf, { raw: { width: cur, height: cur, channels: 4 } }).resize(ns, ns, { kernel: 'lanczos3' }).raw().toBuffer();
      cur = ns;
      feetScaled *= ns / prev;
      bb = bboxOf(buf, cur, 0, cur, cur); if (!bb) return null;
    }
  }
  const w = bb.maxx - bb.minx + 1; const h = bb.maxy - bb.miny + 1;
  const png = await sharp(buf, { raw: { width: cur, height: cur, channels: 4 } }).extract({ left: bb.minx, top: bb.miny, width: w, height: h }).png().toBuffer();
  const by = ref.normH ? bb.maxy + 1 : ref.by * scale + (opt.dy || 0);
  return { png, w, h, px: Math.round(CELL_X - (feetScaled - bb.minx) + (opt.dx || 0)), py: Math.round(FOOT_Y - (by - bb.miny)) };
}
export async function refOf(s) {
  // 横向锚 = 各帧脚底接触段中心（feetCx，本体 alpha>140，在全分辨率条带上测，
  // 缩放后不重测——lanczos 会把脚部连通段打碎让「最宽段」误判到贴地道具上）。
  // cxFrame = 每帧 cell 内本地坐标；cx = 均值。纵向地线含影子（bb 底 = 贴地）。
  let miny = 1e9, by = -1; const fw = s.height; const cxF = [];
  for (let i = 0; i < s.n; i++) {
    const bb = bboxOf(s.raw, s.width, i * fw, fw, s.height);
    if (!bb) { cxF.push(fw / 2); continue; }
    const bs = bboxOf(s.raw, s.width, i * fw, fw, s.height, 140) || bb;
    const fb = { minx: i * fw + bs.minx, maxx: i * fw + bs.maxx, miny: bs.miny, maxy: bs.maxy };
    cxF.push(feetCx(s.raw, s.width, fb) - i * fw);
    miny = Math.min(miny, bb.miny); by = Math.max(by, bb.maxy);
  }
  const cx = cxF.reduce((a, b) => a + b, 0) / (cxF.length || 1);
  return { cx, cxFrame: cxF, by, refH: by - miny + 1 };
}
// 用正面站立高度定统一缩放
export async function scaleFor(sharp, rawDir, pre, targetH) {
  const s = await strip(sharp, rawDir, pre, 'stand', 's') || await strip(sharp, rawDir, pre, 'stand', 'se');
  const bb = bboxOf(s.raw, s.width, 0, s.height, s.height); return targetH / (bb.maxy - bb.miny + 1);
}
export const pick = (n, k, i) => Math.min(n - 1, Math.floor(i * n / k));

export async function buildFrames(sharp, rawDir, pre, table, targetH) {
  const baseScale = await scaleFor(sharp, rawDir, pre, targetH); const frames = {}; // 相对帧号 → frame
  // 画幅归一：GPT 出图各动作的内容高不一致（实测角兽 atk 比 stand 小 ~17%），
  // 直接按原样入集会「攻击时整体缩水」。每个「动作×方向」条带按**同方向 stand
  // 条带**的内容高归一（分方向是为了保留俯视/侧视固有的透视差），倒地(die)以
  // 条带内最高帧为基准，倒下过程仍自然变小。
  const standRefH = {};
  for (let d = 0; d < 8; d++) {
    const ss = await strip(sharp, rawDir, pre, 'stand', DIRS[d]);
    if (ss) standRefH[DIRS[d]] = (await refOf(ss)).refH;
  }
  for (const [, [start, count, skip, src]] of Object.entries(table)) {
    for (let d = 0; d < 8; d++) {
      const dir = DIRS[d];
      const act = src === 'struck' ? 'stand' : src === 'dead' ? 'die' : src;
      const s = await strip(sharp, rawDir, pre, act, dir); if (!s) continue;
      const ref = await refOf(s);
      // 条带级归一（整体画幅偏小的条带一次性校正）；攻击再叠加按帧归一（挥击
      // 各帧画幅忽大忽小，条带级基准会被最大帧顶掉而失效）。倒地不归一。
      if (src === 'atk' && standRefH[dir]) ref.normH = standRefH[dir];
      const scale = (standRefH[dir] && ref.refH)
        ? baseScale * (standRefH[dir] / ref.refH) : baseScale;
      for (let i = 0; i < count; i++) {
        let fi = pick(s.n, count, i); const opt = {};
        if (src === 'struck') { fi = 0; opt.flash = i === 0; opt.dy = -1; }
        if (src === 'dead') fi = s.n - 1;
        const fr = await frameOf(sharp, s, fi, scale, ref, opt); if (fr) frames[start + d * (count + skip) + i] = fr;
      }
    }
  }
  return frames;
}

// ---- 表演循环（mod NPC 自带站立段）------------------------------------------
// 每个动作一条正面横条 <前缀>_<动作>_s.png（mod_split_sheet.mjs 的产物），整条共用
// 一个落点（条带内最低点 + 水平中心），跳跃/道具低于脚的帧才不会把身体顶起来。
// loop 形如 ["rope","rope","idle*6","hoop"]：动作名可带 *N 表示原地停 N 帧。
// 缩放基准默认取条带内**最矮**帧：跳绳举绳、拍球手托球时外框最高，最矮帧才约等于身高。
export async function loopFrames(sharp, rawDir, pre, loop, targetH, actions = {}, cell = null) {
  const frames = [];
  for (const part of loop) {
    const m = /^(\w+)(?:\*(\d+))?$/.exec(part); if (!m) throw new Error(`loop 写法不对：${part}`);
    const s = await strip(sharp, rawDir, pre, m[1], 's'); if (!s) throw new Error(`缺横条 ${pre}_${m[1]}_s.png`);
    const opt = actions[m[1]] || {};
    const out = [];
    if (cell && cell.mh) {
      // 固定锚点模式（pack.json actor.cell = {size,ax,ay,mh}）：模型按宣告常量画
      // （身体中线 x=ax、地面线 y=ay、站立身高 mh），这里只做几何缩放——零检测零计算。
      const scale = (targetH / cell.mh) * (opt.scale || 1);
      const S = Math.max(1, Math.round(s.height * scale));
      for (let i = 0; i < s.n; i++) {
        const png = await sharp(s.raw, { raw: { width: s.width, height: s.height, channels: 4 } })
          .extract({ left: i * s.height, top: 0, width: s.height, height: s.height })
          .resize(S, S, { kernel: 'lanczos3' }).png().toBuffer();
        out.push({ png, w: S, h: S, px: Math.round(CELL_X - cell.ax * scale), py: Math.round(FOOT_Y - cell.ay * scale) });
      }
    } else {
      const hs = [];
      for (let i = 0; i < s.n; i++) { const bb = bboxOf(s.raw, s.width, i * s.height, s.height, s.height); if (bb) hs.push(bb.maxy - bb.miny + 1); }
      if (!hs.length) throw new Error(`横条 ${pre}_${m[1]}_s.png 是空的`);
      const sorted = [...hs].sort((a, b) => a - b);
      const est = opt.est === 'median' ? sorted[sorted.length >> 1] : opt.est === 'max' ? sorted[sorted.length - 1] : sorted[0];
      const scale = (targetH / est) * (opt.scale || 1); const ref = await refOf(s);
      for (let i = 0; i < s.n; i++) { const fr = await frameOf(sharp, s, i, scale, ref, {}); if (fr) out.push(fr); }
    }
    for (let k = 0; k < (Number(m[2]) || 1); k++) frames.push(...out);
  }
  return frames;
}

// ---- 图集输出 --------------------------------------------------------------
// 货架式装箱（照搬 pack-actor writeAtlas）：同一张 PNG 只放一次，宽 2048。
// opt.palette（默认 true）：入库前把每张帧图量化到原版 256 色调色板。
export async function writeAtlas(sharp, dataDir, name, entries, opt = {}) {
  const uniq = new Map(); const order = [];
  for (const [idx, fr0] of entries) {
    const fr = opt.palette === false ? fr0 : { ...fr0, png: await quantizePalette(sharp, fr0.png) };
    const k = fr.png.toString('base64'); if (!uniq.has(k)) { uniq.set(k, { fr, idx: [] }); order.push(k); } uniq.get(k).idx.push([idx, fr]);
  }
  const W = 2048; let x = 0, y = 0, rowH = 0; const place = [];
  for (const k of order.sort((a, b) => uniq.get(b).fr.h - uniq.get(a).fr.h)) { const { fr } = uniq.get(k); if (x + fr.w > W) { x = 0; y += rowH + 1; rowH = 0; } place.push({ k, x, y }); x += fr.w + 1; rowH = Math.max(rowH, fr.h); }
  const H = y + rowH + 1; const json = { image: name + '.png', frames: {} };
  const comps = place.map(({ k, x, y }) => { const u = uniq.get(k); for (const [idx, fr] of u.idx) json.frames[idx] = [x, y, fr.w, fr.h, fr.px, fr.py]; return { input: u.fr.png, left: x, top: y }; });
  mkdirSync(dataDir, { recursive: true });
  await sharp({ create: { width: W, height: H, channels: 4, background: { r: 0, g: 0, b: 0, alpha: 0 } } }).composite(comps).png({ compressionLevel: 9, palette: true }).toFile(join(dataDir, name + '.png'));
  writeFileSync(join(dataDir, name + '.json'), JSON.stringify(json));
  console.log(name, '帧', Object.keys(json.frames).length, '不重复', order.length, '图集', W + 'x' + H);
}

// 物品图标（照搬 pack-items atlas）：trim → contain 缩进固定格子，16 列网格
export async function writeIconAtlas(sharp, rawDir, dataDir, name, size, icons, opt = {}) {
  const json = { image: name + '.png', frames: {} }; const comps = []; let i = 0;
  for (const [frame, icon] of icons) {
    let buf = await sharp(join(rawDir, icon + '.png')).trim({ threshold: 10 }).resize(size, size, { fit: 'contain', background: { r: 0, g: 0, b: 0, alpha: 0 } }).png().toBuffer();
    if (opt.palette !== false) buf = await quantizePalette(sharp, buf);
    const x = (i % 16) * size; const y = Math.floor(i / 16) * size; comps.push({ input: buf, left: x, top: y }); json.frames[frame] = [x, y, size, size, 0, 0]; i++;
  }
  mkdirSync(dataDir, { recursive: true });
  await sharp({ create: { width: 16 * size, height: Math.ceil(i / 16) * size, channels: 4, background: { r: 0, g: 0, b: 0, alpha: 0 } } }).composite(comps).png({ compressionLevel: 9, palette: true }).toFile(join(dataDir, name + '.png'));
  writeFileSync(join(dataDir, name + '.json'), JSON.stringify(json));
  console.log(name, i, '个图标', 16 * size + 'x' + Math.ceil(i / 16) * size);
}

// 自检预览（看脚底线和画幅是否一致）。蓝十字 = 锚点（脚底/水平中心）。
// {name}_overlay.png：循环里的帧按锚点半透明叠在一张图上；{name}_loop.png：逐帧长图。
const PREVIEW_W = 160; const PREVIEW_H = 130; const PREVIEW_AX = 80; const PREVIEW_AY = 112;
const PREVIEW_BG = { r: 34, g: 34, b: 40, alpha: 1 };
const PREVIEW_GRID = Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${PREVIEW_W}" height="${PREVIEW_H}"><path d="M${PREVIEW_AX} 0V${PREVIEW_H} M0 ${PREVIEW_AY}H${PREVIEW_W}" stroke="#5588ff" stroke-width="1" fill="none"/></svg>`);
export async function writePreview(sharp, dir, name, frames, ftime) {
  // 帧的 (px,py) 是「图片左上角在 48x48 格里的位置」：让格内锚点 (CELL_X,FOOT_Y) 落到画布的 (AX,AY)
  const place = (f, i = 0) => ({ input: f.png, left: i * PREVIEW_W + PREVIEW_AX - CELL_X + f.px, top: PREVIEW_AY - FOOT_Y + f.py });
  const page = (width) => sharp({ create: { width, height: PREVIEW_H, channels: 4, background: PREVIEW_BG } });
  const uniq = [...new Map(frames.map((f) => [f.png, f])).values()];
  const fade = [];
  for (const f of uniq) {
    const raw = Buffer.from(await sharp(f.png).ensureAlpha().raw().toBuffer());
    for (let i = 3; i < raw.length; i += 4) raw[i] = Math.round(raw[i] * 0.5);
    fade.push({ png: await sharp(raw, { raw: { width: f.w, height: f.h, channels: 4 } }).png().toBuffer(), px: f.px, py: f.py });
  }
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, name + '_overlay.png'), await page(PREVIEW_W).composite([{ input: PREVIEW_GRID }, ...fade.map((f) => place(f))]).png().toBuffer());
  writeFileSync(join(dir, name + '_loop.png'), await page(PREVIEW_W * frames.length).composite([{ input: PREVIEW_GRID }, ...frames.map(place), ...frames.map((_, i) => ({ input: PREVIEW_GRID, left: i * PREVIEW_W, top: 0 }))]).png().toBuffer());
  console.log(name, '预览', frames.length + ' 帧 × ' + ftime + 'ms → art/preview/' + name + '_overlay.png');
}

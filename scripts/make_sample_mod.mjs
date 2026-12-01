#!/usr/bin/env node
// 生成示例 mod：mods/ddtl-sample（素材取自 ddtl worktree 的原创美术）。
// 用法：node scripts/make_sample_mod.mjs [ddtl根目录]（缺省 ../jootm2-ddtl，相对仓库根）
//
// 产物（幂等，可重复运行覆盖）：
//   Data/mon_ddtl.{json,png}  两只怪（角兽/矿坑尸鬼），各占 440 帧（MA14），偏移 0 / 440
//   Data/npc_ddtl.{json,png}  1 个 NPC 待机（MA50，32 帧）
//   Data/items.{json,png}     背包图标，帧 0..2 → looks 10000..10002
//   Data/dnitems.{json,png}   地面掉落图标，同上
//   gamedata/...              StdItems/Monster/MonGen/MonItems/MerChant/Market_Def 样例行
//
// 排帧规则、锚点算法、去底色逻辑照搬 ddtl 的 tools/pack-actor.mjs / pack-items.mjs
// （那边写死了它的库名，这里按本 mod 的契约重新实现需要的部分）。
import { createRequire } from 'node:module';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const ddtlRoot = resolve(ROOT, process.argv[2] || '../jootm2-ddtl');
const RAW = join(ddtlRoot, 'art/raw');
const OUT = join(ROOT, 'mods', 'ddtl-sample');
const sharp = createRequire(join(ddtlRoot, 'tools', 'package.json'))('sharp');

// ---- 动作表（frontend/actor/actorData.mjs 的 MA14 / MA50）------------------
// [起始帧, 帧数, 方向内 skip, 源动作]。方向 d 的第 f 帧 = start + d*(count+skip) + f。
const MA14 = { stand: [0, 4, 6, 'stand'], walk: [80, 6, 4, 'walk'], attack: [160, 6, 4, 'atk'], struck: [240, 2, 0, 'struck'], die: [260, 10, 0, 'die'], death: [340, 10, 0, 'dead'] };
const MA50 = { stand: [0, 4, 6, 'stand'] };   // NPC：只有站立待机
const MON_SLOT = 440;
// 原版方向：0 上 1 右上 2 右 3 右下 4 下 5 左下 6 左 7 左上
const DIRS = ['n', 'ne', 'e', 'se', 's', 'sw', 'w', 'nw'];
const MIRROR = { w: 'e', sw: 'se', nw: 'ne', e: 'w', se: 'sw', ne: 'nw' };
const CELL_X = 24; const FOOT_Y = 26; // 锚点：格子中心偏下一点

// ---- 横条 PNG 处理（照搬 pack-actor.mjs）----------------------------------
async function loadStrip(file) {
  const img = sharp(file); const { width, height } = await img.metadata();
  const n = Math.max(1, Math.round(width / height));
  const raw = await img.ensureAlpha().raw().toBuffer();
  keyEdgeBg(raw, width, height);
  return { raw, width, height, n };
}
// GPT 偶尔给不透明纯色底（常见黑底）：四角都不透明且颜色相近时，从边缘泛洪抠掉
function keyEdgeBg(d, W, H) {
  const at = (i) => [d[i * 4], d[i * 4 + 1], d[i * 4 + 2], d[i * 4 + 3]];
  const corners = [0, W - 1, (H - 1) * W, H * W - 1].map(at);
  if (corners.some((c) => c[3] < 200)) return;
  const [r0, g0, b0] = corners[0];
  if (corners.some((c) => Math.abs(c[0] - r0) + Math.abs(c[1] - g0) + Math.abs(c[2] - b0) > 40)) return;
  const near = (i) => Math.abs(d[i * 4] - r0) + Math.abs(d[i * 4 + 1] - g0) + Math.abs(d[i * 4 + 2] - b0) < 48;
  const seen = new Uint8Array(W * H); const st = [];
  for (let x = 0; x < W; x++) st.push(x, (H - 1) * W + x);
  for (let y = 0; y < H; y++) st.push(y * W, y * W + W - 1);
  while (st.length) {
    const i = st.pop(); if (seen[i]) continue; seen[i] = 1; if (!near(i)) continue;
    d[i * 4 + 3] = 0; const x = i % W; const y = (i / W) | 0;
    if (x > 0) st.push(i - 1); if (x < W - 1) st.push(i + 1); if (y > 0) st.push(i - W); if (y < H - 1) st.push(i + W);
  }
}
function bboxOf(raw, W, x0, w, h) {
  let minx = w, miny = h, maxx = -1, maxy = -1;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (raw[(y * W + x0 + x) * 4 + 3] > 24) { if (x < minx) minx = x; if (x > maxx) maxx = x; if (y < miny) miny = y; if (y > maxy) maxy = y; }
  return maxx < 0 ? null : { minx, miny, maxx, maxy };
}
const cache = new Map();
async function strip(pre, act, dir) {
  const key = pre + act + dir; if (cache.has(key)) return cache.get(key);
  let res = null; let flip = false;
  const f = join(RAW, `${pre}_${act}_${dir}.png`);
  if (existsSync(f)) res = await loadStrip(f);
  else if (MIRROR[dir] && existsSync(join(RAW, `${pre}_${act}_${MIRROR[dir]}.png`))) { res = await loadStrip(join(RAW, `${pre}_${act}_${MIRROR[dir]}.png`)); flip = true; }
  else if (act === 'die' && existsSync(join(RAW, `${pre}_die_se.png`))) res = await loadStrip(join(RAW, `${pre}_die_se.png`));
  else if (pre.startsWith('n_') && act === 'stand' && existsSync(join(RAW, `${pre}.png`))) res = await loadStrip(join(RAW, `${pre}.png`)); // NPC 单图，各方向共用
  const out = res ? { ...res, flip } : null; cache.set(key, out); return out;
}
async function frameOf(s, i, scale, ref, opt = {}) {
  const fw = s.height; const x0 = i * fw;
  let img = sharp(s.raw, { raw: { width: s.width, height: s.height, channels: 4 } }).extract({ left: x0, top: 0, width: fw, height: s.height });
  if (s.flip) img = img.flop();
  const size = Math.max(1, Math.round(fw * scale));
  let buf = await img.resize(size, size, { kernel: 'lanczos3' }).raw().toBuffer();
  let cur = size;   // buf 当前边长（normH 二次缩放后会变，sharp 的 raw 元数据必须跟着走）
  if (opt.flash) for (let k = 0; k < buf.length; k += 4) if (buf[k + 3]) { buf[k] = Math.min(255, buf[k] + 90); buf[k + 1] = Math.min(255, buf[k + 1] + 70); buf[k + 2] = Math.min(255, buf[k + 2] + 70); }
  let bb = bboxOf(buf, cur, 0, cur, cur); if (!bb) return null;
  // 按帧画幅归一（ref.normH = 同方向 stand 内容高）：GPT 出图同一动作里各帧把角色
  // 画得忽大忽小（角兽攻击帧整体缩水 ~23%，宽高同比例——不是姿势而是画幅不一致），
  // 按帧缩放回 stand 高度；锚点用该帧自己的脚底/水平中心，缩放后脚点不漂移。
  // k 夹到 [0.5,2] 防退化帧爆掉。
  if (ref.normH) {
    // normH 是原图像素高，buf 已按 strip 的 scale 缩过，目标高要同坐标系换算
    const k = Math.min(2, Math.max(0.5, (ref.normH * scale) / (bb.maxy - bb.miny + 1)));
    if (k < 0.999 || k > 1.001) {
      const ns = Math.max(1, Math.round(cur * k));
      buf = await sharp(buf, { raw: { width: cur, height: cur, channels: 4 } }).resize(ns, ns, { kernel: 'lanczos3' }).raw().toBuffer();
      cur = ns;
      bb = bboxOf(buf, cur, 0, cur, cur); if (!bb) return null;
    }
  }
  const w = bb.maxx - bb.minx + 1; const h = bb.maxy - bb.miny + 1;
  const png = await sharp(buf, { raw: { width: cur, height: cur, channels: 4 } }).extract({ left: bb.minx, top: bb.miny, width: w, height: h }).png().toBuffer();
  // 锚点参考：默认用这条动图所有帧最低点（脚底）和水平中心（镜像时中心跟着翻）；
  // 按帧归一的动作改用该帧自己的脚底/中心。
  const cx = ref.normH ? (bb.minx + bb.maxx + 1) / 2 : (s.flip ? fw - ref.cx : ref.cx) * scale;
  const by = ref.normH ? bb.maxy + 1 : ref.by * scale + (opt.dy || 0);
  return { png, w, h, px: Math.round(CELL_X - (cx - bb.minx) + (opt.dx || 0)), py: Math.round(FOOT_Y - (by - bb.miny)) };
}
async function refOf(s) {
  let minx = 1e9, maxx = -1, miny = 1e9, by = -1; const fw = s.height;
  for (let i = 0; i < s.n; i++) { const bb = bboxOf(s.raw, s.width, i * fw, fw, s.height); if (!bb) continue; minx = Math.min(minx, bb.minx); maxx = Math.max(maxx, bb.maxx); miny = Math.min(miny, bb.miny); by = Math.max(by, bb.maxy); }
  return { cx: (minx + maxx) / 2, by, refH: by - miny + 1 };
}
// 用正面站立高度定统一缩放
async function scaleFor(pre, targetH) {
  const s = await strip(pre, 'stand', 's') || await strip(pre, 'stand', 'se');
  const bb = bboxOf(s.raw, s.width, 0, s.height, s.height); return targetH / (bb.maxy - bb.miny + 1);
}
const pick = (n, k, i) => Math.min(n - 1, Math.floor(i * n / k));

async function buildFrames(pre, table, targetH) {
  const baseScale = await scaleFor(pre, targetH); const frames = {}; // 相对帧号 → frame
  // 画幅归一：GPT 出图各动作的内容高不一致（实测角兽 atk 比 stand 小 ~17%），
  // 直接按原样入集会「攻击时整体缩水」。每个「动作×方向」条带按**同方向 stand
  // 条带**的内容高归一（分方向是为了保留俯视/侧视固有的透视差），倒地(die)以
  // 条带内最高帧为基准，倒下过程仍自然变小。
  const standRefH = {};
  for (let d = 0; d < 8; d++) {
    const ss = await strip(pre, 'stand', DIRS[d]);
    if (ss) standRefH[DIRS[d]] = (await refOf(ss)).refH;
  }
  for (const [, [start, count, skip, src]] of Object.entries(table)) {
    for (let d = 0; d < 8; d++) {
      const dir = DIRS[d];
      const act = src === 'struck' ? 'stand' : src === 'dead' ? 'die' : src;
      const s = await strip(pre, act, dir); if (!s) continue;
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
        const fr = await frameOf(s, fi, scale, ref, opt); if (fr) frames[start + d * (count + skip) + i] = fr;
      }
    }
  }
  return frames;
}

// ---- 图集输出 --------------------------------------------------------------
// 货架式装箱（照搬 pack-actor writeAtlas）：同一张 PNG 只放一次，宽 2048
async function writeAtlas(name, entries) {
  const uniq = new Map(); const order = [];
  for (const [idx, fr] of entries) { const k = fr.png.toString('base64'); if (!uniq.has(k)) { uniq.set(k, { fr, idx: [] }); order.push(k); } uniq.get(k).idx.push([idx, fr]); }
  const W = 2048; let x = 0, y = 0, rowH = 0; const place = [];
  for (const k of order.sort((a, b) => uniq.get(b).fr.h - uniq.get(a).fr.h)) { const { fr } = uniq.get(k); if (x + fr.w > W) { x = 0; y += rowH + 1; rowH = 0; } place.push({ k, x, y }); x += fr.w + 1; rowH = Math.max(rowH, fr.h); }
  const H = y + rowH + 1; const json = { image: name + '.png', frames: {} };
  const comps = place.map(({ k, x, y }) => { const u = uniq.get(k); for (const [idx, fr] of u.idx) json.frames[idx] = [x, y, fr.w, fr.h, fr.px, fr.py]; return { input: u.fr.png, left: x, top: y }; });
  mkdirSync(join(OUT, 'Data'), { recursive: true });
  await sharp({ create: { width: W, height: H, channels: 4, background: { r: 0, g: 0, b: 0, alpha: 0 } } }).composite(comps).png({ compressionLevel: 9, palette: true }).toFile(join(OUT, 'Data', name + '.png'));
  writeFileSync(join(OUT, 'Data', name + '.json'), JSON.stringify(json));
  console.log(name, '帧', Object.keys(json.frames).length, '不重复', order.length, '图集', W + 'x' + H);
}

// 物品图标（照搬 pack-items atlas）：trim → contain 缩进固定格子，16 列网格
async function writeIconAtlas(name, size, icons) {
  const json = { image: name + '.png', frames: {} }; const comps = []; let i = 0;
  for (const [frame, icon] of icons) {
    const buf = await sharp(join(RAW, icon + '.png')).trim({ threshold: 10 }).resize(size, size, { fit: 'contain', background: { r: 0, g: 0, b: 0, alpha: 0 } }).png().toBuffer();
    const x = (i % 16) * size; const y = Math.floor(i / 16) * size; comps.push({ input: buf, left: x, top: y }); json.frames[frame] = [x, y, size, size, 0, 0]; i++;
  }
  mkdirSync(join(OUT, 'Data'), { recursive: true });
  await sharp({ create: { width: 16 * size, height: Math.ceil(i / 16) * size, channels: 4, background: { r: 0, g: 0, b: 0, alpha: 0 } } }).composite(comps).png({ compressionLevel: 9, palette: true }).toFile(join(OUT, 'Data', name + '.png'));
  writeFileSync(join(OUT, 'Data', name + '.json'), JSON.stringify(json));
  console.log(name, i, '个图标', 16 * size + 'x' + Math.ceil(i / 16) * size);
}

// ---- 文本产物（行格式见 pyserver：templates.read_csv_rows / gamedata.parse_mon_gen
//      / world_extra.load_npc_spawns + load_drop_tables / npc_script.load_script）----
const csv = (s) => s + '\r\n';
function writeText(rel, content) {
  const p = join(OUT, rel); mkdirSync(dirname(p), { recursive: true });
  writeFileSync(p, content); console.log(rel, content.length, 'bytes');
}

const STD_ITEMS = [
  'Idx,Name,StdMode,Shape,Weight,AniCount,SpecialPwr,ItemDesc,Looks,DuraMax,AcMin,AcMax,MacMin,MacMax,DcMin,DcMax,McMin,McMax,ScMin,ScMax,Need,NeedLevel,Price,Stock',
  // 药水格式照抄本体「金创药(小量) / 魔法药(小量) / 金创药(中量)」三行，只改名 / Idx / Looks
  '90001,小回血药,0,0,1,0,0,0,10000,1,20,0,0,0,0,0,0,0,0,0,0,0,80,200',
  '90002,小回魔药,0,0,1,0,0,0,10001,1,0,0,30,0,0,0,0,0,0,0,0,0,80,200',
  '90003,中回血药,0,0,2,0,0,0,10002,1,50,0,0,0,0,0,0,0,0,0,0,0,220,200',
].map(csv).join('');

const MONSTERS = [
  'Name,Race,RaceImg,Appr,Level,Undead,CoolEye,Exp,HP,MP,AC,MAC,DC,DCMax,MC,SC,Speed,Hit,WalkSpeed,WalkStep,WalkWait,AttackSpeed',
  // 数值照抄本体「鹿」「稻草人」两行，只改名 / Appr / RaceImg=14（客户端按它选 MA14 动作表）
  '角兽,52,14,1000,12,0,0,75,25,0,0,0,2,4,0,0,7,4,1400,1,0,3000',
  '矿坑尸鬼,83,14,1001,10,1,0,36,25,0,0,0,1,2,0,0,8,5,1500,1,0,2500',
].map(csv).join('');

const MON_GEN = [
  ';打到天亮样例 mod：两只新怪刷在比奇省（0），离出生点 15~25 格，坐标已核对可行走',
  '0 298 632 角兽 8 10',
  '0 649 646 矿坑尸鬼 8 10',
].join('\n') + '\n';

const DROP_SHIJIE = [
  ';打到天亮样例：角兽掉落',
  '1/1 小回血药 1',
  '1/3 金创药(小量) 1',
  '1/1 金币 15',
].join('\n') + '\n';
const DROP_SHIGUI = [
  ';打到天亮样例：矿坑尸鬼掉落',
  '1/1 小回魔药 1',
  '1/3 金创药(小量) 1',
  '1/1 金币 25',
].join('\n') + '\n';

const MERCHANT = [
  ';打到天亮样例：药师（比奇出生点旁，只卖样例新药）',
  'dd_potion 0 286 618 药师·老林 0 200 0',
].join('\n') + '\n';

// 写法照抄本体 Market_Def 买卖脚本（[@main]/[@buy]/[@sell]/[goods]），
// [goods] 每行 = 物品名 库存 刷新时间（第二列不是单价，pyserver/npc_script.py goods()）
const SHOP_SCRIPT = [
  ';本配置文件不存在后门   打到天亮样例',
  '%100',
  '+30',
  '[@main]',
  '外乡人？看你风尘仆仆的。',
  '打怪之前先备好药，这是老林立下的规矩。\\',
  ' <买/@buy>药品\\',
  ' <卖/@sell>药品\\',
  ' <离 开/@exit>',
  '[@buy]',
  '都是自家炮制的药，放心用。\\',
  ' <返 回/@main>',
  '[@sell]',
  '空瓶旧伤药我也收，价格公道。\\',
  ' <返 回/@main>',
  '[goods]',
  '小回血药    100    10',
  '小回魔药    100    10',
  '中回血药    100    10',
].join('\n') + '\n';

const MOD_JSON = {
  id: 'ddtl-sample',
  name: '打到天亮样例',
  version: '0.1.0',
  images: {
    mon_ddtl: { a: 'Data/mon_ddtl.json' },
    npc_ddtl: { a: 'Data/npc_ddtl.json' },
    items: { a: 'Data/items.json', from: 10000 },
    dnitems: { a: 'Data/dnitems.json', from: 10000 },
  },
  monsters: {
    1000: { lib: 'mon_ddtl', offset: 0 },
    1001: { lib: 'mon_ddtl', offset: 440 },
  },
  npcs: { 200: { lib: 'npc_ddtl', offset: 0 } },
};

// ---- 主流程 ----------------------------------------------------------------
console.log('ddtl 根目录:', ddtlRoot);

// 怪物 ×2：mg → 角兽（偏移 0），mc → 矿坑尸鬼（偏移 440），目标高 70（pack-actor 怪物缺省）
const monEntries = [];
for (const [pre, offset] of [['mg', 0], ['mc', MON_SLOT]]) {
  const fr = await buildFrames(pre, MA14, 70);
  for (const [k, f] of Object.entries(fr)) monEntries.push([offset + Number(k), f]);
}
await writeAtlas('mon_ddtl', monEntries);

// NPC ×1：n_alchemist（药师·老林），MA50 只有待机，目标高 84（pack-actor NPC 缺省）
const npcFr = await buildFrames('n_alchemist', MA50, 84);
await writeAtlas('npc_ddtl', Object.entries(npcFr).map(([k, f]) => [Number(k), f]));

// 物品图标 ×3：帧 0..2 → looks 10000..10002；背包 48 / 地面 34（同 ddtl）
const ICONS = [[0, 'it_hp_s'], [1, 'it_mp_s'], [2, 'it_hp_m']];
await writeIconAtlas('items', 29, ICONS);   // ≤32×29（背包/快捷栏格子规格），快捷栏按原尺寸居中才放得下
await writeIconAtlas('dnitems', 34, ICONS);

writeText('gamedata/mud2/DB/StdItems.csv', STD_ITEMS);
writeText('gamedata/mud2/DB/Monster.csv', MONSTERS);
writeText('gamedata/Mir200/Envir/MonGen.txt', MON_GEN);
writeText('gamedata/Mir200/Envir/MonItems/角兽.txt', DROP_SHIJIE);
writeText('gamedata/Mir200/Envir/MonItems/矿坑尸鬼.txt', DROP_SHIGUI);
writeText('gamedata/Mir200/Envir/MerChant.txt', MERCHANT);
writeText('gamedata/Mir200/Envir/Market_Def/dd_potion-0.txt', SHOP_SCRIPT);
writeFileSync(join(OUT, 'mod.json'), JSON.stringify(MOD_JSON, null, 2) + '\n');
console.log('mod.json 写入完成 →', OUT);

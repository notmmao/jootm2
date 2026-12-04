#!/usr/bin/env node
// ChatGPT 生图 → 地图物件图集（JSON 帧表 + PNG）。
//
// 用法：node scripts/map_sheet_convert.mjs data/map/远行马车 [--cols 4] [--cell 96]
//
// 背景：ChatGPT 一类生图模型按固定画布出图（实测 1536x1024 = 4 列 x 2 行），
// 不会遵守「每格尺寸 / 留白 / 对齐」的文字要求，物件各自占满整格、位置随机。
// 因此脚本按「固定网格等分 → 每格 trim alpha → contain 到统一 cell」自己归一化，
// 与 NPC 的 mod_split_sheet.mjs 同思路，但地图物件没有动作帧/脚底线，只需外框。
//
// 输入（都在 <dir> 下）：
//   map.png       ChatGPT 出的固定尺寸透明底图，按 N 列 x M 行排列
//   描述.md       可选：每行「编号<TAB>字符<TAB>物件名」，定帧号与字符映射
//   map.json      可选：palette 里也可给出字符→物件名（描述.md 优先）
// 输出：
//   Data/<目录名>.png   图集（横向货架，透明底）
//   Data/<目录名>.json  {image, frames:{编号:[x,y,w,h,px,py]}, chars:{字符:编号}, names, cell}
//                       帧 key 用描述.md 的编号（1..N），无描述.md 时用 1..格数（按行优先）
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { join, resolve, basename } from 'node:path';
import { ROOT, loadSharp } from './mod_pack_lib.mjs';

const argv = process.argv.slice(2);
const dir = resolve(ROOT, argv[0] || '');
if (!argv[0] || !existsSync(join(dir, 'map.png'))) {
  console.error('用法：node scripts/map_sheet_convert.mjs data/map/<名> [--cols N] [--cell N]');
  process.exit(2);
}
const opt = {};
for (let i = 1; i < argv.length; i++) {
  if (argv[i] === '--cols') opt.cols = Number(argv[++i]);
  else if (argv[i] === '--cell') opt.cell = Number(argv[++i]);
  else if (argv[i] === '--sharp') opt.sharp = argv[++i];
}
const name = basename(dir);
const sharp = loadSharp(opt.sharp);

// 解析 描述.md：「编号	字符	物件名」，跳过表头与非数字行
let manifest = [];
const desc = join(dir, '描述.md');
if (existsSync(desc)) {
  for (const line of readFileSync(desc, 'utf8').split(/\r?\n/)) {
    const m = /^(\d+)\s+(\S)\s+(.+?)\s*$/.exec(line.trim());
    if (m) manifest.push({ id: Number(m[1]), char: m[2], name: m[3] });
  }
  console.log(`描述.md：${manifest.length} 件物件`);
}
// 兜底：从 map.json 的 palette 取非地板字符（layer=obj）
if (!manifest.length) {
  const mj = join(dir, 'map.json');
  if (existsSync(mj)) {
    const j = JSON.parse(readFileSync(mj, 'utf8'));
    let i = 1;
    for (const [char, def] of Object.entries(j.palette || {})) {
      if (def.layer === 'obj') manifest.push({ id: i++, char, name: def.tile || char });
    }
    console.log(`map.json palette：${manifest.length} 件物件`);
  }
}

const png = join(dir, 'map.png');
const meta = await sharp(png).metadata();
const W = meta.width, H = meta.height;
// 网格推断：优先 --cols；否则按物件数与图片宽高比求「尽量方的」列数
let cols = opt.cols;
if (!cols || cols < 1) {
  if (!manifest.length) { console.error('无法推断列数：请用 --cols N 指定，或提供 描述.md'); process.exit(2); }
  cols = Math.max(1, Math.round(Math.sqrt(manifest.length * W / H)));
}
const rows = Math.ceil((manifest.length || cols * 2) / cols);
const cw = W / cols, ch = H / rows;
const cell = opt.cell || 96;
console.log(`源图 ${W}x${H} → ${cols}列x${rows}行，每格 ${cw}x${ch} → cell ${cell}x${cell}`);

const raw = await sharp(png).ensureAlpha().raw().toBuffer();
const frames = {};
const chars = {};
const names = {};
const comps = [];
let col = 0;
for (let r = 0; r < rows; r++) {
  for (let c = 0; c < cols; c++) {
    const idx = r * cols + c;
    if (idx >= manifest.length && manifest.length) continue;
    const x0 = Math.round(c * cw), y0 = Math.round(r * ch);
    const rw = Math.round((c + 1) * cw) - x0, rh = Math.round((r + 1) * ch) - y0;
    const piece = await sharp(raw, { raw: { width: W, height: H, channels: 4 } })
      .extract({ left: x0, top: y0, width: rw, height: rh }).png().toBuffer();
    // trim 透明边；全透明格跳过
    const trimmed = await sharp(piece).trim({ threshold: 8 }).png().toBuffer();
    const tm = await sharp(trimmed).metadata();
    if (!tm.width || !tm.height) {
      console.error(`  格 ${r + 1},${c + 1} 全透明，跳过`);
      continue;
    }
    const fitted = await sharp(trimmed)
      .resize(cell, cell, { fit: 'contain', background: { r: 0, g: 0, b: 0, alpha: 0 } })
      .png().toBuffer();
    const fm = manifest[idx] || { id: idx + 1, char: '', name: `物件${idx + 1}` };
    // contain 后实际内容框（用于 px/py：图片左上角在 cell 里的位置）
    const ib = await sharp(fitted).trim({ threshold: 8 }).png().toBuffer();
    const im = await sharp(ib).metadata();
    const px = Math.round((cell - im.width) / 2), py = cell - im.height;
    const x = col * cell;
    frames[fm.id] = [x, 0, cell, cell, px, py];
    if (fm.char) chars[fm.char] = fm.id;
    names[fm.id] = fm.name;
    comps.push({ input: fitted, left: x, top: 0 });
    col++;
    console.log(`  ${fm.id} ${fm.char || '-'} ${fm.name}: 源外框 ${tm.width}x${tm.height} → cell(${px},${py})`);
  }
}
const outDir = join(dir, 'Data');
mkdirSync(outDir, { recursive: true });
await sharp({ create: { width: col * cell, height: cell, channels: 4, background: { r: 0, g: 0, b: 0, alpha: 0 } } })
  .composite(comps).png({ compressionLevel: 9 }).toFile(join(outDir, name + '.png'));
writeFileSync(join(outDir, name + '.json'),
  JSON.stringify({ image: name + '.png', frames, chars, names, cell, cols, rows }, null, 2) + '\n');
console.log(`完成：Data/${name}.png (${col * cell}x${cell}) + Data/${name}.json（${col} 帧）`);

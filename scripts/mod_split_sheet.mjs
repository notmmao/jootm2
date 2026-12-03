#!/usr/bin/env node
// 生图整图 → 动作横条：按 pack.json 的 sheets，把 art/sheets/*.png 拆成 art/raw/<前缀>_<动作>_<方向>.png。
// 用法：node scripts/mod_split_sheet.mjs mods/<id>       （方向缺省 s=正面；怪物行里写 "dir"）
//
// 整图约定（提示词见 .claude/skills/mir2-mod-asset）：每行一个动作、每格一帧、格间留空白、纯色底。
// 拆法：先抠底色，再按「有内容的行/列」数出实际帧数；与 pack.json 声明的一致就逐格取内容，
// 不一致则退回等分格子并在输出里标「等分」，同时逐格检查空格——这两种情况都要回看原图。
import { readFileSync, mkdirSync, existsSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { ROOT, keyEdgeBg, feetCx, loadSharp } from './mod_pack_lib.mjs';

const modDir = resolve(ROOT, process.argv[2] || '');
const packFile = join(modDir, 'pack.json');
if (!process.argv[2] || !existsSync(packFile)) {
  console.error('用法：node scripts/mod_split_sheet.mjs mods/<id>（目录里要有 pack.json）'); process.exit(2);
}
const pack = JSON.parse(readFileSync(packFile, 'utf8'));
const sharp = loadSharp(pack.sharp);
const rawDir = join(modDir, 'art', 'raw');
mkdirSync(rawDir, { recursive: true });

// 沿一个轴把「有内容的行」合并成段；长度不足 min 的段（噪点）丢掉
function segments(has, min = 3) {
  const out = []; let a = -1;
  for (let i = 0; i <= has.length; i++) {
    if (i < has.length && has[i]) { if (a < 0) a = i; continue; }
    if (a >= 0 && i - a >= min) out.push([a, i - 1]);
    a = -1;
  }
  return out;
}

// 影子转换：绿幕生图按提示词画在格子地线上的影子是暗绿实色像素，抠底后残留；转成半透明黑，
// 打包量化时落到影子档（alpha 100），前端 drawImage 支持透明度，得到与原版接近的柔和影子。
// 只扫行内底部 40%（影子贴地，不会在天上）且只吃不透明像素——紧贴抠掉区的 matt 去色边
// 也会残留暗绿半透明，若一并转换会给人物轮廓镶一圈黑边。
function shadowizeBand(d, W, ya, yb) {
  let n = 0;
  const y0 = ya + Math.round((yb - ya) * 0.6);
  for (let y = y0; y <= yb; y++) for (let x = 0; x < W; x++) {
    const i = (y * W + x) * 4;
    if (d[i + 3] < 200) continue;
    const r = d[i]; const g = d[i + 1]; const b = d[i + 2];
    // 绿幕：影是暗绿/橄榄绿（g 主导且偏暗）；洋红幕对称。g<r*0.85 的放宽档吃掉
    // 「暗橄榄」（如 40,60,40）——v2 实测模型影子颜色会往灰漂，太严会漏成不透明像素。
    // 纯中性灰/黑（r≈g≈b）不收：颜色上与黑裤/深鞋无法区分，漏网靠下方告警提示重出图。
    // 黄/红衣物不会命中：黄色 g 跟 r 走，红色/棕色 b 太低
    const green = g === Math.max(r, g, b) && g >= 35 && g < 160 && r < g * 0.85 && b < g * 0.9;
    const magenta = r === Math.max(r, g, b) && r >= 35 && r < 160 && g < r * 0.85 && b > r * 0.4 && b < r * 1.1;
    if (green || magenta) { d[i] = 8; d[i + 1] = 8; d[i + 2] = 8; d[i + 3] = 110; n++; }
  }
  return n;
}

let bad = 0;
for (const sheet of pack.sheets || []) {
  const file = join(modDir, sheet.file);
  if (!existsSync(file)) { console.error(`${sheet.file}: 文件不存在（先把这个 mod 的生图原图存到 art/sheets/）`); bad++; continue; }
  // ---- 固定网格模式（sheet.cell = {size, ax, ay}）：模型按宣告常量画（格子固定边长、
  // 身体中线 x=ax、地面线 y=ay），拆条退化为纯几何切片——零检测零计算，完全信任出图。
  // 透明背景直接用；若四角不透明（模型退回了纯色底）则整图抠底+影子转换后再切。
  if (sheet.cell) {
    const size = sheet.cell.size, ax = sheet.cell.ax, ay = sheet.cell.ay;
    const { width: W2, height: H2 } = await sharp(file).metadata();
    const d = await sharp(file).ensureAlpha().raw().toBuffer();
    const cornerA = (x, y) => d[(y * W2 + x) * 4 + 3];
    const transparent = [0, W2 - 1, (H2 - 1) * W2, H2 * W2 - 1].every((i) => cornerA(i % W2, (i / W2) | 0) < 40);
    if (transparent) {
      console.log(`${sheet.file} ${W2}x${H2}：透明背景，固定网格 ${size}px（锚 ${ax},${ay}），纯几何切片`);
    } else {
      const keyed = keyEdgeBg(d, W2, H2, sheet.matt ?? 220, sheet.tol ?? 90, sheet.holes ?? 12);
      if (!keyed) { console.error(`${sheet.file}: 四角不透明且不是同一种纯色，抠不了底`); bad++; continue; }
      for (let r = 0; r < (sheet.rows || []).length; r++) shadowizeBand(d, W2, r * size, Math.min(H2, (r + 1) * size) - 1);
      console.log(`${sheet.file} ${W2}x${H2}：非透明底已抠+影子转换，固定网格 ${size}px（锚 ${ax},${ay}）切片`);
    }
    for (let r = 0; r < (sheet.rows || []).length; r++) {
      const row = sheet.rows[r];
      const out = join(rawDir, `${sheet.prefix}_${row.action}_${row.dir || 's'}.png`);
      await sharp(d, { raw: { width: W2, height: H2, channels: 4 } })
        .extract({ left: 0, top: r * size, width: Math.min(W2, row.cols * size), height: size }).png().toFile(out);
      console.log(`  ${row.action}(${row.dir || 's'}): ${row.cols} 帧 × ${size}px → art/raw/${sheet.prefix}_${row.action}_${row.dir || 's'}.png`);
    }
    continue;
  }
  const { width: W, height: H } = await sharp(file).metadata();
  const d = await sharp(file).ensureAlpha().raw().toBuffer();
  const keyed = keyEdgeBg(d, W, H, sheet.matt ?? 220, sheet.tol ?? 90, sheet.holes ?? 12);
  if (!keyed) { console.error(`${sheet.file}: 四角不是同一种不透明纯色，没抠底——请让生图模型出纯色底，或先手工去底`); bad++; continue; }
  const opaque = (x, y) => d[(y * W + x) * 4 + 3] > 40;
  const bands = segments(Array.from({ length: H }, (_, y) => { for (let x = 0; x < W; x++) if (opaque(x, y)) return true; return false; }));
  const rows = sheet.rows;
  const byRows = bands.length === rows.length;
  console.log(`${sheet.file} ${W}x${H}：识别出 ${bands.length} 行内容，声明 ${rows.length} 行${byRows ? '' : ' → 改用等分行'}`);
  if (!byRows) bad++;
  for (let r = 0; r < rows.length; r++) {
    const row = rows[r];
    const [ya, yb] = byRows ? bands[r] : [Math.round(r * H / rows.length), Math.round((r + 1) * H / rows.length) - 1];
    const nShadow = shadowizeBand(d, W, ya, yb);
    if (!nShadow) console.log(`  第 ${r + 1} 行「${row.action}」没找到影子像素（原图没画影子？按提示词要求每格地线画斜投影影）`);
    // 漏网告警：底部带里仍不透明的「中性暗色」像素（max<190 且近灰）——可能是灰影子
    // 没被颜色判据吃掉（与黑裤/深鞋无法按色区分），量大就提示重出图
    let missed = 0;
    const y0m = ya + Math.round((yb - ya) * 0.7);
    for (let y = y0m; y <= yb; y++) for (let x = 0; x < W; x++) {
      const i = (y * W + x) * 4;
      if (d[i + 3] < 200) continue;
      const mx = Math.max(d[i], d[i + 1], d[i + 2]);
      const mn = Math.min(d[i], d[i + 1], d[i + 2]);
      if (mx < 190 && mx - mn < 25) missed++;
    }
    if (missed > nShadow * 0.3 && missed > 500) console.log(`  第 ${r + 1} 行「${row.action}」底部带仍有 ${missed} 个中性暗色像素未转影子——多半是影子画成了灰色，按提示词要求影子必须暗绿色，建议重出这张图`);
    // 格识别用「内容」判据（alpha>40，含 alpha 110 的影子）：影子连住双脚/道具，
    // 一格内容才是一个连续段；本体锚（>140）只负责横向定位，见下。
    const cols = segments(Array.from({ length: W }, (_, x) => { for (let y = ya; y <= yb; y++) if (opaque(x, y)) return true; return false; }));
    const byCols = cols.length === row.cols;
    if (!byCols) { console.error(`  第 ${r + 1} 行「${row.action}」识别出 ${cols.length} 格，声明 ${row.cols} 格 → 改用等分格（多半是有内容越格或两格连在一起）`); bad++; }
    const cw = W / row.cols;
    const cells = [];
    for (let k = 0; k < row.cols; k++) {
      const [xa, xb] = byCols ? cols[k] : [Math.round(k * cw), Math.round((k + 1) * cw) - 1];
      // 裁切窗：本体段向两侧扩到与邻段的间隙中点——斜投影伸进间隙里，按段裁会切掉影子
      const [wx0, wx1] = byCols ? [
        k === 0 ? 0 : Math.floor((cols[k - 1][1] + xa) / 2),
        k === row.cols - 1 ? W - 1 : Math.ceil((xb + cols[k + 1][0]) / 2),
      ] : [xa, xb];
      // 全外框（alpha>40，含影子）决定裁切矩形——影子比本体更靠右下，裁小了会切掉投影；
      // 本体外框（alpha>140）决定横向锚。纵向地线用全外框最低点（影子贴地，与脚底同级）
      let fx0 = wx1, fx1 = wx0, fy0 = yb, fy1 = ya, px0 = wx1 + 1, px1 = -1, py0 = yb + 1, py1 = -1;
      for (let y = ya; y <= yb; y++) for (let x = wx0; x <= wx1; x++) {
        const a = d[(y * W + x) * 4 + 3];
        if (a <= 40) continue;
        if (x < fx0) fx0 = x; if (x > fx1) fx1 = x;
        if (y < fy0) fy0 = y; if (y > fy1) fy1 = y;
        if (x < xa || x > xb) continue;   // 本体锚只认声明段内的像素
        if (a > 140 && px1 < px0) { px0 = px1 = x; py0 = py1 = y; } else if (a > 140) {
          if (x < px0) px0 = x; if (x > px1) px1 = x;
          if (y < py0) py0 = y; if (y > py1) py1 = y;
        }
      }
      if (fx1 < fx0) { console.error(`  第 ${r + 1} 行第 ${k + 1} 格是空的`); bad++; cells.push(null); continue; }
      const png = await sharp(d, { raw: { width: W, height: H, channels: 4 } }).extract({ left: fx0, top: fy0, width: fx1 - fx0 + 1, height: fy1 - fy0 + 1 }).png().toBuffer();
      const w = fx1 - fx0 + 1; const h = fy1 - fy0 + 1;
      // cell（缺省）：横向锚 = 人物本体中心（行识别成功时最稳，对摆放间距不敏感），
      // 纵向以本行最低点为地线——跳跃帧靠「人在格内位置上移、影留地面」保留；
      // bbox：横纵都用每帧自己的外框——修「模型把人物画得高低不齐」，但会抹掉跳跃。
      // 等分回退（行/格识别失败）时内容可能是半个人，横向退回等分格中心做近似。
      // off = 本体中心在裁切图里的 x 位置，摆放时让它落到格子中心（见下方 left 计算）
      const cellAlign = sheet.align !== 'bbox';
      // 横向锚 = 脚底接触段中心（feetCx，见 mod_pack_lib）：内容外框中心会被单侧道具
      // （拍球的球、跳绳手柄）推向一侧，用户实测身体左偏
      const contentCx = px1 >= px0 ? feetCx(d, W, { minx: px0, maxx: px1, miny: py0, maxy: py1 }) : (fx0 + fx1 + 1) / 2;
      const cx = (!byCols && cellAlign) ? contentCx - (k + 0.5) * cw : 0;
      cells.push({ png, w, h, cx, off: contentCx - fx0, dy: cellAlign ? yb - fy1 : 0 });
    }
    // side 要装得下：帧本身的宽高（含斜投影）+ 地线沉降（本行最低帧与悬空帧的落差 dy+h）
    let side = 0;
    for (const c of cells) if (c) side = Math.max(side, c.w, c.h, c.dy + c.h + 2,
      (!byCols && sheet.align !== 'bbox') ? Math.ceil(Math.abs(c.cx) * 2 + Math.max(c.w, c.h)) : 0);
    // 摆放：让「人物本体中心」落到格子中心（off = 本体中心在裁切图里的 x），影子随图右垂
    const comps = cells.map((c, k) => c && ({ input: c.png, left: Math.round(k * side + side / 2 - c.cx - c.off), top: Math.round(side - 2 - c.dy - c.h) }));
    const dir = row.dir || 's';   // 表演型 NPC 只有正面；怪物每行写明方向（n/ne/e/se/s，另三个方向由打包时镜像）
    const out = join(rawDir, `${sheet.prefix}_${row.action}_${dir}.png`);
    await sharp({ create: { width: side * row.cols, height: side, channels: 4, background: { r: 0, g: 0, b: 0, alpha: 0 } } }).composite(comps.filter(Boolean)).png().toFile(out);
    console.log(`  ${row.action}(${dir}): ${row.cols} 帧 ${byCols ? '' : '(等分格) '}格子边长 ${side}，各帧 ${cells.map((c) => c ? c.w + 'x' + c.h : '空').join(' ')} → art/raw/${sheet.prefix}_${row.action}_${dir}.png`);
  }
}
process.exit(bad ? 1 : 0);

#!/usr/bin/env node
// 按 pack.json 把 mod 的原始美术打成图集，并改写 mod.json 的 images / npcs / monsters 三节。
// 用法：node scripts/mod_pack.mjs mods/<id>      （整图先过 mod_split_sheet.mjs）
//
// pack.json 是美术的唯一事实来源：这三节每次整节重写，mod.json 的其余字段（id/name/version 以外）原样保留。
// 字段说明见 .claude/skills/mir2-mod-asset/references/spec.md。
import { readFileSync, writeFileSync, existsSync, mkdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { ROOT, MA14, MON_SLOT, DIRS, loadSharp, buildFrames, loopFrames, writeAtlas, writeIconAtlas, writePreview } from './mod_pack_lib.mjs';

const modDir = resolve(ROOT, process.argv[2] || '');
const packFile = join(modDir, 'pack.json');
if (!process.argv[2] || !existsSync(packFile)) {
  console.error('用法：node scripts/mod_pack.mjs mods/<id>（目录里要有 pack.json）'); process.exit(2);
}
const pack = JSON.parse(readFileSync(packFile, 'utf8'));
const sharp = loadSharp(pack.sharp);
const dataDir = join(modDir, 'Data'); const rawDir = join(modDir, 'art', 'raw'); const iconDir = join(modDir, 'art', 'icons');
const previewDir = join(modDir, 'art', 'preview');
const modFile = join(modDir, 'mod.json');
const mod = existsSync(modFile) ? JSON.parse(readFileSync(modFile, 'utf8')) : {};
const check = (cond, msg) => { if (!cond) { console.error(msg); process.exit(2); } };
check(/^[A-Za-z0-9_-]{1,40}$/.test(pack.id || ''), 'pack.json 缺少合法的 id（字母数字下划线，≤40）');
check(Array.isArray(pack.actors) || pack.icons, 'pack.json 至少要有 actors 或 icons');

mod.id = pack.id; if (pack.name) mod.name = pack.name; if (pack.version) mod.version = pack.version;
mod.images = {}; mod.npcs = {}; mod.monsters = {};
for (const a of pack.actors || []) {
  check(a.name && a.kind && Number.isInteger(a.appr), '每个 actor 需要 name / kind / appr');
  const lib = a.lib || `${a.kind === 'npc' ? 'npc' : 'mon'}_${a.name}`;
  const offset = a.offset ?? 0;
  let entries; let count = 0;
  if (a.kind === 'npc') {
    check(a.appr >= 200, `NPC ${a.name} 的 appr 必须 ≥ 200（mod 号段，HANDOFF-MODS §4）`);
    check(Array.isArray(a.loop) && a.loop.length, `NPC ${a.name} 需要 loop（按播放顺序列动作名）`);
    // 影子不在这里合成：生图原图自带（提示词要求），拆条时已转成半透明黑；
    // 固定锚点模式（actor.cell）整条只做几何缩放，详见 loopFrames
    const frames = await loopFrames(sharp, rawDir, a.name, a.loop, a.targetH ?? 84, a.actions, a.cell);
    // 8 个方向共用同一套帧（表演型 NPC 永远正面，MerChant 的 face 填什么都不影响画面），图集里相同 PNG 只存一份
    count = frames.length;
    entries = DIRS.flatMap((_, d) => frames.map((f, i) => [offset + d * count + i, f]));
    await writePreview(sharp, previewDir, a.name, frames, a.ftime ?? 110);
    mod.npcs[a.appr] = { lib, offset, stand: { start: 0, frame: count, skip: 0, ftime: a.ftime ?? 110 } };
  } else if (a.kind === 'monster') {
    check(a.appr >= 1000, `怪物 ${a.name} 的 appr 必须 ≥ 1000（mod 号段，HANDOFF-MODS §4）`);
    check(offset % MON_SLOT === 0, `怪物 ${a.name} 的 offset 必须是 ${MON_SLOT} 的倍数`);
    entries = Object.entries(await buildFrames(sharp, rawDir, a.name, MA14, a.targetH ?? 70)).map(([k, f]) => [offset + Number(k), f]);
    mod.monsters[a.appr] = { lib, offset };
  } else check(false, `actor ${a.name} 的 kind 只能是 npc 或 monster`);
  await writeAtlas(sharp, dataDir, lib, entries, { palette: pack.palette !== false });
  mod.images[lib] = { a: `Data/${lib}.json` };
  console.log(`  ${a.kind} ${a.name}: appr ${a.appr}${count ? `，${count} 帧循环` : '，MA14'} → 图集 ${lib}`);
}
for (const [name, spec] of Object.entries(pack.icons || {})) {
  check(spec.files?.length, `图标集 ${name} 缺少 files`);
  await writeIconAtlas(sharp, iconDir, dataDir, name, spec.size ?? 29, spec.files.map((f, i) => [i, f]), { palette: pack.palette !== false });
  mod.images[name] = { a: `Data/${name}.json`, from: spec.from ?? 10000 };
}
mkdirSync(modDir, { recursive: true });
writeFileSync(modFile, JSON.stringify(mod, null, 2) + '\n');
console.log('mod.json 已更新');

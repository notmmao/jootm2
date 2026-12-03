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
// 去底、取帧、排帧、写图集在 mod_pack_lib.mjs（规则照搬 ddtl 的 tools/pack-actor.mjs /
// pack-items.mjs）；自己做新 NPC/怪物/物品走 .claude/skills/mir2-mod-asset 的通用流程。
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { ROOT, MA14, MA50, MON_SLOT, loadSharp, buildFrames, writeAtlas, writeIconAtlas } from './mod_pack_lib.mjs';

const ddtlRoot = resolve(ROOT, process.argv[2] || '../jootm2-ddtl');
const RAW = join(ddtlRoot, 'art/raw');
const OUT = join(ROOT, 'mods', 'ddtl-sample');
const DATA = join(OUT, 'Data');
const sharp = loadSharp(join(ddtlRoot, 'tools'));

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

// 怪物 ×2：mg → 角兽（偏移 0），mc → 矿坑尸鬼（偏移 440），目标高 70（pack-actor 怪物缺省）。
// 影子来自 ddtl 原画自带（抖动实色），这里不做程序合成；量化到原版 256 色与 mod_pack.mjs 同规格
const monEntries = [];
for (const [pre, offset] of [['mg', 0], ['mc', MON_SLOT]]) {
  const fr = await buildFrames(sharp, RAW, pre, MA14, 70);
  for (const [k, f] of Object.entries(fr)) monEntries.push([offset + Number(k), f]);
}
await writeAtlas(sharp, DATA, 'mon_ddtl', monEntries);

// NPC ×1：n_alchemist（药师·老林），MA50 只有待机，目标高 84（pack-actor NPC 缺省）
const npcFr = await buildFrames(sharp, RAW, 'n_alchemist', MA50, 84);
await writeAtlas(sharp, DATA, 'npc_ddtl', Object.entries(npcFr).map(([k, f]) => [Number(k), f]));

// 物品图标 ×3：帧 0..2 → looks 10000..10002；背包 29 / 地面 34
const ICONS = [[0, 'it_hp_s'], [1, 'it_mp_s'], [2, 'it_hp_m']];
await writeIconAtlas(sharp, RAW, DATA, 'items', 29, ICONS);   // ≤32×29（背包/快捷栏格子规格），快捷栏按原尺寸居中才放得下
await writeIconAtlas(sharp, RAW, DATA, 'dnitems', 34, ICONS);

writeText('gamedata/mud2/DB/StdItems.csv', STD_ITEMS);
writeText('gamedata/mud2/DB/Monster.csv', MONSTERS);
writeText('gamedata/Mir200/Envir/MonGen.txt', MON_GEN);
writeText('gamedata/Mir200/Envir/MonItems/角兽.txt', DROP_SHIJIE);
writeText('gamedata/Mir200/Envir/MonItems/矿坑尸鬼.txt', DROP_SHIGUI);
writeText('gamedata/Mir200/Envir/MerChant.txt', MERCHANT);
writeText('gamedata/Mir200/Envir/Market_Def/dd_potion-0.txt', SHOP_SCRIPT);
writeFileSync(join(OUT, 'mod.json'), JSON.stringify(MOD_JSON, null, 2) + '\n');
console.log('mod.json 写入完成 →', OUT);

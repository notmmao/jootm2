#!/usr/bin/env node
/** 血球/魔法球数字离线单测（Node，无浏览器依赖）。
 *  2026-12-04 用户要求：左侧球形 HP/MP 指示器显示数字，菜单可开关。
 *  验证 _drawVitalNumbers 的文案/位置/描边口径，以及开关的状态持久化与即时重绘。
 */
const store = new Map();
globalThis.localStorage = {
    getItem(k) { return store.has(k) ? store.get(k) : null; },
    setItem(k, v) { store.set(k, String(v)); },
};
globalThis.document = {
    createElement() { return { getContext() { return {}; }, style: {}, appendChild() {}, remove() {} }; },
    addEventListener() {}, removeEventListener() {}, querySelector() { return null; },
};
globalThis.window = { addEventListener() {}, removeEventListener() {}, innerWidth: 800, innerHeight: 600, devicePixelRatio: 1 };

const { PlayScene } = await import('../frontend/scene/PlayScene.mjs');
const scene = Object.create(PlayScene.prototype);   // 不跑构造函数，只测纯绘制/开关逻辑

let pass = 0, fail = 0;
function check(name, cond, detail = '') {
    if (cond) { pass++; console.log(`  PASS  ${name}`); }
    else { fail++; console.log(`  FAIL  ${name}${detail ? ' · ' + detail : ''}`); }
}

function capture(p, w, h, warrior) {
    const texts = [], strokes = [];
    let fill = null, stroke = null, font = '', align = '', baseline = '', lineWidth = null;
    const ctx = {
        set font(v) { font = v; }, get font() { return font; },
        set textAlign(v) { align = v; }, get textAlign() { return align; },
        set textBaseline(v) { baseline = v; }, get textBaseline() { return baseline; },
        set fillStyle(v) { fill = v; }, get fillStyle() { return fill; },
        set strokeStyle(v) { stroke = v; }, get strokeStyle() { return stroke; },
        set lineWidth(v) { lineWidth = v; }, get lineWidth() { return lineWidth; },
        fillText(t, x, y) { texts.push({ t, x, y, fill, font, align, baseline }); },
        strokeText(t, x, y) { strokes.push({ t, x, y, stroke, lineWidth }); },
    };
    scene._drawVitalNumbers(ctx, p, w, h, warrior);
    return { texts, strokes };
}

check('PlayScene 提供 _drawVitalNumbers', typeof scene._drawVitalNumbers === 'function');

// ---- 普通球：Prguse[4] 左半 HP / 右半 MP，92×90 ----
{
    const { texts, strokes } = capture({ hp: 123, maxHp: 200, mp: 45, maxMp: 100 }, 92, 90, false);
    check('普通球画出 HP 与 MP 两个数字', texts.length === 2, JSON.stringify(texts));
    check('HP 文案 当前/最大', texts[0]?.t === '123/200', texts[0]?.t);
    check('MP 文案 当前/最大', texts[1]?.t === '45/100', texts[1]?.t);
    check('HP 在左半中心 x=23', texts[0]?.x === 23, `${texts[0]?.x}`);
    check('MP 在右半中心 x=69', texts[1]?.x === 69, `${texts[1]?.x}`);
    check('两数字纵向居中 y=45', texts.every(t => t.y === 45), JSON.stringify(texts.map(t => t.y)));
    check('白字黑边（fill/stroke）', texts.every(t => t.fill === '#fff')
        && strokes.every(s => s.stroke === '#000'), JSON.stringify(strokes));
    check('字体与中心对齐', texts.every(t => t.font === '10px SimSun,serif'
        && t.align === 'center' && t.baseline === 'middle'), JSON.stringify(texts));
    check('描边宽度 2px', strokes.every(s => s.lineWidth === 2), JSON.stringify(strokes));
}

// ---- 武士 lv<26 单红球：96×92，只在中央标 HP ----
{
    const { texts } = capture({ hp: 88, maxHp: 88, mp: 12, maxMp: 30 }, 96, 92, true);
    check('武士单球只画 HP 一个数字', texts.length === 1, JSON.stringify(texts));
    check('武士 HP 文案', texts[0]?.t === '88/88', texts[0]?.t);
    check('武士数字居中 x=48 / y=46', texts[0]?.x === 48 && texts[0]?.y === 46, JSON.stringify(texts));
}

// ---- 边界：小数向上取整、0 血/0 蓝不崩 ----
{
    const { texts } = capture({ hp: 12.7, maxHp: 200, mp: 0, maxMp: 100 }, 92, 90, false);
    check('小数 HP 向上取整', texts[0]?.t === '13/200', texts[0]?.t);
    check('MP=0 正常显示', texts[1]?.t === '0/100', texts[1]?.t);
}
{
    const { texts } = capture({ hp: 0, maxHp: 0, mp: 0, maxMp: 0 }, 92, 90, false);
    check('maxHp/maxMp=0 不产生 NaN', texts.every(t => !t.t.includes('NaN')), texts.map(t => t.t).join(','));
}

// ---- 菜单开关：持久化 + 作废 HUD 缓存 + 立即重绘 ----
{
    scene._hudMode = { showVitalNumbers: true };
    scene._hudKey = 'stale-key';
    let renders = 0, syncs = 0;
    scene._renderHud = () => { renders++; };
    scene._syncHudBtn = () => {}; scene._syncHpBtn = () => {}; scene._syncNameBtn = () => {};
    scene._syncVitalBtn = () => { syncs++; };
    scene._log = () => {};

    scene._setHudPref('showVitalNumbers', false, '血球/魔法球数字');
    check('关闭写入 localStorage=0', store.get('jootm2.showVitalNumbers') === '0', store.get('jootm2.showVitalNumbers'));
    check('关闭后内存状态同步', scene._hudMode.showVitalNumbers === false);
    check('关闭作废旧 _hudKey（防数值不变时跳过重绘）', scene._hudKey === null, String(scene._hudKey));
    check('关闭立即触发 _renderHud', renders === 1, `renders=${renders}`);
    check('关闭刷新菜单按钮文字', syncs === 1, `syncs=${syncs}`);

    scene._setHudPref('showVitalNumbers', true, '血球/魔法球数字');
    check('再开启写入 localStorage=1', store.get('jootm2.showVitalNumbers') === '1');
    check('再开启同样触发重绘', renders === 2, `renders=${renders}`);
}

console.log(`\n结果: ${pass} PASS / ${fail} FAIL`);
process.exit(fail ? 1 : 0);

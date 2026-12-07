// 音频链路的零依赖前端回归（Node 22+，不需要浏览器）：
//   node scripts/test_audio.mjs
// 用最小 DOM/Audio/localStorage/fetch 桩驱动 SoundManager，覆盖索引、编号播放、
// 节流、404→WAV 回退、BGM、事件映射、按钮/背包点击、开关与持久化。

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const map = JSON.parse(readFileSync(path.join(root, 'frontend/audio/audio_map.json'), 'utf8'));

const log = [];
class FakeAudio {
    constructor(src = '') {
        this.src = src;
        this.paused = true;
        this.ended = false;
        this.volume = 1;
        this._listeners = new Map();
        FakeAudio.created.push(this);
    }
    addEventListener(type, fn) {
        if (!this._listeners.has(type)) this._listeners.set(type, []);
        this._listeners.get(type).push(fn);
    }
    removeEventListener(type, fn) {
        const l = this._listeners.get(type) || [];
        const i = l.indexOf(fn);
        if (i >= 0) l.splice(i, 1);
    }
    fire(type) { for (const fn of (this._listeners.get(type) || []).slice()) fn(); }
    cloneNode() { return new FakeAudio(this.src); }
    play() { this.paused = false; FakeAudio.played.push(this.src); return Promise.resolve(); }
    pause() { this.paused = true; }
}
FakeAudio.created = [];
FakeAudio.played = [];

const storage = new Map();
class FakeElement {
    constructor(props) { Object.assign(this, props); }
}
globalThis.Audio = FakeAudio;
globalThis.Element = FakeElement;
globalThis.HTMLInputElement = class {};
globalThis.HTMLTextAreaElement = class {};
globalThis.document = { addEventListener() {} };
globalThis.localStorage = {
    getItem: (k) => storage.has(k) ? storage.get(k) : null,
    setItem: (k, v) => storage.set(k, String(v)),
};
globalThis.fetch = async (url) => {
    assert.equal(url, '/audio/audio_map.json');
    return { ok: true, json: async () => map };
};
globalThis.btoa = globalThis.btoa || ((s) => Buffer.from(s, 'binary').toString('base64'));

const { sound, SFX, itemClickSound } = await import('../frontend/audio/SoundManager.mjs');

let passed = 0, total = 0;
function ck(label, fn) {
    total++;
    try { fn(); passed++; console.log('  PASS ' + label); }
    catch (e) { console.error('  FAIL ' + label + ' :: ' + e.message); process.exitCode = 1; }
}
const lastUrl = () => FakeAudio.played[FakeAudio.played.length - 1];
const playCount = () => FakeAudio.played.length;

ck('索引规模：714 编号 / 723 mp3 / 7 BGM / 15 缺失', () => {
    assert.equal(Object.keys(map.sounds).length, 714);
    assert.equal(Object.keys(map.files).length, 723);
    assert.equal(Object.keys(map.bgm).length, 7);
    assert.equal(map.missing.length, 15);
    assert.equal(map.audioDir, 'Audio/');
});
ck('SoundUtil.ItemClickSound 映射', () => {
    assert.equal(itemClickSound(0), SFX.clickDrug);
    assert.equal(itemClickSound(5), SFX.clickWeapon);
    assert.equal(itemClickSound(22), SFX.clickRing);
    assert.equal(itemClickSound(999), SFX.itemClick);
});
ck('132 号指向非数字文件名 M12-1.wav', () => {
    assert.equal(map.sounds['132'].wav, 'Wav/M12-1.wav');
});
ck('BGM 文件名大小写/空格按磁盘实际解析', () => {
    assert.equal(map.bgm.field.wav, 'Wav/Field2.wav');
});
ck('intro/gameover 按试听结论交换（不改 Delphi 常量、不重转码）', () => {
    assert.equal(map.bgm.intro.mp3, 'game_over2.mp3');
    assert.equal(map.bgm.intro.wav, 'Wav/Game over2.wav');
    assert.equal(map.bgm.gameover.mp3, 'log-in-long2.mp3');
    assert.equal(map.bgm.gameover.wav, 'Wav/Log-in-long2.wav');
    assert.notEqual(map.bgm.intro.mp3, map.bgm.gameover.mp3);
});

const handlers = [];
const conn = { on: (t, h) => handlers.push([t, h]), onClose: null };
sound.install(conn);
await sound._loadMap();
sound._unlock();

ck('install 注册 * 通配监听并加载索引', () => {
    assert.ok(handlers.some(([t]) => t === '*'));
    assert.equal(sound.status().soundIds, 714);
    assert.equal(sound.status().unlocked, true);
});
ck('按编号播放 mp3（/resources/Audio/103.mp3）', () => {
    sound.lastAt.clear();
    assert.equal(sound.play(103), true);
    assert.equal(lastUrl(), '/resources/Audio/103.mp3');
});
ck('同类事件 80ms 节流', () => {
    assert.equal(sound.play(103), false);
});
ck('sound.lst 缺失编号静默跳过', () => {
    assert.equal(sound.play(291), false);
});
ck('mp3 404 → 回退原始 WAV（只回退一次）', () => {
    sound.sounds['104'] = { mp3: 'missing-on-purpose.mp3', wav: 'Wav/104.wav' };
    sound.lastAt.clear();
    assert.equal(sound.play(104), true);
    const el = FakeAudio.created[FakeAudio.created.length - 1];
    el.fire('error');
    assert.equal(lastUrl(), '/resources/Wav/104.wav');
    const n = playCount();
    el.fire('error');
    assert.equal(playCount(), n);
});
ck('BGM 场景切换与音量', () => {
    sound.setBgm('field');
    assert.ok(lastUrl().endsWith('/Audio/' + map.bgm.field.mp3));
    sound.setBgm('select');
    assert.ok(lastUrl().endsWith('/Audio/' + map.bgm.select.mp3));
    assert.equal(sound.setBgmVolume(0.3), 0.3);
    assert.equal(sound.bgmAudio.volume, 0.3);
});
ck('开关与音量持久化到 localStorage', () => {
    assert.equal(sound.toggle(), false);
    assert.equal(storage.get('mir2.sound.enabled'), '0');
    assert.equal(sound.toggle(), true);
    assert.equal(storage.get('mir2.sound.enabled'), '1');
    sound.setVolume(0.5);
    assert.equal(storage.get('mir2.sound.volume'), '0.5');
});
// §15：原版 PlayScn.pas 主场景音乐是 PlaySound(s_main_theme=102)，不是 bmg_field(Field2)。
// enterGame 现在切到派生的 play 键，且按原版 46 秒周期重播（非无缝 loop）。
ck('enterGame → selfId + play BGM(s_main_theme=102)', () => {
    sound._onMessage({ type: 'enterGame', player: { id: 7 } });
    assert.equal(sound.selfId, 7);
    assert.equal(sound.bgmKey, 'play');
    assert.equal(sound.bgmAudio.loop, false);
    assert.ok(lastUrl().endsWith('/Audio/102.mp3'));
});
ck('move(自己) → 脚步声；节流 250ms', () => {
    sound.lastAt.clear();
    FakeAudio.played.length = 0;
    sound._onMessage({ type: 'move', id: 7, run: false });
    assert.equal(lastUrl(), '/resources/Audio/1.mp3');
    sound._onMessage({ type: 'move', id: 7, run: false });
    assert.equal(playCount(), 1);
});
ck('attack(自己, 烈火 swordHit=26) → 137；被打 → 138', () => {
    sound.lastAt.clear();
    FakeAudio.played.length = 0;
    sound._onMessage({ type: 'attack', attackerId: 7, targetId: 9, swordHit: 26, damage: 12 });
    assert.ok(lastUrl().endsWith('/137.mp3'));
    sound._onMessage({ type: 'attack', attackerId: 9, targetId: 7, damage: 5 });
    assert.ok(lastUrl().endsWith('/138.mp3'));
});
ck('金币增加 → 106', () => {
    sound.lastAt.clear();
    FakeAudio.played.length = 0;
    sound._onMessage({ type: 'bagUpdate', gold: 100 });
    sound._onMessage({ type: 'bagUpdate', gold: 140 });
    assert.ok(lastUrl().endsWith('/106.mp3'));
});
ck('spellCast → 起手音 10010；雷电术起手缺音静默、发动播爆炸音 10112；death(自己) → 144 + gameover', () => {
    sound.lastAt.clear();
    FakeAudio.played.length = 0;
    sound._onMessage({ type: 'spellCast', casterId: 7, magicId: 1 });
    assert.ok(lastUrl().endsWith('/10010.mp3'));
    // 雷电术 11：本资源包 sound.lst 的 10110/10111 指向缺失的 M11-1.wav → 起手静默
    // （不得回退成 118 点击音，用户 2026-11-30「雷电术音效不对」根因）；
    // 真正的雷声是施法发动帧的爆炸音 10112 = M11-2.wav（PlayScene magicFire 特效处播）。
    sound.lastAt.clear();
    FakeAudio.played.length = 0;
    sound._onMessage({ type: 'spellCast', casterId: 7, magicId: 11 });
    assert.equal(playCount(), 0);
    sound.magicExplode(11);
    // 10112 与 1923 指向同一 M11-2.wav，转码产物按最小编号去重为 1923.mp3
    assert.ok(lastUrl().endsWith('/1923.mp3'));
    FakeAudio.played.length = 0;
    sound._onMessage({ type: 'death', id: 7 });
    // 自己死亡：先播 144 死亡音、随后切 gameover BGM（Actor.pas:2388-2395），144 不在末位
    assert.ok(FakeAudio.played.some(u => u.endsWith('/144.mp3')));
    assert.equal(sound.bgmKey, 'gameover');
});
ck('全局点击：普通按钮 103 / data-sfx=108 药品格', () => {
    sound.lastAt.clear();
    FakeAudio.played.length = 0;
    sound._onClick({ target: new FakeElement({
        closest: () => null, style: { cursor: 'pointer' }, parentElement: null }) });
    assert.ok(lastUrl().endsWith('/103.mp3'));
    sound.lastAt.clear();
    sound._onClick({ target: new FakeElement({
        closest: () => ({ dataset: { sfx: '108' } }), parentElement: null }) });
    assert.ok(lastUrl().endsWith('/108.mp3'));
});
// 2026-12-07 23:35 用户实测「BGM 没播完就重播 + 倒计时没声音」：
// ①倒计时阶段 eventCountdown.bgmUrl 直接播放（不再静默预取）；
// ②活动曲用独立 key，绝不沿用主场景 play 触发 46 秒周期重播；
// ③开战 eventBgm 带同 URL 幂等，不掐断重头。
ck('倒计时 eventCountdown.bgmUrl 直接播放（不预取）', () => {
    sound.lastAt.clear();
    FakeAudio.played.length = 0;
    sound._onMessage({ type: 'eventCountdown', bgmUrl: '/resources/mods/monster-siege/assets/siege-v1.mp3' });
    assert.equal(sound.bgmKey, 'event');
    assert.equal(sound.bgmAudio.loop, true);        // 独立 key → loop，非 play 的 timed 重播
    assert.equal(sound._bgmReplayTimer, null);      // 无 46 秒重播定时器
    assert.equal(lastUrl(), '/resources/mods/monster-siege/assets/siege-v1.mp3');
});
ck('倒计时来自 play 场景也不沿用 key（防 46 秒掐断重播）', () => {
    sound.setBgm('play');                          // 先切回主场景 timed 模式
    assert.equal(sound.bgmKey, 'play');
    assert.equal(sound.bgmAudio.loop, false);
    sound._onMessage({ type: 'eventBgm', url: '/resources/mods/x.mp3', key: null });
    assert.equal(sound.bgmKey, 'event');
    assert.equal(sound.bgmAudio.loop, true);
    assert.equal(sound._bgmReplayTimer, null);
});
ck('开战 eventBgm 同 URL 幂等，不掐断倒计时已播的曲', () => {
    sound.lastAt.clear();
    const before = FakeAudio.played.length;
    sound._onMessage({ type: 'eventBgm', url: '/resources/mods/x.mp3', key: null });
    assert.equal(FakeAudio.played.length, before);  // 同 URL 不重新 play
    assert.equal(sound.bgmAudio.paused, false);
});
ck('eventBgm key=null 无 url → 回落主场景 play（timed 恢复）', () => {
    sound._onMessage({ type: 'eventBgm', key: null });
    assert.equal(sound.bgmKey, 'play');
    assert.equal(sound.bgmAudio.loop, false);
});
ck('status() 调试字段齐全', () => {
    const s = sound.status();
    for (const k of ['enabled', 'unlocked', 'mapReady', 'fallback', 'bgmKey',
                     'soundIds', 'missingIds', 'volume', 'bgmVolume', 'selfId']) {
        assert.ok(k in s, k);
    }
});

console.log(`音频前端回归: ${passed}/${total} PASS`);
if (process.exitCode) process.exit(1);

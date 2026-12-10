// 移动端触屏控制：画面外左右/上下控制栏 + 虚拟摇杆 + 动作按钮。
// 设计要点：
//   1) 只有「移动触屏设备」才创建 UI（桌面端零 DOM、零监听，不干扰键鼠）；
//   2) 控件挂在 body 的 fixed 层，由 viewport.fitStage 预留 insets，永不压游戏画面；
//   3) 摇杆只采集输入，输出 8 方向 + 走/跑，由 PlayScene 复用既有 move 发送节流；
//   4) 控件坐标直接用 CSS 像素（不再经 #stage 缩放），摇杆向量按 CSS 像素计算。
// 参考：幸存者分支 frontend/survivors/touch.mjs（同一套 Pointer Events 方案）。

import { toLocal, onStageFit } from '../core/viewport.mjs';

const STICK_R = 48;        // 兜底半径（CSS px）；实际按摇杆元素尺寸计算
const AXIS_DEAD = 0.24;    // 死区：轻微抖动不算移动
const RUN_THRESHOLD = 0.72; // 推到 72% 以上自动跑（原版右键跑）
const RAIL_MIN = 104;      // 侧栏最小宽度（CSS px）
const RAIL_MAX = 168;
const LONGPRESS_MS = 550;  // 长按判定：按住不动 550ms（对标原生 contextmenu 习惯）
const LONGPRESS_SLOP = 10; // 允许的手指抖动容差（逻辑像素）

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

// 技能短名（按钮最多显示 2 个汉字）。键 = Magic.csv 的 MagId；未列出的技能
// 退回服务端下发的全名截前 2 字，保证新增技能也不会显示空按钮。
const SKILL_SHORT = {
    1: '火球', 2: '治愈', 3: '剑术', 4: '精神', 5: '大火', 6: '施毒',
    7: '攻杀', 8: '抗拒', 9: '地火', 10: '疾光', 11: '雷电', 12: '刺杀',
    13: '火符', 14: '幽灵', 15: '战甲', 16: '困魔', 17: '骷髅', 18: '隐身',
    19: '群隐', 20: '诱惑', 21: '瞬移', 22: '火墙', 23: '爆裂', 24: '雷光',
    25: '半月', 26: '烈火', 27: '野蛮', 28: '启示', 29: '群疗', 30: '神兽',
    31: '魔盾', 32: '圣言', 33: '冰咆',
};

/** 技能短名：优先映射表，其次全名前 2 个字符（按 Unicode 码点，不切坏汉字）。 */
export function shortSkillName(magicId, fullName) {
    if (SKILL_SHORT[magicId]) return SKILL_SHORT[magicId];
    const s = String(fullName || '');
    return s ? Array.from(s).slice(0, 2).join('') : '';
}

/**
 * 触屏 HUD 用户偏好（本服功能 2026-12-10，用户拍板「PC 端也能开，默认不开」）。
 * - true：强制开（PC 也能看到摇杆/技能栏）；false：强制关；null：跟随硬件探测。
 * 存 localStorage['jootm2.touchHud']，系统菜单里可开关，即时生效不用重登。
 */
export function touchHudPref() {
    try {
        const v = localStorage.getItem('jootm2.touchHud');
        if (v === '1') return true;
        if (v === '0') return false;
    } catch (_) { /* 隐私模式 */ }
    return null;
}

/**
 * 是否移动触屏设备（等价「触屏 HUD 该不该开」）。
 * - URL `?touch=1` / `?touch=0` 最高优先（触屏笔记本手动开、自动化回归用）；
 * - 其次用户偏好 `jootm2.touchHud`（PC 强制开/触屏强制关都走这条）；
 * - 兜底硬件探测：`pointer:coarse` + `maxTouchPoints>0`，避免带触摸屏的桌面误触发；
 *   移动端 UA + 触点/ontouchstart 覆盖少数不报 pointer:coarse 的浏览器。
 */
export function isTouchDevice() {
    try {
        const q = new URLSearchParams(location.search).get('touch');
        if (q === '1') return true;
        if (q === '0') return false;
    } catch (_) { /* ignore */ }
    const pref = touchHudPref();
    if (pref !== null) return pref;
    try {
        const coarse = !!(window.matchMedia && window.matchMedia('(pointer: coarse)').matches);
        const points = navigator.maxTouchPoints || 0;
        if (coarse && points > 0) return true;
        const ua = navigator.userAgent || '';
        const mobileUA = /Android|iPhone|iPad|iPod|Mobile|Windows Phone|BlackBerry/i.test(ua);
        if (mobileUA && (points > 0 || 'ontouchstart' in window)) return true;
    } catch (_) { /* ignore */ }
    return false;
}

// iOS 刘海/圆角安全区：env() 只能由 CSS 求值，挂一个零尺寸探针读计算值。
let _safeProbe = null;
function safeArea() {
    if (!_safeProbe) {
        _safeProbe = document.createElement('div');
        _safeProbe.style.cssText = 'position:fixed;left:0;top:0;width:0;height:0;visibility:hidden;'
            + 'padding:env(safe-area-inset-top,0px) env(safe-area-inset-right,0px) '
            + 'env(safe-area-inset-bottom,0px) env(safe-area-inset-left,0px);';
        document.body.appendChild(_safeProbe);
    }
    const cs = getComputedStyle(_safeProbe);
    return {
        t: parseFloat(cs.paddingTop) || 0,
        r: parseFloat(cs.paddingRight) || 0,
        b: parseFloat(cs.paddingBottom) || 0,
        l: parseFloat(cs.paddingLeft) || 0,
    };
}

/** 横屏为左右侧栏、竖屏为上下栏。返回舞台需要预留的 CSS px。 */
export function touchInsets() {
    if (!isTouchDevice()) return { l: 0, r: 0, t: 0, b: 0 };
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    if (vh >= vw * 1.15) {
        const sa = safeArea();
        const tb = Math.round(clamp(vh * 0.08, 48, 72));
        const bb = Math.round(clamp(vh * 0.2, 160, 190) * 1.18);   // 下栏加高容纳功能键行
        return { l: 0, r: 0, t: tb + Math.round(sa.t), b: bb + Math.round(sa.b) };
    }
    const rail = Math.round(clamp(vh * 0.18, RAIL_MIN, RAIL_MAX));
    return { l: rail, r: rail, t: 0, b: 0 };
}

const STYLE = `
#touch-ui{position:fixed;inset:0;pointer-events:none;z-index:60;}
#touch-ui,#touch-ui *{box-sizing:border-box;}
#touch-ui .tr-container{position:absolute;display:none;pointer-events:none;
  background:linear-gradient(180deg,#17120b 0%,#0e0a06 58%,#090604 100%);
  box-shadow:inset 0 0 0 1px rgba(154,122,63,.16),0 0 30px rgba(0,0,0,.65);}
#touch-rail-left{flex-direction:column;align-items:center;justify-content:space-between;
  padding:10px 0;border-right:1px solid #6e5426;}
#touch-rail-right{flex-direction:column;align-items:center;justify-content:space-between;
  padding:10px 0;border-left:1px solid #6e5426;}
#touch-bar-top{flex-direction:row;align-items:center;justify-content:center;gap:9px;
  padding:0 10px;border-bottom:1px solid #6e5426;}
#touch-bar-bottom{flex-direction:row;align-items:center;justify-content:space-between;
  padding:0 12px;border-top:1px solid #6e5426;}
.tr-group{display:flex;flex-direction:column;align-items:center;gap:8px;}
.tr-group.row{flex-direction:row;gap:6px;}
.tr-grid{display:grid;grid-template-columns:repeat(2,auto);gap:7px;}
.tr-cluster{display:flex;flex-direction:column;align-items:flex-end;gap:6px;}
.tr-cluster .row{display:flex;align-items:flex-end;gap:8px;}
.tr-btn{position:relative;border-radius:50%;display:flex;align-items:center;justify-content:center;
  background:radial-gradient(circle at 34% 28%,#332813 0%,#241b10 46%,#0b0805 100%);
  border:1px solid #9a7a3f;color:#f0dfae;font-family:SimSun,"宋体",serif;
  letter-spacing:1px;text-shadow:0 1px 2px #000,0 0 6px rgba(0,0,0,.8);flex:none;
  box-shadow:inset 0 0 0 2px rgba(0,0,0,.55),inset 0 1px 0 rgba(255,236,180,.14),
    inset 0 -2px 6px rgba(0,0,0,.7),0 0 0 1px #000,0 3px 10px rgba(0,0,0,.55);
  pointer-events:auto;touch-action:manipulation;-webkit-tap-highlight-color:transparent;
  width:calc(var(--rail)*.46);height:calc(var(--rail)*.46);
  font-size:calc(var(--rail)*.135);padding:0;}
.tr-btn::after{content:"";position:absolute;inset:6px;border-radius:50%;
  border:1px solid rgba(216,185,106,.16);pointer-events:none;}
.tr-btn.tr-fn{width:calc(var(--rail)*.40);height:calc(var(--rail)*.40);
  font-size:calc(var(--rail)*.125);border-radius:12px;}
.tr-btn.tr-fn::after{border-radius:8px;}
.tr-btn.tr-pick{width:calc(var(--rail)*.54);height:calc(var(--rail)*.54);}
/* 快捷栏 1-6：横屏左栏 2×3 网格、竖屏顶栏 1×6，占满对应栏位 */
.tr-btn.tr-quick{width:calc(var(--rail)*.40);height:calc(var(--rail)*.40);
  font-size:calc(var(--rail)*.16);border-radius:10px;}
.tr-btn.tr-quick::after{border-radius:7px;}
.tr-btn.tr-more{width:calc(var(--rail)*.38);height:calc(var(--rail)*.30);
  border-radius:12px;font-size:calc(var(--rail)*.11);}
.tr-btn.tr-more::after{border-radius:8px;}
.tr-btn.tr-attack{width:calc(var(--rail)*.66);height:calc(var(--rail)*.66);
  font-size:calc(var(--rail)*.22);
  background:radial-gradient(circle at 34% 28%,#57231a 0%,#2a110c 46%,#0b0504 100%);
  border-color:#b4533c;box-shadow:inset 0 0 0 2px rgba(0,0,0,.55),
    inset 0 1px 0 rgba(255,180,140,.16),inset 0 -2px 8px rgba(0,0,0,.75),
    0 0 0 1px #000,0 0 22px rgba(150,50,30,.28),0 3px 10px rgba(0,0,0,.55);}
.tr-btn.tr-attack::after{border-color:rgba(212,120,90,.24);}
#touch-ui.compact .tr-btn.tr-pick,#touch-ui.compact .tr-btn.tr-potion{
  width:calc(var(--rail)*.44);height:calc(var(--rail)*.44);}
#touch-ui.compact .tr-btn.tr-fn{width:calc(var(--rail)*.38);height:calc(var(--rail)*.38);}
#touch-ui.compact .tr-btn.tr-attack{width:calc(var(--rail)*.62);height:calc(var(--rail)*.62);}
/* 技能 1-3 常驻纵向排列；展开 4-6 时改两列网格（六键 + 更多仍塞得进侧栏） */
.tr-skillgrid{display:flex;flex-direction:column;align-items:center;gap:8px;}
#touch-ui.expanded .tr-skillgrid{display:grid;grid-template-columns:repeat(2,auto);
  gap:6px;justify-items:center;}
/* 快捷栏 1-6：横屏左栏两列三行，竖屏顶栏一行六个 */
.tr-quickgrid{display:grid;grid-template-columns:repeat(2,auto);gap:6px;justify-items:center;}
#touch-ui.portrait .tr-quickgrid{display:flex;flex-direction:row;gap:5px;}
#touch-ui.portrait #touch-bar-top .tr-btn.tr-quick{
  width:min(46px,calc((100vw - 24px)/6));height:min(46px,calc((100vw - 24px)/6));
  font-size:15px;border-radius:10px;}
#touch-ui.portrait .tr-btn.tr-fn{
  width:min(36px,calc(var(--rail)*.34));height:min(36px,calc(var(--rail)*.34));
  font-size:12px;border-radius:9px;}
#touch-ui.portrait.expanded #touch-skills-row{flex-wrap:wrap;max-width:62vw;
  justify-content:flex-end;}
/* 竖屏上栏：六个按钮尽量保持 44px 触控尺寸，窄屏按可用宽度均分 */
#touch-ui.portrait #touch-bar-top .tr-btn{
  width:min(44px,calc((100vw - 65px)/6));height:min(44px,calc((100vw - 65px)/6));
  font-size:13px;border-radius:12px;}
#touch-ui.portrait #touch-bar-top .tr-btn::after{border-radius:8px;}
/* 竖屏下栏：展开 4-6 后两行技能 + 攻击要压进下栏（小屏也不裁切） */
#touch-ui.portrait .tr-btn.tr-skill{
  width:min(44px,calc(var(--rail)*.46));height:min(44px,calc(var(--rail)*.46));font-size:13px;}
#touch-ui.portrait .tr-btn.tr-attack{
  width:min(66px,calc(var(--rail)*.62));height:min(66px,calc(var(--rail)*.62));font-size:22px;}
#touch-ui.portrait .tr-btn.tr-more{
  width:min(40px,calc(var(--rail)*.38));height:min(32px,calc(var(--rail)*.30));}
#touch-move-zone{pointer-events:auto;touch-action:none;display:flex;
  align-items:center;justify-content:center;}
.tr-stick{position:relative;width:calc(var(--rail)*.92);height:calc(var(--rail)*.92);
  border-radius:50%;display:flex;align-items:center;justify-content:center;flex:none;
  pointer-events:none;
  background:radial-gradient(circle at 50% 46%,rgba(58,44,24,.55) 0%,rgba(12,9,5,.9) 66%,rgba(5,4,3,.95) 100%);
  border:1px solid #6f5730;box-shadow:inset 0 0 18px rgba(0,0,0,.9),
    inset 0 0 0 3px rgba(0,0,0,.35),0 0 0 1px #000,0 4px 16px rgba(0,0,0,.6);}
.tr-stick::before{content:"";position:absolute;inset:9px;border-radius:50%;
  border:1px dashed rgba(154,122,63,.24);}
.tr-knob{width:calc(var(--rail)*.40);height:calc(var(--rail)*.40);border-radius:50%;
  background:radial-gradient(circle at 36% 30%,#8d7440 0%,#4a3a1c 45%,#171108 100%);
  border:1px solid #b6955a;box-shadow:inset 0 1px 1px rgba(255,236,180,.25),
    inset 0 -3px 7px rgba(0,0,0,.6),0 0 0 1px #000,0 2px 8px rgba(0,0,0,.6);}
#touch-ui .tr-stick.active{box-shadow:inset 0 0 24px rgba(154,122,63,.32),
  inset 0 0 0 3px rgba(0,0,0,.35),0 0 0 1px #000,0 0 18px rgba(154,122,63,.18);}
`;

/**
 * @param {HTMLElement} stage 游戏舞台（只用于读取矩形；控件挂 body）
 * @param {Object} handlers onAttack/onSkill(n)/onQuickSlot(slot)/onPick/onBag/onMap/onMenu/onLongPress(p)
 */
export class TouchControls {
    constructor(stage, handlers = {}) {
        this.enabled = isTouchDevice();
        this.handlers = handlers;
        this.active = false;
        this.dx = 0; this.dy = 0;
        this.pointerId = null;
        this.root = null;
        this.stage = stage;
        if (!this.enabled) return;   // 桌面端：不建 DOM、不装监听
        this._lp = null;             // { timer, x0, y0, pointerId }
        this._stickR = STICK_R;
        document.body.classList.add('touch');
        this._injectStyle();
        this._build();
        this._bindLongPress(stage);
        onStageFit(() => { if (this.root) this.layout(); });
        this.layout();
        this.refreshSkills();
    }

    _injectStyle() {
        if (document.getElementById('touch-ui-style')) return;
        const s = document.createElement('style');
        s.id = 'touch-ui-style';
        s.textContent = STYLE;
        document.head.appendChild(s);
    }

    _btn(id, label, cls) {
        const b = document.createElement('button');
        b.type = 'button';
        b.id = id;
        b.className = 'tr-btn ' + cls;
        b.textContent = label;
        return b;
    }

    _build() {
        const root = document.createElement('div');
        root.id = 'touch-ui';
        this.root = root;

        this.railL = document.createElement('div');
        this.railL.id = 'touch-rail-left';
        this.railL.className = 'tr-container';
        this.railR = document.createElement('div');
        this.railR.id = 'touch-rail-right';
        this.railR.className = 'tr-container';
        this.barT = document.createElement('div');
        this.barT.id = 'touch-bar-top';
        this.barT.className = 'tr-container';
        this.barB = document.createElement('div');
        this.barB.id = 'touch-bar-bottom';
        this.barB.className = 'tr-container';
        root.append(this.railL, this.railR, this.barT, this.barB);

        this.pick = this._btn('tc-pick', '拾', 'tr-pick');
        // 快捷栏 1-6 取代原单「药」按钮：分别触发数字键 1-6（useQuickSlot 0-5）。
        this.quick = [];
        for (let i = 1; i <= 6; i++) {
            this.quick.push(this._btn('tc-q' + i, String(i), 'tr-quick'));
        }
        this.attack = this._btn('tc-attack', '攻', 'tr-attack');
        this.s1 = this._btn('tc-s1', '技1', 'tr-skill');
        this.s2 = this._btn('tc-s2', '技2', 'tr-skill');
        this.s3 = this._btn('tc-s3', '技3', 'tr-skill');
        this.s4 = this._btn('tc-s4', '技4', 'tr-skill');
        this.s5 = this._btn('tc-s5', '技5', 'tr-skill');
        this.s6 = this._btn('tc-s6', '技6', 'tr-skill');
        this.more = this._btn('tc-more', '更多', 'tr-more');
        this.bag = this._btn('tc-bag', '包', 'tr-fn');
        this.map = this._btn('tc-map', '图', 'tr-fn');
        this.menu = this._btn('tc-menu', '单', 'tr-fn');
        this.chat = this._btn('tc-chat', '说', 'tr-fn');

        this.gLeftTop = document.createElement('div');
        this.gLeftTop.className = 'tr-group';
        this.gLeftTop.append(this.pick);
        this.gQuick = document.createElement('div');
        this.gQuick.className = 'tr-quickgrid';
        this.gQuick.append(...this.quick);
        this.gFuncs = document.createElement('div');
        this.gFuncs.className = 'tr-grid';
        this.gFuncs.append(this.bag, this.map, this.menu, this.chat);
        this.gSkillGrid = document.createElement('div');
        this.gSkillGrid.className = 'tr-group tr-skillgrid';
        this.gSkillGrid.append(this.s1, this.s2, this.s3, this.s4, this.s5, this.s6);
        this.gSkills = document.createElement('div');
        this.gSkills.className = 'tr-group';
        this.gSkills.append(this.gSkillGrid, this.more);
        this.skillsRow = document.createElement('div');
        this.skillsRow.className = 'row';
        this.skillsRow.id = 'touch-skills-row';
        this.attackRow = document.createElement('div');
        this.attackRow.className = 'row';
        this.cluster = document.createElement('div');
        this.cluster.className = 'tr-cluster';
        this.cluster.append(this.skillsRow, this.attackRow);

        this.moveZone = document.createElement('div');
        this.moveZone.id = 'touch-move-zone';
        const stick = document.createElement('div');
        stick.id = 'touch-stick';
        stick.className = 'tr-stick';
        this.stick = stick;
        this.knob = document.createElement('div');
        this.knob.className = 'tr-knob';
        stick.appendChild(this.knob);
        this.moveZone.appendChild(stick);

        document.body.appendChild(root);
        this._bindEvents();

        // 技能 1/2/3 常驻；「更多」展开 4/5/6（「说」仍随更多收起）。
        this.expanded = false;
        this.more.addEventListener('click', () => this._setExpanded(!this.expanded));
        this._setExpanded(false);
    }

    _setExpanded(expanded) {
        this.expanded = !!expanded;
        for (const el of [this.s4, this.s5, this.s6, this.chat]) {
            el.style.display = this.expanded ? '' : 'none';
        }
        this.more.textContent = this.expanded ? '收起' : '更多';
        this.root.classList.toggle('expanded', this.expanded);
    }

    /** 按 self.skills 的键位绑定刷新技能按钮文字（PlayScene 在 stats.skills 更新后调用）。 */
    refreshSkills() {
        if (!this.root) return;
        for (let i = 1; i <= 6; i++) {
            const b = this['s' + i];
            const sk = this.handlers.skillAt ? this.handlers.skillAt(i) : null;
            const label = sk ? shortSkillName(sk.magicId, sk.name) : '';
            b.textContent = label || ('技' + i);
            b.title = sk && sk.name ? `${sk.name}（F${i}）` : `F${i} 未绑定技能`;
        }
    }

    _bindEvents() {
        const bind = (el, fn) => {
            el.addEventListener('pointerdown', (e) => e.stopPropagation());
            el.addEventListener('click', (e) => {
                e.preventDefault(); e.stopPropagation();
                if (typeof fn === 'function') fn();
            });
        };
        bind(this.attack, () => this.handlers.onAttack && this.handlers.onAttack());
        bind(this.pick, () => this.handlers.onPick && this.handlers.onPick());
        for (let i = 0; i < 6; i++) {
            const slot = i;
            bind(this.quick[i], () => this.handlers.onQuickSlot && this.handlers.onQuickSlot(slot));
        }
        bind(this.bag, () => this.handlers.onBag && this.handlers.onBag());
        bind(this.map, () => this.handlers.onMap && this.handlers.onMap());
        bind(this.menu, () => this.handlers.onMenu && this.handlers.onMenu());
        bind(this.chat, () => this.handlers.onChat && this.handlers.onChat());
        for (let i = 1; i <= 6; i++) {
            bind(this['s' + i], () => this.handlers.onSkill && this.handlers.onSkill(i));
        }

        const zone = this.moveZone;
        zone.addEventListener('pointerdown', (e) => {
            if (this.pointerId !== null) return;   // 只跟踪第一根手指
            this.pointerId = e.pointerId;
            try { zone.setPointerCapture(e.pointerId); } catch (_) { /* ignore */ }
            const r = this.stick.getBoundingClientRect();
            this._stickR = Math.max(24, r.width / 2);
            // 浮动原点：以手指落点为方向基准，按下瞬间方向为 0。
            // 旧实现用底座几何中心算落点偏移，手指按偏了就会先向反方向动一下
            // （例如想往上推、手指落在中心下方，第一帧被判为「下」）。
            this.baseX = e.clientX;
            this.baseY = e.clientY;
            this.dx = 0; this.dy = 0;
            this.knob.style.transform = 'translate(0,0)';
            this.active = true;
            this.stick.classList.add('active');
            e.preventDefault();
        });
        zone.addEventListener('pointermove', (e) => {
            if (e.pointerId !== this.pointerId) return;
            this._updateAxis(e.clientX, e.clientY);
            e.preventDefault();
        });
        const end = (e) => {
            if (e.pointerId !== this.pointerId) return;
            this.pointerId = null;
            this.reset();
            e.preventDefault();
        };
        zone.addEventListener('pointerup', end);
        zone.addEventListener('pointercancel', end);
    }

    /** 按当前舞台矩形与方向重排控件；横屏左右栏，竖屏上下栏。 */
    layout() {
        if (!this.root) return;
        const r = this.stage.getBoundingClientRect();
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const portrait = vh >= vw * 1.15;
        // 极矮横屏（如 568×320、667×375）：右栏放不下三组，把功能键移到左栏。
        const compact = !portrait && vh < 385;
        const root = this.root;
        root.classList.toggle('portrait', portrait);
        root.classList.toggle('compact', compact);

        const railW = portrait
            ? Math.round(clamp(vw * 0.28, 88, 140))
            : Math.round(clamp(vh * 0.18, RAIL_MIN, RAIL_MAX));
        root.style.setProperty('--rail', railW + 'px');

        for (const c of [this.railL, this.railR, this.barT, this.barB]) {
            c.style.display = 'none';
            c.replaceChildren();
        }

        if (!portrait) {
            // 从竖屏切回：按钮原先直接挂在上栏/技能行里，先收回各自分组
            this.gLeftTop.append(this.pick);
            this.gQuick.append(...this.quick);
            this.gFuncs.append(this.bag, this.map, this.menu, this.chat);
            this.gSkillGrid.append(this.s1, this.s2, this.s3, this.s4, this.s5, this.s6);
            const leftX = Math.max(0, r.left - railW);
            const leftW = Math.max(0, r.left - leftX);
            const rightX = r.right;
            const rightW = Math.max(0, Math.min(railW, vw - rightX));
            this.railL.style.cssText =
                `display:flex;left:${leftX}px;top:0;width:${leftW}px;height:${vh}px;`;
            this.railR.style.cssText =
                `display:flex;left:${rightX}px;top:0;width:${rightW}px;height:${vh}px;`
                + `justify-content:${compact ? 'flex-end' : 'space-between'};`;
            this.moveZone.style.cssText =
                `position:relative;width:100%;height:calc(var(--rail)*1.15);flex:none;`;

            if (compact) {
                this.gLeftTop.classList.add('row');
                this.railL.append(this.gLeftTop, this.gQuick, this.gFuncs, this.moveZone);
                this.railR.append(this.gSkills, this.attack);
            } else {
                this.gLeftTop.classList.remove('row');
                this.railL.append(this.gLeftTop, this.gQuick, this.moveZone);
                this.railR.append(this.gFuncs, this.gSkills, this.attack);
            }
            this.gSkills.append(this.gSkillGrid, this.more);
        } else {
            const sa = safeArea();
            const st = Math.round(sa.t);
            const sb = Math.round(sa.b);
            const tb = Math.round(clamp(vh * 0.08, 48, 72));
            // 下栏最小 160 基础上 ×1.18 容纳功能键行，与 touchInsets 一致。
            const bb = Math.round(clamp(vh * 0.2, 160, 190) * 1.18);
            // 顶栏单行：快捷栏 1-6（用户要求固定放在左侧/顶部一排）。
            this.barT.style.cssText =
                `display:flex;flex-direction:row;align-items:center;justify-content:center;`
                + `gap:6px;left:0;top:0;width:${vw}px;height:${tb + st}px;padding:${st}px 8px 0;`;
            this.barB.style.cssText =
                `display:flex;flex-direction:column;align-items:center;justify-content:flex-start;`
                + `gap:4px;left:0;bottom:0;width:${vw}px;height:${bb + sb}px;padding:6px 12px ${sb}px;`;
            this.moveZone.style.cssText =
                `position:relative;width:calc(var(--rail)*1.08);height:calc(var(--rail)*1.05);flex:none;`;

            this.gFuncsRow = this.gFuncsRow || document.createElement('div');
            this.gFuncsRow.className = 'tr-group row';
            this.gFuncsRow.style.gap = '6px';
            this.gFuncsRow.append(this.pick, this.bag, this.map, this.menu, this.chat);
            this.skillsRow.append(this.s1, this.s2, this.s3, this.s4, this.s5, this.s6, this.more);
            this.attackRow.append(this.attack);
            this.cluster.append(this.skillsRow, this.attackRow);
            this.barT.append(this.gQuick);
            this.barB.append(this.gFuncsRow, this.moveZone, this.cluster);
            this.skillsRow.append(this.s1, this.s2, this.s3, this.s4, this.s5, this.s6, this.more);
            this.attackRow.append(this.attack);
            this.barB.append(this.moveZone, this.cluster);
        }

        const sr = this.stick.getBoundingClientRect();
        if (sr.width > 0) this._stickR = sr.width / 2;
    }

    _bindLongPress(stage) {
        // 只监听 canvas 本体：控制栏在舞台外，天然不会漏进来。
        const canvas = document.getElementById('screen') || stage.querySelector('canvas');
        if (!canvas) return;
        this._lpCanvas = canvas;
        const cancel = () => {
            if (this._lp) { clearTimeout(this._lp.timer); this._lp = null; }
        };
        this._lpOff = [];
        const on = (ev, fn) => {
            canvas.addEventListener(ev, fn);
            this._lpOff.push([ev, fn]);
        };
        on('pointerdown', (e) => {
            if (!this.handlers.onLongPress) return;
            // 只认手指/触控笔：?touch=1 调试或触屏笔记本上，鼠标按住不动不算长按
            if (e.pointerType === 'mouse') return;
            cancel();
            const p = toLocal(e.clientX, e.clientY, canvas);
            this._lp = {
                pointerId: e.pointerId, x: p.x, y: p.y,
                timer: setTimeout(() => {
                    if (!this._lp) return;
                    const { x, y } = this._lp;
                    this._lp = null;
                    // 长按成立：吞掉松手时浏览器合成的 mousedown（否则同时触发移动/攻击）
                    this._swallowSynth = true;
                    setTimeout(() => { this._swallowSynth = false; }, 600);
                    this.handlers.onLongPress({ x, y });
                }, LONGPRESS_MS),
            };
        });
        on('pointermove', (e) => {
            if (!this._lp || e.pointerId !== this._lp.pointerId) return;
            const p = toLocal(e.clientX, e.clientY, canvas);
            if (Math.hypot(p.x - this._lp.x, p.y - this._lp.y) > LONGPRESS_SLOP) cancel();
        });
        on('pointerup', cancel);
        on('pointercancel', cancel);
        // 安卓长按默认会呼出系统选择/复制浮层，掐掉。监听全部记入 _lpOff，
        // destroy() 时摘除（系统菜单「触屏控制」开关会反复重建）。
        on('contextmenu', (e) => e.preventDefault());
    }

    /** 长按刚成立时吞掉一次浏览器合成的 mousedown（PlayScene 查询）。 */
    consumeSwallow() {
        if (this._swallowSynth) { this._swallowSynth = false; return true; }
        return false;
    }

    _updateAxis(cx, cy) {
        let vx = cx - this.baseX, vy = cy - this.baseY;
        const len = Math.hypot(vx, vy);
        const r = this._stickR || STICK_R;
        if (len > r) { vx = vx / len * r; vy = vy / len * r; }
        this.dx = vx / r;
        this.dy = vy / r;
        this.knob.style.transform = `translate(${vx}px,${vy}px)`;
    }

    /** 摇杆模拟量：{dx, dy, mag}，mag ∈ [0,1]。 */
    getAxis() {
        return { dx: this.dx, dy: this.dy, mag: Math.hypot(this.dx, this.dy) };
    }

    /** 映射为服务端 8 方向（0上 1右上 2右 3右下 4下 5左下 6左 7左上）；未过死区返回 -1。 */
    direction() {
        const a = this.getAxis();
        if (a.mag < AXIS_DEAD) return -1;
        const idx = ((Math.round(Math.atan2(a.dy, a.dx) / (Math.PI / 4)) % 8) + 8) % 8;
        return [2, 3, 4, 5, 6, 7, 0, 1][idx];
    }

    /** 推力足够大时跑（等同原版右键），否则走。 */
    running() { return this.getAxis().mag >= RUN_THRESHOLD; }

    reset() {
        this.active = false; this.dx = 0; this.dy = 0; this.pointerId = null;
        this.knob && (this.knob.style.transform = 'translate(0,0)');
        this.stick && this.stick.classList.remove('active');
    }

    destroy() {
        if (this._lp) { clearTimeout(this._lp.timer); this._lp = null; }
        this.reset();
        if (this._lpOff && this._lpCanvas) {
            for (const [ev, fn] of this._lpOff) this._lpCanvas.removeEventListener(ev, fn);
        }
        this._lpOff = [];
        this._lpCanvas = null;
        if (this.root) this.root.remove();
        this.root = null;
        document.body.classList.remove('touch');
    }
}

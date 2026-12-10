// 状态栏：显示当前生效的增益/减益（中毒、幽灵盾、魔法盾、状态药水…），
// 每项带剩余时长倒计时（mm:ss）。本服功能（2026-12-10 用户拍板）：
// - 数据源 = 服务端 stats 消息的 `buffs` 字段（world._collect_buffs，只带
//   键 + 剩余毫秒，文案表观全在这里——窄带服务器不重复传中文）；
// - 系统菜单可开关（localStorage jootm2.statusBars，默认开）。
//
// 视觉锚点：底栏左上角、血球上方（800×600 逻辑坐标，随舞台整体缩放）。

const BUFF_DEFS = {
    poison:      { label: '中毒',   bad: true },   // 红毒：每 2.5s 掉血
    poisonArmor: { label: '绿毒',   bad: true },   // 减防 +20% 受伤
    stone:       { label: '麻痹',   bad: true },   // 禁施法
    shield:      { label: '魔法盾', bad: false },
    hidden:      { label: '隐身',   bad: false },
    acBuff:      { label: '神圣战甲', bad: false },
    macBuff:     { label: '幽灵盾', bad: false },
    status1:     { label: '攻击',   bad: false },   // 状态药水 6 槽（原版
    status2:     { label: '魔法',   bad: false },   // m_wStatusArrValue：
    status3:     { label: '道术',   bad: false },   // DC/MC/SC/攻速/
    status4:     { label: '攻速',   bad: false },   // MaxHP/MaxMP）
    status5:     { label: '生命',   bad: false },
    status6:     { label: '魔力',   bad: false },
};

function fmtRemain(ms) {
    const s = Math.max(0, Math.ceil(ms / 1000));
    const m = Math.floor(s / 60);
    return m > 0 ? `${m}:${String(s % 60).padStart(2, '0')}` : `${s}s`;
}

export class StatusBars {
    /**
     * @param {HTMLElement} hudEl 游戏 HUD 根（800×600 逻辑坐标，pointer-events:none）
     */
    constructor(hudEl) {
        this.root = document.createElement('div');
        // 自底向上堆叠（越接近血球的越先获得），flex-end 保证新增项朝上长
        this.root.style.cssText = 'position:absolute;left:6px;bottom:255px;display:flex;'
            + 'flex-direction:column-reverse;gap:2px;pointer-events:none;'
            + 'font-family:SimSun,serif;z-index:5;';
        hudEl.appendChild(this.root);
        this.chips = new Map();      // k -> {el, text, until, def}
        this.visible = true;
        // 1s 心跳只重画倒计时文本；buffs 集合变化走 update()
        this._timer = setInterval(() => this._tick(), 1000);
    }

    /** @param {Array<{k:string,remain:number}>|undefined} buffs stats.buffs */
    update(buffs) {
        if (!Array.isArray(buffs)) return;   // 字段缺席 = 本次 stats 不带，维持原状
        const now = Date.now();
        const seen = new Set();
        for (const b of buffs) {
            const def = BUFF_DEFS[b.k];
            if (!def) continue;               // 未知键：忽略（前端先上线也兼容）
            seen.add(b.k);
            const until = now + Math.max(0, b.remain | 0);
            let c = this.chips.get(b.k);
            if (!c) {
                c = this._mkChip(b.k, def);
                this.chips.set(b.k, c);
            }
            c.until = until;
            c.text.textContent = `${def.label} ${fmtRemain(until - now)}`;
        }
        for (const [k, c] of [...this.chips]) {
            if (!seen.has(k)) { c.el.remove(); this.chips.delete(k); }
        }
    }

    _mkChip(key, def) {
        const el = document.createElement('div');
        // 原版质感：暗底 + 描边；增益青金、减益紫红（与聊天系统色同一系）
        const fg = def.bad ? '#d98ae0' : '#9fd0e8';
        const bd = def.bad ? '#6b3a70' : '#3a5f70';
        el.style.cssText = 'height:16px;line-height:16px;padding:0 4px;font-size:11px;'
            + `color:${fg};background:rgba(10,12,16,0.82);border:1px solid ${bd};`
            + 'white-space:nowrap;text-shadow:0 1px 1px #000;';
        const text = document.createElement('span');
        el.appendChild(text);
        this.root.appendChild(el);
        return { el, text, until: 0, def };
    }

    _tick() {
        const now = Date.now();
        for (const [k, c] of [...this.chips]) {
            if (c.until <= now) { c.el.remove(); this.chips.delete(k); continue; }
            c.text.textContent = `${c.def.label} ${fmtRemain(c.until - now)}`;
        }
    }

    setVisible(v) {
        this.visible = v;
        this.root.style.display = v ? 'flex' : 'none';
    }

    destroy() {
        clearInterval(this._timer);
        this.root.remove();
        this.chips.clear();
    }
}

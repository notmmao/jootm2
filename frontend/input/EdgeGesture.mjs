/**
 * 黑边手势（移动端横屏 APK WebView / 浏览器）：舞台左右黑带上下滑调游戏内参数。
 *
 * - 左侧黑带上下滑：调当前地图正在生效的黑暗档 alpha（上滑变亮，即 alpha 减小），
 *   走 fogConfig 既有「缓存热改 + localStorage 落盘」路径（jootm2.fog）。
 *   该图无黑暗档（darkLevel=0，白天全亮）时手势不调值，只提示「当前无黑暗层」。
 * - 右侧黑带上下滑：调音效音量 + BGM 音量（上滑变大），同一 delta 同向同步、
 *   各自落盘（mir2.sound.volume / mir2.sound.bgmeVolume 同构的既有 LS key）。
 *
 * 几何：viewport.mjs fitStage 把 #stage 定为 fixed + scale(k)，黑带 = 窗口内
 * stage 矩形左侧/右侧区域；仅当对应侧黑带宽度 ≥24px（横屏才有左右黑带）才启用。
 * 竖屏黑边在上下，本模块不映射（无左右黑带，手势自然不触发）。
 *
 * 触摸管线：game 内触摸由 TouchControls（挂 stage/canvas）与 PlayScene 处理，
 * 黑带触摸落点在 stage 矩形外、不会命中那些元素；这里用 document 级 capture
 * 监听、且只在 start 点落在黑带内才接管（move 阶段 preventDefault 防页面滚动），
 * 舞台内触摸完全不经过本模块，互不打架。
 */
import { getFogLevel, setFogLevel } from '../core/fogConfig.mjs';
import { sound } from '../audio/SoundManager.mjs';

const MIN_BAR_PX = 24;      // 黑带窄于此不启用手势（防误触/窄边）
const ALPHA_RANGE = 0.95;   // fogConfig RANGE.alpha 全量程（0 → 0.95）
const SWIPE_FACTOR = 1.4;   // 满量程对应 1.4 × 舞台高度 的滑动距离（防过灵）
const FADE_MS = 800;        // 松手后 HUD 停留时长

function clamp01(v) { return Math.min(1, Math.max(0, v)); }

export class EdgeGesture {
    constructor() {
        this._id = null;            // 跟踪的 touch identifier（null = 空闲）
        this._side = null;          // 'fog' | 'fog-idle' | 'volume'
        this._startY = 0;
        this._startValue = 0;       // fog: alpha0 / volume: volume0
        this._startBgm = 0;         // volume 手势的 bgmVolume0
        this._level = 0;            // fog 手势作用的黑暗档
        this._hud = null;
        this._fill = null;
        this._label = null;
        this._hideTimer = 0;
        this._onStart = this._onStart.bind(this);
        this._onMove = this._onMove.bind(this);
        this._onEnd = this._onEnd.bind(this);
        document.addEventListener('touchstart', this._onStart,
            { capture: true, passive: true });
        document.addEventListener('touchmove', this._onMove,
            { capture: true, passive: false });
        document.addEventListener('touchend', this._onEnd, { capture: true });
        document.addEventListener('touchcancel', this._onEnd, { capture: true });
        window.__edgeGesture = this;   // 回归/调试：__edgeGesture.state()
    }

    destroy() {
        document.removeEventListener('touchstart', this._onStart,
            { capture: true });
        document.removeEventListener('touchmove', this._onMove,
            { capture: true });
        document.removeEventListener('touchend', this._onEnd, { capture: true });
        document.removeEventListener('touchcancel', this._onEnd,
            { capture: true });
        if (this._hideTimer) { clearTimeout(this._hideTimer); this._hideTimer = 0; }
        if (this._hud) { this._hud.remove(); this._hud = null; }
        if (window.__edgeGesture === this) window.__edgeGesture = null;
    }

    /** 回归/调试快照 */
    state() {
        return {
            active: this._id !== null,
            side: this._side,
            level: this._level,
            startValue: this._startValue,
            hudVisible: !!(this._hud && this._hud.style.opacity === '1'),
        };
    }

    // ---- 触摸 ----

    _sideAt(x, y, r) {
        if (y < r.top || y > r.bottom) return null;   // 黑带与舞台等高
        if (x <= r.left && (r.left - x) >= MIN_BAR_PX) return 'left';
        if (x >= r.right && (x - r.right) >= MIN_BAR_PX) return 'right';
        return null;
    }

    _onStart(e) {
        if (this._id !== null) return;                // 已在手势中：忽略后续手指
        // 触屏控制栏占用黑带：按在按钮/摇杆上不触发亮度/音量手势
        if (e.target && e.target.closest && e.target.closest('#touch-ui')) return;
        const stage = document.getElementById('stage');
        if (!stage) return;
        const r = stage.getBoundingClientRect();
        for (const t of e.changedTouches) {
            const side = this._sideAt(t.clientX, t.clientY, r);
            if (!side) continue;
            if (side === 'left') {
                // 光照：读当前地图生效的黑暗档（与 FogTunePanel 同一来源）
                const scene = window.__sceneManager && window.__sceneManager.current;
                const ma = scene && scene.mapActor;
                const lv = ma ? (ma.darkLevel | 0) : 0;
                this._level = lv;
                if (!lv) {
                    this._side = 'fog-idle';           // 白天全亮：只提示不调值
                } else {
                    this._side = 'fog';
                    this._startValue = getFogLevel(lv).alpha;
                }
            } else {
                this._side = 'volume';
                this._startValue = sound.volume;
                this._startBgm = sound.bgmVolume;
            }
            this._id = t.identifier;
            this._startY = t.clientY;
            break;
        }
    }

    _trackTouch(changed) {
        for (const t of changed) {
            if (t.identifier === this._id) return t;
        }
        return null;
    }

    _onMove(e) {
        if (this._id === null) return;
        const t = this._trackTouch(e.changedTouches);
        if (!t) return;
        e.preventDefault();                           // 手势期间阻止页面滚动
        const stage = document.getElementById('stage');
        const r = stage ? stage.getBoundingClientRect() : null;
        if (!r || r.height <= 0) return;
        // 上滑（dy>0）→ 变亮 / 变大；增量式：相对 start 时的值
        const dy = this._startY - t.clientY;
        const frac = dy / (r.height * SWIPE_FACTOR);  // -1..1 附近
        if (this._side === 'fog') {
            const v = Math.min(ALPHA_RANGE, Math.max(0,
                this._startValue - frac * ALPHA_RANGE));
            setFogLevel(this._level, 'alpha', v);
            this._showHud('left', `亮度 α${v.toFixed(2)}`, v / ALPHA_RANGE);
        } else if (this._side === 'volume') {
            // 音效与 BGM 同一 delta 同向同步（比例在触顶/触底前保持）
            const v = clamp01(this._startValue + frac);
            const b = clamp01(this._startBgm + frac);
            sound.setVolume(v);
            sound.setBgmVolume(b);
            this._showHud('right', `音量 ${Math.round(v * 100)}%`, v);
        } else { // fog-idle：无黑暗层，仅提示
            this._showHud('left', '当前无黑暗层', 0, true);
        }
    }

    _onEnd(e) {
        if (this._id === null) return;
        if (!this._trackTouch(e.changedTouches)) return;
        this._id = null;
        this._side = null;
        this._scheduleHide();
    }

    // ---- HUD 指示（竖向胶囊：刻度轨 + 填充 + 竖排文字）----

    _ensureHud() {
        if (this._hud) return;
        const hud = document.createElement('div');
        hud.style.cssText = 'position:fixed;display:flex;align-items:center;gap:6px;'
            + 'width:46px;height:42vh;pointer-events:none;z-index:60;opacity:0;'
            + 'transition:opacity .35s;';
        const track = document.createElement('div');
        track.style.cssText = 'position:relative;width:10px;height:100%;flex:none;'
            + 'background:rgba(10,8,4,.6);border:1px solid #c9a24a;border-radius:6px;'
            + 'background-image:repeating-linear-gradient(to top,'
            + 'rgba(255,233,168,.35) 0 1px, transparent 1px 25%);';
        const fill = document.createElement('div');
        fill.style.cssText = 'position:absolute;left:1px;right:1px;bottom:1px;'
            + 'height:0%;border-radius:5px;'
            + 'background:linear-gradient(to top,#c9a24a,#ffe9a8);';
        track.appendChild(fill);
        const label = document.createElement('div');
        label.style.cssText = 'writing-mode:vertical-rl;color:#ffe9a8;font-size:12px;'
            + 'font-weight:bold;text-shadow:0 1px 2px #000;white-space:nowrap;';
        hud.appendChild(track);
        hud.appendChild(label);
        document.body.appendChild(hud);
        this._hud = hud;
        this._fill = fill;
        this._label = label;
    }

    _showHud(side, text, fillFrac, hintOnly) {
        this._ensureHud();
        const r = document.getElementById('stage').getBoundingClientRect();
        const hud = this._hud;
        const left = side === 'left'
            ? r.left / 2 - hud.offsetWidth / 2
            : r.right + (window.innerWidth - r.right) / 2 - hud.offsetWidth / 2;
        hud.style.left = Math.max(2, left) + 'px';
        hud.style.top = (window.innerHeight - hud.offsetHeight) / 2 + 'px';
        this._fill.style.height = hintOnly ? '0%'
            : `${Math.round(clamp01(fillFrac) * 100)}%`;
        if (this._label.textContent !== text) this._label.textContent = text;
        if (this._hideTimer) { clearTimeout(this._hideTimer); this._hideTimer = 0; }
        hud.style.transition = 'none';
        hud.style.opacity = '1';
        hud.style.display = 'flex';
    }

    _scheduleHide() {
        if (!this._hud) return;
        if (this._hideTimer) clearTimeout(this._hideTimer);
        this._hideTimer = setTimeout(() => {
            this._hideTimer = 0;
            if (!this._hud) return;
            this._hud.style.transition = 'opacity .35s';
            this._hud.style.opacity = '0';
        }, FADE_MS);
    }
}

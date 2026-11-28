// WebSocket 连接封装（对接后端 /ws 的 JSON 协议，见 HANDOFF §7）
// 收发均为 {type, ...} JSON；按 type 分发回调，支持 '*' 通配。

import { resolveWsUrl } from './wsUrl.mjs';

export class Connection {
    constructor(url = resolveWsUrl()) {
        this.url = url;
        this.ws = null;
        this.connected = false;
        this._handlers = new Map();   // type -> [handler]
        this.onOpen = null;
        this.onClose = null;
        // item 11（2026-11-28 微信平板「一托管就没生效」）：服务端
        // WS_IDLE_TIMEOUT=45s 内收不到任何客户端帧即踢线（net.py:43），
        // 而前端游戏逻辑只在移动/攻击等动作时才发帧——站桩托管/挂后台
        // （微信内页 rAF 被节流甚至冻结，不再产生任何 send）45 秒即被判
        // 掉线：服务端 on_disconnect 销毁会话 + 丢弃托管，前端回登录界面。
        // 玩家感知就是「开托管后画面卡住/没生效」。加应用级心跳：15s 一条
        // ping（pong 服务端已有，_ping→{"type":"pong"}，service.py:278），
        // visibilitychange 回前台立即补一条（后台期间 setInterval 被节流）。
        this._kaTimer = 0;
        this._kaVis = () => {
            if (!document.hidden) this._kaTick();
        };
    }

    _kaTick() {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            // 半开连接检测：连续 ~50s 没收到任何 pong（含服务端已销毁会话
            // 但 TCP 未断的假连接）→ 主动 close，触发 onClose 回登录流程，
            // 别让托管按钮的 send 静默丢进黑洞（item 11 的「没生效」错觉）。
            if (this._lastPongAt && Date.now() - this._lastPongAt > 50000) {
                this._lastPongAt = 0;
                try { this.ws.close(); } catch { /* ignore */ }
                return;
            }
            try { this.ws.send('{"type":"ping"}'); } catch { /* 发送竞态失败忽略 */ }
        }
    }

    _startKeepAlive() {
        this._stopKeepAlive();
        this._kaTimer = setInterval(() => this._kaTick(), 15000);
        document.addEventListener('visibilitychange', this._kaVis);
    }

    _stopKeepAlive() {
        if (this._kaTimer) { clearInterval(this._kaTimer); this._kaTimer = 0; }
        document.removeEventListener('visibilitychange', this._kaVis);
    }

    connect() {
        return new Promise((resolve, reject) => {
            const ws = new WebSocket(this.url);
            this.ws = ws;
            ws.onopen = () => {
                this.connected = true;
                this._lastPongAt = Date.now();
                this._startKeepAlive();
                if (this.onOpen) this.onOpen();
                resolve();
            };
            ws.onerror = (e) => reject(e);
            ws.onclose = () => {
                this.connected = false;
                this._stopKeepAlive();
                if (this.onClose) this.onClose();
            };
            ws.onmessage = (e) => this._dispatch(e.data);
        });
    }

    /** 发送 {type, ...payload} */
    send(type, payload = {}) {
        if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
        this.ws.send(JSON.stringify({ type, ...payload }));
        return true;
    }

    /** 注册某类消息的处理器 */
    on(type, handler) {
        if (!this._handlers.has(type)) this._handlers.set(type, []);
        this._handlers.get(type).push(handler);
    }

    close() {
        this._intentional = true;   // 主动断开（登录窗关闭/退出）：不触发自动重连
        this._stopKeepAlive();
        if (this.ws) this.ws.close();
    }

    _dispatch(raw) {
        let msg;
        try {
            msg = JSON.parse(raw);
        } catch {
            return;
        }
        if (msg.type === 'pong') this._lastPongAt = Date.now();
        const hs = this._handlers.get(msg.type);
        if (hs) for (const h of hs) h(msg);
        const wild = this._handlers.get('*');
        if (wild) for (const h of wild) h(msg);
    }
}

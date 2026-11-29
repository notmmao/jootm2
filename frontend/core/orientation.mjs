// 移动端横屏辅助（用户 2026-11-29 改为纯手动）：
// 不再监听全局 pointerdown 自动请求全屏+锁横屏——实测自动翻转时机不可控
// （有时横屏后又被系统旋回竖屏，尤其非最大化窗口），体验比不翻转更差。
// 现在只挂到 #rotate-tip 横幅上：玩家**点一下提示**才尝试
// 全屏 + screen.orientation.lock('landscape')。
//
// 兼容性现实（不变）：
// - Android Chrome / Edge / WebView（含微信 X5）：requestFullscreen 需用户
//   手势触发；orientation.lock 仅在全屏下允许 → 点提示正是手势，两步一起做；
// - iOS Safari / 微信 iOS WKWebView：两者都不支持 → 点击后把提示文案改成
//   「请手动旋转设备」，不再反复尝试；
// - 成功后 orientation.type 变横向，#rotate-tip 由 CSS 媒体查询自动隐藏；
//   失败（拒绝全屏/无 lock）就地改文案引导手动旋转，点击本身仍有反馈。
//
// 注意：这里只负责「点提示才横屏」，缩放/布局仍由 viewport.fitStage 处理，
// 旋转事件天然触发 resize → fitStage 重排，无需额外工作。

const isPortrait = () => window.innerHeight > window.innerWidth;

export function installLandscapeAssist(tipEl) {
    const el = tipEl || document.getElementById('rotate-tip');
    if (!el) return;
    el.style.cursor = 'pointer';
    const so = screen && screen.orientation;
    const canLock = !!(so && typeof so.lock === 'function');
    if (!canLock) {
        // iOS 等设备根本锁不了方向：直接给出手动指引，点击不再尝试。
        el.textContent = '↻ 横屏体验更佳 · 请手动旋转设备';
        return;
    }
    el.textContent = '↻ 横屏体验更佳 · 点此切换横屏';

    let busy = false;
    el.addEventListener('click', async (e) => {
        e.preventDefault();
        e.stopPropagation();   // 别把点击透传给 canvas（会触发移动/攻击）
        if (busy || !isPortrait()) return;
        busy = true;
        try {
            const root = document.documentElement;
            if (!document.fullscreenElement && root.requestFullscreen) {
                // orientation.lock 在 Chrome 上要求先进全屏。
                await root.requestFullscreen({ navigationUI: 'hide' });
            }
            await so.lock('landscape');
            // lock 成功 ≠ 视口真横了（部分 WebView/headless 静默接受不生效）：
            // 等一帧重排后核验，视口仍是竖的 → 退回全屏并给手动指引，不骗玩家。
            await new Promise(r => setTimeout(r, 350));
            if (isPortrait()) {
                try { if (so.unlock) so.unlock(); } catch (_) { /* 忽略 */ }
                try { if (document.fullscreenElement) await document.exitFullscreen(); }
                catch (_) { /* 忽略 */ }
                el.textContent = '↻ 横屏体验更佳 · 请手动旋转设备';
            } else {
                el.textContent = '↻ 已切换横屏';
            }
        } catch (err) {
            // 被拒绝/不支持：退出误入的全屏，给一次性反馈，之后不再自动做任何事。
            console.debug('[orientation] 横屏锁定不可用', err && err.name);
            try { if (document.fullscreenElement) await document.exitFullscreen(); }
            catch (_) { /* 忽略 */ }
            el.textContent = '↻ 横屏体验更佳 · 请手动旋转设备';
        } finally {
            busy = false;
        }
    }, { capture: true });

    // 从横屏回到竖屏（用户解锁/退出全屏）时恢复可点击文案。
    if (so) so.addEventListener('change', () => {
        if (isPortrait()) el.textContent = '↻ 横屏体验更佳 · 点此切换横屏';
    });
}

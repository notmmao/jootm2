// mod 的散图图库：PNG 图集 + JSON 帧表（不用 WIL/WIX）。
// 格式与接口取自 ddtl-legend 的 AtlasLib（MIT License, Copyright (c) 2026 林星 (linxing)）：
//   { image: "xxx.png", frames: { "帧号": [x, y, w, h, px, py], ... } }
// 接口和 WIL 一样：getTexture(index) → { canvas, px, py, width, height }，上层不用改。
// 另提供 loadIndex / prefetch / indexLoaded / imageCount：boot.mjs、mapPreload.mjs、
// 诊断面板会对任意图库调用它们。
//
// 「续接原版库」：带 base（原版 WIL）与 from 时，索引 < from 的帧交给 base，
// >= from 的帧查本图集的第（index - from）帧。

import { createCanvas } from './wil.mjs';

export class AtlasLib {
    constructor(jsonUrl, base = null, from = 0) {
        this.jsonUrl = jsonUrl;
        this.base = base;
        this.from = from;
        this.frames = null;
        this.bitmap = null;
        this.imageUrl = '';
        this.imageCount = 0;
        this.fileSize = 0;
        this.indexLoaded = false;
        this.lastError = '';
        this.textures = new Map();   // index -> { canvas, px, py, width, height }
        this._indexLoading = null;
        this._imageLoading = null;
    }

    loadIndex() {
        if (this.indexLoaded) return Promise.resolve();
        if (this._indexLoading) return this._indexLoading;
        this._indexLoading = (async () => {
            const resp = await fetch(this.jsonUrl);
            if (!resp.ok) throw new Error(`帧表加载失败 ${resp.status}`);
            const data = await resp.json();
            const name = data.image;
            if (typeof name !== 'string' || !name || name.includes('/')) {
                throw new Error('帧表缺少合法的 image 文件名');
            }
            const frames = data.frames || {};
            // PNG 与帧表同目录，并带上帧表 URL 的版本参数（?v=）：PNG 是一年
            // immutable 缓存，mod 换图后靠它换 URL 才不会读到旧图。
            const dir = this.jsonUrl.slice(0, this.jsonUrl.lastIndexOf('/'));
            const queryAt = this.jsonUrl.lastIndexOf('?');
            const query = queryAt > dir.length ? this.jsonUrl.slice(queryAt) : '';
            // 人工修正值（tools/mod_frame_editor.html 生成）：Data/<库名>.fixes.json，
            // {"version":1,lib,count,frames:{"帧号":[dx,dy]}}，把差值加到帧的 px/py。
            // 帧表本身保持打包基线，重打包不丢修正；?v= 指纹覆盖 Data/ 全目录，
            // 改修正值即换 URL，不会读到浏览器缓存里的旧文件。
            try {
                const jsonName = this.jsonUrl.slice(dir.length + 1).split('?')[0];   // npc_xxx.json
                const fr = await fetch(`${dir}/${jsonName.replace(/\.json$/i, '')}.fixes.json${query}`);
                if (fr.ok) {
                    const fx = await fr.json();
                    if (fx && fx.version === 1) {
                        for (const [k, d] of Object.entries(fx.frames || {})) {
                            const f = frames[k];
                            if (f && Array.isArray(d)) { f[4] += d[0] || 0; f[5] += d[1] || 0; }
                        }
                    }
                }
            } catch { /* 无修正值或格式不对：按打包基线显示 */ }
            let max = -1;
            for (const k of Object.keys(frames)) max = Math.max(max, Number(k));
            this.frames = frames;
            this.imageCount = this.from + max + 1;
            this.imageUrl = `${dir}/${name}${query}`;
            this.indexLoaded = true;
        })();
        this._indexLoading.catch(() => { this._indexLoading = null; });
        return this._indexLoading;
    }

    _loadImage() {
        if (this.bitmap) return Promise.resolve();
        if (this._imageLoading) return this._imageLoading;
        this._imageLoading = (async () => {
            await this.loadIndex();
            const resp = await fetch(this.imageUrl);
            if (!resp.ok) throw new Error(`图集加载失败 ${resp.status}`);
            const blob = await resp.blob();
            this.fileSize = blob.size;
            this.bitmap = await createImageBitmap(blob);
        })();
        this._imageLoading.catch(() => { this._imageLoading = null; });
        return this._imageLoading;
    }

    // 懒加载获取纹理（返回 {canvas, px, py, width, height} 或 null，与 WIL.getTexture 一致）
    async getTexture(index) {
        if (this.base && index < this.from) return this.base.getTexture(index);
        if (this.textures.has(index)) return this.textures.get(index);
        try {
            await this._loadImage();
        } catch (e) {
            // 与 WIL 同样返回 null 由调用方兜底（MapActor 5 秒后会重试）；错误留在
            // lastError 供诊断面板查看，不逐帧打日志。
            this.lastError = e && e.message ? e.message : String(e);
            return null;
        }
        const f = this.frames[index - this.from];
        if (!f) return null;
        const [x, y, w, h, px, py] = f;
        if (!(w > 0) || !(h > 0)) return null;
        const canvas = createCanvas(w, h);
        canvas.getContext('2d').drawImage(this.bitmap, x, y, w, h, 0, 0, w, h);
        const tex = { canvas, px, py, width: w, height: h };
        this.textures.set(index, tex);
        return tex;
    }

    /** 批量预取：语义同 WIL.prefetch（已缓存的也回调 onTex），返回新加载的帧数。 */
    async prefetch(indices, onTex = null) {
        if (!indices || !indices.length) return 0;
        const own = [];
        const delegated = [];
        for (const i of indices) {
            if (this.base && i < this.from) delegated.push(i);
            else own.push(i);
        }
        let loaded = this.base ? await this.base.prefetch(delegated, onTex) : 0;
        if (!own.length) return loaded;
        try {
            await this._loadImage();
        } catch {
            return loaded;
        }
        for (const i of own) {
            // 越界帧与 WIL 一致：不回调、不计数
            if (i == null || i < 0 || i >= this.imageCount) continue;
            const cached = this.textures.get(i);
            if (cached) {
                if (onTex) onTex(i, cached);
                continue;
            }
            const tex = await this.getTexture(i);
            if (tex) {
                loaded++;
                if (onTex) onTex(i, tex);
            }
        }
        return loaded;
    }
}

// WIL 图片库懒加载管理器（对应旧 Images.mjs）
// 按 key（tiles/smtiles/objects/mon1/hum/npc...）缓存 WIL 实例。

import { WIL } from '../gfx/wil.mjs';
import { AtlasLib } from '../gfx/atlas.mjs';
import { imageUrls } from '../gfx/resource.mjs';

const cache = new Map();

export function getLib(key) {
    if (cache.has(key)) return cache.get(key);
    const urls = imageUrls(key);
    if (!urls) return null;
    // mod 图集（{a: 帧表}）：续接原版库时先建一个 WIL 垫底；否则直接用原版 WIL
    const lib = urls.atlas
        ? new AtlasLib(urls.atlas, urls.wil ? new WIL(urls.wil, urls.wix) : null, urls.from)
        : new WIL(urls.wil, urls.wix);
    cache.set(key, lib);
    return lib;
}

/** 按需取纹理（返回 {canvas,px,py,width,height} 或 null） */
export async function getTexture(key, index) {
    const lib = getLib(key);
    if (!lib) return null;
    return lib.getTexture(index);
}

/** 诊断：已打开的图库状态（索引是否加载、已解纹理数、文件大小） */
export function libStats() {
    const out = [];
    for (const [key, lib] of cache) {
        out.push({
            key,
            indexLoaded: !!lib.indexLoaded,
            images: lib.textures.size,
            imageCount: lib.imageCount,
            fileSize: lib.fileSize,
        });
    }
    return out;
}

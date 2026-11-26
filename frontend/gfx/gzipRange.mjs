// 应用层 Range 分段解压（X-Jootm2-Gzip 协商）
//
// scheduler（首屏分片）与 opfsStore（后台整文件预取）共用。单独成模块是为了
// 打破 scheduler ↔ opfsStore 的循环 import——预取的「忙时让路」探测函数声明
// 若经循环依赖求值，会在模块 eval 期触发 TDZ ReferenceError（取决于谁先被
// import），工具模块无状态、无循环风险。

export const GZIP_AVAILABLE = typeof DecompressionStream !== 'undefined';

/**
 * 解压一段 gzip 字节。WIL 虽是二进制，但 8bit 调色板 + 大片透明区让
 * 分片能压到 250~320KB/512KB（公网实测 1.7~2.6x），这是慢网下最划算的优化。
 * 环境不支持 DecompressionStream 时原样返回（旧浏览器兼容路径）。
 */
export async function inflateRange(buf) {
    if (!GZIP_AVAILABLE) return buf;
    const stream = new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'));
    return new Response(stream).arrayBuffer();
}

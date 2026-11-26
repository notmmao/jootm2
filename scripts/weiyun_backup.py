#!/usr/bin/env python3
"""jootm2 游戏资源 → 微云备份助手（纯标准库，Python 3.10 可跑）。

鉴权：读环境变量 CODEBUDDY_MCP_CONFIG 中 mcpServers["tencent-weiyun"]
（WorkBuddy 会话注入的本地 connector-proxy 透传端点，token 由宿主管理，
本脚本不落盘、不打印任何凭据）。

分块 SHA1 参数计算：复用 weiyun skill 的 upload_to_weiyun.py（纯 Python
流式 SHA1 状态提取，微云协议必需；约 1~3 MB/s，GB 级文件需十几分钟）。

用法：
  D:/Python310/python.exe scripts/weiyun_backup.py <pdir_key> <文件1> [文件2 ...]

  pdir_key：weiyun MCP weiyun.list 响应顶层 pdir_key（目标目录）。
  幂等：目标目录已有同名同大小文件 → 跳过；内容相同 → 服务端秒传。
  断点：中断后重跑即可（预上传按服务端已传 offset 续推）。
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import struct
import sys
import time
import urllib.request

SKILL_ROOT = os.path.join(os.path.expanduser("~"), ".workbuddy", "plugins",
                          "cache", "workbuddy-connector-plugins-official",
                          "tencent-weiyun")

BLOCK_SIZE = 524288          # 微云分块大小（skill upload_to_weiyun.BLOCK_SIZE 同值）
_LIBCRYPTO = r"C:\Program Files\Git\mingw64\bin\libcrypto-1_1-x64.dll"


class _SHA_CTX(ctypes.Structure):
    """OpenSSL 1.1 SHA1 上下文（明文布局，可从 CPython 直接读寄存器）。"""
    _fields_ = [("h", ctypes.c_uint32 * 5),
                ("Nl", ctypes.c_uint32), ("Nh", ctypes.c_uint32),
                ("data", ctypes.c_uint32 * 16),
                ("num", ctypes.c_uint)]


def _load_crypto():
    if not os.path.exists(_LIBCRYPTO):
        return None
    try:
        lib = ctypes.CDLL(_LIBCRYPTO)
        lib.SHA1_Init.argtypes = [ctypes.c_void_p]
        lib.SHA1_Update.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_size_t]
        lib.SHA1_Final.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        # 自检：SHA1("abc") 必须等于已知值，防结构体布局变化
        ctx = _SHA_CTX()
        lib.SHA1_Init(ctypes.byref(ctx))
        msg = b"abc"
        lib.SHA1_Update(ctypes.byref(ctx), msg, len(msg))
        out = ctypes.create_string_buffer(20)
        lib.SHA1_Final(out, ctypes.byref(ctx))
        if out.raw.hex() != "a9993e364706816aba3e25717850c26c9cd0d89d":
            return None
        return lib
    except Exception:
        return None


def calc_upload_params_ctypes(path: str) -> dict:
    """微云分块参数计算（OpenSSL 加速版，语义与 skill 纯 Python 版一致）。

    get_state 等价 = 5 个寄存器小端打包 hex；末块 = 处理 check_data 后
    finalize 的标准 SHA1。不可用（缺 DLL/自检失败）时由调用方回退纯 Python。
    """
    lib = _load_crypto()
    if lib is None:
        raise RuntimeError("libcrypto 不可用")
    size = os.path.getsize(path)
    last = size % BLOCK_SIZE or BLOCK_SIZE
    check = last % 128 or 128
    before = size - last
    blocks = []
    ctx = _SHA_CTX()
    lib.SHA1_Init(ctypes.byref(ctx))
    md5 = hashlib.md5()
    buf = ctypes.create_string_buffer(BLOCK_SIZE)

    def update(data: bytes):
        ctypes.memmove(buf, data, len(data))
        lib.SHA1_Update(ctypes.byref(ctx), buf, len(data))

    def state() -> str:
        return b"".join(struct.pack("<I", ctx.h[i]) for i in range(5)).hex()

    with open(path, "rb") as f:
        for _off in range(0, before, BLOCK_SIZE):
            chunk = f.read(BLOCK_SIZE)
            update(chunk)
            md5.update(chunk)
            blocks.append(state())
        between = f.read(last - check)
        update(between)
        md5.update(between)
        check_sha = state()
        tail = f.read(check)
        update(tail)
        md5.update(tail)
        out = ctypes.create_string_buffer(20)
        lib.SHA1_Final(out, ctypes.byref(ctx))
        file_sha = out.raw.hex()
        blocks.append(file_sha)   # 微云协议：最后一个分块状态 = 整文件 SHA1
    return {"filename": os.path.basename(path), "file_size": size,
            "file_sha": file_sha, "file_md5": md5.hexdigest(),
            "block_sha_list": blocks, "check_sha": check_sha,
            "check_data": base64.b64encode(tail).decode()}


def calc_upload_params(path: str) -> dict:
    """优先 OpenSSL 加速（~30 MB/s），回退 skill 纯 Python（~0.5 MB/s）。"""
    import time as _t
    t0 = _t.perf_counter()
    try:
        info = calc_upload_params_ctypes(path)
        src = "openssl"
    except Exception as e:
        sys.stderr.write(f"[calc] OpenSSL 版不可用（{e}），回退纯 Python（慢）\n")
        sys.path.insert(0, _find_skill_scripts())
        import upload_to_weiyun as uw
        info = uw.calc_upload_params(path)
        src = "pure-python"
    dt = _t.perf_counter() - t0
    mb = os.path.getsize(path) / 2 ** 20
    print(f"[calc] {info['filename']} {mb:.1f} MB → {dt:.1f}s "
          f"({mb/max(dt,.001):.1f} MB/s, {src})", flush=True)
    return info


def _find_skill_scripts() -> str:
    for root, _d, files in os.walk(SKILL_ROOT):
        if "upload_to_weiyun.py" in files:
            return root
    raise SystemExit("找不到 weiyun skill（upload_to_weiyun.py），插件未安装？")


class ProxyMCP:
    def __init__(self):
        raw = os.environ.get("CODEBUDDY_MCP_CONFIG", "")
        if not raw.strip():
            raise SystemExit("CODEBUDDY_MCP_CONFIG 未注入（须在 WorkBuddy 会话内运行）")
        cfg = (json.loads(raw) if raw.strip().startswith("{")
               else json.load(open(raw, encoding="utf-8")))
        srv = cfg["mcpServers"]["tencent-weiyun"]
        self.url = srv["url"]
        self.headers = dict(srv.get("headers") or {})
        self.headers["Content-Type"] = "application/json"
        self.headers["Accept"] = "application/json, text/event-stream"
        self._mid = 0

    def call(self, tool, arguments):
        parsed = None
        for attempt in range(4):
            self._mid += 1
            body = {"jsonrpc": "2.0", "id": self._mid, "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments}}
            req = urllib.request.Request(self.url, data=json.dumps(body).encode(),
                                         headers=self.headers)
            with urllib.request.urlopen(req, timeout=600) as r:
                out = json.loads(r.read().decode("utf-8", "replace"))
            if "error" in out:
                raise RuntimeError(f"{tool} 失败: {out['error']}")
            res = out.get("result", {})
            parsed = res.get("structuredContent")
            if parsed is None:
                text = "".join(c.get("text", "") for c in res.get("content") or []
                               if c.get("type") == "text")
                parsed = json.loads(text) if text else res
            if parsed.get("retcode") == 50000 and attempt < 3:
                time.sleep(3)
                continue
            return parsed
        return parsed


def list_dir(mcp: ProxyMCP, pdir_key: str):
    files, off = [], 0
    while True:
        out = mcp.call("weiyun.list", {
            "pdir_key": pdir_key, "dir_key": pdir_key, "limit": 50, "offset": off,
            "get_type": 2, "req_header": {"qua": "WINDOWS_10.0_WORKBUDDY_5.0.0",
                                          "version": "0.0.0"}})
        fl = out.get("file_list") or []
        files += fl
        if out.get("finish_flag") or not fl:
            return files
        off += 50


def upload_one(mcp: ProxyMCP, pdir_key: str, path: str) -> str:
    """skill upload_file 的「预上传 → 传一片 → 再预上传」循环：
    每轮只上传一个通道（服务端按已传 offset 续推），不整读文件进内存。"""
    filename = os.path.basename(path)
    size = os.path.getsize(path)
    t0 = time.time()
    print(f"[calc] {filename} ({size/2**20:.1f} MB) 分块 SHA1 参数…", flush=True)
    info = calc_upload_params(path)
    print(f"[calc] 完成 {time.time()-t0:.0f}s，分片 {len(info['block_sha_list'])} 块",
          flush=True)
    pre_args = {
        "filename": filename, "file_size": size,
        "file_sha": info["file_sha"], "file_md5": info["file_md5"],
        "block_sha_list": info["block_sha_list"],
        "check_sha": info["check_sha"], "check_data": info["check_data"],
        "pdir_key": pdir_key,
    }
    max_rounds = max(200, len(info["block_sha_list"]) * 3)
    last_report = t0
    last_off = -1
    stall = 0
    with open(path, "rb") as f:
        for rnd in range(1, max_rounds + 1):
            pre = mcp.call("weiyun.upload", pre_args)
            if pre.get("error"):
                raise RuntimeError(f"预上传失败: {pre['error']}")
            if pre.get("file_exist"):
                print(f"[done] {filename} 秒传成功 file_id={pre.get('file_id','')}")
                return "instant"
            chs = pre.get("channel_list") or []
            ch = next((c for c in chs if int(c.get("len", 0)) > 0), None)
            if ch is None:
                if int(pre.get("upload_state", 0)) == 2:
                    print(f"[done] {filename} 服务端确认完成 "
                          f"file_id={pre.get('file_id','')}")
                    return "done"
                time.sleep(2)
                continue
            offset = int(ch["offset"])
            length = int(ch["len"])
            cid = int(ch["id"])
            actual = min(length, size - offset)
            f.seek(offset)
            data = f.read(actual)
            cl = [{"id": int(c["id"]), "offset": int(c["offset"]), "len": int(c["len"])}
                  for c in chs]
            up = mcp.call("weiyun.upload", {
                "filename": filename, "file_size": size,
                "file_sha": info["file_sha"], "block_sha_list": [],
                "check_sha": info["check_sha"],
                "upload_key": pre.get("upload_key", ""),
                "channel_list": cl, "channel_id": cid, "ex": pre.get("ex", ""),
                "file_data": base64.b64encode(data).decode(),
            })
            if up.get("error"):
                raise RuntimeError(f"分片上传失败: {up['error']}")
            if int(up.get("upload_state", 0)) == 2:
                print(f"[done] {filename} 上传完成 {time.time()-t0:.0f}s "
                      f"file_id={up.get('file_id','')}")
                return "done"
            if offset == last_off:
                stall += 1
                if stall > 10:
                    raise RuntimeError(f"offset={offset} 反复失败，放弃")
            else:
                stall = 0
            last_off = offset
            now = time.time()
            if now - last_report > 30:
                print(f"  {filename}: {offset/2**20:.0f}/{size/2**20:.0f} MB "
                      f"({offset*100//max(1,size)}%) {now-t0:.0f}s", flush=True)
                last_report = now
    raise RuntimeError(f"超过最大轮数 ({max_rounds})，{filename} 未完成")


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(2)
    pdir_key = sys.argv[1]
    files = sys.argv[2:]
    mcp = ProxyMCP()
    existing = {f.get("filename"): f for f in list_dir(mcp, pdir_key)}
    for path in files:
        size = os.path.getsize(path)
        name = os.path.basename(path)
        old = existing.get(name)
        if old is not None and int(old.get("file_size", -1)) == size:
            print(f"[skip] 微云已有同名同大小: {name}")
            continue
        upload_one(mcp, pdir_key, path)
    print("ALL FINISHED")


if __name__ == "__main__":
    main()

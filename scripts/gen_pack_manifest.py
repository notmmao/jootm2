#!/usr/bin/env python
"""生成 resources.pack.json：APK 打包基线清单 + 服务端按需清单（2026-11-27）。

分析依据（勿凭感觉改动分类，改前重新验证）：
1. resources.json（服务端 generate_resources_index 产物）→ 前端可见的图片库/地图/音效。
2. gamedata/Mir200/Envir/MapInfo.txt → 实际在用地图（磁盘 656 张只有 445 张被引用，
   282 张未引用合计 49.5MB，多为废弃沙巴克 B2xx、旧盟重 6xx 系列）。
3. Wav/sound.lst（692 编号）+ frontend/audio/audio_map.json（672 mp3）→ 实际引用音效；
   58 个 wav（68.7MB，全是已转 mp3 的大 BGM 原始文件）+ 51 个 mp3（0.6MB 变体/重复）
   无任何引用。
4. data/jootm2.db monsters.appr → getMonImgLib(appr) 映射（actorData.mjs:304，
   appr//10==0→mon1，1..20→mon2..mon21，90→effect）。DB 全部 199 只怪 appr 覆盖
   mon1~mon18 + effect；190~209 区间无怪物 → mon19/20/21 当前不可达。
5. 前端源码静态引用核对（2026-11-27 全量 grep）：hum/hair/weapon/tiles/smtiles/
   objects*/npc/mmap/chrsel/prguse/prguse3/items/stateitem/dnitems/magicon/effect
   均被引用；humeffect/mon22/mon23/deco/hair2/prguse2/dragon 零引用。
6. 技能特效：magics 表 effect 0~31 全部映射到 magic/magic2 库（PlayScene.mjs:145
   FX 表 + 原版 EXPLOSIONBASE 映射）；magic3/4/5 是高阶技能特效，当前技能表不可达。

批次语义：
  batch1  APK 内置（游戏前期必用，~350MB）
  batch2  APK 可选 / 首选在线下载（中后期，~450MB）
  batch3  server-only（不可达/观察期，不进 APK，服务端保留）
  exclude 物理可删（零引用的支撑文件、备份、废弃地图与音效）

用法：
  D:/Python310/python.exe scripts/gen_pack_manifest.py
输出：
  resources.pack.json（仓库根目录，供 APK 构建与服务端 pack 过滤共用）
"""

from __future__ import annotations

import json
import re
import sqlite3
import struct
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "resources"
OUT = ROOT / "resources.pack.json"

# ---- 分类定义（依据见模块 docstring） ------------------------------------

BATCH1_LIBS = {
    # UI / 人物 / 物品
    "chrsel", "prguse", "prguse3", "hum", "weapon", "hair",
    "items", "stateitem", "dnitems", "npc", "mmap",
    # 地形（主城 + 矿区/石墓带）
    "tiles", "smtiles", "objects", "objects2", "objects3",
    # 怪物（appr 0~59 + 80~119：骷髅洞/僵尸洞/猪洞/常用野外）
    "mon1", "mon2", "mon3", "mon4", "mon5",
    "mon8", "mon9", "mon10", "mon11",
    # 技能特效
    "magic", "magic2", "magicon", "effect",
}
BATCH2_LIBS = {
    # 怪物（沃玛/祖玛/钳虫级，appr 60~79、120~179）
    "mon6", "mon7", "mon12", "mon13", "mon14", "mon15", "mon16", "mon17", "mon18",
    # 高级地下城地形
    "objects4", "objects5", "objects6", "objects7", "objects8", "objects9", "objects10",
}
# 不可达 / 观察期（删前需跑全怪物渲染回归；见 docstring 第 4/5/6 条）
BATCH3_LIBS = {
    "mon19", "mon20", "mon21", "mon22", "mon23",
    "humeffect", "dragon", "magic3", "magic4", "magic5",
    "prguse2", "deco", "hair2",
}

# 物理可删的支撑/备份文件（Data 目录杂项）
EXCLUDE_DATA_FILES = {
    "mir.set", "mir2.set", "npal.idx", "progress.bmp",
    "prguse.wil.bak_before_hairfix",
}
EXCLUDE_DATA_PATTERNS = ["lig*.dat", "*.bak"]

# 地图批次划分：主城/野外数字图 + D0xx 矿区 + D4xx 石墓 → batch1
BATCH1_MAP_RE = re.compile(r"^(d0|d4|[0-3])")

WAV_BATCH1_ID_MAX = 200          # 1~199：UI/玩家动作/系统音效


def read_text(p: Path) -> str:
    for enc in ("utf-8", "gbk"):
        try:
            return p.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return p.read_text(encoding="utf-8", errors="replace")


def disk_index() -> dict[str, Path]:
    """小写相对路径 → 磁盘文件。"""
    out = {}
    for p in RES.rglob("*"):
        if p.is_file():
            out[str(p.relative_to(RES)).replace("\\", "/").lower()] = p
    return out


def monster_apprs() -> set[int]:
    con = sqlite3.connect(f"file:{ROOT / 'data' / 'jootm2.db'}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT data FROM monsters").fetchall()
    finally:
        con.close()
    out = set()
    for (data,) in rows:
        appr = json.loads(data).get("appr")
        if isinstance(appr, int):
            out.add(appr)
    return out


def mon_lib_of(appr: int) -> str:
    """镜像 frontend/actor/actorData.mjs getMonImgLib。"""
    n = appr // 10
    if n == 0:
        return "mon1"
    if 1 <= n <= 20:
        return f"mon{n + 1}"
    if n == 90:
        return "effect"
    return "mon1"


def mapinfo_ids() -> set[str]:
    text = read_text(ROOT / "gamedata" / "Mir200" / "Envir" / "MapInfo.txt")
    ids = set()
    for line in text.splitlines():
        m = re.match(r"^\[([^\s\]]+)", line.strip())
        if m:
            ids.add(m.group(1).lower())
    return ids


def sound_lst_files() -> set[str]:
    """sound.lst 引用的 wav 文件名（小写）。"""
    out = set()
    for line in read_text(RES / "Wav" / "sound.lst").splitlines():
        if ":" not in line:
            continue
        path = line.split(":", 1)[1].strip()
        if not path:
            continue
        out.add(Path(path.replace("\\", "/")).name.lower())
    return out


def audio_map_mp3s() -> set[str]:
    """audio_map.json 引用的 Audio/*.mp3（相对 resources/，小写）。"""
    data = json.loads((ROOT / "frontend" / "audio" / "audio_map.json").read_text(encoding="utf-8"))
    out = set()
    for group in ("sounds", "bgm"):
        for e in (data.get(group) or {}).values():
            if isinstance(e, dict) and e.get("mp3"):
                out.add(f"audio/{e['mp3'].lower()}")
    return out


def wav_id_of(name: str) -> int | None:
    """001.wav → 1；非纯数字返回 None（BGM 命名文件）。"""
    stem = Path(name).stem
    return int(stem) if stem.isdigit() else None


def main() -> int:
    disk = disk_index()
    idx = json.loads((RES / "resources.json").read_text(encoding="utf-8"))
    info_ids = mapinfo_ids()
    lst_files = sound_lst_files()
    mp3_used = audio_map_mp3s()
    appr_used = monster_apprs()

    # ---- 图片库逐个归批 -------------------------------------------------
    lib_files: dict[str, list[str]] = defaultdict(list)
    for key, entry in idx["images"].items():
        for f in (entry.get("x"), entry.get("l")):
            if f:
                lib_files[key.lower()].append(f.lower())

    manifest = {"version": 1, "generated": date.today().isoformat(),
                "batches": {"batch1": {}, "batch2": {}, "batch3": {}, "exclude": {}}}
    batches = manifest["batches"]

    def put(batch: str, rel: str):
        p = disk.get(rel)
        if p is None:
            return
        batches[batch][rel] = p.stat().st_size

    lib_batch = {}
    for key in lib_files:
        if key in BATCH1_LIBS:
            lib_batch[key] = "batch1"
        elif key in BATCH2_LIBS:
            lib_batch[key] = "batch2"
        else:
            lib_batch[key] = "batch3"
    for key, files in lib_files.items():
        # batch1 里的 effect 库在 DB 无怪物引用时也只是 10MB，保留（神兽/城门 appr 900+ 用）
        for f in files:
            put(lib_batch[key], f)

    lib_files_flat = {f for files in lib_files.values() for f in files}

    # Data 目录杂项：exclude（未进 resources.json 的支撑文件）
    for rel, p in disk.items():
        if not rel.startswith("data/"):
            continue
        name = Path(rel).name
        if rel in lib_files_flat:
            continue
        if name.lower() in EXCLUDE_DATA_FILES or any(p.match(pat) for pat in EXCLUDE_DATA_PATTERNS):
            put("exclude", rel)
        elif not rel.endswith((".wil", ".wix")):
            put("exclude", rel)   # 其余未知 Data 杂项一律 exclude（索引未引用）

    # ---- 地图 ------------------------------------------------------------
    for rel, p in disk.items():
        if not rel.startswith("map/") or not rel.endswith(".map"):
            continue
        map_id = Path(rel).stem.lower()
        if map_id not in info_ids:
            put("exclude", rel)          # MapInfo 未引用（废弃沙巴克/旧盟重等）
        elif BATCH1_MAP_RE.match(map_id):
            put("batch1", rel)
        else:
            put("batch2", rel)

    # ---- Wav：按 sound.lst 编号分批；未引用 exclude ------------------------
    for rel, p in disk.items():
        if not rel.startswith("wav/") or not rel.endswith(".wav"):
            continue
        name = Path(rel).name.lower()
        if name not in lst_files:
            put("exclude", rel)          # 已转 mp3 的 BGM 原始 wav（field2 等 68.7MB）
            continue
        wid = wav_id_of(name)
        if wid is not None and wid < WAV_BATCH1_ID_MAX:
            put("batch1", rel)
        else:
            put("batch2", rel)

    # ---- Audio mp3：audio_map.json 引用的进 batch1（前端直接播）------------
    for rel, p in disk.items():
        if not rel.startswith("audio/"):
            continue
        if rel in mp3_used:
            put("batch1", rel)
        else:
            put("exclude", rel)          # 变体/重复 0.6MB

    # resources.json 本体与 sound.lst 必须随包
    put("batch1", "resources.json")
    put("batch1", "wav/sound.lst")

    # ---- 统计与校验 -------------------------------------------------------
    def total(batch):
        return sum(batches[batch].values())

    covered = set()
    for b in ("batch1", "batch2", "batch3", "exclude"):
        covered |= set(batches[b])
    orphan = {rel for rel in disk if rel not in covered}

    print(f"batch1 (APK 内置):  {total('batch1')/1024/1024:8.1f} MB  {len(batches['batch1']):5d} 文件")
    print(f"batch2 (在线/可选): {total('batch2')/1024/1024:8.1f} MB  {len(batches['batch2']):5d} 文件")
    print(f"batch3 (server-only): {total('batch3')/1024/1024:6.1f} MB  {len(batches['batch3']):5d} 文件")
    print(f"exclude (可删):     {total('exclude')/1024/1024:8.1f} MB  {len(batches['exclude']):5d} 文件")
    print(f"磁盘总: {sum(p.stat().st_size for p in disk.values())/1024/1024:.1f} MB, 未覆盖孤儿文件: {len(orphan)}")
    for rel in sorted(orphan)[:10]:
        print("  orphan:", rel)

    # sanity：DB 怪物用到的库必须全部不在 batch3/exclude
    used_libs = {mon_lib_of(a) for a in appr_used}
    unsafe = []
    for lib in used_libs:
        for f in lib_files.get(lib, []):
            rel_batches = [b for b in ("batch1", "batch2", "batch3", "exclude") if f in batches[b]]
            if "batch3" in rel_batches or "exclude" in rel_batches:
                unsafe.append((lib, f, rel_batches))
    if unsafe:
        print("!! 怪物引用库被归入 batch3/exclude（应升级批次）:", unsafe[:10])
        return 1

    OUT.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"written {OUT} ({OUT.stat().st_size/1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""游戏数据解析：GBK/UTF-8 文本配置、老式 ``.map`` 栅格、``resources.json`` 索引。

与 Java 侧 ``WorldData`` / ``MapFileReader`` / ``ResourcesIndexGenerator`` 对齐；
区别只在三处有意为之：
1. ``.map`` 的 tile 步进按文件长度自适应 12/14 字节（修掉 Java 侧写死 12 的错格隐患）；
2. 索引只收 WIL/WIX，遇到 WZL/WZX 明确报错（修掉「索引生成成功但画面全空」的假兼容）；
3. 配置文本按内容自动识别编码（UTF-8 优先、回落 GBK），见 ``decode_text``。
"""
from __future__ import annotations

import codecs
import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .mods import ModSet

GBK = "gbk"
UTF8 = "utf-8"

# Java 用 ``getShort() & 0xFFFF``，三个图层号都是无符号 16 位。
_TILE_12 = struct.Struct("<HHHB5x")   # 6 + 1 + 5 = 12 字节
_TILE_14 = struct.Struct("<HHHB7x")   # 14 字节变体（多 bngFileIdx/midFileIdx）


def decode_text(raw: bytes, encoding: str | None = None) -> str:
    """按内容自动识别编码：UTF-8（含 BOM）优先，非法序列回落 GBK。

    老版本 Mir200 配置（``Envir/*.txt``、NPC 脚本、``MonItems``）是 GBK，
    新写的文件可能是 UTF-8。GBK 的中文字节序列几乎不可能同时是合法 UTF-8，
    所以「先严格试 UTF-8、失败再 GBK」是安全的判别方式（纯 ASCII 两者等价）。
    ``encoding`` 显式给出时强制使用（测试/特殊文件用）。
    """
    if encoding:
        return raw.decode(encoding, errors="ignore")
    if raw.startswith(codecs.BOM_UTF8):
        return raw[len(codecs.BOM_UTF8):].decode("utf-8", errors="ignore")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="ignore")
    return raw.decode(GBK, errors="ignore")


def read_lines(path: Path, encoding: str | None = None) -> list[str]:
    if not path.is_file():
        return []
    try:
        return decode_text(path.read_bytes(), encoding).splitlines()
    except OSError as e:
        print(f"[data] cannot read {path}: {e}")
        return []


def _int(v: str) -> int:
    try:
        return int(v.strip())
    except (ValueError, AttributeError):
        return 0


def _rows(path: Path) -> list[str]:
    return [t for line in read_lines(path) if (t := line.strip()) and not t.startswith(";")]


@dataclass(frozen=True, slots=True)
class StartPoint:
    map_id: str
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class Gate:
    src_map: str
    src_x: int
    src_y: int
    dst_map: str
    dst_x: int
    dst_y: int


@dataclass(frozen=True, slots=True)
class MonGen:
    map_id: str
    x: int
    y: int
    monster_name: str
    range_: int
    count: int
    interval_min: int = 0
    # MonGen.txt 第 8 列 SmallZenRate（LocalDB.pas:10042-10086）：0~100，
    # 补怪时按此概率把整群落点聚到 Area 内某随机点 ±10（其余情况逐只散布全 Area）。
    # 原版默认 0（不写该列 = 从不聚堆）。本服此前丢弃该列 = 全走散布。
    small_zen_rate: int = 0


@dataclass(frozen=True, slots=True)
class MapInfo:
    titles: dict[str, str] = field(default_factory=dict)
    # MapInfo.txt 的 ``[map title] FLAG FLAG ...`` 尾部标志（大写 token 集合）。
    # 原版 LocalDB.pas:570-790 解析 DARK/DAY/MINE/SAFE/... 到 TMapFlag。
    flags: dict[str, set[str]] = field(default_factory=dict)
    gates: list[Gate] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class MapQuest:
    """``WorldData.MapQuestEntry``：一行 MapQuest.txt 的触发条件。"""

    map_id: str
    set_number: int
    value: int
    mon_name: str = ""      # 非空 = 杀怪触发
    item_name: str = ""     # 非空 = 拾取触发
    qfile: str = ""
    enable_group: bool = False


def parse_start_point(path: Path) -> StartPoint:
    for line in _rows(path):
        parts = line.split()
        if len(parts) >= 3:
            return StartPoint(parts[0], _int(parts[1]), _int(parts[2]))
    return StartPoint("0", 300, 300)


def parse_start_points(path: Path) -> list[StartPoint]:
    """StartPoint.txt 的**全部**登记点（原版 StartPoints 列表，ObjBase.pas
    CheckHomePos 逐个比对：玩家走到任一登记点 ±50 格内就把家搬过去）。"""
    pts: list[StartPoint] = []
    for line in _rows(path):
        parts = line.split()
        if len(parts) >= 3:
            pts.append(StartPoint(parts[0], _int(parts[1]), _int(parts[2])))
    return pts or [StartPoint("0", 300, 300)]


def _xy(text: str) -> tuple[int, int]:
    parts = text.split(",", 1)
    return _int(parts[0]), (_int(parts[1]) if len(parts) > 1 else 0)


def parse_map_info(path: Path, mods: ModSet | None = None) -> MapInfo:
    """本体 MapInfo.txt + 各 mod 的同名文件：标题 / 标志后层覆盖，连接（门）累加。"""
    infos = [_parse_map_info_file(p) for p in (mods.envir_layers(path) if mods else [path])]
    return MapInfo(
        titles={k: v for i in infos for k, v in i.titles.items()},
        flags={k: v for i in infos for k, v in i.flags.items()},
        gates=[g for i in infos for g in i.gates],
    )


def _parse_map_info_file(path: Path) -> MapInfo:
    info = MapInfo()
    for line in _rows(path):
        if line.startswith("["):
            close = line.find("]")
            if close < 0:
                continue
            kv = line[1:close].strip().split(None, 1)
            map_id = kv[0].strip()
            info.titles[map_id] = kv[1].strip() if len(kv) > 1 else map_id
            tail = line[close + 1:].strip()
            if tail:
                info.flags[map_id] = {t.upper() for t in tail.split() if t}
        elif "->" in line:
            left, right = line.split("->", 1)
            src, dst = left.strip().split(), right.strip().split()
            if len(src) < 2 or len(dst) < 2:
                continue
            sx, sy = _xy(src[1])
            dx, dy = _xy(dst[1])
            info.gates.append(Gate(src[0].strip(), sx, sy, dst[0].strip(), dx, dy))
    return info


def parse_mon_gen(path: Path, mods: ModSet | None = None) -> list[MonGen]:
    out: list[MonGen] = []
    for src in (mods.envir_layers(path) if mods else [path]):
        for line in _rows(src):
            p = line.split()
            if len(p) >= 6:
                out.append(MonGen(p[0], _int(p[1]), _int(p[2]), p[3],
                                  _int(p[4]), _int(p[5]),
                                  _int(p[6]) if len(p) >= 7 else 0,
                                  _int(p[7]) if len(p) >= 8 else 0))
    return out


def parse_mini_map(path: Path, mods: ModSet | None = None) -> dict[str, int]:
    out: dict[str, int] = {}
    for src in (mods.envir_layers(path) if mods else [path]):
        for line in _rows(src):
            p = line.split()
            if len(p) >= 2:
                out[p[0]] = _int(p[1])
    return out


def parse_notice(path: Path) -> list[str]:
    return [line.strip() for line in read_lines(path) if line.strip()]


def _split_quoted(line: str) -> list[str]:
    """对齐 ``WorldData.splitQuoted``：空白分词，但双引号内允许空格。"""
    out: list[str] = []
    i, n = 0, len(line)
    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n:
            break
        if line[i] == '"':
            end = line.find('"', i + 1)
            if end < 0:
                out.append(line[i:])
                break
            out.append(line[i + 1:end])
            i = end + 1
        else:
            start = i
            while i < n and not line[i].isspace():
                i += 1
            out.append(line[start:i])
    return out


def _star(s: str) -> str:
    t = s.strip()
    return "" if t in ("", "*") else t


def parse_map_quest(path: Path) -> list[MapQuest]:
    """``mapId [setNumber] value monName itemName qfile [GROUP]``（GBK）。

    ``*`` / 空 = 该触发条件不使用；旗标号可达 400+，对应 Player.questParams。
    """
    out: list[MapQuest] = []
    for line in _rows(path):
        p = _split_quoted(line)
        if len(p) < 6:
            continue
        bracket = p[1].strip()
        if bracket.startswith("[") and bracket.endswith("]"):
            bracket = bracket[1:-1]
        set_number = _int(bracket)   # 与 Java parseInt 一致：非法值归 0
        qfile = p[5].strip()
        if not p[0] or set_number < 0 or not qfile:
            continue
        out.append(MapQuest(
            map_id=p[0], set_number=set_number, value=_int(p[2]),
            mon_name=_star(p[3]), item_name=_star(p[4]), qfile=qfile,
            enable_group=len(p) > 6 and p[6].upper().startswith("GROUP"),
        ))
    return out


# ---------------------------------------------------------------- .map

@dataclass(slots=True)
class MapGrid:
    name: str
    width: int
    height: int
    flags: bytearray            # 0=可走 1=普通阻挡 2=高墙（挡飞行/视线）
    doors: dict[tuple[int, int], int] = field(default_factory=dict)
    from_file: bool = False

    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def flag(self, x: int, y: int) -> int:
        return self.flags[x * self.height + y] if self.inside(x, y) else 1

    def can_walk(self, x: int, y: int) -> bool:
        return self.flag(x, y) == 0

    def is_high_wall(self, x: int, y: int) -> bool:
        return self.flag(x, y) == 2


def map_tile_stride(body_len: int, cells: int) -> int:
    """推断 .map 的 tile 步进（正常 12 / 14，扩展格式可更大）。

    1.80 客户端里有一批 30x35 / 30x30 的活动模板图（T118、EM001……），
    tile 数据之后还带一段附加数据块：文件长 20692，而 ``52+w*h*12``
    只有 12652，长度并不整除格子数。旧逻辑用 ``len(body) >= w*h*14``
    就会把它们误判成 14 字节 tile，导致整张图的阻挡信息错位。
    """
    if cells <= 0:
        return 12
    if body_len == cells * 12:
        return 12
    if body_len == cells * 14:
        return 14
    if body_len >= cells * 12 and body_len % cells == 0:
        stride = body_len // cells
        if stride >= 12:
            return stride
    return 12  # 尾部附加数据 / padding：按 12 字节读前 cells 个 tile


_MAP_FILE_CACHE: dict[tuple[str, str, bool], "Path | None"] = {}


def _find_map_file(map_id: str, map_dir: Path) -> Path | None:
    for name in (f"{map_id}.map", f"{map_id}.MAP"):
        p = map_dir / name
        if p.is_file():
            return p
    target = map_id.lower()
    try:
        for p in map_dir.iterdir():
            if p.suffix.lower() == ".map" and p.stem.lower() == target:
                return p
    except OSError:
        return None
    return None


def map_file_path(map_id: str, map_dir: Path, mods: ModSet | None = None) -> Path | None:
    """大小写不敏感地解析 ``<map_id>.map`` 的真实磁盘路径。

    MapInfo.txt 里地图 id 大小写混用（如 ``D710`` / ``d710``），磁盘文件名
    也不统一。Windows 文件系统大小写不敏感，所以 ``D710.map`` 一直能命中
    ``d710.map``；Linux（阿里云部署）大小写敏感，会直接找不到 → 门被丢弃、
    玩家进不去。这里统一做一次不敏感解析并缓存（地图目录固定，缓存安全）。
    传 ``mods`` 时先查各 mod 的地图目录（后启用的优先），本体垫底。

    返回 ``None`` 才算该地图真的没有 .map 文件。
    """
    key = (str(map_dir), map_id.lower(), mods is not None)
    if key in _MAP_FILE_CACHE:
        return _MAP_FILE_CACHE[key]
    dirs = [map_dir] if mods is None else [*reversed(mods.map_dirs()), map_dir]
    result = next((p for p in (_find_map_file(map_id, d) for d in dirs) if p is not None), None)
    _MAP_FILE_CACHE[key] = result
    return result


def map_size(map_id: str, map_dir: Path, mods: ModSet | None = None) -> tuple[int, int] | None:
    """只读 .map 头 4 字节拿宽高（大地图入口的房间/洞穴判定用）。

    比一次性加载整张 ``MapGrid`` 便宜几个数量级——比奇省有 97 个入口，
    每次快照都要判定目标图类型，不能把目标图全加载一遍。
    """
    path = map_file_path(map_id, map_dir, mods)
    if path is None:
        return None
    try:
        w, h = struct.unpack_from("<HH", path.read_bytes()[:4])
    except (OSError, struct.error):
        return None
    return (w, h) if w > 0 and h > 0 else None


def read_map(map_id: str, map_dir: Path, mods: ModSet | None = None) -> MapGrid:
    """读 52 字节头 + tile 栅格；tile 按「列优先」(x 外层、y 内层) 存储。

    tile 步进与前端 ``Maps.mjs`` 采用同一套推断（见 ``map_tile_stride``），
    Java 侧 ``MapFileReader`` 写死 12 字节，遇到 14 字节或带附加数据的地图会错位。
    """
    path = map_file_path(map_id, map_dir, mods)
    if path is None:
        print(f"[map] not found: {map_id}")
        return MapGrid(map_id, 256, 256, bytearray(256 * 256))
    try:
        data = path.read_bytes()
        if len(data) < 52:
            raise ValueError("map header too short")
        width = struct.unpack_from("<H", data, 0)[0]
        height = struct.unpack_from("<H", data, 2)[0]
        if width <= 0 or height <= 0:
            raise ValueError(f"invalid map size {width}x{height}")
        body = memoryview(data)[52:]
        cells = width * height
        stride = map_tile_stride(len(body), cells)
        # 前 7 字节固定 bng/mid/obj/doorIndex，其余用 padding 跳过；
        # iter_unpack 因此能按真实 stride 步进，仍是一次 C 层批量解包。
        tile = {12: _TILE_12, 14: _TILE_14}.get(stride) or struct.Struct(
            f"<HHHB{stride - 7}x")
        usable = (len(body) // tile.size) * tile.size
        grid = MapGrid(map_id, width, height, bytearray(width * height), from_file=True)
        flags = grid.flags
        # iter_unpack 一次 C 层解包全部 tile，避免 49 万次 Python 循环。
        for i, (bng, mid, obj, door_index) in enumerate(tile.iter_unpack(body[:usable])):
            if i >= width * height:
                break
            if obj & 0x8000:
                flags[i] = 2
            elif (bng & 0x8000) or (mid & 0x8000):
                flags[i] = 1
            if (door_index & 0x80) and (door_index & 0x7F) > 0:
                x, y = divmod(i, height)   # 列优先：i = x*height + y
                grid.doors[(x, y)] = door_index & 0x7F
        return grid
    except (OSError, ValueError, struct.error) as e:
        print(f"[map] failed to read {path}: {e}")
        return MapGrid(map_id, 256, 256, bytearray(256 * 256))


def scan_available_maps(map_dir: Path, mods: ModSet | None = None) -> set[str]:
    dirs = [map_dir] if mods is None else [map_dir, *mods.map_dirs()]
    return {p.name[:-4] for d in dirs if d.is_dir()
            for p in d.iterdir() if p.name.lower().endswith(".map")}


# ---------------------------------------------------------------- 资源索引

def _find_dir(root: Path, name: str) -> Path | None:
    if not root.is_dir():
        return None
    return next((p for p in root.iterdir() if p.is_dir() and p.name.lower() == name.lower()), None)


def _base(name: str) -> str:
    return name.split(".", 1)[0].lower()


def generate_resources_index(root: Path, mods: ModSet | None = None) -> dict | None:
    """扫 Data/Map/Wav 生成 resources.json；只索引 WIL/WIX，明确拒绝 WZL/WZX。

    传 ``mods`` 时把各 mod 的图集、地图、外观表并进来：图集条目是
    ``{"a": "mods/<id>/Data/x.json?v=<指纹>"}``（续接原版库的另带 ``from`` 与
    本体的 ``x``/``l``），由 ``/resources/mods/`` 路由提供文件。
    """
    if not root.is_dir():
        print(f"[resources] resource root not found: {root}")
        return None
    data_dir, map_dir, wav_dir = (_find_dir(root, n) for n in ("data", "map", "wav"))
    if data_dir is None or map_dir is None or wav_dir is None:
        print(f"[resources] Data/Map/Wav not found under {root}, skip index generation")
        return None

    files = sorted(p.name for p in data_dir.iterdir() if p.is_file())
    lower = {f.lower(): f for f in files}
    images: dict[str, dict] = {}
    for f in files:
        if not f.lower().endswith(".wix"):
            continue
        base = _base(f)
        lib = lower.get(base + ".wil")
        if lib:
            images[base] = {"x": f"{data_dir.name}/{f}", "l": f"{data_dir.name}/{lib}"}
    modern = [f for f in files if f.lower().endswith((".wzl", ".wzx"))]
    if modern:
        print(f"[resources] WARNING: {len(modern)} WZL/WZX 文件无法被前端 wil.mjs 解码，"
              f"已排除（例：{modern[0]}）；请换用 WIL/WIX 老客户端")

    maps = {_base(p.name): f"{map_dir.name}/{p.name}"
            for p in sorted(map_dir.iterdir()) if p.name.lower().endswith(".map")}
    wavs = {_base(p.name): f"{wav_dir.name}/{p.name}"
            for p in sorted(wav_dir.iterdir()) if p.name.lower().endswith(".wav")}

    index = {"images": images, "maps": maps, "wavs": wavs}
    if mods:
        mod_images, looks = mods.resource_entries()
        for key, entry in mod_images.items():
            base = images.get(key)
            if "from" in entry and base:
                entry["x"], entry["l"] = base["x"], base["l"]
        images.update(mod_images)
        maps.update(mods.map_entries())
        if looks["monsters"] or looks["npcs"]:
            index["looks"] = looks
    out = root / "resources.json"
    out.write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[resources] generated {out} (images={len(images)}, maps={len(maps)}, wavs={len(wavs)})")
    return index

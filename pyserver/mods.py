"""mod 系统：``mods/<id>/`` 下可开关的内容包，数据结构与 ``gamedata/`` 同构。

目录约定::

    mods/mods.json          {"enabled": ["<id>", ...]}，顺序即加载顺序，重启生效
    mods/<id>/mod.json      清单（图库声明 + 外观表）
    mods/<id>/gamedata/     与仓库 gamedata/ 同构，只放新增的行 / 文件
    mods/<id>/Data/         PNG 图集 + JSON 帧表（不用 WIL/WIX）

合并规则分两类：

* **登记表**（单文件多行：三张 CSV、MapInfo / MonGen / MerChant / Npcs / MiniMap）：
  本体行在前、mod 行按加载顺序追加；有主键的行后层覆盖前层。
* **一实体一文件**（MonItems/、Market_Def/、Npc_Def/、Map/*.map）：
  按文件名查找，后启用的 mod 优先，本体垫底。

号段：怪物 Appr >= 1000、NPC Appr >= 200、物品 Looks >= 10000 交给 mod.json 的外观表 /
续接图库接管（本体数据不用到这些号），关掉 mod 后号段无数据引用。

图像不用 WIL：图集格式 ``{"image": "<名>.png", "frames": {"<帧号>": [x, y, w, h, px, py]}}``
（取自 ddtl-legend 的 AtlasLib 约定，MIT）。``mod.json`` 的 ``images`` 每项二选一：

* ``{"a": "Data/x.json"}``：新增图库 key。
* ``{"a": "Data/x.json", "from": 10000}``：续接同名原版库，索引 >= from 查本图集。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .templates import read_csv_rows

_MOD_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
# 参与客户端缓存指纹的目录：图集换内容必须换 URL（.png 是一年 immutable 缓存）。
_VERSIONED_DIRS = ("Data", "gamedata/Mir200/Map")


@dataclass(frozen=True, slots=True)
class Mod:
    id: str
    root: Path
    manifest: dict

    @property
    def envir(self) -> Path:
        return self.root / "gamedata" / "Mir200" / "Envir"

    @property
    def map_dir(self) -> Path:
        return self.root / "gamedata" / "Mir200" / "Map"

    @property
    def db(self) -> Path:
        return self.root / "gamedata" / "mud2" / "DB"

    def version(self) -> str:
        """图集与地图文件的内容指纹（路径 + 大小 + mtime），拼进 resources.json 的 URL。"""
        h = hashlib.sha1()
        for rel in _VERSIONED_DIRS:
            d = self.root / rel
            try:
                paths = sorted(p for p in d.rglob("*") if p.is_file())
            except OSError:
                paths = []
            for p in paths:
                try:
                    st = p.stat()
                except OSError:
                    continue
                h.update(f"{p.relative_to(self.root)}:{st.st_size}:{st.st_mtime_ns};".encode())
        return h.hexdigest()[:12]


@dataclass(frozen=True, slots=True)
class ModSet:
    """已启用的 mod（按加载顺序）。空集 = 与没有 mod 系统时完全一致。"""

    mods: tuple[Mod, ...] = ()

    @classmethod
    def load(cls, root: Path) -> "ModSet":
        cfg = root / "mods.json"
        if not cfg.is_file():
            return cls()
        try:
            enabled = json.loads(cfg.read_text(encoding="utf-8")).get("enabled", [])
        except (OSError, ValueError, AttributeError) as e:
            print(f"[mods] cannot read {cfg}: {e}")
            return cls()
        mods: list[Mod] = []
        for mid in enabled if isinstance(enabled, list) else []:
            mroot = root / str(mid)
            mfile = mroot / "mod.json"
            if not _MOD_ID.fullmatch(str(mid)) or not mfile.is_file():
                print(f"[mods] {mid}: 目录或 mod.json 不存在，已跳过")
                continue
            try:
                manifest = json.loads(mfile.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                print(f"[mods] {mid}: mod.json 无法解析，已跳过（{e}）")
                continue
            mods.append(Mod(str(mid), mroot, manifest if isinstance(manifest, dict) else {}))
        if mods:
            print(f"[mods] enabled: {', '.join(m.id for m in mods)}")
        return cls(tuple(mods))

    def envir_layers(self, base: Path) -> list[Path]:
        """``base``（本体 Envir 下的登记表）+ 各 mod 的同名文件，只列存在的。"""
        return [base, *self.envir_files(base.name)]

    def db_layers(self, base: Path) -> list[Path]:
        """``base``（本体 mud2/DB 下的 CSV）+ 各 mod 的同名 CSV，只列存在的。"""
        return [base, *(m.db / base.name for m in self.mods if (m.db / base.name).is_file())]

    def envir_files(self, rel: str) -> list[Path]:
        return [m.envir / rel for m in self.mods if (m.envir / rel).is_file()]

    def envir_dirs(self, rel: str) -> list[Path]:
        """各 mod 的 ``Mir200/Envir/<rel>`` 目录，按加载顺序（后者覆盖前者）。"""
        return [m.envir / rel for m in self.mods if (m.envir / rel).is_dir()]

    def map_dirs(self) -> list[Path]:
        """各 mod 的地图目录，按加载顺序（后者覆盖前者）。"""
        return [m.map_dir for m in self.mods if m.map_dir.is_dir()]

    def resource_entries(self) -> tuple[dict[str, dict], dict[str, dict]]:
        """并入 resources.json 的图库条目（按 key）与外观表（monsters / npcs）。

        图集与 mod 地图都挂在 ``mods/<id>/...`` 下，由 ``/resources/mods/`` 路由提供，
        URL 带该 mod 的内容指纹 ``?v=``：换图即换 URL，不动全局 asset-version
        （那个指纹一变，客户端会清空全部 WIL 持久缓存）。
        """
        images: dict[str, dict] = {}
        looks: dict[str, dict] = {"monsters": {}, "npcs": {}}
        for m in self.mods:
            v = m.version()
            for key, spec in (m.manifest.get("images") or {}).items():
                a = spec.get("a") if isinstance(spec, dict) else None
                if not isinstance(a, str) or not a.lower().endswith(".json") or ".." in a:
                    print(f"[mods] {m.id}: 图库 {key} 的 a 必须是 .json 路径，已忽略")
                    continue
                entry = {"a": f"mods/{m.id}/{a}?v={v}"}
                if spec.get("from"):
                    entry["from"] = int(spec["from"])
                images[key] = entry
            for group in looks:
                for appr, look in (m.manifest.get(group) or {}).items():
                    if not (isinstance(look, dict) and isinstance(look.get("lib"), str)
                            and isinstance(look.get("offset"), int)):
                        print(f"[mods] {m.id}: 外观表 {group}[{appr}] 需要 lib 与整数 offset，已忽略")
                        continue
                    entry = {"lib": look["lib"], "offset": look["offset"]}
                    # 表演型 NPC 自带站立段（帧数/帧间隔）：服务端不用，透传给前端 npcAction
                    stand = look.get("stand")
                    if isinstance(stand, dict):
                        seg = {k: stand[k] for k in ("start", "frame", "skip", "ftime") if k in stand}
                        valid = all(isinstance(v, int) and not isinstance(v, bool) and v >= 0
                                    for v in seg.values())
                        if valid and seg.get("frame", 0) > 0:
                            entry["stand"] = seg
                        else:
                            print(f"[mods] {m.id}: 外观表 {group}[{appr}] 的 stand 需要 frame>0 且各项为非负整数，已忽略")
                    looks[group][str(int(appr))] = entry
        return images, looks

    def map_entries(self) -> dict[str, str]:
        """各 mod 的 ``Map/*.map`` → resources.json 的 maps 条目（后启用的覆盖同名地图）。"""
        out: dict[str, str] = {}
        for m in self.mods:
            d = m.map_dir
            if not d.is_dir():
                continue
            v = m.version()
            for p in sorted(d.iterdir()):
                if p.is_file() and p.suffix.lower() == ".map":
                    out[p.stem.lower()] = (
                        f"mods/{m.id}/gamedata/Mir200/Map/{p.name}?v={v}")
        return out


def layered_csv(base: Path, layers: list[Path]) -> list[list[str]]:
    """本体 CSV 的行 + 各 mod 同名 CSV 的行（均已去表头）。

    第 0 列相同的行：在首次出现的位置用最后一次出现的值替换（mod 行覆盖本体）。
    """
    rows = read_csv_rows(base)
    for extra in layers[1:]:
        rows += read_csv_rows(extra)
    seen: dict[str, int] = {}
    out: list[list[str]] = []
    for row in rows:
        key = row[0].strip() if row else ""
        if key and key in seen:
            out[seen[key]] = row
            continue
        if key:
            seen[key] = len(out)
        out.append(row)
    return out

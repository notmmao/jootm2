"""武器升级（祈炼）全流程，逐行对齐火炬 Delphi ``TMerchant`` 实现。

权威依据（火炬源码 M2Server/ObjNpc.pas）：
- ``UserSelectUpgradeWeapon`` :2140-2312 —— 申请、手续费、材料扫描与消耗、排队；
- ``UserSelectGetBackUpgrade`` :2314-2437 —— 1 小时后取回、改持久、掷成功率、写 Desc[10]；
- ``TMerchant.UserSelect`` :2615-2624 —— ``@upgradenow`` / ``@getbackupgnow`` 标签；
- ``M2Share.IsUpgradeWeaponStuff`` :654-663 —— 可当首饰的材料 StdMode 白名单；
- ``itmunit.GetUpgradeStdItem`` :518-562 —— Desc[0..2] 加到武器 DC/MC/SC 上限；
- ``ObjBase.HitHit`` :5544-5601 —— 首次命中鉴定：成功写入属性，失败碎武器。

实例字段与 Delphi ``TUserItem.Desc`` 的映射（只写武器会用到的槽）：
    Desc[0..2] → upDc / upMc / upSc   已鉴定出的攻击/魔法/道术加点
    Desc[3..4] → upBless / upCurse    武器祝福/诅咒计数（影响升级成功率）
    Desc[10]   → pending              取回后待首次命中鉴定的结果（0=无，1=碎）

本模块不 import world，避免循环依赖；所有需要的能力通过 duck typing 取用。
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

from .util import BAG_SIZE, U_WEAPON, delphi_round, now_ms

# 火炬 ObjNpc.pas:17 UPGRADEWEAPONFEE = 10000
UPGRADE_FEE = 10000
# 火炬 ObjNpc.pas:2327 GetTickCount 差 > 60*60*1000
UPGRADE_WAIT_MS = 60 * 60 * 1000
# svMain.pas Names/BlackStone，本服 gamedata 里对应 StdItems.csv:198
BLACK_STONE_NAME = "黑铁矿石"
# M2Share.pas:659 StdMode in [19,20,21,22,23,24,26,52,53,54]
UPGRADE_STUFF_MODES = frozenset({19, 20, 21, 22, 23, 24, 26, 52, 53, 54})
# ObjBase.pas:43 BODYLUCKUNIT = 5000
BODYLUCKUNIT = 5000


@dataclass(slots=True)
class Materials:
    """PrepareWeaponUpgrade 的四个传出参数（ObjNpc.pas:2141）。"""

    updc: int = 0
    upmc: int = 0
    upsc: int = 0
    durapoint: int = 0


def add_body_luck(p, r: float) -> None:
    """原版 ``TCreature.AddBodyLuck``（ObjBase.pas:4019-4032）。

    BodyLuck 与武器 ``lucky``（祝福油）是两套东西：前者来自经验/升级/PK/
    死亡，只用于武器升级成功率与 ``CHECKLUCKYPOINT``，范围 ±25000，
    BodyLuckLevel = Trunc(BodyLuck/5000) 后钳到 [-10, 5]。
    """
    cur = float(getattr(p, "body_luck", 0.0))
    if r > 0 and cur < 5 * BODYLUCKUNIT:
        cur += r
    elif r < 0 and cur > -5 * BODYLUCKUNIT:
        cur += r
    p.body_luck = cur
    p.body_luck_level = max(-10, min(5, int(cur / BODYLUCKUNIT)))


def _template(world, it: dict):
    return world.item_templates.get(int(it.get("index", 0)))


def _log(world, kind: str, p, **fields: Any) -> None:
    """写一条升级流水；无日志器（测试 FakeWorld）或写失败都静默跳过。

    日志绝不能搞停升级流程——批量测试的 FakeWorld 没有 ``upgrade_log``，
    生产里 IO 异常由 ``UpgradeLog`` 内部吞掉，这里只做 duck typing 取用。
    """
    log = getattr(world, "upgrade_log", None)
    if log is None or not getattr(log, "enabled", False):
        return
    try:
        m = getattr(p, "map", None)
        log.event(kind,
                  character_id=int(getattr(p, "id", 0) or 0),
                  character_name=getattr(p, "name", "") or "",
                  map=getattr(m, "name", "") if m is not None else "",
                  **fields)
    except Exception:
        pass


def _is_black_stone(world, it: dict) -> bool:
    t = _template(world, it)
    return t is not None and t.name == BLACK_STONE_NAME


def _jewelry_value(world, it: dict) -> tuple[int, int, int]:
    """ObjNpc.pas:2175-2193：StdMode 24/26 每项 +1，其余直接取 LoByte+HiByte。"""
    t = _template(world, it)
    if t is None:
        return 0, 0, 0
    d, s, m = t.dcMin + t.dcMax, t.scMin + t.scMax, t.mcMin + t.mcMax
    if t.stdMode in (24, 26):
        d, s, m = d + 1, s + 1, m + 1
    return d, s, m


def scan_materials(world, p, detail: dict | None = None) -> Materials:
    """``PrepareWeaponUpgrade``（ObjNpc.pas:2148-2249）：统计并**消耗**背包材料。

    黑铁矿按 ``Round(纯度/1000)`` 记点（只取纯度最高的前 5 块）；首饰取
    DC/SC/MC 之和的前两大，按 ``top + top div 5 + second div 3`` 折算。
    两类材料全部从背包删除（原版 RM_DELITEMS），无论升级成败都不退还。

    ``detail`` 可选：填入黑铁纯度列表、首饰名列表等流水日志用的原始明细。
    """
    purities: list[int] = []
    tops = [[0, 0] for _ in range(3)]   # DC / SC / MC 的前两大
    used: list[dict] = []
    if detail is not None:
        detail.setdefault("black_stones", [])
        detail.setdefault("jewelry", [])
    for it in list(p.bag):
        if _is_black_stone(world, it):
            dura = int(it.get("durability", 0) or 0)
            purities.append(delphi_round(dura / 1000))
            if detail is not None:
                detail["black_stones"].append(dura)
            used.append(it)
            continue
        t = _template(world, it)
        if t is not None and t.stdMode in UPGRADE_STUFF_MODES:
            for slot, value in zip(tops, _jewelry_value(world, it)):
                if value > slot[0]:
                    slot[1], slot[0] = slot[0], value
                elif value > slot[1]:
                    slot[1] = value
            if detail is not None:
                detail["jewelry"].append(t.name)
            used.append(it)

    for it in used:
        if it in p.bag:
            p.bag.remove(it)
        p.clear_quick_ref(int(it.get("makeIndex", 0)))

    purities.sort(reverse=True)
    count = len(purities)
    if count == 0:                       # 实际上提交前已挡住，留个兜底
        return Materials()
    durasum = sum(purities[:5])
    n = min(5, count)
    durapoint = delphi_round(n + (durasum / count) / 5 * n)

    def adc(slot: list[int]) -> int:
        return slot[0] + slot[0] // 5 + slot[1] // 3

    return Materials(adc(tops[0]), adc(tops[2]), adc(tops[1]), durapoint)


def submit_upgrade(world, p) -> str:
    """``@upgradenow``：收武器、扣手续费与材料、排进 1 小时队列。

    返回 ``ok`` / ``ing`` / ``fail``，与 ``~@upgradenow_*`` 三个脚本标签一一对应。
    原版顺序（:2255-2311）：排队查重 → 有武器 → 金币够 → 包里有黑铁矿 →
    扣钱 → 摘武器 → 扫材料 → 记 ``readydate``。
    """
    if getattr(p, "upgrade_item", None) is not None:
        return "ing"
    weapon = p.equipment[U_WEAPON] if U_WEAPON < len(p.equipment) else None
    if weapon is None:
        return "fail"
    if p.gold < UPGRADE_FEE:
        return "fail"
    if not any(_is_black_stone(world, it) for it in p.bag):
        return "fail"

    t = _template(world, weapon)
    p.gold -= UPGRADE_FEE
    item = dict(weapon)
    p.equipment[U_WEAPON] = None
    p.clear_quick_ref(int(item.get("makeIndex", 0)))
    detail: dict[str, Any] = {}
    mats = scan_materials(world, p, detail)
    p.upgrade_item = item
    p.upgrade_ready_at = now_ms() + UPGRADE_WAIT_MS
    p.upgrade_materials = {"updc": mats.updc, "upmc": mats.upmc,
                           "upsc": mats.upsc, "durapoint": mats.durapoint}
    p.recompute(world)
    world.send_stats(p)
    world.send_bag_update(p)
    _log(world, "submit", p,
         weapon_make_index=int(item.get("makeIndex", 0) or 0),
         weapon_name=t.name if t else "?",
         weapon_dura_max=int(item.get("durabilityMax", 0) or 0),
         fee=UPGRADE_FEE,
         black_stones=detail.get("black_stones", []),
         jewelry=detail.get("jewelry", []),
         updc=mats.updc, upmc=mats.upmc, upsc=mats.upsc,
         durapoint=mats.durapoint, ready_at=p.upgrade_ready_at)
    return "ok"


def _apply_dura(item: dict, point: int, rng) -> None:
    """取回时的持久变化（ObjNpc.pas:2341-2364），按``durapoint``分三段。"""
    dura_max = int(item.get("durabilityMax", 0) or 0)
    dura = int(item.get("durability", 0) or 0)
    if 0 <= point <= 8:
        # n := Max(3000, DuraMax div 2) 在源码里算了但没用，照抄时不引入。
        dura_max = dura_max - 3000 if dura_max > 3000 else dura_max // 2
        dura = min(dura, dura_max)
    elif 9 <= point <= 15:
        if rng.randrange(point) < 6:
            dura_max -= 1000
    elif point >= 18:
        r = rng.randrange(point - 18) if point > 18 else 0
        if 1 <= r <= 4:
            dura_max += 1000
        elif 5 <= r <= 7:
            dura_max += 2000
        elif r >= 8:
            dura_max += 4000
    item["durabilityMax"] = max(0, dura_max)
    item["durability"] = max(0, min(dura, dura_max))


def roll_upgrade(item: dict, mats: Materials, luck: int, rng,
                 detail: dict | None = None) -> None:
    """写 ``Desc[10]``（ObjNpc.pas:2366-2406），成功与否留给首次命中鉴定。

    ``detail`` 可选：填入每分支的成功率/掷点/结果，供流水日志回放分析。
    """
    updc, upmc, upsc = mats.updc, mats.upmc, mats.upsc
    bless = int(item.get("upBless", 0) or 0)
    curse = int(item.get("upCurse", 0) or 0)
    # 三项全等时源码掷 rand，但三个 if 的条件同时成立，最后一个分支覆盖前两个；
    # 保持「每个分支各掷一次 Random(100)」的原版行为。
    ties = rng.randrange(3) if updc == upmc == upsc else -1
    if detail is not None:
        detail["bless"] = bless
        detail["curse"] = curse
        detail["body_luck_level"] = luck
        detail["ties"] = ties
        detail["branches"] = []

    def one_branch(label: str, value: int, base: int) -> None:
        per = min(85, 10 + min(11, value) * 7 + bless - curse + luck)
        roll = rng.randrange(100)
        ok = roll < per
        code = 1
        if ok:
            code = base
            if per > 63 and rng.randrange(30) == 0:
                code += 1
            if per > 79 and rng.randrange(200) == 0:
                code += 1
            item["pending"] = code
        else:
            item["pending"] = 1
        if detail is not None:
            detail["branches"].append({"attr": label, "value": value,
                                       "per": per, "roll": roll,
                                       "success": bool(ok), "code": code})

    if (updc >= upmc and updc >= upsc) or ties == 0:
        one_branch("dc", updc, 10)
    if (upmc >= updc and upmc >= upsc) or ties == 1:
        one_branch("mc", upmc, 20)
    if (upsc >= upmc and upsc >= updc) or ties == 2:
        one_branch("sc", upsc, 30)


def get_back_upgrade(world, p, rng=None) -> str:
    """``@getbackupgnow``：满 1 小时后取回并掷点。

    返回 ``ok`` / ``ing`` / ``fail`` / ``full``；``full`` 对应原版
    ``CanAddItem`` 失败时的系统提示 + ``@exit``。
    """
    rng = rng or random
    if len(p.bag) >= BAG_SIZE:
        return "full"
    item = getattr(p, "upgrade_item", None)
    if item is None:
        return "fail"
    if now_ms() < int(getattr(p, "upgrade_ready_at", 0)) and not getattr(p, "is_gm", False):
        return "ing"

    mats = getattr(p, "upgrade_materials", None) or {}
    dura_before = int(item.get("durabilityMax", 0) or 0)
    _apply_dura(item, int(mats.get("durapoint", 0)), rng)
    roll_detail: dict[str, Any] = {}
    roll_upgrade(item, Materials(int(mats.get("updc", 0)), int(mats.get("upmc", 0)),
                                 int(mats.get("upsc", 0)), int(mats.get("durapoint", 0))),
                 int(getattr(p, "body_luck_level", 0)), rng, roll_detail)
    p.bag.append(item)
    p.upgrade_item = None
    p.upgrade_ready_at = 0
    p.upgrade_materials = {}
    world.send_bag_update(p)
    _log(world, "getback", p,
         weapon_make_index=int(item.get("makeIndex", 0) or 0),
         dura_max_before=dura_before,
         dura_max_after=int(item.get("durabilityMax", 0) or 0),
         durapoint=int(mats.get("durapoint", 0) or 0),
         pending=int(item.get("pending", 0) or 0),
         **roll_detail)
    return "ok"


def identify_on_hit(world, p) -> None:
    """``HitHit`` 开头的 ``CheckWeaponUpgradeResult``（ObjBase.pas:5563-5601）。

    已鉴定加点合计 < 20 才接受升级结果；``pending=1`` 或加点已满 20 则碎武器。
    无论成败都清 ``pending``，所以同一把武器只鉴定一次。
    """
    weapon = p.equipment[U_WEAPON] if U_WEAPON < len(p.equipment) else None
    if weapon is None:
        return
    code = int(weapon.get("pending", 0) or 0)
    if code == 0:
        return
    total = sum(int(weapon.get(k, 0) or 0) for k in ("upDc", "upMc", "upSc"))
    broken = total >= 20
    gained = 0
    if not broken:
        if 10 <= code <= 13:
            gained = code - 9
            weapon["upDc"] = int(weapon.get("upDc", 0) or 0) + gained
        elif 20 <= code <= 23:
            gained = code - 19
            weapon["upMc"] = int(weapon.get("upMc", 0) or 0) + gained
        elif 30 <= code <= 33:
            gained = code - 29
            weapon["upSc"] = int(weapon.get("upSc", 0) or 0) + gained
        elif code == 1:
            broken = True
    weapon["pending"] = 0
    t = _template(world, weapon)
    _log(world, "identify", p,
         weapon_make_index=int(weapon.get("makeIndex", 0) or 0),
         weapon_name=t.name if t else "?",
         pending=code,
         result="broken" if broken else "upgraded",
         reason="code1" if (broken and code == 1) else
                ("cap20" if broken else "ok"),
         gained=gained,
         up_dc=int(weapon.get("upDc", 0) or 0),
         up_mc=int(weapon.get("upMc", 0) or 0),
         up_sc=int(weapon.get("upSc", 0) or 0),
         total_before=total)
    if broken:
        p.equipment[U_WEAPON] = None
        p.clear_quick_ref(int(weapon.get("makeIndex", 0)))
        world.send_system(p, "您的武器已经碎裂。")
        report = getattr(world, "_report_item_break", None)
        if callable(report):
            report(p, U_WEAPON, weapon)
    else:
        world.send_system(p, "您的武器已经升级了。")
        p.recompute(world)
        world.send_stats(p)
    world.send_bag_update(p)


def curse_weapon(world, p) -> None:
    """``MakeWeaponUnlock``（ObjBase.pas:4988-5004）：先消祝福，再累加诅咒。"""
    weapon = p.equipment[U_WEAPON] if U_WEAPON < len(p.equipment) else None
    if weapon is None:
        return
    bless = int(weapon.get("upBless", 0) or 0)
    curse = int(weapon.get("upCurse", 0) or 0)
    if bless > 0:
        weapon["upBless"] = bless - 1
    elif curse < 10:
        weapon["upCurse"] = curse + 1
    world.send_system(p, "您的武器被诅咒了。")

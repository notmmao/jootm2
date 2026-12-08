#!/usr/bin/env python3
"""外服入侵 mod 回归（Python 3.10，离线、不改线上）。

运行: D:/Python310/python.exe scripts/test_mod_invasion.py

覆盖：配置解析（装备/药水/据点/禁区/台词）、bot 动态生成与清场、主动寻人、
有限药与药尽撤退、5 分钟躺尸与据点复活补药、全服击杀播报与积分、GM、
通用事件通道、JSONL 日志与 IO 异常降级。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pyserver.world import Player, now_ms  # noqa: E402
from test_autopilot import FakeSession, login, make_service  # noqa: E402

PASS = 0
FAIL = 0
TOTAL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


def load_invasion(tag: str):
    path = ROOT / "mods" / "foreign-invasion" / "logic" / "invasion.py"
    name = f"invasion_test_{tag}_{TOTAL}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


BASE_SCHEDULE = """\
enabled=1
days=6,7
start=20:00
end=20:30
guild=光头帮
notice=1
noticeLeadMinutes=5
countdown=1
countdownSeconds=60
bgm=
sfx=100
announceKill=1
scoreNormal=1
scoreBoss=5
log=0
"""

BASE_INVADERS = """\
equipment=罗刹,重盔甲(男)
potions=强效金创药*6
boss=1
bossName=光头帮主
bossLevel=32
bossEquipment=炼狱,重盔甲(男)
bossPotions=强效金创药*10
spawnAnchor=0 250 650 6 1
spawnAnchor=0 620 600 6 1
reviveDelayMs=120000
respawnRadius=12
detectRange=8
wanderRadius=10
potionHp=0.45
sanctuary=0 289 618 12
line.spot=发现 {name}
line.kill={name} 躺下了
line.dead=被 {name} 击倒
line.respawn=又回来了
"""


def write_cfg(tmp: Path, schedule: str = BASE_SCHEDULE,
              invaders: str = BASE_INVADERS) -> Path:
    (tmp / "config").mkdir(parents=True, exist_ok=True)
    (tmp / "config" / "schedule.txt").write_text(schedule, encoding="utf-8")
    (tmp / "config" / "invaders.txt").write_text(invaders, encoding="utf-8")
    return tmp / "config"


def potion_count(p: Player, name: str = "强效金创药") -> int:
    return sum(1 for it in p.bag if isinstance(it, dict)
               and str(it.get("name", "")) == name)


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    cfg, db, _db_path, srv = make_service()
    tmp = Path(tempfile.mkdtemp())
    mod = load_invasion("main")
    inv = mod.Invasion(srv, write_cfg(tmp))
    events: list[dict] = []
    orig_broadcast = srv.world.broadcast_all
    orig_around = srv.world.broadcast_around

    def capture(msg: dict, *args, **kwargs):
        events.append(msg)
        return orig_broadcast(msg, *args, **kwargs)

    def capture_around(game_map, msg: dict, *args, **kwargs):
        events.append(msg)
        return orig_around(game_map, msg, *args, **kwargs)

    srv.world.broadcast_all = capture
    srv.world.broadcast_around = capture_around
    try:
        print("\n=== 1. 配置解析 ===")
        check("装备与药水可配", inv.inv["equipment"] == ["罗刹", "重盔甲(男)"]
              and inv.inv["potions"] == [["强效金创药", 6]], str(inv.inv["potions"]))
        check("据点解析含人数", len(inv.inv["anchors"]) == 2
              and inv.inv["anchors"][0]["count"] == 1)
        check("禁区解析", inv.inv["sanctuary"] == [{"map": "0", "x": 289, "y": 618, "r": 12}])
        check("台词按事件分组", inv.inv["lines"]["spot"] == ["发现 {name}"])
        check("活动怪联动默认关闭", inv.inv["priority_event_tag"] == "",
              str(inv.inv.get("priority_event_tag")))
        # 自定义 priorityEventTag 必须透传到 bot 配置，且 eventFight 台词分组可选。
        tagged = load_invasion("taggedcfg")
        tagged_inv = tagged.Invasion(srv, write_cfg(
            tmp / "tagged",
            BASE_SCHEDULE,
            BASE_INVADERS.replace("sanctuary=0 289 618 12",
                                  "sanctuary=0 289 618 12\npriorityEventTag=monster-siege\n"
                                  "line.eventFight=先办了{name}")))
        check("priorityEventTag 解析", tagged_inv.inv["priority_event_tag"] == "monster-siege")
        check("eventFight 台词分组", tagged_inv.inv["lines"].get("eventFight") == ["先办了{name}"])
        bot_cfg = tagged_inv._bot_cfg("光头帮单测", tagged_inv.inv["anchors"][0],
                                      boss=False, idx=0)
        check("priorityEventTag 透传 bot cfg",
              bot_cfg.get("priorityEventTag") == "monster-siege"
              and bot_cfg["lines"].get("eventFight") == ["先办了{name}"],
              str(bot_cfg.get("priorityEventTag")))
        check("默认药不是小量",
              "强效金创药" in (ROOT / "mods" / "foreign-invasion" / "config"
                             / "invaders.txt").read_text(encoding="utf-8"))

        bad = load_invasion("badcfg")
        bad_inv = bad.Invasion(srv, write_cfg(
            tmp / "bad",
            BASE_SCHEDULE.replace("days=6,7", "days=9,0").replace("scoreNormal=1", "scoreNormal=abc"),
            BASE_INVADERS.replace("potions=强效金创药*6", "potions=坏药*-3")))
        check("坏天数/积分/药量回落", bad_inv.cfg["days"] == (6, 7)
              and bad_inv.cfg["score_normal"] == 1 and bad_inv.inv["potions"] == [["强效金创药", 6]],
              f"{bad_inv.cfg['days']} {bad_inv.cfg['score_normal']} {bad_inv.inv['potions']}")

        print("\n=== 2. GM start 生成入侵者 ===")
        s = FakeSession()
        human = login(srv, s, "InvadeHuman")
        inv.on_gm(human, ["入侵", "start"])
        bots = [b for b in srv.bots.all() if b.p.id in inv.spawned_ids]
        check("生成 2 名众 + 1 名帮主", len(bots) == 3, str(len(bots)))
        check("名字唯一且含帮主", len({b.p.name for b in bots}) == 3
              and any(b.p.name == "光头帮主" for b in bots))
        check("全部为 invader 模式且光头", all(b.mode == "invader"
              and b.p.hair == 0 and b.origin == "mod" for b in bots))
        check("帮派字段写入", all(b.p.guild_name == "光头帮" for b in bots))
        normal = next(b for b in bots if b.p.name != "光头帮主")
        check("装备穿在身上", any(isinstance(it, dict) and "重盔" in str(it.get("name", ""))
                             for it in normal.p.equipment))
        check("药在背包且带 6 瓶", potion_count(normal.p) == 6,
              f"bag={potion_count(normal.p)}")
        check("复活延迟配置生效", normal.revive_delay_ms == 120_000)
        check("开始横幅与公告已发", any(m.get("type") == "eventNotice" for m in events)
              and any(m.get("type") == "systemMessage" and "外服帮派" in m.get("text", "")
                      for m in events))
        # 本地 GM 实测发现的核心坑：强制开始后下一拍被排期窗口判定终止。
        inv.on_tick(now_ms() + 1000)
        check("GM 强制开始不被排期窗口终止",
              inv.phase == "running" and inv.forced and len(inv.spawned_ids) == 3,
              f"phase={inv.phase} forced={inv.forced} bots={len(inv.spawned_ids)}")
        before = len(s.messages)
        inv.on_gm(human, ["入侵", "status"])
        check("GM status 有状态回复",
              any("阶段=" in str(m.get("text", "")) for m in s.messages[before:]),
              str(s.messages[before:]))

        print("\n=== 3. 主动寻人 / 禁区 ===")
        human.map = normal.p.map
        human.x, human.y = normal.p.x + 2, normal.p.y
        human.hp = human.max_hp = 300
        now = now_ms()
        normal.last_invader_scan_at = 0
        normal.tick(now)
        check("视野内真人被锁定", normal.invader_target is human,
              str(getattr(normal.invader_target, "name", None)))
        check("发现时喊话", any(m.get("type") == "chat" and "发现" in m.get("text", "")
                              for m in events))
        orig_attack = srv._attack
        attacks: list[dict] = []
        srv._attack = lambda sess, msg: attacks.append(msg)
        try:
            normal.last_invader_attack_at = 0
            normal.tick(now + 100)
            check("进入攻击范围后出刀", any(a.get("targetId") == human.id for a in attacks))
        finally:
            srv._attack = orig_attack
        human.x, human.y = 289, 618            # 复活点禁区
        normal.invader_target = None
        normal.last_invader_scan_at = 0
        normal.tick(now + 1000)
        check("禁区内真人不被锁定", normal.invader_target is None)

        print("\n=== 4. 有限药 / 药尽撤退 ===")
        human.x, human.y = normal.p.x + 2, normal.p.y
        normal.p.hp = int(normal.p.max_hp * 0.2)
        normal.last_invader_potion_at = 0
        before = potion_count(normal.p)
        normal.tick(now + 2000)
        check("低血量喝掉一瓶", potion_count(normal.p) == before - 1,
              f"{before}→{potion_count(normal.p)}")
        used_potions = []
        orig_use = srv._use_item
        srv._use_item = lambda sess, msg: used_potions.append(msg)
        try:
            for it in list(normal.p.bag):
                if str(it.get("name", "")) == "强效金创药":
                    normal.p.bag.remove(it)
            normal.p.hp = int(normal.p.max_hp * 0.2)
            normal.retreat_until = 0
            normal.last_invader_potion_at = 0
            normal.tick(now + 4000)
            check("没药不出刀只撤退", not used_potions and normal.retreat_until > now + 4000,
                  f"retreat={normal.retreat_until}")
        finally:
            srv._use_item = orig_use

        print("\n=== 5. 躺尸 5 分钟与据点复活补药 ===")
        bid = normal.p.id
        srv.world.kill_player(normal.p)
        check("死亡进入躺尸", normal.p.dead and normal.revive_at == 0)
        normal.revive_at = now - 1
        srv.bots.revive(normal.p)
        r = normal.respawn
        check("在据点半径内复活", normal.p.alive and normal.p.map.name == str(r["map"])
              and abs(normal.p.x - int(r["x"])) <= int(r["radius"])
              and abs(normal.p.y - int(r["y"])) <= int(r["radius"]),
              f"({normal.p.x},{normal.p.y})")
        check("复活满血且补满 6 瓶药", normal.p.hp == normal.p.max_hp
              and potion_count(normal.p) == 6, f"hp={normal.p.hp} potions={potion_count(normal.p)}")
        check("@bot reload 不清除 mod bot", bid in {b.p.id for b in srv.bots.all()})
        srv.bots.rebuild()
        check("rebuild 后 mod bot 仍在", bid in {b.p.id for b in srv.bots.all()})

        print("\n=== 6. 击杀归因 / 积分 / 全服播报 ===")
        events.clear()
        boss = next(b for b in bots if b.p.name == "光头帮主")
        # 模拟真实时序：击杀后 bot 已清掉目标锁，只能靠 last_killer_id 归因。
        normal.invader_target = None
        normal.last_invader_attack_at = now_ms()
        srv.world.kill_player(human, normal.p)
        inv._poll_stats(now_ms())
        check("本服阵亡计入", inv.stats["kills"] == 1, str(inv.stats["kills"]))
        check("全服播报带双方名字", any(m.get("type") == "systemMessage"
              and normal.p.name in m.get("text", "") and human.name in m.get("text", "")
              for m in events), str([m.get("text") for m in events if m.get("type") == "systemMessage"]))
        check("被杀时嘲讽", any(m.get("type") == "chat" and human.name in m.get("text", "")
                              for m in events))
        human.map = boss.p.map
        human.x, human.y = boss.p.x + 1, boss.p.y
        human.target_id = boss.p.id
        srv.world.kill_player(boss.p, human)
        inv._poll_stats(now_ms())
        check("入侵者倒地计入", inv.stats["losses"] == 1)
        check("击杀帮主给 5 分", inv.stats["by_player"].get(human.id) == 5,
              str(inv.stats["by_player"]))
        check("参战者已记录", human.id in inv.stats["participants"])

        print("\n=== 7. 倒计时单次广播 ===")
        events.clear()
        inv.phase = "idle"
        inv._seconds_to_start = lambda dt: 30
        inv._prestart(now, datetime.now())
        inv._prestart(now + 100, datetime.now())
        cds = [m for m in events if m.get("type") == "eventCountdown"]
        check("倒计时只发一条", len(cds) == 1 and cds[0].get("seconds") == 30,
              str(cds))

        print("\n=== 8. GM stop 清场与结算 ===")
        inv.phase = "running"          # 上节测倒计时时改过 phase，这里还原
        inv.on_gm(human, ["入侵", "stop"])
        check("所有 bot 被清场", all(b.p.id not in {x.p.id for x in srv.bots.all()}
                                  for b in bots))
        check("结算横幅为 result", any(m.get("type") == "eventNotice"
              and m.get("level") == "result" for m in events))
        check("GM stop 抑制本窗口自动开", inv.suppress and inv.phase == "idle")

        print("\n=== 9. 强制场次自动收场 ===")
        inv.on_gm(human, ["入侵", "start"])
        inv.forced_until = now_ms() - 1
        inv.on_tick(now_ms() + 2000)
        check("GM 强制场次到点自动收场", inv.phase == "idle" and inv.suppress,
              f"phase={inv.phase} suppress={inv.suppress}")

        print("\n=== 10. 日志 IO 降级 ===")
        badlog = mod.InvasionLog(tmp / "bad-dir" / "\x00illegal")
        badlog.event("gm", sub="io-test")
        check("日志 IO 异常被吞掉", not badlog.enabled and badlog.error != "")

        print("\n=== 11. mod 自带音频 URL 下发 ===")
        prefix = "/resources/mods/foreign-invasion/assets/"
        check("合法文件名生成 URL",
              mod._asset_url("invasion-v1.mp3") == prefix + "invasion-v1.mp3")
        check("路径穿越被拒绝", mod._asset_url("../evil.mp3") is None)
        cn_url = mod._asset_url("入侵 预告.mp3")
        check("中文与空格名生成 percent-encoded URL",
              mod._asset_url("a b.mp3") == prefix + "a%20b.mp3"
              and cn_url is not None and cn_url.startswith(prefix)
              and "%20" in cn_url and "%E5%85%A5%E4%BE%B5" in cn_url, str(cn_url))

        audio_cfg = write_cfg(
            tmp / "audio-cfg",
            BASE_SCHEDULE.replace("bgm=\nsfx=100",
                                  "bgm=invasion-v1.mp3\nsfx=alert-v1.mp3"))
        audio_inv = mod.Invasion(srv, audio_cfg)
        check("bgm 文件名被接受", audio_inv.cfg["bgm"] == "invasion-v1.mp3",
              str(audio_inv.cfg["bgm"]))
        check("sfx 文件名被接受", audio_inv.cfg["sfx"] == "alert-v1.mp3",
              str(audio_inv.cfg["sfx"]))
        bad_audio = write_cfg(
            tmp / "bad-audio",
            BASE_SCHEDULE.replace("bgm=\nsfx=100",
                                  "bgm=../evil.mp3\nsfx=a?b.wav"))
        bad_inv = mod.Invasion(srv, bad_audio)
        check("非法音频名回落默认值",
              bad_inv.cfg["bgm"] == "" and bad_inv.cfg["sfx"] == 100,
              str((bad_inv.cfg["bgm"], bad_inv.cfg["sfx"])))

        events.clear()
        audio_inv.phase = "idle"
        audio_inv._seconds_to_start = lambda dt: 30
        audio_inv._prestart(now_ms(), datetime.now())
        cds = [m for m in events if m.get("type") == "eventCountdown"
               and m.get("bgmUrl")]
        check("倒计时下发 bgmUrl 而非编号",
              len(cds) == 1 and cds[0]["bgmUrl"] == prefix + "invasion-v1.mp3",
              str(cds))

        events.clear()
        audio_inv._event_notice("测试", "自带音效", sfx=audio_inv.cfg["sfx"])
        notices = [m for m in events if m.get("type") == "eventNotice"]
        check("公告 sfx 下发音效 URL",
              len(notices) == 1 and notices[0].get("sfx") == prefix + "alert-v1.mp3",
              str(notices))

        events.clear()
        audio_inv._event_bgm(None, mod._asset_url(audio_inv.cfg["bgm"]))
        bgms = [m for m in events if m.get("type") == "eventBgm"]
        check("开战 BGM 带 url 且 key 为空",
              len(bgms) == 1 and bgms[0].get("key") is None
              and bgms[0].get("url") == prefix + "invasion-v1.mp3", str(bgms))

        events.clear()
        audio_inv._event_bgm(None)
        fbs = [m for m in events if m.get("type") == "eventBgm"]
        check("收场回落消息不带 url",
              len(fbs) == 1 and "url" not in fbs[0], str(fbs))

        # 端到端：用户真实文件名（中文+空格+下划线）配进 schedule →
        # eventBgm.url 必须是百分号编码，且 unquote 还原成原文件名。
        real_bgm = "_人类文明的征途将是星辰大海_-_S_T_A_Y_Delta Heavy Tribute__.mp3"
        real_inv = mod.Invasion(srv, write_cfg(
            tmp / "real-bgm",
            BASE_SCHEDULE.replace("bgm=\nsfx=100", "bgm=" + real_bgm + "\nsfx=100")))
        check("真实中文/空格 BGM 名被接受", real_inv.cfg["bgm"] == real_bgm,
              str(real_inv.cfg["bgm"]))
        events.clear()
        real_inv._event_bgm(None, mod._asset_url(real_inv.cfg["bgm"]))
        real_bgs = [m for m in events if m.get("type") == "eventBgm"]
        check("真实文件名下发 encoded url 且 unquote 还原",
              len(real_bgs) == 1
              and real_bgs[0].get("url", "").startswith(prefix)
              and "%20" in real_bgs[0].get("url", "")
              and unquote(real_bgs[0]["url"]) == prefix + real_bgm,
              str(real_bgs))

        events.clear()
        legacy_inv = mod.Invasion(srv, write_cfg(tmp / "legacy-cfg"))
        legacy_inv._event_notice("测试", "编号音效", sfx=100)
        legacy_inv._begin_countdown(now_ms(), 30)
        legacy_inv._event_bgm("field")
        check("旧配置零 URL（向后兼容）",
              all("url" not in m and "bgmUrl" not in m
                  and (m.get("type") != "eventNotice" or m.get("sfx") == 100)
                  for m in events if m.get("type") in
                  ("eventNotice", "eventCountdown", "eventBgm")),
              str(events))

        print("\n=== 9. 活动状态快照：登录恢复 + 指示器（§10.7）===")
        events.clear()
        state_inv = mod.Invasion(srv, write_cfg(tmp / "state-cfg"))
        state_inv.on_gm(human, ["入侵", "start"])
        state_inv.on_tick(now_ms() + 1000)     # 首推 running 快照（签名 None）
        sts_bc = [m for m in events if m.get("type") == "eventStatus"]
        check("running 快照全服广播", any(m.get("phase") == "running"
              and m.get("remaining", 0) > 0 for m in sts_bc), str(sts_bc[:2]))
        s2 = FakeSession()
        login(srv, s2, "InvadeLate")
        sts = [m for m in s2.messages if m.get("type") == "eventStatus"]
        check("活动进行中登录单播恢复", len(sts) == 1
              and sts[0].get("phase") == "running"
              and sts[0].get("remaining", 0) > 0
              and any(d.get("label") == "击倒入侵者"
                      for d in sts[0].get("details", [])),
              str(sts))
        events.clear()
        state_inv.on_tick(now_ms() + 1600)
        check("无变化不重复广播", not any(m.get("type") == "eventStatus"
              for m in events), str(events[:2]))
        events.clear()
        state_inv._stop(now_ms())
        cleared = [m for m in events if m.get("type") == "eventStatus"
                   and m.get("active") is False]
        check("结束注销并广播收态", len(cleared) == 1
              and "foreign-invasion" not in srv.world.event_states, str(cleared))
        s3 = FakeSession()
        login(srv, s3, "InvadeAfter")
        check("结束后登录无 eventStatus",
              not any(m.get("type") == "eventStatus" for m in s3.messages))

    finally:
        srv.world.broadcast_all = orig_broadcast
        srv.world.broadcast_around = orig_around
        db.close()

    print("\n" + "=" * 60)
    fails = [r for r in results if not r[1]]
    print(f"结果: {len(results) - len(fails)} passed, {len(fails)} failed")
    for name, _, detail in fails:
        print(f"  FAIL {name} · {detail}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

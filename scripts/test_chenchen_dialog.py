#!/usr/bin/env python3
"""琛琛（chenchen mod）纯对话 NPC 的离线回归（纯标准库，无需起服务）。

验证：
- 脚本只有对话段，无商品头/能力声明/功能命令（give/map/goto），确为纯聊天 NPC；
- @main 给出 3 个提问按钮（对话框高度有限，开头已交代名字/六岁不再提问）；
- 每个回答段正文 ≤3 行，且都有「再问问/@main」和「离 开/@exit」；
- 玩家点按钮 → 引擎跳到对应段 → 台词命中设定（爸爸=机主每两周回家、
  跳绳+哥哥不下来、穿越不自知等）；
- 6 岁口吻关键特征仍在（自我纠正、数乱、语气词）。

用法：
    python scripts/test_chenchen_dialog.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.gamedata import read_lines  # noqa: E402
from pyserver.npc_script import NpcScript, NpcScriptEngine  # noqa: E402

SCRIPT = (ROOT / "mods" / "chenchen" / "gamedata" / "Mir200" / "Envir"
          / "Market_Def" / "chen_show-0.txt")

PASS = 0
FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}" + (f"  {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f"  {detail}" if detail else ""))


class World:
    item_templates: dict = {}


class Player:
    name = "小测试"
    gold = 0
    equipment: list = []
    upgrade_item = None


def main() -> None:
    lines = read_lines(SCRIPT)
    script = NpcScript.parse(lines)
    engine = NpcScriptEngine(World())
    p = Player()

    print("\n[1] 纯对话：无商店/能力/功能命令")
    check("无商品类型头", not script.item_types, str(script.item_types))
    check("无能力声明", not script.abilities, str(script.abilities))
    check("无 goods 货物表", not script.goods_rows())
    all_text = "\n".join(
        getattr(st, "text", "") or ""
        for sec in script.sections.values() for st in sec.stmts)
    low = all_text.lower()
    check("无 give 命令", "give " not in low and "\ngive" not in low)
    check("无 map 传送命令", "map " not in low and "\nmap" not in low)
    check("无 goto 命令", "goto " not in low)

    print("\n[2] 段落齐全 + 按钮结构（对话框高度有限）")
    want = {"main", "what", "dad", "from"}
    check("四个对话段齐全", set(script.sections) == want, str(sorted(script.sections)))
    main_txt = script.section("main").stmts[0].text
    for kw in ("你在这里干什么？", "你爸爸是谁？", "你从哪里来的？", "离 开"):
        check(f"主界面按钮「{kw}」", f"<{kw}/@" in main_txt)
    asks = [ln for ln in main_txt.split("\\")
            if "<" in ln and "/@" in ln and "@exit" not in ln]
    check("主界面提问按钮不超过 3 个", len(asks) <= 3, str(len(asks)))
    for gone in ("你叫什么名字？", "你几岁啦？", "你喜欢什么？"):
        check(f"已删重复提问「{gone}」", f"<{gone}/@" not in main_txt)

    def body_lines(label: str) -> list[str]:
        txt = script.section(label).stmts[0].text
        return [ln.strip() for ln in txt.split("\\")
                if ln.strip() and "<" not in ln]

    check("@main 正文不超过 4 行", len(body_lines("main")) <= 4,
          str(len(body_lines("main"))))
    for label in want - {"main"}:
        txt = script.section(label).stmts[0].text
        check(f"@{label} 有返回主界面按钮", "<再问问/@main>" in txt)
        check(f"@{label} 有离开按钮", "<离 开/@exit>" in txt)
        n = len(body_lines(label))
        check(f"@{label} 正文不超过 3 行", n <= 3, str(n))

    print("\n[3] 引擎执行：点按钮跳到对应段、台词命中设定")
    cases = {
        "what": ["我在这里跳绳", "拍球", "哥哥不下来跟我一起跳"],
        "dad": ["服务器", "机主", "每两个星期才回来一次"],
        "from": ["好亮好亮", "顶着一把刀", "到这里了"],
    }
    for label, keywords in cases.items():
        r = engine.execute_script(p, None, script, label)
        say = r.say_text or ""
        miss = [k for k in keywords if k not in say]
        check(f"@{label} 台词命中", not miss, f"缺 {miss}" if miss else "")
        check(f"@{label} 保留返回按钮", "<再问问/@main>" in say)

    print("\n[4] 6 岁口吻特征")
    main_r = engine.execute_script(p, None, script, "main")
    check("开场自我纠正（六岁→快六岁）",
          "六岁" in main_r.say_text and "不对" in main_r.say_text)
    what_r = engine.execute_script(p, None, script, "what")
    check("数乱了", "数乱" in what_r.say_text)
    check("语气词/天真表达", "呀" in what_r.say_text or "哎呀" in what_r.say_text)

    print(f"\n结果: {PASS} PASS / {FAIL} FAIL")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()

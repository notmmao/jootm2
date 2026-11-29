# -*- coding: utf-8 -*-
"""0版精英怪掉落表×10爆率烘焙工具。

把 MonItems/<0版怪>.txt 的概率行按 rareMob.dropMult（默认10倍）改写：
  1/500 大手镯  ->  1/50  大手镯
  1/3   金币 200 ->  1/1  金币 200  (n>1 时也除, 如 2/7 -> 2/1, 即 2倍概率)
分母/分子不会小于 1；数量列与注释行原样保留。

用途：数据层直接烘焙（前端 wiki/掉落查询与游戏内一致），
代码层 rareMob.dropMult 保持 1.0，避免双重加成。
节假日动态加成仍走 GM @稀有爆率（判定时乘）。

用法：
  D:/Python310/python.exe scripts/bake_rare_mob_drops.py            # 预览
  D:/Python310/python.exe scripts/bake_rare_mob_drops.py --write    # 写入
"""
import sys
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENVIR = ROOT / "gamedata" / "Mir200" / "Envir"

# 本次只烘焙「已从 high_drop 黑名单移出」的 8 只（用户 2026-11-27 指示）。
# 其余 5 只（白野猪/红野猪0/黑野猪0/黑锷蜘蛛0/黑色恶蛆0）仍在黑名单，
# 加载期由 content_filter 换基线表，烘焙它们会被覆盖、无意义。
# 程序侧零改动原则：rare_mob.py 模块已删，映射直接写在本脚本内。
BAKE_MAP = {
    "骷髅0": "骷髅",
    "骷髅战士0": "骷髅战士",
    "掷斧骷髅0": "掷斧骷髅",
    # 僵尸系按数字对应（用户 2026-11-27 修正：僵尸10→僵尸1、僵尸20→僵尸2…，
    # 初版遗留的错误映射「全对僵尸1」已纠正）。
    "僵尸10": "僵尸1", "僵尸20": "僵尸2", "僵尸30": "僵尸3",
    "僵尸40": "僵尸4", "僵尸50": "僵尸5",
    # 沃玛 0 版系（用户 2026-11-29 明确「保持 10 倍普通爆率规则」）：此前是本服
    # 自定义高爆表（装备 1/8、药水 1/2），远超 10 倍，已改为普通表 ×10 烘焙。
    "沃玛战士0": "沃玛战士", "沃玛勇士0": "沃玛勇士",
    "沃玛战将0": "沃玛战将", "火焰沃玛0": "火焰沃玛",
    "山洞蝙蝠0": "山洞蝙蝠",
}
# 注意：本脚本假设 0 版文件当前是「普通表基线」；已烘焙过的表直接 --write
# 会再除一次（变 100 倍）。重烘前必须先把普通表内容复制回 0 版文件。

MULT = 10  # 烘焙倍率；改这里（配合先恢复基线表）重烘即可

LINE_RE = re.compile(r"^(\s*)(\d+)\s*/\s*(\d+)(\s+)(\S+)(.*)$")


def bake_line(line: str) -> str:
    m = LINE_RE.match(line)
    if not m:
        return line  # 注释/空行/格式不符，原样
    indent, n, den, gap, item, tail = m.groups()
    n, den = int(n), int(den)
    # 等效概率 n/den × MULT，保持 n 固定、除分母（原版习惯 n=1）
    new_den = max(1, den // MULT)
    return f"{indent}{n}/{new_den}{gap}{item}{tail}"


def bake_file(path: Path) -> tuple[str, int]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines(keepends=True)
    changed = 0
    out = []
    for line in lines:
        new = bake_line(line.rstrip("\r\n"))
        if new != line.rstrip("\r\n"):
            changed += 1
        eol = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
        out.append(new + eol)
    return "".join(out), changed


def main() -> None:
    write = "--write" in sys.argv
    total = 0
    for rare, base in BAKE_MAP.items():
        p = ENVIR / "MonItems" / f"{rare}.txt"
        if not p.is_file():
            print(f"[跳过] {rare}: 无掉落表")
            continue
        new_text, changed = bake_file(p)
        if write and changed:
            p.write_text(new_text, encoding="utf-8", newline="")
        total += changed
        tag = "写入" if write else "预览"
        print(f"[{tag}] {rare} ← 基线{base}: {changed} 行概率÷{MULT}")
    print(f"\n共 {total} 行" + ("已写入" if write else "（预览，加 --write 生效）"))


if __name__ == "__main__":
    main()

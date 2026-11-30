#!/usr/bin/env python3
"""从阿里云（或其他部署点）拉取离线修炼日志到本地，供 afk_log_report.py 分析。

用途（用户 2026-11-30 要求「写个脚本拉取阿里云相关日志，便于自己拉取和观测」）：
线上日志在服务器 /root/jootm2/data/afk-logs/，本脚本按角色名/日期筛选后
scp 回本地 data/afk-analysis/（gitignored），不碰本地 data/afk-logs/。

用法（务必 3.10；依赖系统 ssh/scp，需已配好免密登录）：
    D:/Python310/python.exe scripts/fetch_afk_logs.py --list              # 只列远端日志
    D:/Python310/python.exe scripts/fetch_afk_logs.py 测试1               # 拉该角色最近 3 天
    D:/Python310/python.exe scripts/fetch_afk_logs.py 测试1 --days 7 --report
    D:/Python310/python.exe scripts/fetch_afk_logs.py --day 2026-11-29    # 某天全部角色
    D:/Python310/python.exe scripts/fetch_afk_logs.py 测试1 --host ota@gp-bench-3.hil --remote-dir '~/jootm2/data/afk-logs'

零第三方依赖；只读远端日志，不改服务器任何数据。
"""
from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HOST = "root@aliyun.notmmao.com"
DEFAULT_REMOTE_DIR = "/root/jootm2/data/afk-logs"
DEFAULT_OUT = ROOT / "data" / "afk-analysis"


def ssh_run(host: str, cmd: str) -> str:
    r = subprocess.run(["ssh", host, cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"ssh 失败（{r.returncode}）：{r.stderr.strip()}")
    return r.stdout


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("name", nargs="?", default="", help="角色名（模糊匹配文件名）")
    ap.add_argument("--days", type=int, default=3, help="拉最近 N 天（含今天，默认 3）")
    ap.add_argument("--day", default="", help="只拉某个日期 YYYY-MM-DD（优先于 --days）")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="本地落盘目录")
    ap.add_argument("--list", action="store_true", help="只列远端全部日志，不拉取")
    ap.add_argument("--report", action="store_true",
                    help="拉完顺手跑 afk_log_report.py 出报告")
    args = ap.parse_args()

    try:
        listing = ssh_run(args.host, f"ls -1 '{args.remote_dir}'")
    except (RuntimeError, subprocess.TimeoutExpired, FileNotFoundError) as e:
        print(f"无法列出远端日志：{e}")
        return 1
    files = [ln.strip() for ln in listing.splitlines() if ln.strip().endswith(".jsonl")]

    if args.list:
        print(f"{args.host}:{args.remote_dir} 共 {len(files)} 个日志：")
        for f in files:
            print(f"  {f}")
        return 0

    if args.day:
        days = {args.day}
    else:
        today = datetime.date.today()
        days = {(today - datetime.timedelta(days=i)).isoformat()
                for i in range(max(1, args.days))}
    picked = [f for f in files
              if f.split("_", 1)[0] in days and (not args.name or args.name in f)]
    if not picked:
        print(f"没有匹配的日志（角色={args.name or '全部'} 日期={sorted(days)}）。"
              f"用 --list 看远端有什么。")
        return 1

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    srcs = [f"{args.host}:{args.remote_dir}/{f}" for f in picked]
    print(f"拉取 {len(picked)} 个文件 → {out}")
    r = subprocess.run(["scp", *srcs, str(out)], timeout=300)
    if r.returncode != 0:
        print(f"scp 失败（{r.returncode}）")
        return 1
    for f in picked:
        p = out / f
        print(f"  {f}  {p.stat().st_size if p.exists() else '?'} 字节")

    if args.report:
        cmd = [sys.executable, str(ROOT / "scripts" / "afk_log_report.py"),
               "--dir", str(out)]
        if args.name:
            cmd += ["--name", args.name]
        if args.day:
            cmd += ["--day", args.day]
        return subprocess.run(cmd).returncode
    print("分析：D:/Python310/python.exe scripts/afk_log_report.py "
          f"--dir {out}" + (f" --name {args.name}" if args.name else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
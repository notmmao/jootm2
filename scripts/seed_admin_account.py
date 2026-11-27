#!/usr/bin/env python3
"""创建管理员账号 2016 并建一个按 tpl 模板「40 级战士」配装的角色（幂等）。

账号名 2016 需同时出现在 pyserver/config.py 的 GM_ACCOUNTS 白名单里才有
GM @命令 权限（登录时按账号名判定，service.py，非数据库字段）。

角色与 scripts/seed_template_chars.py 的 模板战士40 完全同口径：
直接复用其 GEAR[0][40] / DRUGS / skills_for / make_rec（井中月+重盔甲+
圣战盔+绿项链+骑士手镯+龙之戒，战士全量技能按 Magic.csv needL1 过滤）。

用法:
    python scripts/seed_admin_account.py            # 写入 config 指向的库
    python scripts/seed_admin_account.py --db PATH  # 指定库（容器内默认 /app/data/jootm2.db）
    python scripts/seed_admin_account.py --check    # 只检查不写
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load as load_config  # noqa: E402
from pyserver.db import Database, new_salt, hash_password  # noqa: E402
from pyserver.world import GameWorld  # noqa: E402
# 复用模板角色生成逻辑（40级战士 = GEAR[0][40]）
from seed_template_chars import make_rec  # noqa: E402
from pyserver.config import GM_ACCOUNTS  # noqa: E402

ADMIN_ACCOUNT = "2016"
ADMIN_PASSWORD = "2016"   # 4 位，满足登录框 4~10 位限制
ADMIN_CHAR = "GM战士40"   # 角色名（SelectCharScene maxLength=14，库内 UNIQUE）


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查，不写入")
    ap.add_argument("--db", default="", help="指定 db 路径（默认 config 的 db）")
    args = ap.parse_args()

    cfg = load_config()
    db_path = Path(args.db) if args.db else cfg.db_file
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    world = GameWorld(cfg, db)

    print(f"库: {db_path}")
    print(f"GM 白名单（代码常量 config.GM_ACCOUNTS）: {sorted(GM_ACCOUNTS)}")
    if ADMIN_ACCOUNT not in GM_ACCOUNTS:
        print(f"!! 警告：GM_ACCOUNTS 不含 {ADMIN_ACCOUNT}，该账号登录后将没有 GM 权限")

    # ---- 账号：不存在则注册；存在则幂等重置密码 ----
    acc = db.find_account(ADMIN_ACCOUNT)
    if acc is None:
        if args.check:
            print(f"[check] 将创建账号 {ADMIN_ACCOUNT}")
            acc_id = 0
        else:
            acc = db.register(ADMIN_ACCOUNT, ADMIN_PASSWORD)
            acc_id = acc.id
            print(f"✓ 创建账号 {ADMIN_ACCOUNT} / {ADMIN_PASSWORD} (id={acc_id})")
    else:
        acc_id = acc.id
        if not args.check:
            salt, now = new_salt(), int(time_millis())
            with db.conn:
                db.conn.execute(
                    "UPDATE accounts SET password_hash = ?, salt = ?, last_login = ?"
                    " WHERE id = ?",
                    (hash_password(salt, ADMIN_PASSWORD), salt, now, acc_id))
        print(f"账号已存在 (id={acc_id})，{'[check] ' if args.check else ''}重置密码为 {ADMIN_PASSWORD}")

    # ---- 角色：按 tpl 40 级战士模板 ----
    exist = db.find_character(ADMIN_CHAR)
    if exist is not None:
        if not args.check:
            db.conn.execute("DELETE FROM characters WHERE id = ?", (exist["id"],))
            db.conn.commit()
        print(f"角色 {ADMIN_CHAR} 已存在，{'[check] 将' if args.check else '删旧'}重建")
    rec, missing = make_rec(world, acc_id, ADMIN_CHAR, 0, 0, 40)  # job=0 战士
    if not args.check:
        db.insert_character(rec)
        cid = db.find_character(ADMIN_CHAR)["id"]
        db.ensure_afk_row(cid, gift_minutes=240)
        print(f"✓ 建角色 {ADMIN_CHAR} Lv40 战士 (id={cid})")

    nskill = len(json.loads(rec["skills"]))
    worn = [it for it in rec["items"] if it["slot"] >= 0]
    print(f"  Lv40 战士  HP{rec['hp']} MP{rec['mp']} 金币{rec['gold']}")
    print(f"  穿戴 {len(worn)} 件  技能 {nskill} 门  "
          f"背包药水 {sum(1 for it in rec['items'] if it['slot'] < 0)}")
    if missing:
        print(f"  缺（StdItems 无或 needLevel 超）: {','.join(missing)}")
    if args.check:
        print("（--check 未写入）")
    else:
        print("完成。登录 2016/2016 即可（角色不在线时登录生效）。")
    db.conn.close()


def time_millis() -> int:
    import time
    return int(time.time() * 1000)


if __name__ == "__main__":
    main()

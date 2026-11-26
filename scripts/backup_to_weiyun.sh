#!/usr/bin/env bash
# jootm2 游戏运行必备素材 → 微云备份（详见 CLAUDE.md「微云备份同步」一节）。
# 用法：bash scripts/backup_to_weiyun.sh [--skip-resources]
#   --skip-resources  只重打并上传小配置包 + 角色库（resources 素材很少变时用）
# 依赖：在 WorkBuddy 会话内运行（weiyun_backup.py 需 CODEBUDDY_MCP_CONFIG 注入的
#   connector-proxy 端点鉴权），微云连接器已授权。
set -euo pipefail
cd "$(dirname "$0")/.."

PY="D:/Python310/python.exe"
DEST="${WEIYUN_JOOTM2_PDIR:-9592d200394fe0d0b3f056d2132179d9}"   # /游戏/传奇/jootm2/
SHA="$(git rev-parse --short HEAD)"
BK="../jootm2-backup"
mkdir -p "$BK"

echo "[pack] commit 基线 = $SHA"

if [[ "${1:-}" != "--skip-resources" ]]; then
  # 素材包：不压缩（WIL/PNG 已是压缩数据）；*.map.bak 副本不入包。
  # resources/Map 是服务端地图与前端素材共同来源，随本包走；
  # gamedata/Mir200/Map 是指向它的 junction，不入 gamedata 包。
  tar --exclude='*.map.bak' -cf "$BK/jootm2-resources_$SHA.tar" resources
fi

# 服务端配置文本（排除 GuildBase——那是 Java 时代运行时行会数据，行会现走 data/guilds）
tar --exclude='gamedata/Mir200/Envir/GuildBase' \
    -czf "$BK/jootm2-gamedata_$SHA.tar.gz" gamedata/Mir200/Notice gamedata/Mir200/Envir

# 角色库：WAL 模式，必须用 SQLite backup() API 做一致性快照
"$PY" - <<'EOF'
import sqlite3, os
s = sqlite3.connect("data/jootm2.db")
d = sqlite3.connect("data/_backup_snapshot.db")
s.backup(d); d.close(); s.close()
EOF
tar -czf "$BK/jootm2-data-core_$SHA.tar.gz" \
    data/_backup_snapshot.db data/afk-logs data/guilds data/pyserver_guilds
rm -f data/_backup_snapshot.db

# README（解包说明）
cat > "$BK/README.md" <<EOF
# jootm2 微云备份包（commit $SHA）

解包顺序与坑详见仓库 CLAUDE.md「微云备份同步」一节，要点：
- resources_*.tar 解到仓库根；gamedata_*.tar.gz 解到仓库根（勿覆盖 Map junction）；
- data-core 包解出 data/_backup_snapshot.db 后须改名 data/jootm2.db 并删 -wal/-shm；
- 恢复前先停服并备份现库。
EOF

FILES=()
[[ "${1:-}" != "--skip-resources" ]] && FILES+=("$BK/jootm2-resources_$SHA.tar")
FILES+=("$BK/jootm2-gamedata_$SHA.tar.gz" "$BK/jootm2-data-core_$SHA.tar.gz" "$BK/README.md")

echo "[upload] ${FILES[*]}"
"$PY" scripts/weiyun_backup.py "$DEST" "${FILES[@]}"

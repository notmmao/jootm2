#!/usr/bin/env bash
# 一键发布 wiki（传奇数据库静态站）到 list2/mir2-wiki。
#
# 用法（Git Bash）：
#   bash scripts/publish_wiki.sh              # 全量：重建站点 → 压缩 → 发布
#   bash scripts/publish_wiki.sh --fast       # 跳过重建，压缩现有 data/website 后发布
#   bash scripts/publish_wiki.sh --dry-run    # 只重建+压缩，不发布（自检用）
#
# 链路说明：
#   wiki/gen_website.py      从 gamedata 生成 data/website（含手工页 wiki/static/*.html 复制）
#   wiki/compress_website.py 无损压缩出 data/website-list2，并清理目标孤儿文件
#   publish.py               list2 发布（推送/生成发布链接）
# 发布完成后如需让阿里云直读站点，另按交接文档 rsync data/website。
set -euo pipefail
cd "$(dirname "$0")/.."

PY="/d/Python310/python.exe"
PUBLISH_PY="C:/Users/Mao/.workbuddy/skills/list2-publish/scripts/publish.py"
FULL=1; DO_PUBLISH=1
for a in "$@"; do
  case "$a" in
    --fast) FULL=0 ;;
    --dry-run) DO_PUBLISH=0 ;;
    *) echo "未知参数: $a（支持 --fast / --dry-run）" >&2; exit 2 ;;
  esac
done

[ -x "$PY" ] || { echo "找不到解释器: $PY" >&2; exit 1; }

if [ "$FULL" = 1 ]; then
  # rebuild_wiki 内部已是 gen → compress，发布直接交给它的 --publish，不再重复压缩
  ARGS=(--skip-existing-maps)
  [ "$DO_PUBLISH" = 1 ] && ARGS+=(--publish)
  echo "==> 重建站点并发布（rebuild_wiki ${ARGS[*]}）"
  "$PY" wiki/rebuild_wiki.py "${ARGS[@]}"
else
  echo '==> 1/2 跳过重建（--fast），直接压缩现有 data/website'
  "$PY" wiki/compress_website.py
  if [ "$DO_PUBLISH" = 1 ]; then
    [ -f "$PUBLISH_PY" ] || { echo "找不到 list2 发布脚本: $PUBLISH_PY" >&2; exit 1; }
    echo '==> 2/2 发布到 list2/mir2-wiki'
    # llms.txt 与各页 .md 被 publish.py 按后缀排除，必须 --include 强制纳入；
    # 列表由 wiki/rebuild_wiki.py 的 include_args() 同款逻辑生成。
    INC=(--include llms.txt)
    for f in data/website-list2/*.md; do [ -e "$f" ] && INC+=(--include "$(basename "$f")"); done
    for d in maps mon npc; do
      [ -f "data/website-list2/$d/llms.txt" ] && INC+=(--include "$d")
    done
    "$PY" "$PUBLISH_PY" --source data/website-list2 --name mir2-wiki \
         --message "[文档] wiki 数据重建发布 $(git rev-parse --short HEAD)" "${INC[@]}"
    echo '完成。发布链接见上方 publish.py 输出。'
  else
    echo '==> 2/2 --dry-run：跳过发布。产物在 data/website-list2。'
  fi
fi

#!/usr/bin/env bash
# 一键镜像部署（推镜像 + 同步 compose；gamedata 以镜像为准不再挂载，
# 数据改动随镜像生效；data/resources 为宿主卷，不动）
# 用法：bash scripts/deploy_image.sh
# 流程：gen_version → docker build（短hash+latest 双标签）→ push ACR
#       → 阿里云 pull/tag jootm2:python → scp mods/（独立上传，不进镜像）
#       → scp compose（含 ./mods 挂载）→ compose up -d → 验证 /api/version + /api/status
set -euo pipefail
cd "$(dirname "$0")/.."

ACR=crpi-n05futsy39yjkqf2.cn-shanghai.personal.cr.aliyuncs.com/notmmao/mir2-python
SERVER=root@aliyun.notmmao.com
IP=139.224.24.88:8080

HASH=$(git rev-parse --short HEAD)
if [ -n "$(git status --porcelain)" ]; then
  echo "!! 警告：工作区有未提交改动，镜像内容可能与版本号 $HASH 不一致"
fi
echo "==> 部署版本：$HASH $(git log -1 --format=%s)"

# 1. 生成 version.json（构建前必跑）
PY=D:/Python310/python.exe
[ -x "$PY" ] || PY=python
"$PY" scripts/gen_version.py

# 2. 本地构建 + 推 ACR（push 需要已 docker login --username=notmmao@gmail.com）
docker build -t "$ACR:$HASH" -t "$ACR:latest" .
if ! docker push "$ACR:$HASH" || ! docker push "$ACR:latest"; then
  echo "!! push 失败：若是认证问题，先执行 docker login --username=notmmao@gmail.com $ACR"
  exit 1
fi

# 3. 同步 compose（gamedata 已不挂载，防宿主 compose 漂移）→ pull → tag → 重启容器
ssh "$SERVER" "docker pull $ACR:$HASH \
  && docker tag $ACR:$HASH jootm2:python"

# 3a. mod 独立于镜像：按 mods.server.json 的 enabled 列表上传对应 mod 目录，
#     清单本身传成服务器上的 mods.json。本地 mods/mods.json 绝不上传。
#     以后只改 mods.server.json 即可（加/删 mod 不用改本脚本）。
ssh "$SERVER" "mkdir -p /root/jootm2/mods"
MOD_IDS=$("$PY" -c "import json,sys;print(' '.join(json.load(open(sys.argv[1],encoding='utf-8'))['enabled']))" mods/mods.server.json)
for mid in $MOD_IDS; do
  case "$mid" in
    *[!A-Za-z0-9_-]*|"") echo "!! mods.server.json 含非法 mod id: $mid"; exit 1 ;;
  esac
  [ -d "mods/$mid" ] || { echo "!! mod 目录不存在: mods/$mid"; exit 1; }
  # 门禁：mod 目录整目录 scp，readme.md 是唯一放行的 .md（需求文档，见
  # mods/CLAUDE.md）；其余 .md（CLAUDE.md/笔记等）混入即中止。
  bad_md=$(ls "mods/$mid"/*.md 2>/dev/null | grep -v "/readme\.md$" || true)
  if [ -n "$bad_md" ]; then
    echo "!! mods/$mid/ 内含 readme.md 以外的 .md，会被整目录 scp 上线；请移到 mods/ 根或删除:"
    echo "$bad_md"
    exit 1
  fi
  echo "==> scp mod: $mid"
  scp -q -r "mods/$mid" "$SERVER:/root/jootm2/mods/"
done
# 需求文档不上服务器：整目录 scp 顺带带上去的 readme.md 统一删除
ssh "$SERVER" "find /root/jootm2/mods -maxdepth 2 -name readme.md -delete"
scp -q mods/mods.server.json "$SERVER:/root/jootm2/mods/mods.json"
scp -q docker-compose.yml "$SERVER:/root/jootm2/docker-compose.yml"
ssh "$SERVER" "cd /root/jootm2 && docker compose up -d"

# 4. 验证：/api/version 的 version == 短hash，/api/status 200（最多等 30 秒）
echo "==> 等待服务启动并验证…"
ok=0
for i in $(seq 1 10); do
  sleep 3
  VER=$(curl -s --max-time 5 "http://$IP/api/version" || true)
  if echo "$VER" | grep -Eq "\"version\": ?\"$HASH\""; then ok=1; break; fi
done
if [ "$ok" != 1 ]; then
  echo "!! 版本验证失败（期望 $HASH），最后一次返回：$VER"
  exit 1
fi
CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://$IP/api/status")
if [ "$CODE" != 200 ]; then
  echo "!! /api/status 返回 $CODE（期望 200）"
  exit 1
fi
echo "==> 部署完成：version=$HASH，/api/status 200"
# mods/ 目录 Agent 规则

本目录是 mod 内容包（数据分层 + 逻辑 mod）的存放地。mod 系统的权威交接文档是仓库根的 `HANDOFF-MODS.md`——做任何 mod 相关任务先读它，本文不重复其内容，只写本目录专属的纪律。

## 文件存放纪律（部署安全）

1. Agent 面向的文档（CLAUDE.md、笔记、草稿、临时文件）**只允许放在 `mods/` 根**，绝不放进任何 mod 子目录（`mods/<id>/`）。判据：`scripts/deploy_image.sh` §3a 对 enabled 清单里的 mod 执行 `scp -r mods/<id>` **整目录原样上传**，mod 子目录里的任何多余文件都会被带上线。
2. 本文件（`mods/CLAUDE.md`）位于根目录，天然不会被 scp——部署脚本只上传各 mod 目录与 `mods.server.json`，不要为此改脚本或加排除逻辑。
3. **每个 mod 目录必须有 `readme.md`（门禁）**：只写这个 mod 的期望与原始需求，**不写任何实现细节**（实现说明一律在 `HANDOFF-MODS.md` 对应章节）。新建 mod 时若用户没有说清第一性需求，先提问确认再落笔，不得替用户编造需求。`readme.md` 允许放 mod 目录内（唯一例外）：入库可追溯，部署脚本上传后会从服务器侧删除，不上线。
4. 除 `readme.md` 外，mod 目录内不得有其他 `.md`；部署脚本 §3a 的门禁会对此报错中止。

## 开关与部署

4. 本地开关是 `mods/mods.json`，线上清单的源头是 `mods/mods.server.json`（部署时被 scp 成服务器的 `mods/mods.json`）。改线上启用列表只改 `mods.server.json`，绝不上传本地 `mods.json`。
5. **未经用户明确授权，不改也不同步服务器上的 mod 配置**（服务器 `mods.json` 与 `mods/` 目录保持线上原样，不 scp 上传/覆盖）——此条先于一切部署步骤生效，见项目 CLAUDE.md 强制工作规则前置条。
6. 部署分两步且缺一不可：mod 目录走 scp + `docker compose restart`；前端/核心改动走 `deploy_image.sh` 重建镜像。详见 `HANDOFF-MODS.md` §10.5。

## 入库

7. `mods/*/` 默认不入 git，白名单例外以 `.gitignore` 为准（当前：monster-siege、foreign-invasion、shiwang-gate 整目录，chenchen 仅 gamedata 文本）。新增 mod 需要入库/随 scp 走时，先改 `.gitignore` 并在 `HANDOFF-MODS.md` 记录拍板理由。

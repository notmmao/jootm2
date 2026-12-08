# scripts/ 脚本索引

一行一脚本；用法看各文件头部 docstring。回归命令总表见仓库根 CLAUDE.md「常用命令」。
**新的一次性探针/调试脚本不要放这里**（放 `data/tmp/`，2026-12-04 约定）。

## 回归测试（离线，Python 3.10）

| 脚本 | 覆盖 |
|---|---|
| test_pyserver.py | pyserver 基础自检（改动任何服务端代码后的第一道回归） |
| test_tick_systems.py | tick / 装备属性 / MapQuest |
| test_all_messages.py | 全部 WS 消息 handler + 技能分支（需实服） |
| test_skill_official_values.py | 三职业技能官方数值 |
| test_skill_books.py / test_skill_train.py | 技能书获取 / 技能升级与战士剑术 |
| test_amulet_depletion.py | 护身符消耗 |
| test_content_filter.py | 聊天默认内容过滤 |
| test_death_drop.py / test_drop_extras.py | 死亡掉落与爆物 / 额外掉落 |
| test_durability.py / test_repair.py | 耐久磨损 / 修理与特修 |
| test_elite_monster.py / test_rare_mob.py | 5% 精英掷骰 / 黄圈 0 精英数据与爆率 |
| test_gm_rescue.py / test_exit_logout.py / test_relogin_after_restart.py | GM 解卡 / 退出登录 / 重启后重登 |
| test_hole_gate.py / test_corpse_fx.py / test_corpse_change_map.py / test_pvp_death_visual.py | 尸体与尸变门系列 |
| test_holiday_exp.py / test_weekend_boost.py | 节日双倍 / 周末双倍 |
| test_hosted_fixes.py | 托管专项修复合集 |
| test_guard_vs_wild.py / test_lighting_zombie.py / test_mod_invasion.py / test_mod_siege.py | 守卫 vs 野怪 / 挖尸怪 / 入侵与攻城 mod |
| test_npc_home_quest.py / test_npc_mafa_guide.py / test_chenchen_dialog.py | NPC 任务 / 玛法领路人 / chenchen mod 对话 |
| test_pet_drop_pickup.py / test_stick_monster_pet.py / test_slave_protection.py | 宠物拾取 / 食人花 / 奴隶保护 |
| test_pk_punishment.py / test_spawn_rate.py / test_woma_floor1.py | PK 红名 / 刷怪倍率 / 沃玛一层密度口径 |
| test_bag_capacity.py / test_weapon_upgrade.py | 背包容量与购买 / 武器升级全程 |
| test_mage_flee.py / test_mage_kite.py / test_spell_fx.py | 法师逃离 / 风筝走位 / 施法音效开关 |
| test_afk_dashboard.py / test_ops_log.py / test_nav_background.py | 离线面板 REST / 运维日志 / 导航后台 |
| test_trade_party.py / test_multiplayer_features.py / test_multiplayer_sync.py | 面对面交易组队 / 多人功能 / 同步 |
| test_afk_offline.py / test_afk_log.py / test_afk_supply.py / test_afk_maintain.py / test_afk_stall_recovery.py | 离线修炼全链路 |
| test_autopilot.py / test_autopilot_dc.py / test_autopilot_hosted_opt.py / test_autopilot_maint.py / test_autopilot_rescue.py / test_autopilot_taoist.py / test_autopilot_unbind.py / test_autopilot_ws.py / test_autopilot_maint_ws.py / test_bots.py | 托管各专项（离线 + WS 实服两套）/ AI Bot |
| test_auth_token.py / test_ws_idle_timeout.py / test_map_view.py | token / 空闲心跳 / 地图视野 |
| test_bots.py 之外的单测均可用 `--live 8080` 加跑实服自检 | |

## 回归测试（Playwright E2E，Python 3.9）

test_afk_ui / test_autopilot_ui / test_bag_ui / test_bigmap_nav / test_corpse_fx / test_corpse_change_map / test_dropgold_ui / test_ground_book_icon / test_hair_render / test_hud_prefs_ui / test_input_shortcuts / test_landscape_menu / test_levelup_fx / test_mining_fx / test_multiplayer_ui / test_pk_name_color_ui / test_pvp_death_visual / test_repair_ui / test_shop_hover_ui / test_touch_controls / test_touch_rails / test_touch_smart_target / test_touch_spell_menu / test_trade_party_ui / test_visual_fx / test_whole_cache_modes / test_opfs_cache / test_opfs_resume / test_window_close（各名即主题）

## 前端离线单测（Node）

test_audio.mjs（音频链路）/ test_audio_mobile.mjs（移动端）/ test_name_style.mjs（名字风格）/ test_vital_numbers.mjs（血球数字）/ test_monster_death_anim.mjs（死亡动画）/ test_necklace_desc.mjs（项链描述）/ test_sfx_map.mjs（音效映射）/ test_struck_sound.mjs（受击音）/ test_ws_url.mjs

## 协议与冒烟

- smoke_ws.py：WS 冒烟（零依赖）
- compare_stacks.py：Java/Python 双栈协议对照（`--java-port --py-port --full`）
- golden/：协议基线 JSON（compare_stacks 使用）

## 地图与瓦片

- convert_map2010.py：Map 2010（GOM）→ 经典 12 字节格转换（公式出处 FrmMain.pas；`--overlap` 输出同名图）
- render_maps.py：.map → PNG 渲染（wiki 用；`--src` 地图目录、`--tiles` 外部客户端瓦片源只读引用）
- map_gallery.py：渲染 PNG → 双维度过滤图册（用法见其 docstring；产物在 data/tmp/ 各图册目录）
- map_bake.py / map_cut_direct.py：AI 生成地图 → 标准 .map / 图集（mod 管线）
- map_sheet_convert.mjs：ChatGPT 生图 → 地图物件图集
- wil_extract.py：WIL/WIX 帧解码库（render_maps、图册评分共用，勿随意改）
- wil_pack.py：WIL 打包预处理（配套 mir2-resource-converter skill）
- highwall_check.py：前端 highWall（FrImg 0x8000）遮挡检查
- compare_client_versions.py：1.76 原始包 vs resources 现有资源对比
- verify_resources.py：resources 体检（Data/Map/Wav 三目录与清单）

## 数据转换与种子

- paradox_to_csv.py / mir2_db_export.py / mir2_db_sql_export.py / compare_mir2_db.py：原版 Mir2 Paradox DB 导出与差异
- crystal_mirdb_export.py：Crystal C# Server.MirDB 导出
- convert_gbk_to_utf8.py：游戏文本 GBK→UTF-8（新资料入库时复用）
- convert_audio.py：Wav→MP3 批转（`--check` 校验产物）
- bake_rare_mob_drops.py：黄圈精英 MonItems ×10 烘焙
- build_176_envir.py：从 ruchu8 重建 176 版 Envir 配置
- clean_unused_data.py：清除无获取途径的物品/不刷新怪
- seed_admin_account.py / seed_template_chars.py / check_template_chars.py：管理员账号 / 18 套模板角色种子与校验
- gen_pack_manifest.py：resources.pack.json（APK 资源清单 + 微云排除清单）
- switch_data.py：gamedata 数据树切换器

## mod 工具

- mod_pack.mjs / mod_pack_lib.mjs / make_sample_mod.mjs / mod_split_sheet.mjs / compare_mods.py（用法见 HANDOFF-MODS.md）

## 部署 / 运维 / 备份

- deploy_image.sh：构建镜像并部署（需用户明确授权才跑）
- gen_version.py：生成 pyserver/version.json（构建镜像前必跑）
- backup_to_weiyun.sh / weiyun_backup.py：微云备份三件套（用法见根 CLAUDE.md「微云备份同步」）
- cf_setup_cache.py / warm_cf_cache.py：Cloudflare 缓存规则配置 / 预热
- fetch_afk_logs.py / afk_log_report.py：从服务器拉取离线日志并出报告

## wiki（已迁移 wiki/，此处为转发占位）

gen_website.py / rebuild_wiki.py / compress_website.py / website_assets.py / publish_wiki.sh —— 只保留转发入口，别在这里改逻辑

## 性能基准与模拟分析（balance 配套）

- bench_tick_cpu.py / bench_server_cpu.py / bench_profile_ab.py：CPU 基准与 py-spy A/B
- sim_afk_matrix.py / sim_afk_stages.py / sim_afk_longrun.py / sim_mongen_actual_density.py / analyze_mongen_density.py：离线修炼矩阵/阶段/长跑模拟、刷怪密度模拟与分析

## ⚠️ 过期/一次性候选（问题已收敛或环境已失效，仅留档）

以下为历史轮次的一次性调试/探针脚本，对应问题已修复，不再维护；要删先向用户确认：

- fx_debug / fx_fire / fx_full / fx_nospell / fx_real / fx_s2 / fx_s3 / fx_s4 / fx_shot / fx_verify / fx_wide / sword_fx_test / taoist_test —— 2026-11 攻杀剑术与道士特效的一次性 Playwright 抓帧调试系列
- e2e_session_20261123.py —— 日期化一次性 E2E（2026-11-23）
- debug_map_switch_cache.py —— 地图切换缓存实验
- probe_cold_start_net.py —— 2026-11-26 冷启动一次性验证
- probe_setup_account.py / shop_goods_probe.py / snap_afk_guide.py —— 环境探针与一次性快照
- compare_delphi_sources.py —— 选蓝本时期的一次性 Delphi 源码对比

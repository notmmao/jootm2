外服入侵 · 自带音频素材目录
================================

本目录的音效/BGM 由 mod 自己携带，不需要放进 resources/Audio/，
也不需要登记 frontend/audio/audio_map.json。

服务端把它们作为静态文件暴露在：
  /resources/mods/foreign-invasion/assets/<文件名>

由事件消息直接下发 URL，前端 SoundManager 直接播放。

【放什么】
  invasion-v1.mp3   活动 BGM（在 config/schedule.txt 写 bgm=invasion-v1.mp3）
  alert-v1.mp3      发现目标的音效（写 sfx=alert-v1.mp3）
  taunt-v1.mp3      击杀嘲讽音效（可选）

文件名只准 ASCII 字母、数字、下划线、连字符、点；不要空格、中文、/
或 .. ——非法名会被 mod 拒绝，不会下发 URL。

【改素材必须改文件名】
服务端对本目录的 .mp3 返回 immutable 一年缓存。同名覆盖后浏览器
不会重新下载，玩家仍听旧曲。每次换素材请递增版本后缀：
  invasion-v1.mp3 → invasion-v2.mp3
并同步修改 config/schedule.txt 的 bgm/sfx 值。

【推荐转码参数】（与 scripts/convert_audio.py 一致）
  BGM: ffmpeg -i 源.wav -ar 44100 -b:a 96k -codec:a libmp3lame 输出.mp3
  SFX: ffmpeg -i 源.wav -ac 1 -ar 22050 -b:a 64k -codec:a libmp3lame 输出.mp3

留空配置（bgm= 且 sfx=100）= 使用现有编号表，不发 URL、零额外下载。

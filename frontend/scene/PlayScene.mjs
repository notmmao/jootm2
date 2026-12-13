// 游戏场景（对应旧 PlayScene）
// 真实等距地图 + 实体（sprite）+ 鼠标按住移动（走/跑）+ HUD + 聊天。

import { Scene } from './Scene.mjs';
import { SelectCharScene } from '../ui/SelectCharScene.mjs';
import { MapActor, FLOOR_FALLBACK, paletteFill } from '../map/MapActor.mjs';
import { ActorSprite } from '../actor/ActorSprite.mjs';
import * as A from '../actor/actorData.mjs';
import { getLib } from '../image/Images.mjs';
import { SCREEN_WIDTH, SCREEN_HEIGHT, MAPSURFACEHEIGHT } from '../core/config.mjs';
import { perf } from '../core/perf.mjs';
import { cancelWarm, sceneGate } from '../core/boot.mjs';
import { cancelPreload, HUD_FRAMES } from '../core/mapPreload.mjs';
import { scheduler } from '../gfx/scheduler.mjs';
import { toLocal, fitCanvasToDevice, fitStage } from '../core/viewport.mjs';

// 大地图画布逻辑尺寸（位图按物理像素分辨率设置，见 fitCanvasToDevice）
const BIGMAP_W = 580;
const BIGMAP_H = 350;
import { sound, itemClickSound, itemUseSound, SFX } from '../audio/SoundManager.mjs';
import { toggleFogTunePanel } from '../ui/FogTunePanel.mjs';
import { TradePartyUI } from '../ui/TradePartyUI.mjs';
import { findPath } from '../map/pathfind.mjs';
import { TouchControls, isTouchDevice, touchHudPref } from '../input/TouchControls.mjs';
import { StatusBars } from '../ui/StatusBars.mjs';
import { EdgeGesture } from '../input/EdgeGesture.mjs';

// 8 方向映射（与服务器 Direction 一致）
const DIRMAP = {
    '0,-1': 0, '1,-1': 1, '1,0': 2, '1,1': 3,
    '0,1': 4, '-1,1': 5, '-1,0': 6, '-1,-1': 7,
};
// 方向索引 → 格偏移（与 DIRMAP / pathfind.mjs DIRS 同为 0..7：上/右上/右/右下/下/左下/左/左上）
const NAV_DIRS = [
    [0, -1], [1, -1], [1, 0], [1, 1],
    [0, 1], [-1, 1], [-1, 0], [-1, -1],
];
const NAV_STUCK_MS = 900;    // 卡步判定：发出一步后等这么久没动才算被挡（需大于网络往返）
const NAV_REPATH_MAX = 3;    // 被挡时原地重算路径的最大次数，超过才放弃导航
const NAV_BLOCK_GRACE_MS = 12000;  // item 14：前方实体挡路时最多原地等 12s（等它走开）

// 移动动作间隔（ms/步）：走慢跑快，动作之间必须有间隔
// 对齐动画周期：walk 动画 6 帧×90ms=540ms；run 动画 6 帧×120ms=720ms 覆盖 2 格 → 360ms/格
const WALK_INTERVAL = 540;   // 走（左键）
const RUN_INTERVAL = 360;    // 跑（右键）
const RUSH_INTERVAL = 360;   // 冲撞（野蛮冲撞）：对齐原版 ActRushLeft/Right 3 帧×120ms=360ms/格

// 在线托管：按下这些「会产生手动游戏消息」的键立即接管（服务端收到对应
// 消息也会兜底暂停）。鼠标点击游戏画面由 _onMouseDown 处理。
// 方向键在本项目只用于聊天板滚动、Tab/V/Esc/F9~F11 是 UI 窗口，
// 都不算手动游戏动作，特意排除，免得看背包/翻聊天记录时把托管停掉。
const AUTO_TAKEOVER_KEYS = new Set([
    'Digit1', 'Digit2', 'Digit3', 'Digit4', 'Digit5', 'Digit6',
    'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'F7', 'F8',
]);

// 玩家攻击动画时长（HA.hit：6 帧 × 85ms = 510ms），动作完成才允许下一次攻击
const ATTACK_ANIM_MS = 510;
// 重击动画时长（HA.heavyHit：6 帧 × 90ms = 540ms，挖矿/鹤嘴锄）
const HEAVY_ANIM_MS = 540;
// 玩家施法动画时长（HA.spell：6 帧 × 60ms = 360ms，原版 ActSpell），与攻击动作区分
const SPELL_ANIM_MS = 360;
// 挖肉蹲下时长（HA.ActSitdown：2 帧 × 300ms = 600ms，原版 Actor.pas:89）
const SITDOWN_ANIM_MS = 600;
// 命中帧延迟：原版攻击动作（HA.hit，6 帧 × 85ms）在第 2 帧（约 170ms，武器接触点）才结算命中，
// 故目标受击/伤害飘字/命中特效延后到此时触发，避免“先爆后砍”。
const HIT_FRAME_MS = 170;

// 怪物/NPC 移动过渡时长（ms）：对齐多数怪物 walk 动画 6 帧×120ms=720ms
const MONSTER_MOVE_DUR = 720;

// 玩家动作串行化（原版 actor 消息队列：走完一步才播下一个动作，Actor.pas
// ProcMsg / ClMain CanNextAction→IsIdle）。动作/转向到达时人物画面还在走，
// 先挂起；走完再播。挂起最长 PENDING_ACT_MAX_MS，超时强制播放（网络卡顿兜底）。
const PENDING_ACT_MAX_MS = 400;
// 自己有挂起动作时，镜头追赶加速倍数（把剩余的一小段滑行尽快走完再播动作）。
const SELF_HURRY = 2.5;

// 聊天板可见行数（原版 DrawScrn.pas VIEWCHATLINE = 9，行高 12px）
const VIEWCHATLINE = 9;
const CHAT_LINE_HEIGHT = 12;

// 装备槽名（对应 MessageIds U_DRESS..U_CHARM）
const SLOT_NAMES = ['衣服', '武器', '右手', '项链', '头盔', '手镯L', '手镯R', '戒指L', '戒指R', '护身符', '腰带', '靴子', '宝石'];

// 装备槽位（相对 F9 状态窗口坐标，对齐原版 FState.pas DSWxxx）[slot, x, y, w, h]
const EQUIP_SLOTS = [
    [0,   96, 122, 53, 112],   // 衣服 DSWDress
    [1,   47,  80, 47,  87],   // 武器 DSWWeapon
    [2,  168, 125, 34,  31],   // 右手(蜡烛) DSWLight
    [3,  168,  87, 34,  31],   // 项链 DSWNecklace
    [4,  115,  93, 18,  18],   // 头盔 DSWHelmet
    [5,  168, 176, 34,  31],   // 手镯L DSWArmRingL
    [6,   42, 176, 34,  31],   // 手镯R DSWArmRingR
    [7,  168, 215, 34,  31],   // 戒指L DSWRingL
    [8,   42, 215, 34,  31],   // 戒指R DSWRingR
    [9,   42, 254, 34,  31],   // 护身符 DSWBujuk
    [10,  84, 254, 34,  31],   // 腰带 DSWBelt
    [11, 126, 254, 34,  31],   // 靴子 DSWBoots
    [12, 168, 254, 34,  31],   // 宝石 DSWCharm
];

// StdMode → 自动穿戴槽位（原版 ClFunc.pas GetTakeOnPosition：戒指先占左、手镯/手套先占右）
const TAKEON_POS = {
    5: 1, 6: 1,        // 武器
    10: 0, 11: 0,      // 男/女衣服
    15: 4,             // 头盔
    19: 3, 20: 3, 21: 3,   // 项链
    22: 7, 23: 7,      // 戒指
    24: 6, 26: 6,      // 手镯/手套
    30: 2,             // 蜡烛/火把/勋章
    25: 9,             // 护身符/符
    52: 11, 53: 12, 54: 10,   // 靴子/宝石/腰带
};

// 槽位能否收纳该 StdMode（原版 M2Share.pas IsTakeOnAvailable；头盔槽只收 15，左手腕额外收 25）
function slotAccepts(slot, stdMode) {
    switch (slot) {
        case 0: return stdMode === 10 || stdMode === 11;
        case 1: return stdMode === 5 || stdMode === 6;
        case 2: return stdMode === 30;
        case 3: return stdMode === 19 || stdMode === 20 || stdMode === 21;
        case 4: return stdMode === 15;
        case 5: return stdMode === 24 || stdMode === 25 || stdMode === 26;
        case 6: return stdMode === 24 || stdMode === 26;
        case 7:
        case 8: return stdMode === 22 || stdMode === 23;
        case 9: return stdMode === 25;
        case 10: return stdMode === 54;
        case 11: return stdMode === 52;
        case 12: return stdMode === 53;
        default: return false;
    }
}

// 属性数值行（原版 DStateWin StatePage 1：x=112，y 每 20px）[字段, y]
const ATTR_ROWS = [
    ['ac', 99], ['mac', 119], ['dc', 139], ['mc', 159], ['sc', 179],
    ['hp', 199], ['mp', 219],
];

// 战士主动技能（EffectType=0 但为「开关/蓄力/冲撞」主动技能）：
// 半月(25) = 攻击模式开关，烈火(26) = 蓄力，野蛮(27) = 冲撞
const SWORD_SKILLS = new Set([25, 26, 27]);

// 纯被动技能（无法主动施放）：基本剑术(3)/精神力战法(4)/攻杀(7)/刺杀(12)
// 刺杀默认生效（服务端登录自动开启 longHitOn，见 doEnter），不占快捷键位
const PASSIVE_MAGICS = new Set([3, 4, 7, 12]);

// 自身/友方技能：不需要敌对目标怪，长按怪物菜单里不列出（ otherwise 点了也是空放）
// 治愈术2 / 抗拒火环8 / 幽灵盾14 / 神圣战甲15 / 召唤骷髅17 / 隐身18·19 /
// 瞬息移动21 / 地狱雷光24 / 群体治愈29 / 召唤神兽30 / 魔法盾31
// （8/14/15/24/31 是 2026-12-07 补漏：它们同样是自身/自身周围生效，
//   原先不在集合里，触屏按技能键落在鼠标 (0,0) 换算格上，超施法半径白扣蓝。）
// 诱惑之光20 刻意不在此列——它是触屏菜单的核心用途。
const SELF_MAGICS = new Set([2, 8, 14, 15, 17, 18, 19, 21, 24, 29, 30, 31]);

// 移动端触屏技能键的「智能选目标」分类（用户 2026-12-03 拍板；桌面鼠标/键盘不传 smart）。
// 只覆盖单体攻击与治愈术，其余技能（战士面向、地面/点目标、自身/群体）保持原有语义。
// 单体攻击：火球1/大火球5/施毒6/雷电11/灵魂火符13/诱惑之光20/圣言32。
const SMART_ATTACK_MAGICS = new Set([1, 5, 6, 11, 13, 20, 32]);
// 友方单体：治愈术 2（只治自己/其他玩家/自己宝宝，不搜最近友方）。
const SMART_ALLY_MAGICS = new Set([2]);

// 守卫系（对齐 pyserver/util.py GUARD_RACES）：原版 race112 弓箭护卫/恶魔弓箭手、
// race11/12/20 卫士。用户 2026-12-03 要求「火球不要攻击弓箭手」——这些守卫
// HP2000/MAC20+，低级火球伤害被 MAC 扣成 0，看着在打却不掉血。选敌阶段就排除，
// 与服务端权威兜底一致；正常怪（含祖玛弓箭手 race104）与 PvP 不受影响。
// 注：这是用户体验定制，非原版保真（原版 FocusCret/IsProperTarget 仍可选守卫）。
const GUARD_RACES = new Set([11, 12, 20, 112]);

// ---- 技能特效帧（magic/magic2 库，对齐原版 EffectBase + EXPLOSIONBASE 简化映射）----
// 每项 = 起始帧 + 连续帧数，动画帧间隔约 80ms（原版 NextFrameTime）。
// 帧号对齐原版 EffectBase[Effect-1] 表：命中爆炸 = EffectBase + EXPLOSIONBASE(170)，
// 飞行 = EffectBase + FLYBASE(10)，部分技能有特例（爆裂/冰咆哮/圣言）。
const FX_FRAMES = {
    // 命中爆炸（EffectBase + 170）
    boomFire:     { lib: 'magic',  base: 170,  frames: 10, ft: 80 },   // 火球（Effect=1→0+170）
    boomBigFire:  { lib: 'magic',  base: 570,  frames: 10, ft: 80 },   // 大火球（Effect=3→400+170）
    boomSoulfu:   { lib: 'magic',  base: 1360, frames: 10, ft: 50 },   // 灵魂火符命中爆炸（原版 TExploBujaukEffect MagExplosionBase=1360, ExplosionFrame=10）
    boomBflame:   { lib: 'magic',  base: 1660, frames: 20, ft: 80 },   // 爆裂火焰（原版 MagExplosionBase=1660, ExplosionFrame=20）
    boomIce:      { lib: 'magic',  base: 3850, frames: 20, ft: 80 },   // 冰咆哮（原版 MagExplosionBase=3850, ExplosionFrame=20）
    boomHoly:     { lib: 'magic',  base: 3930, frames: 16, ft: 80 },   // 圣言术（原版 MagExplosionBase=3930, ExplosionFrame=16）
    diyu:         { lib: 'magic',  base: 930,  frames: 6,  ft: 50 },   // 地狱火火焰团（原版 mtFireGun：930-935，火焰沿施法者→目标喷射）
    jgdy:         { lib: 'magic',  base: 970,  frames: 6,  ft: 50, dirStride: 10 },  // 疾光电影闪电射线（原版 mtLightingThunder：970+Dir16*10）
    thunder:      { lib: 'magic2', base: 10,   frames: 6,  ft: 50 },   // 雷电（原版 mtThunder：EffectBase=10，帧10-13为贯穿屏幕闪电，帧14尾焰）
    thunderElec:  { lib: 'magic',  base: 1680, frames: 10, ft: 80 },   // 地狱雷光（原版 EffectBase[21]=1680，10 帧白色闪电扩散）
    fireRing:     { lib: 'magic',  base: 900,  frames: 6,  ft: 80 },   // 抗拒火环（原版 EffectBase[5]=900，6 帧金色光环）
    // 传送两段特效（原版 Client\Actor.pas:1635-1658，ImgLib=g_WMagicImages=Magic.wil，
    // 10 帧 × NextFrameTime 30ms = 300ms；variant=1 是瞬息移动技能专用 2 号特效）：
    // Hide = TScrollHideEffect 固定在旧坐标格（250-259 / 1590-1599）+ 音 109；
    // Show = TCharEffect 跟随角色（260-269 / 1600-1609）+ 音 110。
    spaceMoveHide:  { lib: 'magic', base: 250,  frames: 10, ft: 30 },  // SM_SPACEMOVE_HIDE（传送消失）
    spaceMoveShow:  { lib: 'magic', base: 260,  frames: 10, ft: 30 },  // SM_SPACEMOVE_SHOW（传送现身，卷轴/回城/GM/NPC）
    spaceMoveHide2: { lib: 'magic', base: 1590, frames: 10, ft: 30 },  // SM_SPACEMOVE_HIDE2（瞬息移动消失）
    spaceMove:      { lib: 'magic',  base: 1600, frames: 10, ft: 30 },  // SM_SPACEMOVE_SHOW2（瞬息移动现身）
    // 飞行弹道（EffectBase + FLYBASE 10）
    fireball:     { lib: 'magic',  base: 10,   frames: 6,  ft: 80 },   // 火球飞行（0+10）
    bigfireball:  { lib: 'magic',  base: 410,  frames: 6,  ft: 80 },   // 大火球飞行（400+10）
    soulfu:       { lib: 'magic',  base: 1160, frames: 3,  ft: 50, dirStride: 10 },  // 灵魂火符飞行（原版 TExploBujaukEffect base=1160，3 帧×50ms，Dir16*10 方向）
    // 远程怪飞矢（射箭/投斧）：mon5 库箭矢帧 = 2609 + Dir16*10（16 方向，原版 magiceff.pas ARCHERBASE 段，ImgLib=WMon5）
    flyAxe:       { lib: 'mon5',   base: 2609, frames: 1,  dirStride: 10 },
    // 赤月恶魔地刺（NE_HEARTPALP）：原版 UseNormalEffect（ClMain.pas:2188）
    // TNormalDrawEffect.Create(WMon14Img, 410, 6帧, 120ms, blend=FALSE)——
    // 目标脚下爆出棕色地刺，普通混合（不是光效 lighter）。
    heartSpike:   { lib: 'mon14',  base: 410,  frames: 6,  ft: 120 },
    // 治疗/持续
    heal:         { lib: 'magic',  base: 370,  frames: 10, ft: 80 },   // 治愈术（EffectType=2=mtExplosion，MagExplosionBase=EffectBase[1]200+170=370，10 帧）
    healGroup:    { lib: 'magic',  base: 1800, frames: 10, ft: 80 },   // 群体治疗术（mtExplosion magnumb=27 → MagExplosionBase=1800，10 帧）
    temptation:   { lib: 'magic',  base: 1570, frames: 10, ft: 80 },   // 诱惑之光（原版 MagExplosionBase=1570，10 帧目标头顶特效）
    firewall:     { lib: 'magic',  base: 1630, frames: 6,  ft: 40 },   // 火墙火焰（原版 clEvent.pas FIREBURNBASE=1630，6 帧循环）
    shield:       { lib: 'magic',  base: 3880, frames: 12, ft: 100 },  // 魔法盾泡泡（Effect=29→3880）
    ghostShield:  { lib: 'magic',  base: 1320, frames: 16, ft: 50 },   // 幽灵盾光环（Effect=11→TBujaukGroundEffect 1160+16*10，16 帧）
    holyArmor:    { lib: 'magic',  base: 1340, frames: 16, ft: 50 },   // 神圣战甲光环（Effect=12→1160+18*10，16 帧）
    hideSmoke:    { lib: 'magic',  base: 1540, frames: 10, ft: 80 },   // 隐身烟雾（集体隐身 Effect=17→TExploBujaukEffect MagExplosionBase=1540，10 帧）
    holyCurtain:  { lib: 'magic',  base: 1380, frames: 20, ft: 80 },   // 困魔咒（原版 mtKyulKai 注释 TKyulKai.Create(1380)，20 帧）
    // 神兽吐火火焰（原版 AxeMon.pas TWarriorElfMonster.RunFrameAction：攻击第 5 帧触发
    // TMapEffect.Create(WARRIORELFFIREBASE + 10*Dir + 1, 5帧, 100ms)——帧 = 820+10*Dir+1+rel，固定在神兽位置）
    elfFire:      { lib: 'mon18',  base: 820,  frames: 5,  ft: 100 },
    // 挖矿碎石飞溅（原版 Actor.pas:2806 TMapEffect.Create(8*Dir, 3, XX, YY)，
    // ImgLib=WEffectImg=Effect.wil，起始帧 3，共 3 帧 × 80ms）。
    digFrag:      { lib: 'effect', base: 0,   frames: 3,  ft: 80, dirStride: 8, first: 3 },
};
// 战士打击光效（原版 Actor.pas 的 BoHitEffect：绘制在攻击者身上，帧 = HitEffectBase[n-1] + Dir*10 + 相对帧）
// HitEffectNumber → HitEffectBase（magiceff.pas）：1攻杀=800 2刺杀=1410 3半月=1700 4烈火=3480 6狂风=40
const SWORD_HIT_FX = {
    7:  { base: 800,  dirStride: 10 },   // 攻杀剑术（SM_POWERHIT → HitEffectNumber 1）
    12: { base: 1410, dirStride: 10 },   // 刺杀剑术（SM_LONGHIT → HitEffectNumber 2）
    25: { base: 1700, dirStride: 10 },   // 半月弯刀（SM_WIDEHIT → HitEffectNumber 3）
    26: { base: 3480, dirStride: 10 },   // 烈火剑法（SM_FIREHIT → HitEffectNumber 4）
};

// 每个技能 → 特效（fly=飞行弹道, hit=命中爆炸/雷击, ground=地面持续）
const MAGIC_VFX = {
    1:  { fly: 'fireball',     hit: 'boomFire' },      // 火球术
    5:  { fly: 'bigfireball',  hit: 'boomBigFire' },   // 大火球
    9:  { firegun: 'diyu' },                           // 地狱火（火焰从角色向前喷射）
    10: { beam: 'jgdy' },                              // 疾光电影（闪电从角色沿鼠标方向延伸）
    11: { hit: 'thunder' },                            // 雷电术（雷击）
    13: { fly: 'soulfu',       hit: 'boomSoulfu' },    // 灵魂火符
    14: { fly: 'soulfu',       hit: 'ghostShield' },   // 幽灵盾（符纸飞向目标展开魔御光环）
    15: { fly: 'soulfu',       hit: 'holyArmor' },     // 神圣战甲术（符纸飞向目标展开防御光环）
    18: {},                                            // 隐身术（原版 EffectType=4=mtFireWind 无特效，对齐原版）
    19: { fly: 'soulfu',       hit: 'hideSmoke' },     // 集体隐身术（符纸飞向目标点展开范围烟雾）
    16: { hit: 'holyCurtain' },                        // 困魔咒（目标点帷幕定身效果）
    22: { ground: 'firewall' },                        // 火墙
    23: { hit: 'boomBflame' },                         // 爆裂火焰
    8:  { self: 'fireRing' },                          // 抗拒火环（自身金色光环）
    24: { self: 'thunderElec' },                       // 地狱雷光（自身白色闪电扩散）
    32: { hit: 'boomHoly' },                           // 圣言术
    33: { hit: 'boomIce' },                            // 冰咆哮
    2:  { hit: 'heal' },                               // 治愈术
    29: { hit: 'healGroup' },                          // 群体治疗术（原版 mtExplosion magnumb=27 → MagExplosionBase=1800）
    6:  {},                                            // 施毒术（原版 nofire，无命中特效，效果=目标中毒变色）
    20: { hit: 'temptation' },                         // 诱惑之光（目标头顶特效）
};

export class PlayScene extends Scene {
    constructor(manager, snapshot) {
        super(manager);
        this.snapshot = snapshot;       // enterGame 快照
        this.self = null;
        this.entities = new Map();      // id -> 实体快照
        this.sprites = new Map();       // id -> ActorSprite
        this.mapActor = new MapActor(SCREEN_WIDTH, MAPSURFACEHEIGHT);
        // 免蜡：原版 MShare.pas 的 g_boForceNotViewFog（True = 强制不查看雾）。
        // 客户端偏好，和音效开关一样持久化；系统菜单里可随时切换。
        this._noFog = (() => {
            try { return localStorage.getItem('jootm2.noFog') === '1'; } catch { return false; }
        })();
        this.mapActor.forceNotViewFog = this._noFog;
        // 头顶名字/血条显示偏好：系统菜单可热切换。
        const pref = (key, fallback) => {
            try {
                const v = localStorage.getItem(key);
                return v == null ? fallback : v === '1';
            } catch { return fallback; }
        };
        // 名字显示风格：默认原版（选中才显示、名字在躯干、无 Lv、血条带数字），
        // 'current' 为 2026-11-23 之前的改良风格（头顶全显示、带 Lv、无数字）。
        let nameStyle = 'original';
        try {
            const v = localStorage.getItem('jootm2.nameStyle');
            if (v === 'current' || v === 'original') nameStyle = v;
        } catch { /* 隐私模式 */ }
        this._hudMode = {
            enhanced: pref('jootm2.hudEnhanced', false),
            showHpLabel: pref('jootm2.showHpLabel', true),
            hoverNamesOnly: pref('jootm2.nameOnFocusOnly', false),
            nameStyle,
            // 左侧血球/魔法球数字（2026-12-04 用户要求）：默认开，菜单可关回原版纯图形。
            showVitalNumbers: pref('jootm2.showVitalNumbers', true),
        };
        this.mapActor.hudMode = this._hudMode;
        this._holding = false;       // 鼠标按住状态（按住持续移动，松开停止）
        this._mouseRun = false;      // 是否跑（右键）
        this._mouseDir = -1;         // 当前移动方向（鼠标相对人物，0-7）
        this._lastMoveAt = 0;        // 上次发送移动的时间戳（发送节流，对所有来源共用）
        this._pendingStep = false;   // 单击待发的一步（受节流约束，快速连点不会堆积成瞬移）
        // 大地图普通点击自动导航（GM Ctrl+点击传送是另一条独立链路，两者互斥）
        this._navPath = null;        // 剩余方向序列（A* 算出，0..7）
        this._navCells = null;       // 剩余路径格序列（与 _navPath 同步消费，画大地图路线用）
        this._navGoal = null;        // {x,y} 目标格
        this._navLastAt = 0;         // 上次发步的时间（与 _lastMoveAt 共用节流）
        this._navStuck = 0;          // 重算路径次数（被怪/NPC 挡路时原地重寻路，超限才放弃）
        this._navPrev = null;        // 上一步发出时期望的 self 坐标
        this._navStepAt = 0;         // 上一步发出时刻（卡步判定：等 echo 落地再算，不按帧）
        // GM 大地图看人：打开时取一次快照，不轮询；换图/关图即作废。
        this._gmMapPlayers = [];     // [{name,x,y}] 仅当前地图、仅 GM 可见
        this._gmMapPlayersMap = '';  // 快照所属地图内部名，跨图不画
        this._lastHitTime = 0;       // 上次攻击时间戳（CanNextHit 攻速控制）
        this._dirAttackHolding = false;  // shift+左键 方向攻击持续状态（按住持续挥刀，松开停止）
        this._dirAttackDir = -1;         // 方向攻击方向（鼠标相对人物，0-7）
        this._shiftDown = false;         // Shift 键按住状态
        this.chaseTargetId = null;       // 锁定目标（原版 TargetCret：相邻砍、远了走过去）
        this.magicPage = 0;          // 技能页内部分页页码（每页 5 个技能）
        this.groundItems = new Map();// id -> 地面物品
        this.castTarget = null;      // 施法目标（怪物 id）
        this.magicTarget = null;     // 鼠标悬停的施法目标（原版 FocusCret：怪物/玩家）
        this._lastMouse = { mx: 0, my: 0 };   // 鼠标在 canvas 内的最近位置（施法朝此处）
        this.effects = [];           // 技能特效（飞行/命中/地面火墙）
        this.damageNumbers = [];     // 伤害飘字
        this._selfLevel = null;      // 升级特效检测基线（stats.level 变化时触发）
        this._fxCache = new Map();   // 特效帧纹理缓存 'lib/index' -> canvas
        this._zTop = 100;            // 窗口 z-index 计数器（点击前置递增）
        this._dragCleaners = [];     // 窗口拖动监听清理函数
        this._canvas = document.getElementById('screen');
        this.chatLines = [];
        this._chatInput = null;
        this.shopRepairMode = null;  // DSellDlg 模式：null=卖出 / repair / s_repair
    }

    async onEnter() {
        const { map, player, nearby, groundItems } = this.snapshot;
        this.self = player;
        this._selfLevel = player && player.level != null ? player.level : null;
        // 正常登录服务端必然已复活（HP<=0 → 出生点 HP=14），这里按快照兜底，
        // 保证换角色/重进不会残留上一局的黑白屏。
        this._selfDead = !!(player && player.dead);
        this.mapActor.selfDead = this._selfDead;
        this._mapLoadError = null;
        this.entities.clear();
        this.entities.set(player.id, player);
        this._registerSound(player);
        // 快照里的尸体要打上 _corpse 标记（与 entityAdd 路径 :1312 一致）：
        // brief_json 只带 corpse:true 布尔，渲染层按 _corpse 分流画 ActDeath 帧。
        // 漏了会画成「活物站着不动、过一会尸体到期被服务端收走才消失」。
        for (const e of nearby || []) {
            if (player && e.id === player.id) continue;   // self 用完整快照对象
            if (e.corpse) {
                e._corpse = true;
                e._action = 'death';
                e._actionAt = Date.now();
            }
            this.entities.set(e.id, e);
            this._registerSound(e);
            if (e.corpse) this._sprite(e).prefetchDeathFrame(e);
        }
        // 脚步音按脚下地砖分类（原版 Actor.pas:2169-2257）：SoundManager 每次移动回调取一次。
        sound.terrainAt = (x, y) => this._terrainAt(x, y);
        this.groundItems.clear();
        for (const g of groundItems || []) this.groundItems.set(g.id, g);

        // HUD 先搭起来：其 DOM 图片与地图预取并行加载，地图一就绪就是完整画面，
        // 不会「地图先出现、HUD 图标再一块块冒出来」。
        this._buildHud();

        this._mapLoadingText = '正在加载地图…';
        // 进游戏先掐掉后台预热/预载：它们和首屏地面抢同一条带宽，慢网下会把
        // 「地面纹理」压到十几秒都下不来（实测 60KB/s 时 21 秒解出 0 张）。
        try { cancelWarm(); cancelPreload(); } catch { /* 老版本兼容 */ }
        // 已在飞的请求也要掐掉：后台预载的「取消」只保证不再领新任务，
        // 登录阶段那 10 张 800×600 开门帧仍在占着全部 6 条连接。
        try { scheduler.abortPending('enter-game'); } catch { /* 忽略 */ }
        // 需求④（2026-12-01）：冷缓存进游戏先出 Loading，资源就绪再放人。
        // 门禁覆盖首批必需纹理（实体站走帧 / HUD / 已学技能特效帧 + 地图纹理）；
        // 全部命中缓存时 sceneGate 不碰 DOM（零 loading、不闪烁），有缺失才挂
        // 进度条，15 秒硬超时兜底放行（未取的帧退回原懒加载路径，绝不死等）。
        const gate = sceneGate('正在载入游戏资源…', { timeoutMs: 15000 });
        for (const job of this._entryTextureJobs()) gate.track(job.lib, job.indices);
        gate.beginMap();
        try {
            await this.mapActor.enter(map.name, player.x || 0, player.y || 0,
                (done, total) => {
                    this._mapLoadingText = `正在加载地图资源 ${done}/${total}…`;
                    gate.mapProgress(done, total);
                });
        } catch (e) {
            console.error('[play]', e);
            // 地图加载失败（如资源清单里没有该图）：留着错误文案，别永远「正在加载地图…」
            this._mapLoadError = String((e && e.message) || e);
        } finally {
            this._mapLoadingText = null;
            gate.endMap();
        }
        await gate.promise;

        this._miniMapIndex = this.snapshot.miniMapIndex;
        const sm = (this.snapshot && this.snapshot.map) || {};
        this._loadMiniMapTexture(this._miniMapIndex, sm.width, sm.height);   // 小地图底图（mmap.wil）
        this._applyBrightness(this.snapshot);   // 昼夜图标 + 视野暗度（DarkLevel）
        this._keyDown = (e) => this._onKeyDown(e);
        this._keyUp = (e) => this._onKeyUp(e);
        document.addEventListener('keydown', this._keyDown);
        document.addEventListener('keyup', this._keyUp);
        // 导航后台续跑：页面转入后台且寻路未走完 → 起专用定时器步进；
        // 回前台 rAF 恢复 → 停表（见 _navBgEnsure 注释）。
        this._navVisHandler = () => {
            if (document.hidden) { if (this._navPath) this._navBgEnsure(); }
            else this._navBgStop();
        };
        document.addEventListener('visibilitychange', this._navVisHandler);
        this._mdHandler = (e) => this._onMouseDown(e);
        this._muHandler = () => {
            this._holding = false;          // 松开停止移动
            this._dirAttackHolding = false; // 松开停止方向攻击
        };
        this._mmHandler = (e) => this._onMouseMove(e);   // 按住时实时更新方向
        this._canvas.addEventListener('mousedown', this._mdHandler);
        document.addEventListener('mouseup', this._muHandler);   // 全局松开（防止移出 canvas 后仍按住）
        document.addEventListener('mousemove', this._mmHandler);

        // 移动端触屏控制 / 状态栏：构造与销毁收敛到 _buildTouchControls /
        // _destroyTouchControls，系统菜单「触屏控制」开关可运行时重建。
        this._buildTouchControls();

        // 黑边手势（移动端横屏）：左右黑带上下滑调光照/音量，只在黑带内接管触摸
        this.edgeGesture = new EdgeGesture();

        // 升级光效 14 帧一次性预取。WIL 的 getTexture 是异步的，边播边取会
        // 留下整帧空白（用户反馈「闪得厉害」）；原版 GetCachedImage 是同步
        // 内存取图。放在 enter() 之后，避开上面 abortPending('enter-game')
        // 把登录阶段的在飞请求掐断；1.5s 后再补一次只重发仍为 null 的帧。
        this._prefetchLevelupFx();
        setTimeout(() => this._prefetchLevelupFx(true), 1500);
    }

    /**
     * 进游戏首批必需纹理清单（需求④ Loading 门禁）。刻意克制，不铺 58 个 WIL：
     * 只收快照内实体的即战帧（玩家 stand/walk 全部 8 向；本人再加 hit/spell；
     * 怪/NPC stand/walk 全部 8 向）+ HUD 常驻帧（与 mapPreload 同一清单）+
     * 已学技能的飞行/命中特效帧。晚到的动作帧仍走 ActorSprite 懒加载兜底。
     */
    _entryTextureJobs() {
        const byLib = new Map();   // lib -> Set(index)
        const add = (lib, idx) => {
            if (!Number.isFinite(idx) || idx < 0) return;
            let s = byLib.get(lib);
            if (!s) { s = new Set(); byLib.set(lib, s); }
            s.add(idx | 0);
        };
        for (const e of this.entities.values()) {
            if (e.type === 'player') {
                const dress = e.dress != null ? e.dress : (e.sex || 0);
                const weapon = e.weapon != null ? e.weapon : 0;
                const sex = e.sex || 0;
                const hair = Math.min(Math.max(e.hair | 0, 0), A.HAIR_STYLES - 1) * 2;
                const acts = e === this.self
                    ? ['stand', 'walk', 'hit', 'spell'] : ['stand', 'walk'];
                for (const key of acts) {
                    const seg = A.HA[key];
                    if (!seg) continue;
                    for (let d = 0; d < 8; d++) {
                        const af = A.actionFrames(0, seg, d);
                        for (let r = 0; r < af.count; r++) {
                            const cf = af.start + r;
                            add('hum', A.HUMANFRAME * dress + cf);
                            if (weapon >= 2) add('weapon', A.HUMANFRAME * weapon + cf);
                            if (hair > 1) add('hair', A.HUMANFRAME * (hair + sex) + cf);
                        }
                    }
                }
                continue;
            }
            const segs = e.type === 'npc' ? A.npcAction(e.appr) : A.raceByPM(e.raceImg);
            if (!segs) continue;
            const offset = e.type === 'npc' ? A.getNpcOffset(e.appr) : A.getMonOffset(e.appr);
            const lib = e.type === 'npc' ? A.getNpcImgLib(e.appr) : A.getMonImgLib(e.appr);
            for (const key of ['stand', 'walk']) {
                const seg = segs[key] || segs.stand;
                if (!seg) continue;
                for (let d = 0; d < 8; d++) {
                    const af = A.actionFrames(0, seg, d);
                    for (let r = 0; r < af.count; r++) add(lib, offset + af.start + r);
                }
            }
        }
        // HUD 常驻底板/按钮（与后台预载同一清单，单一事实源）
        for (const [lib, ids] of Object.entries(HUD_FRAMES)) {
            for (const id of ids) add(lib, id);
        }
        // 已学技能的飞行/命中特效帧（进图头几秒就会放出来的那批）
        for (const key of Object.keys((this.self && this.self.skills) || {})) {
            const v = MAGIC_VFX[Number(key)];
            if (!v) continue;
            for (const name of [v.fly, v.hit]) {
                const def = name ? FX_FRAMES[name] : null;
                if (!def) continue;
                for (let d = 0; d < (def.dirStride ? 16 : 1); d++) {
                    for (let r = 0; r < def.frames; r++) {
                        add(def.lib, def.base + d * (def.dirStride || 0) + r);
                    }
                }
            }
        }
        return [...byLib.entries()].map(([lib, s]) => ({ lib, indices: [...s] }));
    }

    // ---- HUD（对齐原版 TFrmDlg：DBottom 底板 Prguse[1] 800×251 @ y=349）----
    // 原版布局（屏幕坐标，DBottom.Top = SCREENHEIGHT - 251 = 349）：
    //   血球/魔法球 (40, Top+91) Prguse[4]（武士 lv<26 用 [5] 容器 + [6] 液体 @ (38, Top+90)）
    //   等级位图数字 (660, 496)、经验条 (666, 527)、负重条 (666, 560) —— 均用 Prguse[7]/[30..39]
    //   聊天记录 (208, 470) 374×108（9 行 × 12px）；聊天输入框 (208, 581) 387×12
    //   地图名 (8, 580)
    async _buildHud() {
        const gui = this.manager.winManager.container;
        gui.innerHTML = '';
        // 重进游戏会重建 HUD：先收掉上一轮的活动横幅/倒计时定时器。
        clearTimeout(this._eventBannerTimer);
        clearInterval(this._eventCountdownTimer);
        clearTimeout(this._eventChoiceTimer);

        const HUD_Y = 600 - 251;   // 349

        // HUD 根容器：覆盖整个 800×600，子元素绝对定位；默认不拦截鼠标
        const root = document.createElement('div');
        root.style.cssText = 'position:absolute;left:0;top:0;width:800px;height:600px;pointer-events:none;'
            + 'font-family:SimSun,serif;color:#fff;';
        this.hudEl = root;
        // 状态栏（中毒/幽灵盾等 + 倒计时，本服功能 2026-12-10）：默认开，
        // 系统菜单可关（localStorage jootm2.statusBars）。血球上方空白区，
        // 避开聊天窗与触屏左栏。
        let sbOn = true;
        try { sbOn = localStorage.getItem('jootm2.statusBars') !== '0'; } catch { /* 隐私模式 */ }
        this.statusBars = new StatusBars(root);
        this.statusBars.setVisible(sbOn);
        this._statusBarsOn = sbOn;
        gui.appendChild(root);

        // 面对面交易 / 组队 UI（独立模块，窗口挂在同一个 GUI 容器里随 stage 缩放）
        this.tradePartyUI = new TradePartyUI({
            container: gui, conn: this.conn, scene: this,
            libUrl: (lib, idx) => this._libUrl(lib, idx),
            libTexture: async (lib, idx) => {
                const L = getLib(lib);
                return L ? L.getTexture(idx) : null;
            },
            onLog: (text, color) => this._log(text, color),
            // 原版 OpenDealDlg（FState.pas:5025-5027）强制打开背包并归位 (0,0)；
            // CloseDealDlg 不关背包（交易完背包仍在）
            onTradeOpen: () => {
                if (!this.bagPanel) this._buildBag();
                this.bagPanel.style.left = '0px';
                this.bagPanel.style.top = '0px';
                this.bagPanel.style.display = 'block';
            },
        });

        // 底板 Prguse[1]（800×251）
        this._libUrl('prguse', 1).then((url) => {
            if (!url || !root.isConnected) return;
            const bg = document.createElement('img');
            bg.src = url; bg.draggable = false;
            bg.style.cssText = `position:absolute;left:0;top:${HUD_Y}px;width:800px;height:251px;`;
            root.insertBefore(bg, root.firstChild);
        });

        // 血球/魔法球（canvas：按 HP/MP 比例纵向裁切，液面从下往上）
        const warriorBall = this.self && this.self.job === 0 && this.self.level < 26;
        this.vitalsCanvas = document.createElement('canvas');
        this.vitalsCanvas.width = warriorBall ? 96 : 92;
        this.vitalsCanvas.height = warriorBall ? 92 : 90;
        this.vitalsCanvas.style.cssText = 'position:absolute;'
            + `left:${warriorBall ? 38 : 40}px;top:${HUD_Y + (warriorBall ? 90 : 91)}px;`;
        root.appendChild(this.vitalsCanvas);

        // 等级（位图数字 Prguse[30..39]，8px/位，首位前空 8px；锚点 (660, 496)）
        this.levelCanvas = document.createElement('canvas');
        this.levelCanvas.width = 32;
        this.levelCanvas.height = 14;
        this.levelCanvas.style.cssText = `position:absolute;left:660px;top:${HUD_Y + 147}px;`;
        root.appendChild(this.levelCanvas);

        // 经验条 / 负重条（Prguse[7] 76×13，右端裁宽度）
        this.expBarEl = this._mkHudBar(666, HUD_Y + 178);
        this.loadBarEl = this._mkHudBar(666, HUD_Y + 211);

        // 地图名 + 坐标（屏幕底部）
        this.mapNameEl = document.createElement('div');
        this.mapNameEl.style.cssText = 'position:absolute;left:8px;top:576px;font-size:12px;color:#fff;'
            + 'text-shadow:1px 1px 0 #000;';
        root.appendChild(this.mapNameEl);

        // 系统消息飘字（原版 DrawScrn.pas AddSysMsg：屏幕 (30,40) 起、行距 16、绿色、3 秒、最多 10 条）
        this.sysMsgs = [];
        this.sysMsgEl = document.createElement('div');
        this.sysMsgEl.style.cssText = 'position:absolute;left:30px;top:40px;width:520px;pointer-events:none;'
            + 'font-size:12px;';
        root.appendChild(this.sysMsgEl);

        // 通用活动横幅 / 屏闪 / 倒计时（服务端 eventNotice / eventCountdown）。
        // 纯 DOM 覆盖层：不进 canvas 渲染热路径，pointer-events:none 不挡任何操作。
        this.eventFlashEl = document.createElement('div');
        this.eventFlashEl.style.cssText = 'position:absolute;left:0;top:0;width:800px;height:600px;'
            + 'pointer-events:none;opacity:0;transition:opacity 1000ms ease-out;z-index:25;';
        root.appendChild(this.eventFlashEl);
        this.eventBannerEl = document.createElement('div');
        this.eventBannerEl.style.cssText = 'position:absolute;left:50%;top:76px;'
            + 'transform:translateX(-50%);width:600px;text-align:center;display:none;'
            + 'pointer-events:none;z-index:30;font-family:SimSun,serif;';
        root.appendChild(this.eventBannerEl);
        this.eventCountdownEl = document.createElement('div');
        this.eventCountdownEl.style.cssText = 'position:absolute;left:50%;top:160px;'
            + 'transform:translateX(-50%);text-align:center;display:none;'
            + 'pointer-events:none;z-index:30;font-family:SimSun,serif;font-size:26px;'
            + 'color:#ffd76a;text-shadow:2px 2px 0 #000,0 0 10px #8b1a1a;';
        root.appendChild(this.eventCountdownEl);
        this._eventBannerTimer = 0;
        this._eventCountdownTimer = 0;

        // 活动状态指示器（§10.7）：右上角常驻胶囊（阶段色点+标题+MM:SS 本地
        // 自走），点击展开详情面板。它是唯一可点击的活动 DOM——pointer-events
        // 必须 auto，但不进 canvas 渲染热路径。
        this.eventStatusEl = document.createElement('div');
        this.eventStatusEl.style.cssText = 'position:absolute;right:130px;top:4px;'
            + 'display:none;pointer-events:auto;cursor:pointer;z-index:31;'
            + 'font-family:SimSun,serif;font-size:13px;color:#f2e4c0;'
            + 'text-shadow:1px 1px 0 #000;padding:4px 10px;'
            + 'background:rgba(20,10,6,.88);border:1px solid #b8862f;'
            + 'box-shadow:0 0 0 1px #000;border-radius:3px;white-space:nowrap;';
        this.eventStatusEl.addEventListener('click', () => this._toggleEventStatusPanel());
        root.appendChild(this.eventStatusEl);
        this.eventStatusPanelEl = document.createElement('div');
        this.eventStatusPanelEl.style.cssText = 'position:absolute;right:130px;top:30px;'
            + 'display:none;pointer-events:auto;z-index:31;font-family:SimSun,serif;'
            + 'font-size:13px;color:#f2e4c0;text-shadow:1px 1px 0 #000;'
            + 'min-width:200px;max-width:320px;padding:8px 12px;'
            + 'background:rgba(20,10,6,.94);border:2px solid #b8862f;'
            + 'box-shadow:0 0 0 2px #000,0 4px 18px rgba(0,0,0,.7);';
        root.appendChild(this.eventStatusPanelEl);
        this._eventStatus = null;          // 当前展示的快照 {id,title,phase,...}
        this._eventStatusTimer = 0;        // MM:SS 本地自走
        this._eventStatusPanelOpen = false;

        // 通用活动「二选一」弹窗 + 常驻「加入」小按钮（服务端 eventChoice）。
        // 与 eventStatus 一样是纯 DOM 覆盖层；弹窗必须可点击（pointer-events:auto），
        // 但不进 canvas 渲染热路径。文案/选项全部由服务端下发，前端不判断活动名：
        // 回传用的消息类型也取自消息里的 replyType（服务端指定）。
        this.eventChoiceEl = document.createElement('div');
        this.eventChoiceEl.style.cssText = 'position:absolute;left:50%;top:210px;'
            + 'transform:translateX(-50%);display:none;pointer-events:auto;z-index:33;'
            + 'font-family:SimSun,serif;min-width:320px;max-width:460px;text-align:center;'
            + 'padding:12px 16px;background:rgba(20,10,6,.94);'
            + 'border:2px solid #b8862f;border-radius:4px;'
            + 'box-shadow:0 0 0 2px #000,0 6px 22px rgba(0,0,0,.75);';
        root.appendChild(this.eventChoiceEl);
        this.eventJoinEl = document.createElement('div');
        this.eventJoinEl.style.cssText = 'position:absolute;right:8px;top:130px;'
            + 'display:none;pointer-events:auto;cursor:pointer;z-index:32;'
            + 'font-family:SimSun,serif;font-size:13px;color:#ffd76a;'
            + 'text-shadow:1px 1px 0 #000;padding:4px 10px;'
            + 'background:rgba(20,10,6,.9);border:1px solid #b8862f;'
            + 'border-radius:3px;white-space:nowrap;';
        root.appendChild(this.eventJoinEl);
        this._eventChoice = null;          // {id, choiceId, replyType, options}
        this._eventChoiceTimer = 0;        // 弹窗自动收起（服务端 seconds）

        // 昼夜时段图标（原版 FState.pas:3236-3245 —— Prguse[15]早/[12]白/[13]傍/[14]晚 @ (748, Top+79)）
        // 注意：本服不需要蜡烛照明，因此只画图标，不做任何黑暗/视野渲染
        this.dayIconEl = document.createElement('img');
        this.dayIconEl.draggable = false;
        this.dayIconEl.style.cssText = `position:absolute;left:748px;top:${HUD_Y + 79}px;display:none;`
            + 'image-rendering:pixelated;';
        root.appendChild(this.dayIconEl);
        this._dayBright = -1;
        this._underground = false;   // 地下/矿区：视野恒暗（服务端 map_snapshot 下发）

        // 小地图（原版 PlayScn.pas DrawMiniMap：右上 (SCREENWIDTH-120, 0)、120×120、1 格 = 1 像素）
        this.miniMapCanvas = document.createElement('canvas');
        this.miniMapCanvas.width = 120;
        this.miniMapCanvas.height = 120;
        this.miniMapCanvas.style.cssText = 'position:absolute;left:680px;top:0;width:120px;height:120px;'
            + 'display:none;pointer-events:none;image-rendering:pixelated;';
        root.appendChild(this.miniMapCanvas);
        this._miniMapTex = null;
        this._miniMapScale = 1.5;   // mmap 底图 1.5 像素/格；兜底自生成图 1 像素/格
        this._miniMapStyle = 0;     // 0=关、1=半透明、2=不透明（原版 ViewMiniMapStyle）
        // 大地图 / 系统菜单（原版 TAB 打开地图、切换大小地图、关闭；ESC 关窗口/开系统菜单）
        this._bigMapOpen = false;
        this._bigMapPanel = null;
        this._bigMapCanvas = null;
        this._bigMapTitle = null;
        this._sysMenu = null;
        this._gmPanel = null;   // GM 辅助菜单（仅 GM 账号，G 键 / 系统菜单入口）

        // 聊天记录区（208,470，374×108 = 9 行 × 12px）
        // 原版没有滚动条：固定 9 行窗口 + ChatBoardTop 偏移，↑↓/PgUp/PgDn 滚动（ClMain.pas:1902-1925）
        this.chatLog = document.createElement('div');
        // 背景留空：露出底板 Prguse[1] 自带的白色聊天区（原版就是在白色区域上逐行刷背景色/文字色）
        this.chatLog.style.cssText = 'position:absolute;left:208px;top:470px;width:374px;height:108px;'
            + 'overflow:hidden;pointer-events:auto;font-size:12px;line-height:12px;color:#008000;';
        this.chatLog.addEventListener('wheel', (e) => {
            e.preventDefault();
            e.stopPropagation();
            this._scrollChat(e.deltaY > 0 ? 3 : -3);
        }, { passive: false });
        root.appendChild(this.chatLog);
        this.chatLines = [];      // {text, color}
        this.chatBoardTop = 0;    // 原版 DScreen.ChatBoardTop
        this._renderChat();       // 先渲染 9 个空行，保证固定行高窗口

        // 聊天输入框（208,581，387×12；原版 clSilver 底、默认隐藏，回车/斜杠唤出）
        this.chatInput = document.createElement('input');
        this.chatInput.type = 'text';
        this.chatInput.maxLength = 70;
        this.chatInput.style.cssText = 'position:absolute;left:208px;top:580px;width:387px;height:14px;'
            + 'box-sizing:border-box;background:#c0c0c0;color:#000;border:none;outline:none;'
            + 'font-family:SimSun,serif;font-size:12px;padding:0 2px;pointer-events:auto;display:none;';
        this.chatInput.addEventListener('keydown', (e) => {
            e.stopPropagation();
            // 中文输入法选字中的 Enter 是"确认候选词"，不能当发送（isComposing / keyCode 229）
            if (e.isComposing || e.keyCode === 229) return;
            if (e.key === 'Enter') {
                e.preventDefault();
                this._submitChat();
            } else if (e.key === 'Escape') {
                e.preventDefault();
                this._closeChatInput();
            }
        });
        root.appendChild(this.chatInput);

        // 触屏聊天操作按钮：软键盘的回车/完成键常不触发 keydown，必须有可见的"发送/关闭"兜底。
        // 桌面端保持 display:none，仍用 Enter/Esc；仅触屏开框时显示，位置固定在中部输入框旁。
        const mkChatBtn = (label, fn) => {
            const b = document.createElement('button');
            b.textContent = label;
            b.style.cssText = 'position:absolute;display:none;z-index:81;pointer-events:auto;'
                + 'touch-action:manipulation;border:2px solid #8a7448;background:#241d12;'
                + 'color:#ffe9a8;font-family:SimSun,serif;font-size:16px;'
                + 'box-shadow:0 2px 8px rgba(0,0,0,.5);';
            b.addEventListener('pointerdown', (e) => e.stopPropagation());
            b.addEventListener('mousedown', (e) => { e.stopPropagation(); e.preventDefault(); });
            b.addEventListener('click', (e) => { e.stopPropagation(); fn(); });
            root.appendChild(b);
            return b;
        };
        this.chatSendBtn = mkChatBtn('发送', () => this._submitChat());
        this.chatSendBtn.style.cssText += 'left:628px;top:270px;width:82px;height:38px;';
        this.chatCloseBtn = mkChatBtn('×', () => this._closeChatInput());
        this.chatCloseBtn.style.cssText += 'left:718px;top:270px;width:52px;height:38px;';

        // 右上 4 个功能按钮（按下态 Prguse[8..11]，抬起态烘焙在底板上；坐标相对 DBottom）
        const topBtns = [
            { x: 643, y: 61, icon: 8, tip: '装备', action: () => { this.statePage = 0; this._toggleStateWin(); } },
            { x: 682, y: 41, icon: 9, tip: '背包', action: () => this._toggleBag() },
            { x: 722, y: 21, icon: 10, tip: '技能', action: () => this._openSkillSetup() },
            { x: 764, y: 11, icon: 11, tip: '声音', action: () => this._toggleSound() },
        ];
        for (const b of topBtns) {
            this._addHudButton(root, b.x, HUD_Y + b.y, 24, 24, b.icon, b.tip, b.action);
        }

        // 底板中部/右下按钮（Prguse 128..142，28×13）
        const botBtns = [
            { x: 219, icon: 130, tip: '小地图(V)', action: () => this._toggleMiniMap() },
            { x: 249, icon: 132, tip: '交易', action: () => this.tradePartyUI && this.tradePartyUI.promptTrade() },
            { x: 279, icon: 134, tip: '行会', action: () => this._log('行会功能未开放。') },
            { x: 309, icon: 128, tip: '编组', action: () => this.tradePartyUI && this.tradePartyUI.toggleParty() },
            { x: 339, icon: 142, tip: '在线玩家', action: () => this.tradePartyUI && this.tradePartyUI.toggleOnlineList() },
            // 属性加点：原版只有「有可分配点数」时才显示（且会闪烁），当前没有属性点系统 → 默认隐藏
            { x: 369, icon: 140, tip: '属性加点', hidden: true, action: () => this._log('暂无可分配点数。') },
            { x: 530, icon: 136, tip: '退出角色', action: () => this._backToSelect() },
            { x: 560, icon: 138, tip: '退出游戏', action: () => this._logout() },
        ];
        for (const b of botBtns) {
            const btn = this._addHudButton(root, b.x, HUD_Y + 104, 28, 13, b.icon, b.tip, b.action, true);
            if (b.hidden) {
                btn.style.display = 'none';
            }
        }

        // 药水快捷栏 6 格（原版 DBelt1..6：Left 285/328/371/415/459/503，Top 59，32×29；
        // 图标 WBagItem[Looks] 居中、右下角位图数字 1..6）
        this.quickCellEls = [];
        const quickXs = [285, 328, 371, 415, 459, 503];
        for (let i = 0; i < 6; i++) {
            const cell = document.createElement('div');
            cell.style.cssText = `position:absolute;left:${quickXs[i]}px;top:${HUD_Y + 59}px;width:32px;height:29px;`
                + 'cursor:pointer;pointer-events:auto;overflow:hidden;';
            cell.dataset.quick = String(i);
            cell.dataset.sfx = '0';   // 空格点击原版无声，_refreshQuickSlots 会按实际物品设置
            cell.title = `快捷栏 ${i + 1}`;
            cell.addEventListener('click', () => this._onQuickSlotClick(i));
            // 双击使用（原版 DBelt1DblClick → EatItem）
            cell.addEventListener('dblclick', () => this._useQuickSlot(i));
            root.appendChild(cell);
            const icon = document.createElement('img');
            icon.draggable = false;
            icon.style.cssText = 'position:absolute;left:0;top:0;display:none;';
            cell.appendChild(icon);
            // 格号（原版 PomiTextOut(Left+13, Top+19)，位图数字 Prguse[31..36]）
            const num = document.createElement('canvas');
            num.width = 8;
            num.height = 12;
            num.style.cssText = 'position:absolute;left:13px;top:16px;';
            cell.appendChild(num);
            this._libUrl('prguse', 30 + i + 1).then((url) => {
                if (!url) return;
                const im = new Image();
                im.onload = () => num.getContext('2d').drawImage(im, 0, 0);
                im.src = url;
            });
            this.quickCellEls.push({ cell, icon });
        }

        this._hudKey = null;
        this._hudTexReady = false;
        // 预取 HUD 位图（血球 / 等级数字）。之前这两个 canvas 是 async 函数，
        // 每帧「clearRect → await 取图 → 重画」，纹理未就绪时会留下空白帧（闪）。
        // 现在统一预取，之后全部同步绘制，清空与重画之间不可能被浏览器合成。
        const hudLib = getLib('prguse');
        if (hudLib) {
            const wanted = [4, 5, 6, ...Array.from({ length: 10 }, (_, i) => 30 + i)];
            Promise.all(wanted.map(i => hudLib.getTexture(i).catch(() => null)))
                .then(() => {
                    if (!this.vitalsCanvas || !this.vitalsCanvas.isConnected) return;
                    this._hudTexReady = true;
                    this._hudKey = null;
                    this._renderHud();
                });
        } else {
            this._hudTexReady = true;   // 无图库：按空纹理走，不阻塞 HUD
        }
        this._refreshQuickSlots();
        this._renderHud();

        // 背包窗口（F9）/ 状态窗口（F10）—— 原版 DItemBag / DStateWin
        this._buildStateWin();
        this._buildBag();

        // 在线托管 AutoPilot（一期）——入口收成右上角一个紧凑 split button：
        // 左侧开关（原 id / 语义 / P 键不变），右侧 ▾ 展开档位/不挖肉/离线。
        // 执行逻辑全在服务端，这里只发消息并展示状态回包。
        this._auto = {
            active: false, paused: false, preset: this._loadAutoPreset(),
            noButch: this._loadAutoNoButch(), ignoreDc: this._loadAutoIgnoreDc(),
            status: '', reason: '', route: '', kills: 0, presetNames: {},
            maint: null,
        };
        const autoBar = document.createElement('div');
        autoBar.id = 'autoPilotBar';
        // 触屏（平板）：托管条整组放大——22px 高的按钮手指点不准（2026-11-29 平板优化）。
        const TP = isTouchDevice();
        const A_H = TP ? 40 : 22, A_W = TP ? 122 : 80, A_MW = TP ? 32 : 22;
        autoBar.style.cssText = `position:absolute;left:${TP ? 640 : 690}px;top:120px;`
            + `width:${A_W + A_MW}px;height:${A_H}px;display:flex;pointer-events:auto;`
            + `font-size:${TP ? 15 : 12}px;`;
        this._autoBtn = document.createElement('div');
        this._autoBtn.id = 'autoPilotBtn';
        this._autoBtn.style.cssText = `width:${A_W}px;height:${A_H}px;box-sizing:border-box;`
            + `line-height:${A_H - 2}px;text-align:center;cursor:pointer;color:#ffe9a8;`
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;';
        this._autoBtn.title = '开启/关闭自动托管（P）';
        this._autoBtn.addEventListener('click', () => this._toggleAutopilot());
        autoBar.appendChild(this._autoBtn);
        this._autoMenuBtn = document.createElement('div');
        this._autoMenuBtn.id = 'autoPilotMenuBtn';
        this._autoMenuBtn.style.cssText = `width:${A_MW}px;height:${A_H}px;box-sizing:border-box;`
            + `line-height:${A_H - 2}px;text-align:center;cursor:pointer;color:#ffe9a8;`
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;border-left:none;'
            + `font-size:${TP ? 16 : 11}px;user-select:none;`;
        this._autoMenuBtn.textContent = '▾';
        this._autoMenuBtn.title = '展开/收起托管设置（档位 / 不挖肉 / 离线）';
        this._autoMenuBtn.addEventListener('click', () => this._toggleAutoMenu());
        autoBar.appendChild(this._autoMenuBtn);

        // 折叠设置面板：默认收起，点 ▾ 展开；档位/不挖肉/离线都搬进来。
        const autoMenu = document.createElement('div');
        autoMenu.id = 'autoPilotMenu';
        // 平板：面板向左弹出——右侧 x676~776 是触屏「说/单/图/包」列（y222~320），
        // 原 right:0 会让展开面板压住它们且被 z-index6 的触屏按钮截走点击。
        // 右缘收到 636（维护按钮左缘 640 之前），整块面板落在触屏列左侧。
        autoMenu.style.cssText = `position:absolute;right:${TP ? 158 : 0}px;top:${A_H + 1}px;width:${TP ? 252 : 212}px;`
            + `display:none;flex-direction:column;gap:${TP ? 8 : 5}px;padding:6px;box-sizing:border-box;`
            + 'background:rgba(12,12,12,.92);border:1px solid #8a7a4a;';
        this._autoMenuEl = autoMenu;
        // 2026-12-05 用户拍板：安全/均衡/效率三档收敛为唯一的均衡档，
        // 不再给玩家选择；下方用独立开关控制是否无视保护（原「无视怪物 DC」）。
        const presetRow = document.createElement('div');
        presetRow.style.cssText = `display:flex;align-items:center;gap:6px;height:${A_H}px;color:#ffe9a8;`;
        presetRow.appendChild(document.createTextNode('档位：均衡'));
        autoMenu.appendChild(presetRow);
        // 「不挖肉」独立勾选框：覆盖档位默认（安全/均衡默认挖肉、效率默认不挖）。
        const noButchLabel = document.createElement('label');
        noButchLabel.id = 'autoPilotNoButchLabel';
        noButchLabel.style.cssText = 'display:flex;align-items:center;gap:6px;'
            + `width:100%;height:${A_H}px;box-sizing:border-box;cursor:pointer;color:#ffe9a8;`
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;'
            + `font-size:${TP ? 14 : 11}px;`;
        noButchLabel.title = '勾选后托管任何档位都不挖肉，专注打怪升级';
        this._autoNoButch = document.createElement('input');
        this._autoNoButch.id = 'autoPilotNoButch';
        this._autoNoButch.type = 'checkbox';
        this._autoNoButch.checked = this._auto.noButch;
        this._autoNoButch.style.cssText = `margin:0 0 0 6px;accent-color:#8a7a4a;cursor:pointer;`
            + (TP ? 'width:22px;height:22px;' : '');
        this._autoNoButch.addEventListener('change', () => this._changeNoButch(this._autoNoButch.checked));
        noButchLabel.appendChild(this._autoNoButch);
        noButchLabel.appendChild(document.createTextNode('不挖肉'));
        autoMenu.appendChild(noButchLabel);

        // 「无视保护」独立开关（原「无视怪物DC」，2026-12-07 用户拍板改名）：
        // 勾选后选怪不再跳过 Boss 名单、高 DC 怪与高等级血牛，什么怪都会打；
        // 守卫/练功师（autopilot.GUARD_AVOID）仍永久豁免，不随开关放开。
        // 与离线修炼共用同一偏好（localStorage），但各自发自己的消息。
        const ignoreDcLabel = document.createElement('label');
        ignoreDcLabel.id = 'autoPilotIgnoreDcLabel';
        ignoreDcLabel.style.cssText = noButchLabel.style.cssText;
        ignoreDcLabel.title = '勾选后不再跳过 Boss 与高等级血牛，什么怪都会打'
            + '（守卫/练功师仍豁免）；死亡风险自负';
        this._autoIgnoreDc = document.createElement('input');
        this._autoIgnoreDc.id = 'autoPilotIgnoreDc';
        this._autoIgnoreDc.type = 'checkbox';
        this._autoIgnoreDc.checked = this._auto.ignoreDc;
        this._autoIgnoreDc.style.cssText = this._autoNoButch.style.cssText;
        this._autoIgnoreDc.addEventListener('change', () => this._changeIgnoreDc(this._autoIgnoreDc.checked));
        ignoreDcLabel.appendChild(this._autoIgnoreDc);
        ignoreDcLabel.appendChild(document.createTextNode('无视保护'));
        autoMenu.appendChild(ignoreDcLabel);

        // 「离线」入口：打开/关闭离线修炼面板（docs/OFFLINE-AFK-PROTOCOL.md）。
        // 不占快捷键；执行逻辑全在服务端，前端只发 afk 三动作并渲染回包。
        this._afk = { state: null, panel: null, reportPanel: null };
        this._afkBtn = document.createElement('div');
        this._afkBtn.id = 'afkBtn';
        this._afkBtn.style.cssText = `width:100%;height:${A_H}px;box-sizing:border-box;`
            + `line-height:${A_H - 2}px;text-align:center;cursor:pointer;color:#ffe9a8;`
            + `font-size:${TP ? 14 : 12}px;`
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;';
        this._afkBtn.textContent = '离线修炼';
        this._afkBtn.title = '离线修炼：设定计划后，下线自动开始修炼';
        this._afkBtn.addEventListener('click', () => {
            this._closeAutoMenu();   // 收起设置面板，避免和离线面板叠在一起
            this._toggleAfkPanel();
        });
        autoMenu.appendChild(this._afkBtn);
        autoBar.appendChild(autoMenu);
        root.appendChild(autoBar);

        // 「一键维护」拆成两个按钮（用户 2026-11-28 item 4）：
        //  - 修装备：原流程（卖肉 + 找本图商人修理身上装备）；
        //  - 清理背包：按离线挂机算法清包（错药→肉→低价杂物→丢垃圾），
        //    本图商人就地交易，不跨图。
        // 维护与托管是两回事：不开托管也能点（执行全在服务端 MaintDriver，
        // action=maint/clean），手动操作自动中断。
        // 触屏（平板）：整组放大，但「修装备/清理背包」改成横向并排一行（top=168），
        // 不再纵向堆到 top=214 —— 那里正好撞上触屏「说/图」按钮 (y222~268)。
        // 并排后两个按钮占 x640~794,y168~208，与右侧触屏列 y222 起留出 14px 间隔。
        const MB_W = TP ? 76 : 102, MB_L = TP ? 640 : 690;
        const MB_T1 = TP ? 168 : 148, MB_T2 = TP ? 168 : 172, MB_H = A_H;
        const MB_X2 = TP ? MB_L + MB_W + 2 : MB_L;
        this._maintBtn = document.createElement('div');
        this._maintBtn.id = 'autoPilotMaintBtn';
        this._maintBtn.style.cssText = `position:absolute;left:${MB_L}px;top:${MB_T1}px;`
            + `width:${MB_W}px;height:${MB_H}px;box-sizing:border-box;line-height:${MB_H - 2}px;`
            + `text-align:center;cursor:pointer;color:#ffe9a8;font-size:${TP ? 15 : 12}px;`
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;'
            + 'pointer-events:auto;user-select:none;';
        this._maintBtn.textContent = '修装备';
        this._maintBtn.title = '一键维护：卖掉背包里的肉，找本图商人修理身上装备（武器/衣服/头盔/项链/戒指/手镯）；无需开启托管';
        this._maintBtn.addEventListener('click', () => this._startMaint());
        root.appendChild(this._maintBtn);

        this._cleanBtn = document.createElement('div');
        this._cleanBtn.id = 'autoPilotCleanBtn';
        this._cleanBtn.style.cssText = `position:absolute;left:${MB_X2}px;top:${MB_T2}px;`
            + `width:${MB_W}px;height:${MB_H}px;box-sizing:border-box;line-height:${MB_H - 2}px;`
            + `text-align:center;cursor:pointer;color:#ffe9a8;font-size:${TP ? 15 : 12}px;`
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;'
            + 'pointer-events:auto;user-select:none;';
        this._cleanBtn.textContent = '清理背包';
        this._cleanBtn.title = '清理背包：按离线挂机同款算法——卖掉错药/肉/低价杂物，商人收不了的垃圾直接丢；本图交易不跨图';
        this._cleanBtn.addEventListener('click', () => this._startClean());
        root.appendChild(this._cleanBtn);

        this._autoStatusEl = document.createElement('div');
        this._autoStatusEl.id = 'autoPilotStatus';
        // 状态条贴画面最底边（HUD_Y=349），一条细带，不再横贯视野中上部。
        this._autoStatusEl.style.cssText = 'position:absolute;left:0;top:329px;'
            + 'width:800px;height:20px;line-height:20px;text-align:center;font-size:12px;'
            + 'color:#ffe9a8;background:rgba(0,0,0,.55);border-top:1px solid rgba(180,150,80,.45);'
            + 'text-shadow:1px 1px 0 #000;pointer-events:none;display:none;';
        root.appendChild(this._autoStatusEl);
        this._renderAuto();
        // 重进游戏时向服务端问一次：托管状态不落库，正常一定是「未开启」。
        this.conn.send('autopilot', { action: 'status' });

        // 进游戏给一次快捷键提示（原版靠玩家口口相传，这里直接列出，避免"不知道怎么打开"）
        this._log('[提示] Tab 大地图 / V 小地图 / Esc 系统菜单 / F9 背包 / F10 状态 / F11 技能 / P 自动托管', '#e8d9b0');
    }

    /**
     * HUD 按钮。
     * - alwaysShow=false（右上 4 个 8..11）：原版只在按下时画 FaceIndex，抬起态烘焙在底板上；
     * - alwaysShow=true（底部一排 128..142）：原版 DBotGroupDirectPaint 抬起画 N、按下画 N+1。
     */
    _addHudButton(root, x, y, w, h, iconIdx, tip, action, alwaysShow) {
        const btn = document.createElement('div');
        btn.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;`
            + 'cursor:pointer;pointer-events:auto;';
        btn.title = tip;
        root.appendChild(btn);
        const mkImg = (idx, shown) => {
            const img = document.createElement('img');
            img.draggable = false;
            img.style.cssText = 'position:absolute;left:0;top:0;width:100%;height:100%;'
                + `display:${shown ? 'block' : 'none'};`;
            btn.appendChild(img);
            this._libUrl('prguse', idx).then((url) => { if (url && img.isConnected) img.src = url; });
            return img;
        };
        if (alwaysShow) {
            const upImg = mkImg(iconIdx, true);       // 抬起态 N
            const downImg = mkImg(iconIdx + 1, false); // 按下态 N+1
            btn.addEventListener('mousedown', () => { upImg.style.display = 'none'; downImg.style.display = 'block'; });
            btn.addEventListener('mouseup', () => { upImg.style.display = 'block'; downImg.style.display = 'none'; });
            btn.addEventListener('mouseleave', () => { upImg.style.display = 'block'; downImg.style.display = 'none'; });
        } else {
            const downImg = mkImg(iconIdx, false);
            btn.addEventListener('mousedown', () => { downImg.style.display = 'block'; });
            btn.addEventListener('mouseup', () => { downImg.style.display = 'none'; });
            btn.addEventListener('mouseleave', () => { downImg.style.display = 'none'; });
        }
        btn.addEventListener('click', () => action());
        return btn;
    }

    // ---- 在线托管 AutoPilot（一期）：只做开关/档位/状态展示 --------------
    // 硬约束：托管实例只存在于服务端内存、绑真人会话；断线即停且不落库。
    // 前端只保存「上次选了哪一档」这个偏好，重进游戏永远是未开启状态。
    _loadAutoPreset() {
        // 三档已收敛为一档；旧存档里残留的 safe/efficient 一律不再读取。
        return 'balanced';
    }

    _saveAutoPreset(key) {
        // 保留方法兼容调用点，档位已固定，无需再写 localStorage。
        void key;
    }

    _loadAutoNoButch() {
        try { return localStorage.getItem('jootm2.autopilotNoButch') === '1'; }
        catch { return false; }
    }

    _saveAutoNoButch(on) {
        try { localStorage.setItem('jootm2.autopilotNoButch', on ? '1' : '0'); }
        catch { /* 隐私模式 */ }
    }

    _loadAutoIgnoreDc() {
        try { return localStorage.getItem('jootm2.autopilotIgnoreDc') === '1'; }
        catch { return false; }
    }

    _saveAutoIgnoreDc(on) {
        try { localStorage.setItem('jootm2.autopilotIgnoreDc', on ? '1' : '0'); }
        catch { /* 隐私模式 */ }
    }

    /** 展开/收起托管设置面板（档位/不挖肉/离线）。 */
    _toggleAutoMenu() {
        if (!this._autoMenuEl) return;
        const show = this._autoMenuEl.style.display !== 'block';
        this._autoMenuEl.style.display = show ? 'block' : 'none';
        // 面板展开会盖住下方维护按钮：收起时才显示它
        if (this._maintBtn) this._maintBtn.style.display = show ? 'none' : 'block';
        if (this._autoMenuBtn) this._autoMenuBtn.textContent = show ? '▴' : '▾';
    }

    /** 收起托管设置面板（点离线入口时调用）。 */
    _closeAutoMenu() {
        if (!this._autoMenuEl) return;
        this._autoMenuEl.style.display = 'none';
        if (this._maintBtn) this._maintBtn.style.display = 'block';
        if (this._autoMenuBtn) this._autoMenuBtn.textContent = '▾';
    }

    _toggleAutopilot() {
        if (!this._auto) return;
        // item 11（2026-11-28 平板/微信「一托管就没生效」主嫌）：按钮文案要等
        // autopilotState 回包才翻转，弱网 RTT 下玩家连点两下 = on 后立刻 off。
        // 连点去抖 600ms + 本地立即乐观翻转（回包仍是权威态，会被纠正）。
        const now = Date.now();
        if (now - (this._autoToggleAt || 0) < 600) return;
        this._autoToggleAt = now;
        const turningOn = !this._auto.active;
        if (turningOn) {
            this._auto.active = true;
            this._auto.status = '启动中…';
            this._auto.reason = '';
        } else {
            this._auto.active = false;
            this._auto.status = '已停止';
        }
        let sent;
        if (turningOn) {
            sent = this.conn.send('autopilot', { action: 'on', preset: this._auto.preset,
                                                 noButch: this._auto.noButch,
                                                 ignoreDc: this._auto.ignoreDc });
        } else {
            sent = this.conn.send('autopilot', { action: 'off' });
        }
        if (!sent) {
            // 连接已死：send 静默失败必须可见（旧实现毫无反馈=「没生效」）
            this._auto.active = false;
            this._auto.status = '';
            this._auto.reason = '连接已断开';
            this._renderAuto();
            this._log('[托管] 连接已断开，无法操作托管，请重新进入', '#c04040');
        }
    }

    /** 一键维护：发 maint 动作（服务端未开托管会先开再维护）。 */
    _startMaint() {
        if (!this._auto) return;
        if (!this.conn.send('autopilot', { action: 'maint' })) {
            this._log('[维护] 连接已断开，无法开始维护', '#c04040');
        }
    }

    _startClean() {
        if (!this._auto) return;
        if (!this.conn.send('autopilot', { action: 'clean' })) {
            this._log('[清理] 连接已断开，无法开始清理', '#c04040');
        }
    }

    _changeNoButch(on) {
        if (!this._auto) return;
        this._auto.noButch = !!on;
        this._saveAutoNoButch(this._auto.noButch);
        this.conn.send('autopilot', { action: 'option', noButch: this._auto.noButch });
        this._renderAuto();
    }

    _changeIgnoreDc(on) {
        if (!this._auto) return;
        this._auto.ignoreDc = !!on;
        this._saveAutoIgnoreDc(this._auto.ignoreDc);
        // 未开启托管时只存偏好，下次开启时随 on 消息一并下发。
        if (this._auto.active) {
            this.conn.send('autopilot', { action: 'option', ignoreDc: this._auto.ignoreDc });
        }
        this._renderAuto();
    }

    _changeAutoPreset(key) {
        if (!this._auto) return;
        this._auto.preset = 'balanced';
        this._saveAutoPreset(this._auto.preset);
        if (this._auto.active) this.conn.send('autopilot', { action: 'preset', preset: this._auto.preset });
        this._renderAuto();
    }

    /** 手动动作立即接管：本地状态先停，服务端收到动作消息也会兜底暂停。 */
    _takeOverAuto() {
        if (!this._auto || !this._auto.active) return;
        this._auto.active = false;
        this._auto.paused = true;
        this._auto.reason = '手动操作，已接管';
        this._renderAuto();
        this.conn.send('autopilot', { action: 'pause' });
    }

    _onAutoState(msg) {
        const a = this._auto;
        if (!a) return;
        a.active = !!msg.active;
        a.paused = !!msg.paused;
        a.preset = msg.preset || a.preset;
        a.noButch = !!msg.noButch;
        a.ignoreDc = !!msg.ignoreDc;
        a.status = msg.status || '';
        a.reason = msg.reason || '';
        a.route = msg.route || '';
        a.kills = msg.kills || 0;
        // 维护独立于托管：状态随 autopilotState.maint 字段推送
        a.maint = msg.maint || null;
        if (Array.isArray(msg.presets) && msg.presets.length) {
            a.presetNames = {};
            for (const pr of msg.presets) a.presetNames[pr.id] = pr.name;
        }
        if (msg.ok === false && msg.reason) this._log(`[托管] ${msg.reason}`, '#c04040');
        this._saveAutoPreset(a.preset);
        this._saveAutoNoButch(a.noButch);
        this._saveAutoIgnoreDc(a.ignoreDc);
        this._renderAuto();
    }

    _renderAuto() {
        const a = this._auto;
        if (!a || !this._autoBtn || !this._autoStatusEl) return;
        this._autoBtn.textContent = a.active ? '停止 [P]' : '托管 [P]';
        this._autoBtn.style.color = a.active ? '#ffd0d0' : '#ffe9a8';
        if (this._autoNoButch) this._autoNoButch.checked = a.noButch;
        if (this._autoIgnoreDc) this._autoIgnoreDc.checked = a.ignoreDc;
        const maintOn = !!(a.maint && a.maint.running);
        const cleanOn = maintOn && a.maint.mode === 'clean';
        if (this._maintBtn) {
            this._maintBtn.textContent = (maintOn && !cleanOn) ? '维护中…' : '修装备';
            this._maintBtn.style.color = (maintOn && !cleanOn) ? '#9fd09f' : '#ffe9a8';
        }
        if (this._cleanBtn) {
            this._cleanBtn.textContent = cleanOn ? '清理中…' : '清理背包';
            this._cleanBtn.style.color = cleanOn ? '#9fd09f' : '#ffe9a8';
        }
        const fallback = { safe: '安全', balanced: '均衡', efficient: '效率' };
        const name = a.presetNames[a.preset] || fallback[a.preset] || a.preset;
        let text = '';
        if (a.active) {
            text = `托管中 · ${name}档 · ${a.noButch ? '不挖肉' : '挖肉'}`
                + ` · ${a.ignoreDc ? '无视保护' : '按保护选怪'}`
                + ` · ${a.status || '搜索中'} · 手动操作自动接管`;
        } else if (a.paused) {
            text = `托管已暂停 · ${a.reason || '手动接管'} · 按 P 恢复`;
        }
        // 维护条独立显示（维护与托管是两回事，可能只有维护没有托管）
        if (maintOn) {
            const tag = cleanOn ? '清理' : '维护';
            text = (text ? text + '　|　' : '')
                + `${tag}中 · ${(a.maint.status || '').replace(/^(维护|清理)\s*·\s*/, '') || '进行中'} · 手动操作自动中断`;
        }
        if (text) {
            this._autoStatusEl.textContent = text;
            this._autoStatusEl.style.display = 'block';
        } else {
            this._autoStatusEl.style.display = 'none';
        }
    }

    // ---- 离线修炼 Offline AFK（docs/OFFLINE-AFK-PROTOCOL.md）------------
    // 计划在下线后生效：设定后角色照常在线玩，断线瞬间服务端 promote() 接管。
    // 前端只做 info 渲染 / start / stop 三件事，余额靠找玛法领路人领取。
    _toggleAfkPanel() {
        if (!this._afk || !this.hudEl) return;
        this._buildAfkPanel();
        const show = this._afk.panel.style.display !== 'block';
        this._afk.panel.style.display = show ? 'block' : 'none';
        if (show) {
            this._renderAfk();
            this.conn.send('afk', { action: 'info' });
        }
    }

    _buildAfkPanel() {
        if (this._afk.panel || !this.hudEl) return;
        // 触屏（平板）：面板按钮/输入框放大到可点按尺寸
        const TP = isTouchDevice();
        const RH = TP ? 36 : 22, FS = TP ? 14 : 12;
        const p = document.createElement('div');
        p.id = 'afkPanel';
        p.style.cssText = 'position:absolute;left:430px;top:150px;width:340px;'
            + 'background:rgba(8,10,14,0.94);border:2px solid #8a7448;box-sizing:border-box;'
            + 'pointer-events:auto;display:none;z-index:70;font-family:SimSun,serif;color:#e8d9b0;'
            + `font-size:${FS}px;line-height:20px;padding-bottom:8px;`;
        const title = document.createElement('div');
        title.style.cssText = 'height:24px;line-height:24px;padding-left:10px;'
            + `font-size:${FS + 1}px;`
            + 'color:#ffe9a8;background:#241d12;border-bottom:1px solid #8a7448;';
        title.textContent = '离线修炼';
        p.appendChild(title);
        const closeBtn = document.createElement('div');
        closeBtn.textContent = '×';
        closeBtn.style.cssText = `position:absolute;left:${TP ? 308 : 320}px;top:0;width:${TP ? 28 : 20}px;`
            + `height:${TP ? 32 : 24}px;line-height:${TP ? 30 : 22}px;text-align:center;`
            + `cursor:pointer;color:#c9b98a;font-size:${TP ? 20 : 14}px;`;
        closeBtn.title = '关闭';
        closeBtn.addEventListener('click', () => { p.style.display = 'none'; });
        p.appendChild(closeBtn);

        const mkRow = (label) => {
            const row = document.createElement('div');
            row.style.cssText = 'padding:2px 10px 0 10px;';
            row.appendChild(document.createTextNode(label));
            p.appendChild(row);
            return row;
        };
        const balRow = mkRow('余额：');
        const balSpan = document.createElement('span');
        balSpan.id = 'afkBalance';
        balSpan.style.color = '#ffe9a8';
        balSpan.textContent = '…';
        balRow.appendChild(balSpan);

        const usedRow = mkRow('今日已用：');
        const usedSpan = document.createElement('span');
        usedSpan.id = 'afkUsed';
        usedSpan.style.color = '#ffe9a8';
        usedSpan.textContent = '…';
        usedRow.appendChild(usedSpan);

        const mapRow = mkRow('当前地图：');
        const mapSpan = document.createElement('span');
        mapSpan.id = 'afkMap';
        mapSpan.style.color = '#ffe9a8';
        mapSpan.textContent = '…';
        mapRow.appendChild(mapSpan);

        const modeRow = document.createElement('div');
        modeRow.style.cssText = 'padding:4px 10px 0 10px;display:flex;align-items:center;gap:6px;';
        modeRow.appendChild(document.createTextNode('修炼模式：'));
        const modeSel = document.createElement('select');
        modeSel.id = 'afkMode';
        modeSel.style.cssText = `height:${RH - 4}px;background:rgba(16,16,16,.75);`
            + `color:#ffe9a8;border:1px solid #8a7a4a;font-size:${FS}px;`;
        for (const [v, label] of [['hunt', '打怪修炼'], ['mine', '挖矿（比奇矿区）']]) {
            const opt = document.createElement('option');
            opt.value = v; opt.textContent = label;
            modeSel.appendChild(opt);
        }
        modeRow.appendChild(modeSel);
        p.appendChild(modeRow);

        const presetRow = document.createElement('div');
        presetRow.style.cssText = 'padding:4px 10px 0 10px;display:flex;align-items:center;gap:6px;';
        presetRow.appendChild(document.createTextNode('策略档：均衡'));
        presetRow.appendChild(document.createTextNode('修炼分钟：'));
        const minutes = document.createElement('input');
        minutes.id = 'afkMinutes';
        minutes.type = 'number';
        minutes.min = '10';
        minutes.max = '720';
        minutes.value = '240';
        minutes.style.cssText = `width:${TP ? 64 : 56}px;height:${RH - 4}px;box-sizing:border-box;`
            + 'font-family:SimSun,serif;'
            + `font-size:${FS}px;color:#ffe9a8;`
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;';
        minutes.addEventListener('keydown', (e) => e.stopPropagation());
        presetRow.appendChild(minutes);
        p.appendChild(presetRow);

        // 「无视保护」开关：与在线托管共用同一偏好，随 afk start 消息下发。
        const dcLabel = document.createElement('label');
        dcLabel.id = 'afkIgnoreDcLabel';
        dcLabel.style.cssText = `padding:4px 10px 0 10px;display:flex;align-items:center;`
            + `gap:6px;font-size:${FS}px;color:#ffe9a8;cursor:pointer;`;
        dcLabel.title = '勾选后离线修炼不再跳过 Boss 与高等级血牛，什么怪都会打'
            + '（守卫/练功师仍豁免）；死亡风险自负';
        const dcBox = document.createElement('input');
        dcBox.id = 'afkIgnoreDc';
        dcBox.type = 'checkbox';
        dcBox.checked = this._loadAutoIgnoreDc();
        dcBox.style.cssText = 'margin:0;accent-color:#8a7a4a;cursor:pointer;'
            + (TP ? 'width:20px;height:20px;' : '');
        dcBox.addEventListener('change', () => {
            this._saveAutoIgnoreDc(dcBox.checked);
            if (this._auto) this._auto.ignoreDc = dcBox.checked;
        });
        dcLabel.appendChild(dcBox);
        dcLabel.appendChild(document.createTextNode('无视保护（什么怪都打）'));
        p.appendChild(dcLabel);

        const btnRow = document.createElement('div');
        btnRow.style.cssText = 'padding:6px 10px 0 10px;';
        const setBtn = document.createElement('div');
        setBtn.id = 'afkSetBtn';
        setBtn.style.cssText = `width:${TP ? 130 : 100}px;height:${RH}px;box-sizing:border-box;`
            + `line-height:${RH - 2}px;text-align:center;cursor:pointer;color:#ffe9a8;`
            + `font-size:${FS}px;`
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;';
        setBtn.textContent = '设定计划';
        setBtn.addEventListener('click', () => this._submitAfkPlan());
        btnRow.appendChild(setBtn);
        p.appendChild(btnRow);

        const reasonEl = document.createElement('div');
        reasonEl.id = 'afkReason';
        reasonEl.style.cssText = 'padding:2px 10px 0 10px;color:#d06060;min-height:0;'
            + 'white-space:normal;';
        p.appendChild(reasonEl);

        const note = document.createElement('div');
        note.style.cssText = 'padding:4px 10px 0 10px;color:#9fb08a;white-space:normal;';
        note.textContent = '下线后自动开始修炼，找比奇城玛法领路人领取时长。';
        p.appendChild(note);

        p.addEventListener('mousedown', (e) => e.stopPropagation());
        this.hudEl.appendChild(p);
        this._afk.panel = p;
    }

    /** 当前地图（中文 title 优先）与内部编号（黑名单比对用）。 */
    _afkMapInfo() {
        const sm = (this.snapshot && this.snapshot.map) || {};
        return { title: sm.title || sm.name || '未知地图', name: String(sm.name ?? '') };
    }

    _renderAfk() {
        if (!this._afk || !this._afk.panel) return;
        const st = this._afk.state;
        const bal = document.getElementById('afkBalance');
        const used = document.getElementById('afkUsed');
        const mapSpan = document.getElementById('afkMap');
        const reason = document.getElementById('afkReason');
        const setBtn = document.getElementById('afkSetBtn');
        const dcBox = document.getElementById('afkIgnoreDc');
        const modeSel = document.getElementById('afkMode');
        if (dcBox) dcBox.checked = this._loadAutoIgnoreDc();
        if (!bal || !setBtn) return;
        if (st) {
            if (modeSel && (st.mode === 'mine' || st.mode === 'hunt')) {
                modeSel.value = st.mode;
            }
            bal.textContent = `${st.balance} / ${st.poolCap} 分钟`;
            used.textContent = `${st.usedToday} / ${st.dailyLimit} 分钟`
                + (st.claimable ? '（今日还可领取）' : '（今日已领取）');
            const m = this._afkMapInfo();
            const allowed = st.excludedMaps ? !st.excludedMaps.includes(m.name) : true;
            mapSpan.textContent = `${m.title}（${allowed ? '允许离线修炼' : '禁止离线修炼'}）`;
            mapSpan.style.color = allowed ? '#ffe9a8' : '#d06060';
            if (dcBox && st.plan && typeof st.plan.ignoreDc === 'boolean') {
                dcBox.checked = !!st.plan.ignoreDc;
            }
            if (st.plan && st.plan.minutes) {
                const mi = document.getElementById('afkMinutes');
                if (mi && document.activeElement !== mi) mi.value = st.plan.minutes;
            }
            setBtn.textContent = st.plan ? '取消计划' : '设定计划';
            reason.textContent = this._afk.lastReason || '';
        } else {
            setBtn.textContent = '设定计划';
        }
    }

    _submitAfkPlan() {
        if (!this._afk) return;
        const st = this._afk.state;
        if (st && st.plan) {
            this.conn.send('afk', { action: 'stop' });
            return;
        }
        const mi = document.getElementById('afkMinutes');
        const dcBox = document.getElementById('afkIgnoreDc');
        const modeSel = document.getElementById('afkMode');
        const minutes = mi ? Math.floor(Number(mi.value) || 0) : 240;
        const mode = modeSel ? modeSel.value : 'hunt';
        this.conn.send('afk', {
            action: 'start',
            minutes,
            preset: mode === 'mine' ? 'mine' : 'balanced',
            ignoreDc: !!(dcBox && dcBox.checked),
        });
    }

    _onAfkState(msg) {
        if (!this._afk) return;
        this._afk.state = msg;
        this._afk.lastReason = (msg.ok === false && msg.reason) ? msg.reason : '';
        if (msg.ok === false && msg.reason) this._log(`[离线修炼] ${msg.reason}`, '#c04040');
        this._renderAfk();
    }

    /** 登录时服务端推送的结算报告：弹一次性汇总弹窗，确认后关闭。 */
    _onAfkReport(msg) {
        if (!this._afk || !this.hudEl) return;
        const reports = Array.isArray(msg.reports) ? msg.reports : [];
        if (!reports.length) return;
        this._afk.reportPanel?.remove();
        const p = document.createElement('div');
        p.id = 'afkReportPanel';
        p.style.cssText = 'position:absolute;left:220px;top:170px;width:360px;'
            + 'background:rgba(8,10,14,0.94);border:2px solid #8a7448;box-sizing:border-box;'
            + 'pointer-events:auto;z-index:90;font-family:SimSun,serif;color:#e8d9b0;'
            + 'font-size:12px;line-height:18px;padding-bottom:8px;';
        const title = document.createElement('div');
        title.style.cssText = 'height:24px;line-height:24px;padding-left:10px;font-size:13px;'
            + 'color:#ffe9a8;background:#241d12;border-bottom:1px solid #8a7448;';
        title.textContent = '离线修炼报告';
        p.appendChild(title);
        const list = document.createElement('div');
        list.style.cssText = 'padding:6px 10px 0 10px;max-height:150px;overflow-y:auto;white-space:normal;';
        for (const rep of reports) {
            const line = document.createElement('div');
            line.style.cssText = 'padding:1px 0;color:#e8d9b0;';
            if (Number(rep.minutes) <= 0) {
                // 纯通知条目（重启续挂/未能开启等）：只显示 notice/reason 文本
                line.textContent = `· ${rep.notice || rep.reason || ''}`;
                line.style.color = '#9fb08a';
            } else {
                const gold = Number(rep.gold_delta) || 0;
                line.textContent = `· 修炼 ${rep.minutes} 分钟 · 经验 +${rep.exp_gained}`
                    + ` · 击杀 ${rep.kills} · 金币 ${gold >= 0 ? '+' : ''}${gold}`
                    + ` · 死亡 ${rep.deaths} 次${rep.reason ? ` ｜ ${rep.reason}` : ''}`;
            }
            list.appendChild(line);
        }
        p.appendChild(list);
        const okBtn = document.createElement('div');
        okBtn.id = 'afkReportOk';
        okBtn.textContent = '知道了';
        okBtn.style.cssText = 'margin:8px auto 0 auto;width:80px;height:22px;box-sizing:border-box;'
            + 'line-height:20px;text-align:center;cursor:pointer;color:#ffe9a8;'
            + 'background:rgba(16,16,16,.75);border:1px solid #8a7a4a;';
        okBtn.addEventListener('click', () => {
            p.remove();
            if (this._afk) this._afk.reportPanel = null;
        });
        p.appendChild(okBtn);
        p.addEventListener('mousedown', (e) => e.stopPropagation());
        this.hudEl.appendChild(p);
        this._afk.reportPanel = p;
    }

    /** 音效开关（原版 TogglePlaySoundEffect）→ 交给 SoundManager（含 BGM 与持久化）。 */
    _toggleSound() {
        const on = sound.toggle();
        this._log(on ? '[系统] 音效已开启。' : '[系统] 音效已关闭。');
    }

    /**
     * 免蜡开关：原版 MShare.pas ``g_boForceNotViewFog``，
     * ``PlayScn.pas:1471`` 的 ``if g_boViewFog and not g_boForceNotViewFog``。
     * 打开后完全跳过 ApplyLightMap + DrawFog，画面恒亮（老玩家俗称「免蜡」）。
     */
    _toggleNoFog() {
        this._noFog = !this._noFog;
        try { localStorage.setItem('jootm2.noFog', this._noFog ? '1' : '0'); } catch { /* 隐私模式 */ }
        if (this.mapActor) this.mapActor.forceNotViewFog = this._noFog;
        if (this._syncFogBtn) this._syncFogBtn();
        this._log(this._noFog
            ? '[系统] 免蜡已开启：视野全亮，不再受黑暗/火把限制。'
            : '[系统] 免蜡已关闭：黑暗区域需要蜡烛、火把或火墙照明。');
    }

    /** 头顶 HUD 开关统一入口：写 localStorage + 热更新 MapActor + 刷新菜单文字。 */
    _setHudPref(key, value, label) {
        this._hudMode[key] = value;
        const storageKey = {
            enhanced: 'jootm2.hudEnhanced',
            showHpLabel: 'jootm2.showHpLabel',
            hoverNamesOnly: 'jootm2.nameOnFocusOnly',
            showVitalNumbers: 'jootm2.showVitalNumbers',
        }[key];
        try { localStorage.setItem(storageKey, value ? '1' : '0'); } catch { /* 隐私模式 */ }
        if (this.mapActor) this.mapActor.hudMode = this._hudMode;
        // 血球数字开关不改变 hp/mp 数值，_renderHud 的 _hudKey 判重会跳过重绘；
        // 切换时强制作废一次缓存，数字立刻出现/消失，不用等下一次掉血。
        if (key === 'showVitalNumbers') {
            this._hudKey = null;
            this._renderHud?.();
        }
        this._syncHudBtn?.();
        this._syncHpBtn?.();
        this._syncNameBtn?.();
        this._syncVitalBtn?.();
        this._log(`[系统] ${label}：${value ? '开' : '关'}`);
    }

    _toggleHudEnhanced() {
        this._setHudPref('enhanced', !this._hudMode.enhanced,
            '名字/血条类别增强');
    }

    _toggleHpLabelMode() {
        this._setHudPref('showHpLabel', !this._hudMode.showHpLabel,
            '头顶血条全显示');
    }

    _toggleNameMode() {
        this._setHudPref('hoverNamesOnly', !this._hudMode.hoverNamesOnly,
            '名字仅在悬停时显示');
    }

    /** 左侧血球/魔法球数字（2026-12-04 用户要求）：默认开，菜单可关回原版纯图形。 */
    _toggleVitalNumbers() {
        this._setHudPref('showVitalNumbers', !this._hudMode.showVitalNumbers,
            '血球/魔法球数字');
    }

    /** 名字显示风格：原版（默认）/ 当前改良。切换即时生效并持久化。 */
    _toggleNameStyle() {
        const next = this._hudMode.nameStyle === 'current' ? 'original' : 'current';
        this._hudMode.nameStyle = next;
        try { localStorage.setItem('jootm2.nameStyle', next); } catch { /* 隐私模式 */ }
        if (this.mapActor) this.mapActor.hudMode = this._hudMode;
        this._syncStyleBtn?.();
        this._log(`[系统] 名字显示风格：${next === 'original'
            ? '原版（选中显示·名字在躯干·无等级·血条带数字）'
            : '当前改良（头顶全显示·带等级）'}`);
    }

    /** 返回人物选择（原版 Alt-X / 退出角色）：保持登录态与 WS 连接。 */
    _backToSelect() {
        this.conn.send('backToSelect');
    }

    /** 退出游戏：浏览器里没有「关闭客户端」，统一回人物选择，避免断连后卡在场景里。 */
    _logout() {
        this._backToSelect();
    }

    /** 经验/负重条：Prguse[7]（76×13），靠裁宽度表现比例。 */
    _mkHudBar(x, y) {
        const el = document.createElement('div');
        el.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:0;height:13px;`
            + 'background-repeat:no-repeat;background-position:left center;background-size:76px 13px;';
        this._libUrl('prguse', 7).then((url) => {
            if (url && el.isConnected) el.style.backgroundImage = `url(${url})`;
        });
        this.hudEl.appendChild(el);
        return el;
    }

    /** 刷新药水快捷栏：按 makeIndex 从背包取 looks 画居中图标（原版 DBelt1DirectPaint）。 */
    _refreshQuickSlots() {
        if (!this.quickCellEls || !this.self) return;
        const p = this.self;
        const qs = p.quickSlots || [];
        for (let i = 0; i < this.quickCellEls.length; i++) {
            const { cell, icon } = this.quickCellEls[i];
            const mi = qs[i] || 0;
            const it = mi > 0 ? (p.items || []).find(x => x.makeIndex === mi) : null;
            if (!it) {
                icon.style.display = 'none';
                icon.removeAttribute('src');
                cell.title = `快捷栏 ${i + 1}（空）`;
                cell.dataset.sfx = '0';       // 原版空格点击不播声
                continue;
            }
            cell.title = `${it.name}（快捷栏 ${i + 1}）`;
            // 原版 DBelt1Click → ItemClickSound(StdMode)：0/31→108、武器→111…（不是固定药品音）
            cell.dataset.sfx = String(itemClickSound(it.stdMode));
            // 药水格图标用 Items.wil（原版 WBagItem），不是 stateitem（那是装备/状态窗口用的）
            this._libUrl('items', it.looks).then((url) => {
                if (!url || !icon.isConnected) return;
                icon.onload = () => {
                    // 原版：Draw(Left + (Width-w) div 2, Top + (Height-h) div 2)
                    icon.style.left = Math.max(0, Math.floor((32 - icon.naturalWidth) / 2)) + 'px';
                    icon.style.top = Math.max(0, Math.floor((29 - icon.naturalHeight) / 2)) + 'px';
                };
                icon.src = url;
                icon.style.display = 'block';
            });
        }
    }

    /** 点药水格：拿着背包药品 → 放入；空手且格里有物品 → 使用（原版 DBelt1Click / DBelt1DblClick）。 */
    /**
     * 单击药水格（对齐原版 DBelt1Click）：空手拿起 / 放下 / 移动；使用是双击（DBelt1DblClick）。
     * 拿起后点背包 → 从快捷栏移出（物品回背包网格）；点另一格 → 移到那格。
     */
    _onQuickSlotClick(slot) {
        const p = this.self;
        if (!p) return;
        const mi = (p.quickSlots || [])[slot] || 0;
        const it = mi > 0 ? (p.items || []).find(x => x.makeIndex === mi) : null;

        if (!this.pickedItem) {
            if (!it) return;   // 空格：什么都不做（原版也只在有物品时拿起）
            this.pickedItem = it;
            this.pickedSource = 'quick';
            this.pickedSlot = slot;
            this._markPicked(this.quickCellEls[slot].cell);
            return;
        }
        if (this.pickedSource === 'quick') {
            if (this.pickedSlot === slot) {
                this._clearPicked();   // 点同一格：放下（取消选中）
                return;
            }
            // 移到另一格：先清原格再设新格
            this.conn.send('quickSlot', { slot: this.pickedSlot, makeIndex: 0 });
            this.conn.send('quickSlot', { slot, makeIndex: this.pickedItem.makeIndex });
            this._clearPicked();
            return;
        }
        if (this.pickedSource === 'bag') {
            // 从背包放进快捷栏（原版 DBelt1Click 的放下分支）
            this.conn.send('quickSlot', { slot, makeIndex: this.pickedItem.makeIndex });
            this._clearPicked();
            return;
        }
        this._log('请先把这个装备放回背包。');   // 拿着已穿装备时不接受
    }

    /** 数字键 1..6 使用对应快捷栏（原版 DBelt 快捷键）。 */
    _useQuickSlot(slot) {
        const p = this.self;
        if (!p) return;
        const mi = (p.quickSlots || [])[slot] || 0;
        if (mi <= 0) {
            return;   // 空格静默（原版也不提示）
        }
        this.conn.send('useItem', { makeIndex: mi });
        // 原始 useItem：快捷栏里查不到物品时不播（原版按真实 StdMode 决定，
        // 解捆(31)/书(4)/卷轴(3) 都是静默的，不能退回喝药音）。
        const slotItem = (p.items || []).find((it) => it.makeIndex === mi);
        if (slotItem) {
            const sfx = itemUseSound(slotItem.stdMode);
            if (sfx) sound.play(sfx);
        }
    }

    /** 唤出聊天输入框（回车 / 斜杠键，对齐原版 ClMain 的 Enter/@/!/ / 处理）。 */
    _openChatInput(prefill) {
        if (!this.chatInput) return;
        this.chatInput.style.display = 'block';
        this.chatInput.value = prefill || '';
        // 触屏设备：输入框原本在 (208,580) 贴底，软键盘弹出会被遮住。
        // 临时移到屏幕中部并放大（逻辑坐标），字号 16px 避免 iOS Safari 自动缩放。
        if (this.touch && this.touch.enabled) {
            // 左侧留输入框，右侧让出 86px 给"发送"按钮 + 关闭按钮
            this.chatInput.style.cssText = 'position:absolute;left:24px;top:270px;width:596px;height:38px;'
                + 'box-sizing:border-box;background:#f0f0f0;color:#000;border:2px solid #8a7448;'
                + 'outline:none;font-family:SimSun,serif;font-size:16px;padding:0 8px;'
                + 'pointer-events:auto;display:block;z-index:80;';
            if (this.chatSendBtn) this.chatSendBtn.style.display = 'block';
            if (this.chatCloseBtn) this.chatCloseBtn.style.display = 'block';
        }
        this.chatInput.focus();
    }

    /** 提交聊天框内容（回车 /"发送"按钮），对齐原版行为：空内容直接收起。 */
    _submitChat() {
        if (!this.chatInput) return;
        const t = this.chatInput.value.trim();
        if (t) this.conn.send('say', { text: t });
        this._closeChatInput();
    }

    /** 收起聊天输入框并复位样式（桌面/触屏通用）。 */
    _closeChatInput() {
        if (!this.chatInput) return;
        this.chatInput.value = '';
        this.chatInput.blur();
        this.chatInput.style.display = 'none';
        if (this.chatSendBtn) this.chatSendBtn.style.display = 'none';
        if (this.chatCloseBtn) this.chatCloseBtn.style.display = 'none';
        // 复位到原版位置（208,580，387×12）——触屏开框时可能改过 cssText。
        this.chatInput.style.cssText = 'position:absolute;left:208px;top:580px;width:387px;height:14px;'
            + 'box-sizing:border-box;background:#c0c0c0;color:#000;border:none;outline:none;'
            + 'font-family:SimSun,serif;font-size:12px;padding:0 2px;pointer-events:auto;display:none;';
    }

    // F1-F8 施法：按快捷键 key（F11 技能设置页绑定）查找技能。
    // smart=true 仅由触屏技能键传入（智能选目标）；物理键盘保持 false。
    _castFromSlot(fkey, smart = false) {
        const skills = this.self && this.self.skills ? this.self.skills : {};
        for (const [magicId, sk] of Object.entries(skills)) {
            if (sk && sk.key === fkey) {
                this._castMagic(Number(magicId), null, smart);
                return;
            }
        }
        // 未绑任何技能时不再静默（用户 2026-11-28「GM 按烈火没反应」）：
        // 最常见原因是技能学了两套号但 F11 技能页没绑键，或按的是空槽。
        this._log(`F${fkey} 没有绑定技能（F11 技能页 → 点技能 → 设快捷键）`, '#c9a24a');
    }

    _castMagic(magicId, explicitTarget = null, smart = false) {
        // 纯被动技能（基本剑术3/精神力战法4/攻杀7）不可施放
        if (PASSIVE_MAGICS.has(magicId)) return;
        // 原版 ClMain.pas:2421 施法前提是 CanNextAction（上一个动作播完）；
        // 没有这道闸，治愈/施毒可以插在攻击动作里连续按，恢复完全不打断进攻节奏。
        if (!this._isIdle()) return;
        // 触屏技能键智能选目标（桌面鼠标/键盘与长按显式目标都不传 smart，行为不变）。
        // 必须在设置 _action='spell' 之前解析：找不到合法目标就直接返回——
        // 零发包 / 零耗蓝 / 零服务端 CD，也不留 360ms 施法动作锁。
        let smartTarget = null;
        if (smart === true) {
            if (SMART_ATTACK_MAGICS.has(magicId)) {
                smartTarget = this._smartAttackTarget(explicitTarget);
                if (!smartTarget) {
                    this._log('附近没有可施法目标', '#c9a24a');
                    return;
                }
            } else if (SMART_ALLY_MAGICS.has(magicId)) {
                // 永远有目标：合法友方，否则自己（不搜最近友方）。
                smartTarget = this._smartAllyTarget(explicitTarget);
            }
        }
        // 本地立刻进施法动作（不等服务端回包）： SPELL_ANIM_MS 内 _isIdle()=false，
        // 攻击/移动被锁住——对应原版 g_dwMagicDelayTime = 200 + Magic.DB Delay。
        if (this.self) {
            this.self._action = 'spell';
            this.self._actionAt = Date.now();
        }
        // 战士主动技能（半月/烈火/野蛮）：朝面向方向施放，不选目标（原版 EffectType=0 分支）
        if (SWORD_SKILLS.has(magicId)) {
            this.conn.send('castMagic', { magicId, targetX: this.self.dir, targetY: 0, targetId: 0 });
            return;
        }
        // 自身/自身周围技能（隐身18·19/召唤17·30/瞬移21/群疗29/魔法盾31/
        // 幽灵盾14/神圣战甲15/抗拒火环8/地狱雷光24）：落点用自己脚下。
        // 触屏从没悬停过鼠标，_lastMouse=(0,0) → _gridFromXY 会算出离角色十几格的
        // 坐标，超出服务端 8 格半径（Magic.pas:266）导致白扣蓝 + spellFail，
        // 表现就是「点了没反应」；原版这些技能本就不需要目标坐标。
        const selfCast = SELF_MAGICS.has(magicId);
        const { tx, ty } = selfCast
            ? { tx: this.self.x, ty: this.self.y }
            : this._gridFromXY(this._lastMouse.mx, this._lastMouse.my);
        let targetId = 0, targX = tx, targY = ty;
        if (smartTarget) {
            // 智能目标直接以实体坐标为落点。治愈默认自己时也取自己脚下，不能
            // 用最后鼠标位置——触屏从没悬停过鼠标，(0,0) 会超出服务端施法半径
            // （Magic.pas:266 逐轴 8 格）白扣蓝。
            targetId = smartTarget.id;
            targX = smartTarget.x;
            targY = smartTarget.y;
            this.conn.send('castMagic', { magicId, targetX: targX, targetY: targY, targetId });
            return;
        }
        // 目标优先级：显式目标（触屏菜单点选）> 鼠标悬停 > 触屏锁定的 castTarget。
        // 触屏没有 hover，magicTarget 永远为 null；若不回退 castTarget，
        // targetId=0 → 服务端 CastTarget=nil → 诱惑之光/施毒等目标技能全部失效。
        // 例外：自施技能（治愈术2 除外——它可能要治别人）**不接受**任何目标接管，
        // 落点恒为自己脚下。否则触屏点怪留下的 castTarget 锁会把幽灵盾/魔法盾的
        // 光环开在 3 格外（handlers_combat.py:1596 只 buff 落点 3 格内的玩家），
        // 自己吃不到 buff，表现还是「点了没反应」。
        const selfPoint = selfCast && magicId !== 2;
        let t = selfPoint ? null : (explicitTarget || this.magicTarget);
        if (t && GUARD_RACES.has(t.race)) t = null;   // 守卫不作法术目标
        if (!selfPoint && (!t || t.id === this.self.id || t.hp <= 0 || t.dead)
                && this.touch && this.touch.enabled && this.castTarget != null) {
            const locked = this.entities.get(this.castTarget);
            if (locked && locked.id !== this.self.id && locked.hp > 0 && !locked.dead
                    && !GUARD_RACES.has(locked.race)) t = locked;
        }
        if (t && t.id !== this.self.id && t.hp > 0 && !t.dead) {
            targetId = t.id;       // 以目标为落点
            targX = t.x; targY = t.y;
        }
        this.conn.send('castMagic', { magicId, targetX: targX, targetY: targY, targetId });
    }

    // ---- 触屏智能选目标（用户 2026-12-03 拍板）--------------------------------
    /** 智能攻击目标是否合法：只选当前图（换图时 entities 会被清空）、
     *  屏内可见、存活且未成尸的敌方怪。玩家/自己/自家宝宝（masterId=自己）一律排除，
     *  与 _touchAttack/_actorAtScreen 的既有过滤口径一致。 */
    _smartAttackValid(e) {
        if (!e || !this.self) return false;
        if (e.id === this.self.id) return false;
        if (e.type !== 'monster') return false;
        if (e.dead || e._corpse || e.alive === false) return false;
        if (e.hp == null || e.hp <= 0) return false;
        if (this._isOwnSlave(e)) return false;
        if (GUARD_RACES.has(e.race)) return false;   // 守卫不作法术目标（用户定制）
        // 服务端施法半径 8 格（Magic.pas:266、handlers_combat.py 先扣 MP 再判
        // |dx|/|dy|>8 放弃）：镜头横向可见约 ±11 格，9~11 格的目标会被选中后
        // 白扣蓝 spellFail。智能选敌必须同时满足 ≤8 格，否则视为无目标。
        if (this._dist(this.self, e) > 8) return false;
        return this._isOnScreen(e);
    }

    /** 触屏攻击智能选敌：有效显式/悬停目标 > 有效 castTarget > 屏内最近活怪。
     *  同距用 id 小者优先，避免 entities 迭代顺序抖动导致目标来回跳。
     *  返回 null = 没有任何合法目标（调用方提示并零发包返回）。 */
    _smartAttackTarget(explicitTarget) {
        const hover = explicitTarget || this.magicTarget;
        if (this._smartAttackValid(hover)) return hover;
        const locked = this.castTarget != null ? this.entities.get(this.castTarget) : null;
        if (this._smartAttackValid(locked)) return locked;
        let best = null, bestD = Infinity, bestId = Infinity;
        for (const e of this.entities.values()) {
            if (!this._smartAttackValid(e)) continue;
            const d = this._dist(this.self, e);
            if (d < bestD || (d === bestD && e.id < bestId)) {
                best = e; bestD = d; bestId = e.id;
            }
        }
        return best;
    }

    /** 触屏治愈智能选友：有效显式友方 > 悬停友方 > castTarget 友方，否则自己。
     *  只认自己 / 其他玩家 / 自家宝宝（masterId=自己）；野生怪与他人宝宝不可选，
     *  也不主动搜最近友方。 */
    _smartAllyTarget(explicitTarget) {
        const locked = this.castTarget != null ? this.entities.get(this.castTarget) : null;
        for (const c of [explicitTarget, this.magicTarget, locked]) {
            if (this._smartAllyValid(c)) return c;
        }
        return this.self;
    }

    _smartAllyValid(e) {
        if (!e || !this.self) return false;
        if (e.id === this.self.id) return true;
        if (e.dead || e._corpse || e.alive === false) return false;
        if (e.hp != null && e.hp <= 0) return false;
        if (e.type === 'player') return true;     // 其他玩家
        return this._isOwnSlave(e);               // 自己宝宝；野生怪/他人宝宝为 false
    }

    /** 目标是否在前端镜头可见范围内。依据与渲染裁剪同一份 MapActor.visibleRange
     *  （map/MapActor.mjs:61，render 用的同一个函数）。地图尚未就绪时退回服务端
     *  视野半径 12 格（pyserver SIGHT_RANGE），因为实体快照本身就来自该视野。 */
    _isOnScreen(e) {
        if (!e || !this.self) return true;
        const ma = this.mapActor;
        if (!ma || !ma.map || typeof ma._visibleRange !== 'function') {
            return this._dist(this.self, e) <= 12;
        }
        const r = ma._visibleRange(ma.map, ma._cx, ma._cy);
        return e.x >= r.left && e.x <= r.right
            && e.y >= r.top && e.y <= r.bottom;
    }

    // 朝目标点移动一步（原版 ProcessActionMessages：每步按当前坐标重算朝目标的方向）
    // 鼠标相对画面中心（人物）→ 逻辑 8 方向
    _dirFromMouse(e) {
        // 经 viewport 换算回 800×600 逻辑坐标（#stage 可能被等比放大）
        const { x: mx, y: my } = toLocal(e.clientX, e.clientY, this._canvas);
        const ox = Math.floor((SCREEN_WIDTH - 48) / 2);
        const oy = Math.floor((MAPSURFACEHEIGHT - 32) / 2);
        const dx = mx - (ox + 24);   // 人物格子中心 X
        const dy = my - (oy + 16);   // 人物格子中心 Y
        if (dx === 0 && dy === 0) return -1;
        const ax = Math.abs(dx) / 48;
        const ay = Math.abs(dy) / 32;
        let lgx, lgy;
        if (ax > ay * 1.5) { lgx = Math.sign(dx); lgy = 0; }
        else if (ay > ax * 1.5) { lgx = 0; lgy = Math.sign(dy); }
        else { lgx = Math.sign(dx); lgy = Math.sign(dy); }
        return DIRMAP[lgx + ',' + lgy];
    }

    _onKeyDown(e) {
        // 任意文本输入控件聚焦时，一律不触发游戏快捷键。
        // 否则玩家名含数字（如 t1）时，数字键 1..6 会被下面的快捷用药水分支
        // preventDefault 吃掉，字符打不进去；P/Tab/V/F1..F11/@/!// 同理会误触发。
        const t = e.target;
        if (t === this.chatInput || (t && (t.tagName === 'INPUT'
                || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT'
                || t.isContentEditable))) return;
        if (e.code === 'ShiftLeft' || e.code === 'ShiftRight') { this._shiftDown = true; return; }
        // P：在线托管开关。其余动作键按下时立刻接管（不 return，原按键功能照常生效）。
        if (e.code === 'KeyP') { e.preventDefault(); this._toggleAutopilot(); return; }
        if (AUTO_TAKEOVER_KEYS.has(e.code)) this._takeOverAuto();
        // Tab：打开地图 → 切换大地图/小地图 → 关闭（原版 TAB 打开地图、切换大小地图、关闭地图）
        if (e.code === 'Tab') { e.preventDefault(); this._cycleMapView(); return; }
        // V：小地图 关闭 → 半透明 → 不透明 → 关闭（原版 ViewMiniMapStyle，HUD 按钮上的提示也是 V）
        if (e.code === 'KeyV') { e.preventDefault(); this._toggleMiniMap(); return; }
        // G：GM 辅助菜单（仅 GM 账号；非 GM 会给提示）
        if (e.code === 'KeyG') { e.preventDefault(); this._toggleGmPanel(); return; }
        // Esc：优先关闭最上层窗口，没有窗口时打开系统菜单（原版 ESC 关窗口 / 打开系统设置）
        if (e.code === 'Escape') {
            e.preventDefault();
            if (this._gmPanel && this._gmPanel.style.display === 'block') {
                this._closeGmPanel();
                return;
            }
            if (!this._closeTopWindow()) this._toggleSystemMenu();
            return;
        }
        // F9 背包 / F10 状态 / F11 技能（原版 ClMain.pas FormKeyDown）
        if (e.code === 'F9') { e.preventDefault(); this._toggleBag(); return; }
        if (e.code === 'F10') { e.preventDefault(); this.statePage = 0; this._toggleStateWin(); return; }
        if (e.code === 'F11') { e.preventDefault(); this._openSkillSetup(); return; }
        // 回车 / @ / ! / 斜杠 唤出聊天输入框（对齐原版 ClMain.pas:2005-2027）
        if (e.key === 'Enter' || e.key === '@' || e.key === '!' || e.key === '/') {
            e.preventDefault();
            this._openChatInput(e.key === '/' || e.key === '@' || e.key === '!' ? e.key : '');
            return;
        }
        // 数字键 1..6 使用药水快捷栏（原版 DBelt1..6）
        if (e.code >= 'Digit1' && e.code <= 'Digit6') {
            e.preventDefault();
            this._useQuickSlot(Number(e.code.substring(5)) - 1);
            return;
        }
        // 聊天板滚动（原版 ClMain.pas:1902-1925：↑↓ 单行、PgUp/PgDn 翻 9 行）
        if (e.code === 'ArrowUp') { e.preventDefault(); this._scrollChat(-1); return; }
        if (e.code === 'ArrowDown') { e.preventDefault(); this._scrollChat(1); return; }
        if (e.code === 'PageUp') { e.preventDefault(); this._scrollChat(-VIEWCHATLINE); return; }
        if (e.code === 'PageDown') { e.preventDefault(); this._scrollChat(VIEWCHATLINE); return; }
        // Space 不绑定攻击（原版 `ClMain.pas` 里没有 VK_SPACE 分支）
        // F9/F10/F11、Tab、V、Esc 已在函数开头处理；HUD 按钮仍然保留，两条入口等价。
        if (e.code >= 'F1' && e.code <= 'F8') {
            e.preventDefault();
            this._castFromSlot(Number(e.code.substring(1)));
        }
    }

    _onKeyUp(e) {
        if (e.code === 'ShiftLeft' || e.code === 'ShiftRight') {
            this._shiftDown = false;
            // 松开 Shift：停止方向攻击（即使左键仍按住）
            this._dirAttackHolding = false;
        }
    }

    // 攻击前判定（对齐原版 CanNextAction + CanNextHit）：
    // 1) 角色空闲（IsIdle，不在攻击/施法/移动动作中）——「后一个动作的前提是前一个动作完成」
    // 2) 攻速间隔到（CanNextHit：1400 - min(800, min(370, level*14) + HitSpeed*60)）
    _tryAttack(targetId) {
        if (!this._isIdle()) return;
        if (!this._canNextHit()) return;
        this._lastHitTime = Date.now();
        // 本地立即标记攻击动作（不等服务端回包）：动画播放期间 _isIdle()=false，无法再次攻击
        if (this.self) {
            this.self._action = 'attack';
            this.self._actionAt = Date.now();
        }
        this.conn.send('attack', { targetId });
    }

    // 方向攻击（原版 ssShift+左键 强制攻击）：朝方向挥刀，不依赖点中目标
    _dirAttack(dir, heavy = false) {
        if (!this._isIdle()) return;
        if (!this._canNextHit()) return;
        this._lastHitTime = Date.now();
        if (this.self) {
            this.self.dir = dir;
            // 原版 StdMode6 武器（鹤嘴锄等）走 SM_HEAVYHIT 的 ActHeavyHit 段，
            // 不是普通挥砍；挖墙那一路显式传 heavy=true。
            this.self._action = heavy ? 'heavyHit' : 'attack';
            this.self._actionAt = Date.now();
        }
        this.conn.send('dirAttack', { dir });
    }

    /** 8 方向：自身指向目标格（原版 GetNextDirection，0上 1右上 2右 3右下 4下 5左下 6左 7左上）。 */
    _dirTo(tx, ty) {
        if (!this.self) return -1;
        const sx = Math.sign(tx - this.self.x);
        const sy = Math.sign(ty - this.self.y);
        if (sx === 0 && sy === 0) return -1;
        if (sy < 0) return sx > 0 ? 1 : (sx < 0 ? 7 : 0);
        if (sy > 0) return sx > 0 ? 3 : (sx < 0 ? 5 : 4);
        return sx > 0 ? 2 : 6;
    }

    /**
     * 锁定目标追击（原版 `ClMain.pas:2664-2689` 主循环：`if TargetCret <> nil then AttackTarget(TargetCret)`）。
     * 原版 `AttackTarget`：相邻 → 发 CM_HIT 砍；不相邻 → `TargetX/TargetY := 目标旁边格子` 走过去。
     * 这里等价实现：距离 <= 1 砍（_tryAttack 内部有 IsIdle + CanNextHit 节流），远了每隔 WalkInterval 朝目标走一步。
     */
    _tickChase(now) {
        if (this.chaseTargetId == null || !this.self) return;
        const t = this.entities.get(this.chaseTargetId);
        if (!t || t.alive === false || (t.hp != null && t.hp <= 0)) {
            this.chaseTargetId = null;
            this.castTarget = null;
            return;
        }
        const d = Math.max(Math.abs(t.x - this.self.x), Math.abs(t.y - this.self.y));
        if (d <= 1) {
            this._tryAttack(t.id);
            return;
        }
        if (!this._isIdle()) return;
        if (now - this._lastMoveAt < WALK_INTERVAL) return;
        const dir = this._dirTo(t.x, t.y);
        if (dir < 0) return;
        this.conn.send('move', { dir, run: false });
        this._lastMoveAt = now;
    }

    // ---- 移动端触屏输入 ----
    /** 摇杆驱动：与鼠标按住/自动导航共用 _lastMoveAt 节流，手动方向优先。 */
    /** 触屏控制 HUD 构建（本服功能 2026-12-10：PC 也能从系统菜单开启）。
     *  是否创建由 isTouchDevice() 决定（URL ?touch > 用户偏好 jootm2.touchHud >
     *  硬件探测）；菜单开关改偏好后 _rebuildTouchControls 运行时重建。 */
    _buildTouchControls() {
        this.touch = new TouchControls(document.getElementById('stage'), {
            onAttack: () => this._touchAttack(),
            onPick: () => this._touchPick(),
            // 快捷栏 1-6（触屏左栏/顶栏）：分别使用对应数字键快捷栏物品。
            onQuickSlot: (slot) => { this._takeOverAuto(); this._useQuickSlot(slot); },
            onSkill: (n) => { this._takeOverAuto(); this._castFromSlot(n, true); },
            // 触屏技能键文字：按 self.skills 的 key 找绑定技能（F1-F6）。
            skillAt: (n) => {
                const skills = (this.self && this.self.skills) ? this.self.skills : {};
                for (const [id, sk] of Object.entries(skills)) {
                    if (sk && sk.key === n) return { magicId: Number(id), name: sk.name || '' };
                }
                return null;
            },
            onBag: () => this._toggleBag(),
            onMap: () => this._cycleMapView(),
            onMenu: () => { if (!this._closeTopWindow()) this._toggleSystemMenu(); },
            onChat: () => this._openChatInput(),
            onLongPress: (p) => this._onLongPress(p),
        });
        window.__touchControls = this.touch;   // 回归/调试：enabled + 控件状态
    }

    _destroyTouchControls() {
        if (this.touch) { this.touch.destroy(); this.touch = null; }
        window.__touchControls = null;
    }

    /** 系统菜单切换触屏 HUD：改偏好 → 重建控件 → 舞台重新留白/缩放。 */
    _toggleTouchHud() {
        const next = !(this.touch && this.touch.enabled);
        try { localStorage.setItem('jootm2.touchHud', next ? '1' : '0'); } catch { /* 隐私模式 */ }
        this._destroyTouchControls();
        this._buildTouchControls();
        fitStage();        // insets 变了：舞台重新计算预留区与缩放
        this._syncTouchBtn && this._syncTouchBtn();
        this._log(next ? '触屏控制：开（摇杆/技能栏，含鼠标可用）'
                       : '触屏控制：关', '#e8d9b0');
    }

    /** 状态栏（buffs 倒计时）开关：只显隐，数据仍在 stats 里，不重新拉取。 */
    _toggleStatusBars() {
        const next = !this._statusBarsOn;
        this._statusBarsOn = next;
        try { localStorage.setItem('jootm2.statusBars', next ? '1' : '0'); } catch { /* 隐私模式 */ }
        if (this.statusBars) this.statusBars.setVisible(next);
        this._syncStatusBtn && this._syncStatusBtn();
    }

    _tickTouchMove(now) {
        const t = this.touch;
        if (!t || !t.enabled || !this.self || this._selfDead) return;
        const dir = t.direction();
        if (dir < 0) return;
        if (this._navPath) this._cancelNav(true);
        this.chaseTargetId = null;
        const run = t.running();
        if (now - this._lastMoveAt < (run ? RUN_INTERVAL : WALK_INTERVAL)) return;
        this._takeOverAuto();
        this.conn.send('move', { dir, run });
        this._lastMoveAt = now;
    }

    /** 攻击键：锁定最近怪物并追击；附近没怪就朝当前朝向空挥。 */
    _touchAttack() {
        if (!this.self || this._selfDead) return;
        this._takeOverAuto();
        let target = null, best = 99;
        for (const e of this.entities.values()) {
            if (e.type !== 'monster' || e.dead || (e.hp != null && e.hp <= 0)) continue;
            if (this._isOwnSlave(e)) continue;
            const d = this._dist(this.self, e);
            if (d < best) { best = d; target = e; }
        }
        if (target) {
            this.castTarget = target.id;
            this.chaseTargetId = target.id;
            if (best <= 1 || (best === 2 && this.self._longHit)) this._tryAttack(target.id);
        } else if (this.self.dir >= 0) {
            this.chaseTargetId = null;
            this._dirAttack(this.self.dir);
        }
    }

    /** 拾取键：只捡脚下（原版 GetItem(m_nCurrX,m_nCurrY)，ObjBase.pas:1696
     *  必须站上去；服务端对不在脚下的 itemId 静默拒绝，旧版「1 格内最近」
     *  点了没反应）。脚下没东西时朝 1 格内最近的掉落走一步。 */
    _touchPick() {
        if (!this.self || this._selfDead) return;
        this._takeOverAuto();
        const target = this._groundAt(this.self.x, this.self.y);
        if (target) { this.conn.send('pickup', { itemId: target.id }); return; }
        let best = 0, near = null;
        for (const g of this.groundItems.values()) {
            const d = this._dist(this.self, g);
            if (d <= 1 && (best === 0 || d < best)) { best = d; near = g; }
        }
        if (near && this._isIdle()) {
            const dir = this._dirTo(near.x, near.y);
            if (dir >= 0) {
                this.conn.send('move', { dir, run: false });
                this._lastMoveAt = Date.now();
            }
        }
    }

    /** 长按游戏画面（平板无 Ctrl/Shift，2026-11-29 触屏优化）：
     *  长按玩家 → 上下文菜单（查看装备/邀请交易/邀请组队/攻击）；
     *  长按怪物 → 锁定追击并攻击（等同点怪）；
     *  长按空白 → 自动寻路走过去（大地图同款 A*，免 Ctrl 组合键）。 */
    _onLongPress(p) {
        if (!this.self || this._selfDead || !this.mapActor || !this.mapActor.map) return;
        if (this._bigMapOpen || (this._sysMenu && this._sysMenu.style.display === 'block')) return;
        this._closeActorMenu();
        const player = this._actorAtScreen(p.x, p.y, 'player');
        if (player && player.id !== this.self.id && !player.dead) {
            this.castTarget = player.id;      // 仅选中（与点玩家语义一致，不自动攻击）
            this._openActorMenu(player, p.x, p.y);
            return;
        }
        const mon = this._actorAtScreen(p.x, p.y, 'monster', true);
        if (mon && mon.hp > 0) {
            this._takeOverAuto();
            if (this._navPath) this._cancelNav();
            this.castTarget = mon.id;
            this.chaseTargetId = mon.id;
            // 触屏：长按怪弹技能菜单，直接点选目标技能施法（诱惑之光等）。
            // 短按（合成的 mousedown）仍走 _onMouseDown 直接攻击，保留原习惯。
            if (this.touch && this.touch.enabled) {
                this._openMonsterSpellMenu(mon, p.x, p.y);
                return;
            }
            const d = this._dist(this.self, mon);
            if (d <= 1 || (d === 2 && this.self._longHit)) this._tryAttack(mon.id);
            return;
        }
        const { tx, ty } = this._gridFromXY(p.x, p.y);
        this._startAutoNav(tx, ty);
    }

    /** 玩家上下文菜单：44px 大按钮，点背景/再长按别处即关。 */
    _openActorMenu(t, px, py) {
        if (!this.hudEl) return;
        const items = [
            ['查看装备', () => this.conn.send('queryUserState', { id: t.id })],
            ['邀请交易', () => this.tradePartyUI && this.tradePartyUI.requestTrade(t.name)],
            ['邀请组队', () => this.tradePartyUI && this.tradePartyUI.inviteParty(t.name)],
            ['密语', () => this._openChatInput(`/${t.name} `)],
            ['攻击', () => {
                this._takeOverAuto();
                if (this._navPath) this._cancelNav();
                this.castTarget = t.id;
                this.chaseTargetId = t.id;
                this._tryAttack(t.id);
            }],
        ];
        const back = document.createElement('div');
        back.id = 'actorMenuBack';
        back.style.cssText = 'position:absolute;left:0;top:0;width:800px;height:600px;'
            + 'pointer-events:auto;z-index:79;';
        back.addEventListener('pointerdown', (e) => { e.stopPropagation(); this._closeActorMenu(); });
        this.hudEl.appendChild(back);
        const ROW = 44, W = 132;
        const menu = document.createElement('div');
        menu.id = 'actorMenu';
        const head = 26;        const H = head + ROW * items.length + 8;
        const x = Math.max(4, Math.min(800 - W - 4, px - W / 2));
        // 优先弹在手指上方（手指本身挡住下方视野）
        const y = Math.max(4, Math.min(600 - H - 4, py - H - 10));
        menu.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${W}px;`
            + 'background:rgba(10,12,16,0.96);border:2px solid #8a7448;box-sizing:border-box;'
            + 'pointer-events:auto;z-index:80;font-family:SimSun,serif;color:#e8d9b0;'
            + 'box-shadow:0 4px 18px rgba(0,0,0,.7);';
        const title = document.createElement('div');
        title.style.cssText = `height:${head - 6}px;line-height:${head - 6}px;text-align:center;`
            + 'font-size:13px;color:#ffe9a8;background:#241d12;border-bottom:1px solid #8a7448;';
        title.textContent = t.name || '玩家';
        menu.appendChild(title);
        for (const [label, fn] of items) {
            const b = document.createElement('div');
            b.textContent = label;
            b.style.cssText = 'height:44px;line-height:44px;text-align:center;font-size:14px;'
                + 'cursor:pointer;color:#ffe9a8;border-bottom:1px solid #3a3120;';
            b.addEventListener('pointerdown', (e) => e.stopPropagation());
            b.addEventListener('click', (e) => { e.stopPropagation(); this._closeActorMenu(); fn(); });
            menu.appendChild(b);
        }
        this.hudEl.appendChild(menu);
        this._actorMenu = { back, menu };
    }

    _closeActorMenu() {
        if (!this._actorMenu) return;
        this._actorMenu.back.remove();
        this._actorMenu.menu.remove();
        this._actorMenu = null;
    }

    /** 触屏长按怪物：列出已学的目标技能（诱惑之光/施毒/火球…），点选即对该怪施法。
     *  这是平板施放「诱惑之光」的主入口——触屏没有鼠标悬停，靠菜单点选显式传目标。
     *  只列主动、非战士面向技能；Potions/被动技能不出现。菜单项带技能等级显示。 */
    _openMonsterSpellMenu(mon, px, py) {
        if (!this.hudEl) return;
        this._closeActorMenu();
        const skills = (this.self && this.self.skills) ? this.self.skills : {};
        const items = [];
        // 攻击永远置顶（原长按行为，玩家想打怪不用再找按钮）
        items.push(['攻击', () => {
            this._takeOverAuto();
            if (this._navPath) this._cancelNav();
            this.castTarget = mon.id;
            this.chaseTargetId = mon.id;
            const d = this._dist(this.self, mon);
            if (d <= 1 || (d === 2 && this.self._longHit)) this._tryAttack(mon.id);
        }]);
        for (const [id, sk] of Object.entries(skills)) {
            const mid = Number(id);
            if (!sk || PASSIVE_MAGICS.has(mid) || SWORD_SKILLS.has(mid)) continue;
            // 自身/范围类技能不需要目标，仍可施放但落点用当前位置，不混进目标菜单
            if (SELF_MAGICS.has(mid)) continue;
            const name = (sk.name && String(sk.name).trim()) || `技能${mid}`;
            const label = `${name}${sk.level > 0 ? ' Lv' + sk.level : ''}`;
            items.push([label, () => this._castMagic(mid, mon)]);
        }
        const back = document.createElement('div');
        back.id = 'actorMenuBack';
        back.style.cssText = 'position:absolute;left:0;top:0;width:800px;height:600px;'
            + 'pointer-events:auto;z-index:79;';
        back.addEventListener('pointerdown', (e) => { e.stopPropagation(); this._closeActorMenu(); });
        this.hudEl.appendChild(back);
        const ROW = 44, W = 132;
        const menu = document.createElement('div');
        menu.id = 'actorMenu';
        const head = 26;
        const H = head + ROW * Math.min(items.length, 8) + 8;
        // 技能多时限制高度并可滚动，避免底部按钮被挡
        const maxH = 552;
        const scrollH = Math.min(H, maxH);
        const x = Math.max(4, Math.min(800 - W - 4, px - W / 2));
        const y = Math.max(4, Math.min(600 - scrollH - 4, py - scrollH - 10));
        menu.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${W}px;`
            + `max-height:${maxH}px;overflow-y:auto;`
            + 'background:rgba(10,12,16,0.96);border:2px solid #8a7448;box-sizing:border-box;'
            + 'pointer-events:auto;z-index:80;font-family:SimSun,serif;color:#e8d9b0;'
            + 'box-shadow:0 4px 18px rgba(0,0,0,.7);';
        const title = document.createElement('div');
        title.style.cssText = `height:${head - 6}px;line-height:${head - 6}px;text-align:center;`
            + 'font-size:13px;color:#ffe9a8;background:#241d12;border-bottom:1px solid #8a7448;';
        title.textContent = `${mon.name || '怪物'} · 施法`;
        menu.appendChild(title);
        for (const [label, fn] of items) {
            const b = document.createElement('div');
            b.textContent = label;
            b.style.cssText = 'height:44px;line-height:44px;text-align:center;font-size:14px;'
                + 'cursor:pointer;color:#ffe9a8;border-bottom:1px solid #3a3120;';
            b.addEventListener('pointerdown', (e) => e.stopPropagation());
            b.addEventListener('click', (e) => { e.stopPropagation(); this._closeActorMenu(); fn(); });
            menu.appendChild(b);
        }
        this.hudEl.appendChild(menu);
        this._actorMenu = { back, menu };
    }

    // 角色是否空闲（动作已完成）：self 无动作或已回到 stand
    _isIdle() {
        const s = this.self;
        if (!s) return false;
        const action = s._action || 'stand';
        return action === 'stand';
    }

    // 攻速间隔（原版 CanNextHit）。HitSpeed 简化取 0（StdItems.csv 无攻击速度字段）。
    _canNextHit() {
        const level = this.self ? (this.self.level || 1) : 1;
        let levelfast = Math.min(370, level * 14);
        levelfast = Math.min(800, levelfast);   // + HitSpeed*60（当前 0）
        const nexthit = Math.max(0, 1400 - levelfast);
        return (Date.now() - this._lastHitTime) > nexthit;
    }

    // ---- 鼠标按下（点怪攻击 / 点 NPC 对话 / 点物拾取 / 空地走）----
    _onMouseDown(e) {
        if (!this.self || !this.mapActor.map) return;
        if (e.button !== 0 && e.button !== 2) return;   // 0=左键 2=右键
        e.preventDefault();
        // 触屏长按刚弹出上下文菜单：松手时浏览器合成的 mousedown 不能再穿透
        // 成移动/攻击（否则菜单一边弹一边把人支走）
        if (this.touch && this.touch.enabled && this.touch.consumeSwallow()) return;
        // 大地图 / 系统菜单是模态的：第一次点击只关闭面板，不穿透成游戏内移动/攻击
        if (this._bigMapOpen || (this._sysMenu && this._sysMenu.style.display === 'block')) {
            this._closeTopWindow();
            return;
        }
        // 手动点击游戏画面 = 取消自动导航（玩家接管）
        if (this._navPath) this._cancelNav();
        // 托管中点击游戏画面 = 手动接管（服务端收到 move/attack/pickup 也会兜底暂停）
        this._takeOverAuto();
        // 选中（拿起）物品时点击画面 → 扔到对应格子（原版 DropItem）
        if (this.pickedItem) {
            const { tx, ty } = this._gridFromMouse(e);
            this.conn.send('drop', { makeIndex: this.pickedItem.makeIndex, x: tx, y: ty });
            this._clearPicked();
            return;
        }
        // 拿起金币时点击画面 → 弹「放下多少金币」对话框（FState.pas:1965）
        if (this._goldPicked) {
            this._goldPicked = false;
            this.goldEl.style.outline = '';
            this._showDropGoldDialog();
            return;
        }
        const run = e.button === 2;   // 左键走、右键跑
        const { mx, my } = this._mouseXY(e);

        // 原版 ClMain.pas:2832-2845：按住 Alt + 左键点尸体 → SendButchAnimal，
        // CM_BUTCH 带 actor id（Recog）+ x/y/dir；ButchAnimal 只取鼠标格 ±1 的尸体。
        if (e.button === 0 && e.altKey) {
            const { tx, ty } = this._gridFromMouse(e);
            let target = null;
            let best = 99;
            for (const c of this.entities.values()) {
                if (!c._corpse) continue;
                const d = Math.max(Math.abs(c.x - tx), Math.abs(c.y - ty));
                if (d <= 1 && d < best) { best = d; target = c; }
            }
            if (target) {
                this.conn.send('butch', { actorId: target.id, x: tx, y: ty });
                // 原版 ClMain.pas:2840 发完 CM_BUTCH 后本地再 SendMsg(CM_SITDOWN)，
                // 不等服务端回包就播蹲下动作（HA.ActSitdown 456 / 2 帧 / 300ms）。
                const dx = target.x - this.self.x;
                const dy = target.y - this.self.y;
                const d = DIRMAP[Math.sign(dx) + ',' + Math.sign(dy)];
                if (d != null) this.self.dir = d;
                this.self._action = 'sitdown';
                this.self._actionAt = Date.now();
                return;
            }
        }

        // Shift + 左键（原版 ClMain.pas:2546 `if (target <> nil) or (ssShift in Shift)`）：
        //   ① 点中目标（怪/玩家/NPC）→ 强制攻击该目标（绕过「只能打怪」的筛选，NPC 由服务端拒绝）
        //   ② 没点中任何目标 → 朝鼠标方向空挥，并进入「按住持续挥刀」状态（松开左键/Shift 停）
        if (e.button === 0 && (e.shiftKey || this._shiftDown)) {
            // 原版 ClMain.pas:2852-2858：名字带「(主人名)」的宝宝不进攻击目标
            // （点自家宝宝落到拾取/移动分支）；本服按 masterId 识别。
            const target = this._actorAtScreen(mx, my, 'monster', true)
                || this._actorAtScreen(mx, my, 'player')
                || this._actorAtScreen(mx, my, 'npc');
            if (target && target.id !== this.self.id) {
                this.castTarget = target.id;   // 锁定目标（原版 g_TargetCret，无高亮）
                if (target.type === 'monster' || target.type === 'player') {
                    this.chaseTargetId = target.id;   // 锁定（NPC 不追）
                }
                this._tryAttack(target.id);
                return;
            }
            const dir = this._dirFromMouse(e);
            if (dir >= 0) {
                this._dirAttackHolding = true;
                this._dirAttackDir = dir;
                this._dirAttack(dir);   // 立即先挥一刀
                return;
            }
        }

        // Ctrl + 右键点玩家 = 查看他人装备（原版 ClMain.pas:2476-2489 →
        // CM_QUERYUSERSTATE → SM_SENDUSERSTATE → DUserState1 窗）。必须在右键「跑」
        // 分支之前拦截；只有活着的玩家（Race=0 且非死亡）才发。
        if (e.button === 2 && e.ctrlKey) {
            const target = this._actorAtScreen(mx, my, 'player');
            if (target && target.id !== this.self.id && !target.dead) {
                this.conn.send('queryUserState', { id: target.id });
                return;
            }
        }

        // 贴图区域判定（原版 GetAttackFocusCharacter）：仅左键触发怪物攻击/NPC 对话/玩家攻击/拾取；
        // 右键只用于「跑」，点 NPC/怪不对话不攻击
        if (e.button === 0) {
            const monster = this._actorAtScreen(mx, my, 'monster', true);
            if (monster && monster.hp > 0) {
                const d = this._dist(this.self, monster);
                this.castTarget = monster.id;    // 锁定目标（原版 g_TargetCret，无高亮）
                this.chaseTargetId = monster.id; // 锁定（原版 TargetCret：相邻砍、远了自动走过去）
                // 1 格正常攻击；2 格且刺杀开关开启 → 隔位刺杀（忽视防御）；更远则由 _tickChase 走过去
                if (d <= 1 || (d === 2 && this.self._longHit)) {
                    this._tryAttack(monster.id);
                }
                return;
            }
            const npc = this._actorAtScreen(mx, my, 'npc');
            if (npc) {
                // 原版点中 NPC 贴图即对话（客户端不限距离，服务端限 15 格）
                this.conn.send('npcTalk', { npcId: npc.id });
                return;
            }
            // 其他玩家（用户 2026-11-28「误点玩家就砍过去」修正）：原版
            // ClMain.pas:2554-2572 点玩家**只选中不攻击也不追击**——AttackTarget
            // 的守卫是 `(Race<>0 and …) or ssShift or (NameColor=ENEMYCOLOR=69)`，
            // Race=0 的普通玩家只有按住 Shift 强制或行会敌对红名才会挨刀。
            // 旧实现直接 chaseTargetId=player → 自动追上去砍，误点即结仇。
            // 强制攻击走 Shift+左键分支（上方），与本服「正当防卫/红名」PK 语义配合。
            const player = this._actorAtScreen(mx, my, 'player');
            if (player && player.id !== this.self.id) {
                this.castTarget = player.id;     // 仅锁定目标（原版 TargetCret := target）
                this.chaseTargetId = null;       // 不追击（原版 TargetX := -1）
                return;
            }
            const { tx, ty } = this._gridFromMouse(e);
            const gi = this._groundAt(tx, ty);
            if (gi && gi.x === this.self.x && gi.y === this.self.y) {
                this.conn.send('pickup', { itemId: gi.id });
                return;
            }
            // 原版 ClMain.pas:2696：StdMode 6 武器（鹤嘴锄等重武器）攻击发
            // CM_HEAVYHIT；点相邻石壁/矿堆（不可走格）→ 朝该方向重击，
            // 服务端遇 Shape 19 鹤嘴锄 + MINE 地图即挖矿（ObjBase.pas:8819-8847）。
            // 远处的墙不拦：仍按移动处理，走过去被服务端挡住（原版同样行为）。
            const tiles = this.mapActor.map && this.mapActor.map.tiles;
            const tile = tiles && tiles[tx] ? tiles[tx][ty] : null;
            if (tile && !tile.canStand
                && Math.max(Math.abs(tx - this.self.x), Math.abs(ty - this.self.y)) <= 1) {
                const wdir = this._dirTo(tx, ty);
                if (wdir >= 0) {
                    this.chaseTargetId = null;
                    this._dirAttack(wdir, true);
                    return;
                }
            }
        }

        // 空地移动：记录方向，按住持续朝该方向移动（主循环按间隔节流，快速点击不累计）
        this.chaseTargetId = null;   // 手动移动 → 取消锁定目标
        const dir = this._dirFromMouse(e);
        if (dir < 0) return;
        this._holding = true;
        this._mouseRun = run;
        this._mouseDir = dir;
        // 首次点击保持「立刻走一步」的手感，但**不能重置节流**：旧实现每次点击把
        // _lastMoveAt 归零，快速连点会绕过 WALK_INTERVAL 连发 N 条 move，服务端一次推进
        // N 格，镜头匀速追赶期间动画却已按 600ms 超时回 stand →「坐标还在动、人却不走路」。
        // 现在距离上次发送不足一个间隔时只挂 _pendingStep（布尔，N 次连点最多补 1 步）。
        const stepDur = run ? RUN_INTERVAL : WALK_INTERVAL;
        const now = Date.now();
        if (now - this._lastMoveAt >= stepDur) {
            this.conn.send('move', { dir, run });
            this._lastMoveAt = now;
            this._pendingStep = false;
        } else {
            this._pendingStep = true;
        }
    }

    // 鼠标移动：始终记录最近位置 + 悬停施法目标（原版 FocusCret），按住时实时更新移动方向
    _onMouseMove(e) {
        const { mx, my } = this._mouseXY(e);
        this._lastMouse = { mx, my };
        // 悬停目标追踪（怪物优先，其次玩家）
        const mon = this._actorAtScreen(mx, my, 'monster');
        const pl = this._actorAtScreen(mx, my, 'player');
        const monOk = mon && mon.hp > 0 && !GUARD_RACES.has(mon.race) ? mon : null;
        this.magicTarget = monOk || (pl && pl.id !== this.self.id ? pl : null);
        if (this._dirAttackHolding) {
            // 方向攻击持续中：实时更新朝向
            const dir = this._dirFromMouse(e);
            if (dir >= 0) this._dirAttackDir = dir;
            return;
        }
        if (!this._holding) return;
        const dir = this._dirFromMouse(e);
        if (dir >= 0) this._mouseDir = dir;
    }

    // 鼠标 → 游戏格子（渲染中心 + 卷动偏移反推，与 screenX/screenY 互逆）
    _gridFromMouse(e) {
        const { mx, my } = this._mouseXY(e);
        return this._gridFromXY(mx, my);
    }

    _gridFromXY(mx, my) {
        const ox = Math.floor((SCREEN_WIDTH - 48) / 2);
        const oy = Math.floor((MAPSURFACEHEIGHT - 32) / 2);
        const tx = Math.floor((mx - ox + this.mapActor._shiftX) / 48) + this.mapActor._cx;
        const ty = Math.floor((my - oy + this.mapActor._shiftY) / 32) + this.mapActor._cy;
        return { tx, ty };
    }

    _dist(a, b) {
        return Math.max(Math.abs(a.x - b.x), Math.abs(a.y - b.y));
    }

    // 鼠标事件 → canvas 内 800×600 逻辑坐标
    _mouseXY(e) {
        const { x, y } = toLocal(e.clientX, e.clientY, this._canvas);
        return { mx: x, my: y };
    }

    // 贴图区域命中实体（原版 GetAttackFocusCharacter：贴图中间 40×70 判定）
    _actorAtScreen(mx, my, type, skipOwnSlave = false) {
        for (const e of this.entities.values()) {
            if (e.type !== type) continue;
            if (skipOwnSlave && this._isOwnSlave(e)) continue;
            const sp = this._sprite(e);
            const layers = sp.getLayers(Date.now());
            if (!layers || !layers.length) continue;
            // 实体屏幕锚点（self 含走动画偏移 offsetX/offsetY）
            const isSelf = e.id === this.self.id;
            const ox = isSelf ? (this._viewX - e.x) * 48 : 0;
            const oy = isSelf ? (this._viewY - e.y) * 32 : 0;
            const anchorX = this.mapActor.screenX(e.x) + ox;
            const anchorY = this.mapActor.screenY(e.y) + oy;
            for (const layer of layers) {
                if (!layer.canvas) continue;
                const dx = anchorX + (layer.px || 0);
                const dy = anchorY + (layer.py || 0);
                const cw = layer.canvas.width;
                const ch = layer.canvas.height;
                const centx = cw > 40 ? (cw - 40) / 2 : 0;
                const centy = ch > 70 ? (ch - 70) / 2 : 0;
                if (mx >= dx + centx && mx <= dx + cw - centx
                    && my >= dy + centy && my <= dy + ch - centy) {
                    return e;
                }
            }
        }
        return null;
    }

    _actorAt(tx, ty, type) {
        for (const e of this.entities.values()) {
            if (e.type === type && e.x === tx && e.y === ty) return e;
        }
        return null;
    }

    /** 自家召唤物（原版 ClMain.pas:2870 靠名字带「(主人名)」括号识别不攻击；
     *  本服服务端已按原版口径下发带括号名字，但判归属仍用 masterId，不解析名字）。 */
    _isOwnSlave(e) {
        return !!e && e.type === 'monster' && e.masterId === (this.self && this.self.id);
    }

    _groundAt(tx, ty) {
        for (const g of this.groundItems.values()) {
            if (g.x === tx && g.y === ty) return g;
        }
        return null;
    }

    /**
     * 脚下地砖的三层图库索引（供脚步音分类，原版 Actor.pas:2169-2257）。
     * 原版把坐标 `div 2 * 2` 对齐到 2×2 大地砖，这里照抄（取偶数格）。
     * 返回 null 表示地图还没进好，调用方退回默认地面音。
     */
    _terrainAt(x, y) {
        const tiles = this.mapActor && this.mapActor.map && this.mapActor.map.tiles;
        if (!tiles) return null;
        const tx = Math.floor(x / 2) * 2, ty = Math.floor(y / 2) * 2;
        const col = tiles[tx] || tiles[x];
        if (!col) return null;
        const t = col[ty];
        if (!t) return null;
        return { bng: t.bng, mid: t.mid, fr: t.obj };
    }

    /**
     * 把实体登记到音频模块：怪物叫声按 Appr×10+200，人形受击/攻击/惨叫音
     * 按原版 m_btWeapon / m_btDress / m_btSex 选（weapon/dress 都是 shape*2+sex）。
     */
    _registerSound(e) {
        if (!e || e.id == null) return;
        sound.registerEntity(e.id, e.type, e.appr, {
            weapon: e.weapon, dress: e.dress, sex: e.sex,
        });
    }

    onMessage(type, msg) {
        // 面对面交易 / 组队状态交给独立 UI 模块处理（与游戏画面消息互不干扰）
        if (this.tradePartyUI) this.tradePartyUI.handleMessage(type, msg);
        switch (type) {
            case 'backToSelectResult':
                // 原版 Alt-X：服务端保留登录态与连接，客户端切回人物选择场景。
                // 服务端随后发 characterList，会路由到新的 SelectCharScene。
                if (msg.ok) this.manager.switchTo(new SelectCharScene(this.manager));
                break;
            case 'entityAdd':
                // 跳过自己：self 持有 enterGame 快照里的完整对象（toPlayerJson），
                // 不能被 toBriefJson 的简化实体覆盖，否则 self 与 entities[id] 引用分离。
                if (msg.entity && this.self && msg.entity.id !== this.self.id) {
                    const cur = this.entities.get(msg.entity.id);
                    if (msg.entity.corpse && cur && cur._corpse) {
                        // 已有尸体（死亡消息刚处理完，或挖肉后 skeleton 变化）：
                        // 只就地更新字段，**不要替换对象**。_sprite 按对象引用
                        // 缓存（:3874），替换会新建 ActorSprite，已加载的尸体帧
                        // 全丢 → 尸体消失一瞬再出现（用户反馈的视效异常）。
                        cur._corpse = true;
                        cur.alive = false;
                        cur.skeleton = !!msg.entity.skeleton;
                        // 正在播死亡动画（稻草人 SM_NOWDEATH 火焰爆炸）时别掐掉，
                        // 否则 entityAdd(corpse) 会把刚设的 die 腰斩成定格帧。
                        const dying = cur._action === 'die' && cur._dieUntil && Date.now() < cur._dieUntil;
                        this._clearMoveInterpolation(cur);
                        if (!dying) {
                            cur._action = 'death';
                            cur._dieUntil = 0;
                        }
                        this._sprite(cur).prefetchDeathFrame(cur);
                    } else {
                        // 换图 / 后进视野时直接看到的是已经躺好的尸体（原版 GetDefaultFrame）
                        if (msg.entity.corpse) {
                            msg.entity._corpse = true;
                            msg.entity._action = 'death';
                            msg.entity._actionAt = Date.now();
                        }
                        this.entities.set(msg.entity.id, msg.entity);
                        if (msg.entity.corpse) this._sprite(msg.entity).prefetchDeathFrame(msg.entity);
                    }
                    this._registerSound(msg.entity);
                }
                break;
            case 'entityRemove':
                this.entities.delete(msg.id);
                sound.unregisterEntity(msg.id);
                break;
            case 'move': {
                // 原版 SM_WALK 携带 feature，客户端对未知 id 现场建 actor
                // （PlayScn.pas SendMsg → FindActor 找不到就 NewActor）。
                // 怪物从视野外走进来时，站着不动的玩家只收得到 move——
                // 不在这里建实体就会「挨打有声、怪看不见，一动才出现」。
                if (msg.entity && (!this.self || msg.entity.id !== this.self.id)
                    && !this.entities.has(msg.id)) {
                    this.entities.set(msg.entity.id, msg.entity);
                    this._registerSound(msg.entity);
                }
                const e = this.entities.get(msg.id);
                if (e) {
                    // 尸体不消费移动（不写插值、不切 walk）：怪死在移动中途时，
                    // 服务端不再发它的 move，但缓冲里晚到的步会落到尸体头上，
                    // 造成「死亡怪轻微位移」。复活消息（alive）会重置视觉状态。
                    if (e._corpse || e.alive === false) break;
                    // 出土/复活动作（death 段正向播）未播完：原版 Actor.pas:1622
                    // 动作未结束不消费下一条消息。最小机制：只覆盖单槽 _pendingMove，
                    // 不改显示坐标、不启动插值、不切动作；到期由渲染循环衔接。
                    if (e._actionUntil && Date.now() < e._actionUntil) {
                        e._pendingMove = { x: msg.x, y: msg.y,
                                           dir: msg.dir, run: msg.run, rush: msg.rush };
                        break;
                    }
                    const moved = (e.x !== msg.x || e.y !== msg.y);
                    if (!moved) {
                        // 纯转向（位置不变，如攻击/挖肉前转身）：人还在走就排队，
                        // 否则会边滑边转身（托管「转向滑步」）。
                        if (msg.dir != null && msg.dir !== e.dir) this._queueAction(e, { dir: msg.dir });
                        break;
                    }
                    // 记录移动起点（非 self 实体走动画过渡用：从旧格滑到新格）。
                    // item 5（2026-11-28 多人「跳着走」）：旧实现插值恒 720ms，
                    // 远端玩家跑 360/走 540ms 一步——新步到达时上一段没播完，
                    // 残余偏移被直接丢弃 → 视觉瞬移。改为按该步实际步长插值，
                    // 且新步把上一段的「当前视觉位置」并入新起点（连走不跳变）。
                    const isSelfEnt = (e === this.self || (this.self && e.id === this.self.id));
                    let fromX = e.x, fromY = e.y;
                    if (!isSelfEnt && e._moveAt != null && e._fromX != null) {
                        const pt = Math.min(1, (Date.now() - e._moveAt)
                            / (e._stepDur || MONSTER_MOVE_DUR));
                        fromX = e._fromX + (e.x - e._fromX) * pt;
                        fromY = e._fromY + (e.y - e._fromY) * pt;
                    }
                    e._fromX = fromX; e._fromY = fromY;
                    e.x = msg.x; e.y = msg.y; e.dir = msg.dir;
                    if (isSelfEnt) {
                        // 镜头追赶速度跟**这一步实际的步长**走。旧实现读 _mouseRun（玩家
                        // 自己是否按右键），托管/自动寻路跑步时它恒为 false → 按走速
                        // 540ms/格追 360ms/格的跑步，每步落后 1/3 格，实测最大落后 5.7 格，
                        // 人早已站定挖肉，画面还在滑（HANDOFF §126）。
                        this._selfStepDur = msg.rush ? RUSH_INTERVAL
                            : (msg.run ? RUN_INTERVAL : WALK_INTERVAL);
                    }
                    if (moved) {
                        // 冲撞（野蛮冲撞）用 rush 动画，普通移动用 run/walk
                        const action = msg.rush ? 'rush' : (msg.run ? 'run' : 'walk');
                        // 动作切换才重置动画相位；连续同动作保持相位连续（避免每步重播前几帧）
                        if (e._action !== action) {
                            e._action = action;
                            e._actionAt = Date.now();
                        }
                        // item 5：每实体记录本步插值时长。远端「玩家」按协议
                        // run/rush 标志取 360/540（与服务端步频一致）；怪物/NPC
                        // 维持 720（walk 动画周期，服务端怪走速更慢，无跳步问题）。
                        e._stepDur = (e.type === 'player')
                            ? (msg.rush ? RUSH_INTERVAL : (msg.run ? RUN_INTERVAL : WALK_INTERVAL))
                            : MONSTER_MOVE_DUR;
                        e._lastMoveAt = Date.now();   // 停止超时回 stand 用
                        e._moveAt = Date.now();
                    }
                    // 纯转向（位置不变，如攻击转身）：只更新 dir，不触发移动动画
                }
                break;
            }
            case 'entityHp': {
                // 旁观者血条：服务端把「玩家血量变化」合批广播给周围玩家
                // （原版 SM_STRUCK 的 HP 字段被注释，自己那份走 SM_HEALTHSPELLCHANGED，
                // 这里补的 entityHp 只带 hp，不动其它属性）。
                if (msg.id === this.self?.id) break;   // 自己的血量以 stats 为准
                const e = this.entities.get(msg.id);
                if (e) {
                    if (msg.hp !== undefined) e.hp = msg.hp;
                    if (msg.maxHp) e.maxHp = msg.maxHp;
                }
                break;
            }
            case 'stats': {
                const e = this.entities.get(msg.id);
                if (e) {
                    // 状态栏数据（本服功能）：服务端只给本人 stats 附带 buffs
                    if (msg.buffs !== undefined && e === this.self && this.statusBars) {
                        this.statusBars.update(msg.buffs);
                    }
                    if (msg.hp !== undefined) e.hp = msg.hp;
                    if (msg.maxHp !== undefined) e.maxHp = msg.maxHp;
                    if (msg.mp !== undefined) e.mp = msg.mp;
                    if (msg.maxMp !== undefined) e.maxMp = msg.maxMp;
                    if (msg.level !== undefined) e.level = msg.level;
                    if (msg.exp !== undefined) e.exp = msg.exp;
                    // 原版 SM_ABILITY 一次带全：MaxExp / Weight / MaxWeight 与等级同批下发。
                    // 缺了 maxExp 的话升级后 EXP 条会一直拿旧阈值算（恒满）。
                    if (msg.maxExp !== undefined) e.maxExp = msg.maxExp;
                    if (msg.weight !== undefined) e.weight = msg.weight;
                    if (msg.maxWeight !== undefined) e.maxWeight = msg.maxWeight;
                    if (msg.gold !== undefined) e.gold = msg.gold;
                    if (msg.gm !== undefined) e.gm = !!msg.gm;   // GM 标记（Ctrl+大地图传送用）
                    if (msg.skills !== undefined) {
                        e.skills = msg.skills;   // 技能快捷键更新
                        // 修炼点（CurTrain/MaxTrain）实时刷新：原版 RM_MAGIC_LVEXP
                        // 每 3s 推 CurTrain（ObjBase.pas:22294），技能页开着时可见
                        // 2/10、3/10 递增；旧实现只在打开/翻页时渲染一次，
                        // 开着面板打怪只会看到快照，从 1/10 直接跳 1/20。
                        if (e === this.self && this.stateWin
                                && this.stateWin.style.display === 'block'
                                && this.statePage === 3) {
                            this._refreshSkillPage();
                        }
                        // 触屏技能键文字随绑定变化（F11 改键 / 学新技能）
                        if (e === this.self && this.touch) this.touch.refreshSkills();
                    }
                    // 战斗属性（幽灵盾/神圣战甲等 buff 改变 AC/MAC，F10 状态页实时刷新）
                    if (msg.ac !== undefined) e.ac = msg.ac;
                    if (msg.mac !== undefined) e.mac = msg.mac;
                    if (msg.dc !== undefined) e.dc = msg.dc;
                    if (msg.mc !== undefined) e.mc = msg.mc;
                    if (msg.sc !== undefined) e.sc = msg.sc;
                    if (msg.hit !== undefined) e.hit = msg.hit;     // 准确（与战斗判定同源的完整值）
                    if (msg.speed !== undefined) e.speed = msg.speed; // 敏捷（与战斗判定同源的完整值）
                    // 原版 SM_SUBABILITY 的五项抗性/恢复（FState.pas:2582-2595）。
                    // 服务端此前从不下发，面板恒显 +0%；补上后换装/状态药实时刷新。
                    if (msg.antiMagic !== undefined) e.antiMagic = msg.antiMagic;
                    if (msg.antiPoison !== undefined) e.antiPoison = msg.antiPoison;
                    if (msg.poisonRecover !== undefined) e.poisonRecover = msg.poisonRecover;
                    if (msg.healthRecover !== undefined) e.healthRecover = msg.healthRecover;
                    if (msg.spellRecover !== undefined) e.spellRecover = msg.spellRecover;
                    // 状态特效：魔法盾 / 隐身 / 中毒 / 定身 / 战士开关
                    if (msg.shield !== undefined) {
                        if (msg.shield && !e._shield) e._shieldAt = Date.now();   // 护盾开启时间（成形动画用）
                        e._shield = msg.shield;
                    }
                    if (msg.hidden !== undefined) e._hidden = msg.hidden;
                    if (msg.poison !== undefined) e._poison = msg.poison;          // 红毒（掉血）
                    if (msg.poisonArmor !== undefined) e._poisonArmor = msg.poisonArmor;   // 绿毒（减防）
                    if (msg.nameColor !== undefined) e.nameColor = msg.nameColor;   // 宠物名字颜色随等级
                    if (msg.raceImg !== undefined) e.raceImg = msg.raceImg;         // 神兽变身（raceImg 54↔55，换动作表）
                    if (msg.appr !== undefined) e.appr = msg.appr;                  // 神兽变身（appr 170↔171，换图库偏移段）
                    if (msg.appr !== undefined) this._registerSound(e);             // 同步怪物叫声 Appr（神兽变身换音）
                    if (msg.paralyzed !== undefined) {
                        if (msg.paralyzed && !e._paralyzed) e._paralyzedAt = Date.now();   // 麻痹开始时间（钉住动画用）
                        e._paralyzed = msg.paralyzed;
                    }
                    if (msg.wideHit !== undefined) e._wideHit = msg.wideHit;
                    if (msg.longHit !== undefined) e._longHit = msg.longHit;
                    if (msg.fireHit !== undefined) e._fireHit = msg.fireHit;
                    // 升级视觉特效：原版 SM_LEVELUP → DrawEffectHum(8)
                    // （ClMain.pas:4825-4832，音效 s_meltstone 由 SoundManager 播）。
                    // 服务端不发独立 levelup 消息，这里按自身 stats.level 跳变触发。
                    if (e === this.self && msg.level !== undefined) {
                        if (this._selfLevel != null && msg.level > this._selfLevel) {
                            this._spawnLevelupFx();
                        }
                        this._selfLevel = msg.level;
                    }
                    // 回血飘字：stats.healed = 本拍药池/治愈池真实加到 HP 的数值
                    // （服务端 _regen / 宝宝即时加血路径下发，自然回复不带）。
                    // 原版对应 BoAbilSeeHealGauge 的治疗量可见性（Magic.pas:333），
                    // 表现上借绿色上飘数字呈现。
                    if (msg.healed > 0) {
                        this._spawnDamageNumber(e.x, e.y, msg.healed, null, '#4be04b');
                    }
                    // 中毒掉血飘字（stats.poisonDamage = 本跳红毒真实扣血）：
                    // 紫色贴合毒雾主题，与挨打的红字、回血的绿字区分。
                    // 用户 2026-12-13 #19：自己中的毒 = 怪物（或道士）造成的持续
                    // 伤害，按「怪→我伤害红色」口径改 #ff5050；他人/怪物实体
                    // 的毒跳（托管代理 stats 广播路径）保持紫色不变。
                    if (msg.poisonDamage > 0) {
                        this._spawnDamageNumber(e.x, e.y, msg.poisonDamage, null,
                            e === this.self ? '#ff5050' : '#b45ce0');
                    }
                }
                // 状态窗口打开时同步刷新当前页（属性页 AC/MAC 随 buff 变化、技能页快捷键变更）
                if (this.stateWin && this.stateWin.style.display === 'block') {
                    this._refreshStateWin();
                }
                break;
            }
            case 'openHealth': {
                // 原版 RM_OPENHEALTH → SM_OPENHEALTH（ObjBase.pas:6290）：把目标标成
                // m_boOpenHealth（心灵启示 28，STATE_OPENHEATH 计时到期再 RM_CLOSEHEALTH）。
                // 客户端 DrawScrn.pas:305-307 据此决定画不画头顶血条。
                const t = this.entities.get(msg.id);
                if (t) {
                    t.openHealth = msg.until || 0;
                    if (msg.maxHp > 0) { t.hp = msg.hp; t.maxHp = msg.maxHp; }
                }
                break;
            }
            case 'attack': {
                const a = this.entities.get(msg.attackerId);
                const t = this.entities.get(msg.targetId);
                // 目标受击/飘字/命中特效：挂在攻击者挥刀**真正开始**之后 HIT_FRAME_MS。
                // 攻击者还在走时挥刀会排队（_queueAction），命中也跟着顺延，避免「先爆后砍」。
                const startHit = () => {
                    if (!t || msg.noDamage) return;
                    setTimeout(() => this._attackHit(msg), HIT_FRAME_MS);
                };
                // 挖矿走 SM_HEAVYHIT：原版 HA.ActHeavyHit（264 起 6 帧×90ms）
                // 与普通挥砍（200 起）是两段动画，别再复用 attack。
                const anim = msg.heavyHit ? 'heavyHit' : 'attack';
                const onAttackStart = () => {
                    this._attackStartFx(a, msg);
                    if (msg.dig) {
                        // body='DIG' → THumActor.RunFrameAction 第 5 帧（≈450ms）
                        // 播 Effect.wil 的 8*Dir+3..5 碎石飞溅 + s_strike_stone(91)。
                        setTimeout(() => {
                            this._spawnFx({ kind: 'digFrag', dir: msg.dir,
                                            x: a.x, y: a.y });
                            sound.play(SFX.strikeStone, { gap: 80, key: 'digStone' });
                        }, 450);
                    }
                };
                // noAttackAnim：冲撞等不触发攻击者攻击动作（只播目标受击，对齐原版 RM_STRUCK）
                if (a && !msg.noAttackAnim) {
                    // dir 对齐原版 SM_HIT 的 wParam（= m_btDirection）：怪物攻击
                    // 前已转向目标（Attack(m_TargetCret, btDir)），玩家轻微位移后
                    // 下一刀必须面向新位置。
                    this._queueAction(a, {
                        action: anim,
                        dir: msg.dir,
                        fns: [onAttackStart, startHit],
                    });
                } else {
                    startHit();
                }
                break;
            }
            case 'flyAxe': {
                // 远程怪射箭/投斧：攻击者播攻击动画 + 箭矢从攻击者飞向目标（延迟伤害由服务端结算）
                const a = this.entities.get(msg.attackerId);
                if (a) {
                    if (msg.dir !== undefined) a.dir = msg.dir;   // 对齐 SM_HIT 朝向语义
                    a._action = 'attack'; a._actionAt = Date.now();
                    const dir16 = this._dir16From(a.x, a.y, msg.x, msg.y);
                    this._spawnFx({ kind: 'flyAxe', sx: a.x, sy: a.y, x: msg.x, y: msg.y, dir16 });
                }
                break;
            }
            case 'lightning': {
                // 电僵尸 RM_LIGHTING（ObjMon.pas:944）：沿朝向放贯穿闪电。
                // 复用疾光电影 jgdy 的 magic.wil 970+Dir16*10 帧（玩家技能
                // 已是同款素材）；伤害由服务端 MagPassThrough 逐格结算，
                // 前端只播射线，不模拟命中。
                const a = this.entities.get(msg.attackerId);
                if (a) {
                    if (msg.dir !== undefined) a.dir = msg.dir;
                    a._action = 'attack'; a._actionAt = Date.now();
                }
                const def = FX_FRAMES.jgdy;
                const dir16 = (msg.dir ?? 0) * 2;
                this._spawnFx({
                    kind: 'beam', lib: def.lib,
                    base: def.base + dir16 * (def.dirStride || 10),
                    frames: def.frames, ft: def.ft,
                    sx: msg.x, sy: msg.y, dir16,
                });
                break;
            }
            case 'heartSpike': {
                // 赤月恶魔地刺（RM_NORMALEFFECT/NE_HEARTPALP → UseNormalEffect，
                // ClMain.pas:2188）：目标脚下 mon14 410 起 6 帧×120ms 地刺，
                // blend=FALSE 普通混合（不是 lighter 光效）。
                this._spawnFx({ kind: 'heartSpike', x: msg.x, y: msg.y });
                break;
            }
            case 'digUp': {
                // RM_DIGUP → SM_DIGUP（ClMain.pas:4970）：僵尸2/僵尸20/石墓尸王、
                // 食人花出土。消息带 entity（原版 FindActor 找不到就 NewActor），
                // 动作 = ActDeath 段正向播放（AxeMon.pas:352），脚下叠单帧尘土
                // （mon6 ZOMBIDIGUPDUSTBASE=420+dir，clEvent.pas:105，原版 blend=FALSE）。
                const ent = msg.entity;
                if (ent && (!this.self || ent.id !== this.self.id)) {
                    this.entities.set(ent.id, ent);
                    this._registerSound(ent);
                    this._clearMoveInterpolation(ent);
                    ent._action = 'digup';
                    ent._actionAt = Date.now();
                    // 到期前到达的 move 进单槽缓存（原版 Actor.pas:1622 动作未
                    // 结束不消费下一条消息）；时长按该实体 death 段帧数×ftime。
                    ent._actionUntil = Date.now() + this._deathSegMs(ent);
                    this._spawnFx({ kind: 'digDust', x: msg.x, y: msg.y, dir: msg.dir || 0 });
                }
                break;
            }
            case 'pileStones': {
                // 挖矿命中在原版 ET_PILESTONES 地面事件（5 分钟，EventParam 1~5
                // 决定 Effect.wil 64+i 的碎石堆图）。同一格再命中只加高等级、
                // 刷新存活时间，不重复建事件。
                const cur = this.effects.find(f => f.kind === 'pileStones'
                    && f.x === msg.x && f.y === msg.y);
                if (cur) {
                    cur.level = Math.max(1, Math.min(5, msg.level || 1));
                    cur.startAt = Date.now();
                } else {
                    this._spawnFx({ kind: 'pileStones', x: msg.x, y: msg.y,
                                    level: Math.max(1, Math.min(5, msg.level || 1)) });
                }
                break;
            }
            case 'alive': {
                // RM_ALIVE → SM_ALIVE（Grobal2.pas RM_ALIVE=10153 / SM_ALIVE=27，
                // ClMain.pas:4786）：race 96 复活僵尸原地复活。原版客户端
                // m_boDeath/m_boSkeleton := FALSE（Actor.pas:1462-1465），动作 =
                // ActDeath 段按方向正向播放（AxeMon.pas:424）+ 出场音
                // （Actor.pas:2401 SM_ALIVE → PlaySound(m_nAppearSound)）。
                const ent = msg.entity;
                if (ent && (!this.self || ent.id !== this.self.id)) {
                    this.entities.set(ent.id, ent);
                    this._registerSound(ent);
                    // 复活重新初始化视觉状态：清尸体遗留的插值/挂起 move，
                    // 动作 = ActDeath 段正向播（躺尸抖一下站起来），期间 move 缓存。
                    this._clearMoveInterpolation(ent);
                    ent.alive = true;
                    ent._corpse = false;
                    ent._dieUntil = 0;
                    ent.skeleton = false;
                    ent._action = 'alive';
                    ent._actionAt = Date.now();
                    ent._actionUntil = Date.now() + this._deathSegMs(ent);
                }
                break;
            }
            case 'death': {
                // 播死亡动画。原版 SM_DEATH 后 actor 不删除，尸体一直留到
                // dwMakeGhostTime（ObjBase.pas:3769，3 分钟）才由服务端广播
                // RM_DISAPPEAR。**所有**怪都留尸体，不只是可挖肉的动物——
                // 以前非动物不带 corpse 标记，客户端把尸体当活物画，于是出现
                // 「怪不动、头顶一根空血条、走开才消失」（用户反馈）。
                const e = this.entities.get(msg.id);
                if (e) {
                    e._corpse = true;
                    e.alive = false;
                    // 清移动插值/挂起 move：死了不能再滑步（「死亡怪轻微位移」根因），
                    // 挂起的 digup/alive 到期计时也随之作废。
                    this._clearMoveInterpolation(e);
                    // 原版 Actor.pas:1430-1434 的 SM_DEATH 把 StartFrame 直接
                    // 定格到 ActDie 末帧，**怪物不播倒地动画**（只有玩家自己
                    // SM_NOWDEATH 播完整 ActDie，见 :1436-1441；特殊类
                    // TStoneMonster 才播，AxeMon.pas:2158）。
                    // 旧实现给所有怪播 1400ms，可服务端紧接着下发的
                    // entityAdd(corpse) 会替换实体对象，动画约 150ms 就被
                    // 腰斩、sprite 重建导致纹理缓存全丢（尸体消失一瞬再出现），
                    // 正是「怪物死后视效不对」的根因。这里前后统一为静止帧。
                    // 原版 Actor.pas：SM_DEATH（别人看到玩家死，:1036-1043）
                    // 把 startframe 设成 endframe，**直接定格 ActDie 末帧不播动画**；
                    // 只有 SM_NOWDEATH（自己死，:1044-1050 / :2759-2765）才播完整。
                    // 旧实现给所有玩家都播 die 动画，且玩家段表无 death 映射，
                    // 动画一结束就回退 stand → 击杀者看到死者「又站起来」。
                    if (e.type === 'player' && this.self && e.id === this.self.id) {
                        e._action = 'die';
                        e._actionAt = Date.now();
                        e._dieUntil = Date.now() + 4 * 120;   // HA.die: 4 帧 ×120ms
                    } else if (e.type !== 'player') {
                        // 原版所有怪物当场死亡都播 ActDie 倒地动画：
                        // TCreature.Die（ObjBase.pas:2800）无条件 SendRefMsg
                        // (RM_DEATH, ..., 1) → lparam3=1 → 转发 SM_NOWDEATH
                        // （ObjBase.pas:12582-12584）；客户端 SM_NOWDEATH
                        // （Actor.pas:1044-1050）不折叠 startframe，完整播放
                        // ActDie 段。SM_DEATH 定格末帧（:1036-1043）只用于
                        // 「新进视野看到已死 actor」（:1865 lparam3=0）。
                        // 旧实现误读为「怪物不播倒地动画」，只给稻草人
                        // （raceImg 18）特判，其他怪全走定格，于是只有稻草人
                        // 看起来会"爆炸"（那是它独有的死亡火焰叠加）。
                        // 段表无 die 段或 0 帧（MA9 等定格怪帧数=1 也算无动画）
                        // 维持定格尸体。稻草人的火焰叠加在 ActorSprite
                        // _frameSpec（AxeMon.pas:351-358 BoUseEffect）。
                        const segs = A.raceByPM(e.raceImg);
                        const die = segs && segs.die;
                        if (die && die.frame > 1 && die.ftime > 0) {
                            e._action = 'die';
                            e._actionAt = Date.now();
                            e._dieUntil = Date.now() + die.frame * die.ftime;
                        } else {
                            e._action = 'death';
                            e._actionAt = Date.now();
                            e._dieUntil = 0;
                        }
                    } else {
                        e._action = 'death';
                        e._actionAt = Date.now();
                        e._dieUntil = 0;
                    }
                    this._sprite(e).prefetchDeathFrame(e);
                    if (msg.animal) {
                        // 原版 m_boAnimal 覆盖的不只是鸡鹿羊狼：毒蜘蛛/蝎子/
                        // 食人花/洞蛆也能 Alt+左键挖尸体（挖空后不出肉）。
                        this._log('[提示] 按住 Alt + 左键点击尸体可以挖取', '#e8d9b0');
                    }
                }
                if (this.castTarget === msg.id) this.castTarget = null;
                // 原版 SM_NOWDEATH（Actor.pas:2388-2395）：自己死亡 → PlayBGM
                // (bmg_gameover) + m_boDeath，PlayScn.pas:1476 把 ObjSurface
                // 切成 ceGrayScale 黑白屏，服务端不回城、不换图。
                if (this.self && msg.id === this.self.id) {
                    this._selfDead = true;
                    if (this.mapActor) this.mapActor.selfDead = true;
                    this._holding = false;
                    this._cancelNav(true);
                    this._pendingStep = false;
                    this._dirAttackHolding = false;
                    this._mouseDir = -1;
                    this.chaseTargetId = null;
                    this._clearPicked();
                    this._log('[系统] 你被击败了。按 Esc →「返回角色选择」重新登录即可在出生点复活。', '#ff8a8a');
                }
                break;
            }
            case 'butch': {
                // RM_BUTCH → SM_BUTCH：原版客户端把它**转成 SM_SITDOWN**
                // （ClMain.pas:4649），播放 HA.ActSitdown（456 / 2 帧 / 300ms）。
                // 自己的动作由点击时本地播放（ClMain.pas:2840 同款预测），这里只管别人。
                const a = this.entities.get(msg.actorId);
                if (a) this._queueAction(a, { action: 'sitdown', dir: msg.dir });
                // 出肉后尸体变骷髅（原版 RM_SKELETON → m_boSkeleton，尸体**不删**，
                // 仍留到 makeGhost 时间）。骷髅帧 = ActDeath.start，不带方向。
                const corpse = this.entities.get(msg.id);
                if (corpse && msg.meat && !corpse.skeleton) {
                    corpse.skeleton = true;
                    corpse._action = 'death';
                    corpse._dieUntil = 0;
                    this._sprite(corpse).prefetchDeathFrame(corpse);
                }
                break;
            }
            case 'spellCast': {
                // 原版 RM_SPELL → SM_SPELL（Magic.pas:270）：只播施法**动作**，
                // 飞行特效由成功 case 的 RM_MAGICFIRE（magicFire 消息）驱动。
                const c = this.entities.get(msg.casterId);
                // 施法动作（HA.spell 段，与普通攻击 hit 段不同）；怪物施法者不覆盖——
                // 神兽吐火等由 attack 消息设置攻击动画（ActAttack 两足站立喷火），避免被 spell→stand 回退覆盖
                if (c && c.type === 'player') {
                    // 原版客户端按 actor 消息队列**串行**处理：走完一步才播施法
                    // （§114 起源，§126 统一进 _queueAction，自己也排队）。
                    this._queueAction(c, { action: 'spell', dir: msg.dir });
                }
                break;
            }
            case 'magicFire': {
                {
                    const c0 = this.entities.get(msg.casterId);
                    if (c0 && c0._pendingAct && !msg.__deferred) {
                        // 施法动作还在排队（人没走完这一步）：飞行/爆炸特效跟着动作一起放
                        c0._pendingAct.fns.push(() => this.onMessage('magicFire', { ...msg, __deferred: true }));
                        break;
                    }
                }
                // 原版 RM_MAGICFIRE → UseMagicFire（ClMain.pas:2475）：施法特效，
                // 只有服务端确认放出的技能才播（护身符缺失/没蓝走 spellFail）
                const c = this.entities.get(msg.casterId);
                const vfx = MAGIC_VFX[msg.magicId];
                const tx = msg.targetX ?? (c ? c.x : 0);
                const ty = msg.targetY ?? (c ? c.y : 0);
                // 施法发动音效（Actor.pas:2605-2608）：弹道魔法播发射音(+1)，
                // 定点/无弹道魔法播爆炸音(+2)。bofly=TRUE ⇔ EffectType ∈
                // {mtFly1, mtExploBujauk8, mtBujaukGroundEffect9}（PlayScn.pas:1531/1703/1713），
                // 恰好等价于 MAGIC_VFX 的 fly 系；雷电术 11 走后者 → 10112 雷声。
                // 音效跟视觉同步：施法动作排队时（上面 __deferred 分支）不会走到这里。
                if (vfx && vfx.fly) sound.magicFire(msg.magicId);
                else sound.magicExplode(msg.magicId);
                if (vfx && vfx.fly && c) {
                    // 服务端已算好符纸飞行终点（撞高墙时中断在墙前，targetX/Y=中断点）；
                    // blocked 表示撞墙：符纸停在墙前消失，不转命中爆炸
                    this._spawnFx({
                        kind: 'fly',
                        fx: vfx.fly,
                        sx: c.x, sy: c.y,
                        x: tx, y: ty,
                        hit: msg.blocked ? null : (vfx.hit || null),
                        magicId: msg.magicId,
                        dir16: this._dir16From(c.x, c.y, tx, ty),   // 灵魂火符等按飞行方向选帧
                    });
                } else if (vfx && vfx.firegun && c) {
                    // 地狱火：火焰从角色向目标方向喷射（原版 TFireGunEffect，火焰团沿连线推进）
                    this._spawnFx({
                        kind: 'firegun',
                        fx: vfx.firegun,
                        sx: c.x, sy: c.y,
                        x: tx, y: ty,
                    });
                } else if (vfx && vfx.beam && c) {
                    // 疾光电影：闪电从角色沿方向延伸（原版 TLightingThunder，970+Dir16*10 帧）
                    const dir16 = this._dir16From(c.x, c.y, tx, ty);
                    const def = FX_FRAMES[vfx.beam];
                    this._spawnFx({
                        kind: 'beam',
                        lib: def.lib,
                        base: def.base + dir16 * (def.dirStride || 10),
                        frames: def.frames,
                        ft: def.ft,
                        sx: c.x, sy: c.y,
                    });
                } else if (vfx && vfx.self && c) {
                    // 自身特效（抗拒火环/地狱雷光）：在施法者位置播放
                    this._spawnFx({ kind: 'hit', fx: vfx.self, x: c.x, y: c.y });
                } else if (vfx && vfx.hit && !vfx.fly) {
                    // 定点命中（爆裂/冰咆哮/圣言/治愈等）：直接在目标点播放。
                    // 带上 magicId/targetId：诱惑之光（原版 PlayScn.pas:1459-1466
                    // 特效绑 TargetActor）渲染时按目标当前位置画，其余技能忽略。
                    this._spawnFx({ kind: 'hit', fx: vfx.hit, x: tx, y: ty,
                                    magicId: msg.magicId, targetId: msg.targetId });
                }
                break;
            }
            case 'spellFail': {
                // 原版 RM_MAGICFIREFAIL → UseMagicFireFail（ClMain.pas:2496）：
                // 施法失败（没蓝 / 护身符缺失）挥手放下，无任何特效
                const c = this.entities.get(msg.casterId);
                if (c && c.type === 'player') { c._action = 'stand'; c._actionAt = Date.now(); }
                break;
            }
            case 'fireWall': {
                // 火墙地面特效（持续到时限）
                const dur = (msg.duration || 8) * 1000;
                this._spawnFx({ kind: 'ground', fx: 'firewall', x: msg.x, y: msg.y, dur });
                break;
            }
            case 'spaceMove':
            case 'spaceMoveHide':
            case 'spaceMoveShow': {
                // 传送两段特效（原版 SM_SPACEMOVE_HIDE/SHOW，variant=1 为瞬息移动 2 号特效）：
                // Hide 固定在旧坐标格（TMapEffect 锚定地图格），Show 原版跟随角色——
                // 到达后角色暂无位移，落在落点格等价；'spaceMove' 是旧的 variant=1 现身别名。
                const show = msg.type !== 'spaceMoveHide';
                const v1 = msg.variant === 1 || msg.type === 'spaceMove';
                const fx = show ? (v1 ? 'spaceMove' : 'spaceMoveShow')
                                : (v1 ? 'spaceMoveHide2' : 'spaceMoveHide');
                this._spawnFx({ kind: 'hit', fx, x: msg.x, y: msg.y });
                break;
            }
            case 'chat': {
                // 聊天板是白色底（底板自带），普通聊天用黑色字
                this._log(`${msg.name}: ${msg.text}`, '#000000');
                // 头顶气泡（原版 SM_HEAR 同时写聊天板 + actor.Say 头顶，ClMain.pas:4588-4594）：
                // 数据挂在实体上，随每帧 snap 传给 MapActor 绘制，4 秒后自动消失。
                const speaker = (msg.id != null && msg.id === (this.self && this.self.id))
                    ? this.self : this.entities.get(msg.id);
                if (speaker) {
                    speaker._sayText = msg.text || '';
                    speaker._sayUntil = Date.now() + 4000;
                }
                break;
            }
            case 'whisper': {
                // 原版 SM_WHISPER(103)：客户端只写聊天板、不弹头顶气泡（ClMain.pas:4576-4586）。
                // 颜色用调色板前景 252（MakeWord(252,255)，ObjBase.pas:12793）——近似为粉紫色。
                const from = msg.incoming ? msg.fromName : `你=>${msg.toName}`;
                this._log(`[密语] ${from}: ${msg.text}`, '#a020d0');
                break;
            }
            case 'autopilotState':
                // 服务端权威状态：开启/暂停/停止/击杀数/策略档都由这一条同步
                this._onAutoState(msg);
                break;
            case 'afkState':
                // 离线修炼 info/start/stop 回包（docs/OFFLINE-AFK-PROTOCOL.md）
                this._onAfkState(msg);
                break;
            case 'afkReport':
                // 登录时下发的离线修炼结算报告：弹一次性汇总弹窗
                this._onAfkReport(msg);
                break;
            case 'systemMessage':
                // 原版 AddSysMsg 是 clGreen（深绿 #008000，白底上可读）；
                // 服务端可带 fg/bg 覆盖（如经验增加 = 红底白字）
                this._log(msg.text, msg.fg || '#008000', msg.bg || null);
                this._addSysMsg(msg.text);
                break;
            case 'gmMapPlayers': {
                // 服务端按 is_gm 过滤后才回；只在打开大地图时消费这一帧快照。
                if (!this.self || !this.self.gm || !this._bigMapOpen) break;
                this._gmMapPlayersMap = msg.map || '';
                this._gmMapPlayers = Array.isArray(msg.players) ? msg.players : [];
                this._renderBigMap();
                break;
            }
            case 'gmTeleportTo':
                // 在线列表「传送」的结果回执：落点由服务端算，成功即弃旧快照/
                // 旧路径，系统提示由服务端 systemMessage 负责显示。
                if (msg.ok) {
                    this._cancelNav(true);
                    this._gmMapPlayers = [];
                    this._gmMapPlayersMap = '';
                } else if (msg.reason) {
                    this._log(`[传送] ${msg.reason}`, '#c04040');
                }
                break;
            case 'eventNotice':
                // 通用活动横幅（预告 / 结算都走这条）：服务端只给文案与停留秒数，
                // 核心不含任何活动名判断。音效由 SoundManager 的通配监听处理。
                this._onEventNotice(msg);
                break;
            case 'eventCountdown':
                // 服务端只发一条 deadline，客户端按本地时钟自走，绝不每秒轮询网络。
                this._onEventCountdown(msg);
                break;
            case 'eventStatus':
                // §10.7 活动状态快照：常驻指示器 + 详情面板；活动进行中登录/
                // 重连由此恢复显示（BGM 恢复在 SoundManager 的同名 case）。
                this._onEventStatus(msg);
                break;
            case 'eventChoice':
                // 通用活动选择（参加 / 不参与）：文案、选项、回传消息类型全由
                // 服务端下发，前端不含任何活动名判断。
                this._onEventChoice(msg);
                break;
            case 'eventChoiceResult':
                // 选择回执：只做聊天板留痕（服务端已把权威结果写进 text）。
                if (msg.text) this._log(String(msg.text), msg.ok ? '#9fd66a' : '#c04040');
                break;
            case 'dayChanging':
                // 原版 SM_DAYCHANGING（ObjBase.pas:5726）连 DarkLevel 一起下发，
                // 不只是换图标：地下地图由 _underground 覆盖成恒暗。
                this._applyBrightness(msg);
                break;
            case 'itemDrop':
                this.groundItems.set(msg.id, msg);
                break;
            case 'itemRemove':
                this.groundItems.delete(msg.id);
                break;
            case 'bagUpdate': {
                if (this.self) {
                    // 原版 AddItemBag（ClFunc.pas:165-171）：新获得的可用物品
                    // （StdMode ≤ 3）优先放进快捷栏 0..5 空格，快捷栏满才进背包
                    // 网格——否则背包网格 40 格显示全满时，买/捡的药水会落进
                    // 不可见的第 41-46 格（服务端 MAXBAGITEM=46 才拒绝购买）。
                    const prev = new Set((this.self.items || []).map(x => x.makeIndex));
                    this.self.gold = msg.gold;
                    this.self.items = msg.items || [];
                    if (msg.dress !== undefined) this.self.dress = msg.dress;
                    if (msg.weapon !== undefined) this.self.weapon = msg.weapon;
                    // 负重/腕力随穿戴变化（F10 第 2 页）
                    if (msg.weight !== undefined) this.self.weight = msg.weight;
                    if (msg.maxWeight !== undefined) this.self.maxWeight = msg.maxWeight;
                    if (msg.wearWeight !== undefined) this.self.wearWeight = msg.wearWeight;
                    if (msg.handWeight !== undefined) this.self.handWeight = msg.handWeight;
                    if (msg.maxWearWeight !== undefined) this.self.maxWearWeight = msg.maxWearWeight;
                    if (msg.maxHandWeight !== undefined) this.self.maxHandWeight = msg.maxHandWeight;
                    // 药水快捷栏 6 格（原版 ItemArr[0..5]）
                    if (msg.quickSlots) this.self.quickSlots = msg.quickSlots;
                    // 登录首包不自动填充（服务端 quickSlots 已持久化玩家排布），
                    // 之后每次更新：新增的可用物品自动入空快捷格（原版 AddItemBag）
                    if (this._bagLoaded) {
                        if (!Array.isArray(this.self.quickSlots)) this.self.quickSlots = [0, 0, 0, 0, 0, 0];
                        const empty = [];
                        for (let i = 0; i < 6; i++) {
                            const mi = this.self.quickSlots[i] || 0;
                            // 栏内引用指向已不存在的物品（喝掉的药水）→ 视为空格
                            if (!mi || !this.self.items.some(x => x.makeIndex === mi)) {
                                empty.push(i);
                                this.self.quickSlots[i] = 0;
                            }
                        }
                        for (const it of this.self.items) {
                            if (!empty.length) break;
                            if (prev.has(it.makeIndex) || (it.stdMode || 0) > 3) continue;
                            const slot = empty.shift();
                            this.self.quickSlots[slot] = it.makeIndex;
                            this.conn.send('quickSlot', { slot, makeIndex: it.makeIndex });
                        }
                    }
                    this._bagLoaded = true;
                }
                this._refreshBag();
                this._refreshStateWin();
                this._refreshQuickSlots();
                if (this.shopGoldEl) this.shopGoldEl.textContent = '金币 ' + (this.self.gold || 0);
                // 卖出后投放框物品自动消失（被卖的物品已不在背包）
                if (this.shopSellItem) {
                    const still = (msg.items || []).some(x => x.makeIndex === this.shopSellItem.makeIndex);
                    if (!still) this._clearSellSpot();
                }
                break;
            }
            case 'duraChange': {
                // 原版 SM_DURACHANGE → ClientGetDuraChange（ClMain.pas:5125/6132）：
                // 按装备栏 slot 原地更新持久，不重建物品、不刷背包
                if (this.self && Array.isArray(this.self.items) && msg.slot !== undefined) {
                    const it = this.self.items.find(x => x.slot === msg.slot);
                    if (it) {
                        it.durability = msg.durability;
                        it.durabilityMax = msg.durabilityMax;
                    }
                }
                this._refreshStateWin();
                break;
            }
            case 'npcSay':
                this._showNpcDialog(msg);
                break;
            case 'sellPrice': {
                // 原版 SM_SENDBUYPRICE：Recog>0 → 「N 金币」，否则「???? 金币」
                if (!this.shopPriceEl || !this.shopSellItem) break;
                if (msg.makeIndex !== undefined && msg.makeIndex !== this.shopSellItem.makeIndex) break;
                const n = Number(msg.price) || 0;
                const label = this._priceLabel();
                this.shopPriceEl.textContent = n > 0 ? `${label} ${n} 金币` : `${label} ???? 金币`;
                break;
            }
            case 'repairResult': {
                // 原版 SM_USERREPAIRITEM_OK / FAIL 都清掉 g_SellDlgItemSellWait
                // （ClMain.pas:5185-5200）：修完（或失败）投放框都要清空。
                this._clearSellSpot();
                break;
            }
            case 'storageOpen':
                // 原版 SM_SENDUSERSTORAGEITEM（ClMain.pas:5435 →
                // ClientGetSendUserStorage：关卖物窗口 + SpotDlgMode=dmStorage +
                // ShowShopSellDlg）：存入模式两步确认——点背包物品先放
                // DSellDlgSpot 暂存，点 OK 才发 storageStore（见 _showStorageDlg）
                this._showStorageDlg(msg);
                break;
            case 'storageList':
                // 原版 SM_SAVEITEMLIST（ClMain.pas:5217 → ClientGetSaveItemList：
                // 菜单列表窗口 + BoStorageMenu=TRUE，行点击即发取回）
                this._showStorageList(msg);
                break;
            case 'npcClose':
                this._closeNpcDialog();
                break;
            case 'changeMap': {
                // 换图快照：重建实体 + 地面物品 + 切地图
                this.snapshot = msg;   // _renderHud 读 snapshot.map.title，不更新会一直显示旧图名
                this._applyBrightness(msg);   // 新地图的 DarkLevel / underground
                // 换图即视为复活/重登，清掉死亡黑白屏（死亡期间服务端不会换图，
                // 这里主要防 GM 传送 / 异常快照把死亡状态带进新场景）。
                this._selfDead = !!(msg.player && msg.player.dead);
                this.mapActor.selfDead = this._selfDead;
                this.entities.clear();
                this.groundItems.clear();
                this._holding = false;
                this._mouseDir = -1;
                this._cancelNav(true);   // 换图/传送取消自动导航（目标格属于旧图）
                this._gmMapPlayers = [];  // 旧图玩家快照立即作废，不跨图残留
                this._gmMapPlayersMap = '';
                this._viewX = null;   // 重置卷动中心
                this.castTarget = null;
                this.chaseTargetId = null;   // 换图取消锁定
                this._clearPicked();   // 换图丢弃手中拿起的物品状态
                if (msg.player) {
                    this.self = msg.player;
                    this._selfLevel = msg.player.level != null ? msg.player.level : null;
                    this.entities.set(msg.player.id, msg.player); this._registerSound(msg.player); }
                // 换图快照里的尸体要还原成 ActDeath 定格帧（与构造路径 :309、
                // entityAdd :1933 一致）：brief 只带 corpse 布尔，渲染层靠 _corpse/
                // _action 分流。漏标就把尸体当活物画成站立，走门换图再回来时
                // 「尸体站起来」（服务端 corpse 字段其实一直是对的）。
                for (const e of msg.nearby || []) {
                    if (e.corpse) {
                        e._corpse = true;
                        e._action = 'death';
                        e._actionAt = Date.now();
                        e._dieUntil = 0;
                    }
                    this.entities.set(e.id, e); this._registerSound(e);
                    if (e.corpse) this._sprite(e).prefetchDeathFrame(e);
                }
                for (const g of msg.groundItems || []) this.groundItems.set(g.id, g);
                if (msg.map) {
                    const p = this.self || { x: 0, y: 0 };
                    this._mapLoadError = null;
                    this._mapLoadingText = '正在加载地图…';
                    // 小地图底图（mmap.wil）与地图瓦片预取无关，必须立即换：
                    // 以前放在 enter().then() 里，预取期间仍是上一张图的底图，
                    // 而 snapshot 已是新图 → 点位按新格数归一化到旧底图，整体偏移。
                    this._miniMapIndex = msg.miniMapIndex;
                    // 有 mmap 索引：底图与瓦片预取无关，立即换，避免旧底图配新格数导致点位偏移。
                    // 无索引（房间图 MiniMap.txt 未登记，如 0157 祖玛大殿 / D710 石墓入口）：
                    // 兜底 _buildMiniMapTexture() 读的是 mapActor.map.tiles，必须等 enter() 加载完
                    // 新地图再生成，否则拿到的是上一张图的 tiles → 小地图显示旧图/空白，
                    // 且 _renderBigMap 因 tex 无效提前 return，连门点文字标注都不画。
                    const needFallbackMini = !(msg.miniMapIndex > 0);
                    if (!needFallbackMini) {
                        this._loadMiniMapTexture(this._miniMapIndex, msg.map.width, msg.map.height)
                            .then(() => { if (this._bigMapOpen) this._renderBigMap(); });
                    } else {
                        this._miniMapTex = null;   // 清掉旧图残留，避免闪一帧错误底图
                    }
                    this.mapActor.enter(msg.map.name, p.x, p.y,
                        (done, total) => { this._mapLoadingText = `正在加载地图资源 ${done}/${total}…`; })
                        .then(() => {
                            if (needFallbackMini) {
                                return this._loadMiniMapTexture(this._miniMapIndex, msg.map.width, msg.map.height);
                            }
                        })
                        .then(() => { if (this._bigMapOpen) this._renderBigMap(); })
                        .catch((e) => { console.error('[play]', e); this._mapLoadError = String((e && e.message) || e); })
                        .finally(() => { this._mapLoadingText = null; });
                }
                break;
            }
            default:
                break;
        }
    }

    /**
     * 追加一条聊天（原版 DScreen.AddChatBoardString(str, fcolor, bcolor)）：
     * fg 前景色、bg 背景色（null = 透明，露出底板白色聊天区）；缓冲上限 200 行，在底部时自动跟随。
     */
    _log(text, fg, bg) {
        if (!this.chatLog) return;
        this.chatLines.push({ text, fg: fg || '#008000', bg: bg || null });
        if (this.chatLines.length > 200) {
            this.chatLines.shift();
            if (this.chatBoardTop > 0) {
                this.chatBoardTop--;   // 原版 DrawScrn.pas:182-185：删头行时同步回退
            }
        }
        // 原版 DrawScrn.pas:186-188：最后一行不在窗口内则 ChatBoardTop++（自动跟随，不打断手动上翻）
        if (this.chatLines.length - this.chatBoardTop > VIEWCHATLINE) {
            this.chatBoardTop++;
        }
        this._renderChat();
    }

    /** 渲染聊天板 9 行窗口（无滚动条，纯 ChatBoardTop 偏移）。 */
    _renderChat() {
        if (!this.chatLog) return;
        const lines = this.chatLines;
        const maxTop = Math.max(0, lines.length - 1);
        this.chatBoardTop = Math.max(0, Math.min(this.chatBoardTop, maxTop));
        this.chatLog.innerHTML = '';
        for (let i = 0; i < VIEWCHATLINE; i++) {
            const idx = this.chatBoardTop + i;
            const line = lines[idx];
            const d = document.createElement('div');
            // 每行独立前景/背景色（原版 ChatStrs 的 Objects / ChatBks）
            d.style.cssText = `height:${CHAT_LINE_HEIGHT}px;line-height:${CHAT_LINE_HEIGHT}px;`
                + 'white-space:pre;overflow:hidden;'
                + (line ? `color:${line.fg};` + (line.bg ? `background:${line.bg};` : '') : 'color:transparent;');
            d.textContent = line ? line.text : '';
            this.chatLog.appendChild(d);
        }
    }

    /** 滚动聊天板（原版 ↑↓ ±1、PgUp/PgDn ±VIEWCHATLINE；滚轮走这里）。 */
    _scrollChat(delta) {
        if (!this.chatLines) return;
        this.chatBoardTop = Math.max(0, Math.min(this.chatBoardTop + delta, Math.max(0, this.chatLines.length - 1)));
        this._renderChat();
    }

    /** 昼夜时段图标：0 早(Prguse[15]) / 1 白([12]) / 2 傍([13]) / 3 晚([14])。只画图标，不做黑暗渲染。 */
    _setDayBright(b) {
        if (!this.dayIconEl || b == null || b === this._dayBright) return;
        this._dayBright = b;
        const idx = [15, 12, 13, 14][b] != null ? [15, 12, 13, 14][b] : 15;
        this._libUrl('prguse', idx).then((url) => {
            if (!url || !this.dayIconEl) return;
            this.dayIconEl.src = url;
            this.dayIconEl.style.display = 'block';
        });
    }

    /**
     * 原版 SM_NEWMAP / SM_CHANGEMAP 的第 4 参数 cdir = DayBright()
     * （ObjBase.pas:5618/5796），客户端 PlayScn.pas:2388 写入 DarkLevel 并
     * 据此开关 g_boViewFog；SM_DAYCHANGING（ClMain.pas:4812）同理。
     * 地下/矿区（MapInfo 的 MINE/DARK 标志）视野恒暗，不受昼夜影响。
     */
    _applyBrightness(s) {
        if (!s) return;
        if (s.underground !== undefined) this._underground = !!s.underground;
        if (s.dayBright !== undefined) this._setDayBright(s.dayBright);
        const b = s.dayBright != null ? s.dayBright : this._dayBright;
        let dl = s.darkLevel;
        if (dl == null) dl = (b === 1) ? 0 : (b === 3 ? 1 : 2);
        if (this._underground) dl = Math.max(1, dl);
        if (this.mapActor) this.mapActor.darkLevel = dl | 0;
    }

    /**
     * 加载小地图底图：直接用客户端资源 mmap.wil（原版 `FrmMain.WMMap`），
     * 索引来自服务端 MiniMap.txt（`mapSnapshot.miniMapIndex`，-1 = 该地图没有小地图）。
     * 图是 1.5 像素/格（原版 DrawMiniMap 的 `XX*48 div 32`、`YY*32 div 32`）。
     *
     * 注意：MiniMap.txt 是 **1-based**，原版 ClMain.pas 收 `SM_READMINIMAP_OK`
     * 后以 `g_WMMapImages.Images[g_nMiniMapIndex-1]` 取图（Param-1）。
     * 之前直接用 1-based 值取图，0 号比奇省登记的是 101，实际取到 index 101
     * 那张 900×599 的别的地图；正确应是 index 100（1052×699 ≈ 700 格×1.5 /
     * 700 格×1），这正是「大地图 / 小地图点位跟地形对不上」的根因。
     */
    async _loadMiniMapTexture(index, mapW = 0, mapH = 0) {
        // 优先用 mmap.wil（原版 WMMap，x 1.5 / y 1 像素每格，索引来自 MiniMap.txt，需 -1）
        if (index != null && index > 0) {
            const lib = getLib('mmap');
            if (lib) {
                try {
                    const tex = await lib.getTexture(index - 1);
                    if (tex && tex.canvas) {
                        this._miniMapTex = tex.canvas;
                        this._miniMapScale = 1.5;
                        // 「像素/格」比例绑定在纹理自身上：换图时若新底图还在加载，
                        // 旧纹理仍用自己的比例，不会被新地图的格数带偏。
                        this._miniMapKx = mapW > 0 ? tex.canvas.width / mapW : 1.5;
                        this._miniMapKy = mapH > 0 ? tex.canvas.height / mapH : 1.0;
                        return;
                    }
                } catch (e) {
                    /* 落到兜底 */
                }
            }
        }
        // 兜底：MiniMap.txt 没登记该地图 / mmap 里缺这张图 → 用地图 tiles 临时生成 1 像素/格
        this._buildMiniMapTexture();
    }

    /**
     * 兜底缩略图：从 mapActor.map.tiles 生成，再放大到 **1.5 像素/格**（与 mmap.wil 一致，
     * 这样切到没有小地图的地图时，120×120 窗口覆盖的格数不变，视觉大小一致）。
     */
    _buildMiniMapTexture() {
        const map = this.mapActor && this.mapActor.map;
        if (!map || !map.tiles) {
            this._miniMapTex = null;
            return;
        }
        const w = map.width;
        const h = map.height;
        const raw = document.createElement('canvas');
        raw.width = w;
        raw.height = h;
        const rctx = raw.getContext('2d');
        const img = rctx.createImageData(w, h);
        const d = img.data;
        for (let x = 0; x < w; x++) {
            const col = map.tiles[x];
            if (!col) {
                continue;
            }
            for (let y = 0; y < h; y++) {
                const t = col[y];
                const i = (y * w + x) * 4;
                if (!t) {
                    d[i + 3] = 0;
                } else if (t.canStand) {
                    d[i] = 96; d[i + 1] = 116; d[i + 2] = 72; d[i + 3] = 255;
                } else {
                    d[i] = 44; d[i + 1] = 42; d[i + 2] = 40; d[i + 3] = 255;
                }
            }
        }
        rctx.putImageData(img, 0, 0);
        // 缩放：大地图用原版的 1.5 像素/格；小地图（室内十几~几十格）放大到填满 120×120 窗口，最多 8 倍
        const scale = Math.max(1.5, Math.min(8, 120 / Math.max(w, h)));
        const c = document.createElement('canvas');
        c.width = Math.max(1, Math.round(w * scale));
        c.height = Math.max(1, Math.round(h * scale));
        const ctx = c.getContext('2d');
        ctx.imageSmoothingEnabled = false;
        ctx.drawImage(raw, 0, 0, c.width, c.height);
        this._miniMapTex = c;
        this._miniMapScale = scale;
        this._miniMapKx = scale;
        this._miniMapKy = scale;
    }

    /** 绘制小地图：裁剪玩家周围 120×120 像素 + 自己（白）/怪物（红）/NPC（黄）/其他玩家（蓝）点。 */
    _renderMiniMap() {
        const cv = this.miniMapCanvas;
        if (!cv) return;
        if (!this._miniMapStyle || !this.self || !this._miniMapTex) {
            cv.style.display = 'none';
            // 关掉时顺手清空，避免下次显示的第一帧还留着旧地图/旧坐标的点
            const c0 = cv.getContext('2d');
            c0.setTransform(1, 0, 0, 1, 0, 0);
            c0.clearRect(0, 0, cv.width, cv.height);
            return;
        }
        cv.style.display = 'block';
        const ctx = cv.getContext('2d');
        const ds = fitCanvasToDevice(cv, 120, 120);   // 物理像素分辨率，逻辑坐标不变
        ctx.setTransform(ds, 0, 0, ds, 0, 0);
        // 非整数倍放大时最近邻会一列宽一列窄；底图是缩略画，线性插值更自然
        ctx.imageSmoothingEnabled = Math.abs(ds - Math.round(ds)) > 1e-3;
        ctx.imageSmoothingQuality = 'high';
        const tex = this._miniMapTex;
        const p = this.self;
        const VIEW = 120;
        // 取正确索引后（MiniMap.txt 1-based → mmap.wil 0-based），比奇省底图是
        // 1052×699，正好对应 700×700 格的 `mx=x*1.5, my=y`。这里用
        // 「纹理像素 / 地图格数」归一化，等价于原版公式，且对兜底自生成缩略图
        // 同样成立；窗口起点钳制在底图内，保证 w/h 不会变负导致底图整块不画。
        // 点位比例绑定在纹理上（mmap: x=1.5 / y=1 像素每格，等价原版
        // mx=x*48 div 32、my=y*32 div 32；兜底缩略图: 各向同性 scale）。
        // 不能取 snapshot.map.width/height：换图时新快照可能配上仍在加载的旧底图，
        // 用新格数归一化旧纹理会让点位整体偏移（矿区/洞穴换位后尤其明显）。
        const kx = this._miniMapKx || 1.5;
        const ky = this._miniMapKy || 1.0;
        const px = Math.round(p.x * kx);
        const py = Math.round(p.y * ky);
        // 以玩家为中心取 120×120 窗口，越界时钳到底图边缘（不能再让 w/h 变负）。
        const sx = Math.max(0, Math.min(tex.width - VIEW, px - VIEW / 2));
        const sy = Math.max(0, Math.min(tex.height - VIEW, py - VIEW / 2));
        const w = Math.min(VIEW, tex.width - sx);
        const h = Math.min(VIEW, tex.height - sy);
        const translucent = this._miniMapStyle === 1;
        ctx.clearRect(0, 0, VIEW, VIEW);
        // 不透明态垫深色底 + 描边；半透明态不垫底、只降 alpha，让游戏画面透出来，
        // 两态才有肉眼可辨的差异（原版 ViewMiniMapStyle 1/2）。
        if (!translucent) {
            ctx.fillStyle = '#0b0d0a';
            ctx.fillRect(0, 0, VIEW, VIEW);
        }
        ctx.globalAlpha = translucent ? 0.68 : 1;
        if (w > 0 && h > 0) {
            ctx.drawImage(tex, sx, sy, w, h, 0, 0, w, h);
        }
        ctx.globalAlpha = 1;
        cv.style.outline = translucent ? '1px solid rgba(190,205,160,0.45)'
            : '1px solid rgba(190,205,160,0.9)';
        const dot = (gx, gy, color) => {
            const mx = Math.round(gx * kx) - sx;
            const my = Math.round(gy * ky) - sy;
            if (mx < 1 || my < 1 || mx >= VIEW - 1 || my >= VIEW - 1) return;
            ctx.fillStyle = color;
            ctx.fillRect(mx - 1, my - 1, 3, 3);
        };
        // 自家宝宝（召唤/诱惑，masterId=自己）：原版 DrawMiniMap 按名字括号
        // 匹配主人后画调色板 252 蓝点（PlayScn.pas:867-874），本服按 masterId
        // 判归属；他人宝宝与野怪仍红（用户 2026-11-30 #9）。
        // 守卫（race 11/12/20/112）：用户 2026-12-08 拍板——守卫小地图不再
        // 画红点，与真正的攻城怪区分。用黄点（与 NPC 同色，都是友方设施）。
        // 三项与原版不一致的定制（守卫去 AC / 主动打怪 / 小地图不红）见
        // HANDOFF-MODS.md；race 由服务端 entity brief_json 下发。
        const petDot = paletteFill(252) || '#4a7bff';
        const guardDot = '#e5c07b';
        for (const e of this.entities.values()) {
            if (e.id === p.id || e.alive === false) continue;
            if (e.type === 'monster') {
                dot(e.x, e.y, GUARD_RACES.has(e.race) ? guardDot
                    : (e.masterId === p.id ? petDot : '#f87171'));
            } else if (e.type === 'npc') {
                dot(e.x, e.y, '#e5c07b');
            } else {
                dot(e.x, e.y, '#7dd3fc');
            }
        }
        dot(p.x, p.y, '#ffffff');
    }

    /** V 键：小地图 关闭 → 半透明 → 不透明 → 关闭（原版 ViewMiniMapStyle 1/2/0）。 */
    _toggleMiniMap() {
        this._miniMapStyle = (this._miniMapStyle + 1) % 3;
        if (this._miniMapStyle && !this._miniMapTex) {
            this._loadMiniMapTexture(this._miniMapIndex != null ? this._miniMapIndex : -1);
        }
        this._log(this._miniMapStyle === 0 ? '小地图：关闭'
            : (this._miniMapStyle === 1 ? '小地图：半透明' : '小地图：不透明'), '#e8d9b0');
    }

    // ---- 大地图（Tab）/ 系统菜单（Esc）------------------------------------
    // 原版 ClMain.pas：TAB 打开地图、切换大地图与小地图、再按关闭；
    // ESC 先关窗口，没有窗口时打开系统设置菜单。这里用 DOM 覆盖层实现，
    // 底图复用 mmap.wil / 兜底自生成的小地图纹理（同一份，不再额外请求资源）。

    /** Tab：关 → 小地图 → 大地图 → 关（原版 TAB 的三态循环）。 */
    _cycleMapView() {
        if (this._bigMapOpen) {
            this._closeBigMap();
            this._miniMapStyle = 0;
            this._renderMiniMap();
            this._log('地图：关闭', '#e8d9b0');
            return;
        }
        if (this._miniMapStyle) {
            this._openBigMap();
            this._log('地图：大地图（再按 Tab 关闭）', '#e8d9b0');
            return;
        }
        this._miniMapStyle = 2;
        if (!this._miniMapTex) {
            this._loadMiniMapTexture(this._miniMapIndex != null ? this._miniMapIndex : -1);
        }
        this._renderMiniMap();
        this._log('地图：小地图（再按 Tab 看大地图）', '#e8d9b0');
    }

    _openBigMap() {
        const wasOpen = this._bigMapOpen;
        this._bigMapOpen = true;
        if (!this._miniMapTex) {
            this._loadMiniMapTexture(this._miniMapIndex != null ? this._miniMapIndex : -1);
        }
        this._buildBigMapPanel();
        if (this._bigMapPanel) this._bigMapPanel.style.display = 'block';
        // GM 看人只在「打开」这一刻取一次快照；普通玩家不发请求、不轮询。
        if (!wasOpen && this.self && this.self.gm && this.conn) {
            this._gmMapPlayers = [];
            this._gmMapPlayersMap = '';
            this.conn.send('gmMapPlayers');
        }
        this._renderBigMap();
    }

    _closeBigMap() {
        this._bigMapOpen = false;
        this._gmMapPlayers = [];
        this._gmMapPlayersMap = '';
        if (this._bigMapPanel) this._bigMapPanel.style.display = 'none';
    }

    _buildBigMapPanel() {
        if (this._bigMapPanel || !this.hudEl) return;
        const p = document.createElement('div');
        p.style.cssText = 'position:absolute;left:100px;top:36px;width:600px;height:420px;'
            + 'background:rgba(8,10,14,0.94);border:2px solid #8a7448;box-sizing:border-box;'
            + 'pointer-events:auto;display:none;z-index:60;font-family:SimSun,serif;color:#e8d9b0;';
        const title = document.createElement('div');
        title.style.cssText = 'height:26px;line-height:26px;padding-left:10px;font-size:14px;'
            + 'color:#ffe9a8;background:#241d12;border-bottom:1px solid #8a7448;';
        title.textContent = '';
        // 标题拆两个 span：主体名由 _renderBigMap 每帧重写，悬停坐标读数单独
        // 右对齐——若都写 title.textContent 会互相覆盖（用户 2026-11-28 item 8）。
        const nameLabel = document.createElement('span');
        nameLabel.textContent = '地图';
        title.appendChild(nameLabel);
        const readout = document.createElement('span');
        readout.style.cssText = 'float:right;font-size:12px;color:#9fb08a;';
        title.appendChild(readout);
        p.appendChild(title);
        this._bigMapTitle = nameLabel;
        this._bigMapReadout = readout;

        const cv = document.createElement('canvas');
        cv.width = 580;
        cv.height = 350;
        // touch-action:none：平板在画布上拖动不再触发浏览器滚动/缩放（用户 2026-11-28 平板体验）
        cv.style.cssText = 'position:absolute;left:8px;top:34px;width:580px;height:350px;'
            + 'background:#0b0d0a;image-rendering:pixelated;touch-action:none;';
        p.appendChild(cv);
        this._bigMapCanvas = cv;
        // 指针 → 地图格换算（点位变换的逆变换），点击与悬停读数共用（item 8）。
        const eventToGrid = (e) => {
            const g = this._bigMapGeom;
            if (!g || !this.self) return null;
            const rect = cv.getBoundingClientRect();
            const scale = BIGMAP_W / rect.width;   // 屏幕像素 → 大地图逻辑像素（位图是物理分辨率）
            const px = (e.clientX - rect.left) * scale;
            const py = (e.clientY - rect.top) * scale;
            const gx = Math.max(0, Math.min(g.mapW - 1,
                Math.floor((px - g.bx) / ((g.kx || 1.5) * (g.k || 1)))));
            const gy = Math.max(0, Math.min(g.mapH - 1,
                Math.floor((py - g.by) / ((g.ky || 1.0) * (g.k || 1)))));
            return { gx, gy };
        };
        // 悬停/触摸拖动：标题实时显示指针所在坐标（item 8）。
        // 用 pointermove 统一鼠标与触屏——平板手指按住拖动即可"预览"落点。
        const moveReadout = (e) => {
            const r = eventToGrid(e);
            if (!r) return;
            if (this._bigMapReadout) {
                this._bigMapReadout.textContent = `指针 (${r.gx},${r.gy})`;
            }
        };
        cv.addEventListener('pointermove', (e) => {
            e.stopPropagation();
            moveReadout(e);
        });
        // 画布上的按下不透传（否则先触发面板 mousedown 关闭，平板 tap 的
        // 合成 mousedown 会在 click 之前把面板关掉）
        cv.addEventListener('mousedown', (e) => {
            e.stopPropagation();
        });
        // 点击大地图（触屏 tap 也会合成 mousedown，鼠标/平板同链路）：
        // - GM 账号点击 = 直接传送（发 @移动 命令，服务端校验 is_gm；
        //   平板无法组合 Ctrl，2026-11-28 改为免 Ctrl，Ctrl+点击同样有效）；
        // - 普通玩家点击 = 自动导航寻路走过去（走本图 A*，不跨图）。
        // 按住拖动（平板「看坐标再决定」预览手势）不触发：位移超阈值的
        // pointerup 不算点击——mousedown 记账、pointerup 判定。
        const act = (e) => {
            const g = this._bigMapGeom;
            const r = eventToGrid(e);
            if (!g || !r || !this.self) return;
            moveReadout(e);
            if (this.self && this.self.gm) {
                this._cancelNav();
                this.conn.send('say', { text: `@移动 ${g.mapName} ${r.gx} ${r.gy}` });
            } else {
                this._startAutoNav(r.gx, r.gy);
            }
        };
        cv.addEventListener('mousedown', (e) => {
            e.stopPropagation();
            if (e.button !== 0 && e.button !== 2) return;
            // 触摸 tap 后浏览器会补发兼容 mousedown——刚在 pointerup 处理过就跳过
            if (Date.now() - lastTouchAct < 700) return;
            e.preventDefault();
            act(e);
        });
        // 触屏专用：pointerdown 记起点，pointerup 位移 < 12px 才算点按（防手指
        // 拖动画布查看坐标时松手误出发）；鼠标走上面的 mousedown。
        let pdX = 0, pdY = 0, pdOn = false, lastTouchAct = 0;
        cv.addEventListener('pointerdown', (e) => {
            if (e.pointerType !== 'touch') return;
            e.stopPropagation();
            pdX = e.clientX; pdY = e.clientY; pdOn = true;
        });
        cv.addEventListener('pointerup', (e) => {
            if (e.pointerType !== 'touch' || !pdOn) return;
            e.stopPropagation();
            pdOn = false;
            if (Math.hypot(e.clientX - pdX, e.clientY - pdY) < 12) {
                lastTouchAct = Date.now();
                act(e);
            }
        });
        cv.addEventListener('pointercancel', () => { pdOn = false; });

        const tip = document.createElement('div');
        tip.style.cssText = 'position:absolute;left:10px;top:392px;font-size:11px;color:#9fb08a;';
        tip.textContent = '白=自己  红=怪物  黄=NPC  蓝=玩家  |  点击地图自动寻路（平板手指拖动看坐标，点按出发）  |  Tab/Esc 关闭'
            + (this.self && this.self.gm
                ? '   |   紫=当前图玩家(GM)   |   GM:点击地图直接传送' : '');
        p.appendChild(tip);
        p.addEventListener('mousedown', (e) => {
            e.stopPropagation();
            this._closeBigMap();
        });
        this.hudEl.appendChild(p);       // hudEl 随 onExit 的 gui.innerHTML='' 一起清理
        this._bigMapPanel = p;
    }

    /** 整张地图等比铺进面板，并标出自己/怪物/NPC/其他玩家（复用小地图底图）。 */
    _renderBigMap() {
        if (!this._bigMapOpen) return;
        this._buildBigMapPanel();
        const cv = this._bigMapCanvas;
        if (!cv) return;
        const ctx = cv.getContext('2d');
        // 按物理像素分辨率绘制（入口文字/点位/底图都清晰），下面全部用逻辑坐标。
        const ds = fitCanvasToDevice(cv, BIGMAP_W, BIGMAP_H);
        ctx.setTransform(ds, 0, 0, ds, 0, 0);
        ctx.fillStyle = '#0b0d0a';
        ctx.fillRect(0, 0, BIGMAP_W, BIGMAP_H);
        const tex = this._miniMapTex;
        if (!tex || !this.self) {
            ctx.fillStyle = '#c9b98a';
            ctx.font = '14px SimSun,serif';
            ctx.fillText('该地图暂无地图资料', 12, 24);
            return;
        }
        // 与小地图同一口径：用「纹理像素 / 地图格数」归一化，等价于原版
        // `mx=x*48 div 32, my=y*32 div 32`（正确索引下 1052×699 ↔ 700×700 格）。
        // 修正 MiniMap.txt 的 1-based off-by-one 后，点位才真正落在对应地形上。
        const sm0 = (this.snapshot && this.snapshot.map) || (this.mapActor && this.mapActor.map) || {};
        // 与小地图同一口径，比例绑定纹理，避免换图时序错配。
        const kx = this._miniMapKx || 1.5;
        const ky = this._miniMapKy || 1.0;
        const mapW = Math.max(1, tex.width / kx);
        const mapH = Math.max(1, tex.height / ky);
        const k = Math.min((BIGMAP_W - 16) / tex.width, (BIGMAP_H - 16) / tex.height);
        const w = Math.max(1, Math.floor(tex.width * k));
        const h = Math.max(1, Math.floor(tex.height * k));
        const bx = Math.floor((BIGMAP_W - w) / 2);
        const by = Math.floor((BIGMAP_H - h) / 2);
        // 记录几何信息供 Ctrl+点击传送逆变换使用
        this._bigMapGeom = {
            bx, by, w, h, mapW, mapH, k, kx, ky,
            mapName: sm0.name || (this.mapActor && this.mapActor.map && this.mapActor.map.name) || '',
        };
        // 底图在物理像素上通常是缩小（k·ds < 1）：用高质量插值，避免最近邻缩小的锯齿/丢线；
        // 室内小图会被放大，此时保持最近邻的硬边。
        ctx.imageSmoothingEnabled = k * ds < 1;
        ctx.imageSmoothingQuality = 'high';
        ctx.drawImage(tex, 0, 0, tex.width, tex.height, bx, by, w, h);
        const dot = (gx, gy, color) => {
            const dx = Math.round(bx + gx * kx * k);
            const dy = Math.round(by + gy * ky * k);
            ctx.fillStyle = color;
            ctx.fillRect(dx - 1, dy - 1, 3, 3);
        };
        // 自家宝宝蓝点（与小地图/原版 PlayScn.pas:867-874 同口径）
        const petDot = paletteFill(252) || '#4a7bff';
        for (const e of this.entities.values()) {
            if (e.alive === false || e.id === this.self.id) continue;
            if (e.type === 'monster') dot(e.x, e.y, e.masterId === this.self.id ? petDot : '#f87171');
            else if (e.type === 'npc') dot(e.x, e.y, '#e5c07b');
            else dot(e.x, e.y, '#7dd3fc');
        }
        dot(this.self.x, this.self.y, '#ffffff');
        // 队友定位（用户 2026-11-28 item 10）：partyInfo 每 500ms 带成员坐标
        // （world_extra.party_snapshot_msg）。同图 = 绿色菱形点 + 名字；
        // 异图 = 按方位在图缘画箭头指引（原版没有，平板找人刚需）。
        const party = this.tradePartyUI && this.tradePartyUI.party;
        if (party && party.members) {
            for (const m of party.members) {
                if (m.id === this.self.id) continue;
                if (m.map === this._bigMapGeom.mapName) {
                    const dx = Math.round(bx + m.x * kx * k);
                    const dy = Math.round(by + m.y * ky * k);
                    ctx.fillStyle = '#4ade80';
                    ctx.beginPath();
                    ctx.moveTo(dx, dy - 4); ctx.lineTo(dx + 4, dy);
                    ctx.lineTo(dx, dy + 4); ctx.lineTo(dx - 4, dy);
                    ctx.closePath(); ctx.fill();
                    ctx.strokeStyle = '#14532d';
                    ctx.lineWidth = 1;
                    ctx.stroke();
                    ctx.font = '10px SimSun,serif';
                    ctx.fillStyle = '#bbf7d0';
                    ctx.fillText(m.name, dx + 6, dy - 3);
                } else if (m.online) {
                    // 异图方位指引：从自己出发按 (m.x,m.y) 方向射到图缘的箭头
                    const ang = Math.atan2((m.y || 0) - this.self.y, (m.x || 0) - this.self.x);
                    const rx = w / 2 - 10, ry = h / 2 - 10;
                    const cx = bx + w / 2, cy = by + h / 2;
                    const sc = Math.min(Math.abs(rx / Math.cos(ang)) || rx,
                                        Math.abs(ry / Math.sin(ang)) || ry);
                    const ax = cx + Math.cos(ang) * sc, ay = cy + Math.sin(ang) * sc;
                    ctx.save();
                    ctx.translate(ax, ay);
                    ctx.rotate(ang);
                    ctx.fillStyle = '#a3e635';
                    ctx.beginPath();
                    ctx.moveTo(7, 0); ctx.lineTo(-4, -5); ctx.lineTo(-4, 5);
                    ctx.closePath(); ctx.fill();
                    ctx.restore();
                    ctx.font = '10px SimSun,serif';
                    ctx.fillStyle = '#a3e635';
                    const mt = (this._mapTitles && this._mapTitles[m.map]) || m.map || '?';
                    ctx.fillText('◇' + m.name + '(' + mt + ')',
                        Math.max(4, Math.min(BIGMAP_W - 120, ax - 30)),
                        Math.max(10, Math.min(BIGMAP_H - 4, ay + (ay < cy ? -8 : 14))));
                }
            }
        }
        // GM 大地图看人：打开时一次性快照里的当前图玩家，紫色环点 + 名字。
        // 快照地图与当前图不一致就不画（换图/关图已清空），普通玩家完全没有这段数据。
        if (this.self && this.self.gm && this._gmMapPlayers.length
                && this._gmMapPlayersMap === this._bigMapGeom.mapName) {
            ctx.font = '10px SimSun,serif';
            ctx.textBaseline = 'alphabetic';
            for (const pl of this._gmMapPlayers) {
                if (!pl || pl.name === this.self.name) continue;
                const dx = Math.round(bx + pl.x * kx * k);
                const dy = Math.round(by + pl.y * ky * k);
                ctx.fillStyle = '#c084fc';
                ctx.strokeStyle = '#4c1d95';
                ctx.lineWidth = 1;
                ctx.beginPath();
                ctx.arc(dx, dy, 4, 0, Math.PI * 2);
                ctx.fill();
                ctx.stroke();
                const nm = pl.name || '?';
                const tw = ctx.measureText(nm).width;
                let lx = dx + 7, ly = dy - 5;
                if (lx + tw > BIGMAP_W - 4) lx = dx - 7 - tw;
                ly = Math.max(10, Math.min(BIGMAP_H - 2, ly));
                ctx.fillStyle = 'rgba(0,0,0,0.65)';
                ctx.fillRect(lx - 2, ly - 10, tw + 4, 12);
                ctx.fillStyle = '#f3e8ff';
                ctx.fillText(nm, lx, ly);
            }
        }
        // 自动导航路线：当前位置 → 剩余 A* 路径画绿折线，终点画圆圈标记。
        // 导航中途按 Tab 打开大地图也能看到剩余路线（导航继续跑，不中断）。
        if (this._navCells && this._navCells.length && this._navGoal) {
            ctx.strokeStyle = '#4ade80';
            ctx.lineWidth = 1.5;
            ctx.beginPath();
            ctx.moveTo(Math.round(bx + this.self.x * kx * k),
                       Math.round(by + this.self.y * ky * k));
            for (const c of this._navCells) {
                ctx.lineTo(Math.round(bx + c.x * kx * k),
                           Math.round(by + c.y * ky * k));
            }
            ctx.stroke();
            ctx.lineWidth = 1;
            const gx0 = Math.round(bx + this._navGoal.x * kx * k);
            const gy0 = Math.round(by + this._navGoal.y * ky * k);
            ctx.fillStyle = 'rgba(74, 222, 128, 0.9)';
            ctx.beginPath();
            ctx.arc(gx0, gy0, 4, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = '#166534';
            ctx.stroke();
        }
        // 地图入口标注（MapInfo.txt 连接行 src x,y -> dst）：画黄色门点 +
        // 「→ 下张地图名」。原版客户端大地图没有此标注，属本项目增强。
        const gates = (sm0 && sm0.gates) || [];
        if (gates.length) {
            ctx.font = '11px SimSun,serif';
            ctx.textBaseline = 'top';
            for (const g of gates) {
                const dx = Math.round(bx + g.x * kx * k);
                const dy = Math.round(by + g.y * ky * k);
                ctx.fillStyle = '#ffd24a';
                ctx.fillRect(dx - 3, dy - 3, 7, 7);
                ctx.strokeStyle = '#8a6d1c';
                ctx.strokeRect(dx - 3.5, dy - 3.5, 8, 8);
                const label = `→ ${g.title || g.to || '?'}`;
                const tw = ctx.measureText(label).width;
                // 标签默认画在门点右侧，超出画布右缘时改画左侧
                let lx = dx + 10, ly = dy - 6;
                if (lx + tw > BIGMAP_W - 4) lx = dx - 10 - tw;
                ly = Math.max(2, Math.min(BIGMAP_H - 16, ly));
                ctx.fillStyle = 'rgba(0,0,0,0.6)';
                ctx.fillRect(lx - 2, ly - 1, tw + 4, 14);
                ctx.lineJoin = 'round';
                ctx.lineWidth = 2;
                ctx.strokeStyle = 'rgba(0,0,0,0.85)';
                ctx.strokeText(label, lx, ly);
                ctx.fillStyle = '#ffe9a8';
                ctx.fillText(label, lx, ly);
            }
        }
        // 与 HUD 左下角同一口径：优先中文地图名 title（如「比奇省」），
        // 服务端 name 是内部编号 "0"，直接拿来当标题会显示成数字。
        const sm = (this.snapshot && this.snapshot.map) || this.mapActor.map || {};
        const name = sm.title || sm.name || '未知地图';
        if (this._bigMapTitle) {
            this._bigMapTitle.textContent = `${name}　(${this.self.x}, ${this.self.y})`;
        }
    }

    // ---- 玩家动作串行化（HANDOFF §126）---------------------------------------

    /** 画面上这个实体是否还在走（自己看镜头追赶，别人看位置插值）。 */
    _isSliding(e, now) {
        if (this.self && e.id === this.self.id) {
            return this._viewX != null
                && (Math.abs(e.x - this._viewX) > 0.02 || Math.abs(e.y - this._viewY) > 0.02);
        }
        return e._moveAt != null && e._fromX != null
            && (e._fromX !== e.x || e._fromY !== e.y)
            && now - e._moveAt < (e._stepDur || MONSTER_MOVE_DUR);
    }

    /** item 5：非 self 实体的本步插值时长（远端玩家=实际步长 360/540，
     * 怪物/NPC 回落 MONSTER_MOVE_DUR=720，即 walk 动画周期）。 */
    _stepDurOf(e) {
        return e._stepDur || MONSTER_MOVE_DUR;
    }

    /**
     * 清掉实体的移动插值与挂起动作状态。死亡（death / entityAdd corpse）时
     * 必须调用：move 写下的 _fromX/_moveAt 若不清，渲染会继续对尸体应用
     * 「旧格滑向新格」偏移——怪死在中途就滑着躺下（用户反馈「死亡怪轻微位移」）。
     * 复活（alive）/出土（digUp）重置视觉状态时也走这里。
     */
    _clearMoveInterpolation(e) {
        e._moveAt = null;
        e._fromX = null;
        e._fromY = null;
        e._stepDur = null;
        e._pendingMove = null;   // digup/alive 期间缓存的待衔接 move（单槽）
        e._actionUntil = 0;      // digup/alive 动作完成时刻
    }

    /**
     * digup/alive 动作时长：death 段正向播的帧数×ftime（ActorSprite MON_SEG
     * 把 digup/alive 都映射到 death 段，这里取同一份段表，不硬编码帧数）。
     */
    _deathSegMs(e) {
        const segs = e.type === 'npc' ? A.npcAction(e.appr) : A.raceByPM(e.raceImg);
        const seg = segs && (segs.death || segs.die);
        return seg && seg.ftime > 0 ? seg.frame * seg.ftime : 0;
    }

    /**
     * 播放一个原地动作 / 转向：act = { action?, dir?, fns?: [() => void] }。
     * 原版客户端每个 actor 有消息队列，ProcMsg 只在当前动作（含走一步）播完、
     * IsIdle 时才取下一条——走路中收到的 SM_HIT / SM_SITDOWN / SM_TURN 不会
     * 把滑行中的人直接切成挥刀/蹲下/转身。旧实现到达即覆盖，托管 + 网络
     * 抖动下就是「太空滑步」。只对玩家排队：怪物 AI 的出手节奏已由服务端
     * 按走速控制，且怪物攻击若被延后会拖慢受击反馈。
     * fns 是动作真正开始时才执行的回调（命中特效、魔法飞行特效），跟着顺延。
     */
    _queueAction(e, act) {
        const now = Date.now();
        if (e.type === 'player' && !e._corpse && this._isSliding(e, now)) {
            const old = e._pendingAct;
            if (old) {
                // 一步之内又来一个：旧的回调照常执行（特效/伤害不能丢），动作取新的
                for (const fn of old.fns || []) fn();
                if (act.dir == null) act.dir = old.dir;
                if (!act.action) act.action = old.action;
            }
            e._pendingAct = { action: act.action, dir: act.dir, fns: act.fns ? act.fns.slice() : [], at: now };
            return;
        }
        this._applyAction(e, act, now);
    }

    _applyAction(e, act, now) {
        if (act.dir != null) e.dir = act.dir;
        if (act.action) { e._action = act.action; e._actionAt = now; }
        for (const fn of act.fns || []) fn();
    }

    /** 每帧：挂起的动作在画面站定（或等待超时）后补播。 */
    _flushPendingAction(e, now) {
        const pa = e._pendingAct;
        if (!pa) return;
        if (this._isSliding(e, now) && now - pa.at < PENDING_ACT_MAX_MS) return;
        e._pendingAct = null;
        if (e._corpse) { for (const fn of pa.fns) fn(); return; }
        this._applyAction(e, pa, now);
    }

    /** 挥刀起手的附加特效（神兽吐火 / 战士剑术光效），随挥刀动作开始。 */
    _attackStartFx(a, msg) {
        // 神兽吐火（变身 raceImg=55）：攻击时在神兽位置喷火焰
        // （原版 AxeMon.pas TWarriorElfMonster.RunFrameAction：攻击第 5 帧触发 TMapEffect，帧=820+10*Dir+1 起 5 帧）
        if (a.raceImg === 55) {
            this._spawnFx({ kind: 'elfFire', dir: a.dir || 0, x: a.x, y: a.y });
        }
        // 战士打击光效（攻杀/刺杀/半月/烈火，叠加在攻击者身上，与原版 BoHitEffect 一致）。
        // 延迟到命中帧（武器接触点）才点亮，避免“先爆后砍”。
        if (msg.swordHit && !msg.miss && SWORD_HIT_FX[msg.swordHit]) {
            a._swordHit = msg.swordHit; a._swordHitAt = Date.now() + HIT_FRAME_MS;
        }
    }

    /**
     * 命中帧结算：原版在挥砍第 2~3 帧（武器接触点，约 170ms）才触发目标受击 /
     * 伤害飘字 / 命中特效。noDamage（怪物 DC 不足以破防，原版 nDamage<=0）不进这里。
     */
    _attackHit(msg) {
        const cur = this.entities.get(msg.targetId);
        if (!cur) return;
        if (msg.miss) {
            // 未命中：原版在目标位置飘 MISS，目标不播受击动作（没被打中）
            this._spawnDamageNumber(cur.x, cur.y, 'MISS', 0, '#ff5050');
            return;
        }
        // 命中帧延迟期间目标可能已经死了：尸体绝不能再播受击动作，否则渲染循环
        // ATTACK_ANIM_MS 后会把 'struck' 归位成 'stand'（「怪死了又站起来」）。
        if (!cur._corpse && cur.alive !== false) {
            cur._action = 'struck'; cur._actionAt = Date.now();
        }
        // 用户 2026-12-13 #19：怪物对**玩家**造成的伤害飘字红色（取 MISS 同款
        // #ff5050，保持颜色体系一致）。判定 = 攻击者实体 type==='monster' 且
        // 被击者是自己；攻击者实体已从 entities 消失时不改色（服务端 attack
        // 消息不带攻击者类型字段，无从判定，保持原物理白/魔法蓝）。
        // 覆盖全部「怪打人」结算路径：近战 _apply_hit_to_player、远程 flyAxe
        // 落地 _send_hits、闪电/溅射/地刺 _send_hits|_resolve_boss_magic ——
        // 它们最终都广播 type:'attack' 消息走这里。玩家打怪、PK（别人打我、
        // 我打别人）、宝宝打怪全部条件不成立，颜色不变。
        const attacker = this.entities.get(msg.attackerId);
        const monsterHitSelf = !!attacker && attacker.type === 'monster'
            && !!this.self && cur.id === this.self.id;
        this._spawnDamageNumber(cur.x, cur.y, msg.damage, msg.magicId,
                                monsterHitSelf ? '#ff5050' : undefined);
        // 魔法命中特效统一只由 magicFire 一路创建：带弹道的技能（vfx.fly：
        // 火球/大火球/灵魂火符系）由弹道落地爆炸（_tickFx fly 分支）；非 fly
        // 定点技能（雷电/爆裂/冰咆哮/圣言等）由 magicFire 直达分支在目标点
        // 播放。历史上这里对非 fly 也补一次 _spawnFx，与 magicFire 同位双 spawn
        // （相差约 200ms 叠成「画面劈两次」，§233 遗留③）。这里只负责受击
        // 动作与伤害飘字。
    }

    // ---- 大地图普通点击自动导航（GM Ctrl+点击传送走另一条链路）---------------

    /** 取消自动导航（手动移动/攻击/换图/死亡/传送时调用）。 */
    _cancelNav(silent = false) {
        if (this._navPath) {
            this._navPath = null;
            this._navCells = null;
            this._navGoal = null;
            this._navStuck = 0;
            this._navPrev = null;
            this._navStepAt = 0;
            this._navStepCell = null;
            this._navStepDir = null;
            this._navWaitSince = 0;
            this._navWaitLogged = false;
            this._navBgStop();
            if (!silent) this._log('[导航] 已停止', '#9fb08a');
        }
    }

    // ---- 导航后台续跑（2026-11-23）----
    // 寻路步进原本挂在 rAF 主循环里；标签页隐藏/窗口最小化时 Chrome 会冻结
    // rAF，人物就停在原地。导航期间页面转入后台时，改由 setInterval 专用定时器
    // 继续调 _tickAutoNav（逻辑坐标仍由服务端 echo 驱动，回前台后渲染自动跟上）。
    // 另用 Web Lock 申请豁免 Chrome 的「后台 5 分钟后激进节流」——没有豁免的话
    // 定时器会退化到每分钟一次；部分 Chrome 版本对持锁页面完全不冻结定时器。
    // 两者都失败也只是退回「后台暂停」的旧行为，绝不影响前台。

    _navBgEnsure() {
        if (this._navBgTimer) return;
        const step = () => {
            if (!this._navPath || !this.self) { this._navBgStop(); return; }
            try {
                this._tickAutoNav(Date.now());
            } catch (e) { console.error('[navBg]', e); }
            if (!this._navPath) this._navBgStop();
        };
        this._navBgTimer = setInterval(step, 250);
        if (!this._navLockCtrl && navigator.locks && navigator.locks.request) {
            this._navLockCtrl = new AbortController();
            navigator.locks.request('jootm2.nav-background',
                { signal: this._navLockCtrl.signal }, () => new Promise(() => {}))
                .catch(() => { /* 被拒绝/中断：无豁免，仍按节流定时器跑 */ });
        }
    }

    _navBgStop() {
        if (this._navBgTimer) { clearInterval(this._navBgTimer); this._navBgTimer = 0; }
        if (this._navLockCtrl) { this._navLockCtrl.abort(); this._navLockCtrl = null; }
    }

    /** 目标格不可站时在 ±2 环内找最近可站格（历史「点墙就近寻路」口径）。 */
    _navLanding(map, gx, gy) {
        const canStand = (x, y) => x >= 0 && y >= 0 && x < map.width && y < map.height
            && map.tiles[x] && map.tiles[x][y] && map.tiles[x][y].canStand;
        if (canStand(gx, gy)) return { x: gx, y: gy };
        let best = null, bestD = Infinity;
        for (let dx = -2; dx <= 2; dx++) {
            for (let dy = -2; dy <= 2; dy++) {
                const x = gx + dx, y = gy + dy;
                if (!canStand(x, y)) continue;
                const d = Math.max(Math.abs(dx), Math.abs(dy));
                if (d < bestD) { bestD = d; best = { x, y }; }
            }
        }
        return best;
    }

    /**
     * 大地图普通点击：A* 寻路到目标格，逐帧发 move 走过去（不跨图）。
     * 与「按住鼠标朝鼠标方向走」互斥：导航期间屏蔽手动方向，手动操作会取消导航。
     */
    _startAutoNav(gx, gy) {
        if (!this.self || !this.mapActor || !this.mapActor.map) return;
        if (this._selfDead) return;
        const landing = this._navLanding(this.mapActor.map, gx, gy);
        if (!landing) { this._log('[导航] 目标附近没有可走的位置', '#e0a060'); return; }
        const sx = this.self.x, sy = this.self.y;
        if (sx === landing.x && sy === landing.y) {
            this._log('[导航] 已在目标位置', '#9fb08a');
            return;
        }
        let path;
        try {
            // item 14：把活体实体占格喂给 A*（NPC/怪/玩家），初始路径即绕行
            path = findPath(this.mapActor.map, sx, sy, landing.x, landing.y,
                            this._navBlockedFn());
            if (!path) {
                // 被怪墙暂时围死也要能出发（怪会移动，卡步逻辑负责等待/绕行）
                path = findPath(this.mapActor.map, sx, sy, landing.x, landing.y);
            }
        } catch (_) {
            path = null;
        }
        if (!path) { this._log('[导航] 找不到通往目标的路径', '#e0a060'); return; }
        if (!path.length) { this._log('[导航] 已在目标位置', '#9fb08a'); return; }

        this._takeOverAuto();          // 托管中 → 自动导航视为手动接管
        this._holding = false;
        this._pendingStep = false;
        this._dirAttackHolding = false;
        this.chaseTargetId = null;
        this._navPath = path;
        this._navCells = this._navDirsToCells(sx, sy, path);
        this._navGoal = landing;
        this._navLastAt = 0;           // 下一帧立即发第一步
        this._navStuck = 0;
        this._navPrev = null;
        this._navStepAt = 0;
        this._navStepCell = null;      // item 14：当前步目标格/方向
        this._navStepDir = null;
        this._navWaitSince = 0;        // item 14：贴身挡路等待起点
        this._navWaitLogged = false;
        this._closeBigMap();           // 开始走就关掉地图，露出游戏画面
        this._log(`[导航] 前往 (${landing.x}, ${landing.y})，共 ${path.length} 步`, '#9fb08a');
    }

    /** 方向序列还原成格坐标序列（大地图画路线用；起点不含，终点含）。 */
    _navDirsToCells(sx, sy, dirs) {
        const cells = [];
        let x = sx, y = sy;
        for (const d of dirs) {
            const v = NAV_DIRS[d];
            if (!v) break;
            x += v[0]; y += v[1];
            cells.push({ x, y });
        }
        return cells;
    }

    /** item 14（2026-11-28）：活体实体占格集合，键 "x,y"。对齐服务端
     * try_move 的 occupied 拒绝（world.py:1712 + GameMap.occupied 的
     * `a.alive` 判定——尸体不挡路）：怪物/宝宝/其他玩家/**NPC**（Npc 也经
     * gm.add 进 by_pos，world_extra.py:448，站立即占位）所站的格子 A* 绕行。 */
    _navBlockedSet() {
        const occ = new Set();
        for (const e of this.entities.values()) {
            if (e.dead || e._corpse || e.alive === false) continue;
            if (this.self && e.id === this.self.id) continue;
            occ.add(e.x + ',' + e.y);
        }
        return occ;
    }

    /** 占格集合 → findPath 的 blocked 回调（终点豁免在 findPath 内部）。 */
    _navBlockedFn() {
        const occ = this._navBlockedSet();
        return (x, y) => occ.has(x + ',' + y);
    }

    /** 主循环调用：按跑速节流，沿 A* 路径一步一步发 move；到达/卡住/手动操作即停。 */
    _tickAutoNav(now) {
        if (!this._navPath || !this.self || this._selfDead) return;
        if (!this._navPath.length) {
            const g = this._navGoal;
            this._navPath = null; this._navCells = null; this._navGoal = null;
            this._log(`[导航] 已到达${g ? ` (${g.x}, ${g.y})` : ''}`, '#9fb08a');
            return;
        }
        // 手动按键/点画面/追击目标接管时让位
        if (this._holding || this.chaseTargetId != null) { this._cancelNav(true); return; }
        // 卡步判定（按步不按帧）：发出一步后等服务端 echo 落地（NAV_STUCK_MS）
        // 再核对位置——60fps 下 3 帧仅 ~50ms，网络往返稍大就会被误判「前方受阻」
        // 中断导航（旧实现按帧计数，正是「寻路很容易中断」的主因）。
        // item 14（2026-11-28 重做）：旧版重算用纯地形 A*，得到的还是同一条
        // 穿怪路径，重算 3 次照样卡死。现在：
        //   ① 挡路格（刚发出的那一步的目标格）被活体实体占住 → 原地重发同步
        //      等它走开（最多 NAV_BLOCK_GRACE_MS），超时才带占格重算绕行；
        //   ② 挡路格已空（怪挪开了/只是网络慢）→ 重发同一步续走，不耗绕行额度；
        //   ③ 绕行仍无路（被怪墙彻底围死）才放弃。
        let resendStep = false;
        if (this._navStepAt && now - this._navStepAt >= NAV_STUCK_MS) {
            const moved = this.self.x !== this._navPrev?.x
                || this.self.y !== this._navPrev?.y;
            if (!moved && this._navGoal && this.mapActor && this.mapActor.map) {
                const occ = this._navBlockedSet();
                // 挡路格 = 刚发出那一步的目标格（_navStepCell，发送时记录；
                // _navCells[0] 在 shift 后已是下一步，不能用）
                const stepCell = this._navStepCell;
                const blockedHere = !!(stepCell && occ.has(stepCell.x + ',' + stepCell.y));
                if (blockedHere && !this._navWaitSince) this._navWaitSince = now;
                const waited = this._navWaitSince ? now - this._navWaitSince : 0;
                if (!blockedHere) {
                    // 路让开了（或本就非实体占位，如网络慢）：重发同一步
                    this._navWaitSince = 0;
                    this._navWaitLogged = false;
                    resendStep = true;
                } else if (waited < NAV_BLOCK_GRACE_MS) {
                    // 前方被活体挡住：原地等它走开（重发同一步维持朝向；
                    // 服务端拒绝移动无副作用）
                    if (!this._navWaitLogged) {
                        this._log('[导航] 前方被挡住，等待让路…', '#e0a060');
                        this._navWaitLogged = true;
                    }
                    resendStep = true;
                } else {
                    // 等待超时仍被堵 → 带实体占格重算，绕开所有挡路者
                    let repath = null;
                    try {
                        repath = findPath(this.mapActor.map, this.self.x, this.self.y,
                                          this._navGoal.x, this._navGoal.y,
                                          this._navBlockedFn());
                    } catch (_) { repath = null; }
                    this._navStuck++;
                    this._navWaitSince = 0;
                    this._navWaitLogged = false;
                    if (repath && repath.length && this._navStuck <= NAV_REPATH_MAX) {
                        this._navPath = repath;
                        this._navCells = this._navDirsToCells(this.self.x, this.self.y, repath);
                        this._log('[导航] 前方受阻，绕行', '#e0a060');
                    } else if (this._navStuck > NAV_REPATH_MAX) {
                        this._log('[导航] 被围死，无法绕行，已停止', '#e0a060');
                        this._cancelNav(true);
                        return;
                    }
                }
            } else if (moved) {
                this._navStuck = 0;
                this._navWaitSince = 0;
                this._navWaitLogged = false;
            }
            this._navStepAt = 0;   // 本步判定完毕（发出下一步时重新计时）
        }
        if (resendStep) {
            // 重发卡住的那一步（方向在 _navStepDir 里，路径序列未消费新步）
            if (this._navStepDir == null || now - this._navLastAt < RUN_INTERVAL) return;
            this._navPrev = { x: this.self.x, y: this.self.y };
            this._navLastAt = now;
            this._navStepAt = now;
            this.conn.send('move', { dir: this._navStepDir, run: true });
            return;
        }
        if (now - this._navLastAt < RUN_INTERVAL) return;
        const dir = this._navPath.shift();
        const cell = this._navCells ? this._navCells.shift() : null;
        const d = NAV_DIRS[dir];
        if (!d) { this._cancelNav(true); return; }
        this._navStepCell = cell;     // item 14：本步目标格（卡步时查挡路者用）
        this._navStepDir = dir;       // item 14：本步方向（重发同一步用）
        this._navPrev = { x: this.self.x, y: this.self.y };
        this._navLastAt = now;
        this._navStepAt = now;
        this._mouseDir = dir;         // 让角色朝向与移动动画一致
        this._mouseRun = true;
        this.conn.send('move', { dir, run: true });
    }

    /** 关掉最上层的一个窗口；返回 false 表示没有任何窗口可关（此时 Esc 打开系统菜单）。 */
    _closeTopWindow() {
        if (this._actorMenu) { this._closeActorMenu(); return true; }
        if (this._gmPanel && this._gmPanel.style.display === 'block') {
            this._closeGmPanel();
            return true;
        }
        if (this._bigMapOpen) { this._closeBigMap(); return true; }
        if (this._sysMenu && this._sysMenu.style.display === 'block') {
            this._closeSystemMenu();
            return true;
        }
        if (this.shopPanel) { this._closeShopPanel(); return true; }
        if (this.npcDlg) { this._closeNpcDialog(); return true; }
        if (this.stateWin && this.stateWin.style.display === 'block') {
            this.stateWin.style.display = 'none';
            return true;
        }
        if (this.bagPanel && this.bagPanel.style.display === 'block') {
            this.bagPanel.style.display = 'none';
            return true;
        }
        return false;
    }

    _toggleSystemMenu() {
        this._buildSystemMenu();
        if (!this._sysMenu) return;
        const open = this._sysMenu.style.display === 'block';
        this._sysMenu.style.display = open ? 'none' : 'block';
    }

    _closeSystemMenu() {
        if (this._sysMenu) this._sysMenu.style.display = 'none';
    }

    _buildSystemMenu() {
        if (this._sysMenu || !this.hudEl) return;
        // 触屏（平板）：行高放大到 44px 可点按；快捷键类条目对触屏无意义
        const TP = isTouchDevice();
        // 横屏矮视口（如手机 844x390）：stage 被缩到 0.65×，40px 行高经缩放
        // 仍偏大、16 项要滚很久。缩到 32px 并让菜单整体限高滚动，标题 / 关闭
        // 按钮 sticky 常驻，避免底部项滚不到、也无法一键关（用户 2026-11-29）。
        const SHORT = TP && window.innerHeight < 560;
        const BH = SHORT ? 32 : (TP ? 40 : 24);
        const p = document.createElement('div');
        // 横屏把菜单居中偏左，别压住底部 HUD / 右侧触屏按钮；竖屏保持原位。
        const menuLeft = SHORT ? 285 : 285;
        const menuTop = SHORT ? 36 : 80;
        p.style.cssText = `position:absolute;left:${menuLeft}px;top:${menuTop}px;width:230px;padding:6px;`
            + 'background:rgba(10,12,16,0.96);border:2px solid #8a7448;box-sizing:border-box;'
            + 'pointer-events:auto;display:none;z-index:70;font-family:SimSun,serif;color:#e8d9b0;'
            // 触屏行高×16 项超出舞台：限高滚动（#gui 已开 pan-y）
            + (TP ? `max-height:${SHORT ? 480 : 500}px;overflow-y:auto;`
                    + '-webkit-overflow-scrolling:touch;touch-action:pan-y;' : '');
        const title = document.createElement('div');
        title.style.cssText = `position:sticky;top:-6px;z-index:2;height:${BH}px;line-height:${BH}px;`
            + `text-align:center;font-size:${TP ? 16 : 14}px;`
            + 'color:#ffe9a8;background:#241d12;border-bottom:1px solid #8a7448;margin-bottom:6px;'
            + 'display:flex;align-items:center;justify-content:space-between;padding:0 6px;';
        const titleText = document.createElement('span');
        titleText.style.cssText = 'flex:1;text-align:center;';
        titleText.textContent = '系统菜单';
        title.appendChild(titleText);
        if (TP) {
            const closeBtn = document.createElement('span');
            closeBtn.textContent = '×';
            closeBtn.style.cssText = 'flex:none;width:26px;text-align:center;font-size:20px;'
                + 'line-height:1;cursor:pointer;color:#ffb0a0;';
            closeBtn.addEventListener('mousedown', (e) => e.stopPropagation());
            closeBtn.addEventListener('click', (e) => {
                e.stopPropagation(); this._closeSystemMenu();
            });
            title.appendChild(closeBtn);
        }
        p.appendChild(title);
        const mk = (label, fn) => {
            const b = document.createElement('div');
            b.style.cssText = `height:${BH}px;line-height:${BH}px;text-align:center;cursor:pointer;`
                + 'border:1px solid #5c4d30;margin:3px 6px;background:#241d12;'
                + `color:#ffe9a8;font-size:${TP ? 15 : 12}px;`;
            b.textContent = label;
            b.addEventListener('mouseenter', () => { b.style.background = '#3a2f1c'; });
            b.addEventListener('mouseleave', () => { b.style.background = '#241d12'; });
            b.addEventListener('mousedown', (e) => e.stopPropagation());
            b.addEventListener('click', (e) => { e.stopPropagation(); fn(); });
            p.appendChild(b);
            return b;
        };
        mk('返回游戏', () => this._closeSystemMenu());
        mk('大地图', () => { this._closeSystemMenu(); this._openBigMap(); });
        mk('小地图', () => { this._closeSystemMenu(); this._toggleMiniMap(); });
        mk('音效：开 / 关', () => this._toggleSound());
        // 免蜡（原版 g_boForceNotViewFog）：开 = 强制全亮，关 = 需要蜡烛/火把。
        const fogBtn = mk('', () => this._toggleNoFog());
        this._syncFogBtn = () => {
            fogBtn.textContent = `免蜡：${this._noFog ? '开（全亮）' : '关（需火把）'}`;
            fogBtn.style.color = this._noFog ? '#9fe08a' : '#ffe9a8';
        };
        this._syncFogBtn();
        // 光照调参：游戏内实时调黑纱浓度/光圈，玩家自己定最佳默认值。
        mk(TP ? '光照调节（画面亮度）' : '光照调节（画面亮度 · Ctrl+F7）', () => { this._closeSystemMenu(); toggleFogTunePanel(); });
        // 名字显示风格（原版 / 当前改良）：默认原版，即时生效。
        const styleBtn = mk('', () => this._toggleNameStyle());
        this._syncStyleBtn = () => {
            styleBtn.textContent = `名字风格：${this._hudMode.nameStyle === 'current' ? '当前改良' : '原版'}`;
            styleBtn.style.color = this._hudMode.nameStyle === 'current' ? '#ffe9a8' : '#9fe08a';
        };
        this._syncStyleBtn();
        // 头顶 HUD 偏好：三个开关都即时生效，不需要重登。
        const hudBtn = mk('', () => this._toggleHudEnhanced());
        this._syncHudBtn = () => {
            hudBtn.textContent = `名字/血条增强：${this._hudMode.enhanced ? '开' : '关（原版）'}`;
            hudBtn.style.color = this._hudMode.enhanced ? '#9fe08a' : '#ffe9a8';
        };
        const hpBtn = mk('', () => this._toggleHpLabelMode());
        this._syncHpBtn = () => {
            hpBtn.textContent = `头顶血条：${this._hudMode.showHpLabel ? '全显示' : '原版时机'}`;
            hpBtn.style.color = this._hudMode.showHpLabel ? '#ffe9a8' : '#9fe08a';
        };
        const nameBtn = mk('', () => this._toggleNameMode());
        this._syncNameBtn = () => {
            nameBtn.textContent = `名字显示：${this._hudMode.hoverNamesOnly ? '悬停才显示' : '全部显示'}`;
            nameBtn.style.color = this._hudMode.hoverNamesOnly ? '#9fe08a' : '#ffe9a8';
        };
        // 左侧血球/魔法球数字（2026-12-04 用户要求）：默认开，可关回原版纯图形。
        const vitalBtn = mk('', () => this._toggleVitalNumbers());
        this._syncVitalBtn = () => {
            vitalBtn.textContent = `血球数字：${this._hudMode.showVitalNumbers ? '开' : '关（原版）'}`;
            vitalBtn.style.color = this._hudMode.showVitalNumbers ? '#9fe08a' : '#ffe9a8';
        };
        this._syncHudBtn();
        this._syncHpBtn();
        this._syncNameBtn();
        this._syncVitalBtn();
        // 触屏控制 HUD（本服功能 2026-12-10）：PC 也能开，默认跟随设备探测。
        const touchBtn = mk('', () => this._toggleTouchHud());
        this._syncTouchBtn = () => {
            const on = !!(this.touch && this.touch.enabled);
            touchBtn.textContent = `触屏控制：${on ? '开' : '关'}`;
            touchBtn.style.color = on ? '#9fe08a' : '#ffe9a8';
        };
        this._syncTouchBtn();
        // 状态栏（buff/debuff 倒计时，中毒/幽灵盾等）
        const statusBtn = mk('', () => this._toggleStatusBars());
        this._syncStatusBtn = () => {
            statusBtn.textContent = `状态栏：${this._statusBarsOn ? '开' : '关'}`;
            statusBtn.style.color = this._statusBarsOn ? '#9fe08a' : '#ffe9a8';
        };
        this._syncStatusBtn();
        mk('背包 (F9)', () => { this._closeSystemMenu(); this._toggleBag(); });
        mk('状态 (F10)', () => { this._closeSystemMenu(); this.statePage = 0; this._toggleStateWin(); });
        mk('技能 (F11)', () => { this._closeSystemMenu(); this._openSkillSetup(); });
        mk('快捷键说明', () => { this._closeSystemMenu(); this._showKeyHints(); });
        // GM 辅助菜单入口：仅 GM 账号可见（服务端按 GM_ACCOUNTS 判定，前端拿 self.gm 标记）
        if (this.self && this.self.gm) {
            mk('GM 辅助菜单 (G)', () => { this._closeSystemMenu(); this._toggleGmPanel(); });
        }
        mk('返回角色选择', () => { this._closeSystemMenu(); this._backToSelect(); });
        const tip = document.createElement('div');
        tip.style.cssText = 'margin:6px 4px 2px;text-align:center;font-size:11px;color:#9fb08a;';
        tip.textContent = 'Esc / 点「返回游戏」关闭';
        p.appendChild(tip);
        this.hudEl.appendChild(p);
        this._sysMenu = p;
    }

    // ---- GM 辅助菜单 -------------------------------------------------------
    // 仅 GM 账号可用。所有操作最终走 say 通道发 @命令，服务端 _gm_command 校验 is_gm。
    // 前端只做「简化输入 + 常用参数预设」，不追加任何客户端特权。

    /** 发一条 GM 命令（命令体不含前导 @）。 */
    _gmSay(cmd) {
        if (!this.self || !this.self.gm) {
            this._log('[GM] 当前账号无 GM 权限。', '#c04040');
            return;
        }
        this.conn.send('say', { text: '@' + cmd });
    }

    _toggleGmPanel() {
        if (!this.self || !this.self.gm) {
            this._log('[GM] 当前账号无 GM 权限。', '#c04040');
            return;
        }
        this._buildGmPanel();
        if (!this._gmPanel) return;
        const open = this._gmPanel.style.display === 'block';
        if (!open && this.chatInput && this.chatInput.style.display === 'block') {
            this._closeChatInput();   // 互斥：打开 GM 面板先收起聊天框
        }
        this._gmPanel.style.display = open ? 'none' : 'block';
    }

    _closeGmPanel() {
        if (this._gmPanel) this._gmPanel.style.display = 'none';
    }

    _buildGmPanel() {
        if (this._gmPanel || !this.hudEl) return;
        const p = document.createElement('div');
        p.style.cssText = 'position:absolute;left:200px;top:40px;width:420px;max-height:540px;overflow-y:auto;'
            + 'padding:8px;background:rgba(10,12,16,0.96);border:2px solid #c9a24a;box-sizing:border-box;'
            + 'pointer-events:auto;display:none;z-index:78;font-family:SimSun,serif;color:#e8d9b0;font-size:12px;';
        const title = document.createElement('div');
        title.style.cssText = 'position:relative;height:26px;line-height:26px;text-align:center;font-size:14px;'
            + 'color:#ffe9a8;background:#241d12;border-bottom:1px solid #c9a24a;margin-bottom:8px;';
        title.textContent = 'GM 辅助菜单';
        // 右上角 × 关闭按钮：触屏无键盘也能关面板（G 键 / Esc 之外）
        const closeX = document.createElement('button');
        closeX.textContent = '×';
        closeX.title = '关闭';
        closeX.style.cssText = 'position:absolute;right:2px;top:1px;width:24px;height:24px;line-height:20px;'
            + 'text-align:center;cursor:pointer;background:#3a2f1c;color:#ffe9a8;'
            + 'border:1px solid #c9a24a;font-size:16px;padding:0;touch-action:manipulation;';
        closeX.addEventListener('mousedown', (e) => e.stopPropagation());
        closeX.addEventListener('click', (e) => { e.stopPropagation(); this._closeGmPanel(); });
        title.appendChild(closeX);
        p.appendChild(title);

        const section = (label) => {
            const d = document.createElement('div');
            d.style.cssText = 'color:#c9a24a;font-weight:bold;margin:8px 4px 4px;border-bottom:1px dashed #5c4d30;';
            d.textContent = label;
            p.appendChild(d);
        };
        // 每个分区单独建一行，避免按钮与分区标题 DOM 顺序错位。
        const newRow = () => {
            const r = document.createElement('div');
            r.style.cssText = 'display:flex;flex-wrap:wrap;gap:4px;margin:0 4px;';
            p.appendChild(r);
            return r;
        };
        const btn = (label, cmd, parent) => {
            const b = document.createElement('button');
            b.textContent = label;
            b.style.cssText = 'cursor:pointer;padding:4px 8px;background:#241d12;color:#ffe9a8;'
                + 'border:1px solid #5c4d30;font-family:SimSun,serif;font-size:12px;';
            b.addEventListener('mouseenter', () => { b.style.background = '#3a2f1c'; });
            b.addEventListener('mouseleave', () => { b.style.background = '#241d12'; });
            b.addEventListener('mousedown', (e) => e.stopPropagation());
            b.addEventListener('click', (e) => { e.stopPropagation(); if (cmd) this._gmSay(cmd); });
            (parent || row).appendChild(b);
            return b;
        };
        const fieldRow = () => {
            const r = document.createElement('div');
            r.style.cssText = 'display:flex;gap:4px;margin:4px;align-items:center;';
            p.appendChild(r);
            return r;
        };
        const input = (placeholder, extra) => {
            const i = document.createElement('input');
            i.type = 'text';
            i.placeholder = placeholder;
            // 16px 字号：iOS Safari 对 <16px 的输入框 focus 时会自动缩放整个页面
            i.style.cssText = 'flex:1;min-width:0;height:28px;background:#000;color:#e8d9b0;'
                + 'border:1px solid #5c4d30;padding:0 4px;font-family:SimSun,serif;font-size:16px;' + (extra || '');
            i.addEventListener('keydown', (e) => e.stopPropagation());
            return i;
        };

        // 快捷操作
        section('快捷');
        const quickRow = newRow();
        btn('满血蓝', '满', quickRow);
        btn('+10万金币', '金 100000', quickRow);
        btn('+100万金币', '金 1000000', quickRow);
        btn('回城(0,289,477)', '移动 0 289 477', quickRow);
        btn('洗自己的红名', '洗红', quickRow);
        // 洗他人红名：可指定角色名（在线立即清，离线改库存下次登录生效）
        const pkRow = fieldRow();
        const pkIn = input('角色名(空=自己)', 'width:140px;flex:none;');
        pkRow.appendChild(pkIn);
        const pkBtn = btn('洗红名', '', pkRow);
        pkBtn.addEventListener('click', () => {
            const n = pkIn.value.trim();
            this._gmSay('洗红' + (n ? ' ' + n : ''));
        });

        // 等级
        section('等级 @等级 n (1-100)');
        const lvRow = fieldRow();
        const lvIn = input('等级', 'width:100px;flex:none;');
        lvRow.appendChild(lvIn);
        const lvBtn = btn('设置等级', '', lvRow);
        lvBtn.addEventListener('click', () => {
            const v = parseInt(lvIn.value.replace(/[^0-9]/g, ''), 10);
            if (v >= 1 && v <= 100) this._gmSay('等级 ' + v);
        });

        // 传送
        section('传送 @移动 [地图] x y');
        const mvRow = fieldRow();
        const mapIn = input('地图名(空=当前)', 'width:120px;flex:none;');
        const xIn = input('x', 'width:48px;flex:none;');
        const yIn = input('y', 'width:48px;flex:none;');
        mvRow.append(mapIn, xIn, yIn);
        const mvBtn = btn('传送', '', mvRow);
        mvBtn.addEventListener('click', () => {
            const x = parseInt(xIn.value.replace(/[^0-9-]/g, ''), 10);
            const y = parseInt(yIn.value.replace(/[^0-9-]/g, ''), 10);
            const map = mapIn.value.trim();
            if (!Number.isFinite(x) || !Number.isFinite(y)) {
                this._log('[GM] 请填写 x / y 坐标。', '#c04040');
                return;
            }
            this._gmSay('移动 ' + (map ? map + ' ' : '') + x + ' ' + y);
        });

        // 制造物品
        section('制造 @制造 物品名 [数量]');
        const mkRow = fieldRow();
        const itemIn = input('物品名', 'width:170px;flex:none;');
        const itemQty = input('数量', 'width:56px;flex:none;');
        itemQty.value = '1';
        mkRow.append(itemIn, itemQty);
        const mkBtn = btn('制造', '', mkRow);
        mkBtn.addEventListener('click', () => {
            const name = itemIn.value.trim();
            const q = parseInt(itemQty.value.replace(/[^0-9]/g, ''), 10) || 1;
            if (name) this._gmSay('制造 ' + name + ' ' + q);
        });

        // 刷怪
        section('刷怪 @刷怪 怪名 [数量]');
        const spRow = fieldRow();
        const monIn = input('怪物名', 'width:170px;flex:none;');
        const monQty = input('数量', 'width:56px;flex:none;');
        monQty.value = '1';
        spRow.append(monIn, monQty);
        const spBtn = btn('刷怪', '', spRow);
        spBtn.addEventListener('click', () => {
            const name = monIn.value.trim();
            const q = parseInt(monQty.value.replace(/[^0-9]/g, ''), 10) || 1;
            if (name) this._gmSay('刷怪 ' + name + ' ' + q);
        });

        // 救援（service.py:1129-1184：解卡 角色名 / 解卡 all / 卡死扫描）
        section('救援 @解卡 角色名 | @解卡 all | @卡死扫描');
        const rescueRow = fieldRow();
        const rescueIn = input('角色名', 'width:140px;flex:none;');
        rescueRow.appendChild(rescueIn);
        const rescueBtn = btn('解卡', '', rescueRow);
        rescueBtn.addEventListener('click', () => {
            const n = rescueIn.value.trim();
            if (!n) { this._log('[GM] 请填写要解卡的角色名。', '#c04040'); return; }
            this._gmSay('解卡 ' + n);
        });
        const rescueAllRow = newRow();
        btn('批量解卡', '解卡 all', rescueAllRow);
        btn('卡死扫描', '卡死扫描', rescueAllRow);

        // 离线修炼代理（service.py:1079-1124）
        section('离线 @离线 grant 角色名 分钟 | @离线 watch [角色名]');
        const grantRow = fieldRow();
        const grantNameIn = input('角色名', 'width:120px;flex:none;');
        const grantMinIn = input('分钟', 'width:64px;flex:none;');
        grantMinIn.value = '60';
        grantRow.append(grantNameIn, grantMinIn);
        const grantBtn = btn('加时长', '', grantRow);
        grantBtn.addEventListener('click', () => {
            const n = grantNameIn.value.trim();
            const m = parseInt(grantMinIn.value.replace(/[^0-9]/g, ''), 10);
            if (!n || !(m > 0)) {
                this._log('[GM] 请填写角色名与正数分钟。', '#c04040');
                return;
            }
            this._gmSay('离线 grant ' + n + ' ' + m);
        });
        const watchRow = fieldRow();
        const watchIn = input('角色名(空=停止跟踪)', 'width:150px;flex:none;');
        watchRow.appendChild(watchIn);
        const watchBtn = btn('跟踪观战', '', watchRow);
        watchBtn.addEventListener('click', () => {
            const n = watchIn.value.trim();
            this._gmSay('离线 watch' + (n ? ' ' + n : ''));   // 空参数=停止观战
        });
        const afkRow = newRow();
        btn('代理列表', '离线 list', afkRow);

        // AI Bot（service.py:1185-1206）
        section('机器人 @机器人 list | reload | 名字 台词');
        const botRow = newRow();
        btn('列表', '机器人 list', botRow);
        btn('重建', '机器人 reload', botRow);
        const botSayRow = fieldRow();
        const botNameIn = input('Bot 名', 'width:110px;flex:none;');
        const botLineIn = input('台词');
        botSayRow.append(botNameIn, botLineIn);
        const botSayBtn = btn('发言', '', botSayRow);
        botSayBtn.addEventListener('click', () => {
            const n = botNameIn.value.trim();
            const t = botLineIn.value.trim();
            if (!n || !t) {
                this._log('[GM] 请填写 Bot 名与台词。', '#c04040');
                return;
            }
            this._gmSay('机器人 ' + n + ' ' + t);
        });

        // 活动（mod 指令固定列出，经 mod_logic.on_gm 转发 service.py:1210）
        section('活动 @攻城 start | stop | status | reload');
        const siegeRow = newRow();
        btn('攻城·开始', '攻城 start', siegeRow);
        btn('攻城·结束', '攻城 stop', siegeRow);
        btn('攻城·状态', '攻城 status', siegeRow);
        btn('攻城·重载', '攻城 reload', siegeRow);
        section('活动 @入侵 start | stop | status | reload');
        const invRow = newRow();
        btn('入侵·开始', '入侵 start', invRow);
        btn('入侵·结束', '入侵 stop', invRow);
        btn('入侵·状态', '入侵 status', invRow);
        btn('入侵·重载', '入侵 reload', invRow);

        // 系统
        section('系统');
        const sysRow = newRow();
        btn('托管开关', '托管', sysRow);
        btn('托管·安全', '托管 安全', sysRow);
        btn('托管·效率', '托管 效率', sysRow);
        btn('GM 帮助', '帮助', sysRow);

        const tip = document.createElement('div');
        tip.style.cssText = 'margin:8px 4px 2px;text-align:center;font-size:11px;color:#9fb08a;';
        tip.textContent = '点右上角 × / G 键关闭 · 结果见聊天栏';
        p.appendChild(tip);

        this.hudEl.appendChild(p);
        this._gmPanel = p;
    }

    _showKeyHints() {
        this._log('[快捷键] Tab 大地图 / V 小地图 / Esc 系统菜单 / F9 背包 / F10 状态 / F11 技能 / F1-F8 技能栏', '#e8d9b0');
        this._log('[鼠标] 左键走或攻击 / 右键跑 / Shift+左键强制攻击 / 1-6 喝药 / 回车聊天', '#e8d9b0');
    }

    /** 屏幕上方系统消息飘字（原版 DScreen.AddSysMsg：3 秒后消失、最多 10 条）。 */
    _addSysMsg(text) {
        if (!this.sysMsgEl) return;
        const now = Date.now();
        this.sysMsgs = this.sysMsgs.filter(m => now - m.at < 3000);
        this.sysMsgs.push({ text, at: now });
        if (this.sysMsgs.length > 10) {
            this.sysMsgs.shift();
        }
        this._renderSysMsgs();
        clearTimeout(this._sysMsgTimer);
        this._sysMsgTimer = setTimeout(() => this._renderSysMsgs(), 3100);
    }

    /**
     * 通用活动横幅 + 屏闪（eventNotice 消息）。预告与结算共用一套渲染，
     * 前端不判断是哪类活动：level="result" 只是换配色与停留时长。
     */
    _onEventNotice(msg) {
        const title = String(msg.title || '公告');
        const text = String(msg.text || '');
        this._log(`[${title}] ${text}`,
                  msg.level === 'result' ? '#ffd76a' : '#ff7b5a');
        const el = this.eventBannerEl;
        if (!el) return;
        const result = msg.level === 'result';
        const t = document.createElement('div');
        t.textContent = title;
        t.style.cssText = 'font-size:19px;color:#ffd76a;letter-spacing:4px;'
            + 'margin-bottom:4px;text-shadow:1px 1px 0 #000;';
        const b = document.createElement('div');
        b.textContent = text;
        b.style.cssText = 'font-size:14px;color:#f2e4c0;line-height:20px;'
            + 'white-space:pre-wrap;text-shadow:1px 1px 0 #000;';
        el.replaceChildren(t, b);
        el.style.cssText = 'position:absolute;left:50%;top:76px;'
            + 'transform:translateX(-50%);width:600px;text-align:center;display:block;'
            + 'pointer-events:none;z-index:30;font-family:SimSun,serif;'
            + `padding:8px 12px;background:${result ? 'rgba(10,26,10,.92)' : 'rgba(32,9,9,.93)'};`
            + `border:2px solid ${result ? '#6a9a4a' : '#b8862f'};`
            + 'box-shadow:0 0 0 2px #000,0 4px 18px rgba(0,0,0,.7);';
        clearTimeout(this._eventBannerTimer);
        const secs = Math.max(2, Math.min(60, Number(msg.seconds) || 8));
        this._eventBannerTimer = setTimeout(() => {
            if (el.isConnected) el.style.display = 'none';
        }, secs * 1000);
        if (msg.flash && this.eventFlashEl) {
            const f = this.eventFlashEl;
            f.style.transition = 'none';
            f.style.background = 'radial-gradient(circle at 50% 35%,'
                + 'rgba(255,210,120,.28),rgba(150,20,20,.55))';
            f.style.opacity = '1';
            // 先强制一帧「亮」，再挂 transition 淡出；否则浏览器合并样式看不到闪。
            requestAnimationFrame(() => requestAnimationFrame(() => {
                f.style.transition = 'opacity 1100ms ease-out';
                f.style.opacity = '0';
            }));
        }
    }

    /**
     * 通用倒计时（eventCountdown 消息）：服务端只发一次剩余秒数，客户端按
     * **本地时钟**自走。用本地时间而非服务端 deadlineMs，避免两边时钟漂移
     * 导致玩家提前/延后看到 00:00。
     */
    _onEventCountdown(msg) {
        const el = this.eventCountdownEl;
        if (!el) return;
        clearInterval(this._eventCountdownTimer);
        const secs = Math.max(0, Number(msg.seconds) || 0);
        if (msg.cancel || secs <= 0) {
            el.style.display = 'none';
            return;
        }
        const deadline = Date.now() + secs * 1000;
        const label = String(msg.title || msg.label || '事件');
        // 数字大字 + 服务端下发的常驻说明（如「结束传送至比奇城战场」）。
        // 说明只建一次，render 每 200ms 只改数字，避免反复重建 DOM。
        el.replaceChildren();
        const numEl = document.createElement('div');
        el.appendChild(numEl);
        const hint = String(msg.hint || '');
        if (hint) {
            const hintEl = document.createElement('div');
            hintEl.style.cssText = 'font-size:14px;color:#f2e4c0;margin-top:6px;'
                + 'text-shadow:1px 1px 0 #000;letter-spacing:1px;';
            hintEl.textContent = hint;
            el.appendChild(hintEl);
        }
        const render = () => {
            const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
            if (left <= 0) {
                el.style.display = 'none';
                clearInterval(this._eventCountdownTimer);
                this._eventCountdownTimer = 0;
                return;
            }
            const m = Math.floor(left / 60);
            const s = left % 60;
            numEl.textContent = `${label} ${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
            el.style.display = 'block';
        };
        render();
        this._eventCountdownTimer = setInterval(render, 200);
    }

    /**
     * §10.7 活动状态快照（eventStatus 消息）：常驻胶囊 + 点击详情。
     * 与 eventCountdown 互补——那是预告期大字倒计时，这条覆盖整个活动期
     * （预告/倒计时/战斗），并支撑活动进行中登录/重连的显示恢复。
     * 收态（active:false）只收掉对应 id 的指示器；BGM 回落不在前端这里做。
     */
    _onEventStatus(msg) {
        const el = this.eventStatusEl;
        if (!el) return;
        if (msg.active === false) {
            if (this._eventStatus && this._eventStatus.id === String(msg.id)) {
                this._eventStatus = null;
                clearInterval(this._eventStatusTimer);
                this._eventStatusTimer = 0;
                el.style.display = 'none';
                this.eventStatusPanelEl.style.display = 'none';
            }
            return;
        }
        const remaining = Math.max(0, Number(msg.remaining) || 0);
        this._eventStatus = {
            id: String(msg.id || ''),
            title: String(msg.title || '活动'),
            phase: String(msg.phase || 'running'),
            hint: String(msg.hint || ''),
            details: Array.isArray(msg.details) ? msg.details : [],
            deadline: Date.now() + remaining * 1000,
            hasRemaining: remaining > 0,
        };
        this._renderEventStatus();
        if (!this._eventStatusTimer) {
            this._eventStatusTimer = setInterval(() => this._renderEventStatus(), 500);
        }
    }

    /** 胶囊与详情面板的渲染：500ms 一拍只改文本/开关面板，不重建 DOM。 */
    _renderEventStatus() {
        const st = this._eventStatus;
        const el = this.eventStatusEl;
        if (!st || !el) return;
        const left = st.hasRemaining
            ? Math.max(0, Math.ceil((st.deadline - Date.now()) / 1000)) : 0;
        const running = st.phase === 'running';
        const time = st.hasRemaining
            ? `${String(Math.floor(left / 60)).padStart(2, '0')}:`
              + `${String(left % 60).padStart(2, '0')}`
            : (running ? '进行中' : '即将开始');
        const dot = document.createElement('span');
        dot.style.color = running ? '#ff6a4a' : '#ffd76a';
        dot.textContent = '●';
        el.replaceChildren(dot, document.createTextNode(` ${st.title} ${time} ▾`));
        el.style.display = 'block';
        if (this._eventStatusPanelOpen) this._renderEventStatusPanel();
    }

    _toggleEventStatusPanel() {
        if (!this._eventStatus) return;
        this._eventStatusPanelOpen = !this._eventStatusPanelOpen;
        if (this._eventStatusPanelOpen) this._renderEventStatusPanel();
        else if (this.eventStatusPanelEl) this.eventStatusPanelEl.style.display = 'none';
    }

    _renderEventStatusPanel() {
        const st = this._eventStatus;
        const el = this.eventStatusPanelEl;
        if (!st || !el) return;
        el.replaceChildren();
        const title = document.createElement('div');
        title.textContent = `${st.title} · ${st.phase === 'running' ? '进行中' : '即将开始'}`;
        title.style.cssText = 'font-size:15px;color:#ffd76a;margin-bottom:4px;';
        el.appendChild(title);
        const left = st.hasRemaining
            ? Math.max(0, Math.ceil((st.deadline - Date.now()) / 1000)) : 0;
        const time = st.hasRemaining
            ? `${String(Math.floor(left / 60)).padStart(2, '0')}:`
              + `${String(left % 60).padStart(2, '0')}`
            : '—';
        const trow = document.createElement('div');
        trow.textContent = `剩余时间 ${time}`;
        el.appendChild(trow);
        for (const d of st.details) {
            const row = document.createElement('div');
            row.textContent = `${String(d.label || '')} ${String(d.value ?? '')}`;
            el.appendChild(row);
        }
        if (st.hint) {
            const hint = document.createElement('div');
            hint.textContent = st.hint;
            hint.style.cssText = 'margin-top:6px;color:#c9b98a;';
            el.appendChild(hint);
        }
        el.style.display = 'block';
    }

    /**
     * 通用活动选择（eventChoice 消息）。两种形态，全由服务端 mode 决定：
     *   mode="prompt"（默认）：居中二选一/多选一弹窗，seconds 秒后自动收起
     *     （未作答 = 服务端默认策略，前端不做任何猜测）；
     *   mode="join"：右下角常驻小按钮，只有一个「加入」选项，点了就发；
     * cancel:true → 弹窗与常驻按钮一起收掉（活动结束 / 新一轮询问）。
     * 回传用消息里 replyType 指定的类型（缺省 eventChoiceReply），前端不硬编码
     * 任何活动名或指令名——与 eventNotice / eventCountdown 同一套「零活动代码」约定。
     */
    _onEventChoice(msg) {
        const popup = this.eventChoiceEl;
        const badge = this.eventJoinEl;
        clearTimeout(this._eventChoiceTimer);
        this._eventChoiceTimer = 0;
        if (msg.cancel) {
            this._eventChoice = null;
            if (popup) { popup.style.display = 'none'; popup.replaceChildren(); }
            if (badge) badge.style.display = 'none';
            return;
        }
        const opts = Array.isArray(msg.options) ? msg.options : [];
        const state = {
            id: String(msg.id || ''),
            choiceId: String(msg.choiceId || ''),
            replyType: String(msg.replyType || 'eventChoiceReply'),
            options: opts,
        };
        const send = (oid, label) => {
            this.conn.send(state.replyType, {
                id: state.id, choiceId: state.choiceId, option: String(oid),
            });
            this._log(`[${String(msg.title || '活动')}] 已选择：${label}`, '#ffd76a');
        };
        const mkBtn = (o) => {
            const label = String(o.label || o.id || '确定');
            const b = document.createElement('button');
            b.textContent = label;
            b.style.cssText = 'margin:8px 6px 0;padding:4px 14px;cursor:pointer;'
                + 'font-family:SimSun,serif;font-size:14px;color:#f2e4c0;'
                + 'background:#3a2416;border:1px solid #b8862f;border-radius:3px;'
                + 'text-shadow:1px 1px 0 #000;';
            b.addEventListener('click', () => {
                if (popup) popup.style.display = 'none';
                if (badge) badge.style.display = 'none';
                send(o.id, label);
            });
            return b;
        };
        if (String(msg.mode || 'prompt') === 'join') {
            // 常驻小按钮：活动期间「本场不参与者」的中途加入入口
            if (!badge) return;
            this._eventChoice = state;
            const label = opts.length ? String(opts[0].label || '参加') : '参加';
            badge.textContent = `${String(msg.title || '活动')} · ${label}`;
            badge.title = String(msg.text || '');
            badge.onclick = () => {
                badge.style.display = 'none';
                send(opts.length ? opts[0].id : 'join', label);
            };
            badge.style.display = 'block';
            return;
        }
        if (!popup) return;
        this._eventChoice = state;
        popup.replaceChildren();
        const title = document.createElement('div');
        title.textContent = String(msg.title || '活动');
        title.style.cssText = 'font-size:17px;color:#ffd76a;letter-spacing:2px;'
            + 'margin-bottom:6px;text-shadow:1px 1px 0 #000;';
        const text = document.createElement('div');
        text.textContent = String(msg.text || '');
        text.style.cssText = 'font-size:13px;color:#f2e4c0;line-height:19px;'
            + 'white-space:pre-wrap;text-shadow:1px 1px 0 #000;';
        const row = document.createElement('div');
        row.style.cssText = 'display:flex;justify-content:center;flex-wrap:wrap;';
        for (const o of opts) row.appendChild(mkBtn(o));
        popup.replaceChildren(title, text, row);
        popup.style.display = 'block';
        const secs = Math.max(0, Number(msg.seconds) || 0);
        if (secs > 0) {
            this._eventChoiceTimer = setTimeout(() => {
                if (popup.isConnected) popup.style.display = 'none';
            }, secs * 1000);
        }
    }

    _renderSysMsgs() {
        if (!this.sysMsgEl) return;
        const now = Date.now();
        this.sysMsgs = this.sysMsgs.filter(m => now - m.at < 3000);
        this.sysMsgEl.innerHTML = '';
        for (const m of this.sysMsgs) {
            const d = document.createElement('div');
            d.style.cssText = 'height:16px;line-height:16px;color:#00ff00;text-shadow:1px 1px 0 #000;white-space:pre;';
            d.textContent = m.text;
            this.sysMsgEl.appendChild(d);
        }
    }

    // ---- 背包面板（F9，原版 DItemBag）----
    // ---- 状态窗口（F10，原版 DStateWin）----

    // 窗口可拖动 + 点击前置（原版 TDWindow：MouseDown ChangeChildOrder 置顶，MouseMove 拖动）
    _makeWindowDraggable(win) {
        // 点击任意位置 → 前置（捕获阶段，子元素点击也触发）
        win.addEventListener('mousedown', () => this._bringToFront(win), true);
        // 整个窗口按住拖动；超过 4px 阈值才算拖动（否则视为点击，不影响格子/按钮）
        let drag = null;
        win.addEventListener('mousedown', (e) => {
            // 拖拽差值也必须换算成逻辑像素，否则放大后窗口移动比鼠标快 k 倍
            const p = toLocal(e.clientX, e.clientY);
            drag = { sx: p.x, sy: p.y, l: win.offsetLeft, t: win.offsetTop, moved: false };
        });
        const mm = (e) => {
            if (!drag || !win.isConnected) return;   // 窗口已移除则忽略
            const p = toLocal(e.clientX, e.clientY);
            const dx = p.x - drag.sx;
            const dy = p.y - drag.sy;
            if (!drag.moved && Math.abs(dx) < 4 && Math.abs(dy) < 4) return;
            drag.moved = true;
            win.style.left = Math.max(0, Math.min(SCREEN_WIDTH - win.offsetWidth, drag.l + dx)) + 'px';
            win.style.top = Math.max(0, Math.min(SCREEN_HEIGHT - win.offsetHeight, drag.t + dy)) + 'px';
        };
        const mu = () => {
            const wasMoved = drag && drag.moved;
            drag = null;
            if (wasMoved) win._suppressClick = Date.now();   // 拖动后抑制 click
        };
        document.addEventListener('mousemove', mm);
        document.addEventListener('mouseup', mu);
        // 拖动后抑制 click（避免拖动触发格子选中/按钮点击）
        win.addEventListener('click', (e) => {
            if (win._suppressClick && Date.now() - win._suppressClick < 300) {
                e.stopPropagation();
                e.preventDefault();
            }
        }, true);
        this._dragCleaners.push(() => {
            document.removeEventListener('mousemove', mm);
            document.removeEventListener('mouseup', mu);
        });
    }

    _bringToFront(win) {
        win.style.zIndex = ++this._zTop;
    }

    _toggleStateWin() {
        if (!this.stateWin) this._buildStateWin();
        const open = this.stateWin.style.display === 'block';
        this.stateWin.style.display = open ? 'none' : 'block';
        if (!open) this._refreshStateWin();
    }

    // 技能按钮：打开/关闭技能设置页（原版 VK_F11 → StatePage:=3 → OpenMyStatus 是 toggle 窗口）
    _openSkillSetup() {
        if (!this.stateWin) this._buildStateWin();
        const open = this.stateWin.style.display === 'block';
        this.statePage = 3;
        if (open) {
            this.stateWin.style.display = 'none';
        } else {
            this.magicPage = 0;   // 打开技能页时回到第一页（原版 OpenMyStatus → PageChanged StatePage=3 → MagicPage:=0）
            this.stateWin.style.display = 'block';
            this._refreshStateWin();
            this._bringToFront(this.stateWin);
        }
    }

    _buildStateWin() {
        if (this.stateWin) return;
        const gui = this.manager.winManager.container;
        const win = document.createElement('div');
        // 用 left 定位（原版右对齐 ≈ 800-232=568），便于拖动
        // 窗口背景用 Prguse3[207]（232×362）：比 Prguse[370]（232×325）高 37px，
        // 内页区域 168×234（对应 Prguse3 的 29/30/32/33），底部信息框也更完整。
        win.style.cssText = 'position:absolute;left:568px;top:0;width:232px;height:362px;'
            + 'pointer-events:auto;font-family:SimSun,serif;color:#e8d9b0;';
        win.style.display = 'none';
        this._libUrl('prguse3', 207).then((url) => {
            if (url && this.stateWin === win) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.className = 'win-drag';
                bg.style.cssText = 'position:absolute;left:0;top:0;';
                win.insertBefore(bg, win.firstChild);
            }
        });
        // 装备页（人物底图 + 13 装备槽）
        this.stateEquipWrap = document.createElement('div');
        this.stateEquipWrap.style.cssText = 'position:absolute;left:0;top:0;width:232px;height:362px;';
        win.appendChild(this.stateEquipWrap);
        this.stateBodyEl = document.createElement('div');
        this.stateBodyEl.style.cssText = 'position:absolute;left:38px;top:52px;';
        this.stateEquipWrap.appendChild(this.stateBodyEl);
        this.stateEquipEl = document.createElement('div');
        this.stateEquipEl.style.cssText = 'position:absolute;left:0;top:0;';
        this.stateEquipWrap.appendChild(this.stateEquipEl);
        // 装备页底部描述区：Prguse3[207] 底部信息框（约 y=304-354，内页底图到 y=286）
        this.stateDescEl = document.createElement('div');
        this.stateDescEl.style.cssText = 'position:absolute;left:34px;top:307px;width:180px;height:44px;'
            + 'font-size:11px;line-height:12px;color:#e8d9b0;overflow:hidden;pointer-events:none;';
        this.stateEquipWrap.appendChild(this.stateDescEl);
        // 属性页（数值对齐背景标签；Prguse3[207] 自带 AC/MAC/DC/MC/SC/HP/MP 标签）
        this.stateAttrWrap = document.createElement('div');
        this.stateAttrWrap.style.cssText = 'position:absolute;left:0;top:0;width:232px;height:362px;display:none;';
        win.appendChild(this.stateAttrWrap);
        this.stateAttrEl = document.createElement('div');
        this.stateAttrEl.style.cssText = 'position:absolute;left:112px;top:99px;width:96px;'
            + 'font-size:12px;line-height:20px;text-shadow:1px 1px 0 #000;';
        this.stateAttrWrap.appendChild(this.stateAttrEl);
        // 属性数值页（原版 StatePage=2：经验/重量/负重/腕力/精确度/敏捷度等，背景 Prguse3[32] 空白纹理页）
        this.stateAttr2Wrap = document.createElement('div');
        this.stateAttr2Wrap.style.cssText = 'position:absolute;left:0;top:0;width:232px;height:362px;display:none;';
        win.appendChild(this.stateAttr2Wrap);
        this._libUrl('prguse3', 32).then((url) => {
            if (url && this.stateWin === win) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:38px;top:52px;';
                this.stateAttr2Wrap.insertBefore(bg, this.stateAttr2Wrap.firstChild);
            }
        });
        this.stateAttr2El = document.createElement('div');
        this.stateAttr2El.style.cssText = 'position:absolute;left:58px;top:62px;width:150px;'
            + 'font-size:12px;line-height:14px;text-shadow:1px 1px 0 #000;';
        this.stateAttr2Wrap.appendChild(this.stateAttr2El);
        // 技能页（F12，原版 StatePage=3 魔法页：Prguse3[33] 背景（自带 5 个技能框）+ 5 个技能行 + 内部分页）
        this.stateSkillWrap = document.createElement('div');
        this.stateSkillWrap.style.cssText = 'position:absolute;left:0;top:0;width:232px;height:362px;display:none;';
        win.appendChild(this.stateSkillWrap);
        this._libUrl('prguse3', 33).then((url) => {
            if (url && this.stateWin === win) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:38px;top:52px;';
                // 插入到技能列表之前：背景异步加载完时列表已存在，保证列表文字不被背景遮挡
                this.stateSkillWrap.insertBefore(bg, this.stateSkillListEl);
            }
        });
        // 技能列表：5 行（图标 31x33 @原版 DStMag1-5 位置 46,59/96/134/171/208 + 名字/等级/快捷键）
        this.stateSkillListEl = document.createElement('div');
        this.stateSkillListEl.style.cssText = 'position:absolute;left:46px;top:59px;width:170px;height:185px;'
            + 'font-size:12px;color:#e8d9b0;text-shadow:1px 1px 0 #000;';
        this.stateSkillWrap.appendChild(this.stateSkillListEl);
        // 内部分页按钮（原版 DStPageUp=398 上 213,113 / DStPageDown=396 下 213,143），仅技能页显示
        const mkMagPage = (idx, top, delta) => {
            const b = document.createElement('div');
            b.style.cssText = `position:absolute;left:213px;top:${top}px;width:12px;height:21px;cursor:pointer;`;
            b.addEventListener('click', () => {
                this.magicPage += delta;
                this._refreshSkillPage();
            });
            this._libUrl('prguse', idx).then((url) => {
                if (url) { const im = document.createElement('img'); im.src = url; im.draggable = false; b.appendChild(im); }
            });
            this.stateSkillWrap.appendChild(b);
        };
        mkMagPage(398, 113, -1);   // 上翻
        mkMagPage(396, 143, 1);    // 下翻
        // 角色名（原版：Left+122 水平居中，Top+23，纯名字）
        this.stateNameEl = document.createElement('div');
        this.stateNameEl.style.cssText = 'position:absolute;left:0;top:23px;width:232px;text-align:center;'
            + 'font-size:12px;color:#f0e6c8;text-shadow:1px 1px 0 #000;';
        win.appendChild(this.stateNameEl);
        // 关闭按钮（原版 DCloseState=371，位置 8,39）：正常态红X画在背景图里，
        // img 为按下态，按下才显示、抬起恢复（原版 Downed 语义）
        const close = document.createElement('div');
        close.style.cssText = 'position:absolute;left:8px;top:39px;width:16px;height:23px;cursor:pointer;';
        close.addEventListener('click', () => { win.style.display = 'none'; });
        win.appendChild(close);
        this._libUrl('prguse', 371).then((url) => {
            if (url && this.stateWin === win) {
                const im = document.createElement('img');
                im.src = url; im.draggable = false;
                im.style.cssText = 'visibility:hidden;display:block;';
                close.appendChild(im);
                close.addEventListener('mousedown', () => { im.style.visibility = 'visible'; });
                const restore = () => { im.style.visibility = 'hidden'; };
                close.addEventListener('mouseup', restore);
                close.addEventListener('mouseleave', restore);
            }
        });
        // 翻页箭头（原版 DPrevState=373 上 / DNextState=372 下，位置 7,128 / 7,187）
        const mkArrow = (idx, top, page) => {
            const b = document.createElement('div');
            b.style.cssText = `position:absolute;left:7px;top:${top}px;width:24px;height:23px;cursor:pointer;`;
            b.addEventListener('click', () => {
                this.statePage = (this.statePage + page + 4) % 4;   // 0装备 1状态值 2属性数值 3技能 循环
                this._refreshStateWin();
            });
            this._libUrl('prguse', idx).then((url) => {
                if (url) { const im = document.createElement('img'); im.src = url; im.draggable = false; b.appendChild(im); }
            });
            win.appendChild(b);
        };
        mkArrow(373, 128, -1);   // 上箭头 → 上一页
        mkArrow(372, 187, 1);    // 下箭头 → 下一页
        this.stateWin = win;
        this.statePage = 0;
        this._makeWindowDraggable(win);
        gui.appendChild(win);
    }

    _refreshStateWin() {
        if (!this.stateWin || !this.self) return;
        const p = this.self;
        // 角色名（原版只显示名字）
        this.stateNameEl.textContent = p.name;
        // 分页显示
        this.stateEquipWrap.style.display = this.statePage === 0 ? 'block' : 'none';
        this.stateAttrWrap.style.display = this.statePage === 1 ? 'block' : 'none';
        this.stateAttr2Wrap.style.display = this.statePage === 2 ? 'block' : 'none';
        this.stateSkillWrap.style.display = this.statePage === 3 ? 'block' : 'none';
        if (this.statePage === 0) {
            this._refreshEquipPage();
        } else if (this.statePage === 1) {
            this._refreshAttrPage();
        } else if (this.statePage === 2) {
            this._refreshAttr2Page();
        } else {
            this._refreshSkillPage();
        }
    }

    // 技能页（F12）：已学技能列表（每页 5 个：图标 + 名字 + 等级 + 快捷键）
    _refreshSkillPage() {
        if (!this.stateSkillListEl) return;
        this.stateSkillListEl.innerHTML = '';
        const skills = this.self && this.self.skills ? this.self.skills : {};
        const entries = Object.entries(skills);
        if (!entries.length) {
            const empty = document.createElement('div');
            empty.textContent = '尚未学习任何技能';
            empty.style.color = '#888';
            empty.style.lineHeight = '37px';
            this.stateSkillListEl.appendChild(empty);
            return;
        }
        // 内部分页：每页 5 个，页码钳制
        const pageCount = Math.max(1, Math.ceil(entries.length / 5));
        if (this.magicPage >= pageCount) this.magicPage = pageCount - 1;
        if (this.magicPage < 0) this.magicPage = 0;
        const page = entries.slice(this.magicPage * 5, this.magicPage * 5 + 5);
        for (const [magicId, sk] of page) {
            const mid = Number(magicId);
            const passive = PASSIVE_MAGICS.has(mid);   // 被动技能白名单（基本剑术/精神力战法/攻杀）
            const row = document.createElement('div');
            row.style.cssText = 'position:relative;height:37px;overflow:hidden;'
                + (passive ? 'color:#888;' : '');
            // 技能图标（原版 MagIcon[Effect*2]，Effect=0 的被动技能也用 magicon[0]）
            // 单击图标弹快捷键设置对话框（原版 DStMag1Click，仅图标可点，整行不可点）
            // 原版 DStMag1Click（FState.pas:3671-3701）不区分被动/主动，被动技能
            // 一样能绑键（按下去只发 CM_SPELL，服务端对战士技能直接返回，无效果）。
            if (sk.effect != null && sk.effect >= 0) {
                this._libUrl('magicon', sk.effect * 2).then((url) => {
                    if (url) {
                        const im = document.createElement('img');
                        im.src = url; im.draggable = false;
                        im.style.cssText = 'position:absolute;left:0;top:0;width:31px;height:33px;'
                            + 'cursor:pointer;';
                        im.title = '点击设置快捷键';
                        im.addEventListener('click', () => this._setupSkillKey(mid, sk));
                        row.appendChild(im);
                    }
                });
            }
            // 名字（原版 TextOut bbx+48）
            const nameEl = document.createElement('div');
            nameEl.textContent = sk.name;
            nameEl.style.cssText = 'position:absolute;left:40px;top:1px;white-space:nowrap;';
            row.appendChild(nameEl);
            // 等级（原版 TextOut bbx+48+16, bby+8+15）
            const lvEl = document.createElement('div');
            lvEl.textContent = String(sk.level);
            lvEl.style.cssText = 'position:absolute;left:56px;top:17px;font-size:11px;';
            row.appendChild(lvEl);
            // 修炼进度 CurTrain/MaxTrain（原版 FState.pas:3114-3118：满 3 级显示 '-'）
            if (sk.maxTrain > 0) {
                const trEl = document.createElement('div');
                trEl.textContent = (sk.level >= 3 || !sk.maxTrain)
                    ? '-' : `${sk.train || 0}/${sk.maxTrain}`;
                trEl.style.cssText = 'position:absolute;left:88px;top:17px;font-size:11px;color:#c8c0b0;';
                row.appendChild(trEl);
            }
            // 快捷键图标（原版 keyimg Prguse[650..657]，此资源缺失改用 DKeySelDlg 的 F 键图 232/234/...）
            // 被动技能同样显示已绑键位（原版一套绘制代码不区分）；未绑键时原版
            // 什么都不画（FState.pas:3084-3089 `if keyimg > 0 then Draw`），
            // 这里不再自造「未设置」文字——它还会和右边的修炼进度挤在一起。
            if (sk.key) {
                this._libUrl('prguse', 232 + (sk.key - 1) * 2).then((url) => {
                    if (url) {
                        const im = document.createElement('img');
                        im.src = url; im.draggable = false;
                        im.style.cssText = 'position:absolute;left:137px;top:8px;';
                        row.appendChild(im);
                    }
                });
            }
            this.stateSkillListEl.appendChild(row);
        }
    }

    // 点击技能：弹出快捷键设置对话框（原版 DKeySelDlg：背景 620，此资源用 Prguse[229] 替代）
    // 布局/逻辑对齐原版 FState.pas（1487-1551 布局、4685-4810 SetMagicKeyDlg/DKsF1Click/DKsOkClick）：
    //   - 点 F1-F8/None 只「选择」（高亮，不关闭）；点「确定」才应用并关闭
    //   - None = 清除（key=0）；确定 = 应用；取消 = 关闭不应用
    _setupSkillKey(magicId, sk) {
        const gui = this.manager.winManager.container;
        if (this.keySetupEl) { this.keySetupEl.remove(); this.keySetupEl = null; }
        const W = 376, H = 179;
        const box = document.createElement('div');
        box.style.cssText = `position:absolute;left:${Math.floor((SCREEN_WIDTH - W) / 2)}px;`
            + `top:${Math.floor((SCREEN_HEIGHT - H) / 2)}px;width:${W}px;height:${H}px;`
            + 'z-index:9999;font-family:SimSun,serif;color:#c0c0c0;font-size:12px;pointer-events:auto;';
        this.keySetupEl = box;

        // 当前选择（原版 MagKeyCurKey）：打开时 = 当前快捷键，点 F 键/None 改选择，点确定才发消息
        let selKey = sk.key || 0;

        // 背景 Prguse[229]
        this._libUrl('prguse', 229).then((url) => {
            if (url && this.keySetupEl === box) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:0;top:0;';
                box.insertBefore(bg, box.firstChild);
            }
        });

        // 技能图标 MagIcon[Effect*2]（背景图标槽 @47,24 36x37，图标 32x32 居中放 @49,26）
        this._libUrl('magicon', sk.effect * 2).then((url) => {
            if (url && this.keySetupEl === box) {
                const im = document.createElement('img');
                im.src = url; im.draggable = false;
                im.style.cssText = 'position:absolute;left:49px;top:26px;width:32px;height:32px;';
                box.appendChild(im);
            }
        });

        // 提示文字（原版 DKeySelDlgDirectPaint TextOut @95,38 → 图标右侧 @91,31）
        const name = document.createElement('div');
        name.textContent = sk.name + '快捷键盘被设置为.';
        name.style.cssText = 'position:absolute;left:91px;top:31px;white-space:nowrap;color:#c0c0c0;';
        box.appendChild(name);

        // F1-F8 键（原版 DKsF1..F8 @25/57/89/121/160/192/224/256,78 → 229 槽位 @34/66/98/130/171/203/235/267,83）
        // 正常态透明、当前键高亮 idx+1、按下显示 idx（原版 DKsF1DirectPaint 语义）
        const F_LEFT = [34, 66, 98, 130, 171, 203, 235, 267];
        const F_TOP = 83;
        const fIms = [];
        const refreshKeys = () => {
            for (let k = 1; k <= 8; k++) {
                const im = fIms[k - 1];
                if (selKey === k) {
                    this._libUrl('prguse', 232 + (k - 1) * 2 + 1).then((url) => {
                        if (url && this.keySetupEl === box) { im.src = url; im.style.visibility = 'visible'; }
                    });
                } else {
                    im.style.visibility = 'hidden';
                }
            }
        };
        for (let k = 1; k <= 8; k++) {
            const idx = 232 + (k - 1) * 2;
            const btn = document.createElement('div');
            btn.style.cssText = `position:absolute;left:${F_LEFT[k - 1]}px;top:${F_TOP}px;width:29px;height:30px;cursor:pointer;`;
            const im = document.createElement('img');
            im.draggable = false;
            im.style.cssText = 'position:absolute;left:0;top:0;visibility:hidden;';
            btn.appendChild(im);
            fIms.push(im);
            btn.addEventListener('mousedown', () => {
                this._libUrl('prguse', idx).then((url) => {
                    if (url && this.keySetupEl === box) { im.src = url; im.style.visibility = 'visible'; }
                });
            });
            btn.addEventListener('mouseup', refreshKeys);
            btn.addEventListener('mouseleave', refreshKeys);
            btn.addEventListener('click', () => { selKey = k; refreshKeys(); });
            box.appendChild(btn);
        }
        refreshKeys();

        // None 按钮（原版 DKsNone @296,78 → 229 @299,83）：点击清除（key=0）
        const noneBtn = document.createElement('div');
        noneBtn.style.cssText = 'position:absolute;left:299px;top:83px;width:39px;height:30px;cursor:pointer;';
        noneBtn.title = '清除快捷键';
        noneBtn.addEventListener('click', () => { selKey = 0; refreshKeys(); });
        box.appendChild(noneBtn);

        // 确定按钮（原版 DKsOk @296,120 → 229 确定槽 @222,131）：应用选择并关闭
        const ok = document.createElement('div');
        ok.style.cssText = 'position:absolute;left:222px;top:131px;width:73px;height:30px;cursor:pointer;';
        ok.addEventListener('click', () => {
            this.conn.send('magicKeyChange', { magicId, key: selKey });
            this.keySetupEl.remove();
            this.keySetupEl = null;
        });
        box.appendChild(ok);

        // 取消按钮：关闭不应用（放在确定左侧）
        const cancel = document.createElement('div');
        cancel.textContent = '取消';
        cancel.style.cssText = 'position:absolute;left:150px;top:138px;cursor:pointer;color:#e8d9b0;';
        cancel.addEventListener('click', () => { this.keySetupEl.remove(); this.keySetupEl = null; });
        box.appendChild(cancel);

        gui.appendChild(box);
    }

    // 装备页（对齐原版 FState.pas DStateWinDirectPaint 的 StatePage=0）：
    //   1) 裸身底图 Prguse[376/377] 画在 (38,52)；
    //   2) 发型/衣服/武器/头盔画在 (31,96) + 纹理自带偏移，叠在人物身上——衣服才能真正盖住裸身；
    //   3) 13 个 DSW 槽位在原版只是空按钮（点击热区），不画图标，装备外观由人物形象体现。
    async _refreshEquipPage() {
        const p = this.self;
        this.stateBodyEl.innerHTML = '';
        // 装备页底图用 Prguse3[29]（男）/ [30]（女）：168×234，比 Prguse[376/377]（168×199）高，
        // 自带底部一排 4 个格子（护身符/腰带/靴子/宝石），装备页才完整。
        const bodyIdx = p.sex === 1 ? 30 : 29;
        this._libUrl('prguse3', bodyIdx).then((url) => {
            if (url && this.stateWin && this.stateBodyEl) {
                const im = document.createElement('img');
                im.src = url; im.draggable = false;
                this.stateBodyEl.appendChild(im);
            }
        });

        // 人物身上的装备叠加层（在裸身底图之上、点击热区之下）
        if (this.stateFigureEl) {
            this.stateFigureEl.remove();
            this.stateFigureEl = null;
        }
        const figure = document.createElement('div');
        figure.style.cssText = 'position:absolute;left:0;top:0;width:232px;height:325px;pointer-events:none;';
        this.stateEquipWrap.insertBefore(figure, this.stateEquipEl);
        this.stateFigureEl = figure;

        const items = p.items || [];
        const equipped = {};
        for (const it of items) {
            if (it.slot != null) equipped[it.slot] = it;
        }
        // 原版 bbx := Left+38-7 = 31，bby := Top+52+44 = 96，绘制时再叠加纹理自带 ax/ay
        const draw = async (libKey, idx) => {
            if (idx == null || idx < 0) return;
            const lib = getLib(libKey);
            if (!lib) return;
            let tex = null;
            try {
                tex = await lib.getTexture(idx);
            } catch (e) {
                tex = null;
            }
            if (!tex || !figure.isConnected) return;
            // WIL 解出来的是 OffscreenCanvas（没有 toDataURL），拷到普通 canvas 再挂 DOM
            const cv = document.createElement('canvas');
            cv.width = tex.canvas.width;
            cv.height = tex.canvas.height;
            cv.getContext('2d').drawImage(tex.canvas, 0, 0);
            cv.style.cssText = `position:absolute;left:${31 + (tex.px || 0)}px;top:${96 + (tex.py || 0)}px;`;
            figure.appendChild(cv);
        };
        // 顺序同原版：发型 → 衣服 → 武器 → 头盔
        await draw('prguse', (p.sex === 1 ? 480 : 440) + Math.floor((p.hair || 0) / 2));
        if (equipped[0]) await draw('stateitem', equipped[0].looks);   // 衣服
        if (equipped[1]) await draw('stateitem', equipped[1].looks);   // 武器
        if (equipped[4]) await draw('stateitem', equipped[4].looks);   // 头盔

        // 13 个槽位：点击热区；人物形象上已画衣服/武器/头盔（slot 0/1/4），
        // 其余槽位（项链/手镯/戒指/护身符/腰带/靴子/宝石/右手）显示图标，否则戴上后 F10 看不到。
        // 对齐原版：Prguse[376]（裸身底图）自带 8 个格子凹槽（右手/项链/头盔/手镯L/R/戒指L/R），
        // 只在这些槽位画图标；最后一排（护身符/腰带/靴子/宝石）在原版没有视觉（376 只到 y=251），
        // 保留 DSW 透明热区（可点击）但不画格子/图标。
        // Prguse3[29]/[30] 自带 8+4 个格子凹槽；头盔/衣服/武器仍画在人物形象上，其余槽位显示图标
        const ICON_SLOTS = new Set([2, 3, 5, 6, 7, 8, 9, 10, 11, 12]);
        this.stateEquipEl.innerHTML = '';
        this._hideStateItemDesc();
        for (const [slot, x, y, w, h] of EQUIP_SLOTS) {
            const it = equipped[slot];
            const cell = document.createElement('div');
            cell.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;cursor:pointer;`
                + 'display:flex;align-items:center;justify-content:center;overflow:hidden;';
            cell.dataset.slot = String(slot);
            cell.dataset.sfx = String(it ? itemClickSound(it.stdMode) : SFX.itemClick);
            if (it) {
                if (ICON_SLOTS.has(slot)) {
                    this._libUrl('stateitem', it.looks).then((url) => {
                        if (!url) return;
                        const im = document.createElement('img');
                        im.src = url; im.draggable = false;
                        im.style.cssText = 'max-width:100%;max-height:100%;object-fit:contain;';
                        cell.appendChild(im);
                    });
                }
                // 悬停在装备槽上时，描述显示在窗口底部框内（对齐原版把信息放这块区域的用法）
                cell.addEventListener('mouseenter', () => this._showStateItemDesc(it));
                cell.addEventListener('mouseleave', () => this._hideStateItemDesc());
            }
            cell.addEventListener('click', () => this._onEquipSlotClick(slot, it, cell));
            this.stateEquipEl.appendChild(cell);
        }
    }

    // 装备页底部描述：显示某件装备的详细信息（与背包描述同一套字段）
    _showStateItemDesc(it) {
        if (!this.stateDescEl) return;
        const d = this._itemDesc(it);
        this.stateDescEl.innerHTML = '';
        const l1 = document.createElement('div');
        const nm = document.createElement('span');
        nm.style.color = '#ffff00';
        nm.textContent = d.name + ' ';
        l1.appendChild(nm);
        l1.appendChild(document.createTextNode(d.line1));
        this.stateDescEl.appendChild(l1);
        if (d.line2) { const l2 = document.createElement('div'); l2.textContent = d.line2; this.stateDescEl.appendChild(l2); }
        if (d.line3) { const l3 = document.createElement('div'); l3.textContent = d.line3; this.stateDescEl.appendChild(l3); }
    }

    _hideStateItemDesc() {
        if (this.stateDescEl) this.stateDescEl.innerHTML = '';
    }

    // 点击 F10 装备页的某个槽位（原版 DSWWeaponClick 三分支）
    _onEquipSlotClick(slot, equipped, cell) {
        if (this.pickedItem) {
            if (this.pickedSource === 'equip') {
                // 手里拿的是已穿装备：原版直接放回原槽（本地还原，不发消息）
                this._clearPicked();
                return;
            }
            const sm = this.pickedItem.stdMode;
            if (!slotAccepts(slot, sm)) {
                return;    // 槽位不接受这类物品：原版静默忽略
            }
            if (sm === 10 && this.self.sex !== 0) { this._log('男性服饰。'); return; }
            if (sm === 11 && this.self.sex !== 1) { this._log('女性服饰。'); return; }
            this.conn.send('takeOnItem', { makeIndex: this.pickedItem.makeIndex, slot });
            this._clearPicked();
            return;
        }
        if (equipped) {
            // 空手点有装备的槽位 → 拿起（原版 MovingItem.Index := -(sel+1)）
            this.pickedItem = equipped;
            this.pickedSource = 'equip';
            this.pickedSlot = slot;
            this._markPicked(cell);
        }
    }

    // 属性页：只显示属性数值（纯数字，标签由背景图提供；经验/金币由背景图自带，无需重复）
    _refreshAttrPage() {
        const p = this.self;
        this.stateAttrEl.innerHTML = '';
        for (const [field, y] of ATTR_ROWS) {
            const div = document.createElement('div');
            div.style.cssText = `position:absolute;left:0;top:${y - 99}px;`;
            div.textContent = field === 'hp' ? `${p.hp}/${p.maxHp}`
                : field === 'mp' ? `${p.mp}/${p.maxMp}`
                : (p[field] || '0-0');
            this.stateAttrEl.appendChild(div);
        }
    }

    // 属性数值页（原版 StatePage=2）：经验/重量/负重/腕力/精确度/敏捷度 + 防御恢复（当前未实现置 0）
    _refreshAttr2Page() {
        const p = this.self;
        this.stateAttr2El.innerHTML = '';
        const rows = [
            ['当前经验', `${p.exp || 0}`],
            ['升级经验', `${p.maxExp || 0}`],
            ['背包重量', `${p.weight || 0}/${p.maxWeight || 0}`],
            ['负重量', `${p.wearWeight || 0}/${p.maxWearWeight || 0}`],
            ['腕力', `${p.handWeight || 0}/${p.maxHandWeight || 0}`],
            ['精确度', `${p.hit || 0}`],
            ['敏捷度', `${p.speed || 0}`],
            ['魔法防御', `+${(p.antiMagic || 0) * 10}%`],
            ['中毒防御', `+${(p.antiPoison || 0) * 10}%`],
            ['中毒恢复', `+${(p.poisonRecover || 0) * 10}%`],
            ['体力恢复', `+${(p.healthRecover || 0) * 10}%`],
            ['魔法恢复', `+${(p.spellRecover || 0) * 10}%`],
        ];
        rows.forEach(([label, val], i) => {
            const line = document.createElement('div');
            line.style.cssText = `position:absolute;left:0;top:${i * 14}px;white-space:nowrap;`;
            const l = document.createElement('span');
            l.textContent = label;
            line.appendChild(l);
            const v = document.createElement('span');
            v.textContent = val;
            v.style.cssText = 'position:absolute;left:85px;';
            line.appendChild(v);
            this.stateAttr2El.appendChild(line);
        });
    }

    // ---- 背包（F10，原版 DItemBag）----

    _toggleBag() {
        if (!this.bagPanel) this._buildBag();
        const open = this.bagPanel.style.display === 'block';
        this.bagPanel.style.display = open ? 'none' : 'block';
        if (!open) this._refreshBag();
    }

    _buildBag() {
        if (this.bagPanel) return;
        const gui = this.manager.winManager.container;
        const panel = document.createElement('div');
        panel.style.cssText = 'position:absolute;left:0;top:0;width:336px;height:270px;'
            + 'pointer-events:auto;font-family:SimSun,serif;color:#e8d9b0;';
        panel.style.display = 'none';
        // 背景 Prguse[3]（标记 win-drag 用于拖动）
        this._libUrl('prguse', 3).then((url) => {
            if (url && this.bagPanel === panel) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.className = 'win-drag';
                bg.style.cssText = 'position:absolute;left:0;top:0;';
                panel.insertBefore(bg, panel.firstChild);
            }
        });
        // 关闭按钮（红X，原版 DCloseBag 309,203）
        const close = document.createElement('div');
        close.style.cssText = 'position:absolute;left:309px;top:203px;width:14px;height:20px;cursor:pointer;';
        close.addEventListener('click', () => { panel.style.display = 'none'; });
        panel.appendChild(close);
        // 金币（原版 DGold 10,190）
        // 金币（原版 DItemBagDirectPaint：TextOut(Left+64, Top+185, GetGoldStr) 白色千分位）
        this.goldEl = document.createElement('div');
        this.goldEl.style.cssText = 'position:absolute;left:64px;top:185px;font-size:12px;color:#ffffff;text-shadow:1px 1px 0 #000;cursor:pointer;';
        // 金币可拿起 → 点游戏画面弹「放下多少金币」对话框（原版金币是可拖动的
        // g_MovingItem，DBackgroundBackgroundClick 拿着金币点背景 → DMessageDlg
        // 询问数量 → CM_DROPGOLD；FState.pas:1953-1974）
        this.goldEl.addEventListener('click', () => {
            if (this.pickedItem) return;
            this._goldPicked = !this._goldPicked;
            this.goldEl.style.outline = this._goldPicked ? '2px solid #ffe400' : '';
        });
        panel.appendChild(this.goldEl);
        // 物品描述区（原版 DItemBagDirectPaint：鼠标悬停物品在 Left+70,Top+215 起显示 3 行描述）
        this.bagDescEl = document.createElement('div');
        this.bagDescEl.style.cssText = 'position:absolute;left:70px;top:215px;width:250px;'
            + 'font-size:12px;line-height:14px;color:#ffffff;text-shadow:1px 1px 0 #000;pointer-events:none;';
        panel.appendChild(this.bagDescEl);
        // 背包物品格子（原版 DItemGrid 20,13 286x162；TDGrid ColCount=8 RowCount=5 ColWidth=36 RowHeight=32）
        this.bagGridEl = document.createElement('div');
        this.bagGridEl.style.cssText = 'position:absolute;left:20px;top:13px;width:286px;height:162px;'
            + 'display:grid;grid-template-columns:repeat(8,36px);grid-template-rows:repeat(5,32px);'
            + 'grid-auto-rows:32px;grid-auto-columns:36px;row-gap:0;column-gap:0;';
        panel.appendChild(this.bagGridEl);
        // 拿着已穿装备点背包空白处 → 卸下（原版 DItemGridGridSelect 的 mi<0 分支；
        // 网格只渲染有物品的格子，空白区域用容器兜底）
        this.bagGridEl.addEventListener('click', (e) => {
            if (e.target !== this.bagGridEl) return;
            if (this.pickedItem && this.pickedSource === 'equip') {
                this.conn.send('takeOffItem', { slot: this.pickedSlot, makeIndex: this.pickedItem.makeIndex });
                this._clearPicked();
                return;
            }
            if (this.pickedItem && this.pickedSource === 'quick') {
                // 拿着快捷栏物品点背包空白处 → 从快捷栏取出（物品回到背包网格）
                this.conn.send('quickSlot', { slot: this.pickedSlot, makeIndex: 0 });
                this._clearPicked();
            }
        });
        this.bagPanel = panel;
        this._makeWindowDraggable(panel);
        gui.appendChild(panel);
    }

    _refreshBag() {
        if (!this.bagPanel || !this.self) return;
        // 原版 GetGoldStr：千分位逗号，无「金币」前缀
        this.goldEl.textContent = this._formatGold(this.self.gold || 0);
        const items = this.self.items || [];

        // 背包物品（8 列网格，图标居中）：双击使用、单击拿起（原版 GetItemCursor 交互）
        this.bagGridEl.innerHTML = '';
        this._clearPicked();   // 同时清 pickedItem：解包/买卖等刷新后，避免残留旧引用触发误换位
        // 快捷栏里的物品从背包网格里「移出」（原版 ItemArr[0..5] 是独立于背包 6..45 的槽，
        // 物品是从背包移进快捷栏的，所以背包里看不到它；服务端 bag 不变，这里只是视图过滤）
        const quickSet = new Set((this.self.quickSlots || []).filter(v => v > 0));
        // 仓库存入模式下已放进圈里暂存的物品同样从网格移出（原版点物品即从 g_ItemArr
        // 清空、由 DSellDlgSpot 承载，关窗时 CloseDSellDlg → AddItemBag 才放回）
        const pendingIdx = this.storagePending ? this.storagePending.makeIndex : null;
        const bagItems = items.filter(x => x.slot === undefined && !quickSet.has(x.makeIndex)
            && (pendingIdx == null || x.makeIndex !== pendingIdx));
        // 网格只显示 8×5=40 格（原版 ItemArr[6..45]），第 41-46 个在溢出区（ItemArr[46..51]，
        // 原版 DItemGrid 不渲染）——服务端容量 MAXBAGITEM=46，用完网格物品后溢出区自动前移
        const visibleItems = bagItems.slice(0, 40);
        for (const it of visibleItems) {
            const cell = document.createElement('div');
            // 格子显式固定尺寸（36×32，对齐原版 TDGrid ColWidth=36/RowHeight=32）；grid place-items 居中
            cell.style.cssText = 'display:grid;place-items:center;overflow:hidden;cursor:pointer;'
                + 'width:36px;height:32px;';
            cell.title = it.name;
            cell.dataset.makeIndex = String(it.makeIndex);
            cell.dataset.sfx = String(itemClickSound(it.stdMode));   // SoundUtil.ItemClickSound
            cell.addEventListener('mouseenter', () => this._showItemDesc(it));
            cell.addEventListener('mouseleave', () => this._hideItemDesc());
            this._libUrl('items', it.looks).then((url) => {
                if (url) {
                    const im = document.createElement('img');
                    im.src = url; im.draggable = false;
                    im.style.cssText = 'max-width:34px;max-height:30px;';
                    cell.appendChild(im);
                }
            });
            // 双击：装备直接穿戴（自动选槽，原版 GetTakeOnPosition）；其余交给 useItem（药/书/卷，原版 EatItem）
            const pos = TAKEON_POS[it.stdMode];
            cell.addEventListener('dblclick', () => {
                if (pos !== undefined) {
                    this.conn.send('takeOnItem', { makeIndex: it.makeIndex, slot: pos });
                } else {
                    this.conn.send('useItem', { makeIndex: it.makeIndex });
                    // 原版 ItemUseSound：只有 StdMode 0/1/2 出声（108/107），
                    // 解捆(31)/技能书(4)/卷轴(3) 原版是静默的 → 返回 0 就不调 play。
                    const sfx = itemUseSound(it.stdMode);
                    if (sfx) sound.play(sfx);
                }
            });
            cell.addEventListener('click', () => this._onBagItemClick(it, cell));
            this.bagGridEl.appendChild(cell);
        }
    }

    // 金币千分位格式化（原版 GetGoldStr：每 3 位逗号）
    _formatGold(n) {
        return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    }

    // 物品描述（对齐原版 GetMouseItemInfo 按 StdMode 分类）
    _itemDesc(it) {
        const std = it.stdMode || 0;
        let line1 = '', line2 = '', line3 = '';
        if (std === 0) {
            // 药品：+HP +MP 重量
            if (it.ac > 0) line1 += '+' + it.ac + 'HP ';
            if (it.mac > 0) line1 += '+' + it.mac + 'MP ';
            if (it.weight) line1 += '重量' + it.weight;
        } else if (std <= 4) {
            // 消耗品/技能书：重量（+ 书需要等级）
            if (it.weight) line1 += '重量' + it.weight;
            if (std === 4 && it.needLevel) line3 += '需要等级 ' + it.needLevel;
        } else if (std === 25) {
            // 护身符/毒药粉（StdMode 25）：耐久 100 = 1 张（UseAmulet 每次扣
            // count*100，Magic.pas:81-144），原版客户端按 Dura/100 显示剩余张数
            if (it.durabilityMax > 0) {
                line1 += '剩余 ' + Math.floor((it.durability || 0) / 100) + '/'
                    + Math.floor(it.durabilityMax / 100) + ' 张';
            }
        } else if ([5, 6, 10, 11, 15, 19, 20, 21, 22, 23, 24, 26, 30, 52, 54].includes(std)) {
            // 装备：重量 + 持久 + 攻击/魔法/道术 + 特殊属性 + 需要等级
            if (it.weight) line1 += '重量' + it.weight;
            if (it.durabilityMax > 0) {
                line1 += (line1 ? '  ' : '') + '持久 ' + Math.round(it.durability / 1000) + '/' + Math.round(it.durabilityMax / 1000);
            }
            // 原版 GetMouseItemInfo（FState.pas:4238-4240）：武器说明幸运写
            // 「幸运+N」、诅咒写「诅咒+N」（原版是两个独立字段：AC 低字节=幸运、
            // MAC 低字节=诅咒；本项目祝福油分级模型把它们合并成一个可负值，
            // 负数按诅咒显示）。服务端 instance_json 下发的 lucky = 两者净额。
            if (it.lucky > 0) line2 += '幸运+' + it.lucky + ' ';
            else if (it.lucky < 0) line2 += '诅咒+' + (-it.lucky) + ' ';
            // 原版判定是整 WORD 非零（FState.pas:3791 `if S.DC > 0`）：本项目拆成
            // Min/Max 两列后等价于「任一非零」——只判 Max 会漏掉「仅 Min 非零」的
            // 项链（黑檀/黄色水晶/黑色水晶/魔鬼/琥珀，魔法|道术 1~2 只写在下限列），
            // 表现为项链悬浮不显示属性（2026-11-24 用户反馈）。
            if (it.dc || it.dcMax) line2 += '攻击 ' + (it.dc || 0) + '-' + (it.dcMax || 0) + ' ';
            if (it.mc || it.mcMax) line2 += '魔法 ' + (it.mc || 0) + '-' + (it.mcMax || 0) + ' ';
            if (it.sc || it.scMax) line2 += '道术 ' + (it.sc || 0) + '-' + (it.scMax || 0) + ' ';
            // 原版 FState.pas:3628-3629/3736-3739：武器(5/6)与项链/手镯(20/24)
            // 的 AC 高字节是「准确」、MAC 高字节是「敏捷度」，不是防御/魔御；
            // 服务端 instance_json 的 acMax/macMax 正是原版 AC/MAC 高字节。
            // 旧实现一律显示成「防御 0-2」，于是加准确的武器（破魂/银蛇等）
            // 只看到防御区间、看不到「准确+N」（2026-11-30 用户反馈）。
            if (std === 5 || std === 6) {
                if (it.acMax > 0) line3 += '准确+' + it.acMax + ' ';
                // 武器 MAC 高字节：>10 为加速、<=10 为减速（FState.pas:3630-3635）
                if (it.macMax > 10) line3 += '攻击速度+' + (it.macMax - 10) + ' ';
                else if (it.macMax > 0) line3 += '攻击速度-' + it.macMax + ' ';
            } else if (std === 20 || std === 24) {
                if (it.acMax > 0) line2 += '准确+' + it.acMax + ' ';
                if (it.macMax > 0) line2 += '敏捷度+' + it.macMax + ' ';
            } else {
                // 其余类型 AC/MAC 仍是防御/魔御
                if (it.ac || it.acMax) line2 += '防御 ' + (it.ac || 0) + '-' + (it.acMax || 0) + ' ';
                if (it.mac || it.macMax) line2 += '魔御 ' + (it.mac || 0) + '-' + (it.macMax || 0) + ' ';
            }
            if (it.needLevel) line3 += '需要等级 ' + it.needLevel;
        } else if (std === 40) {
            // 肉（StdMode 40）：原版 FState.pas:3837-3839 显示「品质 X/Y」。
            // 耐久即肉品质（ApplyMeatQuality:20517 写入），满值最值钱。
            if (it.weight) line1 += '重量' + it.weight;
            if (it.durabilityMax > 0) {
                line1 += (line1 ? '  ' : '') + '品质' + Math.round(it.durability / 1000)
                    + '/' + Math.round(it.durabilityMax / 1000);
            }
        } else if (std === 43) {
            // 矿石（StdMode 43）：原版 FState.pas:3845-3847 显示「纯度 X」，
            // 只取当前耐久 Round(Dura/1000)，不显示最大值；耐久即纯度。
            if (it.weight) line1 += '重量' + it.weight;
            line1 += (line1 ? '  ' : '') + '纯度' + Math.round(it.durability / 1000);
        } else {
            // 其他：只显示重量
            if (it.weight) line1 += '重量' + it.weight;
        }
        return { name: it.name, line1, line2, line3 };
    }

    _showItemDesc(it) {
        if (!this.bagDescEl) return;
        const d = this._itemDesc(it);
        this.bagDescEl.innerHTML = '';
        const line1 = document.createElement('div');
        const nameSpan = document.createElement('span');
        nameSpan.style.color = '#ffff00';
        nameSpan.textContent = d.name + ' ';
        line1.appendChild(nameSpan);
        line1.appendChild(document.createTextNode(d.line1));
        this.bagDescEl.appendChild(line1);
        if (d.line2) { const l2 = document.createElement('div'); l2.textContent = d.line2; this.bagDescEl.appendChild(l2); }
        if (d.line3) { const l3 = document.createElement('div'); l3.textContent = d.line3; this.bagDescEl.appendChild(l3); }
    }

    _hideItemDesc() {
        if (this.bagDescEl) this.bagDescEl.innerHTML = '';
    }

    /** 原版 DScreen.ShowHint：跟随鼠标的浮动属性提示（商店列表悬停看装备属性用）。
     *  与 TradePartyUI._showHint 同款实现；内容走 _itemDesc（GetMouseItemInfo 口径）。 */
    _showHint(e, it) {
        const stage = document.getElementById('stage') || this.manager.winManager.container;
        const r = stage.getBoundingClientRect();
        const scale = r.width / 800 || 1;
        let h = this._hintEl;
        if (!h) {
            h = document.createElement('div');
            h.style.cssText = 'position:absolute;z-index:70;pointer-events:none;'
                + 'font-family:SimSun,serif;font-size:12px;line-height:15px;'
                + 'background:rgba(0,0,0,.85);border:1px solid #6b5636;padding:4px 7px;'
                + 'color:#fff;white-space:pre;max-width:240px;display:none;';
            this._hintEl = h;
            this.manager.winManager.container.appendChild(h);
        }
        const d = this._itemDesc(it);
        h.textContent = '';
        const nm = document.createElement('span');
        nm.textContent = d.name + ' ';
        nm.style.color = (it.durabilityMax > 0 && it.durability === 0) ? '#ff5544' : '#ffff00';
        h.appendChild(nm);
        h.appendChild(document.createTextNode(d.line1));
        if (d.line2) h.appendChild(document.createTextNode('\n' + d.line2));
        if (d.line3) h.appendChild(document.createTextNode('\n' + d.line3));
        h.style.display = 'block';
        let lx = (e.clientX - r.left) / scale + 12;
        let ly = (e.clientY - r.top) / scale + 4;
        const w = h.offsetWidth / scale, hh = h.offsetHeight / scale;
        if (lx + w > 800) lx = (e.clientX - r.left) / scale - w - 6;
        if (ly + hh > 600) ly = (e.clientY - r.top) / scale - hh - 4;
        h.style.left = Math.max(0, lx) + 'px';
        h.style.top = Math.max(0, ly) + 'px';
    }

    _hideHint() {
        if (this._hintEl) this._hintEl.style.display = 'none';
    }

    // 背包物品单击：拿起 → 再点同一格取消 / 点另一格换位（移动）/ 拿着已穿装备点背包 = 卸下
    _onBagItemClick(it, cell) {
        // 仓库存入/卖物/修理都用同一套「两段式」交互（原版 DSellDlgSpot：
        // 先点背包物品拿起，再点投放框放入）。点背包物品只选中（黄框），
        // 不自动放入——放入由投放框的 click 处理。见 _showStorageDlg / _showSellDlg。
        if (!this.pickedItem) {
            this.pickedItem = it;            // 拿起
            this.pickedSource = 'bag';
            this.pickedSlot = -1;
            this._markPicked(cell);
            return;
        }
        if (this.pickedSource === 'equip') {
            // 拿着已穿装备点背包格 → 卸下（原版 DItemGridGridSelect 的 mi < 0 分支 → CM_TAKEOFFITEM）
            this.conn.send('takeOffItem', { slot: this.pickedSlot, makeIndex: this.pickedItem.makeIndex });
            this._clearPicked();
            return;
        }
        if (this.pickedSource === 'quick') {
            // 拿着快捷栏物品点背包格 → 从快捷栏取出（清引用，物品回到背包网格）
            this.conn.send('quickSlot', { slot: this.pickedSlot, makeIndex: 0 });
            this._clearPicked();
            return;
        }
        if (this.pickedItem.makeIndex === it.makeIndex) {
            this._clearPicked();             // 点同一物品：放下（取消）
            return;
        }
        // 点另一物品：换位
        this.conn.send('moveItem', { makeIndex: this.pickedItem.makeIndex, targetIndex: it.makeIndex });
        this._clearPicked();
    }

    _markPicked(cell) {
        if (this._pickedCell && this._pickedCell !== cell) this._pickedCell.style.outline = '';
        this._pickedCell = cell;
        cell.style.outline = '2px solid #ffe400';
    }

    _clearPicked() {
        if (this._pickedCell) this._pickedCell.style.outline = '';
        this._pickedCell = null;
        this.pickedItem = null;
        this.pickedSource = null;
        this.pickedSlot = -1;
        this._goldPicked = false;
        if (this.goldEl) this.goldEl.style.outline = '';
    }

    /** 「你想放下多少金币?」对话框（原版 DMessageDlg，FState.pas:1806-1815 / 1865+）。
     * 底图 prguse 360（452×179，原版 DialogSize=1 大横框）、按钮 prguse 361 确定 /
     * 365 取消（FState.pas:720-723）；输入框原版是 Delphi 原生 TEdit，这里用 DOM input 叠上。 */
    async _showDropGoldDialog() {
        const max = (this.self && this.self.gold) || 0;
        if (max <= 0) { this._log('金币不足，无法丢弃。'); return; }
        const ov = document.createElement('div');
        // 注意：父容器 #gui 是 pointer-events:none（点击穿透给 canvas），
        // 遮罩/输入框/按钮必须逐层显式 auto，否则整个对话框点不动（确定无效）。
        ov.style.cssText = 'position:absolute;inset:0;z-index:60;background:rgba(0,0,0,0.35);'
            + 'display:flex;align-items:center;justify-content:center;pointer-events:auto;';
        const box = document.createElement('div');
        // 原版底图 452×179；先用同尺寸占位，贴图到了直接铺上
        box.style.cssText = 'position:relative;width:452px;height:179px;font-family:SimSun,serif;';
        this._libUrl('prguse', 360).then((url) => {
            if (url) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:0;top:0;width:452px;height:179px;';
                box.insertBefore(bg, box.firstChild);
            }
        });
        // 提示文字（原版 msglx=39,msgly=38）
        const msg = document.createElement('div');
        msg.style.cssText = 'position:absolute;left:39px;top:38px;font-size:14px;color:#fff;'
            + 'text-shadow:1px 1px 0 #000;white-space:nowrap;';
        msg.textContent = '你想放下多少金币?';
        box.appendChild(msg);
        // 输入区（原版 EdDlgEdit 是 TEdit，叠在对话框下方偏中；输入框位置按原版输入框热区近似）
        const input = document.createElement('input');
        input.type = 'text'; input.inputMode = 'numeric';
        input.style.cssText = 'position:absolute;left:60px;top:118px;width:170px;height:26px;'
            + 'background:#000;border:1px solid #7a6a44;color:#fff;'
            + 'padding:2px 6px;font-size:13px;outline:none;';
        box.appendChild(input);
        // 确定 / 取消：原版 prguse 361 / 365 按钮贴图（原图 80×34）
        const mkBtn = (idx, left, cb) => {
            const b = document.createElement('div');
            b.style.cssText = `position:absolute;left:${left}px;top:114px;width:76px;height:32px;cursor:pointer;`;
            this._libUrl('prguse', idx).then((url) => {
                if (url) { const im = document.createElement('img'); im.src = url; im.draggable = false;
                    im.style.cssText = 'width:100%;height:100%;'; b.appendChild(im); }
            });
            b.addEventListener('click', cb);
            box.appendChild(b);
        };
        const close = () => ov.remove();
        const submit = () => {
            const n = Math.floor(Number(String(input.value).replace(/[^\d]/g, '')) || 0);
            close();
            if (n > 0) this.conn.send('dropGold', { gold: n });
        };
        mkBtn(361, 248, submit);   // 确定
        mkBtn(365, 332, close);    // 取消
        input.addEventListener('keydown', (ev) => {
            ev.stopPropagation();
            if (ev.key === 'Enter') submit();
            if (ev.key === 'Escape') close();
        });
        ov.addEventListener('mousedown', (ev) => ev.stopPropagation());
        ov.appendChild(box);
        this.manager.winManager.container.appendChild(ov);
        setTimeout(() => input.focus(), 0);
    }

    // ---- NPC 对话框（原版 DMerchantDlg 样式）----

    // 任意 WIL 库图 → img URL（缓存）
    async _libUrl(libKey, idx) {
        if (this._texCache == null) this._texCache = new Map();
        const key = libKey + ':' + idx;
        if (this._texCache.has(key)) return this._texCache.get(key);
        const lib = getLib(libKey);
        if (!lib) return null;
        const tex = await lib.getTexture(idx);
        if (!tex) return null;
        const url = tex.canvas.toDataURL
            ? tex.canvas.toDataURL('image/png')
            : URL.createObjectURL(await tex.canvas.convertToBlob());
        this._texCache.set(key, url);
        return url;
    }

    // Prguse 图 → img URL（缓存）
    _prgUrl(idx) {
        return this._libUrl('prguse', idx);
    }

    _showNpcDialog(msg) {
        this._closeNpcDialog();
        // 非买卖对话（如点「返回」回主界面）时关闭买卖面板，避免残留
        if (!msg.shop) this._closeShopPanel();
        // 记录打开时玩家位置（原版 MDlgX/MDlgY），走远自动关闭
        this._npcDlgX = this.self.x;
        this._npcDlgY = this.self.y;
        const gui = this.manager.winManager.container;
        const dlg = document.createElement('div');
        dlg.style.cssText = 'position:absolute;left:0;top:0;width:416px;height:176px;pointer-events:auto;';
        this.npcDlg = dlg;
        this._makeWindowDraggable(dlg);
        gui.appendChild(dlg);

        // 背景 Prguse[384]（商人对话框 416×176，异步插入不阻塞文本）
        // 注意：不能用 z-index:-1，会被 #screen canvas 遮挡；背景图先插入、内容后追加即可盖在其上
        this._prgUrl(384).then((bgUrl) => {
            if (bgUrl && this.npcDlg === dlg) {
                const bg = document.createElement('img');
                bg.src = bgUrl;
                bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:0;top:0;';
                dlg.insertBefore(bg, dlg.firstChild);
            }
        });

        // NPC 说话文本（白描边，从 30,20 开始；原版 lx=30 ly=20，字体 9号≈12px、行高 16px）
        // 不设 overflow:hidden：原版 canvas 逐行绘制不裁剪，长文本（如公约多页）末行「下一页」会溢出对话框仍可见可点
        const text = document.createElement('div');
        text.style.cssText = 'position:absolute;left:30px;top:20px;width:340px;'
            + 'font-family:SimSun,serif;font-size:12px;color:#ffffff;line-height:16px;'
            + 'text-shadow:1px 1px 0 #000;white-space:pre-wrap;';
        // 说话文本：解析 <label@value> 为内联黄色链接（原版 DMerchantDlgDirectPaint 语义）
        this._renderNpcSay(text, msg.text || '', msg.npcId);
        dlg.appendChild(text);

        // 买卖 / 修理面板（原版 DSellDlg 独立窗口；@repair 与 @s_repair 复用
        // SpotDlgMode=dmRepair 的同一投放框，ClMain.pas:6235-6241）
        if (['buy', 'sell', 'repair', 's_repair'].includes(msg.shop)) {
            this._showShopPanel(msg);
        }

        // 关闭按钮 Prguse[64]（399,1）：正常态红X画在背景图 384 里；透明热区接收点击，
        // img（按下态）按下才显示、抬起恢复（原版 DccCloseDirectPaint 的 Downed 语义）
        const close = document.createElement('div');
        close.style.cssText = 'position:absolute;left:399px;top:1px;width:16px;height:23px;cursor:pointer;';
        close.addEventListener('click', () => this.conn.send('npcSelect', { npcId: msg.npcId, value: 'exit' }));
        dlg.appendChild(close);
        this._prgUrl(64).then((closeUrl) => {
            if (closeUrl && this.npcDlg === dlg) {
                const img = document.createElement('img');
                img.src = closeUrl;
                img.draggable = false;
                img.style.cssText = 'visibility:hidden;display:block;';
                close.appendChild(img);
                close.addEventListener('mousedown', () => { img.style.visibility = 'visible'; });
                const restore = () => { img.style.visibility = 'hidden'; };
                close.addEventListener('mouseup', restore);
                close.addEventListener('mouseleave', restore);
            }
        });
    }

    // 买卖界面（原版：buy=DMenuDlg 物品列表+翻页+买入；sell=DSellDlg ok 框投放）
    _showShopPanel(msg) {
        this._closeShopPanel();
        this.shopNpcId = msg.npcId;
        if (msg.shop === 'buy') {
            this._showBuyMenu(msg);
        } else {
            // sell / repair / s_repair 都是 DSellDlg 的投放框，只是 OK 时发的
            // 消息和价格口径不同（原版 SpotDlgMode dmSell/dmRepair）。
            this._showSellDlg(msg, (msg.shop === 'repair' || msg.shop === 's_repair')
                ? msg.shop : null);
        }
    }

    // 购买：物品列表（原版 DMenuDlg，在 NPC 对话下方）+ 上下翻页 + 买入按钮
    _showBuyMenu(msg) {
        this.shopGoods = msg.goods || [];
        this.shopPage = 0;      // 列表起始行
        this.shopSel = -1;      // 选中商品全局索引
        const gui = this.manager.winManager.container;
        const panel = document.createElement('div');
        // z-index 抬高到 NPC 对话/背包层之上，属性框挂面板下缘不再被遮盖
        // （用户 2026-11-28 item 9：浮动 tips 层级不够会被盖、平板悬停不可用）
        panel.style.cssText = 'position:absolute;left:0;top:176px;width:308px;height:205px;'
            + 'z-index:78;pointer-events:auto;font-family:SimSun,serif;color:#e8d9b0;';
        this.shopPanel = panel;
        this._makeWindowDraggable(panel);
        this._libUrl('prguse', 385).then((url) => {
            if (url && this.shopPanel === panel) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:0;top:0;';
                panel.insertBefore(bg, panel.firstChild);
            }
        });
        // 标题「物品列表」(19,9) /「价格」(156,9)——原版 DMenuDlgDirectPaint 坐标，y 上移 2px
        const title = document.createElement('div');
        title.style.cssText = 'position:absolute;left:19px;top:9px;font-size:12px;color:#fff;text-shadow:1px 1px 0 #000;white-space:nowrap;';
        title.textContent = '物品列表';
        panel.appendChild(title);
        const priceTitle = document.createElement('div');
        priceTitle.style.cssText = 'position:absolute;left:156px;top:9px;font-size:12px;color:#fff;text-shadow:1px 1px 0 #000;white-space:nowrap;';
        priceTitle.textContent = '价格';
        panel.appendChild(priceTitle);
        // 第三列「持久」（原版 DMenuDlgDirectPaint：标题 SX(249)，行内 SX(255) 画 Grade）
        const duraTitle = document.createElement('div');
        duraTitle.style.cssText = 'position:absolute;left:241px;top:9px;font-size:12px;color:#fff;text-shadow:1px 1px 0 #000;white-space:nowrap;';
        duraTitle.textContent = '持久';
        panel.appendChild(duraTitle);
        // 列表（y=30 起，保持当前位置，不挤标题）
        this.shopListEl = document.createElement('div');
        this.shopListEl.style.cssText = 'position:absolute;left:19px;top:30px;width:270px;height:138px;'
            + 'font-size:12px;line-height:13px;text-shadow:1px 1px 0 #000;';
        panel.appendChild(this.shopListEl);
        // 属性说明框：选中行即显示（平板点按=选中=看属性，取代跟随鼠标的
        // tips——悬停在触屏不存在，且旧 tips z-index 不够会被上层窗体遮盖。
        // 用户 2026-11-28 item 9）。挂在 panel 内跟随拖拽，超出窗底画在空地上。
        const desc = document.createElement('div');
        desc.style.cssText = 'position:absolute;left:8px;top:208px;width:296px;'
            + 'min-height:54px;box-sizing:border-box;padding:4px 7px;font-size:12px;line-height:16px;'
            + 'background:rgba(0,0,0,.9);border:1px solid #6b5636;color:#fff;'
            + 'white-space:pre-wrap;pointer-events:none;';
        panel.appendChild(desc);
        this.shopDescEl = desc;
        // 热区按钮（背景 385 已画正常态：箭头/买入/关闭；img 为按下态，按下显示抬起隐藏）
        const mkBtn = (idx, x, y, w, h, cb) => {
            const b = document.createElement('div');
            b.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;cursor:pointer;`;
            b.addEventListener('click', cb);
            this._libUrl('prguse', idx).then((url) => {
                if (url) {
                    const im = document.createElement('img');
                    im.src = url; im.draggable = false;
                    im.style.cssText = 'visibility:hidden;display:block;';
                    b.appendChild(im);
                    b.addEventListener('mousedown', () => { im.style.visibility = 'visible'; });
                    const restore = () => { im.style.visibility = 'hidden'; };
                    b.addEventListener('mouseup', restore);
                    b.addEventListener('mouseleave', restore);
                }
            });
            panel.appendChild(b);
        };
        mkBtn(388, 43, 175, 24, 24, () => this._shopPageTurn(-9));
        mkBtn(387, 90, 175, 24, 24, () => this._shopPageTurn(9));
        mkBtn(386, 215, 171, 44, 16, () => this._buySelected(msg.npcId));
        mkBtn(64, 291, 0, 16, 23, () => this._closeShopPanel());
        gui.appendChild(panel);
        this._renderBuyList();
    }

    _renderBuyList() {
        if (!this.shopListEl) return;
        this.shopListEl.innerHTML = '';
        const max = 10;
        const start = this.shopPage;
        const goods = this.shopGoods;
        for (let i = 0; i < max; i++) {
            const idx = start + i;
            if (idx >= goods.length) break;
            const g = goods[idx];
            const row = document.createElement('div');
            row.style.cssText = `position:relative;height:13px;cursor:pointer;color:${idx === this.shopSel ? '#ff4444' : '#fff'};`;
            row.innerHTML = `<span style="position:absolute;left:0;">${idx === this.shopSel ? '▶' : ''}${g.name}</span>`
                + `<span style="position:absolute;left:137px;color:#fff;">${g.price}金币</span>`
                // 持久列：原版 pcg.Grade 恒为 -1（商店货物没有耐久），所以固定画 '-'
                + `<span style="position:absolute;left:222px;color:#fff;">-</span>`;
            // 原版点商品行播 s_glass_button_click(105)（FState.pas:5177）
            row.dataset.sfx = String(SFX.buttonGlass);
            row.addEventListener('click', () => {
                this.shopSel = idx;
                this._renderBuyList();
                this._showShopDesc(g);   // 选中即看属性（item 9，代替悬停 tips）
            });
            this.shopListEl.appendChild(row);
        }
        if (this.shopDescEl) {
            const cur = this.shopSel >= 0 && this.shopSel < goods.length
                ? goods[this.shopSel] : null;
            if (!cur) this.shopDescEl.textContent = '点击商品查看属性';
            else this._showShopDesc(cur);
        }
    }

    /** 商店属性说明（item 9）：内容走 _itemDesc（GetMouseItemInfo 口径），
     *  写入窗体自带的固定说明框——不再是跟随鼠标的浮动 tips。 */
    _showShopDesc(g) {
        const el = this.shopDescEl;
        if (!el) return;
        const d = this._itemDesc(g);
        el.innerHTML = '';
        const nm = document.createElement('span');
        nm.style.color = '#ffff00';
        nm.textContent = d.name;
        el.appendChild(nm);
        const price = document.createElement('span');
        price.style.color = '#9fe08a';
        price.textContent = '  ' + g.price + ' 金币';
        el.appendChild(price);
        for (const line of [d.line1, d.line2, d.line3]) {
            if (!line) continue;
            el.appendChild(document.createElement('br'));
            el.appendChild(document.createTextNode(line));
        }
    }

    _shopPageTurn(delta) {
        const max = 10;
        const np = this.shopPage + delta;
        if (np < 0) return;
        if (np >= this.shopGoods.length) return;
        this.shopPage = np;
        this._renderBuyList();
    }

    _buySelected(npcId) {
        if (this.shopSel < 0 || this.shopSel >= this.shopGoods.length) return;
        const g = this.shopGoods[this.shopSel];
        this.conn.send('buyItem', { npcId, index: g.index, count: 1 });
    }

    _priceLabel() {
        return this.shopRepairMode ? '修理费:' : '价格:';
    }

    // 卖出 / 修理：ok 框（原版 DSellDlg 投放框）+ 背包物品列表
    // mode = null(卖出) | 'repair'(普通修理) | 's_repair'(特殊修理)
    _showSellDlg(msg, mode = null) {
        this.shopSellItem = null;   // 选中要卖 / 要修的物品
        this.shopRepairMode = mode;
        const gui = this.manager.winManager.container;
        const panel = document.createElement('div');
        panel.style.cssText = 'position:absolute;left:260px;top:176px;width:140px;height:181px;'
            + 'pointer-events:auto;font-family:SimSun,serif;color:#e8d9b0;';
        this.shopPanel = panel;
        this._makeWindowDraggable(panel);
        this._libUrl('prguse', 392).then((url) => {
            if (url && this.shopPanel === panel) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:0;top:0;';
                panel.insertBefore(bg, panel.firstChild);
            }
        });
        // 标题「价格: N 金币」（原版 DSellDlgDirectPaint：dmSell → '价格: ' + g_sSellPriceStr）
        this.shopPriceEl = document.createElement('div');
        this.shopPriceEl.style.cssText = 'position:absolute;left:8px;top:6px;font-size:12px;text-shadow:1px 1px 0 #000;';
        this.shopPriceEl.textContent = this._priceLabel() + ' ';
        panel.appendChild(this.shopPriceEl);
        // 投放框 Spot (27,67) 61x52：拿起物品后点这里放入要卖 / 要修的物品。
        // 修理必须先卸下装备放进背包（原版 ClientRepairItem 只在 m_ItemList 找物品）。
        const spot = document.createElement('div');
        spot.style.cssText = 'position:absolute;left:27px;top:67px;width:61px;height:52px;'
            + 'display:flex;align-items:center;justify-content:center;overflow:hidden;cursor:pointer;';
        spot.title = mode ? '把要修理的装备卸下放进背包，拿起后点这里放入' : '拿起物品后点这里放入要卖的物品';
        spot.addEventListener('click', () => {
            if (this.pickedItem) {
                this._pickSellItem(this.pickedItem);
                this._clearPicked();
            }
        });
        this.shopSpotEl = spot;
        panel.appendChild(spot);
        // OK 按钮（原版 393 按下态，背景已画 OK）+ 关闭（背景已画红X）——热区模式
        const mkBtn = (idx, x, y, w, h, cb) => {
            const b = document.createElement('div');
            b.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;cursor:pointer;`;
            b.addEventListener('click', cb);
            this._libUrl('prguse', idx).then((url) => {
                if (url) {
                    const im = document.createElement('img');
                    im.src = url; im.draggable = false;
                    im.style.cssText = 'visibility:hidden;display:block;';
                    b.appendChild(im);
                    b.addEventListener('mousedown', () => { im.style.visibility = 'visible'; });
                    const restore = () => { im.style.visibility = 'hidden'; };
                    b.addEventListener('mouseup', restore);
                    b.addEventListener('mouseleave', restore);
                }
            });
            panel.appendChild(b);
        };
        mkBtn(393, 85, 150, 24, 13, () => this._sellOk(msg.npcId));
        mkBtn(64, 115, 0, 16, 23, () => this._closeShopPanel());
        gui.appendChild(panel);

        // 卖出模式：打开原版背包（右侧 475,0，原版 DItemBag 卖出位置），背包物品点击放入投放框
        this.shopSellMode = true;
        if (!this.bagPanel) this._buildBag();
        this.bagPanel.style.display = 'block';
        this.bagPanel.style.left = '475px';
        this.bagPanel.style.top = '0px';
        this._refreshBag();
    }

    _pickSellItem(it) {
        this.shopSellItem = it;
        // 投放框显示物品图标（同保管栏修复口径：Looks=0 的物品画 Items.wil
        // 第 0 帧，不能判 `looks > 0` 否则技能书等空白）
        this.shopSpotEl.innerHTML = '';
        this._libUrl('items', it.looks || 0).then((url) => {
            if (url) {
                const im = document.createElement('img');
                im.src = url; im.draggable = false;
                im.style.cssText = 'max-width:100%;max-height:100%;object-fit:contain;';
                this.shopSpotEl.appendChild(im);
            }
        });
        // 原版放进投放框后立刻问价（ClMain.pas:4085-4091）：dmSell 发
        // CM_MERCHANTQUERYSELLPRICE，dmRepair 发 CM_MERCHANTQUERYREPAIRCOST，
        // 回来之前先显示占位，问到价格后覆盖成「价格: N 金币」。
        const mode = this.shopRepairMode;
        this.shopPriceEl.textContent = this._priceLabel() + ' …';
        if (mode) {
            this.conn.send('queryRepairCost', {
                npcId: this.shopNpcId, makeIndex: it.makeIndex, mode,
            });
        } else {
            this.conn.send('querySellPrice', { npcId: this.shopNpcId, makeIndex: it.makeIndex });
        }
    }

    _sellOk(npcId) {
        if (!this.shopSellItem) return;
        const mode = this.shopRepairMode;
        if (mode) {
            this.conn.send('repairItem', {
                npcId, makeIndex: this.shopSellItem.makeIndex, mode,
            });
        } else {
            this.conn.send('sellItem', { npcId, makeIndex: this.shopSellItem.makeIndex });
        }
    }

    _clearSellSpot() {
        this.shopSellItem = null;
        if (this.shopSpotEl) this.shopSpotEl.innerHTML = '';
        if (this.shopPriceEl) this.shopPriceEl.textContent = this._priceLabel() + ' ';
    }

    _closeShopPanel() {
        if (this.shopPanel) { this.shopPanel.remove(); this.shopPanel = null; }
        if (this.shopBagListEl) { this.shopBagListEl.remove(); this.shopBagListEl = null; }
        this.shopDescEl = null;   // 说明框是 panel 子节点，随 panel 移除（item 9）
        this._clearPicked();    // 清两段式选中态（黄框），避免关窗后残留
        this.shopGoldEl = null;
        this.shopSellMode = false;
        this.shopSellItem = null;
        this.shopRepairMode = null;
        // 关窗时圈里暂存的物品自然回到背包（原版 CloseDSellDlg → AddItemBag，
        // FState.pas:4984-4990）；这里从未从服务端移走，只需清暂存并刷新视图
        this.storagePending = null;
        this.storageSpotEl = null;
        this.storageListEl = null;
        this.storageDescEl = null;   // 说明框随 panel 移除（与 shopDescEl 同口径）
        this.storageTakeItems = null;
        this.storageTakeSel = -1;
        this.storageMode = null;
        this.storageNpcId = -1;
        // 恢复背包位置（卖出/存入时移到右侧）
        if (this.bagPanel) {
            this.bagPanel.style.left = '0px';
            this.bagPanel.style.top = '0px';
            this.bagPanel.style.display = 'none';
        }
    }

    // ---- 仓库（原版 dmStorage / BoStorageMenu 两套窗口，FState.pas） ----

    /** 存入窗口（原版 @storage → SM_SENDUSERSTORAGEITEM → dmStorage 模式的
     * DSellDlg：点背包物品把它们放进 DSellDlgSpot 的圈里（暂存，不上服务器），
     * 点 OK 才 SendStorageItem（FState.pas:5393-5459 / ClMain.pas:6245-6248）。 */
    _showStorageDlg(msg) {
        this._closeShopPanel();
        this.storageMode = 'deposit';
        this.storageNpcId = msg.npcId;
        this.storagePending = null;
        const gui = this.manager.winManager.container;
        const panel = document.createElement('div');
        panel.style.cssText = 'position:absolute;left:260px;top:176px;width:140px;height:181px;'
            + 'pointer-events:auto;font-family:SimSun,serif;color:#e8d9b0;';
        this.shopPanel = panel;
        this._makeWindowDraggable(panel);
        this._libUrl('prguse', 392).then((url) => {
            if (url && this.shopPanel === panel) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:0;top:0;';
                panel.insertBefore(bg, panel.firstChild);
            }
        });
        // 标题「保管物品:」（原版 DSellDlgDirectPaint：dmStorage → actionname，FState.pas:5378）
        const title = document.createElement('div');
        title.style.cssText = 'position:absolute;left:6px;top:6px;font-size:12px;text-shadow:1px 1px 0 #000;';
        title.textContent = '保管物品:';
        panel.appendChild(title);
        // 投放圈 Spot (27,67) 61x52：两段式（与卖东西一致）——先点背包物品选中，
        // 再点这里放入暂存，点 OK 才真正存入。不画蓝色高亮框，靠 prguse 392 底图的圈。
        const spot = document.createElement('div');
        spot.style.cssText = 'position:absolute;left:27px;top:67px;width:61px;height:52px;'
            + 'display:flex;align-items:center;justify-content:center;overflow:hidden;cursor:pointer;';
        spot.title = '点背包物品选中，再点这里放入，最后点 OK 存入';
        spot.addEventListener('click', () => {
            if (this.pickedItem) {
                // 第二下：把选中的背包物品放进投放圈暂存（原版 DSellDlgSpotClick，FState.pas:5391-5424）
                this.storagePending = this.pickedItem;
                this._clearPicked();
                this._renderStorageSpot();
                this._refreshBag();     // 暂存物品从背包视图移出
            } else if (this.storagePending) {
                // 圈里已有物品且手空 → 取回（原版再点圈拿起）
                this.storagePending = null;
                this._renderStorageSpot();
                this._refreshBag();
            }
        });
        this.storageSpotEl = spot;
        panel.appendChild(spot);
        // 属性说明框（用户 2026-11-30 #4）：投放圈里的暂存物品同步显示 _itemDesc
        // （背包物品字段全量，无需服务端改动；画在窗底空地上，与商店说明框同款）。
        const desc = document.createElement('div');
        desc.style.cssText = 'position:absolute;left:2px;top:185px;width:296px;'
            + 'min-height:54px;box-sizing:border-box;padding:4px 7px;font-size:12px;line-height:16px;'
            + 'background:rgba(0,0,0,.9);border:1px solid #6b5636;color:#fff;'
            + 'white-space:pre-wrap;pointer-events:none;';
        desc.textContent = '点背包物品选中，再放入圈内查看属性';
        panel.appendChild(desc);
        this.storageDescEl = desc;
        // OK / 关闭 热区按钮（与卖出窗口同款；原版 393 是 OK 按下态图）
        const mkBtn = (idx, x, y, w, h, cb) => {
            const b = document.createElement('div');
            b.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;cursor:pointer;`;
            b.addEventListener('click', cb);
            this._libUrl('prguse', idx).then((url) => {
                if (url) {
                    const im = document.createElement('img');
                    im.src = url; im.draggable = false;
                    im.style.cssText = 'visibility:hidden;display:block;';
                    b.appendChild(im);
                    b.addEventListener('mousedown', () => { im.style.visibility = 'visible'; });
                    const restore = () => { im.style.visibility = 'hidden'; };
                    b.addEventListener('mouseup', restore);
                    b.addEventListener('mouseleave', restore);
                }
            });
            panel.appendChild(b);
        };
        mkBtn(393, 85, 150, 24, 13, () => this._confirmStorageDeposit());
        mkBtn(64, 115, 0, 16, 23, () => this._closeShopPanel());
        gui.appendChild(panel);
        if (!this.bagPanel) this._buildBag();
        this.bagPanel.style.display = 'block';
        this.bagPanel.style.left = '475px';
        this.bagPanel.style.top = '0px';
        this._refreshBag();
    }

    /** 圈里暂存物品的图标绘制（对应原版 DSellDlgSpotDirectPaint，FState.pas:5425-5439）。
     * 不能判 `looks > 0`：技能书（StdMode 4）等物品 DB 里 Looks=0，图标在
     * Items.wil 第 0 帧——与背包网格（_refreshBag 无守卫直接 libUrl）同口径，
     * 否则书放进保管栏就空白（用户 2026-11-29 报「技能书放仓库保管栏没图标」）。 */
    _renderStorageSpot() {
        if (!this.storageSpotEl) return;
        this.storageSpotEl.innerHTML = '';
        const it = this.storagePending;
        // 圈里暂存物品的属性说明（#4）
        if (this.storageDescEl) {
            if (it) this._showStorageDesc(it);
            else this.storageDescEl.textContent = '点背包物品选中，再放入圈内查看属性';
        }
        if (!it) return;
        this._libUrl('items', it.looks || 0).then((url) => {
            if (url && this.storagePending === it) {
                const im = document.createElement('img');
                im.src = url; im.draggable = false;
                im.style.cssText = 'max-width:100%;max-height:100%;object-fit:contain;';
                this.storageSpotEl.appendChild(im);
            }
        });
    }

    /** OK：把圈里的物品发给服务端存入（原版 DSellDlgOkClick → dmStorage:
     * SendStorageItem，FState.pas:5447-5459）。 */
    _confirmStorageDeposit() {
        const it = this.storagePending;
        if (!it) return;
        this.storagePending = null;
        this._renderStorageSpot();
        // 先刷新背包：暂存期间该格被视图过滤掉，清暂存后立即恢复显示；
        // 服务端成功会下发 bag 更新把它真正移除，失败（仓库满/超距）则保持可见
        // ——对齐原版失败分支 AddItemBag(g_SellDlgItemSellWait)（ClMain.pas:5172）
        this._refreshBag();
        this.conn.send('storageStore', { npcId: this.storageNpcId, makeIndex: it.makeIndex });
    }

    /** 取出列表（原版 @getback → SM_SAVEITEMLIST → ShowShopMenuDlg +
     * BoStorageMenu=TRUE：点行只选中（红色标记），点 OK(386) 才
     * SendTakeBackStorageItem，FState.pas:5104-5168 / 5223-5239）。 */
    _showStorageList(msg) {
        this._closeShopPanel();
        this.storageMode = 'getback';
        this.storageNpcId = msg.npcId != null ? msg.npcId : this.storageNpcId;
        const gui = this.manager.winManager.container;
        const panel = document.createElement('div');
        // z-index 与商店面板一致（item 9 同因：默认层级会被上层窗体遮盖）
        panel.style.cssText = 'position:absolute;left:0;top:176px;width:308px;height:205px;'
            + 'z-index:78;pointer-events:auto;font-family:SimSun,serif;color:#e8d9b0;';
        this.shopPanel = panel;
        this._makeWindowDraggable(panel);
        this._libUrl('prguse', 385).then((url) => {
            if (url && this.shopPanel === panel) {
                const bg = document.createElement('img');
                bg.src = url; bg.draggable = false;
                bg.style.cssText = 'position:absolute;left:0;top:0;';
                panel.insertBefore(bg, panel.firstChild);
            }
        });
        const title = document.createElement('div');
        title.style.cssText = 'position:absolute;left:27px;top:9px;font-size:12px;color:#fff;text-shadow:1px 1px 0 #000;white-space:nowrap;';
        title.textContent = '保管物品';
        panel.appendChild(title);
        const duraTitle = document.createElement('div');
        duraTitle.style.cssText = 'position:absolute;left:170px;top:9px;font-size:12px;color:#fff;text-shadow:1px 1px 0 #000;white-space:nowrap;';
        duraTitle.textContent = '持久';
        panel.appendChild(duraTitle);
        this.storageListEl = document.createElement('div');
        this.storageListEl.style.cssText = 'position:absolute;left:27px;top:30px;width:262px;height:138px;'
            + 'font-size:12px;line-height:13px;text-shadow:1px 1px 0 #000;';
        panel.appendChild(this.storageListEl);
        // 属性说明框（用户 2026-11-30 #4，与商店 item 9 同款）：选中行即显示
        // _itemDesc（GetMouseItemInfo 口径），平板点按=选中=看属性，无价格行。
        const desc = document.createElement('div');
        desc.style.cssText = 'position:absolute;left:8px;top:208px;width:296px;'
            + 'min-height:54px;box-sizing:border-box;padding:4px 7px;font-size:12px;line-height:16px;'
            + 'background:rgba(0,0,0,.9);border:1px solid #6b5636;color:#fff;'
            + 'white-space:pre-wrap;pointer-events:none;';
        panel.appendChild(desc);
        this.storageDescEl = desc;
        this.storageTakeItems = msg.items || [];
        this.storageTakeSel = -1;
        this.storageTakePage = 0;
        // 热区按钮（背景 385 已画正常态：箭头/买入/关闭；img 为按下态）
        const mkBtn = (idx, x, y, w, h, cb) => {
            const b = document.createElement('div');
            b.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;cursor:pointer;`;
            b.addEventListener('click', cb);
            this._libUrl('prguse', idx).then((url) => {
                if (url) {
                    const im = document.createElement('img');
                    im.src = url; im.draggable = false;
                    im.style.cssText = 'visibility:hidden;display:block;';
                    b.appendChild(im);
                    b.addEventListener('mousedown', () => { im.style.visibility = 'visible'; });
                    const restore = () => { im.style.visibility = 'hidden'; };
                    b.addEventListener('mouseup', restore);
                    b.addEventListener('mouseleave', restore);
                }
            });
            panel.appendChild(b);
        };
        // 翻页热区与商店列表同位（用户 2026-11-28 item 13：仓库物品超 10 件溢出，
        // 原版 Dialog 同样有上下箭头翻页，此处对齐 buy 面板口径）
        mkBtn(388, 43, 175, 24, 24, () => this._storagePageTurn(-9));
        mkBtn(387, 90, 175, 24, 24, () => this._storagePageTurn(9));
        mkBtn(386, 215, 171, 44, 16, () => this._confirmStorageTake());
        mkBtn(64, 291, 0, 16, 23, () => this._closeShopPanel());
        gui.appendChild(panel);
        this._renderStorageTakeList();
    }

    _storagePageTurn(delta) {
        const max = 10;
        const np = (this.storageTakePage || 0) + delta;
        if (np < 0) return;
        if (np >= (this.storageTakeItems || []).length) return;
        this.storageTakePage = np;
        // 选中项若不在新页可见范围，保持数据不丢但不高亮（与 shop 页一致行为）
        this._renderStorageTakeList();
    }

    _renderStorageTakeList() {
        if (!this.storageListEl) return;
        this.storageListEl.innerHTML = '';
        const items = this.storageTakeItems || [];
        const max = 10;
        const start = this.storageTakePage || 0;
        for (let i = 0; i < max; i++) {
            const idx = start + i;
            if (idx >= items.length) break;
            const it = items[idx];
            const sel = idx === this.storageTakeSel;
            const row = document.createElement('div');
            row.style.cssText = `position:relative;height:13px;cursor:pointer;color:${sel ? '#ff4444' : '#fff'};`;
            row.innerHTML = `<span style="position:absolute;left:0;">${sel ? '▶' : ''}${it.name}</span>`
                + `<span style="position:absolute;left:143px;">${Math.round((it.durability || 0) / 1000)}/${Math.round((it.durabilityMax || 0) / 1000)}</span>`;
            row.dataset.sfx = String(SFX.buttonGlass);
            row.addEventListener('click', () => { this.storageTakeSel = idx; this._renderStorageTakeList(); });
            this.storageListEl.appendChild(row);
        }
        // 说明框同步：翻页/重绘后显示当前选中行（与 _renderBuyList 同口径）
        if (this.storageDescEl) {
            const cur = this.storageTakeSel >= 0 && this.storageTakeSel < items.length
                ? items[this.storageTakeSel] : null;
            if (!cur) this.storageDescEl.textContent = '点击物品查看属性';
            else this._showStorageDesc(cur);
        }
    }

    /** 仓库取物属性说明（#4）：内容走 _itemDesc，与 _showShopDesc 同款但不含价格。 */
    _showStorageDesc(it) {
        const el = this.storageDescEl;
        if (!el) return;
        const d = this._itemDesc(it);
        el.innerHTML = '';
        const nm = document.createElement('span');
        nm.style.color = '#ffff00';
        nm.textContent = d.name;
        el.appendChild(nm);
        for (const line of [d.line1, d.line2, d.line3]) {
            if (!line) continue;
            el.appendChild(document.createElement('br'));
            el.appendChild(document.createTextNode(line));
        }
    }

    /** OK：取回选中的物品（原版 DMenuBuyClick 的 BoStorageMenu 分支，
     * FState.pas:5236-5239 → SendTakeBackStorageItem）。 */
    _confirmStorageTake() {
        const items = this.storageTakeItems || [];
        const it = this.storageTakeSel >= 0 ? items[this.storageTakeSel] : null;
        if (!it) return;
        this.conn.send('storageTake', { npcId: this.storageNpcId, makeIndex: it.makeIndex });
    }

    // 解析 NPC 说话文本：<label@value> 渲染为内联黄色下划线链接，其余为普通文本
    // （对齐原版 DMerchantDlgDirectPaint 的 <cmdstr@cmdparam> 语义）
    _renderNpcSay(container, sayText, npcId) {
        let i = 0;
        const appendText = (s) => {
            if (!s) return;
            const span = document.createElement('span');
            span.textContent = s;
            container.appendChild(span);
        };
        while (i < sayText.length) {
            const lt = sayText.indexOf('<', i);
            if (lt < 0) { appendText(sayText.slice(i)); break; }
            const gt = sayText.indexOf('>', lt);
            if (gt < 0) { appendText(sayText.slice(i)); break; }
            appendText(sayText.slice(i, lt));
            const inner = sayText.slice(lt + 1, gt);
            const at = inner.indexOf('@');
            if (at >= 0) {
                // 原脚本格式 <label/@value>，label 末尾的 '/' 是分隔符，去掉
                const label = inner.slice(0, at).replace(/[\/ ]+$/, '');
                const value = inner.slice(at);   // @xxx
                const a = document.createElement('a');
                a.textContent = label;
                a.style.cssText = 'color:#ffd76a;text-decoration:underline;cursor:pointer;'
                    + 'text-shadow:1px 1px 0 #000;pointer-events:auto;';
                // 原版 NPC 对话选项点击播 s_glass_button_click(105)（FState.pas:5326）
                a.dataset.sfx = String(SFX.buttonGlass);
                a.addEventListener('click', () => this.conn.send('npcSelect', { npcId, value }));
                container.appendChild(a);
            } else {
                appendText(inner);
            }
            i = gt + 1;
        }
    }

    _closeNpcDialog() {
        if (this.npcDlg) { this.npcDlg.remove(); this.npcDlg = null; }
        this._npcDlgX = null;
        this._closeShopPanel();   // 关闭对话框时同步关闭买卖面板（买列表 / 卖 ok 框）
    }

    update() {}

    render(ctx) {
        if (!this.self) return;
        if (!this.mapActor.map) {
            // 地图 / 首屏纹理仍在加载：不清屏，保留上一帧（back buffer 里还是上一帧），
            // 只叠一条不透明提示。避免「每帧全黑清屏 → 纹理一块块冒出来」的闪屏。
            ctx.save();
            ctx.fillStyle = '#000';
            ctx.fillRect(0, 0, 260, 26);
            ctx.fillStyle = '#ffd76a';
            ctx.font = '14px SimSun,serif';
            ctx.textAlign = 'left';
            ctx.fillText(this._mapLoadingText || '正在加载地图…', 10, 18);
            if (this._mapLoadError) {
                ctx.fillStyle = 'rgba(0,0,0,.85)';
                ctx.fillRect(0, 270, 800, 60);
                ctx.fillStyle = '#ff6b6b';
                ctx.font = '14px SimSun,serif';
                ctx.textAlign = 'center';
                ctx.fillText('地图加载失败：' + this._mapLoadError, 400, 296);
                ctx.fillStyle = '#e8d9b0';
                ctx.fillText('请把此截图发给开发者，或刷新页面重试', 400, 318);
            }
            ctx.restore();
            return;
        }
        // 每帧清屏也不再用纯黑：地面层万一有一帧没盖满，露出来的是土地暗色而不是黑条。
        ctx.fillStyle = FLOOR_FALLBACK;
        ctx.fillRect(0, 0, SCREEN_WIDTH, SCREEN_HEIGHT);

        const now = Date.now();
        // 按住持续朝当前方向移动；_pendingStep 让「快点一下」也能走一步。
        // 两种来源共用 _lastMoveAt 节流，所以快速连点只会合并成一步/间隔，
        // 不会向服务端灌入一串 move 造成坐标跳跃与动画脱节。
        // 自动导航（大地图普通点击）：优先于按住手动移动，共用发送节流节奏
        this._tickAutoNav(now);
        this._tickTouchMove(now);
        if ((this._holding || this._pendingStep) && !this._navPath
                && this.self && this._mouseDir >= 0) {
            const stepDur = this._mouseRun ? RUN_INTERVAL : WALK_INTERVAL;
            if (now - this._lastMoveAt >= stepDur) {
                this.conn.send('move', { dir: this._mouseDir, run: this._mouseRun });
                this._lastMoveAt = now;
                this._pendingStep = false;
            }
        }
        // 方向攻击持续（shift+左键按住）：每完成一次攻击动作 + 攻速间隔到，就继续挥刀（空挥也持续）
        if (this._dirAttackHolding && this.self && this._dirAttackDir >= 0) {
            this._dirAttack(this._dirAttackDir);
        }
        // 锁定目标追击（原版 TargetCret + AttackTarget）：相邻砍、远了走一步
        this._tickChase(now);
        // NPC 对话框走远自动关闭（原版：离开打开时的位置 >= 8 格即 CloseMDlg）
        if (this.npcDlg && this._npcDlgX != null) {
            if (Math.abs(this.self.x - this._npcDlgX) >= 8
                || Math.abs(this.self.y - this._npcDlgY) >= 8) {
                this._closeNpcDialog();
                this._npcDlgX = null;
            }
        }
        // 匀速卷动：显示中心以「移动速度」匀速逼近玩家坐标（格/ms 固定），
        // 消除 lerp 指数逼近的「先快后慢」追停抖动；shift 整数化避免浮点绘制模糊。
        if (this._viewX == null) { this._viewX = this.self.x; this._viewY = this.self.y; this._lastFrame = now; }
        const dt = now - this._lastFrame;
        this._lastFrame = now;
        // 冲撞(rush)用冲撞速度，其余用走/跑速度（每格耗时 ms）
        const selfRushing = this.self._action === 'rush';
        // 步长取「最近一条自身 move 实际的走/跑/冲撞」（_selfStepDur），不再读
        // _mouseRun——托管/寻路跑步时玩家没按右键，旧逻辑一直按走速追（§126）。
        const stepDur = selfRushing ? RUSH_INTERVAL
            : (this._selfStepDur || (this._mouseRun ? RUN_INTERVAL : WALK_INTERVAL));
        const dx = this.self.x - this._viewX;
        const dy = this.self.y - this._viewY;
        // 追赶加速：①有挂起动作（挖肉/出刀/转向在等）→ 剩下那点滑行尽快走完；
        // ②网络抖动导致落后超过 1 格 → 按落后量线性加速（≤3 倍），不让偏差累积。
        const lagCells = Math.max(Math.abs(dx), Math.abs(dy));
        const boost = Math.max(this.self._pendingAct ? SELF_HURRY : 1,
            lagCells > 1 ? Math.min(3, lagCells) : 1);
        const maxStep = dt / stepDur * boost;                            // 本帧最大卷动（格）
        this._viewX += dx > maxStep ? maxStep : (dx < -maxStep ? -maxStep : dx);
        this._viewY += dy > maxStep ? maxStep : (dy < -maxStep ? -maxStep : dy);
        // 冲撞到位后回站立：rush 动画覆盖整个冲撞过程，而不是 600ms 超时提前结束（消除「走两步再平移」）
        if (selfRushing && Math.abs(this.self.x - this._viewX) < 0.001 && Math.abs(this.self.y - this._viewY) < 0.001) {
            this.self._action = 'stand';
        }
        const vcx = Math.floor(this._viewX);
        const vcy = Math.floor(this._viewY);
        const shiftX = Math.round((this._viewX - vcx) * 48);
        const shiftY = Math.round((this._viewY - vcy) * 32);
        // 镜头还在追赶逻辑坐标时，自己的走/跑动画必须继续播。
        // 一次推进多格（连点堆积 / 网络抖动 / 冲撞）时镜头要花 N×WALK_INTERVAL 才追上，
        // 固定的 600ms 超时会过早把动作切回 stand，出现「地图还在滑、人却站着不动」。
        const selfCatchingUp = this._viewX != null
            && (Math.abs(this.self.x - this._viewX) > 0.02
                || Math.abs(this.self.y - this._viewY) > 0.02);
        // 原版 PlayScn.pas:2268 ActorDied：死亡 actor 会从 m_ActorList 里删掉并
        // Insert 到「第一个活着的 actor 之前」——即所有尸体排在最前面先画。
        // 注意这只能保证**同一行内**尸体先画；跨行遮挡靠 MapActor 在行循环之后
        // 把「自己」再画一遍（原版 PlayScn.pas:1361）来保证。
        const entities = [];
        const corpses = [];
        const tBuild = performance.now();
        for (const e of this.entities.values()) {
            // 尸体不该有任何动作：攻击/移动消息的延迟回调可能把 _action 改成
            // struck / walk，随后被下面的归一逻辑切成 stand（「死了又站起来」）。
            // 非玩家尸体一律强制定格静止帧（原版 SM_DEATH 定格 ActDie 末帧）——
            // 但正在播死亡动画（die + _dieUntil 未到期，如稻草人火焰爆炸）要放过，
            // 否则刚在 death 消息里设的 die 会被这里立刻掐掉，火焰从不显示。
            if (e._corpse && e.type !== 'player' && e._action !== 'death'
                    && !(e._action === 'die' && e._dieUntil && now < e._dieUntil)) {
                e._action = 'death';
                e._dieUntil = 0;
            }
            // 死亡动画播完后切到 ActDeath 静止帧，并保持到挖完/过期
            if (e._corpse && e._dieUntil && now >= e._dieUntil) {
                e._action = 'death';
                e._dieUntil = 0;
            }
            // 移动停止超时回站立（所有实体：连续移动动画循环，停止后归位 stand）。
            // item 5：余量跟该实体本步插值时长走——远端玩家跑一步 360ms，
            // 固定 600ms 只留 240ms 网络容差，丢包/抖动一步就误切站姿再切回，
            // 看起来「有时看着不动」。改 步长+260ms。
            const stillScrolling = (e.id === this.self.id) && selfCatchingUp;
            const stopTimeout = (e._stepDur || WALK_INTERVAL) + 260;
            if (!stillScrolling && (e._action === 'walk' || e._action === 'run')
                && (now - (e._lastMoveAt || 0)) > stopTimeout) {
                e._action = 'stand';
            }
            // 挂起的原地动作/转向：画面站定（或超时）后补播（§126，含 §114 施法排队）
            if (e._pendingAct) this._flushPendingAction(e, now);
            // digup/alive 动作到期：归位 stand，并按现有 move 路径衔接缓存的
            // 最新一条（原版 Actor.pas:1622 动作结束后才消费下一条消息）
            if (e._actionUntil && now >= e._actionUntil) {
                e._actionUntil = 0;
                if (e._action === 'digup' || e._action === 'alive') {
                    e._action = 'stand';
                    e._actionAt = now;
                }
                const pm = e._pendingMove;
                if (pm) {
                    e._pendingMove = null;
                    const m = { type: 'move', id: e.id, x: pm.x, y: pm.y };
                    if (pm.dir != null) m.dir = pm.dir;
                    if (pm.run) m.run = true;
                    if (pm.rush) m.rush = true;
                    this.onMessage('move', m);
                }
            }
            // 攻击/施法/受击/挖肉动作播放完回站立（动作完成，解除 _isIdle 锁定，可进行下一次攻击/施法）
            const animMs = e._action === 'sitdown' ? SITDOWN_ANIM_MS
                : (e._action === 'spell' ? SPELL_ANIM_MS
                   : (e._action === 'heavyHit' ? HEAVY_ANIM_MS : ATTACK_ANIM_MS));
            if ((e._action === 'attack' || e._action === 'heavyHit'
                 || e._action === 'spell' || e._action === 'struck'
                 || e._action === 'sitdown')
                && (now - (e._actionAt || 0)) > animMs) {
                e._action = 'stand';
            }
            const sp = this._sprite(e);
            const isSelf = e.id === this.self.id;
            let ox = 0, oy = 0;
            if (isSelf) {
                // self 走动画偏移：从逻辑格滑向过渡位置 _viewX（地图反向偏移共用 _viewX）
                ox = (this._viewX - e.x) * 48;
                oy = (this._viewY - e.y) * 32;
            } else if (e._moveAt != null && e._fromX != null
                    && !e._corpse && e.alive !== false) {
                // 怪物/NPC 移动过渡：从旧格滑到新格（时长对齐 walk 动画周期）。
                // 尸体强制零偏移（death 已清插值字段，这里是兜底）
                const t = (now - e._moveAt) / (e._stepDur || MONSTER_MOVE_DUR);
                if (t < 1) {
                    ox = (e._fromX - e.x) * 48 * (1 - t);
                    oy = (e._fromY - e.y) * 32 * (1 - t);
                }
            }
            const snap = {
                x: e.x, y: e.y,   // 逻辑位置（遮挡排序用）
                offsetX: ox, offsetY: oy,
                // 尸体不显示名字/血条（原版 DrawScrn.pas:306 `not m_boDeath`）
                name: e._corpse ? '' : e.name, isSelf,
                level: e.level,                      // 怪物名字带 Lv 等级（用户 2026-11-18）
                hp: e.hp, maxHp: e._corpse ? 0 : e.maxHp, type: e.type,
                dead: !!e._corpse,
                // 悬停目标（原版 g_FocusCret / g_MagicTarget）只让 sprite 变亮，不画框；
                // 点击锁定的 castTarget（原版 g_TargetCret）在原版没有任何视觉标记。
                isFocus: this.magicTarget != null && e.id === this.magicTarget.id,
                alpha: e._hidden ? 0.5 : undefined,   // 隐身半透明
                poison: !!e._poison,                  // 红毒（掉血）绿色调
                poisonArmor: !!e._poisonArmor,        // 绿毒（减防）红色调
                nameColor: e.nameColor,               // 服务端下发的调色板索引（玩家关系色/分类色/宠物等级色）
                masterId: e.masterId,                 // 区分宝宝（增强模式血条绿描边用）
                openHealth: e.openHealth,             // 心灵启示临时血条（当前风格；修既有未传快照缺陷）
                elite: !!e.elite,                     // 绿圈精英标记（2026-11-29 口径：绿圈+绿名，无前缀）
                rare: !!e.rare,                       // 0版精英标记（服务端按名字表下发，脚下金色光环）
                boss: !!e.boss,                       // Boss 标记（服务端下发，脚下红圈，用户 2026-11-29）
                // 头顶说话气泡（原版 TActor.Say，DrawScrn.pas:331-352）：4 秒内显示
                say: (e._sayUntil && now < e._sayUntil) ? e._sayText : null,
                // 原版 m_nLight / m_nChrLight（ObjBase.pas:3387、SM_LOGON 的
                // Hibyte(cdir)）：服务端按 U_RIGHTHAND 蜡烛/火把下发 3，否则 1；
                // NPC 是 TNormNpc.m_nLight=2。供 m_LightMap 收集多光源。
                light: e.light != null ? e.light : (isSelf ? 1 : 0),
                // 光源跟随精灵的像素位移（原版 AddLight 带 m_nShiftX/Y）：
                // 镜头匀速追赶时（托管跑路最明显）逻辑格和画出来的角色会差
                // 好几格，光圈必须落在画出来的位置而不是逻辑格上。
                shiftX: ox, shiftY: oy,
            // 沃玛系尸体绘制行下移一行（原版 m_nDownDrawLevel，AxeMon.pas:444-446：
            // TSkeletonOma.GetDefaultFrame 对 m_wAppearance in [30..34,151] 设 1，
            // TScorpionMon→TCatMon→TSkeletonOma 继承）。行循环里 j = Ry-Level 就画、
            // 屏幕位置不变 → 本行（Ry）的掉落物/角色反而画在尸体之上。
            // 其余怪 Level=0：同行尸体盖住物品是原版行为，不改。
            drawRow: ((e._corpse || e._action === 'die')
                      && (e.appr === 151 || (e.appr >= 30 && e.appr <= 34)))
                ? e.y - 1 : undefined,
            layers: sp.getLayers(now),
        };
        (e._corpse || e._action === 'die' ? corpses : entities).push(snap);
        }
        entities.unshift(...corpses);
        perf.add('build', performance.now() - tBuild);
        // 原版 PlayScn.pas:1398-1411：魔法特效 TMagicEff.Light 与场景事件
        // TClEvent.m_nLight（火墙/火堆/神圣战甲术）也要 AddLight，施法瞬间
        // 周围会跟着亮一下。每帧从当前特效列表重建，复用同一个数组。
        const lights = this.mapActor.extraLights;
        lights.length = 0;
        for (const fx of this.effects) {
            if (fx.x == null || fx.y == null) continue;
            const lit = fx.kind === 'ground' || fx.kind === 'elfFire'
                || fx.kind === 'hit' || fx.kind === 'fly'
                || fx.kind === 'firegun' || fx.kind === 'beam';
            if (lit) lights.push({ x: fx.x, y: fx.y, level: 1 });
        }
        // 地面场景事件（原版 TClEvent）：目前只有僵尸出土留下的洞口/土堆
        // （mon6 420+dir）。它们在行循环里画在角色之下，所以必须交给 MapActor
        // 按行调度，不能留在 _renderEffects 的整帧末尾特效层。
        const groundEvents = this._groundEvents || (this._groundEvents = []);
        groundEvents.length = 0;
        for (const fx of this.effects) {
            if (fx.kind === 'digDust' || fx.kind === 'pileStones') groundEvents.push(fx);
        }
        // 掉落物交给 MapActor 按行调度，才能被同格/下一行的角色、树木、建筑正确遮挡
        let tPhase = performance.now();
        this.mapActor.render(ctx, vcx, vcy, entities, shiftX, shiftY,
            (c, g, sx, sy, slot) => this._drawGroundItem(c, g, sx, sy, slot),
            this.groundItems,
            (c, ev, sx, sy) => this._drawGroundEvent(c, ev, sx, sy),
            groundEvents);
        perf.add('map', performance.now() - tPhase);
        tPhase = performance.now();
        this._renderEffects(ctx, vcx, vcy, shiftX, shiftY);
        perf.add('fx', performance.now() - tPhase);
        // 原版 PlayScn.pas:1471-1481：死亡时 g_boViewFog := FALSE，跳过
        // ApplyLightMap/DrawFog，改在 ObjSurface 上画 ceGrayScale 黑白画面。
        // 这里只对离屏 back buffer 生效；DOM HUD / 小地图属于之后的 DrawScrn，
        // 与原版一样保持彩色。
        if (this._selfDead) this._drawDeathGray(ctx);
        tPhase = performance.now();
        this._renderHud();
        this._renderMiniMap();
        this._renderBigMap();   // 大地图打开时逐帧刷新自己/怪物位置
        perf.add('hud', performance.now() - tPhase);
    }

    /**
     * 原版 PlayScn.pas:1476 的 ``g_DeathColorEffect = ceGrayScale``：
     * 死亡后把整张 ObjSurface 的调色板映射成灰度。canvas 2d 没有 8 位
     * 调色板，用一次 ``filter='grayscale(1)'`` 的自身重绘等价实现（GPU 合成，
     * 比逐帧 getImageData 快得多）；不支持 filter 的浏览器退化成灰纱覆盖。
     * 死亡提示条画在最上层，告诉玩家怎么复活——原版靠 Alt-X 退出角色，
     * 这里统一走系统菜单「返回角色选择」。
     */
    _drawDeathGray(ctx) {
        const cv = ctx.canvas;
        if (cv) {
            ctx.save();
            if ('filter' in ctx) {
                ctx.filter = 'grayscale(1) brightness(0.72)';
                ctx.globalCompositeOperation = 'copy';
                ctx.drawImage(cv, 0, 0);
            } else {
                ctx.fillStyle = 'rgba(120,120,120,0.55)';
                ctx.fillRect(0, 0, SCREEN_WIDTH, MAPSURFACEHEIGHT);
            }
            ctx.restore();
        }
        ctx.save();
        ctx.fillStyle = 'rgba(0,0,0,0.78)';
        ctx.fillRect(0, 186, SCREEN_WIDTH, 62);
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        ctx.font = 'bold 20px SimSun,serif';
        ctx.fillStyle = '#e8d9b0';
        ctx.fillText('你 已 死 亡', SCREEN_WIDTH / 2, 194);
        ctx.font = '13px SimSun,serif';
        ctx.fillStyle = '#c8b98e';
        ctx.fillText('按 Esc →「返回角色选择」，重新登录即可在出生点复活',
                     SCREEN_WIDTH / 2, 221);
        ctx.restore();
    }

    // 实体精灵缓存（entityAdd 替换对象后重建）
    _sprite(e) {
        let sp = this.sprites.get(e.id);
        if (!sp || sp.entity !== e) {
            sp = new ActorSprite(e);
            this.sprites.set(e.id, sp);
        }
        return sp;
    }

    // ---- 技能特效渲染系统（飞行/命中/地面火墙 + 伤害飘字）----

    // 16 方向（对齐原版 GetFlyDirection16）：0上 4右 8下 12左，用于疾光电影等射线型特效选帧
    _dir16From(sx, sy, tx, ty) {
        const fx = tx - sx, fy = ty - sy;
        if (fx === 0) return fy < 0 ? 0 : 8;
        if (fy === 0) return fx < 0 ? 12 : 4;
        if (fx > 0 && fy < 0) {
            if (-fy > fx * 4) return 0;
            if (-fy > fx * 1.4) return 1;
            if (-fy > fx / 1.9) return 2;
            if (-fy > fx / 4) return 3;
            return 4;
        }
        if (fx > 0 && fy > 0) {
            if (fy > fx * 4) return 8;
            if (fy > fx * 1.4) return 7;
            if (fy > fx / 1.9) return 6;
            if (fy > fx / 4) return 5;
            return 4;
        }
        if (fx < 0 && fy > 0) {
            if (fy > -fx * 4) return 8;
            if (fy > -fx * 1.4) return 9;
            if (fy > -fx / 1.9) return 10;
            if (fy > -fx / 4) return 11;
            return 12;
        }
        if (-fy > -fx * 4) return 0;
        if (-fy > -fx * 1.4) return 15;
        if (-fy > -fx / 1.9) return 14;
        if (-fy > -fx / 4) return 13;
        return 12;
    }

    _spawnFx(fx) {
        fx.startAt = Date.now();
        this.effects.push(fx);
    }

    _spawnLevelupFx() {
        // 原版 DrawEffectHum(8)（ClMain.pas:6730-6733）：NewMagic(self, -1, 999,
        // mtExplosion) + s_meltstone。magnumb=999 的分支（PlayScn.pas:1538-1546）
        // 用【人物选择场景】解除石化的光特效：ImgLib=g_WChrSelImages、
        // MagExplosionBase=4、ExplosionFrame=14、NextFrameTime=80。
        // 原版绘制坐标 g_MySelf.m_nTargetX+260 / m_nTargetY-55 依赖投掷目标
        // 残留值（未投掷恒 0，特效落在屏幕左上），这里按「光效图底部 = 角色
        // 脚底」绘制（见 _renderEffects 的 levelup 分支，依据选角场景同左上覆盖）。
        if (!this.self) return;
        // 连升两级 / stats 重复回包时不叠加第二份 lighter 光效（会过曝+闪），
        // 直接把正在播的那一份重置重播。
        const cur = this.effects.find(f => f.kind === 'levelup');
        if (cur) {
            cur.startAt = Date.now();
            cur.x = this.self.x;
            cur.y = this.self.y;
            return;
        }
        this._spawnFx({ kind: 'levelup', x: this.self.x, y: this.self.y });
    }

    _spawnDamageNumber(x, y, damage, magicId, color) {
        const sx = this.mapActor.screenX(x);
        const sy = this.mapActor.screenY(y);
        this.damageNumbers.push({
            x: sx + 24, y: sy,
            text: String(damage),
            color: color || (magicId ? '#5ad2ff' : '#ffffff'),   // 魔法伤害蓝、物理白；MISS 红由调用方传入
            startAt: Date.now(),
        });
    }

    /**
     * 预取升级光效 chrsel[4..17]（MagExplosionBase=4 / ExplosionFrame=14）。
     * 与 boot.mjs 的登录阶段后台预热不同：这里在进游戏后发，不会被
     * cancelWarm / abortPending 掐断。force 只重发仍为 null 的帧。
     */
    _prefetchLevelupFx(force = false) {
        const lib = getLib('chrsel');
        if (!lib) return;
        for (let f = 0; f < 14; f++) {
            const idx = 4 + f;
            const key = 'chrsel/' + idx;
            if (this._fxCache.get(key)) continue;      // 已就绪，不覆盖
            if (!force && this._fxCache.has(key)) continue;
            this._fxCache.set(key, null);               // 占位，防止重复请求
            lib.getTexture(idx)
                .then(t => { if (t) this._fxCache.set(key, t); })
                .catch(() => {});
        }
    }

    /**
     * 取特效帧贴图。WIL getTexture 异步，首帧只能写 null 占位；序列特效
     * (total>1) 当前帧未就绪时借用最近的已加载帧，避免整帧空白导致闪烁。
     */
    _fxTexture(fxDef, frame, total = 0) {
        const idx = fxDef.base + frame;
        const key = fxDef.lib + '/' + idx;
        const tex = this._fxCache.get(key);
        if (tex) return tex;
        if (!this._fxCache.has(key)) {
            this._fxCache.set(key, null);
            const lib = getLib(fxDef.lib);
            if (lib) {
                lib.getTexture(idx)
                    .then(t => { if (t) this._fxCache.set(key, t); })
                    .catch(() => {});
            }
        }
        if (total > 1) {
            for (let d = 1; d < total; d++) {
                for (const f of [frame - d, frame + d]) {
                    if (f < 0 || f >= total) continue;
                    const near = this._fxCache.get(fxDef.lib + '/' + (fxDef.base + f));
                    if (near) return near;
                }
            }
        }
        return null;
    }

    _drawFx(ctx, def, frame, gx, gy, ox = 0, oy = 0) {
        const tex = this._fxTexture(def, frame);
        if (!tex) return;
        const sx = this.mapActor.screenX(gx) + ox;
        const sy = this.mapActor.screenY(gy) + oy;
        // 原版 DrawBlend：lighter 光效混合 + 帧锚点 px/py 以格子中心为基准
        ctx.save();
        ctx.globalCompositeOperation = 'lighter';
        ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
        ctx.restore();
    }

    _renderEffects(ctx, vcx, vcy, shiftX, shiftY) {
        if (!this.self) return;
        const now = Date.now();
        // 魔法盾：护盾泡泡（magic 3880 起：前 10 帧成形动画播放一次，之后循环最后 2 帧泡泡，跟随实体偏移）
        for (const e of this.entities.values()) {
            if (!e._shield) continue;
            const def = FX_FRAMES.shield;
            const ft = def.ft || 100;
            const elapsed = now - (e._shieldAt || now);
            const formFrames = 10;   // 成形动画帧数（3880-3889）
            let frame;
            if (elapsed < formFrames * ft) {
                frame = Math.floor(elapsed / ft);                    // 成形动画
            } else {
                frame = formFrames + Math.floor((elapsed - formFrames * ft) / ft) % 2;   // 泡泡循环（3890-3891）
            }
            // 跟随实体偏移（self 走动画 / 怪物移动过渡）
            let ox = 0, oy = 0;
            if (e.id === this.self.id) {
                ox = (this._viewX - e.x) * 48;
                oy = (this._viewY - e.y) * 32;
            } else if (e._moveAt != null && e._fromX != null) {
                const t = (now - e._moveAt) / (e._stepDur || MONSTER_MOVE_DUR);
                if (t < 1) {
                    ox = (e._fromX - e.x) * 48 * (1 - t);
                    oy = (e._fromY - e.y) * 32 * (1 - t);
                }
            }
            this._drawFx(ctx, def, frame, e.x, e.y, ox, oy);
        }
        // 困魔咒：定身期间循环播放末尾几帧（钉子效果，把怪物钉在原地；完整展开动画由 spellCast 的 hit 播放）
        for (const e of this.entities.values()) {
            if (!e._paralyzed) continue;
            const def = FX_FRAMES.holyCurtain;
            const ft = def.ft || 80;
            const elapsed = now - (e._paralyzedAt || now);
            const formFrames = def.frames;            // 完整展开动画 20 帧
            if (elapsed < formFrames * ft) continue;  // 展开动画播放中（hit 特效负责），避免重复
            const loopStart = formFrames - 4;         // 末尾 4 帧（1396-1399）循环
            const frame = loopStart + Math.floor((elapsed - formFrames * ft) / ft) % 4;
            // 跟随实体偏移（self 走动画 / 怪物移动过渡）
            let ox = 0, oy = 0;
            if (e.id === this.self.id) {
                ox = (this._viewX - e.x) * 48;
                oy = (this._viewY - e.y) * 32;
            } else if (e._moveAt != null && e._fromX != null) {
                const t = (now - e._moveAt) / (e._stepDur || MONSTER_MOVE_DUR);
                if (t < 1) {
                    ox = (e._fromX - e.x) * 48 * (1 - t);
                    oy = (e._fromY - e.y) * 32 * (1 - t);
                }
            }
            this._drawFx(ctx, def, frame, e.x, e.y, ox, oy);
        }
        // 战士打击光效（攻杀/刺杀/半月/烈火）：叠加在攻击者身上，帧 = HitEffectBase + Dir*10 + 相对帧
        // 相对帧随攻击动画推进（原版 currentframe-startframe，ActHit 6 帧 × 85ms）
        for (const e of this.entities.values()) {
            if (!e._swordHit) continue;
            const def = SWORD_HIT_FX[e._swordHit];
            if (!def) continue;
            const elapsed = now - (e._swordHitAt || now);
            const ft = 85;   // 与攻击动画帧时一致（HA.hit ftime）
            const frames = 6;
            if (elapsed >= frames * ft) { e._swordHit = 0; continue; }
            const rel = Math.floor(elapsed / ft);
            const frame = def.base + (e.dir || 0) * def.dirStride + rel;
            let ox = 0, oy = 0;
            if (e.id === this.self.id) {
                ox = (this._viewX - e.x) * 48;
                oy = (this._viewY - e.y) * 32;
            } else if (e._moveAt != null && e._fromX != null) {
                const t = (now - e._moveAt) / (e._stepDur || MONSTER_MOVE_DUR);
                if (t < 1) {
                    ox = (e._fromX - e.x) * 48 * (1 - t);
                    oy = (e._fromY - e.y) * 32 * (1 - t);
                }
            }
            const tex = this._fxTexture({ lib: 'magic', base: frame }, 0);
            if (tex) {
                const sx = this.mapActor.screenX(e.x) + ox;
                const sy = this.mapActor.screenY(e.y) + oy;
                ctx.save();
                ctx.globalCompositeOperation = 'lighter';
                ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
                ctx.restore();
            }
        }
        const survivors = [];
        for (const fx of this.effects) {
            const elapsed = now - fx.startAt;
            if (fx.kind === 'ground') {
                // 火墙地面火焰：烧满时限（原版 TFireBurnEvent/ET_FIRE 不因被踩而消失，踩踏伤害由服务端 tick 处理）
                const def = FX_FRAMES[fx.fx];
                if (elapsed > (fx.dur || 8000)) continue;   // 持续到时限
                this._drawFx(ctx, def, Math.floor(elapsed / (def.ft || 40)) % def.frames, fx.x, fx.y);
                survivors.push(fx);
            } else if (fx.kind === 'elfFire') {
                // 神兽吐火火焰：mon18 820+10*Dir+1 起 5 帧（原版 TWarriorElfMonster.RunFrameAction）
                const def = FX_FRAMES.elfFire;
                const ft = def.ft || 100;
                const rel = Math.floor(elapsed / ft) % def.frames;
                this._drawFx(ctx, def, 1 + (fx.dir || 0) * 10 + rel, fx.x, fx.y);
                if (elapsed < def.frames * ft) survivors.push(fx);
            } else if (fx.kind === 'heartSpike') {
                // 赤月恶魔地刺：mon14 410 起 6 帧×120ms。原版 TNormalDrawEffect
                // BoBlending=FALSE（ClMain.pas:2188 传参）→ 普通混合，不是
                // lighter 光效；固定在地刺爆出的格子（FlyX/FlyY=目标坐标）。
                const def = FX_FRAMES.heartSpike;
                const rel = Math.floor(elapsed / (def.ft || 120));
                if (rel >= def.frames) continue;   // 一次性播放
                const tex = this._fxTexture(def, rel);
                if (tex) {
                    const sx = this.mapActor.screenX(fx.x);
                    const sy = this.mapActor.screenY(fx.y);
                    ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
                }
                survivors.push(fx);
            } else if (fx.kind === 'digFrag') {
                // 挖矿碎石飞溅：Effect.wil 8*Dir+3..5，3 帧×80ms，
                // 原版 TMapEffect 的 boBlend=FALSE → 普通混合，不是 lighter。
                const def = FX_FRAMES.digFrag;
                const rel = Math.floor(elapsed / (def.ft || 80));
                if (rel >= def.frames) continue;
                const tex = this._fxTexture(def, (fx.dir || 0) * 8 + 3 + rel);
                if (tex) {
                    const sx = this.mapActor.screenX(fx.x);
                    const sy = this.mapActor.screenY(fx.y);
                    ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
                }
                survivors.push(fx);
            } else if (fx.kind === 'digDust') {
                // 僵尸出土洞口/土堆：不在这一层画——原版它在行循环里属于地面事件
                // （PlayScn.pas:1259-1266，角色画在它上面），绘制由 MapActor 按行
                // 调度到 _drawGroundEvent。这里只负责保活（服务端事件 5 分钟超时，
                // ObjMon.pas:1213 TEvent.Create(..., 5*60*1000)）。
                if (elapsed < 300000) survivors.push(fx);
            } else if (fx.kind === 'pileStones') {
                // 碎石堆也是地面事件（交给 MapActor 按行画在角色之下），
                // 这里只保活 5 分钟；重复命中在 onMessage 里刷新 startAt/level。
                if (elapsed < 300000) survivors.push(fx);
            } else if (fx.kind === 'digFrag') {
                // 一次性碎石飞溅，3 帧×80ms（原版 TMapEffect frame=3）。
                if (elapsed < 3 * 80) survivors.push(fx);
            } else if (fx.kind === 'fly') {
                const def = FX_FRAMES[fx.fx];
                const dist = Math.max(1, Math.abs(fx.x - fx.sx) + Math.abs(fx.y - fx.sy));
                const dur = dist * 55;   // 飞行时长（每格 55ms）
                const p = Math.min(1, elapsed / dur);
                const cx = fx.sx + (fx.x - fx.sx) * p;
                const cy = fx.sy + (fx.y - fx.sy) * p;
                // 灵魂火符等有方向帧：帧 = base + Dir16*10 + 相对帧（对齐 TExploBujaukEffect.DrawEff）
                const dirOffset = def.dirStride ? (fx.dir16 || 0) * def.dirStride : 0;
                this._drawFx(ctx, def, dirOffset + Math.floor(elapsed / (def.ft || 80)) % def.frames, cx, cy);
                if (p >= 1) {
                    if (fx.hit) {
                        this._spawnFx({ kind: 'hit', fx: fx.hit, x: fx.x, y: fx.y });
                        // 弹道命中瞬间播爆炸音（原版 magiceff.pas:822/1369
                        // PlaySound(m_nMagicExplosionSound)）；撞墙 blocked 时 fx.hit 为空不播。
                        if (fx.magicId != null) sound.magicExplode(fx.magicId);
                    }
                    continue;   // 飞行结束，转为命中
                }
                survivors.push(fx);
            } else if (fx.kind === 'flyAxe') {
                // 远程怪飞矢（箭矢/飞斧）：普通混合（非光效），从攻击者飞向目标，时长对齐服务端延迟
                const def = FX_FRAMES.flyAxe;
                const dist = Math.max(1, Math.abs(fx.x - fx.sx) + Math.abs(fx.y - fx.sy));
                const dur = 600 + dist * 50;   // 对齐原版 SendDelayMsg(600 + Max(dx,dy)*50)
                const p = Math.min(1, elapsed / dur);
                const cx = fx.sx + (fx.x - fx.sx) * p;
                const cy = fx.sy + (fx.y - fx.sy) * p;
                const frame = (fx.dir16 || 0) * (def.dirStride || 10);   // 帧 = 2609 + Dir16*10
                const tex = this._fxTexture(def, frame);
                if (tex) {
                    const sx = this.mapActor.screenX(cx);
                    const sy = this.mapActor.screenY(cy);
                    ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
                }
                if (p >= 1) continue;   // 箭矢到达，伤害由服务端延迟 attack 结算
                survivors.push(fx);
            } else if (fx.kind === 'beam') {
                // 疾光电影：闪电射线，在施法者位置沿方向播放（base 已含 Dir16*10 偏移）
                const frame = Math.floor(elapsed / (fx.ft || 80));
                if (frame >= fx.frames) continue;
                const tex = this._fxTexture({ lib: fx.lib, base: fx.base }, frame);
                if (tex) {
                    const sx = this.mapActor.screenX(fx.sx);
                    const sy = this.mapActor.screenY(fx.sy);
                    ctx.save();
                    ctx.globalCompositeOperation = 'lighter';
                    ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
                    ctx.restore();
                }
                survivors.push(fx);
            } else if (fx.kind === 'firegun') {
                // 地狱火：火焰团从施法者向目标喷射（原版 TFireGunEffect，6 团火焰沿线分布，头小尾大）
                const def = FX_FRAMES[fx.fx];
                const dist = Math.max(1, Math.abs(fx.x - fx.sx) + Math.abs(fx.y - fx.sy));
                const dur = dist * 60;   // 火焰喷射时长（每格 60ms）
                const p = Math.min(1, elapsed / dur);
                const hx = fx.sx + (fx.x - fx.sx) * p;   // 火焰头
                const hy = fx.sy + (fx.y - fx.sy) * p;
                const segX = (fx.x - fx.sx) / 5;
                const segY = (fx.y - fx.sy) / 5;
                for (let i = 0; i < 6; i++) {
                    const nx = hx - segX * i;   // i=0 火焰头，i=5 尾焰（沿反方向往回）
                    const ny = hy - segY * i;
                    const tex = this._fxTexture({ lib: def.lib, base: def.base }, i);   // 帧 930+i
                    if (tex) {
                        const sx = this.mapActor.screenX(nx);
                        const sy = this.mapActor.screenY(ny);
                        ctx.save();
                        ctx.globalCompositeOperation = 'lighter';
                        ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
                        ctx.restore();
                    }
                }
                if (p >= 1) continue;   // 火焰到达目标，熄灭
                survivors.push(fx);
            } else if (fx.kind === 'levelup') {
                // 升级光效：chrsel 帧 4 起 14 帧 × 80ms（原版 MagExplosionBase=4 /
                // ExplosionFrame=14 / NextFrameTime=80，PlayScn.pas:1540-1545）。
                // 定位依据：这批图 292×350，在选角场景（IntroScn.pas:1485-1541）
                // 与 300×360 的人物立绘几乎同左上覆盖（ex-bx=19 / ey-by=6），
                // 光柱下端与扇形底部正好落在立绘里人物的头顶/脚底。原版 999
                // 分支把 g_MySelf.m_nTargetX+260 / m_nTargetY-55（投掷目标格的
                // 残留值，未投掷恒 0）当屏幕坐标用，特效会飞到屏幕左上，是坏实现。
                // 这里按「图片底部 = 角色脚底」对齐、水平以角色格中心居中；
                // WIL 自带锚点 px/py=7/-44 是选角场景的占位值，不套用。
                // **跟随角色**：原版 NewMagic(g_MySelf,...)（ClMain.pas:6733）特效
                // 绑 MagOwner，每帧按 owner 当前坐标画——托管跑路时特效跟着人走。
                const ft = 80;
                const frames = 14;
                const rel = Math.floor(elapsed / ft);
                if (rel >= frames) continue;   // 一次性播放完移除
                const tex = this._fxTexture({ lib: 'chrsel', base: 4 }, rel, frames);
                if (tex && this.self) {
                    const sx = this.mapActor.screenX(this.self.x) + 24 - tex.width / 2;
                    const sy = this.mapActor.screenY(this.self.y) + 16 - tex.height;
                    ctx.save();
                    ctx.globalCompositeOperation = 'lighter';   // 原版 DrawBlend
                    ctx.drawImage(tex.canvas, sx, sy);
                    ctx.restore();
                }
                survivors.push(fx);
            } else {
                // hit：一次性播放
                const def = FX_FRAMES[fx.fx];
                const frame = Math.floor(elapsed / (def.ft || 80));
                if (frame >= def.frames) continue;   // 播放完移除
                // 诱惑之光跟随目标（原版 magiceff.pas:803-815 每帧读
                // TargetActor.m_nRx/m_nRy + m_nShiftX/m_nShiftY 含行走亚格偏移；
                // PlayScn.pas:1459-1466 magnumb=18(诱惑) 绑 TargetActor）。
                // 仅 magicId===20 跟随；目标不存在/已删则回退创建时固定点。
                let fxOx = 0, fxOy = 0;
                const tgt = (fx.magicId === 20 && fx.targetId != null)
                    ? this.entities.get(fx.targetId) : null;
                if (tgt) {
                    fx.x = tgt.x; fx.y = tgt.y;
                    if (tgt._corpse || tgt.alive === false) {
                        fxOx = 0; fxOy = 0;   // 尸体零偏移
                    } else if (tgt.id === this.self?.id) {
                        fxOx = (this._viewX - tgt.x) * 48;
                        fxOy = (this._viewY - tgt.y) * 32;
                    } else if (tgt._moveAt != null && tgt._fromX != null) {
                        const t = (now - tgt._moveAt) / (tgt._stepDur || MONSTER_MOVE_DUR);
                        if (t < 1) {
                            fxOx = (tgt._fromX - tgt.x) * 48 * (1 - t);
                            fxOy = (tgt._fromY - tgt.y) * 32 * (1 - t);
                        }
                    }
                }
                this._drawFx(ctx, def, frame, fx.x, fx.y, fxOx, fxOy);
                survivors.push(fx);
            }
        }
        this.effects = survivors;

        // 伤害飘字（上飘 30px，800ms 淡出）
        const nums = [];
        for (const d of this.damageNumbers) {
            const p = (now - d.startAt) / 800;
            if (p >= 1) continue;
            const ty = d.y - p * 30;
            ctx.save();
            ctx.globalAlpha = 1 - p;
            ctx.font = 'bold 13px SimSun,serif';
            ctx.textAlign = 'center';
            ctx.fillStyle = d.color;
            ctx.strokeStyle = '#000';
            ctx.lineWidth = 3;
            ctx.strokeText(d.text, d.x, ty);
            ctx.fillText(d.text, d.x, ty);
            ctx.restore();
            nums.push(d);
        }
        this.damageNumbers = nums;
    }

    /**
     * 单个地面场景事件（原版 TClEvent.DrawEvent，clEvent.pas:87-92）。
     * 由 MapActor 在行循环里按 `ev.y` 调度：同一行地砖/大对象之后、掉落物与
     * 角色之前，因此角色站上去会盖住它（与地面/尸体同层）。
     * 锚点 = 格子左上角 + 图自带 px/py（原版 `Draw(ax + m_nPx, ay + m_nPy)`）。
     */
    _drawGroundEvent(ctx, ev, sx, sy) {
        if (ev.kind === 'digDust') {
            // 僵尸出土留下的洞口/土堆：mon6 ZOMBIDIGUPDUSTBASE=420+dir 单帧
            // （clEvent.pas:105）。原版 m_boBlend 默认 FALSE → 普通混合，不是光效。
            const tex = this._fxTexture({ lib: 'mon6', base: 420 }, ev.dir || 0);
            if (tex) ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
        } else if (ev.kind === 'pileStones') {
            // 挖矿碎石堆：Effect.wil STONEFRAGMENTBASE=64 + (EventParam-1)，
            // clEvent.pas:96-101，单帧、普通混合，等级 1~5 越挖越高。
            const tex = this._fxTexture({ lib: 'effect', base: 64 },
                                        Math.max(0, Math.min(4, (ev.level || 1) - 1)));
            if (tex) ctx.drawImage(tex.canvas, sx + (tex.px || 0), sy + (tex.py || 0));
        }
    }

    // 单个地面物品（原版 PlayScn.pas 的 `for j` 行循环里绘制 DropedItemList）。
    // 锚点 = 格中心：`ix + HALFX - Width/2`、`iy + HALFY - Height/2`
    // （HALFX=24 / HALFY=16，Grobal2.pas）。sx/sy 由 MapActor 按行传入。
    _drawGroundItem(ctx, g, sx, sy, slot = 0) {
        if (!this.self) return;
        // 原版把同格物品全叠在格中心；这里按同格序号做几像素的确定性错开，
        // 让「一格最多 5 件」的堆叠看得清（拾取判定仍按格，不受偏移影响）。
        const ox = slot ? ((slot % 3) - 1) * 7 : 0;
        const oy = slot ? (Math.floor(slot / 3) - 1) * 5 : 0;
        const looks = Number(g.looks);
        ctx.save();
        if (g.gold > 0) {
            // 金币堆：原版按数量分 5 档钱袋图标（M2Share.pas:3568 GetGoldShape，
            // <30→112 ≥30→113 ≥70→114 ≥300→115 ≥1000→116，DnItems 库）；
            // 服务端已在 itemDrop/groundItems 里下发 looks。取不到贴图时
            // 才退回黄色圆点占位。
            if (looks > 0 && this._drawDropTex(ctx, looks, sx + ox, sy + oy)) {
                // 已按钱袋图标绘制
            } else {
                ctx.fillStyle = '#fbbf24';
                ctx.beginPath();
                ctx.arc(sx + 24 + ox, sy + 16 + oy, 5, 0, Math.PI * 2);
                ctx.fill();
            }
        } else if (Number.isFinite(looks) && looks >= 0) {
            // 物品：DnItems[looks] 图标（原版掉落物贴图，PlayScn.pas:1074）。
            // **不能判 looks > 0**：技能书 StdMode4 的 Looks 在 DB 里就是 0
            // （和此前「仓库保管栏技能书没图标」同一类坑），原版照样取
            // WDnItem.Images[0]——DnItems.WIX 第 0 帧非空，画出来就是书。
            this._drawDropTex(ctx, Math.trunc(looks), sx + ox, sy + oy);
        }
        // 同格多件时只给第一件画名字，避免文字糊成一片
        if (g.name && slot === 0) {
            ctx.font = '11px SimSun,serif';
            ctx.textAlign = 'center';
            ctx.fillStyle = '#fff';
            ctx.fillText(g.name, sx + 24, sy + 6);
        }
        ctx.restore();
    }

    // 绘制掉落物物品图标（DnItems 库，异步加载 + 缓存）。
    // 返回 true = 已绘制；false = 贴图未就绪（调用方可画占位）。
    _drawDropTex(ctx, looks, sx, sy) {
        if (!this._dropTex) this._dropTex = new Map();
        if (!this._dropTexLoading) this._dropTexLoading = new Set();
        let tex = this._dropTex.get(looks);
        if (!tex) {
            if (!this._dropTexLoading.has(looks)) {
                this._dropTexLoading.add(looks);
                const lib = getLib('dnitems');
                if (!lib) {
                    // 资源索引还没到（首屏竞态）时别把 looks 永久钉在 loading 里，
                    // 否则之后纹理到了也永远不会重试——地面图标一直空白。
                    this._dropTexLoading.delete(looks);
                    return false;
                }
                lib.getTexture(looks).then((t) => {
                    if (t) this._dropTex.set(looks, t);
                    this._dropTexLoading.delete(looks);
                }).catch(() => this._dropTexLoading.delete(looks));
            }
            return false;
        }
        ctx.drawImage(tex.canvas, sx + (48 - tex.width) / 2, sy + (32 - tex.height) / 2);
        return true;
    }

    _renderHud() {
        if (!this.hudEl || !this.self) return;
        const p = this.self;
        // 地图名/坐标是纯 DOM 文本，单独更新，不参与 canvas 重绘判重
        // （以前把 x/y 放进 key，移动时每帧都会重绘血球 + 等级 → 反复清空 canvas）。
        if (this.mapNameEl) {
            const map = this.snapshot && this.snapshot.map ? this.snapshot.map : null;
            const title = (map && (map.title || map.name)) || '';
            const text = `${title} ${p.x}:${p.y}`.trim();
            if (this.mapNameEl.textContent !== text) this.mapNameEl.textContent = text;
        }
        // 只在数值变化时重绘 canvas
        const key = `${p.hp}/${p.maxHp}/${p.mp}/${p.maxMp}/${p.level}/${p.exp}/${p.maxExp}/${p.weight}/${p.maxWeight}`;
        if (this._hudKey === key) return;
        this._hudKey = key;
        this._renderVitals();
        this._renderLevelNumber();
        // 经验条 / 负重条（Prguse[7]，76px 满宽）
        if (this.expBarEl && p.maxExp > 0) {
            this.expBarEl.style.width = Math.max(0, Math.min(76, Math.round(76 * (p.exp || 0) / p.maxExp))) + 'px';
        }
        if (this.loadBarEl && p.maxWeight > 0) {
            this.loadBarEl.style.width = Math.max(0, Math.min(76, Math.round(76 * (p.weight || 0) / p.maxWeight))) + 'px';
        }
    }

    /**
     * 取 HUD 位图；没有就异步补拉一次并登记，拉到后强制重绘。
     *
     * 原版对每个 HUD 元素是「拿到图就画、没图就跳过」（`FState.pas:3813`
     * `d := g_WMainImages.Images[7]; if d <> nil then`），并没有「全部就绪才画」的总闸。
     * 之前用一个全局 `_hudTexReady` 同时卡住血球和等级数字：只要那一批 getTexture 里有
     * 一个没 settle（进图时 `scheduler.abortPending()` 会 abort 在飞请求），
     * 血球和等级就**永久空白**——用户反馈的「血球不准时 lv 也为空」就是这个。
     */
    _ensureHudTex(lib, idx) {
        const tex = lib.textures.get(idx);
        if (tex) return tex;
        const missing = this._hudMissing || (this._hudMissing = new Set());
        if (missing.has(idx)) return null;
        missing.add(idx);
        const again = () => { missing.delete(idx); this._hudKey = null; };
        lib.getTexture(idx).then(() => { again(); this._renderHud(); })
            .catch(() => setTimeout(() => { again(); this._renderHud(); }, 1000));
        return null;
    }

    /** 血球/魔法球：Prguse[4]（HP 左半 + MP 右半，各按比例纵向裁切）；
     *  武士且 lv<26 用 Prguse[5] 容器 + Prguse[6] 红色液体（对齐 FState.pas:3249-3280）。
     *  纹理已在 _buildHud 预取到 WIL.textures，这里全程同步：clearRect 与 drawImage
     *  在同一个调用栈完成，浏览器不可能把「清空后的空白」单独呈现出来。 */
    _renderVitals() {
        const p = this.self;
        if (!p || !this.vitalsCanvas) return;
        const lib = getLib('prguse');
        if (!lib) return;
        const ctx = this.vitalsCanvas.getContext('2d');
        ctx.clearRect(0, 0, this.vitalsCanvas.width, this.vitalsCanvas.height);
        if (p.job === 0 && p.level < 26) {
            const base = this._ensureHudTex(lib, 5);
            const liquid = this._ensureHudTex(lib, 6);
            if (base) ctx.drawImage(base.canvas, 0, 0);
            if (liquid) {
                const h = liquid.canvas.height;
                const top = Math.round(h / Math.max(1, p.maxHp) * (p.maxHp - p.hp));
                if (top < h) {
                    ctx.drawImage(liquid.canvas, 0, top, liquid.canvas.width, h - top, 0, top, liquid.canvas.width, h - top);
                }
            }
        } else {
            const d = this._ensureHudTex(lib, 4);
            if (d) {
                const w = d.canvas.width;
                const h = d.canvas.height;
                const half = w >> 1;
                const hpTop = Math.round(h / Math.max(1, p.maxHp) * (p.maxHp - p.hp));
                if (hpTop < h) ctx.drawImage(d.canvas, 0, hpTop, half - 1, h - hpTop, 0, hpTop, half - 1, h - hpTop);
                const mpTop = Math.round(h / Math.max(1, p.maxMp) * (p.maxMp - p.mp));
                if (mpTop < h) {
                    ctx.drawImage(d.canvas, half + 1, mpTop, w - half - 1, h - mpTop, half + 1, mpTop, w - half - 1, h - mpTop);
                }
            }
        }
        // 血球/魔法球数字（2026-12-04 用户要求，菜单开关；原版纯图形无数字）
        if (this._hudMode?.showVitalNumbers) {
            this._drawVitalNumbers(ctx, p, this.vitalsCanvas.width,
                this.vitalsCanvas.height, p.job === 0 && p.level < 26);
        }
    }

    /** 血球/魔法球上的 HP/MP 数字。独立成方法只为离线单测方便：
     *  只读 ctx 与数值，不依赖纹理或 DOM；开关判定在 _renderVitals。
     *  普通球 Prguse[4] 左半 HP / 右半 MP；武士 lv<26 单红球只标 HP。 */
    _drawVitalNumbers(ctx, p, w, h, warrior) {
        const hp = Math.max(0, Math.ceil(p.hp || 0));
        const mp = Math.max(0, Math.ceil(p.mp || 0));
        ctx.font = '10px SimSun,serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.lineWidth = 2;
        ctx.strokeStyle = '#000';
        ctx.fillStyle = '#fff';
        const y = Math.round(h / 2);
        const hpText = `${hp}/${p.maxHp || 0}`;
        const hpX = warrior ? Math.round(w / 2) : (w >> 1) / 2;
        ctx.strokeText(hpText, hpX, y);
        ctx.fillText(hpText, hpX, y);
        if (!warrior) {
            const half = w >> 1;
            const mpText = `${mp}/${p.maxMp || 0}`;
            const mpX = half + (w - half) / 2;
            ctx.strokeText(mpText, mpX, y);
            ctx.fillText(mpText, mpX, y);
        }
    }

    /** 等级：位图数字 Prguse[30..39]（8px/位，首位前空 8px，对齐 PomiTextOut）。 */
    _renderLevelNumber() {
        const p = this.self;
        if (!p || !this.levelCanvas) return;
        const lib = getLib('prguse');
        if (!lib) return;
        const ctx = this.levelCanvas.getContext('2d');
        ctx.clearRect(0, 0, this.levelCanvas.width, this.levelCanvas.height);
        const s = String(p.level == null ? '' : p.level);
        for (let i = 0; i < s.length; i++) {
            const digit = s.charCodeAt(i) - 48;
            if (digit < 0 || digit > 9) continue;
            const tex = this._ensureHudTex(lib, 30 + digit);
            if (tex) ctx.drawImage(tex.canvas, (i + 1) * 8, 0);
        }
    }

    onExit() {
        this._closeActorMenu();
        clearTimeout(this._eventBannerTimer);
        clearInterval(this._eventCountdownTimer);
        clearInterval(this._eventStatusTimer);
        clearTimeout(this._eventChoiceTimer);
        if (this.touch) { this._destroyTouchControls(); }
        if (this.statusBars) { this.statusBars.destroy(); this.statusBars = null; }
        if (this.edgeGesture) { this.edgeGesture.destroy(); this.edgeGesture = null; }
        if (this.tradePartyUI) { this.tradePartyUI.destroy(); this.tradePartyUI = null; }
        if (sound.terrainAt) sound.terrainAt = null;   // 场景切走：别让音效模块继续读这张地图
        document.removeEventListener('keydown', this._keyDown);
        if (this._keyUp) document.removeEventListener('keyup', this._keyUp);
        if (this._mdHandler) this._canvas.removeEventListener('mousedown', this._mdHandler);
        if (this._muHandler) document.removeEventListener('mouseup', this._muHandler);
        if (this._mmHandler) document.removeEventListener('mousemove', this._mmHandler);
        // 清理窗口拖动监听
        for (const fn of this._dragCleaners) fn();
        this._dragCleaners = [];
        this._holding = false;
        this._cancelNav(true);
        this._navBgStop();
        if (this._navVisHandler) document.removeEventListener('visibilitychange', this._navVisHandler);
        this._dirAttackHolding = false;
        this._shiftDown = false;
        this.bagPanel = null;
        this.stateWin = null;
        this.npcDlg = null;
        this.shopPanel = null;
        this.shopBagListEl = null;
        this.shopListEl = null;
        if (this._hintEl) { this._hintEl.remove(); this._hintEl = null; }
        this.shopSpotEl = null;
        this.storageSpotEl = null;  // 仓库存入窗口的投放圈
        this.storagePending = null; // 圈里暂存的待存物品（OK 才发 storageStore）
        this.storageListEl = null;  // 仓库取回列表容器
        this.storageTakeItems = null;   // 取回列表数据（选中行才发 storageTake）
        this.storageTakeSel = -1;
        this.storageTakePage = 0;
        this.shopGoldEl = null;
        this.shopSellItem = null;
        this.pickedItem = null;
        this.pickedSource = null;   // 'bag' | 'equip'
        this.pickedSlot = -1;       // pickedSource === 'equip' 时的槽位号
        this._pickedCell = null;
        // 大地图 / 系统菜单等 HUD 覆盖层随 gui.innerHTML 一起移除，引用一并置空
        this._bigMapOpen = false;
        this._bigMapPanel = null;
        this._bigMapCanvas = null;
        this._bigMapTitle = null;
        this._sysMenu = null;
        this._gmPanel = null;
        this._afk = null;
        this._pendingStep = false;
        const gui = this.manager.winManager.container;
        gui.innerHTML = '';
    }
}

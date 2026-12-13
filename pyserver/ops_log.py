"""服务器运维日志（JSONL，按「日期 + 类别」分文件追加）。

用途：把两类以前只存在于进程内存/控制台、事后无法回溯的事件落成可机读
JSONL，方便从日志分析服务器运维问题：

* ``gm``   —— GM @命令（谁、何时、在哪张图、打了什么命令、结果文本）
* ``drop`` —— 怪物掉落（哪只怪、在哪、掉了什么、归属谁、爆率/加成）

与 :mod:`afk_log` 分开存（路径/开关独立），互不干扰：离线挂机日志分析脚本
不会被 GM/掉落记录冲淡，掉落的刷屏也不会拖慢离线采样。

设计约束（与 afk_log 一致）：

* **纯标准库**，只依赖 json/time/pathlib；
* **绝不拖慢主循环**：事件先入内存缓冲，按「行数/时间」批量 flush；
  GM 关键操作（写操作）可要求立即落盘；
* **日志失败不得影响游戏**：所有 IO 异常吞掉并降级为静默（宁可丢日志，
  不能让日志把服务器搞停）；
* **一行一事件**：``kind`` 区分事件类型，便于 grep / jq / 脚本聚合；
* **按天切文件**：跨零点自动换当天文件，不靠重启。

路径：``<root>/<gm|drop>/<YYYY-MM-DD>.jsonl``
（同一天同类事件追加进同一文件）。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

_FLUSH_MAX_LINES = 64          # 攒够这么多行就刷
_FLUSH_MAX_INTERVAL = 5.0      # 或距上次刷盘超过这么多秒
_IMMEDIATE_KINDS = frozenset({
    "gm", "gm_denied", "gm_error",   # GM 操作量小且关键，全部立即落盘
    "stock_op",                       # 股票每笔资金变动，对账用，立即落盘
    "npc_trade",                      # 商店买/卖/修理每笔金币变动（需求 #17）：
                                      # 与 gold 对账，崩溃也不能留缺口。量大不了
                                      # ——只在玩家交互/挂机补给进城时发生，不是
                                      # 每 tick 事件（drop 那种刷屏才走缓冲）。
    "exchange_op",                    # 交易所上架/下架/买入/被拒（需求 #20）：
                                      #  gold 与物品双向流动，立即落盘便于对账。
    "forge_op",                       # 锻造逐件成功/失败/被拒（需求 #21）：
                                      #  掷点与耐久前后立即落盘，便于事后复核。
})


class OpsLog:
    """单类别运维日志写入器（GM 与掉落各持一个实例、各自目录）。"""

    def __init__(self, root: Path | str, category: str,
                 enabled: bool = True) -> None:
        self.enabled = bool(enabled)
        self.category = category or "misc"
        self.root = Path(root)
        self._buf: list[str] = []
        self._fh = None
        self._day = ""
        # 初值必须是当前时间，否则第一条非关键事件就会因
        # `time.time() - 0 >= 5` 被立刻刷盘，缓冲形同虚设。
        self._last_flush = time.time()
        self._dropped = 0
        self.patherr = ""
        self.path: Path | None = None

    # ---- 写入 -----------------------------------------------------------

    def event(self, kind: str, **fields: Any) -> None:
        """记一条事件。``kind`` 之外的一切字段都进 JSON 行。"""
        if not self.enabled:
            return
        rec: dict[str, Any] = {
            "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
        }
        rec.update(fields)
        try:
            self._buf.append(json.dumps(rec, ensure_ascii=False,
                                        separators=(",", ":"), default=str))
        except Exception:
            self._dropped += 1
            return
        if kind in _IMMEDIATE_KINDS or len(self._buf) >= _FLUSH_MAX_LINES \
                or time.time() - self._last_flush >= _FLUSH_MAX_INTERVAL:
            self.flush()

    def flush(self) -> None:
        if not self.enabled or not self._buf:
            return
        if not self._ensure_file():
            return
        try:
            self._fh.write("\n".join(self._buf) + "\n")
            self._fh.flush()
            self._buf.clear()
            self._last_flush = time.time()
        except Exception as e:
            # 写失败就关掉，避免每 tick 反复抛异常刷屏
            self._dropped += len(self._buf)
            self._buf.clear()
            self._close_fh()
            self.patherr = f"{type(e).__name__}: {e}"
            self.enabled = False

    def close(self) -> None:
        self.flush()
        self._close_fh()

    # ---- 内部 -----------------------------------------------------------

    def _ensure_file(self) -> bool:
        """按天打开/切换文件；首次或跨零点时建目录，失败则降级禁用。"""
        day = time.strftime("%Y-%m-%d")
        if self._fh is not None and self._day == day:
            return True
        self._close_fh()
        try:
            base = self.root / self.category
            base.mkdir(parents=True, exist_ok=True)
            self.path = base / f"{day}.jsonl"
            self._fh = self.path.open("a", encoding="utf-8", buffering=1)
            self._day = day
            self._last_flush = time.time()
            return True
        except Exception as e:
            self.patherr = f"{type(e).__name__}: {e}"
            self._fh = None
            self.enabled = False
            return False

    def _close_fh(self) -> None:
        fh = self._fh
        self._fh = None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass

    @property
    def ok(self) -> bool:
        return bool(self.enabled)

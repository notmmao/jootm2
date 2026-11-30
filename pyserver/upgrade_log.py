"""武器升级流水日志（JSONL，按天分文件追加）。

用途：把武器升级的三个关键节点——申请提交（submit）、满 1 小时取回掷点
（getback）、首次命中鉴定（identify）——落成可机读 JSONL。维护分析时能回答
「某人某次用了什么材料、成功率多少、掷出什么、最后成了还是碎了」这类问题，
这些细节此前只存在于一次性的 NPC 回话与系统提示里，事后无从回溯。

与 :mod:`afk_log` / :mod:`ops_log` 分开存（路径/开关独立），三种日志互不干扰。

设计约束：

* **纯标准库**：只依赖 ``json`` / ``time`` / ``pathlib``；
* **立即落盘**：升级是低频关键操作（一天屈指可数），每次事件直接写 + flush，
  不攒缓冲——宁可多几次 IO，也不能在宕机时丢掉一次鉴定结果；
* **日志失败不得影响游戏**：所有 IO 异常吞掉并降级为静默，磁盘满/只读时
  关掉日志，绝不让一次写日志把升级流程搞停；
* **一行一事件**：``kind`` 区分类型，便于 grep / jq / 脚本聚合；跨零点自动
  换当天文件，不靠重启。

路径：``<upgrade.logDir>/<YYYY-MM-DD>.jsonl``
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class UpgradeLog:
    """武器升级流水写入器（全服共用一个实例，按天切文件）。"""

    def __init__(self, root: Path | str, enabled: bool = True) -> None:
        self.enabled = bool(enabled)
        self.root = Path(root)
        self._fh = None
        self._day = ""
        self._dropped = 0
        self.patherr = ""
        self.path: Path | None = None

    # ---- 写入 -----------------------------------------------------------

    def event(self, kind: str, **fields: Any) -> None:
        """记一条事件并立即落盘。``kind`` 之外的一切字段都进 JSON 行。"""
        if not self.enabled:
            return
        rec: dict[str, Any] = {
            "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
        }
        rec.update(fields)
        if not self._ensure_file():
            return
        try:
            line = json.dumps(rec, ensure_ascii=False,
                              separators=(",", ":"), default=str)
            self._fh.write(line + "\n")
            self._fh.flush()
        except Exception as e:
            self._dropped += 1
            self.patherr = f"{type(e).__name__}: {e}"
            self._close_fh()
            self.enabled = False

    def close(self) -> None:
        self._close_fh()

    # ---- 内部 -----------------------------------------------------------

    def _ensure_file(self) -> bool:
        day = time.strftime("%Y-%m-%d")
        if self._fh is not None and self._day == day:
            return True
        self._close_fh()
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self.path = self.root / f"{day}.jsonl"
            self._fh = self.path.open("a", encoding="utf-8", buffering=1)
            self._day = day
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

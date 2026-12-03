"""mod 逻辑钩子（一次性通用入口）：让 mod 自带 Python 逻辑，核心零活动代码。

目录约定::

    mods/<id>/mod.json      增加 "logic": "logic/siege.py"（相对 mod 根目录）
    mods/<id>/logic/*.py    模块暴露 setup/on_tick/on_gm/on_shutdown（都是可选）

调用契约：

* ``setup(service)``：服务构造完成后调用一次，mod 自己保存 service/world 引用。
* ``on_tick(now_ms)``：``GameService.tick`` 每拍调用，mod 内部自行节流（本服 100ms/拍）。
* ``on_gm(player, args) -> bool``：GM 命令分发末尾调用；``args`` 是命令后全部词，
  **不含命令本身**（``@攻城 start`` → ``["攻城", "start"]``）。返回 True 表示已消费，
  核心不再发「未知命令」。
* ``on_shutdown()``：进程退出前调用（best-effort）。

设计纪律：

* 任一 mod 的钩子抛异常只打印日志，**绝不影响服务或其他 mod**；
* ``logic`` 路径必须在 mod 根目录内，禁止 ``..`` 逃逸；
* 没有声明 ``logic`` 的 mod（chenchen / ddtl-sample 等纯数据 mod）零开销、零行为变化。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

from .mods import ModSet


class ModLogic:
    """已加载的 mod 逻辑模块集合。空集合 = 与没有 mod 逻辑时完全一致。"""

    def __init__(self) -> None:
        self.modules: list[tuple[str, Any]] = []

    def load(self, mods: ModSet | None, service: Any) -> None:
        """从启用列表里加载声明了 ``logic`` 的 mod；异常隔离，逐个跳过坏模块。"""
        if mods is None:
            return
        for mod in mods.mods:
            rel = (mod.manifest or {}).get("logic")
            if not isinstance(rel, str) or not rel.strip():
                continue
            try:
                root = mod.root.resolve()
                path = (root / rel.strip()).resolve()
                if not path.is_relative_to(root) or not path.is_file():
                    print(f"[mods] {mod.id}: logic 路径无效或越界，已忽略: {rel}")
                    continue
                spec = importlib.util.spec_from_file_location(f"_modlogic_{mod.id}", path)
                if spec is None or spec.loader is None:
                    print(f"[mods] {mod.id}: logic 无法创建加载器，已忽略")
                    continue
                module = importlib.util.module_from_spec(spec)
                # Python 3.10 的 slots dataclass 在装饰时会按 __module__ 反查
                # sys.modules；不先注册就 exec_module 会抛 AttributeError。
                sys.modules[spec.name] = module
                try:
                    spec.loader.exec_module(module)
                except Exception:
                    sys.modules.pop(spec.name, None)
                    raise
            except Exception as e:
                print(f"[mods] {mod.id}: logic 加载失败，已忽略: {type(e).__name__}: {e}")
                continue
            self.modules.append((mod.id, module))
            self._call(mod.id, module, "setup", service)
            print(f"[mods] {mod.id}: logic 已加载 ({rel})")

    def _call(self, mod_id: str, module: Any, hook: str, *args: Any) -> Any:
        fn = getattr(module, hook, None)
        if not callable(fn):
            return None
        try:
            return fn(*args)
        except Exception as e:
            print(f"[mods] {mod_id}: {hook} 异常: {type(e).__name__}: {e}")
            return None

    def on_tick(self, now: int) -> None:
        for mod_id, module in self.modules:
            self._call(mod_id, module, "on_tick", now)

    def on_gm(self, player: Any, args: list[str]) -> bool:
        """依次询问各 mod；任一返回 True 即视为已处理（避免落到未知命令）。"""
        handled = False
        for mod_id, module in self.modules:
            try:
                if self._call(mod_id, module, "on_gm", player, args):
                    handled = True
            except Exception:
                pass    # _call 已吞异常
        return handled

    def shutdown(self) -> None:
        for mod_id, module in self.modules:
            self._call(mod_id, module, "on_shutdown")

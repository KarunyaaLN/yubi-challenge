"""Load an outside strategy (for example an evaluator's bot) from a Python file.

Spec: "path/to/file.py:ClassName". The class must provide `timer_ns`, `on_event(event, state)`
and `on_timer(state)` (see `mm.agent.interface.Strategy`). Its constructor may take the
RiskLimits as its only argument, or nothing. Every action it returns still passes the same
RiskGate as our own agent, so an outside bot cannot break the exchange's invariants either.
"""
from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path

from mm.agent.baselines import STRATEGIES

REQUIRED = ("timer_ns", "on_event", "on_timer")


def load_strategy(spec: str) -> str:
    """Register the class named by `spec` in STRATEGIES and return its key (the class name)."""
    path_text, sep, class_name = spec.rpartition(":")
    if not sep or not path_text or not class_name or not path_text.endswith(".py"):
        raise ValueError(f"expected path/to/file.py:ClassName, got {spec!r}")
    path = Path(path_text)
    if not path.is_file():
        raise ValueError(f"strategy file not found: {path}")
    module_spec = importlib.util.spec_from_file_location(f"mm_plugin_{path.stem}", path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    cls = getattr(module, class_name, None)
    if cls is None:
        raise ValueError(f"class {class_name!r} not found in {path}")
    missing = [name for name in REQUIRED if not hasattr(cls, name)]
    if missing:
        raise ValueError(f"{class_name} must define {', '.join(REQUIRED)}; missing {', '.join(missing)}")
    takes_limits = len(inspect.signature(cls).parameters) >= 1
    STRATEGIES[class_name] = (lambda limits: cls(limits)) if takes_limits else (lambda limits: cls())
    return class_name

"""Root-level pytest configuration.

Does two things so the test suite collects and passes in minimal environments
(including isolated-mode pytest runs where the user site-packages are hidden,
which is exactly how the CI gate invokes tests):

1. Prepends the project root to ``sys.path`` so test modules under ``tests/``
   can import top-level application modules (``agent_client``, ``handlers``,
   ``config``) regardless of how pytest is launched (bare ``pytest`` vs
   ``python -m pytest``). Without this, collection fails with
   ``ModuleNotFoundError: No module named 'agent_client'``.

2. Installs a minimal ``aiogram`` stub into ``sys.modules`` when the real
   ``aiogram`` package is not importable. ``handlers.py`` imports
   ``Router``, ``types`` and ``aiogram.types.Message`` at module load time,
   and those names are used as type hints, ``isinstance`` targets and a
   decorator factory. The tests call the handler functions directly with
   ``MagicMock`` objects and never exercise real aiogram behaviour, so a
   faithful lightweight stand-in is sufficient and keeps the test gate from
   depending on a package that Arch's PEP 668 prevents from being installed
   system-wide. The stub is only registered when the genuine package is
   absent, so production/real environments are completely unaffected.
"""
import os
import sys

# --- (1) ensure project root is importable -----------------------------------
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


# --- (2) optional aiogram stub for test-only importability -------------------
try:
    import aiogram  # noqa: F401  — probe only
except ModuleNotFoundError:
    import types as _pytypes

    class _Router:
        """Router-like object whose ``.message()`` decorator records the wrapped
        coroutine on the instance and returns it unchanged, mirroring aiogram's
        decorator semantics enough for handler registration + tests."""

        def __init__(self):
            self._handlers = []

        def message(self, *filters, **kwargs):
            def deco(func):
                self._handlers.append(func)
                return func
            return deco

        def include_router(self, router):
            pass

    class _User:
        pass

    class _Audio:
        pass

    class _Video:
        pass

    class _File:
        pass

    class _Message:
        pass

    aiogram_mod = _pytypes.ModuleType("aiogram")
    types_mod = _pytypes.ModuleType("aiogram.types")

    setattr(aiogram_mod, "Router", _Router)
    setattr(aiogram_mod, "types", types_mod)

    setattr(types_mod, "User", _User)
    setattr(types_mod, "Audio", _Audio)
    setattr(types_mod, "Video", _Video)
    setattr(types_mod, "File", _File)
    setattr(types_mod, "Message", _Message)

    sys.modules["aiogram"] = aiogram_mod
    sys.modules["aiogram.types"] = types_mod
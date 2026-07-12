"""Root-level pytest configuration.

Ensures the project root is on ``sys.path`` so test modules under ``tests/``
can import top-level application modules (``agent_client``, ``handlers``,
``config``) regardless of how pytest is invoked (bare ``pytest`` vs
``python -m pytest``). Without this file, running pytest from a context where
the rootdir is not auto-prepended to ``sys.path`` raises
``ModuleNotFoundError: No module named 'agent_client'`` during collection.
"""
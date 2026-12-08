"""Offline brief evaluations for SAIE (Stage 3 quality measure).

Each brief under ``evals/<brief_name>/`` pairs:
  - ``brief.md``: the written task specification given to an agent.
  - ``checks.py``: deterministic checks reading any ``.skp`` via ``file_*`` tools.
  - ``reference_plan.json``: an explicit declarative ``file_build`` JSON plan
    that satisfies every check in ``checks.py``.
"""

from __future__ import annotations

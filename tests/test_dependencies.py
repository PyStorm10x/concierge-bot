"""Проверка синхронности requirements.txt и pyproject.toml.

requirements.txt используется Docker-сборкой (для кэширования слоёв),
а pyproject.toml — установкой пакета. Этот тест не даёт им разойтись.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


def _read_requirements() -> set[str]:
    deps: set[str] = set()
    text = (_ROOT / "requirements.txt").read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            deps.add(line.replace(" ", ""))
    return deps


def test_requirements_match_pyproject() -> None:
    """requirements.txt должен совпадать с [project].dependencies."""
    data = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project_deps = {dep.replace(" ", "") for dep in data["project"]["dependencies"]}
    assert _read_requirements() == project_deps

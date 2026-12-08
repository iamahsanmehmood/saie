"""core/skills.py — Discovery and loading of SAIE Markdown domain skills.

Skills live as plain Markdown files under ``skills/<name>/SKILL.md`` at the
repository root (with optional companion reference ``.md`` files beside each
``SKILL.md``). When SAIE is installed from a built wheel, Hatch bundles the
same directory at ``su_mcp_bridge/_bundled_skills/``, so skills remain
available both in source checkouts and in wheel installations.
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass

RESOURCE_SCHEME = "saie://skills"


@dataclass(frozen=True)
class SkillReference:
    """A companion Markdown reference file beside a skill's ``SKILL.md``."""

    skill_name: str
    filename: str
    path: pathlib.Path
    raw_text: str

    @property
    def resource_uri(self) -> str:
        return f"{RESOURCE_SCHEME}/{self.skill_name}/{self.filename}"


@dataclass(frozen=True)
class SkillDoc:
    """One SAIE domain skill loaded from ``skills/<name>/SKILL.md``."""

    name: str
    description: str
    path: pathlib.Path
    raw_text: str
    body: str
    references: tuple[SkillReference, ...] = ()

    @property
    def resource_uri(self) -> str:
        return f"{RESOURCE_SCHEME}/{self.name}"


def get_skills_dir() -> pathlib.Path:
    """Locate the ``skills`` directory (repo root first, wheel bundle fallback)."""
    pkg_root = pathlib.Path(__file__).resolve().parent.parent  # su_mcp_bridge/
    repo_candidate = pkg_root.parent.parent / "skills"
    if repo_candidate.is_dir():
        return repo_candidate
    bundled = pkg_root / "_bundled_skills"
    if bundled.is_dir():
        return bundled
    raise FileNotFoundError(f"SAIE skills directory not found at {repo_candidate} or {bundled}")


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    """Parse minimal YAML front matter (``key: value`` lines between ``---`` fences).

    Returns ``(metadata, body)``. Raises ``ValueError`` if front matter is
    missing or unclosed.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("Skill file must begin with YAML front matter ('---').")

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise ValueError("Unterminated YAML front matter (missing closing '---').")

    meta: dict[str, str] = {}
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in stripped:
            raise ValueError(f"Invalid front matter line (expected 'key: value'): {line!r}")
        key, value = stripped.split(":", 1)
        val = value.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        meta[key.strip()] = val

    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return meta, body


def _load_skill_dir(skill_dir: pathlib.Path) -> SkillDoc:
    skill_file = skill_dir / "SKILL.md"
    if not skill_file.is_file():
        raise FileNotFoundError(f"Missing SKILL.md in {skill_dir}")

    raw_text = skill_file.read_text(encoding="utf-8")
    meta, body = parse_front_matter(raw_text)
    name = meta.get("name", "").strip()
    description = meta.get("description", "").strip()
    if not name:
        raise ValueError(f"{skill_file} front matter is missing 'name'")
    if not description:
        raise ValueError(f"{skill_file} front matter is missing 'description'")

    refs: list[SkillReference] = []
    for child in sorted(skill_dir.iterdir()):
        if child.is_file() and child.suffix.lower() == ".md" and child.name != "SKILL.md":
            refs.append(
                SkillReference(
                    skill_name=name,
                    filename=child.name,
                    path=child,
                    raw_text=child.read_text(encoding="utf-8"),
                )
            )

    return SkillDoc(
        name=name,
        description=description,
        path=skill_file,
        raw_text=raw_text,
        body=body,
        references=tuple(refs),
    )


def discover_skills(skills_dir: pathlib.Path | None = None) -> list[SkillDoc]:
    """Return all skills under ``skills/<name>/SKILL.md`` sorted by name."""
    root = skills_dir if skills_dir is not None else get_skills_dir()
    skills: list[SkillDoc] = []
    for entry in sorted(root.iterdir()):
        if entry.is_dir() and (entry / "SKILL.md").is_file():
            skills.append(_load_skill_dir(entry))
    skills.sort(key=lambda s: s.name)
    return skills


def load_skill(name: str, skills_dir: pathlib.Path | None = None) -> SkillDoc:
    """Load one skill by name, raising ``KeyError`` if not found."""
    for skill in discover_skills(skills_dir):
        if skill.name == name:
            return skill
    raise KeyError(f"Unknown SAIE skill: {name!r}")

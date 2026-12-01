"""Core logic: discover skills across harness folders and hash them.

Layout assumed under <root>:

    <root>/.claude/skills/<name>/...
    <root>/.agents/skills/<name>/...
    <root>/.cursor/skills/<name>/...
    <root>/.codex/skills/<name>/...
    <root>/.gemini/skills/<name>/...
    <root>/.github/skills/<name>/...

A skill is a directory directly under a harness's ``skills`` folder. Its
identity key is ``"<harness>/skills/<name>"`` (e.g. ``".claude/skills/foo"``).

Hashing ignores any file or directory whose name starts with ``.`` (at any
depth inside the skill directory). The skill hash is the SHA-256 over the
sorted list of (POSIX relative path, SHA-256 of file bytes) records, so it does
not depend on directory listing order.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from typing import Dict, List, Mapping

HARNESS_FOLDERS: tuple[str, ...] = (
    ".claude/skills",
    ".agents/skills",
    ".cursor/skills",
    ".codex/skills",
    ".gemini/skills",
    ".github/skills",
)

SNAPSHOT_FORMAT = "skillver-snapshot"
SNAPSHOT_VERSION = 1


def _is_hidden(name: str) -> bool:
    return name.startswith(".")


def skill_name(key: str) -> str:
    """Return the bare skill name from a skill key."""
    return key.rsplit("/", 1)[-1]


def skill_folder(key: str) -> str:
    """Return the harness folder (e.g. '.claude/skills') from a skill key."""
    return key.rsplit("/", 1)[0]


def discover_skills(root: Path) -> Dict[str, Path]:
    """Map skill key -> skill directory for every non-hidden skill under root."""
    root = Path(root)
    found: Dict[str, Path] = {}
    for folder in HARNESS_FOLDERS:
        base = root / folder
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir(), key=lambda p: p.name):
            if _is_hidden(entry.name) or not entry.is_dir() or entry.is_symlink():
                continue
            found[f"{folder}/{entry.name}"] = entry
    return dict(sorted(found.items()))


def _skill_files(skill_dir: Path) -> List[tuple[str, Path]]:
    """Return sorted (posix relative path, absolute path) for non-hidden regular files."""
    files: List[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(skill_dir, followlinks=False):
        dirnames[:] = [d for d in dirnames if not _is_hidden(d)]
        for fname in filenames:
            if _is_hidden(fname):
                continue
            full = Path(dirpath) / fname
            if full.is_symlink() or not full.is_file():
                continue
            rel = full.relative_to(skill_dir).as_posix()
            files.append((rel, full))
    files.sort(key=lambda item: item[0])
    return files


def hash_skill_dir(skill_dir: Path) -> str:
    """SHA-256 over sorted (relpath, sha256(content)) records of a skill directory."""
    outer = hashlib.sha256()
    for rel, full in _skill_files(Path(skill_dir)):
        file_digest = hashlib.sha256(full.read_bytes()).hexdigest()
        outer.update(rel.encode("utf-8"))
        outer.update(b"\0")
        outer.update(file_digest.encode("ascii"))
        outer.update(b"\n")
    return outer.hexdigest()


def compute_hashes(root: Path) -> Dict[str, str]:
    """Map skill key -> content hash for every skill under root, sorted by key."""
    return {key: hash_skill_dir(path) for key, path in discover_skills(root).items()}


def drift(hashes: Mapping[str, str]) -> List[dict]:
    """Find skill names present in more than one harness folder and compare hashes.

    Returns one entry per shared name, sorted by name:
      name, folders (folder -> hash), identical (bool),
      groups (list of folder lists, one per distinct hash, largest first),
      outliers (folders outside the largest group; empty when identical or tied).
    """
    by_name: Dict[str, Dict[str, str]] = {}
    for key, digest in hashes.items():
        by_name.setdefault(skill_name(key), {})[skill_folder(key)] = digest

    results: List[dict] = []
    for name in sorted(by_name):
        folders = by_name[name]
        if len(folders) < 2:
            continue
        distinct = Counter(folders.values())
        by_hash: Dict[str, List[str]] = {}
        for folder, digest in sorted(folders.items()):
            by_hash.setdefault(digest, []).append(folder)
        groups = sorted(by_hash.values(), key=lambda g: (-len(g), g[0]))
        identical = len(distinct) == 1
        outliers: List[str] = []
        if not identical:
            top_count = max(distinct.values())
            tops = [h for h, c in distinct.items() if c == top_count]
            if len(tops) == 1:
                outliers = sorted(f for f, h in folders.items() if h != tops[0])
        results.append(
            {
                "name": name,
                "folders": dict(sorted(folders.items())),
                "identical": identical,
                "groups": groups,
                "outliers": outliers,
            }
        )
    return results


def changelog(current: Mapping[str, str], snapshot: Mapping[str, str]) -> dict:
    """Compare current hashes against snapshot hashes."""
    added = sorted(k for k in current if k not in snapshot)
    removed = sorted(k for k in snapshot if k not in current)
    changed = sorted(k for k in current if k in snapshot and current[k] != snapshot[k])
    unchanged = sorted(k for k in current if k in snapshot and current[k] == snapshot[k])
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": len(unchanged),
    }


def make_snapshot(root: Path, hashes: Mapping[str, str]) -> dict:
    return {
        "format": SNAPSHOT_FORMAT,
        "version": SNAPSHOT_VERSION,
        "root": str(Path(root).resolve()),
        "skills": dict(hashes),
    }


def write_snapshot(root: Path, out: Path, hashes: Mapping[str, str] | None = None) -> dict:
    data = make_snapshot(root, hashes if hashes is not None else compute_hashes(root))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return data


def load_snapshot(path: Path) -> Dict[str, str]:
    """Load skill hashes from a snapshot file. Raises ValueError on bad shape."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("skills"), dict):
        raise ValueError(f"{path}: not a skillver snapshot (missing 'skills' object)")
    skills = data["skills"]
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in skills.items()):
        raise ValueError(f"{path}: 'skills' must map strings to strings")
    return dict(skills)

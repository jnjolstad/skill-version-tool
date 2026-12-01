"""Command-line interface for skillver. Output is JSON on stdout."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import core


def _dump(obj: object) -> None:
    json.dump(obj, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")


def _require_dir(path: str) -> Path:
    root = Path(path)
    if not root.is_dir():
        raise SystemExit(f"skillver: root is not a directory: {path}")
    return root


def cmd_hash(args: argparse.Namespace) -> int:
    root = _require_dir(args.root)
    _dump(core.compute_hashes(root))
    return 0


def cmd_drift(args: argparse.Namespace) -> int:
    root = _require_dir(args.root)
    results = core.drift(core.compute_hashes(root))
    _dump(results)
    return 0


def cmd_changelog(args: argparse.Namespace) -> int:
    root = _require_dir(args.root)
    try:
        snapshot = core.load_snapshot(Path(args.since))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"skillver: cannot read snapshot: {exc}")
    result = core.changelog(core.compute_hashes(root), snapshot)
    _dump(result)
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    root = _require_dir(args.root)
    data = core.write_snapshot(root, Path(args.output))
    _dump({"written": str(Path(args.output)), "skills": len(data["skills"])})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skillver",
        description="Detect drift and changes in SKILL.md skills across agent harness folders.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_hash = sub.add_parser("hash", help="print content hash of each skill directory")
    p_hash.add_argument("root")
    p_hash.set_defaults(func=cmd_hash)

    p_drift = sub.add_parser("drift", help="report same-named skills that differ across harness folders")
    p_drift.add_argument("root")
    p_drift.set_defaults(func=cmd_drift)

    p_change = sub.add_parser("changelog", help="compare current skills against a saved snapshot")
    p_change.add_argument("root")
    p_change.add_argument("--since", required=True, metavar="SNAPSHOT.json")
    p_change.set_defaults(func=cmd_changelog)

    p_snap = sub.add_parser("snapshot", help="write current skill hashes to a JSON file")
    p_snap.add_argument("root")
    p_snap.add_argument("-o", "--output", required=True, metavar="FILE.json")
    p_snap.set_defaults(func=cmd_snapshot)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)

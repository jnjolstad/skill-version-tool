import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from skillver import core
from skillver.cli import main


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def make_skill(root: Path, folder: str, name: str, body: str = "# skill\n", extra=None) -> None:
    # folder is a harness skills folder, e.g. ".claude/skills"
    write(root, f"{folder}/{name}/SKILL.md", body)
    for rel, text in (extra or {}).items():
        write(root, f"{folder}/{name}/{rel}", text)


class TempRootCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(self, *argv: str) -> tuple[int, Any]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(list(argv))
        return code, json.loads(buf.getvalue())


class HashTests(TempRootCase):
    def test_identical_copies_hash_equal(self) -> None:
        for folder in (".claude/skills", ".cursor/skills"):
            make_skill(self.root, folder, "pdf", extra={"scripts/run.py": "print(1)\n"})
        h = core.compute_hashes(self.root)
        self.assertEqual(h[".claude/skills/pdf"], h[".cursor/skills/pdf"])

    def test_differing_copies_hash_differ(self) -> None:
        make_skill(self.root, ".claude/skills/pdf", "pdf", body="v1\n")
        make_skill(self.root, ".agents/skills/pdf", "pdf", body="v2\n")
        h = core.compute_hashes(self.root)
        self.assertNotEqual(h[".claude/skills/pdf"], h[".agents/skills/pdf"])

    def test_hash_stable_when_file_creation_order_changes(self) -> None:
        files = {"a.md": "A", "b/c.md": "C", "b/d.txt": "D", "z.md": "Z"}
        other = Path(self._tmp.name) / "other"
        other.mkdir()
        for rel, text in files.items():
            write(self.root, f".claude/skills/s/{rel}", text)
        for rel, text in reversed(list(files.items())):
            write(other, f".claude/skills/s/{rel}", text)
        self.assertEqual(
            core.hash_skill_dir(self.root / ".claude/skills/s"),
            core.hash_skill_dir(other / ".claude/skills/s"),
        )

    def test_hash_stable_when_listdir_order_is_shuffled(self) -> None:
        make_skill(self.root, ".claude/skills", "s", extra={"x.md": "x", "y.md": "y"})
        skill_dir = self.root / ".claude/skills/s"
        baseline = core.hash_skill_dir(skill_dir)
        real_walk = os.walk

        def reversed_walk(top, *a, **kw):
            for dirpath, dirnames, filenames in real_walk(top, *a, **kw):
                dirnames.reverse()
                filenames.reverse()
                yield dirpath, dirnames, filenames

        with mock.patch("skillver.core.os.walk", reversed_walk):
            self.assertEqual(core.hash_skill_dir(skill_dir), baseline)

    def test_dotfiles_and_dot_dirs_ignored(self) -> None:
        make_skill(self.root, ".claude/skills", "s")
        skill_dir = self.root / ".claude/skills/s"
        baseline = core.hash_skill_dir(skill_dir)
        write(self.root, ".claude/skills/s/.DS_Store", "junk")
        write(self.root, ".claude/skills/s/.git/HEAD", "ref")
        write(self.root, ".claude/skills/s/sub/.hidden", "junk")
        self.assertEqual(core.hash_skill_dir(skill_dir), baseline)

    def test_hidden_skill_dirs_not_discovered(self) -> None:
        make_skill(self.root, ".claude/skills", ".hidden")
        make_skill(self.root, ".claude/skills", "visible")
        self.assertEqual(list(core.compute_hashes(self.root)), [".claude/skills/visible"])

    def test_content_change_changes_hash(self) -> None:
        make_skill(self.root, ".claude/skills", "s", body="one")
        before = core.hash_skill_dir(self.root / ".claude/skills/s")
        write(self.root, ".claude/skills/s/SKILL.md", "two")
        self.assertNotEqual(before, core.hash_skill_dir(self.root / ".claude/skills/s"))

    def test_rename_of_file_changes_hash(self) -> None:
        make_skill(self.root, ".claude/skills", "s", extra={"a.md": "same"})
        before = core.hash_skill_dir(self.root / ".claude/skills/s")
        (self.root / ".claude/skills/s/a.md").rename(self.root / ".claude/skills/s/b.md")
        self.assertNotEqual(before, core.hash_skill_dir(self.root / ".claude/skills/s"))


class DriftTests(TempRootCase):
    def test_identical_copies_reported_identical(self) -> None:
        make_skill(self.root, ".claude/skills", "pdf")
        make_skill(self.root, ".agents/skills", "pdf")
        (entry,) = core.drift(core.compute_hashes(self.root))
        self.assertEqual(entry["name"], "pdf")
        self.assertTrue(entry["identical"])
        self.assertEqual(entry["outliers"], [])
        self.assertEqual(len(entry["groups"]), 1)

    def test_differing_copies_name_the_outlier(self) -> None:
        make_skill(self.root, ".claude/skills", "pdf", body="A")
        make_skill(self.root, ".agents/skills", "pdf", body="A")
        make_skill(self.root, ".cursor/skills", "pdf", body="B")
        (entry,) = core.drift(core.compute_hashes(self.root))
        self.assertFalse(entry["identical"])
        self.assertEqual(entry["outliers"], [".cursor/skills"])
        self.assertEqual(sorted(entry["groups"][0]), [".agents/skills", ".claude/skills"])

    def test_two_way_split_has_no_outlier(self) -> None:
        make_skill(self.root, ".claude/skills", "pdf", body="A")
        make_skill(self.root, ".agents/skills", "pdf", body="B")
        (entry,) = core.drift(core.compute_hashes(self.root))
        self.assertFalse(entry["identical"])
        self.assertEqual(entry["outliers"], [])
        self.assertEqual(len(entry["groups"]), 2)

    def test_single_folder_skills_not_reported(self) -> None:
        make_skill(self.root, ".claude/skills", "only-here")
        make_skill(self.root, ".codex/skills", "other")
        self.assertEqual(core.drift(core.compute_hashes(self.root)), [])

    def test_all_six_harness_folders_considered(self) -> None:
        for folder in core.HARNESS_FOLDERS:
            make_skill(self.root, folder, "shared")
        (entry,) = core.drift(core.compute_hashes(self.root))
        self.assertEqual(sorted(entry["folders"]), sorted(core.HARNESS_FOLDERS))
        self.assertTrue(entry["identical"])


class ChangelogTests(TempRootCase):
    def snapshot_path(self) -> Path:
        return Path(self._tmp.name) / "snap.json"

    def test_added_removed_changed(self) -> None:
        make_skill(self.root, ".claude/skills", "keep", body="same")
        make_skill(self.root, ".claude/skills", "changed", body="v1")
        make_skill(self.root, ".claude/skills", "gone", body="bye")
        core.write_snapshot(self.root, self.snapshot_path())

        make_skill(self.root, ".claude/skills", "changed", body="v2")
        make_skill(self.root, ".agents/skills", "fresh", body="new")
        (self.root / ".claude/skills/gone" / "SKILL.md").unlink()
        (self.root / ".claude/skills/gone").rmdir()

        result = core.changelog(core.compute_hashes(self.root), core.load_snapshot(self.snapshot_path()))
        self.assertEqual(result["added"], [".agents/skills/fresh"])
        self.assertEqual(result["removed"], [".claude/skills/gone"])
        self.assertEqual(result["changed"], [".claude/skills/changed"])
        self.assertEqual(result["unchanged"], 1)

    def test_no_changes(self) -> None:
        make_skill(self.root, ".claude/skills", "s")
        core.write_snapshot(self.root, self.snapshot_path())
        result = core.changelog(core.compute_hashes(self.root), core.load_snapshot(self.snapshot_path()))
        self.assertEqual(result, {"added": [], "removed": [], "changed": [], "unchanged": 1})

    def test_snapshot_file_shape(self) -> None:
        make_skill(self.root, ".claude/skills", "s")
        out = self.snapshot_path()
        data = core.write_snapshot(self.root, out)
        on_disk = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(on_disk, data)
        self.assertEqual(on_disk["format"], core.SNAPSHOT_FORMAT)
        self.assertEqual(set(on_disk["skills"]), {".claude/skills/s"})

    def test_bad_snapshot_rejected(self) -> None:
        bad = Path(self._tmp.name) / "bad.json"
        bad.write_text("[1,2,3]", encoding="utf-8")
        with self.assertRaises(ValueError):
            core.load_snapshot(bad)


class CliTests(TempRootCase):
    def test_hash_command(self) -> None:
        make_skill(self.root, ".claude/skills", "s")
        code, data = self.run_cli("hash", str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(list(data), [".claude/skills/s"])

    def test_drift_command(self) -> None:
        make_skill(self.root, ".claude/skills", "s", body="a")
        make_skill(self.root, ".gemini/skills", "s", body="b")
        code, data = self.run_cli("drift", str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(data[0]["name"], "s")
        self.assertFalse(data[0]["identical"])

    def test_snapshot_then_changelog_command(self) -> None:
        make_skill(self.root, ".claude/skills", "s", body="a")
        snap = Path(self._tmp.name) / "snap.json"
        code, _ = self.run_cli("snapshot", str(self.root), "-o", str(snap))
        self.assertEqual(code, 0)
        make_skill(self.root, ".claude/skills", "t")
        code, data = self.run_cli("changelog", str(self.root), "--since", str(snap))
        self.assertEqual(code, 0)
        self.assertEqual(data["added"], [".claude/skills/t"])
        self.assertEqual(data["changed"], [])

    def test_missing_root_exits(self) -> None:
        with self.assertRaises(SystemExit):
            main(["hash", str(self.root / "nope")])


if __name__ == "__main__":
    unittest.main()

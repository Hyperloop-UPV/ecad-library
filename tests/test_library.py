import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.library import FOOTPRINTS, ROOT, SYMBOLS, check_frozen_files, collect_library, link_project, release_manifest

FIXTURE = Path(__file__).parent / "fixtures/library"
SYMBOL = SYMBOLS / "HLUPV-FIXTURE_R1.kicad_sym"
FOOTPRINT = FOOTPRINTS / "Fixture_TwoPads.kicad_mod"
RECORD = Path("parts/HLUPV-FIXTURE/1.json")


def git(root, *args):
    return subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
        cwd=root, capture_output=True, check=True, text=True,
    ).stdout.strip()


def commit_fixture(root):
    git(root, "init")
    git(root, "add", ".")
    git(root, "commit", "-m", "Baseline")
    return git(root, "rev-parse", "HEAD")


class LibraryTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).resolve()
        self.root = self.scratch / "library"
        shutil.copytree(FIXTURE, self.root)

    def test_manifest_identifies_commit_and_catalogue_files(self):
        commit = commit_fixture(self.root)
        data = release_manifest(self.root, "v1.2.3")
        self.assertEqual(release_manifest(self.root, "v1.2.3"), data)
        manifest = json.loads(data)
        self.assertEqual(manifest["source_commit"], commit)
        self.assertEqual(manifest["release_tag"], "v1.2.3")
        self.assertNotIn("approval_status", manifest)
        self.assertEqual(len(manifest["parts"]), 1)
        self.assertEqual(manifest["parts"][0]["symbol"], "HLUPV_Parts:HLUPV-FIXTURE_R1")
        self.assertEqual(manifest["files"], {
            path.as_posix(): hashlib.sha256((self.root / path).read_bytes()).hexdigest()
            for path in (RECORD, SYMBOL, FOOTPRINT)
        })

    def test_manifest_requires_a_clean_checkout_and_release_version(self):
        commit_fixture(self.root)
        with self.assertRaisesRegex(ValueError, "release tag"):
            release_manifest(self.root, "main")
        (self.root / RECORD).write_text("{}")
        with self.assertRaisesRegex(ValueError, "clean Git checkout"):
            release_manifest(self.root, "v1.2.3")

    def test_production_catalogue_contains_no_test_parts(self):
        records, files = collect_library(ROOT)
        self.assertNotIn("HLUPV-FIXTURE", {record["part_id"] for record in records})
        self.assertFalse(any(path.is_relative_to("tests") for path in files))

    def test_recursive_clone_uses_pinned_library_after_upstream_changes(self):
        shutil.copytree(ROOT / "templates/board", self.root / "templates/board")
        pinned = commit_fixture(self.root)
        board = self.scratch / "board"
        board.mkdir()
        project = board / "Board.kicad_pro"
        project.write_text("{}")
        git(board, "init")
        git(board, "-c", "protocol.file.allow=always", "submodule", "add", str(self.root), "ecad-library")
        link_project(project, board / "ecad-library")
        git(board, "add", ".")
        git(board, "commit", "-m", "Pin library")
        git(self.root, "commit", "--allow-empty", "-m", "Newer library commit")

        fresh = self.scratch / "fresh board"
        git(self.scratch, "-c", "protocol.file.allow=always", "clone", "--recurse-submodules", str(board), str(fresh))
        library = fresh / "ecad-library"
        self.assertEqual(git(library, "rev-parse", "HEAD"), pinned)
        for table, asset in (("sym-lib-table", SYMBOL), ("fp-lib-table", FOOTPRINT)):
            self.assertIn("${KIPRJMOD}/ecad-library/" + asset.parent.as_posix(), (fresh / table).read_text())
            self.assertTrue((library / asset).is_file())
        self.assertEqual(git(fresh, "status", "--porcelain"), "")

    def test_record_cannot_mark_itself_verified(self):
        path = self.root / RECORD
        data = json.loads(path.read_text())
        data["verified"] = True
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "verified"):
            collect_library(self.root)

    def test_symbol_must_use_exact_part_revision(self):
        path = self.root / SYMBOL
        path.write_text(path.read_text().replace('"Part Revision" "1"', '"Part Revision" "2"'))
        with self.assertRaisesRegex(ValueError, "Part Revision"):
            collect_library(self.root)

    def test_numbered_pads_must_match_pins(self):
        path = self.root / FOOTPRINT
        path.write_text(path.read_text().replace('(pad "2"', '(pad "3"'))
        with self.assertRaisesRegex(ValueError, "missing pad"):
            collect_library(self.root)

    def test_existing_asset_cannot_change(self):
        commit_fixture(self.root)
        check_frozen_files(self.root, "HEAD")
        (self.root / FOOTPRINT).write_text("(changed)")
        with self.assertRaisesRegex(ValueError, "immutable"):
            check_frozen_files(self.root, "HEAD")

    @unittest.skipUnless(shutil.which("kicad-cli"), "KiCad CLI is not installed")
    def test_native_assets_render_in_kicad(self):
        config = self.scratch / "config"
        env = dict(os.environ, KICAD_CONFIG_HOME=str(config), XDG_CONFIG_HOME=str(config))
        for command, source in (("sym", SYMBOLS), ("fp", FOOTPRINTS)):
            output = self.scratch / command
            output.mkdir()
            result = subprocess.run(
                ["kicad-cli", command, "export", "svg", "-o", str(output), str(self.root / source)],
                cwd=self.scratch, env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(list(output.glob("*.svg")), result.stdout + result.stderr)


class ProjectLinkTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.board = Path(scratch.name).resolve()
        self.project = self.board / "Test Board.kicad_pro"
        self.project.write_text("{}")
        self.library = self.board / "ecad-library"
        shutil.copytree(ROOT / "templates/board", self.library / "templates/board")

    def test_adds_both_tables_to_a_new_project(self):
        changes = link_project(self.project, self.library)
        self.assertEqual({path.name for path in changes}, {"sym-lib-table", "fp-lib-table"})
        for path in changes:
            self.assertEqual(path.read_bytes(), (self.library / "templates/board" / path.name).read_bytes())

    def test_populates_empty_tables_and_accepts_kicad_reformatting(self):
        table = self.board / "sym-lib-table"
        table.write_text("(sym_lib_table (version 7))")
        link_project(self.project, self.library)
        installed = table.read_bytes().replace(b"\n", b"\r\n").replace(b"shared symbols", b"symbols")
        table.write_bytes(installed)
        self.assertEqual(installed.count(b'"HLUPV_Parts"'), 1)
        self.assertEqual(link_project(self.project, self.library), [])
        self.assertEqual(table.read_bytes(), installed)

    def test_setup_refuses_a_second_library_without_removing_it(self):
        table = self.board / "sym-lib-table"
        original = b'(sym_lib_table (lib (name "BoardOnly")(type "KiCad")(uri "other.kicad_sym")))'
        table.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "register only HLUPV_Parts"):
            link_project(self.project, self.library)
        self.assertEqual(table.read_bytes(), original)
        self.assertFalse((self.board / "fp-lib-table").exists())

    def test_conflict_leaves_both_tables_untouched(self):
        table = self.board / "fp-lib-table"
        original = b'(fp_lib_table (version 7) (lib (name "HLUPV_Footprints")(type "KiCad")(uri "other.pretty")))\n'
        table.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "register only HLUPV_Footprints"):
            link_project(self.project, self.library)
        self.assertFalse((self.board / "sym-lib-table").exists())
        self.assertEqual(table.read_bytes(), original)

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from tools.library import FOOTPRINTS, ROOT, SYMBOLS, check_frozen_files, collect_library, write_bundle

FIXTURE = Path(__file__).parent / "fixtures/library"
SYMBOL = SYMBOLS / "HLUPV-FIXTURE_R1.kicad_sym"
FOOTPRINT = FOOTPRINTS / "Fixture_TwoPads.kicad_mod"
RECORD = Path("parts/HLUPV-FIXTURE/1.json")


class LibraryTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).resolve()
        self.root = self.scratch / "library"
        shutil.copytree(FIXTURE, self.root)

    def test_candidate_bundle_is_reproducible_and_scoped(self):
        records, files = collect_library(self.root)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["symbol"], "HLUPV_Parts:HLUPV-FIXTURE_R1")

        one = self.scratch / "one.zip"
        two = self.scratch / "two.zip"
        for path in (one, two):
            write_bundle(path, records, files, None)
        self.assertEqual(one.read_bytes(), two.read_bytes())
        with ZipFile(one) as archive:
            manifest = json.loads(archive.read("ecad-library/parts-manifest.json"))
            self.assertEqual(manifest["approval_status"], "candidate")
            self.assertEqual(set(manifest["files"]), {p.as_posix() for p in (RECORD, SYMBOL, FOOTPRINT)})
            self.assertNotIn("tests/", archive.namelist())

    def test_production_catalogue_contains_no_test_parts(self):
        records, files = collect_library(ROOT)
        self.assertNotIn("HLUPV-FIXTURE", {record["part_id"] for record in records})
        self.assertFalse(any(path.is_relative_to("tests") for path in files))

    def test_empty_bundle_materializes_both_kicad_libraries(self):
        path = self.scratch / "empty.zip"
        write_bundle(path, [], {}, None)
        with ZipFile(path) as archive:
            archive.extractall(self.scratch)
        self.assertTrue((self.scratch / "ecad-library" / SYMBOLS).is_dir())
        self.assertTrue((self.scratch / "ecad-library" / FOOTPRINTS).is_dir())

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
        def git(*args):
            return subprocess.run(
                ["git", *args], cwd=self.root, capture_output=True, check=True, text=True,
            )

        git("init")
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Baseline")
        check_frozen_files(self.root, "HEAD")
        (self.root / FOOTPRINT).write_text("(changed)")
        with self.assertRaisesRegex(ValueError, "immutable"):
            check_frozen_files(self.root, "HEAD")

    @unittest.skipUnless(shutil.which("kicad-cli"), "KiCad CLI is not installed")
    def test_candidate_assets_render_in_kicad(self):
        records, files = collect_library(self.root)
        path = self.scratch / "kicad.zip"
        write_bundle(path, records, files, None)
        with ZipFile(path) as archive:
            archive.extractall(self.scratch)
        bundle = self.scratch / "ecad-library"
        config = self.scratch / "config"
        env = dict(os.environ, KICAD_CONFIG_HOME=str(config), XDG_CONFIG_HOME=str(config))
        for command, source in (("sym", SYMBOLS), ("fp", FOOTPRINTS)):
            output = self.scratch / command
            output.mkdir()
            result = subprocess.run(
                ["kicad-cli", command, "export", "svg", "-o", str(output), str(bundle / source)],
                cwd=self.scratch, env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(list(output.glob("*.svg")), result.stdout + result.stderr)

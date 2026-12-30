import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.library import (
    BLOCKS, BLOCK_TABLE, FOOTPRINTS, ROOT, SYMBOLS,
            check_blocks, check_frozen_files, collect_library, link_project, release_manifest,
    verify_release_manifest,
)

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


def make_footprintless(root):
    record = json.loads((root / RECORD).read_bytes())
    record["footprint"] = None
    record.pop("models", None)
    del record["provenance"]["footprint"]
    (root / RECORD).write_text(json.dumps(record))
    (root / FOOTPRINT).unlink()
    (root / FOOTPRINTS / "Fixture_TwoPads.3dshapes/Fixture.step").unlink()
    symbol = root / SYMBOL
    symbol.write_text(symbol.read_text().replace("(on_board yes)", "(on_board no)")
                      .replace('"Footprint" "HLUPV_Footprints:Fixture_TwoPads"', '"Footprint" ""'))


def make_passive_template(root, kind="resistor"):
    record = json.loads((root / RECORD).read_bytes())
    record["record_type"] = "template"
    record["template_type"] = kind
    fields = {
        "resistor": ["Value", "Tolerance", "Voltage", "Power"],
        "capacitor": ["Value", "Tolerance", "Voltage", "Dielectric"],
        "component": ["Current limit", "Voltage rating"],
    }[kind]
    record["instance_fields"] = fields
    record.pop("purchase_spec", None)
    (root / RECORD).write_text(json.dumps(record))

    symbol = root / SYMBOL
    text = symbol.read_text().replace('"Value" "Fixture"', '"Value" ""')
    additions = "".join(
        f'    (property "{name}" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
        for name in fields if name != "Value"
    )
    text = text.replace('    (symbol "HLUPV-FIXTURE_R1_0_1"', additions + '    (symbol "HLUPV-FIXTURE_R1_0_1"')
    symbol.write_text(text)


def make_3d_model(root):
    record_path = root / RECORD
    record = json.loads(record_path.read_text())
    record["models"] = ["Fixture.step"]
    record_path.write_text(json.dumps(record))
    model_path = root / FOOTPRINTS / "Fixture_TwoPads.3dshapes/Fixture.step"
    model_path.parent.mkdir(exist_ok=True)
    model_path.write_bytes(b"fixture STEP model")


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
            for path in (
                RECORD,
                SYMBOL,
                FOOTPRINT,
                FOOTPRINTS / "Fixture_TwoPads.3dshapes/Fixture.step",
            )
        })
        self.assertEqual(verify_release_manifest(self.root, "v1.2.3", data), manifest)

    def test_v2_manifest_includes_template_and_block_assets(self):
        make_passive_template(self.root)
        folder = self.root / BLOCKS / "Fixture_R1.kicad_block"
        folder.mkdir()
        (folder / "Fixture_R1.kicad_sch").write_text("(kicad_sch)")
        (folder / "Fixture_R1.json").write_text('{"description": "Fixture", "keywords": "", "fields": {}}')
        (folder / "README.md").write_text("Synthetic fixture assumptions.")
        commit_fixture(self.root)

        data = release_manifest(self.root, "v1.2.3")
        manifest = verify_release_manifest(self.root, "v1.2.3", data)
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["parts"][0]["record_type"], "template")
        self.assertEqual(manifest["blocks"][0]["name"], "Fixture_R1")
        self.assertEqual(
            set(manifest["blocks"][0]["assets"]),
            {
                (folder / "Fixture_R1.kicad_sch").relative_to(self.root).as_posix(),
                (folder / "Fixture_R1.json").relative_to(self.root).as_posix(),
                (folder / "README.md").relative_to(self.root).as_posix(),
            },
        )
        self.assertTrue(set(manifest["blocks"][0]["assets"]) <= manifest["files"].keys())

    def test_real_native_block_fixture_requires_paired_reference_parity(self):
        source = Path(__file__).parent / "fixtures/block/Sensor_Input_RC_R1.kicad_block"
        destination = self.root / BLOCKS / source.name
        shutil.copytree(source, destination)
        self.assertEqual(check_blocks(self.root), 1)

        pcb = destination / "Sensor_Input_RC_R1.kicad_pcb"
        pcb.write_text(pcb.read_text().replace('"C1"', '"C2"'))
        with self.assertRaisesRegex(ValueError, "reference parity failed"):
            check_blocks(self.root)
        pcb.write_text(pcb.read_text().replace('"C2"', '"C1"').replace('(pad "2"', '(pad "3"', 1))
        with self.assertRaisesRegex(ValueError, "pin-pad parity failed"):
            check_blocks(self.root)
        pcb.write_text(source.joinpath("Sensor_Input_RC_R1.kicad_pcb").read_text())
        sch = destination / "Sensor_Input_RC_R1.kicad_sch"
        sch.write_text(sch.read_text().replace('"Part Revision" "1"', '"Part Revision" "2"', 1))
        with self.assertRaisesRegex(ValueError, "no matching released catalogue identity"):
            check_blocks(self.root)

    @unittest.skipUnless(shutil.which("kicad-cli") or os.getenv("KICAD_CLI"), "needs KiCad")
    def test_native_transplant_remaps_refs_but_not_connections(self):
        source = Path(__file__).parent / "fixtures/block/Sensor_Input_RC_R1.kicad_block"
        destination = self.root / BLOCKS / source.name
        shutil.copytree(source, destination)
        for path in destination.glob("*.kicad_*"):
            path.write_text(path.read_text().replace('"R1"', '"R105"').replace('"C1"', '"C207"'))
        self.assertEqual(check_blocks(self.root, native=True), 1)
        pcb = destination / "Sensor_Input_RC_R1.kicad_pcb"
        pcb.write_text(pcb.read_text().replace('(net 1 "RC")', '', 2))
        with self.assertRaisesRegex(ValueError, "connectivity differs"):
            check_blocks(self.root, native=True)

    def test_empty_v2_manifest_is_valid_and_old_versions_are_rejected(self):
        shutil.rmtree(self.root / "parts/HLUPV-FIXTURE")
        (self.root / SYMBOL).unlink()
        (self.root / FOOTPRINT).unlink()
        (self.root / FOOTPRINTS / "Fixture_TwoPads.3dshapes/Fixture.step").unlink()
        commit_fixture(self.root)

        data = release_manifest(self.root, "v1.2.3")
        manifest = verify_release_manifest(self.root, "v1.2.3", data)
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["parts"], [])
        self.assertEqual(manifest["files"], {})

        old = data.replace(b'"schema_version": 2', b'"schema_version": 1')
        with self.assertRaisesRegex(ValueError, "requires version 2"):
            verify_release_manifest(self.root, "v1.2.3", old)

    def test_manifest_verification_rejects_unknown_versions(self):
        commit_fixture(self.root)
        with self.assertRaisesRegex(ValueError, "requires version 2"):
            verify_release_manifest(self.root, "v1.2.3", b'{"schema_version":3}')

    def test_v2_mechanical_artifact_is_attested_without_symbol_or_model(self):
        symbol = self.root / SYMBOL
        symbol.unlink()
        record = json.loads((self.root / RECORD).read_text())
        record.update(
            schema_version=2,
            record_type="artifact",
            artifact_type="mechanical",
        )
        record.pop("purchase_spec", None)
        record.pop("symbol", None)
        record["provenance"].pop("symbol")
        (self.root / RECORD).write_text(json.dumps(record))
        commit_fixture(self.root)

        manifest = json.loads(release_manifest(self.root, "v1.2.3"))
        item = manifest["parts"][0]
        self.assertEqual(item["record_type"], "artifact")
        self.assertIsNone(item["symbol"])
        self.assertIn(FOOTPRINT.as_posix(), item["assets"])
        self.assertNotIn(SYMBOL.as_posix(), manifest["files"])

    def test_v2_template_accepts_typed_generic_requirement_fields(self):
        record_path = self.root / RECORD
        record = json.loads(record_path.read_text())
        record.update(
            schema_version=2,
            record_type="template",
            template_type="component",
            instance_fields=[
                {
                    "name": "Current limit",
                    "type": "quantity",
                    "dimension": "current",
                    "unit": "A",
                    "comparison": "max",
                    "required": True,
                }
            ],
        )
        record.pop("purchase_spec")
        record_path.write_text(json.dumps(record))
        symbol = self.root / SYMBOL
        source = symbol.read_text().replace('"Value" "Fixture"', '"Value" ""')
        source = source.replace(
            '    (symbol "HLUPV-FIXTURE_R1_0_1"',
            '    (property "Current limit" "" (at 0 0 0) (effects (font (size 1 1))))\n'
            '    (symbol "HLUPV-FIXTURE_R1_0_1"',
        )
        symbol.write_text(source)

        records, _ = collect_library(self.root)
        self.assertEqual(records[0]["record_type"], "template")
        self.assertEqual(records[0]["template_type"], "component")

    def test_manifest_requires_a_clean_checkout_and_release_version(self):
        commit_fixture(self.root)
        with self.assertRaisesRegex(ValueError, "release tag"):
            release_manifest(self.root, "main")
        (self.root / RECORD).write_text("{}")
        with self.assertRaisesRegex(ValueError, "clean Git checkout"):
            release_manifest(self.root, "v1.2.3")

    def test_schematic_only_part_manifest_has_no_footprint_asset(self):
        make_footprintless(self.root)
        commit_fixture(self.root)
        manifest = json.loads(release_manifest(self.root, "v1.2.3"))
        self.assertIsNone(manifest["parts"][0]["footprint"])
        self.assertEqual(manifest["parts"][0]["assets"], [SYMBOL.as_posix()])
        self.assertEqual(set(manifest["files"]), {RECORD.as_posix(), SYMBOL.as_posix()})

        symbol = self.root / SYMBOL
        excluded = symbol.read_text()
        symbol.write_text(excluded.replace("(on_board no)", "(on_board yes)"))
        with self.assertRaisesRegex(ValueError, "Exclude from board"):
            collect_library(self.root)
        symbol.write_text(excluded)
        record = json.loads((self.root / RECORD).read_bytes())
        record["provenance"]["footprint"] = record["provenance"]["symbol"]
        (self.root / RECORD).write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "provenance"):
            collect_library(self.root)

    def test_passive_template_has_blank_instance_fields_and_no_purchase_spec(self):
        make_passive_template(self.root)
        records, _ = collect_library(self.root)
        self.assertEqual(records[0]["record_type"], "template")
        self.assertEqual(records[0]["template_type"], "resistor")

        record = json.loads((self.root / RECORD).read_text())
        record["instance_fields"] = ["Value", "Tolerance", "Voltage"]
        (self.root / RECORD).write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "instance_fields"):
            collect_library(self.root)

        make_passive_template(self.root, "capacitor")
        record = json.loads((self.root / RECORD).read_text())
        record["purchase_spec"] = "unexpected"
        (self.root / RECORD).write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "purchase_spec"):
            collect_library(self.root)

    def test_3d_model_is_a_manifest_asset_and_must_match_footprint_reference(self):
        make_3d_model(self.root)
        records, files = collect_library(self.root)
        model = FOOTPRINTS / "Fixture_TwoPads.3dshapes/Fixture.step"
        self.assertIn(model, files)
        self.assertIn(model.as_posix(), records[0]["assets"])
        commit = commit_fixture(self.root)
        check_frozen_files(self.root, commit)
        (self.root / model).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "immutable"):
            check_frozen_files(self.root, commit)

        make_3d_model(self.root)
        path = self.root / FOOTPRINT
        path.write_text(path.read_text().replace("Fixture.step", "missing.step"))
        with self.assertRaisesRegex(ValueError, "3D model references"):
            collect_library(self.root)

    def test_template_can_track_a_3d_model(self):
        make_passive_template(self.root)
        make_3d_model(self.root)
        records, files = collect_library(self.root)
        self.assertEqual(records[0]["record_type"], "template")
        self.assertIn(FOOTPRINTS / "Fixture_TwoPads.3dshapes/Fixture.step", files)

    def test_footprint_backed_record_requires_a_model(self):
        record_path = self.root / RECORD
        record = json.loads(record_path.read_text())
        record.pop("models")
        record_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "models"):
            collect_library(self.root)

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
        for table, directory in (("sym-lib-table", SYMBOLS), ("fp-lib-table", FOOTPRINTS), (BLOCK_TABLE, BLOCKS)):
            self.assertIn("${KIPRJMOD}/ecad-library/" + directory.as_posix(), (fresh / table).read_text())
            self.assertTrue((library / directory).is_dir())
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

    def test_native_block_layout_cannot_be_added_to_a_published_revision(self):
        first = self.root / BLOCKS / "Fixture_R1.kicad_block"
        first.mkdir()
        (first / "Fixture_R1.kicad_sch").write_text("(kicad_sch)")
        (first / "Fixture_R1.json").write_text('{"description": "Fixture", "keywords": "", "fields": {}}')
        (first / "README.md").write_text("Synthetic fixture assumptions.")
        self.assertEqual(check_blocks(self.root), 1)
        base = commit_fixture(self.root)

        second = self.root / BLOCKS / "Fixture_R2.kicad_block"
        second.mkdir()
        for file in first.iterdir():
            shutil.copyfile(file, second / file.name.replace("Fixture_R1", "Fixture_R2"))
        (second / "Fixture_R2.kicad_pcb").write_text("(kicad_pcb)")
        git(self.root, "add", ".")
        self.assertEqual(check_blocks(self.root), 2)
        check_frozen_files(self.root, base)

        (first / "Fixture_R1.kicad_pcb").write_text("(kicad_pcb)")
        git(self.root, "add", ".")
        with self.assertRaisesRegex(ValueError, "immutable"):
            check_frozen_files(self.root, base)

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
        (self.library / BLOCKS).mkdir(parents=True)

    def test_adds_shared_tables_to_a_new_project(self):
        changes = link_project(self.project, self.library)
        self.assertEqual({path.name for path in changes}, {"sym-lib-table", "fp-lib-table", BLOCK_TABLE})
        for path in changes:
            self.assertEqual(path.read_bytes(), (self.library / "templates/board" / path.name).read_bytes())
        self.assertIn("HLUPV_Drafts", (self.board / "sym-lib-table").read_text())
        self.assertIn(
            "HLUPV_DraftFootprints", (self.board / "fp-lib-table").read_text()
        )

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

    def test_conflict_leaves_all_tables_untouched(self):
        table = self.board / "fp-lib-table"
        original = b'(fp_lib_table (version 7) (lib (name "HLUPV_Footprints")(type "KiCad")(uri "other.pretty")))\n'
        table.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "register only HLUPV_Footprints"):
            link_project(self.project, self.library)
        self.assertFalse((self.board / "sym-lib-table").exists())
        self.assertFalse((self.board / BLOCK_TABLE).exists())
        self.assertEqual(table.read_bytes(), original)

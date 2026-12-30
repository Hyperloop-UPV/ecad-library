import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_library import (
    FIXTURE, FOOTPRINT, SYMBOL, commit_fixture, git, make_footprintless,
    make_passive_template,
)
from tools import approval
from tools.library import BLOCK_TABLE, LIBRARY_TABLES, ROOT, link_project, release_manifest
from tools.verify_board import Catalogue, check_library_sources, verify_board

TAG = "v1.2.3"
UUID = "55555555-0000-4000-8000-000000000001"
PLACEMENT = f"""(symbol (lib_id "HLUPV_Parts:HLUPV-FIXTURE_R1")
  (at 50.8 50.8 0) (unit 1) (in_bom no) (on_board yes) (dnp yes)
  (uuid "55555555-0000-4000-8000-000000000002")
  (property "Reference" "R1" (at 50.8 48.26 0))
  (property "Value" "Fixture" (at 50.8 53.34 0))
  (property "Footprint" "HLUPV_Footprints:Fixture_TwoPads" (at 50.8 50.8 0))
  (property "Part ID" "HLUPV-FIXTURE" (at 50.8 50.8 0))
  (property "Part Revision" "1" (at 50.8 50.8 0))
  (instances (project "Board" (path "/{UUID}" (reference "R1") (unit 1))))
)"""


def fixture_design(project):
    source = (FIXTURE / SYMBOL).read_text()
    symbol = source[source.index('(symbol "'):source.rindex(")")].replace(
        '(symbol "HLUPV-FIXTURE_R1"', '(symbol "HLUPV_Parts:HLUPV-FIXTURE_R1"')
    project.with_suffix(".kicad_sch").write_text(f"""(kicad_sch
      (version 20250114) (generator eeschema) (uuid "{UUID}") (paper "A4")
      (lib_symbols {symbol})
      (no_connect (at 46.99 50.8) (uuid "55555555-0000-4000-8000-000000000003"))
      (no_connect (at 54.61 50.8) (uuid "55555555-0000-4000-8000-000000000004"))
      {PLACEMENT}
      (sheet_instances (path "/" (page "1")))
    )""")
    source = (FIXTURE / FOOTPRINT).read_text()
    footprint = source[source.index("(attr"):].replace("REF**", "R1").replace("Fixture_TwoPads", "Fixture")
    footprint = footprint.replace("(at -1 0)", "(at -1 0 90)").replace("(at 1 0)", "(at 1 0 90)")
    project.with_suffix(".kicad_pcb").write_text(f"""(kicad_pcb
      (version 20241229) (generator pcbnew)
      (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (13 "F.Paste" user)
              (5 "F.SilkS" user) (1 "F.Mask" user) (35 "F.Fab" user) (25 "Edge.Cuts" user))
      (gr_rect (start 70 40) (end 90 60) (stroke (width 0.05) (type default))
        (fill no) (layer "Edge.Cuts"))
      (footprint "HLUPV_Footprints:Fixture_TwoPads" (layer "F.Cu") (at 80 50 90)
        {footprint}
    )""")


class BoardTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        self.board = root / "board"
        self.project = self.board / "design/Board.kicad_pro"
        self.project.parent.mkdir(parents=True)
        self.project.write_text("{}")
        self.sch = self.project.with_suffix(".kicad_sch")
        self.pcb = self.project.with_suffix(".kicad_pcb")
        fixture_design(self.project)
        self.upstream = root / "upstream"
        shutil.copytree(FIXTURE, self.upstream)
        shutil.copytree(ROOT / "templates/board", self.upstream / "templates/board")
        self.sha = commit_fixture(self.upstream)
        git(self.upstream, "tag", TAG)
        self.manifest = release_manifest(self.upstream, TAG)
        git(self.board, "init")
        git(self.board, "-c", "protocol.file.allow=always", "submodule", "add",
            str(self.upstream), "design/ecad-library")
        self.library = self.project.parent / "ecad-library"
        link_project(self.project, self.library)
        self.commit()
        self.enterContext(patch.object(approval, "REMOTE", str(self.upstream)))
        self.published = self.enterContext(patch.object(approval, "published_manifest", return_value=self.manifest))

    def commit(self):
        git(self.board, "add", ".")
        git(self.board, "commit", "-m", "Test design")

    def rejects(self, error):
        self.commit()
        with self.assertRaisesRegex(ValueError, error):
            verify_board(self.board)

    def add_local_draft(self):
        part_id = "HLUPV-DRAFT"
        footprint_name = f"HLUPV_DRAFT_{part_id}_R1"
        symbol_name = f"{part_id}_R1"
        draft_root = self.board / "design/drafts"
        record = json.loads((self.upstream / "parts/HLUPV-FIXTURE/1.json").read_bytes())
        record["part_id"] = part_id
        record["footprint"] = footprint_name
        record_path = draft_root / "parts" / part_id / "1.json"
        record_path.parent.mkdir(parents=True)
        record_path.write_text(json.dumps(record))

        symbol_lib = (self.upstream / SYMBOL).read_text()
        symbol_lib = symbol_lib.replace("HLUPV-FIXTURE", part_id)
        symbol_lib = symbol_lib.replace(
            "HLUPV_Footprints:Fixture_TwoPads",
            f"HLUPV_DraftFootprints:{footprint_name}",
        )
        symbol_path = (
            draft_root / "symbols/HLUPV_Drafts.kicad_symdir" / f"{symbol_name}.kicad_sym"
        )
        symbol_path.parent.mkdir(parents=True)
        symbol_path.write_text(symbol_lib)

        footprint = (self.upstream / FOOTPRINT).read_text()
        footprint = footprint.replace("Fixture_TwoPads", footprint_name)
        footprint = footprint.replace(
            "${KIPRJMOD}/ecad-library/footprints/HLUPV_Footprints.pretty/"
            f"{footprint_name}.3dshapes/Fixture.step",
            "${KIPRJMOD}/drafts/footprints/HLUPV_DraftFootprints.3dshapes/"
            f"{footprint_name}/Fixture.step",
        )
        footprint_path = (
            draft_root
            / "footprints/HLUPV_DraftFootprints.pretty"
            / f"{footprint_name}.kicad_mod"
        )
        footprint_path.parent.mkdir(parents=True)
        footprint_path.write_text(footprint)
        model_path = (
            draft_root
            / "footprints/HLUPV_DraftFootprints.3dshapes"
            / footprint_name
            / "Fixture.step"
        )
        model_path.parent.mkdir(parents=True)
        model_path.write_bytes(
            (self.upstream / "footprints/HLUPV_Footprints.pretty/"
             "Fixture_TwoPads.3dshapes/Fixture.step").read_bytes()
        )

        schematic = self.sch.read_text()
        schematic = schematic.replace(
            "HLUPV_Parts:HLUPV-FIXTURE_R1",
            f"HLUPV_Drafts:{symbol_name}",
        ).replace("HLUPV-FIXTURE_R1", symbol_name)
        schematic = schematic.replace(
            "HLUPV_Footprints:Fixture_TwoPads",
            f"HLUPV_DraftFootprints:{footprint_name}",
        ).replace('"Part ID" "HLUPV-FIXTURE"', f'"Part ID" "{part_id}"')
        self.sch.write_text(schematic)
        pcb = self.pcb.read_text().replace(
            "HLUPV_Footprints:Fixture_TwoPads",
            f"HLUPV_DraftFootprints:{footprint_name}",
        ).replace('"Part ID" "HLUPV-FIXTURE"', f'"Part ID" "{part_id}"')
        self.pcb.write_text(pcb)

    def test_wip_verifies_tracked_draft_assets_but_strict_mode_rejects_them(self):
        self.add_local_draft()
        self.commit()
        with self.assertRaisesRegex(ValueError, "provisional drafts"):
            verify_board(self.board)
        verify_board(self.board, allow_drafts=True)

    def test_orphan_draft_assets_never_pass(self):
        extra = self.board / "design/drafts/symbols/HLUPV_Drafts.kicad_symdir/Orphan.kicad_sym"
        extra.parent.mkdir(parents=True)
        extra.write_text("(kicad_symbol_lib)")
        self.commit()
        with self.assertRaisesRegex(ValueError, "provisional drafts"):
            verify_board(self.board)
        with self.assertRaisesRegex(ValueError, "no catalogue revision"):
            verify_board(self.board, allow_drafts=True)

    def test_release_and_draft_coexist_during_promotion(self):
        self.add_local_draft()
        folder = self.board / "design/drafts"
        for path in sorted(folder.rglob("*"), reverse=True):
            if path.is_file():
                path.write_bytes(path.read_bytes().replace(b"HLUPV-DRAFT", b"HLUPV-FIXTURE"))
            path.rename(path.with_name(path.name.replace("HLUPV-DRAFT", "HLUPV-FIXTURE")))
        for path in (self.sch, self.pcb):
            path.write_text(path.read_text().replace("HLUPV-DRAFT", "HLUPV-FIXTURE"))
        self.commit()
        verify_board(self.board, allow_drafts=True)
        cat = Catalogue(self.upstream, json.loads(release_manifest(self.upstream, TAG)),
                        board=self.board, allow_drafts=True)
        fields = {"Part ID": "HLUPV-FIXTURE", "Part Revision": "1"}
        self.assertNotEqual(cat.resolve(fields, "draft", "HLUPV_Drafts:X")[2][1],
                            cat.resolve(fields, "released", "HLUPV_Parts:X")[2][1])
        footprint = next(folder.rglob("*.kicad_mod"))
        footprint.write_text(footprint.read_text().replace('(pad "2"', '(pad "3"'))
        self.commit()
        with self.assertRaisesRegex(ValueError, "missing pad"):
            verify_board(self.board, allow_drafts=True)

    def test_electrical_artifact_is_a_schematic_and_pcb_pair(self):
        path = self.upstream / "parts/HLUPV-FIXTURE/1.json"
        record = json.loads(path.read_bytes())
        record.pop("purchase_spec")
        record.update(schema_version=2, record_type="artifact", artifact_type="electrical",
                      symbol="HLUPV-FIXTURE_R1")
        path.write_text(json.dumps(record))
        commit_fixture(self.upstream)
        cat = Catalogue(self.upstream, json.loads(release_manifest(self.upstream, TAG)))
        from tools.verify_board import schematic_parts, check_pcb
        parts = schematic_parts(self.project, cat, {self.sch})
        self.assertTrue(check_pcb(self.pcb, cat, parts))
        self.pcb.write_text(self.pcb.read_text().replace('(attr smd)', '(attr smd) '
                            '(property "Part ID" "HLUPV-FIXTURE") (property "Part Revision" "1")'))
        with self.assertRaisesRegex(ValueError, "PCB-only"):
            check_pcb(self.pcb, cat, {})
        fp = self.upstream / FOOTPRINT
        fp.write_text(fp.read_text().replace('(pad "2"', '(pad "3"'))
        commit_fixture(self.upstream)
        with self.assertRaisesRegex(ValueError, "missing pad"):
            release_manifest(self.upstream, TAG)

    def test_pcb_artifact_resolves_without_schematic_symbol(self):
        symbol = self.upstream / SYMBOL
        symbol.unlink()
        record_path = self.upstream / "parts/HLUPV-FIXTURE/1.json"
        record = json.loads(record_path.read_text())
        record.update(schema_version=2, record_type="artifact", artifact_type="mechanical")
        record.pop("purchase_spec")
        record["provenance"].pop("symbol")
        record_path.write_text(json.dumps(record))
        commit_fixture(self.upstream)
        manifest = release_manifest(self.upstream, TAG)

        catalogue = Catalogue(self.upstream, json.loads(manifest))
        entry, symbol, footprint = catalogue.resolve(
            {"Part ID": "HLUPV-FIXTURE", "Part Revision": "1"}, "Board.kicad_pcb:MH1"
        )
        self.assertEqual(entry["record_type"], "artifact")
        self.assertIsNone(symbol)
        self.assertIsNotNone(footprint)

    def test_fresh_checkout_loads_the_exact_approved_commit(self):
        git(self.board, "submodule", "deinit", "-f", "--all")
        verify_board(self.board)
        self.assertEqual(git(self.library, "rev-parse", "HEAD"), self.sha)
        self.assertEqual(self.published.call_args.args[:2], (TAG, self.sha))

    def test_draft_pin_and_untrusted_manifest_are_blocked(self):
        self.published.return_value = b'{"approval_status":"approved"}'
        with self.assertRaisesRegex(ValueError, "attested manifest"):
            verify_board(self.board)
        git(self.upstream, "tag", "-d", TAG)
        with self.assertRaisesRegex(ValueError, "draft"):
            verify_board(self.board)

    def test_unavailable_attestation_is_blocked(self):
        self.published.side_effect = subprocess.CalledProcessError(1, ["gh", "attestation"])
        with self.assertRaisesRegex(ValueError, "unverified library commit"):
            verify_board(self.board)

    def test_alternate_remote_is_blocked(self):
        git(self.board, "config", "-f", ".gitmodules", "submodule.design/ecad-library.url", "other")
        self.rejects("canonical submodule URL")

    def test_locally_changed_approved_file_is_blocked(self):
        (self.library / FOOTPRINT).write_text("(changed)")
        with self.assertRaisesRegex(ValueError, "clean"):
            verify_board(self.board)

    def test_dnp_and_bom_exclusions_do_not_exempt_a_part(self):
        self.sch.write_text(self.sch.read_text().replace('Revision" "1"', 'Revision" "10"'))
        self.rejects("R1 base: unverified")

    def test_variant_must_also_be_verified(self):
        variant = '(variant (name "Test") (dnp yes) (field (name "Part ID") (value "HLUPV-DRAFT")))'
        self.sch.write_text(self.sch.read_text().replace('(reference "R1")', f'(reference "R1") {variant}'))
        self.rejects("R1 Test: unverified")

    def test_edited_cached_pin_is_blocked(self):
        self.sch.write_text(self.sch.read_text().replace("pin passive", "pin output"))
        self.rejects("cached pins")

    def test_edited_pad_is_blocked(self):
        self.pcb.write_text(self.pcb.read_text().replace("(size 1 1)", "(size 1 2)"))
        self.rejects("pads differ")

    def test_board_only_footprint_needs_its_own_identity(self):
        self.pcb.write_text(self.pcb.read_text().replace('"R1"', '"J1"'))
        self.rejects("J1 base: unverified")

    def test_pcb_variant_cannot_override_the_part(self):
        variant = '(variant (name "Lab") (field (name "Part Revision") (value "2")))'
        self.pcb.write_text(self.pcb.read_text().replace("(attr smd)", f"(attr smd) {variant}"))
        self.rejects("R1 Lab: PCB Part Revision disagrees")

    def test_repeated_reference_must_have_one_identity(self):
        other = PLACEMENT.replace("(unit 1)", "(unit 2)").replace('"Fixture"', '"Unknown"')
        self.sch.write_text(self.sch.read_text().replace("(sheet_instances", f"{other} (sheet_instances"))
        self.rejects("Value differs")

    def test_missing_sheet_is_blocked(self):
        sheet = f'(sheet (uuid "{UUID}") (property "Sheetfile" "Missing.kicad_sch"))'
        self.sch.write_text(self.sch.read_text().replace("(sheet_instances", f"{sheet} (sheet_instances"))
        self.rejects("missing, external or recursive sheet")

    def test_repeated_sheet_checks_each_instance(self):
        second = UUID[:-1] + "3"
        path = f'(path "/{UUID}/{second}" (reference "R2") (unit 1) (variant (name "Lab") ' \
               '(field (name "Part Revision") (value "99"))))'
        child = self.sch.read_text().replace(f'(path "/{UUID}"', f'{path} (path "/{UUID}/{UUID}"')
        self.sch.with_name("Child.kicad_sch").write_text(child)
        sheets = "".join(f'(sheet (uuid "{uid}") (property "Sheetfile" "Child.kicad_sch"))'
                         for uid in (UUID, second))
        self.sch.write_text(f'(kicad_sch (uuid "{UUID}") (lib_symbols) {sheets})')
        self.rejects("Child.kicad_sch:R2 Lab: unverified")

    def test_bom_only_symbol_is_still_verified(self):
        self.sch.write_text(self.sch.read_text().replace(
            "(in_bom no) (on_board yes) (dnp yes)", "(in_bom yes) (on_board no) (dnp no)"))
        self.pcb.write_text(self.pcb.read_text().split("(footprint ")[0] + ")")
        self.commit()
        verify_board(self.board)
        self.sch.write_text(self.sch.read_text().replace('Revision" "1"', 'Revision" "10"'))
        self.rejects("R1 base: unverified")

    def test_schematic_only_part_requires_exclusion_and_no_pcb_footprint(self):
        make_footprintless(self.upstream)
        git(self.upstream, "add", "-A")
        git(self.upstream, "commit", "-m", "Schematic-only fixture")
        tag = "v1.2.4"
        git(self.upstream, "tag", tag)
        self.published.return_value = release_manifest(self.upstream, tag)
        git(self.library, "fetch", "origin", f"refs/tags/{tag}:refs/tags/{tag}")
        git(self.library, "switch", "--detach", tag)

        with_footprint = self.pcb.read_text()
        pcb = with_footprint.split("(footprint ")[0] + ")"
        self.pcb.write_text(pcb)
        schematic = self.sch.read_text().replace("(on_board yes)", "(on_board no)").replace(
            '"Footprint" "HLUPV_Footprints:Fixture_TwoPads"', '"Footprint" ""')
        self.sch.write_text(schematic)
        self.commit()
        verify_board(self.board)

        self.sch.write_text(schematic.replace("(on_board no)", "(on_board yes)"))
        self.rejects("Exclude from board")

        variant = '(variant (name "Lab") (field (name "Footprint") (value "MappedFootprint")))'
        self.sch.write_text(schematic.replace('(reference "R1")', f'(reference "R1") {variant}'))
        self.rejects("R1 Lab: expected footprint")

        self.sch.write_text(schematic)
        self.pcb.write_text(with_footprint)
        self.rejects("schematic-only part cannot have a PCB footprint")

    def test_unapproved_purchasing_selection_is_blocked(self):
        self.sch.write_text(self.sch.read_text().replace(
            "(instances (project", '(property "Manufacturer" "Unknown") '
            '(property "MPN" "NotApproved") (instances (project'))
        self.rejects("unapproved manufacturer")

    def test_passive_template_uses_schematic_instance_fields(self):
        make_passive_template(self.upstream)
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-m", "Add resistor template fixture")
        tag = "v1.2.4"
        git(self.upstream, "tag", tag)
        self.published.return_value = release_manifest(self.upstream, tag)
        git(self.library, "fetch", "origin", f"refs/tags/{tag}:refs/tags/{tag}")
        git(self.library, "switch", "--detach", tag)

        placement = PLACEMENT.replace(
            '(property "Value" "Fixture"', '(property "Value" "100R"'
        ).replace(
            '(property "Footprint" "HLUPV_Footprints:Fixture_TwoPads"',
            '(property "Tolerance" "5%" (at 50.8 55.88 0)) '
            '(property "Voltage" "50V" (at 50.8 58.42 0)) '
            '(property "Power" "100mW" (at 50.8 60.96 0)) '
            '(property "Footprint" "HLUPV_Footprints:Fixture_TwoPads"',
        )
        self.sch.write_text(self.sch.read_text().replace(PLACEMENT, placement))
        self.pcb.write_text(self.pcb.read_text().replace('"Value" "Fixture"', '"Value" "100R"'))
        self.commit()
        verify_board(self.board)

        original = self.sch.read_text()
        self.sch.write_text(original.replace('"Value" "100R"', '"Value" "arbitrary"'))
        self.rejects("invalid passive Value")
        self.sch.write_text(original)
        self.commit()
        for field, value in (("Tolerance", ""), ("Voltage", "12V"), ("Power", "1/8W")):
            text = self.sch.read_text()
            pattern = f'(property "{field}" "'
            start = text.index(pattern) + len(pattern)
            end = text.index('"', start)
            previous = text[start:end]
            replacement = "" if field == "Tolerance" else value
            self.sch.write_text(text[:start] + replacement + text[end:])
            error = "non-empty Tolerance" if field == "Tolerance" else (
                "Power must be a quantity" if field == "Power" else None
            )
            if error:
                self.rejects(error)
            else:
                self.commit()
                verify_board(self.board)
            text = self.sch.read_text()
            start = text.index(pattern) + len(pattern)
            end = text.index('"', start)
            self.sch.write_text(text[:start] + previous + text[end:])
            self.commit()

    def test_capacitor_template_requires_dielectric_in_the_schematic(self):
        make_passive_template(self.upstream, "capacitor")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-m", "Add capacitor template fixture")
        tag = "v1.2.4"
        git(self.upstream, "tag", tag)
        self.published.return_value = release_manifest(self.upstream, tag)
        git(self.library, "fetch", "origin", f"refs/tags/{tag}:refs/tags/{tag}")
        git(self.library, "switch", "--detach", tag)

        placement = PLACEMENT.replace(
            '(property "Value" "Fixture"', '(property "Value" "47p"'
        ).replace(
            '(property "Footprint" "HLUPV_Footprints:Fixture_TwoPads"',
            '(property "Tolerance" "10%" (at 50.8 55.88 0)) '
            '(property "Voltage" "100V" (at 50.8 58.42 0)) '
            '(property "Dielectric" "C0G" (at 50.8 60.96 0)) '
            '(property "Footprint" "HLUPV_Footprints:Fixture_TwoPads"',
        )
        self.sch.write_text(self.sch.read_text().replace(PLACEMENT, placement))
        self.pcb.write_text(self.pcb.read_text().replace('"Value" "Fixture"', '"Value" "47p"'))
        self.commit()
        verify_board(self.board)

        text = self.sch.read_text()
        start = text.index('(property "Dielectric" "') + len('(property "Dielectric" "')
        end = text.index('"', start)
        self.sch.write_text(text[:start] + text[end:])
        self.rejects("non-empty Dielectric")

    def test_generic_template_requires_custom_fields_in_the_schematic(self):
        make_passive_template(self.upstream, "component")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-m", "Add generic template fixture")
        tag = "v1.2.5"
        git(self.upstream, "tag", tag)
        self.published.return_value = release_manifest(self.upstream, tag)
        git(self.library, "fetch", "origin", f"refs/tags/{tag}:refs/tags/{tag}")
        git(self.library, "switch", "--detach", tag)

        placement = PLACEMENT.replace(
            '(property "Value" "Fixture"',
            '(property "Current limit" "2A" (at 50.8 55.88 0)) '
            '(property "Voltage rating" "12V" (at 50.8 58.42 0)) '
            '(property "Value" "Fixture"',
        )
        self.sch.write_text(self.sch.read_text().replace(PLACEMENT, placement))
        self.commit()
        verify_board(self.board)

        text = self.sch.read_text()
        pcb = self.pcb.read_text()
        self.pcb.write_text(pcb.replace("(attr smd)", '(attr smd) (property "Current limit" "3A")'))
        self.rejects("PCB Current limit disagrees")
        self.pcb.write_text(pcb)
        other = placement.replace('(unit 1)', '(unit 2)').replace('"2A"', '"3A"')
        self.sch.write_text(text.replace(placement, placement + other))
        self.rejects("inconsistent multi-unit Current limit")
        start = text.index('(property "Current limit" "') + len('(property "Current limit" "')
        end = text.index('"', start)
        self.sch.write_text(text[:start] + text[end:])
        self.rejects("non-empty Current limit")

    def test_project_cannot_redirect_verified_library(self):
        path = self.project.parent / "sym-lib-table"
        path.write_text(path.read_text().replace("ecad-library/", "other/"))
        self.rejects("register only HLUPV_Parts")

    def test_extra_library_is_blocked_even_if_no_parts_use_it(self):
        path = self.project.parent / "fp-lib-table"
        extra = '(lib (name "Other")(type "KiCad")(uri "${KIPRJMOD}/extra.pretty"))'
        path.write_text(path.read_text().rstrip()[:-1] + extra + ")")
        self.rejects("register only HLUPV_Footprints")
        self.published.assert_not_called()

    def test_unregistered_board_owned_symbol_is_blocked(self):
        (self.board / "extra.kicad_sym").write_bytes((FIXTURE / SYMBOL).read_bytes())
        self.rejects("component definitions belong in ecad-library")
        self.published.assert_not_called()

    def test_board_cannot_store_component_libraries_or_catalogue_records(self):
        tables = {self.project.parent / name for name in LIBRARY_TABLES}
        for name in ("design/test.KICAD_MOD", "old.pretty/.gitkeep", "x.kicad_symdir/README",
                     "parts/HLUPV-FIXTURE/1.json", "other.kicad_dbl", "backup/sym-lib-table",
                     "local.kicad_blocks/Fixture_R1.kicad_block/Fixture_R1.kicad_pcb",
                     "backup/design-block-lib-table"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "definitions|unexpected|design block libraries"):
                check_library_sources(self.board, self.project, tables | {self.board / name})
        model = self.board / "simulation.lib"
        model.write_text("* SPICE model")
        check_library_sources(self.board, self.project, tables | {model})
        model.write_text("EESchema-LIBRARY Version 2.4")
        with self.assertRaisesRegex(ValueError, "legacy component libraries"):
            check_library_sources(self.board, self.project, tables | {model})

    def test_design_block_table_must_point_to_shared_library(self):
        table = self.project.parent / BLOCK_TABLE
        table.write_text(table.read_text().replace("/ecad-library/", "/board-only/"))
        self.rejects("register only HLUPV_Blocks")
        self.published.assert_not_called()

    def test_disabled_mapping_is_rejected(self):
        path = self.project.parent / "sym-lib-table"
        path.write_text(path.read_text().replace('(options "")', "(disabled)"))
        self.rejects("keep HLUPV_Parts enabled")

    def test_power_symbol_needs_a_recognized_nonphysical_definition(self):
        definition = '(symbol "power:GND" (power global))'
        power = f"""(symbol (lib_id "power:GND") (property "Reference" "#PWR01")
          (instances (project "Board" (path "/{UUID}" (reference "#PWR01") (unit 1)))))"""
        source = self.sch.read_text().replace("(lib_symbols", f"(lib_symbols {definition}")
        self.sch.write_text(source.replace("(sheet_instances", f"{power} (sheet_instances"))
        self.commit()
        verify_board(self.board)
        self.sch.write_text(self.sch.read_text().replace("(power global)", ""))
        self.rejects("incomplete physical symbol")

    @unittest.skipUnless(shutil.which("kicad-cli"), "KiCad CLI is not installed")
    def test_kicad_reads_synthetic_board(self):
        config = str(self.board / "config")
        env = dict(os.environ, KICAD_CONFIG_HOME=config, XDG_CONFIG_HOME=config)
        for kind, source in (("sch", self.sch), ("pcb", self.pcb)):
            output = self.board / f"{kind}.json"
            subprocess.run(["kicad-cli", kind, "erc" if kind == "sch" else "drc",
                            "--format", "json", "-o", output, source], env=env, check=True, timeout=30)
            report = json.loads(output.read_text())
            self.assertEqual(report["source"], source.name)
            for section in report.get("sheets", [report]):
                self.assertEqual(section["violations"], [])


class PublicationTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("jq"), "jq is not installed")
    def test_release_gate_requires_the_imported_rules(self):
        workflow = (ROOT / ".github/workflows/release.yml").read_text()
        query = re.search(r"jq -se '(.*?)' >/dev/null", workflow, re.S).group(1)
        settings = json.loads((ROOT / ".github/rulesets/main.json").read_text())
        self.assertEqual(settings["bypass_actors"], [])
        self.assertEqual(settings["enforcement"], "active")
        rules = settings["rules"]
        for removed in [None, *rules]:
            remaining = [rule for rule in rules if rule != removed]
            result = subprocess.run(["jq", "-se", query], input=json.dumps(remaining),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, removed is None, removed)

    @patch("tools.approval.run")
    def test_only_stable_immutable_publications_are_eligible(self, run):
        release = {"tag_name": TAG, "immutable": True, "draft": False, "prerelease": False}
        with tempfile.TemporaryDirectory() as scratch:
            for change in ({"immutable": False}, {"draft": True}, {"prerelease": True}, {"tag_name": "other"}):
                run.return_value = json.dumps(release | change)
                with self.assertRaisesRegex(ValueError, "immutable"):
                    approval.published_manifest(TAG, "a" * 40, Path(scratch))
            run.return_value = json.dumps(release)
            (Path(scratch) / approval.MANIFEST).write_bytes(b"manifest")
            self.assertEqual(approval.published_manifest(TAG, "a" * 40, Path(scratch)), b"manifest")
            self.assertIn("refs/heads/main", run.call_args.args)
            self.assertIn("a" * 40, run.call_args.args)
            self.assertIn("Hyperloop-UPV/ecad-library/.github/workflows/release.yml", run.call_args.args)

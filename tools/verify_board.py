"""Verify physical parts in a single KiCad 10 board repository."""

import argparse
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import sexpdata
from jsonschema import Draft202012Validator

from tools.approval import board_pin, run, verify_release
from tools.library import (
    LIBRARY_TABLES, check_table, excluded_from_board, forms, read_kicad,
)


def one(node, name):
    matches = forms(node, name)
    if len(matches) != 1:
        raise ValueError(f"{node[0]}: expected exactly one {name}")
    return matches[0]


def properties(node):
    result = {}
    for prop in forms(node, "property"):
        if len(prop) < 3 or prop[1] in result:
            raise ValueError(f"{node[0]}: malformed or duplicate property")
        result[prop[1]] = prop[2]
    return result


def variants(node, fields):
    """Include the base and every override, regardless of BOM, placement or DNP flags."""
    yield "", fields
    seen = set()
    for variant in forms(node, "variant"):
        name = one(variant, "name")[1]
        if not name or name in seen:
            raise ValueError(f"duplicate or empty variant {name!r}")
        seen.add(name)
        overrides = {}
        for field in forms(variant, "field"):
            key = one(field, "name")[1]
            if key in overrides or key == "Reference":
                raise ValueError(f"{name}: ambiguous variant field {key!r}")
            overrides[key] = one(field, "value")[1]
        yield name, fields | overrides


def pin_signature(symbol):
    pins = []
    for unit in forms(symbol, "symbol"):
        unit_id = unit[1].rsplit("_", 2)[-2:]
        for pin in forms(unit, "pin"):
            pins.append((unit_id, str(pin[1]), str(pin[2]), one(pin, "number")[1],
                         one(pin, "name")[1], one(pin, "at")[1:], one(pin, "length")[1]))
    return sorted(pins)


def _positive_quantity(value, unit):
    match = re.fullmatch(r"(\d+(?:\.\d+)?|\.\d+)([pnumkM]?)" + unit, value)
    if not match:
        return False
    scale = {"": 0, "p": -12, "n": -9, "u": -6, "m": -3, "k": 3, "M": 6}
    number = Decimal(match[1]) * (Decimal(10) ** scale[match[2]])
    return number > 0


def pad_signature(footprint):
    """Compare pad geometry after undoing PCB placement and side changes."""
    flipped = one(footprint, "layer")[1] == "B.Cu"
    placement = forms(footprint, "at")
    rotation = placement[0][3] if placement and len(placement[0]) > 3 else 0
    pads = []
    for pad in forms(footprint, "pad"):
        at = one(pad, "at")
        angle = (at[3] if len(at) > 3 else 0) - rotation
        layers = one(pad, "layers")[1:]
        if flipped:
            layers = [("F." + s[2:] if s.startswith("B.") else "B." + s[2:]
                       if s.startswith("F.") else s) for s in layers]
        ignored = {"at", "layers", "net", "pinfunction", "pintype", "uuid", "tstamp",
                   "locked", "remove_unused_layers", "keep_end_layers"}
        geometry = sorted(sexpdata.dumps(item) for item in pad[4:]
                          if isinstance(item, list) and str(item[0]) not in ignored)
        pads.append((pad[1], str(pad[2]), str(pad[3]), at[1], -at[2] if flipped else at[2],
                     round((-angle if flipped else angle) % 360, 6), sorted(layers), geometry))
    return sorted(pads)


class Catalogue:
    def __init__(self, library, manifest, *, board=None, allow_drafts=False):
        self.library = library
        self.entries = {(r["part_id"], str(r["revision"])): r for r in manifest["parts"]}
        self.cache = {}
        self.provisional = set()
        if board is not None:
            self._add_board_drafts(board, allow_drafts)

    def _add_board_drafts(self, board, allow_drafts):
        folder = board / "design/drafts/parts"
        paths = sorted(folder.glob("*/*.json")) if folder.is_dir() else []
        if paths and not allow_drafts:
            raise ValueError(
                "board contains provisional drafts; resolve them before merging to main"
            )
        schema_path = Path(__file__).resolve().parents[1] / "schemas/part.schema.json"
        schema = json.loads(schema_path.read_bytes())
        validator = Draft202012Validator(
            schema, format_checker=Draft202012Validator.FORMAT_CHECKER
        )
        for path in paths:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"{path}: draft records must be regular files")
            try:
                record = json.loads(path.read_bytes())
            except (ValueError, UnicodeDecodeError) as error:
                raise ValueError(f"{path}: invalid draft JSON: {error}") from error
            if issue := next(validator.iter_errors(record), None):
                raise ValueError(f"{path} {issue.json_path}: {issue.message}")
            part_id, revision = record["part_id"], str(record["revision"])
            key = (part_id, revision)
            if key in self.entries:
                raise ValueError(f"{path}: draft duplicates released identity {key}")
            expected = folder / part_id / f"{revision}.json"
            if path != expected:
                raise ValueError(f"{path}: draft identity does not match its path")

            symbol_name = f"{part_id}_R{revision}"
            symbol_path = (
                board / "design/drafts/symbols/HLUPV_Drafts.kicad_symdir"
                / f"{symbol_name}.kicad_sym"
            )
            symbol_exists = symbol_path.is_file()
            if symbol_path.is_symlink():
                raise ValueError(f"{symbol_path}: draft symbols must be regular files")
            if record.get("record_type") != "artifact" or record.get("symbol") is not None:
                if not symbol_exists:
                    raise ValueError(f"{symbol_path}: missing draft symbol")

            draft_assets = [path.relative_to(board)]
            if symbol_exists:
                draft_assets.append(symbol_path.relative_to(board))
            footprint_name = record["footprint"]
            footprint_identity = None
            if footprint_name is not None:
                footprint_identity = f"HLUPV_DraftFootprints:{footprint_name}"
                footprint_path = (
                    board / "design/drafts/footprints/HLUPV_DraftFootprints.pretty"
                    / f"{footprint_name}.kicad_mod"
                )
                if footprint_path.is_symlink() or not footprint_path.is_file():
                    raise ValueError(f"{footprint_path}: missing or linked draft footprint")
                draft_assets.append(footprint_path.relative_to(board))
                for model_name in record.get("models", []):
                    model_path = (
                        board / "design/drafts/footprints/"
                        "HLUPV_DraftFootprints.3dshapes" / footprint_name / model_name
                    )
                    if model_path.is_symlink() or not model_path.is_file():
                        raise ValueError(f"{model_path}: missing or linked draft model")
                    draft_assets.append(model_path.relative_to(board))

            symbol_identity = (
                f"HLUPV_Drafts:{symbol_name}" if symbol_exists else None
            )
            if symbol_exists:
                cached_lib = read_kicad(
                    symbol_path.read_bytes(), "kicad_symbol_lib", symbol_path
                )
                symbol = one(cached_lib, "symbol")
                if symbol[1] != symbol_name:
                    raise ValueError(f"{symbol_path}: draft symbol name differs from its identity")
                if properties(symbol).get("Footprint", "") != (footprint_identity or ""):
                    raise ValueError(f"{symbol_path}: draft symbol footprint does not match its table")
            if footprint_name is not None:
                footprint = read_kicad(footprint_path.read_bytes(), "footprint", footprint_path)
                if footprint[1] != footprint_name:
                    raise ValueError(f"{footprint_path}: draft footprint name differs from its identity")
                actual_models = {
                    item[1]
                    for item in forms(footprint, "model")
                    if len(item) > 1 and isinstance(item[1], str)
                }
                expected_models = {
                    "${KIPRJMOD}/drafts/footprints/HLUPV_DraftFootprints.3dshapes/"
                    f"{footprint_name}/{model_name}"
                    for model_name in record.get("models", [])
                }
                if actual_models != expected_models:
                    raise ValueError(f"{footprint_path}: draft model paths differ from its record")
            self.entries[key] = {
                "part_id": part_id,
                "revision": record["revision"],
                "record_type": record.get("record_type", "part"),
                "template_type": record.get("template_type"),
                "record": path.relative_to(board).as_posix(),
                "symbol": symbol_identity,
                "footprint": footprint_identity,
                "assets": [asset.as_posix() for asset in draft_assets],
                "_root": board,
            }
            self.provisional.add(key)

    def resolve(self, fields, location):
        key = fields.get("Part ID"), fields.get("Part Revision")
        if key not in self.entries:
            raise ValueError(f"{location}: unverified Part ID / Part Revision {key!r}")
        entry = self.entries[key]
        if key not in self.cache:
            source_root = entry.get("_root", self.library)
            assets = [source_root / path for path in entry["assets"]]
            symbol_files = [path for path in assets if path.suffix == ".kicad_sym"]
            if len(symbol_files) > 1:
                raise ValueError(f"{location}: release manifest has multiple symbols")
            footprint_files = [path for path in assets if path.suffix == ".kicad_mod"]
            footprint = None
            if footprint_files:
                if len(footprint_files) != 1:
                    raise ValueError(f"{location}: release manifest has multiple footprints")
                path = footprint_files[0]
                footprint = read_kicad(path.read_bytes(), "footprint", path)
            symbol = None
            if symbol_files:
                path = symbol_files[0]
                symbol = one(read_kicad(path.read_bytes(), "kicad_symbol_lib", path), "symbol")
            self.cache[key] = (
                json.loads((source_root / entry["record"]).read_bytes()),
                symbol,
                footprint,
            )
        record, symbol, footprint = self.cache[key]
        if record.get("record_type") == "artifact":
            if symbol is not None or not footprint:
                raise ValueError(f"{location}: PCB artifacts require a footprint and no schematic symbol")
            return entry, None, footprint
        if record.get("record_type") == "template":
            template_fields = record["instance_fields"]
            if fields.get("Manufacturer") or fields.get("MPN"):
                raise ValueError(f"{location}: template instances cannot claim an approved manufacturer/MPN")
            for descriptor in template_fields:
                typed = isinstance(descriptor, dict)
                name = descriptor["name"] if typed else descriptor
                value = fields.get(name, "").strip()
                required = descriptor["required"] if typed else True
                if required and not value:
                    raise ValueError(f"{location}: template instance needs a non-empty {name} field")
                if not value:
                    continue
                if typed and descriptor["type"] == "enum" and value not in descriptor["allowed_values"]:
                    raise ValueError(f"{location}: {name} must be one of {descriptor['allowed_values']}")
                if typed and descriptor["type"] == "bool" and value.casefold() not in {"true", "false"}:
                    raise ValueError(f"{location}: {name} must be true or false")
                if typed and descriptor["type"] == "quantity":
                    if not _positive_quantity(value, descriptor["unit"]):
                        raise ValueError(f"{location}: {name} must be a positive quantity in {descriptor['unit']}")
                if typed and descriptor["type"] == "text" and not value.strip():
                    raise ValueError(f"{location}: {name} must not be blank")
                if record["template_type"] in {"resistor", "capacitor"} and name == "Tolerance":
                    if not re.fullmatch(r"(?:\d+(?:\.\d+)?|\.\d+)%", value):
                        raise ValueError(f"{location}: Tolerance must be a percentage such as 5%")
                    tolerance = Decimal(value[:-1])
                    if not 0 < tolerance <= 100:
                        raise ValueError(f"{location}: Tolerance must be greater than 0% and at most 100%")
                if record["template_type"] in {"resistor", "capacitor"} and name in {"Voltage", "Power"}:
                    unit = "V" if name == "Voltage" else "W"
                    if not _positive_quantity(value, unit):
                        raise ValueError(f"{location}: {name} must be a quantity such as 16V or 100mW")
                if record["template_type"] == "capacitor" and name == "Dielectric" and not re.fullmatch(r"[A-Za-z0-9]+", value):
                    raise ValueError(f"{location}: Dielectric must be an identifier such as X7R or C0G")
        else:
            choices = record.get("manufacturer_parts", [])
            if choices or "MPN" in fields or "Manufacturer" in fields:
                choice = {"manufacturer": fields.get("Manufacturer"), "mpn": fields.get("MPN")}
                if choice not in choices:
                    raise ValueError(f"{location}: unapproved manufacturer/MPN for {key}")
            if "Value" in fields and fields["Value"] != properties(symbol).get("Value"):
                raise ValueError(f"{location}: Value differs from {entry['symbol']}")
        return entry, symbol, footprint


def check_library_sources(board, project, paths):
    # Git lists the submodule as one entry. Its shared assets are never board files.
    tables = {project.parent / name for name in LIBRARY_TABLES}
    for path in sorted(paths):
        relative = path.relative_to(board)
        suffix = path.suffix.lower()
        parts = relative.parts
        draft_local = bool(
            len(parts) >= 3
            and parts[:2] == ("design", "drafts")
            and (
                (parts[2] == "parts" and len(parts) == 5 and suffix == ".json")
                or (
                    parts[2] == "symbols"
                    and parts[3:4] == ("HLUPV_Drafts.kicad_symdir",)
                    and suffix == ".kicad_sym"
                    and len(parts) == 5
                )
                or (
                    parts[2] == "footprints"
                    and parts[3:4] == ("HLUPV_DraftFootprints.pretty",)
                    and suffix == ".kicad_mod"
                    and len(parts) == 5
                )
                or (
                    parts[2] == "footprints"
                    and parts[3:4] == ("HLUPV_DraftFootprints.3dshapes",)
                    and len(parts) == 6
                    and suffix in {".step", ".stp", ".wrl"}
                )
                or (parts[-1] == ".gitkeep" and len(parts) <= 6)
            )
        )
        if parts[:2] == ("design", "drafts") and not draft_local:
            raise ValueError(f"{relative}: unexpected board-local draft file")
        if path.name.lower() in LIBRARY_TABLES and path not in tables:
            raise ValueError(f"{relative}: unexpected KiCad library table")
        if any(part.lower().endswith((".kicad_blocks", ".kicad_block")) for part in relative.parts):
            raise ValueError(f"{relative}: design block libraries belong in ecad-library")
        if (suffix in {".kicad_sym", ".kicad_mod", ".kicad_dbl", ".kicad_httplib"}
                or any(part.lower().endswith((".pretty", ".kicad_symdir")) for part in relative.parts)
                or re.search(r"(^|/)parts/HLUPV-[^/]+/[0-9]+\.json$", relative.as_posix(), re.I)) and not draft_local:
            raise ValueError(f"{relative}: component definitions belong in ecad-library")
        # SPICE models can also use .lib. Identify legacy KiCad files by their headers.
        if suffix in {".lib", ".mod"} and path.is_file():
            with path.open("rb") as stream:
                if stream.read(64).startswith((b"EESchema-LIBRARY", b"PCBNEW-LibModule")):
                    raise ValueError(f"{relative}: legacy component libraries are not allowed")
    for table in sorted(tables):
        if table not in paths:
            raise ValueError(f"{table}: commit the shared library tables beside the project")
        check_table(table)


def schematic_parts(project, catalogue, sheets):
    placements = {}
    documents = {}

    def visit(path, parent, ancestors):
        if path not in sheets or path in ancestors:
            raise ValueError(f"{path}: missing, external or recursive sheet")
        if path not in documents:
            documents[path] = read_kicad(path.read_bytes(), "kicad_sch", path)
        sheet = documents[path]
        instance = parent or "/" + one(sheet, "uuid")[1]
        cached = forms(one(sheet, "lib_symbols"), "symbol")
        symbols = {item[1]: item for item in cached}
        if len(symbols) != len(cached):
            raise ValueError(f"{path}: duplicate cached symbol")
        for symbol in forms(sheet, "symbol"):
            fields = properties(symbol)
            lib_id = one(symbol, "lib_id")[1]
            name = one(symbol, "lib_name")[1] if forms(symbol, "lib_name") else lib_id
            definition = symbols.get(name)
            if definition is None:
                raise ValueError(f"{path}: missing cached definition of {name}")
            paths = [p for prj in forms(one(symbol, "instances"), "project")
                     for p in forms(prj, "path") if p[1] == instance]
            if len(paths) != 1:
                raise ValueError(f"{path}: cannot resolve {lib_id} in sheet instance {instance}")
            ref = one(paths[0], "reference")[1]
            if (lib_id.startswith("power:") and forms(definition, "power")
                    and re.fullmatch(r"#(?:PWR|FLG)\d+", ref) and not fields.get("Footprint")
                    and not fields.get("Part ID") and not forms(paths[0], "variant")):
                continue
            if "?" in ref or not ref or "Value" not in fields:
                raise ValueError(f"{path}: incomplete physical symbol {ref!r}")
            for variant, values in variants(paths[0], fields):
                location = f"{path.name}:{ref} {variant or 'base'}"
                entry, approved, _ = catalogue.resolve(values, location)
                if entry["record_type"] == "artifact":
                    raise ValueError(f"{location}: catalogue artifacts are PCB-only and cannot be placed in a schematic")
                if not variant and lib_id != entry["symbol"]:
                    raise ValueError(f"{location}: expected {entry['symbol']}, got {lib_id}")
                if entry["footprint"] is None and not excluded_from_board(symbol):
                    raise ValueError(f"{location}: a part without a footprint must have Exclude from board enabled")
                if values.get("Footprint", "") != (entry["footprint"] or ""):
                    raise ValueError(f"{location}: expected footprint {entry['footprint']}")
                if pin_signature(definition) != pin_signature(approved) or forms(definition, "extends"):
                    raise ValueError(f"{location}: cached pins differ from {entry['symbol']}")
                previous = placements.setdefault(ref, {}).setdefault(variant, values)
                for key in (
                    "Part ID", "Part Revision", "Footprint", "Manufacturer", "MPN", "Value",
                    "Tolerance", "Voltage", "Power", "Dielectric",
                ):
                    if previous.get(key) != values.get(key):
                        raise ValueError(f"{location}: inconsistent multi-unit {key}")
        for child in forms(sheet, "sheet"):
            filename = one_sheet_file(child)
            child_path = (path.parent / filename).resolve()
            visit(child_path, instance + "/" + one(child, "uuid")[1], ancestors | {path})

    visit(project.with_suffix(".kicad_sch"), "", set())
    if missing := sheets - documents.keys():
        raise ValueError(f"unvisited schematic files: {sorted(missing)}")
    return placements


def one_sheet_file(sheet):
    names = [v for k, v in properties(sheet).items() if k.lower().replace(" ", "") == "sheetfile"]
    if len(names) != 1:
        raise ValueError("sheet must have one Sheetfile property")
    return names[0]


def check_pcb(path, catalogue, placements):
    board = read_kicad(path.read_bytes(), "kicad_pcb", path)
    if forms(board, "module"):
        raise ValueError(f"{path}: legacy modules must be converted to KiCad 10 footprints")
    seen = set()
    for part in forms(board, "footprint"):
        fields = properties(part)
        ref = fields.get("Reference")
        if not ref or "?" in ref or ref in seen:
            raise ValueError(f"{path.name}: missing, unannotated or duplicate footprint {ref!r}")
        seen.add(ref)
        pcb_variants = dict(variants(part, fields))
        symbol = placements.get(ref, {})
        for name in sorted(pcb_variants.keys() | symbol.keys()):
            location = f"{path.name}:{ref} {name or 'base'}"
            placed = pcb_variants.get(name, fields)
            schematic = symbol.get(name, symbol.get(""))
            entry, _, approved = catalogue.resolve(schematic or placed, location)
            if approved is None:
                raise ValueError(f"{location}: a schematic-only part cannot have a PCB footprint")
            if schematic is None and entry["record_type"] != "artifact":
                raise ValueError(f"{location}: a PCB-only footprint needs an approved artifact identity")
            if schematic and entry["record_type"] == "artifact":
                raise ValueError(f"{location}: PCB artifacts cannot be placed in a schematic")
            if schematic:
                for key in (
                    "Part ID", "Part Revision", "Manufacturer", "MPN", "Value", "Footprint",
                    "Tolerance", "Voltage", "Power", "Dielectric",
                ):
                    if key in placed and placed[key] != schematic.get(key):
                        raise ValueError(f"{location}: PCB {key} disagrees with schematic")
            if (part[1] != entry["footprint"] or placed.get("Footprint", part[1]) != part[1]
                    or pad_signature(part) != pad_signature(approved)):
                raise ValueError(f"{location}: footprint or pads differ from {entry['footprint']}")
    return seen


def verify_board(board, *, allow_drafts=False):
    if run("git", "rev-parse", "--show-toplevel", cwd=board) != str(board):
        raise ValueError("pass the root of the board repository")
    if run("git", "status", "--porcelain", cwd=board):
        raise ValueError("verify a clean, committed board checkout")
    paths = {board / item for item in run("git", "ls-files", "-z", cwd=board).split("\0") if item}
    if any(path.is_symlink() for path in paths):
        raise ValueError("symlinks are unsupported in board repositories")
    projects = [p for p in paths if p.suffix == ".kicad_pro"]
    if len(projects) != 1:
        raise ValueError("expected exactly one tracked KiCad project")
    project = projects[0]
    if {p for p in paths if p.suffix == ".kicad_pcb"} != {project.with_suffix(".kicad_pcb")}:
        raise ValueError(f"{project}: expected one matching PCB")
    check_library_sources(board, project, paths)
    library = project.parent / "ecad-library"
    manifest = verify_release(library, board_pin(board, project))
    catalogue = Catalogue(
        library, manifest, board=board, allow_drafts=allow_drafts
    )
    placements = schematic_parts(project, catalogue, {p for p in paths if p.suffix == ".kicad_sch"})
    footprints = check_pcb(project.with_suffix(".kicad_pcb"), catalogue, placements)
    suffix = f", {len(catalogue.provisional)} provisional drafts" if catalogue.provisional else ""
    print(f"Verified against {manifest['release_tag']}: {len(placements)} "
          f"schematic references, {len(footprints)} PCB footprints{suffix}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument(
        "--allow-drafts",
        action="store_true",
        help="allow tracked board-local draft identities for non-main WIP review",
    )
    try:
        args = parser.parse_args()
        verify_board(args.board.resolve(), allow_drafts=args.allow_drafts)
    except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Verified parts failed: {error}")

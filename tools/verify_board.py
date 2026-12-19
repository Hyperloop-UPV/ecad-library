"""Verify physical parts in a single KiCad 10 board repository."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import sexpdata

from tools.approval import board_pin, run, verify_release
from tools.library import LIBRARY_TABLES, check_table, forms, read_asset, read_kicad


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
    def __init__(self, library, manifest):
        self.library = library
        self.entries = {(r["part_id"], str(r["revision"])): r for r in manifest["parts"]}
        self.cache = {}

    def resolve(self, fields, location):
        key = fields.get("Part ID"), fields.get("Part Revision")
        if key not in self.entries:
            raise ValueError(f"{location}: unverified Part ID / Part Revision {key!r}")
        entry = self.entries[key]
        if key not in self.cache:
            symbol, footprint = (self.library / path for path in entry["assets"])
            self.cache[key] = (
                json.loads((self.library / entry["record"]).read_bytes()),
                one(read_kicad(symbol.read_bytes(), "kicad_symbol_lib", symbol), "symbol"),
                read_kicad(footprint.read_bytes(), "footprint", footprint),
            )
        record, symbol, footprint = self.cache[key]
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
        if path.name.lower() in LIBRARY_TABLES and path not in tables:
            raise ValueError(f"{relative}: unexpected KiCad library table")
        if (suffix in {".kicad_sym", ".kicad_mod", ".kicad_dbl", ".kicad_httplib"}
                or any(part.lower().endswith((".pretty", ".kicad_symdir")) for part in relative.parts)
                or re.search(r"(^|/)parts/HLUPV-[^/]+/[0-9]+\.json$", relative.as_posix(), re.I)):
            raise ValueError(f"{relative}: component definitions belong in ecad-library")
        # SPICE models can also use .lib. Identify legacy KiCad files by their headers.
        if suffix in {".lib", ".mod"} and path.is_file():
            with path.open("rb") as stream:
                if stream.read(64).startswith((b"EESchema-LIBRARY", b"PCBNEW-LibModule")):
                    raise ValueError(f"{relative}: legacy component libraries are not allowed")
    for table in sorted(tables):
        if table not in paths:
            raise ValueError(f"{table}: commit both KiCad library tables beside the project")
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
                if not variant and lib_id != entry["symbol"]:
                    raise ValueError(f"{location}: expected {entry['symbol']}, got {lib_id}")
                if values.get("Footprint") != entry["footprint"]:
                    raise ValueError(f"{location}: expected footprint {entry['footprint']}")
                if pin_signature(definition) != pin_signature(approved) or forms(definition, "extends"):
                    raise ValueError(f"{location}: cached pins differ from {entry['symbol']}")
                previous = placements.setdefault(ref, {}).setdefault(variant, values)
                for key in ("Part ID", "Part Revision", "Footprint", "Manufacturer", "MPN", "Value"):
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
            if schematic:
                for key in ("Part ID", "Part Revision", "Manufacturer", "MPN", "Value", "Footprint"):
                    if key in placed and placed[key] != schematic.get(key):
                        raise ValueError(f"{location}: PCB {key} disagrees with schematic")
            entry, _, approved = catalogue.resolve(schematic or placed, location)
            if (part[1] != entry["footprint"] or placed.get("Footprint", part[1]) != part[1]
                    or pad_signature(part) != pad_signature(approved)):
                raise ValueError(f"{location}: footprint or pads differ from {entry['footprint']}")
    return seen


def check_assembly(board, catalogue):
    path = board / "assembly/parts.json"
    items = json.loads(read_asset(board, path.relative_to(board)))
    if not isinstance(items, list):
        raise ValueError(f"{path}: expected a list of assembly items")
    seen = set()
    for item in items:
        required = {"reference", "part_id", "revision"}
        allowed = required | {"manufacturer", "mpn", "variant"}
        if (not isinstance(item, dict) or not required <= item.keys() <= allowed
                or type(item["revision"]) is not int
                or any(not isinstance(v, str) or not v for k, v in item.items() if k != "revision")):
            raise ValueError(f"{path}: invalid assembly item {item!r}")
        key = item["reference"], item.get("variant", "base")
        if key in seen:
            raise ValueError(f"{path}: duplicate assembly item {key}")
        seen.add(key)
        fields = {"Part ID": item["part_id"], "Part Revision": str(item["revision"])}
        if "manufacturer" in item or "mpn" in item:
            fields.update(Manufacturer=item.get("manufacturer"), MPN=item.get("mpn"))
        catalogue.resolve(fields, f"{path}:{key}")
    return len(items)


def verify_board(board):
    if run("git", "rev-parse", "--show-toplevel", cwd=board) != str(board):
        raise ValueError("pass the root of the board repository")
    if run("git", "status", "--porcelain", cwd=board):
        raise ValueError("verify a clean, committed board checkout")
    paths = {board / item for item in run("git", "ls-files", "-z", cwd=board).split("\0") if item}
    if any(path.is_symlink() for path in paths):
        raise ValueError("symlinks are unsupported in board repositories")
    if board / "assembly/parts.json" not in paths:
        raise ValueError("commit assembly/parts.json (use [] if there are no hand-assembly items)")
    projects = [p for p in paths if p.suffix == ".kicad_pro"]
    if len(projects) != 1:
        raise ValueError("expected exactly one tracked KiCad project")
    project = projects[0]
    if {p for p in paths if p.suffix == ".kicad_pcb"} != {project.with_suffix(".kicad_pcb")}:
        raise ValueError(f"{project}: expected one matching PCB")
    check_library_sources(board, project, paths)
    library = project.parent / "ecad-library"
    manifest = verify_release(library, board_pin(board, project))
    catalogue = Catalogue(library, manifest)
    placements = schematic_parts(project, catalogue, {p for p in paths if p.suffix == ".kicad_sch"})
    footprints = check_pcb(project.with_suffix(".kicad_pcb"), catalogue, placements)
    items = check_assembly(board, catalogue)
    print(f"Verified against {manifest['release_tag']}: {len(placements)} "
          f"schematic references, {len(footprints)} PCB footprints, {items} assembly items.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    try:
        verify_board(parser.parse_args().board.resolve())
    except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Verified parts failed: {error}")

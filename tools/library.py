"""Validate the KiCad library, link board projects, and generate release manifests."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import sexpdata
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SYMBOL_LIBRARY = "HLUPV_Parts"
FOOTPRINT_LIBRARY = "HLUPV_Footprints"
SYMBOLS = Path("symbols") / f"{SYMBOL_LIBRARY}.kicad_symdir"
FOOTPRINTS = Path("footprints") / f"{FOOTPRINT_LIBRARY}.pretty"
BLOCK_LIBRARY = "HLUPV_Blocks"
BLOCKS = Path("blocks") / f"{BLOCK_LIBRARY}.kicad_blocks"
BLOCK_TABLE = "design-block-lib-table"
LIBRARY_TABLES = {
    "sym-lib-table": (SYMBOL_LIBRARY, SYMBOLS),
    "fp-lib-table": (FOOTPRINT_LIBRARY, FOOTPRINTS),
    BLOCK_TABLE: (BLOCK_LIBRARY, BLOCKS),
}
RELEASE_VERSION = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
MANIFEST_SCHEMA_VERSION = 2
FROZEN_PATHS = (
    ":(glob)parts/**/*.json",
    ":(glob)symbols/**/*.kicad_sym",
    ":(glob)footprints/**/*.kicad_mod",
    ":(glob)footprints/**/*.step",
    ":(glob)footprints/**/*.stp",
    ":(glob)footprints/**/*.wrl",
)


def json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode()


def read_asset(root, relative):
    path = root / relative
    if not path.is_file() or path.resolve() != path:
        raise ValueError(f"{relative}: expected a regular file at that path")
    return path.read_bytes()


def forms(node, name):
    tag = sexpdata.Symbol(name)
    return [
        item for item in node[1:]
        if isinstance(item, list) and item and item[0] == tag
    ]


def excluded_from_board(symbol):
    return [flag[1:] for flag in forms(symbol, "on_board")] == [[sexpdata.Symbol("no")]]


def read_kicad(data, root_name, path):
    try:
        node = sexpdata.loads(data.decode("utf-8-sig"), nil=None, true=None, false=None)
    except Exception as error:
        raise ValueError(f"{path}: cannot parse KiCad file: {error}") from error
    if not isinstance(node, list) or not node or node[0] != sexpdata.Symbol(root_name):
        raise ValueError(f"{path}: expected a {root_name} file")
    return node


def inspect_models(part, footprint, footprint_path, draft):
    name = part["footprint"]
    prefix = (f"drafts/footprints/HLUPV_DraftFootprints.3dshapes/{name}"
              if draft else f"ecad-library/{FOOTPRINTS.as_posix()}/{name}.3dshapes")
    expected = sorted(f"${{KIPRJMOD}}/{prefix}/{file}" for file in part.get("models", []))
    models = forms(footprint, "model")
    if (any(len(m) < 2 or not isinstance(m[1], str) for m in models)
            or sorted(m[1] for m in models) != expected):
        raise ValueError(f"{footprint_path}: footprint 3D model references must agree with the record's models")


def inspect_part(part, symbol_name, symbol_path, symbol_data, footprint_path, footprint_data, *, draft=False):
    if part.get("record_type") == "artifact" and part["artifact_type"] != "electrical":
        if symbol_data is not None:
            raise ValueError(f"{symbol_path}: mechanical and graphical artifacts are PCB-only")
        footprint = read_kicad(footprint_data, "footprint", footprint_path)
        if footprint[1:2] != [part["footprint"]]:
            raise ValueError(f"{footprint_path}: footprint name must agree with the record and filename")
        inspect_models(part, footprint, footprint_path, draft)
        return
    if not symbol_data:
        raise ValueError(f"{symbol_path}: electrical artifacts require a symbol")
    library = read_kicad(symbol_data, "kicad_symbol_lib", symbol_path)
    symbols = forms(library, "symbol")
    if len(symbols) != 1 or symbols[0][1:2] != [symbol_name]:
        raise ValueError(f"{symbol_path}: expected exactly one symbol named {symbol_name}")
    symbol = symbols[0]
    if forms(symbol, "extends"):
        raise ValueError(f"{symbol_path}: save a standalone symbol for this revision")

    fields = forms(symbol, "property")
    if any(len(field) < 3 for field in fields):
        raise ValueError(f"{symbol_path}: malformed symbol property")
    properties = {field[1]: field[2] for field in fields}
    if len(properties) != len(fields):
        raise ValueError(f"{symbol_path}: duplicate symbol property")

    nickname = "HLUPV_DraftFootprints" if draft else FOOTPRINT_LIBRARY
    required = {
        "Part ID": part["part_id"],
        "Part Revision": str(part["revision"]),
        "Footprint": "" if footprint_path is None else f"{nickname}:{part['footprint']}",
    }
    if part.get("record_type") == "template":
        template_fields = [
            field["name"] if isinstance(field, dict) else field
            for field in part["instance_fields"]
        ]
        if (len({name.casefold() for name in template_fields}) != len(template_fields)
                or set(template_fields) & (required.keys() | {"Reference", "MPN", "Manufacturer", "Datasheet", "Description"})):
            raise ValueError(f"{symbol_path}: duplicate or reserved instance field")
        required.update({name: "" for name in template_fields})
    else:
        template_fields = ()
    if "datasheet" in part:
        required["Datasheet"] = part["datasheet"]
    if "manufacturer_parts" in part:
        preferred = part["manufacturer_parts"][0]
        required.update(Manufacturer=preferred["manufacturer"], MPN=preferred["mpn"])
    for name, value in required.items():
        if properties.get(name) != value:
            raise ValueError(f"{symbol_path}: {name} field must be {value!r}")

    pins = set()
    for unit in forms(symbol, "symbol"):
        for pin in forms(unit, "pin"):
            numbers = forms(pin, "number")
            if len(numbers) != 1 or len(numbers[0]) < 2:
                raise ValueError(f"{symbol_path}: every pin must have a number")
            number = numbers[0][1]
            if not isinstance(number, str) or not number:
                raise ValueError(f"{symbol_path}: every pin must have a number")
            pins.add(number)
    if footprint_path is None:
        if not excluded_from_board(symbol):
            raise ValueError(f"{symbol_path}: a part without a footprint must have Exclude from board enabled")
        return
    if not pins:
        raise ValueError(f"{symbol_path}: an electrical part needs numbered pins")

    footprint = read_kicad(footprint_data, "footprint", footprint_path)
    if footprint[1:2] != [part["footprint"]]:
        raise ValueError(f"{footprint_path}: footprint name must agree with the record and filename")
    pad_forms = forms(footprint, "pad")
    if any(len(pad) < 2 or not isinstance(pad[1], str) for pad in pad_forms):
        raise ValueError(f"{footprint_path}: malformed footprint pad")
    pads = {pad[1] for pad in pad_forms if pad[1]}
    if missing := pins - pads:
        raise ValueError(f"{footprint_path}: missing pad(s) for symbol pin(s): {', '.join(sorted(missing))}")

    extra = pads - pins
    documented = set(part.get("unrepresented_pads", {}))
    if extra != documented:
        actual = ", ".join(sorted(extra)) or "none"
        raise ValueError(f"{footprint_path}: unrepresented_pads must describe exactly these pads: {actual}")
    inspect_models(part, footprint, footprint_path, draft)


def collect_library(root, *, released=None):
    """Validate shared and board-owned CAD with the same schema and inspection.

    Only draft records may explicitly borrow a footprint from the verified pin.
    """
    root = root.resolve()
    draft = released is not None
    symbols = Path("symbols/HLUPV_Drafts.kicad_symdir") if draft else SYMBOLS
    footprints = Path("footprints/HLUPV_DraftFootprints.pretty") if draft else FOOTPRINTS
    schema = json.loads((ROOT / "schemas/part.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    records = []
    digests = {}
    footprint_names = {}

    for path in sorted((root / "parts").rglob("*.json")):
        relative = path.relative_to(root)
        raw = read_asset(root, relative)
        try:
            part = json.loads(raw)
        except ValueError as error:
            raise ValueError(f"{relative}: {error}") from error
        shared = draft and isinstance(part, dict) and part.get("footprint_library") == FOOTPRINT_LIBRARY
        if shared:
            del part["footprint_library"]
            if not part.get("footprint"):
                raise ValueError(f"{relative}: missing shared footprint")
        if (
            isinstance(part, dict)
            and part.get("schema_version") == 1
            and part.get("footprint") is not None
            and not part.get("models")
        ):
            raise ValueError(f"{relative}: models are required for a footprint-backed v1 record")
        if issue := next(validator.iter_errors(part), None):
            raise ValueError(f"{relative} {issue.json_path}: {issue.message}")
        part_id = part["part_id"]
        revision = part["revision"]
        expected = Path("parts") / part_id / f"{revision}.json"
        if relative != expected:
            raise ValueError(f"{relative}: move this record to {expected}")

        artifact = part.get("record_type") == "artifact"
        symbol_name = f"{part_id}_R{revision}"
        symbol_path = symbols / f"{symbol_name}.kicad_sym"
        assets = {}
        symbol_data = None
        if not artifact or part.get("symbol") is not None or part["artifact_type"] == "electrical":
            if artifact and part.get("symbol") not in (symbol_name, f"{SYMBOL_LIBRARY}:{symbol_name}"):
                raise ValueError(f"{relative}: electrical artifacts require a symbol named {symbol_name}")
            symbol_data = read_asset(root, symbol_path)
            assets[symbol_path] = symbol_data
        footprint_name = part["footprint"]
        footprint_path = None
        footprint_data = None
        if shared:
            library, approved = released
            footprint_path = FOOTPRINTS / f"{footprint_name}.kicad_mod"
            if footprint_path.as_posix() not in approved:
                raise ValueError(f"{relative}: footprint absent from verified release")
            footprint_data = read_asset(library, footprint_path)
        elif footprint_name is not None:
            footprint_path = footprints / f"{footprint_name}.kicad_mod"
            previous = footprint_names.setdefault(footprint_name.casefold(), footprint_path)
            if previous != footprint_path:
                raise ValueError(f"{footprint_path}: name collides with {previous} on case-insensitive filesystems")
            assets[footprint_path] = footprint_data = read_asset(root, footprint_path)
            for model_name in part.get("models", []):
                model_path = (Path("footprints/HLUPV_DraftFootprints.3dshapes") / footprint_name / model_name
                              if draft else footprints / f"{footprint_name}.3dshapes" / model_name)
                assets[model_path] = read_asset(root, model_path)
        inspect_part(part, symbol_name, symbol_path, symbol_data, footprint_path, footprint_data,
                     draft=draft and not shared)
        sym_lib = "HLUPV_Drafts" if draft else SYMBOL_LIBRARY
        fp_lib = "HLUPV_DraftFootprints" if draft and not shared else FOOTPRINT_LIBRARY

        digests[relative] = hashlib.sha256(raw).hexdigest()
        for asset, data in assets.items():
            digests[asset] = hashlib.sha256(data).hexdigest()
        records.append({
            "part_id": part_id,
            "revision": revision,
            "record_type": part.get("record_type", "part"),
            "template_type": part.get("template_type"),
            "record": relative.as_posix(),
            "symbol": None if symbol_data is None else f"{sym_lib}:{symbol_name}",
            "footprint": None if footprint_name is None else f"{fp_lib}:{footprint_name}",
            "assets": [asset.as_posix() for asset in assets],
        })

    asset_patterns = (
        (Path("symbols"), "*.kicad_sym"),
        (Path("footprints"), "*.kicad_mod"),
        (Path("footprints"), "*.step"),
        (Path("footprints"), "*.stp"),
        (Path("footprints"), "*.wrl"),
    )
    for directory, extension in asset_patterns:
        for path in sorted((root / directory).rglob(extension)):
            relative = path.relative_to(root)
            if relative not in digests:
                raise ValueError(f"{relative}: no catalogue revision references this file")
    if len({p.as_posix().casefold() for p in digests}) != len(digests):
        raise ValueError("catalogue paths collide on case-insensitive filesystems")
    if not draft and (root / "advisories.json").exists():
        path = Path("advisories.json")
        raw = read_asset(root, path)
        advisories = json.loads(raw)
        labels = {f"{r['part_id']}@{r['revision']}" for r in records}
        if not isinstance(advisories, dict) or set(advisories) - labels or any(
            not isinstance(note, str) or not note.strip() for note in advisories.values()
        ):
            raise ValueError("advisories.json: expected catalogue ID@revision keys and nonempty notes")
        digests[path] = hashlib.sha256(raw).hexdigest()
    return records, digests


def check_blocks(root, *, native=False):
    """Check native block folders without adding a separate catalogue."""
    root = root.resolve()
    library = root / BLOCKS
    names = set()
    identities = set()
    for path in (root / "parts").glob("*/*.json"):
        record = json.loads(read_asset(root, path.relative_to(root)))
        identities.add((record.get("part_id"), str(record.get("revision"))))
    if not library.is_dir() or library.resolve() != library:
        raise ValueError(f"{BLOCKS}: expected a regular design block library directory")
    for folder in sorted(library.iterdir()):
        if folder.name == ".gitkeep":
            continue
        name = folder.stem
        relative = folder.relative_to(root)
        if (folder.suffix != ".kicad_block" or not folder.is_dir() or folder.is_symlink()
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*_R[1-9][0-9]*", name)):
            raise ValueError(f"{relative}: expected a versioned folder such as Sensor_Input_RC_R1.kicad_block")
        if name.casefold() in names:
            raise ValueError(f"{relative}: design block names must be unique on case-insensitive filesystems")
        names.add(name.casefold())
        metadata = relative / f"{name}.json"
        if not isinstance(json.loads(read_asset(root, metadata)), dict):
            raise ValueError(f"{metadata}: expected KiCad design block metadata")
        if not read_asset(root, relative / "README.md").strip():
            raise ValueError(f"{relative}: describe the design block's interface and layout assumptions")
        fragments = 0
        pair = {}
        for kind in ("kicad_sch", "kicad_pcb"):
            path = relative / f"{name}.{kind}"
            if (root / path).exists() or (root / path).is_symlink():
                parsed = read_kicad(read_asset(root, path), kind, path)
                pair[kind] = parsed
                fragments += 1
        if not fragments:
            raise ValueError(f"{relative}: expected a native schematic or PCB fragment")
        if {"kicad_sch", "kicad_pcb"} <= pair.keys():
            _check_block_parity(pair["kicad_sch"], pair["kicad_pcb"], relative, identities)
            if native:
                _check_connectivity(folder / f"{name}.kicad_sch", pair["kicad_pcb"])
        elif "kicad_sch" in pair:
            _check_block_identities(pair["kicad_sch"], relative, identities)
    return len(names)


def _block_properties(node):
    properties = {}
    for prop in forms(node, "property"):
        if len(prop) < 3 or not isinstance(prop[1], str):
            raise ValueError("malformed property")
        if prop[1] in properties:
            raise ValueError(f"duplicate {prop[1]} property")
        properties[prop[1]] = prop[2]
    return properties


def _check_block_identities(schematic, location, identities):
    for symbol in forms(schematic, "symbol"):
        properties = _block_properties(symbol)
        lib_id = next(
            (item[1] for item in forms(symbol, "lib_id") if len(item) > 1),
            "",
        )
        if (isinstance(lib_id, str) and lib_id.startswith("power:")
                and re.fullmatch(r"#(?:PWR|FLG)\d+", properties.get("Reference", ""))
                and not properties.get("Footprint")):
            continue
        part_id = properties.get("Part ID")
        revision = properties.get("Part Revision")
        reference = properties.get("Reference", "unknown")
        if not part_id or not revision or (part_id, str(revision)) not in identities:
            raise ValueError(
                f"{location}: {reference} has no matching released catalogue identity "
                f"for {part_id!r} revision {revision!r}"
            )
        if lib_id != f"{SYMBOL_LIBRARY}:{part_id}_R{revision}":
            raise ValueError(f"{location}: {reference} library identity differs from its fields")


def _check_block_parity(schematic, pcb, location, identities):
    """Paired native fragments must contain the same physically represented refs."""
    _check_block_identities(schematic, location, identities)
    schematic_refs = {}
    schematic_pins = {}
    units = set()
    for symbol in forms(schematic, "symbol"):
        properties = _block_properties(symbol)
        reference = properties.get("Reference")
        if not reference or reference.startswith("#"):
            continue
        if properties.get("Footprint"):
            unit = next((item[1] for item in forms(symbol, "unit")), 1)
            if (reference, unit) in units or schematic_refs.setdefault(reference, properties) != properties:
                raise ValueError(f"{location}: inconsistent or duplicate schematic unit {reference}")
            units.add((reference, unit))
            schematic_refs[reference] = properties
            pins = {str(pin[1]) for pin in forms(symbol, "pin") if len(pin) > 1}
            schematic_pins.setdefault(reference, set()).update(pins)

    pcb_refs = {}
    pcb_pins = {}
    for footprint in forms(pcb, "footprint"):
        properties = _block_properties(footprint)
        reference = properties.get("Reference")
        if not reference or reference.startswith("#"):
            continue
        if reference in pcb_refs:
            raise ValueError(f"{location}: duplicate PCB reference {reference}")
        pcb_refs[reference] = properties
        pads = {str(pad[1]) for pad in forms(footprint, "pad") if len(pad) > 1 and pad[1]}
        pcb_pins[reference] = pads
        if reference in schematic_refs and footprint[1] != schematic_refs[reference]["Footprint"]:
            raise ValueError(f"{location}: footprint mismatch for {reference}")

    if schematic_refs.keys() != pcb_refs.keys():
        missing = sorted(schematic_refs.keys() - pcb_refs.keys())
        extra = sorted(pcb_refs.keys() - schematic_refs.keys())
        raise ValueError(
            f"{location}: schematic/PCB reference parity failed "
            f"(missing PCB {missing}; missing schematic {extra})"
        )
    for reference in schematic_pins.keys() & pcb_pins.keys():
        if not schematic_pins[reference] or schematic_pins[reference] != pcb_pins[reference]:
            raise ValueError(
                f"{location}: schematic/PCB pin-pad parity failed for {reference} "
                f"(pins {sorted(schematic_pins[reference])}; "
                f"pads {sorted(pcb_pins[reference])})"
            )


def _check_connectivity(schematic, pcb):
    """Compare electrical node partitions; net names can change on insertion."""
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        source = folder / schematic.name
        source.write_bytes(schematic.read_bytes())
        output = folder / "nets.xml"
        subprocess.run(
            [os.environ.get("KICAD_CLI", "kicad-cli"), "sch", "export", "netlist",
             "--format", "kicadxml", "-o", output.name, source.name],
            cwd=folder, check=True, timeout=90,
        )
        xml = ElementTree.parse(output)
    layout = {}
    pins = {}
    for footprint in forms(pcb, "footprint"):
        ref = _block_properties(footprint)["Reference"]
        for pad in forms(footprint, "pad"):
            if not pad[1]:
                continue
            pin = (ref, str(pad[1]))
            net = next((item[-1] for item in forms(pad, "net")), "")
            if pins.setdefault(pin, net) != net:
                raise ValueError(f"{schematic}: split pad connectivity at {pin}")
            if net:
                layout.setdefault(net, set()).add(pin)
    expected = set()
    seen = set()
    for net in xml.findall("./nets/net"):
        nodes = {(n.attrib["ref"], n.attrib["pin"]) for n in net.findall("node")}
        physical = nodes & pins.keys()
        seen.update(physical)
        if len(physical) > 1:
            expected.add(frozenset(physical))
    actual = {frozenset(group) for group in layout.values() if len(group) > 1}
    if seen != pins.keys() or expected != actual:
        raise ValueError(f"{schematic}: schematic/PCB connectivity differs; check nets and cached pins")


def check_frozen_files(root, base):
    commit = subprocess.run(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}"],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()
    changes = subprocess.run(
        ["git", "diff", "--name-only", "-z", "--no-renames", "--diff-filter=DMT",
         commit, "--", *FROZEN_PATHS],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.split("\0")
    if paths := [path for path in changes if path]:
        raise ValueError(
            "existing catalogue revisions and their CAD files are immutable; "
            "add a revision and a new filename for changed assets:\n  " + "\n  ".join(paths)
        )
    block_changes = subprocess.run(
        ["git", "diff", "--name-only", "-z", "--no-renames", commit, "--", BLOCKS.as_posix()],
        cwd=root, check=True, capture_output=True, text=True,
    ).stdout.split("\0")
    revisions = set()
    for path in filter(None, block_changes):
        relative = Path(path).relative_to(BLOCKS)
        if relative.parts and relative.parts[0].endswith(".kicad_block"):
            revisions.add((BLOCKS / relative.parts[0]).as_posix())
    if revisions:
        existing = subprocess.run(
            ["git", "ls-tree", "-d", "--name-only", commit, "--", *sorted(revisions)],
            cwd=root, check=True, capture_output=True, text=True,
        ).stdout.strip()
        if existing:
            raise ValueError("Existing design blocks are immutable. Save changes under a new revision:\n" + existing)


def table_field(entry, name, table):
    fields = forms(entry, name)
    if len(fields) != 1 or len(fields[0]) != 2 or not isinstance(fields[0][1], str):
        raise ValueError(f"{table}: malformed library {name} field")
    return fields[0][1]


def check_table(table, *, allow_empty=False):
    """Validate the shared library mapping, independent of KiCad's formatting."""
    nickname, directory = LIBRARY_TABLES[table.name]
    root = read_kicad(table.read_bytes(), table.name.replace("-", "_"), table)
    if any(not isinstance(item, list) or not item or str(item[0]) not in {"version", "lib"}
           for item in root[1:]):
        raise ValueError(f"{table}: unexpected library table entry")
    entries = forms(root, "lib")
    if allow_empty and not entries:
        return False
    expected_uri = f"${{KIPRJMOD}}/ecad-library/{directory.as_posix()}"
    draft_entries = {
        "sym-lib-table": (
            "HLUPV_Drafts",
            "${KIPRJMOD}/drafts/symbols/HLUPV_Drafts.kicad_symdir",
        ),
        "fp-lib-table": (
            "HLUPV_DraftFootprints",
            "${KIPRJMOD}/drafts/footprints/HLUPV_DraftFootprints.pretty",
        ),
    }
    expected = {nickname: expected_uri}
    if table.name in draft_entries:
        expected[draft_entries[table.name][0]] = draft_entries[table.name][1]
    names = [table_field(entry, "name", table) for entry in entries]
    if (
        len(entries) < 1
        or len(entries) > len(expected)
        or len(names) != len(set(names))
        or nickname not in names
        or any(
            name not in expected
            or table_field(entry, "type", table) != "KiCad"
            or table_field(entry, "uri", table) != expected[name]
            for name, entry in zip(names, entries, strict=True)
        )
    ):
        raise ValueError(f"{table}: register only {nickname} at {expected_uri}")
    for entry in entries:
        if (any(not isinstance(item, list) or not item
                or str(item[0]) not in {"name", "type", "uri", "options", "descr"} for item in entry[1:])
                or (forms(entry, "options") and table_field(entry, "options", table))):
            raise ValueError(f"{table}: keep {table_field(entry, 'name', table)} enabled with default options")
    return True


def link_project(project, library=ROOT):
    project = project.resolve()
    if project.suffix != ".kicad_pro" or not project.is_file():
        raise ValueError(f"{project}: pass the path to a KiCad .kicad_pro file")
    if project.parent / "ecad-library" != library.resolve():
        raise ValueError("the ecad-library checkout must be beside the project's .kicad_pro file")
    if not (library / BLOCKS).is_dir():
        raise ValueError(f"{library}: use a published release containing {BLOCK_LIBRARY}")

    changes = {}
    for name in LIBRARY_TABLES:
        destination = project.parent / name
        if destination.is_symlink():
            raise ValueError(f"{destination}: refusing to replace a symlink")
        if destination.exists() and check_table(destination, allow_empty=True):
            continue
        source = library / "templates/board" / name
        check_table(source)
        changes[destination] = source.read_bytes()

    # Check all tables for conflicts before updating any.
    for destination, content in changes.items():
        with TemporaryDirectory(dir=project.parent) as scratch:
            staged = Path(scratch) / destination.name
            staged.write_bytes(content)
            if destination.exists():
                staged.chmod(destination.stat().st_mode & 0o777)
            staged.replace(destination)
    return list(changes)


def release_manifest(root, release_tag):
    if not RELEASE_VERSION.fullmatch(release_tag):
        raise ValueError("expected a release tag in vMAJOR.MINOR.PATCH form")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=root):
        raise ValueError("a release manifest requires a clean Git checkout")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    records, digests = collect_library(root)
    block_count = check_blocks(root)
    blocks = []
    for folder in sorted((root / BLOCKS).glob("*.kicad_block")):
        if not folder.is_dir() or folder.is_symlink() or folder.resolve() != folder:
            raise ValueError(f"{folder.relative_to(root)}: expected a regular design block directory")
        assets = []
        for path in sorted(folder.rglob("*")):
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"{path.relative_to(root)}: linked design block assets are not allowed")
            if path.is_dir():
                continue
            relative = path.relative_to(root)
            data = read_asset(root, relative)
            digests[relative] = hashlib.sha256(data).hexdigest()
            assets.append(relative.as_posix())
        blocks.append({
            "name": folder.stem,
            "path": folder.relative_to(root).as_posix(),
            "assets": assets,
        })
    if len(blocks) != block_count:
        raise ValueError(f"{BLOCKS}: design block inventory changed during manifest generation")
    return json_bytes({
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "release_tag": release_tag,
        "source_commit": commit,
        "parts": records,
        "blocks": blocks,
        "files": {path.as_posix(): digest for path, digest in digests.items()},
    })


def verify_release_manifest(root, release_tag, data):
    """Validate published bytes using the exact supported manifest schema."""
    try:
        manifest = json.loads(data)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{release_tag}: invalid parts manifest JSON") from error
    if not isinstance(manifest, dict):
        raise ValueError(f"{release_tag}: expected a parts manifest object")
    version = manifest.get("schema_version")
    if type(version) is not int or version != MANIFEST_SCHEMA_VERSION:
        raise ValueError(
            f"{release_tag}: invalid attested manifest: unsupported schema version {version!r}; "
            f"this development checkout requires version {MANIFEST_SCHEMA_VERSION}"
        )
    expected = release_manifest(root, release_tag)
    if data != expected:
        raise ValueError(f"{release_tag}: catalogue or CAD files differ from the attested manifest")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="validate part records and their CAD assets")
    check.add_argument("--base", help="also check that entries in this Git commit have not changed")
    link = commands.add_parser("link-project", help="point the board's KiCad tables at the shared library")
    link.add_argument("project", type=Path, help="path to the board's .kicad_pro file")
    manifest = commands.add_parser("manifest", help="generate parts-manifest.json from a clean Git checkout")
    manifest.add_argument("--release-tag", required=True, help="release version (vMAJOR.MINOR.PATCH)")
    args = parser.parse_args()

    try:
        if args.command == "link-project":
            changes = link_project(args.project)
            if changes:
                print("Updated " + ", ".join(path.name for path in changes) + ".")
            else:
                print("The project library tables already contain the library.")
            return 0

        if args.command == "check":
            records, _ = collect_library(ROOT)
            blocks = check_blocks(ROOT, native=True)
            if args.base:
                check_frozen_files(ROOT, args.base)
            print(f"Validated {len(records)} part revision(s) and {blocks} design block revision(s).")
        else:
            check_blocks(ROOT, native=True)
            data = release_manifest(ROOT, args.release_tag)
            output = ROOT / "dist/parts-manifest.json"
            output.parent.mkdir(exist_ok=True)
            output.write_bytes(data)
            print(f"Wrote {output}.")
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"Library check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

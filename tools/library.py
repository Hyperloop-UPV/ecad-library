"""Validate, link, and package the native KiCad library."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import sexpdata
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SYMBOL_LIBRARY = "HLUPV_Parts"
FOOTPRINT_LIBRARY = "HLUPV_Footprints"
SYMBOLS = Path("symbols") / f"{SYMBOL_LIBRARY}.kicad_symdir"
FOOTPRINTS = Path("footprints") / f"{FOOTPRINT_LIBRARY}.pretty"
LIBRARY_TABLES = ("sym-lib-table", "fp-lib-table")
RELEASE_VERSION = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
FROZEN_PATHS = (
    ":(glob)parts/**/*.json",
    ":(glob)symbols/**/*.kicad_sym",
    ":(glob)footprints/**/*.kicad_mod",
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


def read_kicad(data, root_name, path):
    try:
        node = sexpdata.loads(data.decode("utf-8-sig"), nil=None, true=None, false=None)
    except Exception as error:
        raise ValueError(f"{path}: cannot parse KiCad file: {error}") from error
    if not isinstance(node, list) or not node or node[0] != sexpdata.Symbol(root_name):
        raise ValueError(f"{path}: expected a {root_name} file")
    return node


def inspect_part(part, symbol_name, symbol_path, symbol_data, footprint_path, footprint_data):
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

    required = {
        "Part ID": part["part_id"],
        "Part Revision": str(part["revision"]),
        "Footprint": f"{FOOTPRINT_LIBRARY}:{part['footprint']}",
    }
    if "datasheet" in part:
        required["Datasheet"] = part["datasheet"]
    if "manufacturer_parts" in part:
        preferred = part["manufacturer_parts"][0]
        required.update(Manufacturer=preferred["manufacturer"], MPN=preferred["mpn"])
    for name, value in required.items():
        if properties.get(name) != value:
            raise ValueError(f"{symbol_path}: {name} field must be {value!r}")

    footprint = read_kicad(footprint_data, "footprint", footprint_path)
    if footprint[1:2] != [part["footprint"]]:
        raise ValueError(f"{footprint_path}: footprint name must agree with the record and filename")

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
    if not pins:
        raise ValueError(f"{symbol_path}: an electrical part needs numbered pins")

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


def collect_library(root):
    root = root.resolve()
    schema = json.loads((ROOT / "schemas/part.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    records = []
    files = {}
    referenced_assets = set()
    footprint_names = {}

    for path in sorted((root / "parts").rglob("*.json")):
        relative = path.relative_to(root)
        raw = read_asset(root, relative)
        try:
            part = json.loads(raw)
        except ValueError as error:
            raise ValueError(f"{relative}: {error}") from error
        if issue := next(validator.iter_errors(part), None):
            raise ValueError(f"{relative} {issue.json_path}: {issue.message}")
        part_id = part["part_id"]
        revision = part["revision"]
        expected = Path("parts") / part_id / f"{revision}.json"
        if relative != expected:
            raise ValueError(f"{relative}: move this record to {expected}")

        symbol_name = f"{part_id}_R{revision}"
        symbol_path = SYMBOLS / f"{symbol_name}.kicad_sym"
        footprint_path = FOOTPRINTS / f"{part['footprint']}.kicad_mod"
        previous = footprint_names.setdefault(part["footprint"].casefold(), footprint_path)
        if previous != footprint_path:
            raise ValueError(f"{footprint_path}: name collides with {previous} on case-insensitive filesystems")
        symbol_data = read_asset(root, symbol_path)
        footprint_data = read_asset(root, footprint_path)
        inspect_part(part, symbol_name, symbol_path, symbol_data, footprint_path, footprint_data)

        files.update({relative: raw, symbol_path: symbol_data, footprint_path: footprint_data})
        referenced_assets.update((symbol_path, footprint_path))
        records.append({
            "part_id": part_id,
            "revision": revision,
            "record": relative.as_posix(),
            "symbol": f"{SYMBOL_LIBRARY}:{symbol_name}",
            "footprint": f"{FOOTPRINT_LIBRARY}:{part['footprint']}",
            "assets": [symbol_path.as_posix(), footprint_path.as_posix()],
        })

    for directory, extension in ((Path("symbols"), "*.kicad_sym"), (Path("footprints"), "*.kicad_mod")):
        for path in sorted((root / directory).rglob(extension)):
            relative = path.relative_to(root)
            if relative not in referenced_assets:
                raise ValueError(f"{relative}: no catalogue revision references this file")
    return records, files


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


def table_field(entry, name, table):
    fields = forms(entry, name)
    if len(fields) != 1 or len(fields[0]) != 2 or not isinstance(fields[0][1], str):
        raise ValueError(f"{table}: malformed library {name} field")
    return fields[0][1]


def link_project(project, library=ROOT):
    project = project.resolve()
    if project.suffix != ".kicad_pro" or not project.is_file():
        raise ValueError(f"{project}: pass the path to a KiCad .kicad_pro file")
    if project.parent / "ecad-library" != library.resolve():
        raise ValueError("the ecad-library checkout must be beside the project's .kicad_pro file")

    changes = {}
    for name in LIBRARY_TABLES:
        destination = project.parent / name
        if destination.is_symlink():
            raise ValueError(f"{destination}: refusing to replace a symlink")
        root_name = name.replace("-", "_")
        source = library / "kicad" / name
        source_data = source.read_bytes()
        incoming = forms(read_kicad(source_data, root_name, source), "lib")
        if not destination.exists():
            changes[destination] = source_data
            continue

        original = destination.read_bytes()
        existing = forms(read_kicad(original, root_name, destination), "lib")
        by_name = {}
        for entry in existing:
            nickname = table_field(entry, "name", destination)
            if nickname in by_name:
                raise ValueError(f"{destination}: duplicate nickname {nickname!r}")
            by_name[nickname] = entry

        additions = []
        for entry in incoming:
            nickname = table_field(entry, "name", source)
            current = by_name.get(nickname)
            if current is None:
                additions.append(sexpdata.dumps(entry))
            elif any(
                table_field(current, field, destination) != table_field(entry, field, source)
                for field in ("type", "uri")
            ):
                raise ValueError(f"{destination}: {nickname!r} already points to a different library")
        if additions:
            # Keep unrelated entries, formatting and line endings as they were.
            close = len(original.rstrip()) - 1
            if close < 0 or original[close:close + 1] != b")":
                raise ValueError(f"{destination}: cannot locate the end of the library table")
            newline = b"\r\n" if b"\r\n" in original else b"\n"
            rows = newline.join(f"  {entry}".encode("utf-8") for entry in additions)
            prefix = original[:close]
            separator = b"" if prefix.endswith(newline) else newline
            changes[destination] = prefix + separator + rows + newline + original[close:]

    # Check both tables for conflicts before updating either one.
    for destination, content in changes.items():
        with TemporaryDirectory(dir=project.parent) as scratch:
            staged = Path(scratch) / destination.name
            staged.write_bytes(content)
            if destination.exists():
                staged.chmod(destination.stat().st_mode & 0o777)
            staged.replace(destination)
    return list(changes)


def write_bundle(path, records, files, source_commit, release_tag=None):
    manifest = {
        "schema_version": 1,
        "approval_status": "approved" if release_tag else "candidate",
        "source_commit": source_commit,
        "parts": records,
        "files": {
            entry.as_posix(): hashlib.sha256(data).hexdigest()
            for entry, data in files.items()
        },
    }
    if release_tag:
        manifest["release_tag"] = release_tag
    manifest_data = json_bytes(manifest)
    entries = {f"ecad-library/{entry.as_posix()}": data for entry, data in files.items()}
    entries["ecad-library/parts-manifest.json"] = manifest_data
    for directory in (SYMBOLS, FOOTPRINTS):
        entries[f"ecad-library/{directory.as_posix()}/"] = b""
    for name in LIBRARY_TABLES:
        entries[f"project-library-tables/{name}"] = (ROOT / "kicad" / name).read_bytes()

    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as scratch:
        candidate = Path(scratch) / path.name
        with ZipFile(candidate, "w") as archive:
            for name, data in sorted(entries.items()):
                archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
        candidate.replace(path)
        if release_tag:
            catalogue = Path(scratch) / "parts-manifest.json"
            catalogue.write_bytes(manifest_data)
            catalogue.replace(path.with_name(catalogue.name))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="validate part records and their CAD assets")
    check.add_argument("--base", help="also check that entries in this Git commit have not changed")
    link = commands.add_parser("link-project", help="register this submodule in a board's local KiCad tables")
    link.add_argument("project", type=Path, help="path to the board's .kicad_pro file")
    bundle = commands.add_parser("bundle", help="validate and package a snapshot for archiving")
    bundle.add_argument("--output", type=Path, default=Path("dist/ecad-library-candidate.zip"))
    bundle.add_argument("--source-commit", help="full commit ID of a clean CI checkout")
    bundle.add_argument("--release-tag", help="release workflow only; also write a standalone catalogue manifest")
    args = parser.parse_args()

    try:
        if args.command == "link-project":
            changes = link_project(args.project)
            if changes:
                print("Updated " + ", ".join(path.name for path in changes) + ".")
            else:
                print("The project library tables already contain the library.")
            return 0

        records, files = collect_library(ROOT)
        if args.command == "check":
            if args.base:
                check_frozen_files(ROOT, args.base)
            print(f"Validated {len(records)} part revision(s).")
        else:
            if args.source_commit and not re.fullmatch(r"[a-f0-9]{40}", args.source_commit):
                raise ValueError("--source-commit must be a full Git commit ID")
            if args.release_tag and not (args.source_commit and RELEASE_VERSION.fullmatch(args.release_tag)):
                raise ValueError("a release needs --source-commit and a release tag in vMAJOR.MINOR.PATCH form")
            if args.release_tag and args.output.name == "parts-manifest.json":
                raise ValueError("the ZIP filename must differ from parts-manifest.json")
            write_bundle(args.output, records, files, args.source_commit, args.release_tag)
            print(f"Packaged {len(records)} part revision(s) in {args.output}.")
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"Library check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

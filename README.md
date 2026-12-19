# Hyperloop UPV ECAD library

Shared part revisions and native KiCad assets for Hyperloop UPV. The catalogue
starts empty. The only sample component is synthetic test data under `tests/`;
it never enters the library package.

## Structure

| Path | Purpose |
|---|---|
| `parts/<part-id>/<revision>.json` | Controlled part identity, purchasing choices or specification, datasheet and asset provenance. |
| `symbols/HLUPV_Parts.kicad_symdir/` | KiCad 10 unpacked symbol library. One standalone, atomic symbol per part revision. |
| `footprints/HLUPV_Footprints.pretty/` | Reusable native footprints. Several part revisions can reference the same footprint. |
| `kicad/` | Project-local symbol and footprint table entries. |
| `schemas/`, `templates/`, `tools/` | Part record schema, authoring template, validation, and candidate packaging. |

[CERN's KiCad library](https://gitlab.com/ohwr/cern-kicad-libs) is a useful
reference for keeping component records distinct from reusable CAD geometry.
CERN's distribution is generated from Altium and uses SQLite/ODBC. This library
uses reviewable JSON and native KiCad 10 files. Use the
[KiCad Library Conventions](https://klc.kicad.org/) and the manufacturer's
package drawing as the starting point for new assets. Record the upstream
revision, source, and license when reusing an existing asset.

## Local checks and candidate bundle

Install KiCad 10 and [uv](https://docs.astral.sh/uv/). From this repo:

```sh
uv sync --locked
uv run --locked python tools/library.py check
uv run --locked python -m unittest discover -s tests -v
uv run --locked python tools/library.py bundle
```

The bundle is `dist/ecad-library-candidate.zip`. Extract it beside a board's
`.kicad_pro`. The `ecad-library/` directory contains the catalogue, assets, and
manifest. For a fresh project, copy the two files from `project-library-tables/`
to the project root. For a project with existing tables, add their `lib` entries
to the **project** tables. Keep the existing entries and global libraries. The
paths use `${KIPRJMOD}` and need no user-specific configuration.

The current package is intentionally **candidate-only**. Passing validation or
downloading a CI ZIP does not verify a part. The approved release workflow and
the board-side `Verified parts` check will consume an explicit approved package,
separate from these candidate artifacts.

## Add a draft

1. Pick a stable internal ID such as `HLUPV-…`. Copy `templates/part.json` to
   `parts/<part-id>/1.json` and fill it in. Give the exact MPN and datasheet for
   identified parts. A generic part can instead define a controlled
   `purchase_spec` with the ratings, tolerances, package, and other constraints
   needed for selection.
2. Save a standalone symbol named `<part-id>_R1` to its own
   `<part-id>_R1.kicad_sym` file in the unpacked library. Set `Part ID`,
   `Part Revision`, and `Footprint` to match the record. Use
   `HLUPV_Footprints:<name>` for the footprint. Populate `Datasheet` when
   specified and `Manufacturer`/`MPN` for the preferred manufacturer part.
   Record any intentionally unmatched numbered footprint pads and the reason
   in `unrepresented_pads`.
3. Reuse an existing footprint where it is correct. If adding a new one, save
   it in `HLUPV_Footprints.pretty` and record its provenance. Run the checks and
   open a library PR. One person can prepare and test the whole draft.
4. An independent library reviewer uses the PR checklist. Validation verifies
   record/asset consistency and pin/pad numbering, while the reviewer checks
   the electrical pinout, land pattern, provenance, and part choices. Change
   an existing record by adding a revision. Give modified geometry a new
   asset filename so older revisions still resolve to their original files.

Design blocks, 3D/SPICE model distribution, and inventory integration can be
added as independently validated inputs when the library has its first users.

## Configure GitHub before approving real parts

Activate `.github/CODEOWNERS.example` as `CODEOWNERS` with the actual library
reviewer team. Protect `main`: require PRs and code-owner approval, dismiss
stale approvals after changes, require the **Validate library** check, and
restrict direct pushes and force pushes. GitHub repository settings enforce
these rules; the template by itself does not. Keep publish privileges separate
from the read-only candidate workflow.

# Using the shared library on a board

## Set up a board

Keep one KiCad 10 project per board repository. Give the `.kicad_pro`, root
`.kicad_sch` and `.kicad_pcb` the same base name. Commit all child sheets.
Leave backups, unrelated projects and symlinks out.

From the folder containing `Board.kicad_pro`, run the following once with
[uv](https://docs.astral.sh/uv/). Substitute the actual project filename.

```sh
git submodule add https://github.com/Hyperloop-UPV/ecad-library.git ecad-library
git -C ecad-library fetch --tags
git -C ecad-library switch --detach "$ECAD_TAG"
uv run --project ecad-library --locked python ecad-library/tools/library.py link-project Board.kicad_pro
git add -- .gitmodules ecad-library sym-lib-table fp-lib-table design-block-lib-table
```

Set `ECAD_TAG` first to an approved immutable release with a schema **2**
manifest. Development releases v0.1.0 and v0.2.0 are ineligible. Confirm the resulting
gitlink is the intended release commit before committing. Do not leave a new
board pinned to the current default branch head.

Commit `.gitmodules`, the submodule pointer and the three tables. `${KIPRJMOD}`
means the directory containing the KiCad project. The [table templates](../templates/board/)
give every designer the same mappings:

| Table | KiCad library | Path relative to the project |
|---|---|---|
| `sym-lib-table` | `HLUPV_Parts` | `ecad-library/symbols/HLUPV_Parts.kicad_symdir/` |
| `fp-lib-table` | `HLUPV_Footprints` | `ecad-library/footprints/HLUPV_Footprints.pretty/` |
| `design-block-lib-table` | `HLUPV_Blocks` | `ecad-library/blocks/HLUPV_Blocks.kicad_blocks/` |

`link-project` fills missing or empty tables and leaves correct mappings
unchanged. If a table points elsewhere or registers another library,
setup stops before writing any file. Move reusable parts to the shared
catalogue and update their references before removing old mappings.

KiCad embeds symbol definitions and footprint instances in the design files
when you place parts. Keep those files under version control. Author every
component, including a one-off or a draft, in `ecad-library`.

## Update the library

Choose a [published release](https://github.com/Hyperloop-UPV/ecad-library/releases).
From the board repository, set `ECAD_TAG` to its tag. The command verifies
release evidence and preserves all draft snapshots.

```sh
hw library update "$ECAD_TAG" --dry-run
hw library update "$ECAD_TAG"
git diff --cached
```

The same identity may exist in both native libraries during promotion.
Compare the purchase requirements, pinout, land pattern and model changes.
Update instances explicitly in KiCad, keeping unready drafts local.
`hw library sync` restores the committed pin without upgrading it.

## Try a draft

Set `HW_ECAD_LIBRARY` to the separate [authoring clone](../CONTRIBUTING.md)
when using the optional tooling. Close KiCad and substitute actual IDs or
unique prefixes:

```sh
hw library add 7M3K 2H8X
hw library status
hw check
```

`add` creates independent snapshots under tracked `design/drafts/` paths. It
does not write into the submodule and does not change the release pin. Commit
the record, symbol, footprint and model files with the board edits. Native
KiCad library tables resolve snapshots in a clean clone; the authoring clone
is needed only to import or refresh one. `hw library refresh <ID>` explicitly
adopts changed source bytes. `hw library remove <ID>` refuses to remove a
snapshot still used by a schematic or PCB.

For byte-identical land patterns and models already in the pin, a local
record can specify `"footprint_library": "HLUPV_Footprints"` and retain the
shared name on its draft symbol. Omit local copies of those assets. Otherwise
use `HLUPV_DraftFootprints:<name>` and model references under
`${KIPRJMOD}/drafts/footprints/HLUPV_DraftFootprints.3dshapes/<name>/`.
Every draft asset must belong to a record. Strict review permits only
empty `.gitkeep` placeholders. Board-owned WIP circuits can be copied as
native groups; keep reusable block libraries outside production boards.

Without `hw`, use released parts directly from KiCad. For an unreleased WIP
part, manually copy its record and CAD assets into the same local draft paths,
rename the footprint identity to `HLUPV_DRAFT_<ID>_R<revision>`, update the
symbol's footprint property and model paths to the board-local draft aliases,
and set the placed symbol's library identity to `HLUPV_Drafts:<ID>_R<revision>`.
Keep source bytes and provenance in the ECAD authoring checkout; commit only
the board-local transformed snapshot. Verify both the board-local IDs and
placed PCB geometry. A fresh clone can then work offline.

Non-main WIP checks may accept committed board-local drafts provisionally.
PRs targeting `main`, merge queues and main pushes reject all unresolved draft
snapshots, including unused ones. After an ECAD release, update the exact pin
and promote components individually in KiCad. Remove each local snapshot only
after no schematic or PCB object uses its draft identity.

## Enable Verified parts

1. Copy [verified-parts.yml](../templates/board/verified-parts.yml) into the
   board's `.github/workflows/` directory. Run it on a PR.
2. Require **Verified parts** from GitHub Actions on the board's protected
   default branch. Require PRs, up-to-date checks and independent code-owner
   review with stale approvals dismissed. Grant trusted maintainers ownership
   of `/.github/` in the board's `CODEOWNERS`, including the workflow and
    `CODEOWNERS` itself. Keep the required review and check rules active. A
    check name alone cannot prevent someone changing what the workflow runs.
3. Test a valid released pin, a draft pin and a deliberately modified pad
   on separate test commits before relying on the gate. Keep the workflow's
   verifier SHA pinned independently and review updates to it separately.

The workflow uses a read-only token. It checks out the board as data and
runs the validator in a separate trusted checkout. It compares the Git
submodule pointer with a version tag in `Hyperloop-UPV/ecad-library`,
requires an immutable, published, stable release, and verifies the manifest
attestation against `release.yml`, `refs/heads/main` and that exact commit.
It fetches the library from the canonical repository and rebuilds the manifest
to check all records and CAD files. Missing evidence and network failures
block the check. No code from the board's library pin runs.

## What the check verifies

- The project tables must point exclusively to the shared libraries. Extra
  tables, standalone KiCad symbol and footprint files, design block
  libraries and catalogue revision files committed to the board repository
  fail the check, even when unused.
- Every physical symbol, including DNP, off-board, BOM-excluded and
  placement-excluded parts. The checker follows sheet instances, checks
  multi-unit identities, examines KiCad variant fields, and checks cached
  pins, `Value`, `Part ID`, `Part Revision`, symbol ID and `Footprint`.
  Only recognized `power:` symbols with `#PWR`/`#FLG` references, a power
  definition and no physical identity or footprint are exempt.
- Every PCB footprint, including PCB-only items. A matching schematic
  reference supplies identity; any corresponding PCB fields must agree.
  PCB-only footprints need their own `Part ID` and `Part Revision`. The
  checker compares footprint identifiers and pad geometry, accounting
  for translation, rotation and board side. Unsupported differences fail.
- Manufacturer selections on physical parts must match an approved
  `Manufacturer` and `MPN` pair.

Use the KiCad schematic for every item needed in the BOM. For an approved
part fitted separately with no placement on the PCB, enable **Exclude from
board** and leave **Exclude from bill of materials** and **Do not populate**
off when it should be purchased and fitted. Keep the approved symbol fields
intact. An approved part with `"footprint": null` must have a blank Footprint
field, stay excluded from the board and have no corresponding PCB footprint.

The checker verifies part identity and selected technical fields. Use
separate ERC, DRC and schematic–PCB parity checks for electrical and layout
correctness. Silkscreen, courtyards, 3D models and custom pad transformations
need separate review. Physical items omitted from every source cannot be
detected automatically.

## Reproduce a failure

Use a clean board checkout with its submodule initialized. From an independent
checkout of the verifier commit named in the workflow, run:

```sh
uv run --locked python -m tools.verify_board /path/to/board-repo
```

Use a current authenticated GitHub CLI with `gh attestation verify`. If the
pin is unverified, finish the library review and publication, then update
the board submodule. If a location such as `Board.kicad_sch:R1 Lab` fails,
check that reference and variant against the released part. Update the
placed symbol and footprint from the library and commit the corrected design.

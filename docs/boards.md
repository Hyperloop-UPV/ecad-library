# Using the shared library on a board

## Set up a board

Keep one KiCad 10 project per board repository. Give the `.kicad_pro`, root
`.kicad_sch` and `.kicad_pcb` the same base name. Commit all child sheets.
Leave backups, unrelated projects and symlinks out.

From the folder containing `Board.kicad_pro`, run the following once with
[uv](https://docs.astral.sh/uv/). Substitute the actual project filename.

```sh
git submodule add https://github.com/Hyperloop-UPV/ecad-library.git ecad-library
uv run --project ecad-library --locked python ecad-library/tools/library.py link-project Board.kicad_pro
git add -- ecad-library sym-lib-table fp-lib-table
```

Commit `.gitmodules`, the submodule pointer and both tables. `${KIPRJMOD}`
means the directory containing the KiCad project. The [table templates](../templates/board/)
give every designer the same mappings:

| Table | KiCad library | Path relative to the project |
|---|---|---|
| `sym-lib-table` | `HLUPV_Parts` | `ecad-library/symbols/HLUPV_Parts.kicad_symdir/` |
| `fp-lib-table` | `HLUPV_Footprints` | `ecad-library/footprints/HLUPV_Footprints.pretty/` |

`link-project` fills missing or empty tables and leaves correct mappings
unchanged. If either table points elsewhere or registers another library,
setup stops before writing either file. Move reusable parts to the shared
catalogue and update their references before removing old mappings.

KiCad embeds symbol definitions and footprint instances in the design files
when you place parts. Keep those files under version control. Author every
component, including a one-off or a draft, in `ecad-library`.

## Update the library

Choose a [published release](https://github.com/Hyperloop-UPV/ecad-library/releases).
From the project directory, set `TAG` to that version and run:

```sh
git -C ecad-library fetch origin tag "$TAG"
git -C ecad-library switch --detach "$TAG"
git add -- ecad-library
```

Update the placed symbols and footprints in KiCad where needed. Review and
commit the pointer and design changes together in the board PR.

## Try a draft

Push the [library branch](../CONTRIBUTING.md) to `ecad-library`. On a draft
board branch, set `BRANCH` to its name and run:

```sh
git -C ecad-library fetch origin "$BRANCH"
git -C ecad-library switch --detach FETCH_HEAD
git add -- ecad-library
```

KiCad can now load the draft through the same tables. The board check will
fail until you pin a published release containing the reviewed revision.

## Enable Verified parts

1. Commit `assembly/parts.json` at the repository root. Start with `[]` for
   a board with no separately specified assembly items.
2. Copy [verified-parts.yml](../templates/board/verified-parts.yml) into the
   board's `.github/workflows/` directory. Run it on a PR.
3. Require **Verified parts** from GitHub Actions on the board's protected
   default branch. Require PRs, up-to-date checks and independent code-owner
   review with stale approvals dismissed. Grant trusted maintainers ownership
   of `/.github/` in the board's `CODEOWNERS`, including the workflow and
   `CODEOWNERS` itself. Keep bypass permissions empty. A check name alone
   cannot prevent someone changing what the workflow runs.
4. Test a valid released pin, a draft pin and a deliberately modified pad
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

- Both tables must point exclusively to the shared libraries. Extra tables,
  standalone KiCad symbol and footprint files, and catalogue revision files
  committed to the board repository fail the check, even when unused.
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
- Each hand-installed item outside the design files. Give it a distinct
  reference and an integer revision. For parts with manufacturer choices,
  specify an approved `manufacturer` and `mpn` together. `variant` is
  optional. For example, using a synthetic test identity:

  ```json
  [{"reference": "A1", "part_id": "HLUPV-FIXTURE", "revision": 1, "variant": "Lab"}]
  ```

  The fixture is absent from production and will fail verification.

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

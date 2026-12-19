# Verified parts

This required check covers a board repository with one KiCad 10 project.
Designers can work on a draft library commit independently. Their board PR
will fail until the board pins a reviewed, published library commit and
every referenced part matches that release.

## Install on a board

1. Follow [project setup](../README.md#use-the-library-in-a-board-project).
   Commit the submodule and both project library tables. Keep one `.kicad_pro`,
   its same-name root `.kicad_sch` and `.kicad_pcb`, and all child sheets
   in this repository. Leave backups, unrelated projects and symlinks out.
2. Commit `assembly/parts.json` at the repository root. Start with `[]` for
   a board with no separately specified assembly items.
3. Copy [verified-parts.yml](../templates/verified-parts.yml) into the board's
   `.github/workflows/` directory. Run it on a PR. Until the first approved
   release, expect an **unverified library commit** failure.
4. Require **Verified parts** from GitHub Actions on the board's protected
   default branch. Require PRs, up-to-date checks and independent code-owner
   review with stale approvals dismissed. Grant trusted maintainers ownership
   of `/.github/` in the board's `CODEOWNERS`, including the workflow and
   `CODEOWNERS` itself. Keep bypass permissions empty. A check name alone
   cannot prevent someone changing what the workflow runs.
5. Test a valid released pin, a draft pin and a deliberately modified pad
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

## What goes into the check

- Every physical symbol, including DNP, off-board, BOM-excluded and
  placement-excluded parts. The checker follows sheet instances, checks
  multi-unit identities, examines KiCad variant fields, and checks cached
  pins, `Value`, `Part ID`, `Part Revision`, symbol ID and `Footprint`.
  Only recognized `power:` symbols with `#PWR`/`#FLG` references, a power
  definition and no physical identity or footprint are exempt.
- Every PCB footprint, including PCB-only items. A matching schematic
  reference supplies identity; any corresponding PCB fields must agree.
  PCB-only footprints need their own `Part ID` and `Part Revision`. The
  checker compares footprint identifiers and local pad geometry, accounting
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

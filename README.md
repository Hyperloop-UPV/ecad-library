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

## Use the library in a board project

Use a **Git submodule** beside the board's `.kicad_pro`. The board repository
records the exact library commit, so designers and CI open the same symbols
and footprints. KiCad uses `${KIPRJMOD}` paths in project-local tables.

One-time setup in a board repo, from the directory containing the `.kicad_pro`
(replace `Board.kicad_pro` with the actual name):

```sh
git submodule add https://github.com/Hyperloop-UPV/ecad-library.git ecad-library
uv run --project ecad-library --locked python ecad-library/tools/library.py link-project Board.kicad_pro
git add -- ecad-library sym-lib-table fp-lib-table
```

Commit the Git submodule pointer, `.gitmodules`, and both project library
tables in the board PR. `link-project` preserves other libraries in the tables,
leaves global libraries alone, and stops if a Hyperloop nickname already
points elsewhere. Running it again with the same setup changes nothing.
If you previously extracted a ZIP to `ecad-library/`, move that copy aside
before adding the submodule. The original project table entries can stay.

After that, use `git clone --recurse-submodules <board-repo-url>`, or run
`git submodule update --init --recursive` in an existing checkout. Board CI can
use `submodules: recursive` with `actions/checkout`. Open the project as usual.

For regular board PRs, pin the submodule to the commit of a **published
approved library release**. To upgrade, fetch the selected tag and check it
out in the submodule before committing the new pointer:

```sh
git -C ecad-library fetch origin tag v1.2.3
git -C ecad-library switch --detach v1.2.3
git add -- ecad-library
```

`v1.2.3` is an example, not an available release. Until the first approved
release, the empty library checkout is suitable for testing project setup.
To try a draft part, pin its pushed library PR commit in a draft board branch.
Update that dependency to the approved release before merging the board PR.
Git identifies a library commit; it does not certify that the commit is approved.
Board CI will enforce that gate by comparing its pin with the manifest from the
canonical repository's published immutable release.

## Local checks and archival bundles

Install KiCad 10 and [uv](https://docs.astral.sh/uv/). From this repo:

```sh
uv sync --locked
uv run --locked python tools/library.py check
uv run --locked python -m unittest discover -s tests -v
uv run --locked python tools/library.py bundle
```

The optional `dist/ecad-library-candidate.zip` is a standalone snapshot for
review and offline archives. Day-to-day KiCad use takes its files directly
from the pinned Git checkout. Passing validation or packaging a candidate
does not verify a part.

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

1. Activate `.github/CODEOWNERS.example` as `.github/CODEOWNERS` with the actual
   library reviewer team. Give that team write access and confirm GitHub
   requests its review on a test PR.
2. Create an **active branch ruleset** on `main` before merging real part
   changes. Require PRs and at least one approval, code-owner approval,
   dismissal of stale approvals, and the **Validate library** check from
   GitHub Actions. Block force pushes and deletion. Keep bypass permissions
   off for this workflow.
3. Enable **immutable releases** in the repo settings, then set the Actions
   repository variable `APPROVED_RELEASES_ENABLED` to `true`. GitHub does not
   expose that setting to the workflow's restricted token before publication;
   the variable is the maintainer's confirmation that setup is complete.
4. Run **Publish ECAD library** from `main` with an unused `vMAJOR.MINOR.PATCH`
   version. The workflow rechecks active rules, validates the selected commit,
   stages the ZIP and standalone `parts-manifest.json`, then publishes from a
   separate job. It verifies immutability after publication. An unpublished
   tag or a draft release is not approval evidence; if an upload is interrupted,
   inspect the draft assets and commit before publishing or use a new version.

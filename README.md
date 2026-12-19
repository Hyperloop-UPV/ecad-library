# Hyperloop UPV ECAD library

Shared part revisions and native KiCad assets for Hyperloop UPV. The catalogue
starts empty. The synthetic component under `tests/` stays outside the
catalogue and the libraries that KiCad loads.

## Structure

| Path | Purpose |
|---|---|
| `parts/<part-id>/<revision>.json` | Controlled part identity, purchasing choices or specification, datasheet and asset provenance. |
| `symbols/HLUPV_Parts.kicad_symdir/` | KiCad 10 unpacked symbol library. One standalone, atomic symbol per part revision. |
| `footprints/HLUPV_Footprints.pretty/` | Reusable native footprints. Several part revisions can reference the same footprint. |
| `kicad/` | Project-local symbol and footprint table entries. |
| `schemas/`, `templates/`, `tools/` | Part schema, authoring template, project setup, validation, and release manifest generation. |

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

### Open an existing board

```sh
git clone --recurse-submodules <board-repo-url>
```

Open the `.kicad_pro` in KiCad. After pulling changes or switching branches,
run `git submodule update --init --recursive` to restore the recorded commit.
Board CI can use `submodules: recursive` with `actions/checkout`.

### Set up a new board

Run once with [uv](https://docs.astral.sh/uv/) from the directory containing the `.kicad_pro`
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

### Update a board's library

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
The [Verified parts check](docs/verified-parts.md) compares the board's pin
and physical parts against `parts-manifest.json` from an immutable release of
`Hyperloop-UPV/ecad-library`. The manifest lists the tag, source commit, part
revisions, and SHA-256 digests of their records and CAD files. A local manifest
or a Git tag alone cannot establish approval.

## Local checks

Install KiCad 10 and [uv](https://docs.astral.sh/uv/). From this repo:

```sh
uv sync --locked
uv run --locked python tools/library.py check
uv run --locked python -m unittest discover -s tests -v
```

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

## GitHub administrator setup

Complete this once, **before the first real part is merged**:

1. In [repository access](https://github.com/Hyperloop-UPV/ecad-library/settings/access)
   grant the visible `@Hyperloop-UPV/ecad-reviewers` team explicit **Write**
   access. Include at least two people so team members can review each other's
   work. Check [CODEOWNERS](.github/CODEOWNERS) for GitHub errors.
2. In [Rules → Rulesets](https://github.com/Hyperloop-UPV/ecad-library/settings/rules)
   choose **New ruleset → Import a ruleset**. Import
   [main.json](.github/rulesets/main.json), set enforcement to **Active** and
   leave the bypass list empty. Confirm the target is `main` and the required
   check is **Validate library** from GitHub Actions.
3. In [General → Releases](https://github.com/Hyperloop-UPV/ecad-library/settings)
   enable **immutable releases**. Run [Publish ECAD library](https://github.com/Hyperloop-UPV/ecad-library/actions/workflows/release.yml)
   from `main` with `v0.1.0` and **Publish unchecked**. This tests the rules
   and generates a manifest without creating a tag or release.
4. Open a small, ready-for-review PR. Confirm GitHub requests the team and
   blocks merging until another team member approves and validation passes.
   Push a change after approval and confirm GitHub requires fresh approval.
   Close the test PR. Check that the entire starting catalogue is empty or
   has already received independent review.
5. After these checks, set the [Actions repository variable](https://github.com/Hyperloop-UPV/ecad-library/settings/variables/actions)
   `APPROVED_RELEASES_ENABLED` to `true`. This confirms the admin-only
   immutability setting and bypass policy. The release job cannot read those
   settings before publication with its restricted token.

### Publish a reviewed library

Run **Publish ECAD library** from `main` with an unused `vMAJOR.MINOR.PATCH`
tag and select **Publish**. The workflow rechecks protections and validates
the checkout. A separate job attests the manifest with GitHub Actions, tags
the commit, publishes the manifest, and checks release immutability. If the
job fails, inspect the release and tag before retrying. Never move a published
tag. Board checks reject drafts, mutable releases and missing attestations.

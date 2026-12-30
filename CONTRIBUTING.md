# Contributing components

Use one full authoring clone of `Hyperloop-UPV/ecad-library` with local
`main` aligned to `origin/main`. Install [Hardware Tools](https://github.com/Hyperloop-UPV/hardware-tooling)
and set `HW_ECAD_LIBRARY` to the clone's absolute path. Keep edits here,
including one-offs. Never author parts in a board submodule.

Board designers and reviewers can follow the shared
[native workflow guide](https://github.com/Hyperloop-UPV/hardware-tooling/blob/main/docs/native-workflows.md);
`hw` is optional for ordinary Git/KiCad work.

## Create a draft

1. Search by specification or MPN with `hw part search`. Reuse an existing
   revision if it expresses the requirement. Stock with a tighter tolerance
   can satisfy a generic requirement without tightening the design.
2. Use `hw symbol search` and `hw footprint search` to locate existing KiCad
   assets. `hw part new --help` describes installed and downloaded inputs.
   Preview with `--dry-run`. Confirm the selected geometry, then create the
   draft. The command allocates a stable ID and writes a [record](schemas/part.schema.json).
   Manual authors can start from [part.json](templates/part.json).
3. Decide whether the entry is a reusable **template** or a defined **part**.
   A template contains only its CAD identity and package. Its placed schematic
   instances must supply the template's required fields. A generic defined part
   sets `purchase_spec` to its actual acceptance limits. An exact selection
   includes the manufacturer, order code and datasheet. Give
   independently controlled manufacturer parts their own identities. Document
   explicitly qualified alternatives; never infer equivalence from package or
   nominal value alone.
4. Finish the CAD and check the provenance of each asset, including source,
   revision or digest, modifications and redistribution license. This is a
   public repository. Inspect downloaded assets before sharing them.

## Authoring standard

Follow the [KiCad Library Conventions](https://klc.kicad.org/) for new
geometry. Preserve imported graphics and layout when they are correct and
readable. Verify every imported component against its engineering sources.

**Symbols.** Save one standalone `<part-id>_R1.kicad_sym` in
`symbols/HLUPV_Parts.kicad_symdir/`, with the same symbol name as the file
stem. Set `Part ID`, `Part Revision` and `Footprint` (`HLUPV_Footprints:<name>`).
Match `Datasheet`, `Manufacturer` and `MPN` to the preferred part when specified.
Show the reference and value. Show critical ratings where useful. Keep pin
connections on the 50 mil schematic grid, use correct ERC types and show
power pins explicitly. Prefer a single MCU unit with GPIOs grouped by port.
Preserve alternate functions; assign board-specific roles through net names.
Separate genuinely independent units where that improves readability.

**Passive templates.** Create reusable resistor or capacitor CAD templates with
`hw part new resistor --template --package 0603` or
`hw part new capacitor --template --package 0603`. Their values and ratings are
intentionally blank in the library symbol. On each placed symbol, populate
`Value`, `Tolerance` (for example `5%`), `Voltage` (for example `16V`) and
`Power` (resistors, for example `100mW`) or `Dielectric` (capacitors, for
example `X7R`). These instance fields are the design requirements. Do not put
board-specific values in the shared template or claim a manufacturer part on a
template; use a defined part record for a controlled selection.

**Generic templates.** For other components, create a reusable CAD starting
point with `hw part new --template --symbol Library:Name` and repeat
`--instance-field NAME` for each requirement that every schematic instance must
populate. The CLI adds those fields blank to the shared symbol; Verified parts
checks each placement for non-empty values. Keep typed or cross-field
engineering validation in the verifier when a field has semantics beyond
presence.

**Footprints.** Select one footprint per PCB-mounted part revision. Reuse compatible
geometry in `footprints/HLUPV_Footprints.pretty/` across part IDs. Check
pad numbering, pitch, dimensions, drills, exposed pads, paste, mask, polarity,
origin, orientation, fabrication outline and closed courtyard. Document
intentionally unmatched numbered pads in `unrepresented_pads`. Inherit board
clearances unless a specific requirement justifies an override.

**3D models.** Every part or template with a PCB footprint must include at
least one licensed `.step`, `.stp` or `.wrl` model under the footprint's
`<name>.3dshapes/` directory. Schematic-only records with `"footprint": null`
do not need a model. Declare the filenames in the part record's `models` array
and point the footprint's model entries into
`${KIPRJMOD}/ecad-library/footprints/HLUPV_Footprints.pretty/`. Model files are
release-manifest assets and are immutable after publication.

**Schematic-only parts.** For a physical part with no PCB land pattern,
such as a replaceable fuse in a holder, use `hw part new --no-footprint`
or set `"footprint": null` in the record and omit footprint provenance
and `unrepresented_pads`. In the KiCad library symbol, leave **Footprint**
blank and enable **Exclude from board**. Keep the BOM enabled by default.
Treat the separately mounted holder as its own part with a footprint.

**Artifacts.** Use the native editors and a schema 2 record with
`record_type: artifact` and an `artifact_type`. Mechanical and graphical
artifacts are PCB-only; omit the symbol and put `Part ID` and `Part Revision`
on the footprint. For electrical artifacts supply `symbol: <ID>_R<revision>`
and matching numbered pins and pads. Place these from the schematic. Set
native BOM and placement exclusions on artifacts. Never put purchase
requirements on them. If a v2 record intentionally omits models, explain
why in `model_omission_reason`. Check the exact paths of every declared model.

## Validate and review

Use `hw part check <ID>` to validate a single draft independently of other
work. [Try it on a board](docs/boards.md#try-a-draft). Run `hw part submit
<ID>` to publish its history and open or update its PR. Several IDs produce
separate PRs. Use `hw part share <ID>` to push without opening a PR.

`hw part status` reports only the selected local clone: current branch,
uncommitted changes, local part records and local snapshot branches. Query
GitHub separately with `hw part remote-status [ID ...]`; this requires network
access and authenticated `gh`. If a push succeeded but PR creation or lookup
failed, retry safely with `hw part retry <ID>`. It reuses the same
part-scoped snapshot branch and finds or opens that part's PR.

Use `hw part search` for a contextual summary including record type, footprint,
purchase specification, exact manufacturer choices, datasheet and whether the
identity is published or still a local draft. Scope review and submission to
one ID when possible; multiple IDs always produce independent PRs.

`hw part retire <ID>` is a read-only advisory. It reports publication and
snapshot branch state but does not delete assets, branches or PRs. Published
identities and all released assets are immutable. Before withdrawing an
unpublished draft, check open reviews and downstream boards manually.
Record a retirement or engineering warning in `advisories.json` through
review: map the exact `ID@revision` to a nonempty note including rationale,
evidence and any replacement. The manifest covers this registry. A pinned
board sees the guidance at that release; check current main for later notices.

For manual Git work, keep each PR scoped to one part. Install KiCad 10 and
[uv](https://docs.astral.sh/uv/). Run from a checkout of the individual PR:

```sh
uv sync --locked
uv run --locked python tools/library.py check --base origin/main
uv run --locked python -m unittest discover -s tests -v
```

An independent member of `@Hyperloop-UPV/ecad-reviewers` checks the symbol,
any land pattern, purchasing choices and provenance using the
[review checklist](.github/pull_request_template.md). Changes after approval
require fresh review.

## Revise an existing part

Keep published records and assets unchanged. Add the next revision number
under the same ID and a matching `_R<revision>` symbol. Give changed geometry
a new footprint name so earlier revisions continue to resolve. If the part
is no longer interchangeable, assign a new ID.

Reuse an existing footprint name only when pad geometry is equivalent. Reuse
an existing model only when its bytes are identical; changing model bytes
requires a new filename and explicit provenance. Snapshot validation checks
the selected part against `main`, rejects unrelated branch changes and keeps
published asset paths frozen. Never amend a published record or asset in place.

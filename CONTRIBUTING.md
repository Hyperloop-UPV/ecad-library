# Contributing components

Search `parts/` for the manufacturer part number or purchasing specification
first. Reuse an existing revision if it meets the design requirements.

## Create a draft

Work on a branch of `Hyperloop-UPV/ecad-library`. One designer can prepare
and try the entire draft before requesting review.

1. Choose a stable `HLUPV-…` ID. Copy [part.json](templates/part.json) to
   `parts/<part-id>/1.json` and complete the [record](schemas/part.schema.json).
   List the preferred manufacturer and exact order code first, followed by
   interchangeable alternatives. Include the datasheet. For a generic part,
   `purchase_spec` can specify the ratings, tolerances, package and other
   selection criteria instead of naming a manufacturer.
2. Reuse a suitable footprint or add one to `footprints/HLUPV_Footprints.pretty/`.
   Check its dimensions, pad numbering, polarity and exposed pads against the
   package drawing. Document any intentionally unmatched numbered pads in
   `unrepresented_pads` with a reason for each.
3. Save a standalone symbol in `symbols/HLUPV_Parts.kicad_symdir/`. Use
   `<part-id>_R1` for the symbol name and `<part-id>_R1.kicad_sym` for the file.
   Set `Part ID`, `Part Revision` and `Footprint` (`HLUPV_Footprints:<name>`).
   Match `Datasheet`, `Manufacturer` and `MPN` to the preferred part when specified.
4. Record the source, upstream revision where applicable, and license for each
   asset. Follow the [KiCad Library Conventions](https://klc.kicad.org/).

## Validate and review

Install KiCad 10 and [uv](https://docs.astral.sh/uv/). Run from the library root:

```sh
uv sync --locked
uv run --locked python tools/library.py check --base origin/main
uv run --locked python -m unittest discover -s tests -v
```

Push the branch and open a PR. To try it in KiCad, [pin the draft commit on a
board branch](docs/boards.md#try-a-draft). Keep all edits to reusable symbols,
footprints and part records in the library PR.

An independent member of `@Hyperloop-UPV/ecad-reviewers` checks the electrical
pinout, land pattern, purchasing choices and provenance using the
[review checklist](.github/pull_request_template.md). Changes after approval
require fresh review.

## Revise an existing part

Keep published records and assets unchanged. Add the next revision number
under the same ID and a matching `_R<revision>` symbol. Give changed geometry
a new footprint name so earlier revisions continue to resolve. If the part
is no longer interchangeable, assign a new ID.

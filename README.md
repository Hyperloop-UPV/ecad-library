# Hyperloop UPV ECAD library

The shared component catalogue for Hyperloop UPV boards designed in KiCad 10.
**Every physical component belongs in this repository**, even if only one
board uses it. Each board pins a specific library commit through Git.

## Open a board

```sh
git clone --recurse-submodules <board-repository-url>
```

Open the board's `.kicad_pro` in KiCad. After pulling changes or switching
branches, use [Hardware Tools](https://github.com/Hyperloop-UPV/hardware-tooling)
to run `hw library sync` from the board repository. A release-only checkout
can also use `git submodule update --init --recursive`.

KiCad reads the symbol, footprint and design block tables beside the project.
They map our shared libraries to paths in the pinned checkout. KiCad stores
placed instances in the schematic and PCB as usual.

## Find or add a component

| Directory | Contents |
|---|---|
| [parts/](parts/) | Part IDs, revisions, purchasing specifications and approved manufacturer choices |
| [symbols/](symbols/) | One KiCad symbol per part revision |
| [footprints/](footprints/) | Footprints shared across compatible parts |
| [blocks/](blocks/) | Native reusable schematics and layouts |

Need a new part? [Create a draft here](CONTRIBUTING.md) and try it with
`hw library add` on a board branch, or follow the tracked native snapshot steps
in the [board guide](docs/boards.md#try-a-draft). An independent reviewer
approves the library change.
The board must pin a published release containing the part before it can merge.

## Guides

- [Set up a board, update its library and enable Verified parts](docs/boards.md)
- [Place or contribute a design block](docs/design-blocks.md)
- [Contribute or revise a part](CONTRIBUTING.md)
- [Publish a release and manage review permissions](docs/releases.md)

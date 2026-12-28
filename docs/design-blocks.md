# Shared KiCad design blocks

Use the **HLUPV_Blocks** project library for recurring circuits with a clear
interface. Publish both the schematic and the placed and routed layout when
placement or routing matters. A board pins the library release in its
`ecad-library` submodule.

## Place a block

1. In the **Schematic Editor**, open **View → Panels → Design Blocks**.
   Select a released revision, for example `Sensor_Input_RC_R1`, and enable
   **Place as group** before inserting it. Let KiCad assign references for
   the destination design.
2. Connect the block at its interface and run **Update PCB from Schematic**
   with **Group footprints based on symbol groups** enabled.
3. In the **PCB Editor**, select the resulting group. Choose **Apply Design
   Block Layout** from its context menu. This applies the saved placement,
   routing and other PCB objects. For PCB-only mechanical patterns, use
   KiCad's direct layout block placement instead.
4. Read the block's note and check its assumptions on the destination
   board. Review the surrounding copper, return paths, stackup and
   external connections. Run `hw check` and review the result with the board.

The KiCad group's **Library link**, such as
`HLUPV_Blocks:Sensor_Input_RC_R1`, is the origin of the placed copy.
Keep the group and its link when editing so the origin stays visible in
KiCad and searchable in Git. For example, from a board repository:

```sh
git grep -F 'HLUPV_Blocks:Sensor_Input_RC_R1' -- design/
```

The link records where the design started. The board owns its placed
objects and can adapt them. A library pin update leaves those objects
intact. Review and apply a later block fix in a board PR. Update the group
link when adopting an entire new revision, rather than relabelling a
locally modified copy as a different release.

## Contribute or revise a block

1. Work on a feature branch in your `ecad-library` authoring clone. Create a
   standalone development project outside that checkout:

   ```sh
   hw --workspace /path/to/ecad-library block init /path/to/block-workbench \
     --library-tag v1.2.3
   ```

   The workbench keeps the board-style `design/ecad-library` submodule for
   component previews. Its editable block library is under
   `design/blocks/HLUPV_Blocks.kicad_blocks`. Commit it in the workbench
   for offline handoff. Copy the completed new revision directory into
   `blocks/HLUPV_Blocks.kicad_blocks` of the authoring clone for review.
   Workbench setup verifies and pins the explicitly selected
   immutable ECAD release, rather than cloning the current default branch.
   For a deliberate unreleased base, pass `--preview-commit <full-SHA>`;
   this is provisional and the submodule still pins that exact commit.
   If the block needs provisional components, create
   them there with `hw part new ... --no-submit`, then stage them from the
   workbench with `hw --workspace /path/to/ecad-library library add <IDs>`.
2. Select the circuit and save it from KiCad's **Design Blocks** panel under
   a descriptive revisioned name such as `Sensor_Input_RC_R1`. In the PCB
   Editor, select the matching footprints and layout and save them to the
   same block. Keep the saved schematic and layout references matched within
   the block; the library check rejects paired fragments with mismatched
   placed references and checks shared-library Part ID/revision identities
   against catalogue records. KiCad remaps references during insertion. Keep
   board-specific outline,
   connectors, or routes to the rest of the board out unless they are part of
   the reusable design.
3. Put a short `README.md` in the `.kicad_block` directory. Describe its
   purpose, connections, operating limits, and what must be preserved or
   rechecked when transplanting the layout. Link to evidence or source
   design where available. Use KiCad's native description and keywords for
   search in the editor. Optional inserted native text may record derivation
   as `HLUPV_BLOCK: Sensor_Input_RC@1`. This means “derived from,” not
   identical or approved; it is editable and not a live dependency. Avoid
   duplicating it on paired blocks. For PCB-only blocks, place it on a
   non-fabrication documentation layer.
4. Commit development checkpoints to the feature branch. A collaborator can
   check out that ECAD commit and initialize a workbench against their checkout
   to continue. Commit any board-local snapshots with the workbench.
   Validate with `uv run --locked python tools/library.py check` and KiCad 10.
   For paired blocks the checker compares KiCad's exported pin connectivity
   with PCB pad nets, independent of net naming. Use self-contained flat
   fragments with annotated references and explicit numbered pins. Check
   external nets, single-pin labels, geometry and routing on the destination
   board in KiCad; matching internal nets cannot establish these.
5. Open an `ecad-library` PR for independent review. Review component
   revisions, the reusable interface and the layout as a pair. Publish
   through the normal [immutable library release](releases.md). A fix uses
   a new block name ending in `_R2`, `_R3`, etc.; the old directory remains
   intact. The board's **Verified parts** check still checks every physical
   part copied from the block.

See KiCad's guides for [schematic design blocks](https://docs.kicad.org/10.0/en/eeschema/eeschema.html#schematic-design-blocks)
and [applying a saved layout](https://docs.kicad.org/10.0/en/pcbnew/pcbnew.html#applying_layouts_to_design_blocks_from_a_schematic).

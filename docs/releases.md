# Library releases

## Publish a reviewed commit

1. Confirm the library PRs have merged into protected `main`. Choose an unused
   tag in `vMAJOR.MINOR.PATCH` format.
2. Run [Publish ECAD library](https://github.com/Hyperloop-UPV/ecad-library/actions/workflows/release.yml)
   from `main`. Leave **Publish** unchecked for a dry run. For publication,
   start a new run with **Publish** checked.
3. Confirm both jobs passed and the [release](https://github.com/Hyperloop-UPV/ecad-library/releases)
   is marked **Immutable**. If a job fails, inspect the tag and any draft
   release before retrying. Never move a published tag.

The first job checks the active review rules and validates the catalogue
and native design blocks.
The publishing job attests `parts-manifest.json`, tags the validated commit,
publishes the manifest and checks immutability. The manifest identifies the
commit, tag, part revisions and SHA-256 digests of the records and CAD files.
Manifest schema v2 also inventories native design blocks and hashes each
block asset. The verifier retains the v1 serializer for already-published
releases. Boards [adopt a release explicitly](boards.md#update-the-library).

## Repository administration

Maintain these settings before merging component changes or publishing:

- Give the visible `@Hyperloop-UPV/ecad-reviewers` team explicit **Write**
  [access](https://github.com/Hyperloop-UPV/ecad-library/settings/access).
  Keep at least two members and check [CODEOWNERS](../.github/CODEOWNERS)
  for errors.
- In [Rulesets](https://github.com/Hyperloop-UPV/ecad-library/settings/rules),
  keep the [main ruleset](../.github/rulesets/main.json) active with no bypass
  actors. It requires code-owner approval, fresh approval after changes,
  resolved reviews and **Validate library** from GitHub Actions. Test these
  protections on a PR after changing them.
- Under [General → Releases](https://github.com/Hyperloop-UPV/ecad-library/settings),
  enable **release immutability**. Confirm that all existing catalogue entries
  have received independent review.
- Set the [Actions repository variable](https://github.com/Hyperloop-UPV/ecad-library/settings/variables/actions)
  `APPROVED_RELEASES_ENABLED` to `true` only after confirming the settings
  above. Configure the repository secret `ECAD_GOVERNANCE_TOKEN` with a
  read-only fine-grained token that can inspect repository rulesets; the
  release workflow fails closed if it cannot verify that no main ruleset has
  bypass actors. Disable the variable while changing these protections.

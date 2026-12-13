# Community catalog submissions

Prepared bodies for Spec Kit's community catalog submission issues, one per primitive. They
belong to [the publishing runbook's step 7](../publishing-to-spec-kit.md#7-optional--submit-for-discovery).

| File | Issue template | Lands in |
|---|---|---|
| [`extension-openup.md`](extension-openup.md) | `[Extension]` | `extensions/catalog.community.json` |
| [`preset-openup-governance.md`](preset-openup-governance.md) | `[Preset]` | `presets/catalog.community.json` |
| [`bundle-specup.md`](bundle-specup.md) | `[Bundle]` | `bundles/catalog.community.json` |

There is no fourth file. `workflows/catalog.community.json` exists and is populated, but Spec
Kit ships no workflow submission template and no `add-community-workflow` automation, so the
four `openup-*` workflows have no route. The bundle submission lists them under *Components
Provided*; do not hand-edit the workflow catalog to close the gap.

> **Stop before refiling any of these. The 0.1.2 relicense makes SpecUP ineligible.**
>
> Spec Kit's [extension publishing guide](https://github.com/github/spec-kit/blob/main/docs/extensions/publishing.md)
> lists among its submission prerequisites: *"**License**: Open source license file (MIT,
> Apache 2.0, etc.)"*, and under community standards: *"Extensions should be free and
> open-source. Commercial support/services are allowed, but core functionality must be free."*
>
> From 0.1.2 SpecUP is BUSL-1.1, which is source-available and not OSI-approved. It fails that
> prerequisite plainly. See [What to do about the two listings and the open issue](#what-to-do-about-the-two-listings-and-the-open-issue).

## How the flow works

**Do not open a pull request.** Spec Kit's `CONTRIBUTING.md` is explicit that a hand-edited
catalog PR bypasses validation and is closed with a pointer back to the issue flow.

1. File the issue. Each file here **is** the issue body, written in the format GitHub renders an
   issue form into — `### <field label>` followed by the value, and literal `- [x]` checkboxes.
   So either paste field by field into the web form, or file it directly:

   ```bash
   gh issue create --repo github/spec-kit \
     --title "[Extension]: Add openup — OpenUP Governed Lifecycle" \
     --body-file docs/runbooks/community-submission/extension-openup.md
   ```

2. A maintainer applies the `extension-submission` / `preset-submission` / `bundle-submission`
   label during triage. Do not apply it yourself and do not ask for it.
3. That label starts an agentic workflow which validates the release, verifies the
   `download_url` and digest, checks that every required box is ticked, and opens the catalog PR.

The heading structure is load-bearing: the workflow parses the body by field label, and checks
the required boxes are literally `[x]`. A free-form body will not validate.

Titles:

| File | Title |
|---|---|
| `extension-openup.md` | `[Extension]: Add openup — OpenUP Governed Lifecycle` |
| `preset-openup-governance.md` | `[Preset]: Add openup-governance — OpenUP Governance` |
| `bundle-specup.md` | `[Bundle]: Add specup — SpecUP OpenUP Governed Lifecycle` |

A version bump or a repair is an update and needs the same flow — there is no lighter path for
changing an entry that already exists.

## What was filed

All three were filed against `github/spec-kit` on 2026-09-13, from the 0.1.0 release:

| Issue | Submission | Body |
|---|---|---|
| [#4566](https://github.com/github/spec-kit/issues/4566) | `[Bundle]` specup | [`bundle-specup.md`](bundle-specup.md) |
| [#4567](https://github.com/github/spec-kit/issues/4567) | `[Extension]` openup | [`extension-openup.md`](extension-openup.md) |
| [#4568](https://github.com/github/spec-kit/issues/4568) | `[Preset]` openup-governance | [`preset-openup-governance.md`](preset-openup-governance.md) |

Each posted body round-trips byte-identical to the file here, apart from one trailing newline
GitHub appends — 22, 23 and 18 `###` headings respectively, every required box `[x]`, none left
unticked.

**Their state, read on 2026-12-12:**

| Issue | State |
|---|---|
| #4567 extension | Validated, and closed as completed on 2026-09-15. `openup` 0.1.0 is in the community catalog |
| #4568 preset | Validated, and closed as completed on 2026-09-15. `openup-governance` 0.1.0 is in the community catalog |
| #4566 bundle | Open. Validation failed: the issue says 0.1.0, and `bundle.yml` on the main branch said 0.1.1. A Spec Kit maintainer asked for a repair on 2026-09-16. A bot marked the issue stale on 2026-11-17 and said that it closes after 30 days |

### They describe 0.1.0, and SpecUP is at a later version

Deliberately, not by neglect. The bodies here are the record of what was filed, so they keep
the figures they were filed with, and every one of those figures still holds: the `v0.1.0`
release is still published and its assets still resolve at the digests the issues cite.

Do not update the bodies to a later version. 0.1.2 and later are under BUSL-1.1, and the extension
publishing guide of Spec Kit asks for an open source licence.

## What to do about the two listings and the open issue

The three bodies in this directory say `MIT` under **### License**, and they are not being
changed. They are the record of what was filed on 2026-09-13 from the `v0.1.0` release, and
`v0.1.0` was MIT and still is. Editing a filed record to match a later decision would make this
directory stop being a record.

The two listings name 0.1.0 and MIT, and both are true of 0.1.0. A reader who finds SpecUP there does
not learn that 0.1.2 and later are under BUSL-1.1. An update of a listing to a later version would
meet the open-source prerequisite, which BUSL-1.1 does not.

**This is a decision for the maintainer, and it is outward-facing.** Three options, in rough
order of how well they treat the reviewer:

| | |
|---|---|
| **Close #4566 with a comment, and tell Spec Kit about the two listings** | States the change of licence, and lets their maintainers keep or remove the listings. The cleanest. |
| **Close #4566, and leave the listings** | The listings stay true of 0.1.0. Nobody at Spec Kit learns that later versions have another licence. |
| **Do nothing** | The bot closes #4566. The question that a maintainer asked on 2026-09-16 stays with no answer. |

Nothing here does this automatically. Filing, commenting on or closing an issue on
`github/spec-kit` is an action on someone else's repository, and it is taken deliberately by a
person.

## What a listing does and does not buy

Discovery only. The community catalogs are `install_allowed: false`, so a user who finds
SpecUP there and runs `specify extension add openup` gets *"is from a discovery-only catalog;
installation is not allowed."* Installing still means registering SpecUP's own catalog. Every
body here says so in its own text rather than leaving users to meet it at the error message.

## Keeping them current

The figures are stamped from a specific release: version, `download_url`, `sha256`, component
counts, and the verification results each checklist attests to. At the next release, re-derive
them from `catalog/*.json` and a fresh run of step 5 — do not resubmit the previous release's
numbers with a new version string on top.

Checking a testing box that was not exercised is the one failure mode here that the automation
cannot catch, because it validates the artifact rather than the claim.

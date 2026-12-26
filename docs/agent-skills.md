# Agent skills

The [skill table](conventions.md#key-local-skills) maps tasks to Moopa's skills. Start in the
project's `AGENTS.md`. Claude Code reaches it through `CLAUDE.md`. Codex and Antigravity can read
`AGENTS.md` directly. Open the referenced rules and the relevant skill body explicitly. If discovery
is unavailable, read `code/moopa/.agents/skills/<name>/SKILL.md`.

Expose the pinned skills in the project's discovery directories:

```txt
.claude/skills                        -> ../.agents/skills
.agents/skills/moopa-routes           -> ../../code/moopa/.agents/skills/moopa-routes
.agents/skills/route-map              -> ../../code/moopa/.agents/skills/route-map
.agents/skills/postmark/              # the project's own skill, a real folder
```

A link means updating the `code/moopa` submodule updates the skill. A copy drifts, so a project never copies or edits a Moopa skill; a change to one is a Moopa pull request.

## Linking

From the project's root:

```sh
bash code/moopa/scripts/link-skills.sh           # report conflicts, link new skills, drop stale links
bash code/moopa/scripts/link-skills.sh --check   # report only; exits 1 if a skill is copied or missing
```

## Upgrading an existing project

Run the check before linking. The framework now supplies `alpine`, `assets-management`,
`design-foundations`, `icons` and `sql-files`. Compare each conflicting directory with its pinned
counterpart. Preserve local additions in project guidance or a separately named skill. Move the old
directory out of the discovery tree before linking. The linker refuses to overwrite existing files,
directories or unrelated links. Review the diff and commit the links with the pin update.
Keep the four floor rules in the project entry even if the submodule is unavailable.

## Checking guidance

Run `python3 code/moopa/scripts/check-agent-setup.py` at the project root. It checks the committed
pin, checkout, build marker, rules and links offline. During a deliberate pin update, commit the
new pin and links on the branch before checking. Use `--upstream origin/main` to compare against
an already fetched framework ref. The report names its comparison commit and never fetches or
changes the checkout. A stale local ref cannot establish that a remote is current.

If the submodule is absent, initialise the recorded commit with `git submodule update --init`.
Investigate a mismatched checkout or local edits before switching. If a legacy pin lacks these
tools or rules, retain the project's instructions until its upgrade is reviewed. Review runtime
changes and **After merging** steps alongside guidance changes. Do not silently move a pin.

Git stores the links as symlinks. On Windows, clone with `core.symlinks=true` (and Developer Mode on), or each link checks out as a small text file, which `--check` reports.

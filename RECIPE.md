# CI Watch

A sidebar block that lists the branches, pull/merge requests and pipelines of every open Herdr space, one 28px line each, so a red pipeline or a merge conflict an agent walked away from is visible at a glance. It is grouped by space, sorted by what needs attention first, and offers a "Tell agent" button that pastes the failure into the terminal of the agent that opened the PR. No model is involved in watching.

![CI Watch](preview.png)

## What you see

A column block (put it in the sidebar column; it is meant to be at least 160px wide and about 90px tall or more). Top to bottom:

- **Panel:** background `theme().chrome`, 1px top border `theme().border`, base text 13px.
- **Header row** (41px, 16px side padding, 14px top, 5px bottom): `CI` (11.5px, medium weight, `dim`), then `· N running` (11px, `dim`; empty when nothing is tracked), a 13px spinner-style icon while a sync runs (`mods/workspace-chrome/spinner.svg`, 11px, spinning), and at the right a 13px clock icon (`mods/workspace-chrome/clock.svg`) that is the Refresh button.
- **Notices** (16px side padding), only when needed: `Paused until HH:MM (rate limit)` in `theme().working` at 11.5px; the first error in `theme().blocked` at 11px, truncated, full list in its tooltip; `No pushes or PRs in open spaces.` (12px, `dim`) when the list is empty.
- **List** (scrolls vertically, scrollbar always shown, 8px side padding), made of:
  - **Space header** (28px, 8px top padding, 10.5px, `muted`): the space's name, the number of entries, and, when folded, a 6px dot (red if any entry failed, else yellow if any runs) and a right chevron (`mods/workspace-chrome/chevron-right.svg`, 11px). Entries with no live space go in a group called `Other`, always last.
  - **Entry row** (28px, 8px side padding, 8px corner radius, 8px gap): a 6px round status dot; the title `#12 · repo · branch` (12px, truncated; the `#12` is left out for a branch without a PR); the time on the right (10.5px, `muted`): `HH:MM` if it changed today, otherwise `27 Nov`.
- **Dot colors:** red `#f0443a` (pipeline failed, or the open PR has a merge conflict), yellow `#e3b341` (pipelines running), green `#2ea043` (open PR/MR, ready), `theme().muted` grey (merged, closed, or a branch without a PR).
- **Title color:** `theme().foreground` for failed or running rows (and the row under the pointer), `theme().dim` for the rest.
- **When the sidebar is narrower than 160px** the block shows only the empty panel (background and top border).

## How it behaves

- **Statuses.** Failure: red dot, row first. Running: yellow. Open and ready: green. Merged/closed/branch-only: grey. Order inside a space: failures, running, open PRs, merged/closed, plain branches; newest change first within each. Spaces are ordered by their most urgent entry.
- **The whole path** is in the tooltip as a chain: `conflict`, `checks ✓|✗|●|·|–`, `merged`, `closed`, `after merge ✓|✗|●`, joined by ` → ` (for example `checks ✓ → merged → after merge ●`). The tooltip also has the PR title, `repo · branch`, `commit <8 chars>`, `Failing: job, job`, `From terminal <address>` (with `(closed)` if it is gone), `Updated 3m ago · via hook`, and `Click to open`.
- **Hover** on a row: row background `theme().hover`; the time is replaced by an `x` icon (`mods/workspace-chrome/x.svg`, 11px, tooltip `Remove`) that removes the entry.
- **Click** on a row opens the PR/MR URL (or the checks/post-merge URL) with the macOS `open` command. For a failure after merge it opens the post-merge pipeline.
- **Tell agent:** on a failed row whose agent terminal is still live, a 20px high red-bordered button `Tell agent` (10.5px, red text) appears. It sends one line to that terminal with `hc send <terminal> <text>`: `[ci-watch] CI failed: <url>. Failing: <jobs>. <link> Please look into it.` (variants: `The pipeline after merge failed`, `The PR/MR has a merge conflict with its target branch`). A toast confirms (`Sent to the agent`, info, 3s) or warns (`Couldn't reach the agent`, warning, 6s).
- **Folding:** clicking a space header folds or unfolds it; the choice is remembered in `localStorage` key `folded`.
- **Toasts:** a failure that was not failed before: `CI failed · repo` or `Merge conflict · repo`, body `branch · #12`, level error, 15s. A merged PR whose pipeline turned green: `Merged and green · repo`, level success, 6s. Nothing is announced on the first load.
- **Refresh:** every 5s a timer checks whether a sync is due: every 20s while something runs, every 120s otherwise (skipped while the window is hidden). The clock button syncs at once. The core itself decides what is actually due (see Built from).
- **Demo mode:** `props: {"demo": true}` on the block shows seven made-up entries in two spaces (`api`, `web-app`, repos under a made-up `acme` owner), polls nothing and sends nothing. An open mod instance keeps its old props, so give the block a new id to see the change.

## Built from

**Mod** `mods/ci-watch/`: `mod.json` is `{ "place": "none", "title": "CI Watch" }`; `main.js` is one `View` class (`CiWatch`) using `gpui-kit` (`View, div, svg`), `gpui-base` (`v_flex, h_flex`) and `herdr` (`checking, exec, hc, home, layout, notify, props, readTextFile, spaces, terminals, theme, window, writeTextFile`). Only prop: `demo` (boolean). It also reads the layout node with id `sidebar` (`layout()`, `size.px`) for the 160px narrow check. Shipped icons used: `mods/workspace-chrome/{spinner,chevron-right,x,clock}.svg`.

Layout block (add to the sidebar column of a layout):

```json
{ "id": "ci-watch", "type": "block", "content": { "mod": "ci-watch" }, "size": { "weight": 1 }, "min": 90 }
```

**What it does each sync:**
1. `spaces()` and `terminals()` give the live local spaces (those without a `machine`) and the terminals of each (address, `cwd`, `branch`); a terminal with no `herdr.space` label follows its parent's space (up to 8 levels). Terminals that are `finished` or `exited` are skipped.
2. That snapshot is written with `writeTextFile` (compare-and-swap) to `~/.config/ci-watch/state/ci-watch-spaces.json`, only when it changed.
3. `python3 -I <ci-watch> sync --spaces <that file>` runs through `exec` (60s timeout). It prints JSON: `items`, `rate`, `paused_until`, `errors`, `synced_at`. Each item has `id`, `space`, `repo`, `branch`, `sha`, `pr {number,url,title,state,conflict}`, `checks {state,url,failing[]}`, `post_merge`, `result` (`failure|running|success|none`), `phase`, `terminal`, `source` (`hook` or `cwd`), `created`, `changed`, `updated`.
4. Clicking Remove runs `ci-watch remove <id>`; Tell agent runs `hc send`.
5. `python3` is looked up as `python3`, `/usr/local/bin/python3`, `/opt/homebrew/bin/python3`. The core is `~/.local/bin/ci-watch` if it exists, else `../../bin/ci-watch` relative to the real location of the mod folder.

**Programs** (Python 3.11+, standard library only), in `bin/` of the repo:
- `ci-watch`: the core. Subcommands `sync`, `add`, `remove`. Stores `~/.config/ci-watch/state/ci-watch.json` (override with `CI_WATCH_HOME`, config with `CI_WATCH_CONFIG`). Discovers branches from terminal folders with `git -C <cwd> remote get-url origin`, `rev-parse`, and the user's recent PRs/MRs. Polls with `gh api graphql` (one query per GitHub account), `gh api search/issues`, `gh run list` (after a merge) and `glab api ... --hostname <host>` (GitLab). `ssh -G <alias>` resolves host aliases. Poll defaults: 20s while something runs, 60s for open PRs, 240s idle (`config.json` key `poll`); never for finished entries; half as often below 20% of the remaining GitHub limit, paused until reset below 5%. Optional `github_accounts` (`name`, `gh_config_dir`, `paths`, `owners`, `ssh_hosts`) picks a `gh` account per folder, owner or SSH alias.
- `ci-watch-hook`: a `PostToolUse` hook for the Bash tool in Claude Code and Codex; when the agent runs `gh pr create`, `glab mr create` or `git push` it records the PR/branch with the agent's terminal by calling `ci-watch add` (no network).
- `ci-wait <pr-url | branch>`: lets an agent wait for CI from the state file without API calls; exit 0 success, 1 failure, 2 not tracked or timeout.

`install.sh` symlinks `mods/ci-watch` to `~/.config/herdr-app/mods/ci-watch` and `bin/*` to `~/.local/bin/`, and prints the two hook snippets.

## Watch out

- **What it reaches.** Network: indirectly, through `gh` and `glab` (GitHub and GitLab API calls with the person's own logins); the mod itself opens no sockets. Programs it runs: `python3` (with `-I`), `ci-watch`, `gh`, `glab`, `git`, `ssh -G`, `hc send`, and macOS `open <url>` on click. Files outside its folder: reads and writes `~/.config/ci-watch/` (state, spaces snapshot, optional `config.json`); reads the working folders of open terminals through `git`; reads `~/.config/gh*` through `gh`. Tell the person this before installing. The optional hook is not installed by the mod: the person adds it by hand to `~/.claude/settings.json` and `~/.codex/hooks.json` by hand.
- **The mod alone does nothing.** Gallery installers copy only `mods/ci-watch/`. The programs `ci-watch`, `ci-watch-hook` and `ci-wait` must be on the machine: copy `bin/*` from this repo to `~/.local/bin/` (`install.sh` does it) and make them executable. Without `ci-watch` the block shows an error line (`ci-watch failed`). `~/.local/bin` must be on `PATH` for the hook and `ci-wait`.
- Needs Python 3.11+, `gh` and/or `glab` logged in, and `hc` (herdr-core). Tested on macOS only; `open` is macOS-specific, so clicks do nothing useful elsewhere.
- Without the hook it still finds branches from terminal folders and the person's own recent PRs, only later.
- Entries belong to the space they appeared in and are dropped when it closes; a removed worktree does not drop an entry (the post-merge pipeline runs then).
- Herdr rewrites `gpui-kit.d.ts`, `herdr.d.ts` and `jsconfig.json` in the mod folder on start; do not ship them.
- Narrow sidebar (<160px) is blank by design. `hc send` only works while the agent terminal is live, so the button disappears for closed terminals.
- The `sidebar` id is assumed for the narrow check; with another id the block never goes blank.

## Done when

- `herdr-app check` passes for `mods/ci-watch`, and the block with `{"mod": "ci-watch"}` appears in the sidebar column.
- With `props: {"demo": true}` the list shows two groups (`api`, `web-app`), 7 rows, a red `Tell agent` button on the failed rows, and the header reads `CI · 2 running`.
- A failed row sorts above a running row, which sorts above a green open PR, above a merged one, above a plain branch.
- Hovering a row swaps its time for an `x`; clicking a space header folds it, shows a red or yellow 6px dot when needed, and the fold survives a restart.
- With real data: in a space whose terminal is in a repo with a pushed branch, a row `repo · branch` appears within about 2 minutes; running `gh pr create` from an agent with the hook installed adds `#N · repo · branch` immediately.
- `ci-wait <pr-url>` exits 0, 1 or 2 as described, using only the state file.
- Making the sidebar narrower than 160px blanks the block.

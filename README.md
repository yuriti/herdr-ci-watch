# herdr-ci-watch

> A sidebar block for [Herdr](https://herdr.dev) that shows the branches, pull/merge requests and pipelines of every
> open space — so a red pipeline your agent forgot about doesn't go unnoticed.

Unofficial; not affiliated with Herdr.

For the Herdr mod gallery (herdr.dev/mods), see [RECIPE.md](RECIPE.md).

## What it is

Agents push branches, open PRs/MRs and then often move on before CI finishes. CI Watch keeps one list of all of that
across your Herdr spaces:

- **one line per PR/MR or pushed branch**: `● #12 · repo · branch   14:32`;
- **color**: red — a pipeline failed or the PR has a merge conflict; yellow — pipelines are running; green — an open
  PR/MR is ready; grey — merged, closed, or a branch without a PR;
- **the whole path**: PR checks → merged → the pipeline on the target branch after the merge;
- **"Tell agent"** on a failure pastes what failed (job names, link) into the terminal of the agent that opened the PR;
- a toast when something turns red;
- entries stay until you close their space (or remove one by hand).

It is three small programs and a mod. No agent or model is involved in watching.

## Screenshot

![CI Watch in the Herdr sidebar](preview.png)

The sidebar shows the status of each tracked branch and pull request.

Demo mode for screenshots: set `"props": {"demo": true}` on the block in your layout. The block then shows made-up repositories, polls nothing and sends nothing. Herdr keeps an already open mod instance when props change, so give the block a new id to see the change.

## Requirements

- [Herdr](https://herdr.dev) desktop app with herdr-core (`hc`).
- Python 3.11+ (standard library only).
- [`gh`](https://cli.github.com) for GitHub and/or [`glab`](https://gitlab.com/gitlab-org/cli) for GitLab, logged in.
- Tested on macOS.

## Install

```sh
git clone <repository-url>
cd herdr-ci-watch
./install.sh
```

`install.sh` links `mods/ci-watch` into `~/.config/herdr-app/mods/` and `bin/*` into `~/.local/bin/`, then prints the
hook snippets for Claude Code and Codex. Add the block to your layout's sidebar column, for example:

```json
{ "id": "ci-watch", "type": "block", "content": { "mod": "ci-watch" }, "size": { "weight": 1 }, "min": 90 }
```

### Hooks (optional, recommended)

`ci-watch-hook` is a `PostToolUse` hook for the Bash tool. When an agent runs `gh pr create`, `glab mr create` or
`git push`, it records the PR/MR or branch together with the agent's terminal — instantly, without network calls. Without
hooks CI Watch still finds branches from the folders of your terminals and your own recent PRs/MRs, just later.

## Configure

Optional. Copy `config.example.json` to `~/.config/ci-watch/config.json` (or point `CI_WATCH_CONFIG` at a file):

- `github_accounts` — if you use several `gh` accounts, pick one per folder glob, repository owner or SSH host alias
  (`gh_config_dir` is passed as `GH_CONFIG_DIR`). Without it the default `gh` account is used.
- `poll` — seconds between checks: `active` (something runs), `open_pr` (open PR waiting for merge), `idle`.

GitLab hosts come from your remotes; SSH aliases are resolved with `ssh -G`. Hosts where `glab` isn't logged in show an
error line in the block instead of failing.

## Agents waiting for CI

Instead of `gh pr checks --watch` (which polls the API every few seconds per agent), an agent can run:

```sh
ci-wait <pr-or-mr-url | branch>      # exit 0 success, 1 failure, 2 not tracked / timeout
```

It reads CI Watch's state and makes no API calls of its own.

## How it works

```
Claude Code / Codex ──PostToolUse──► ci-watch-hook ──► ci-watch add      (no network)
Herdr sidebar mod ──every 20 s / 2 min──► ci-watch sync --spaces <live spaces and terminals>
                                            │  discover branches from terminal folders
                                            │  poll what is due: one GraphQL query per GitHub account,
                                            │  glab api for GitLab, gh run list after a merge
                                            ▼
                               ~/.config/ci-watch/state/ci-watch.json ◄── ci-wait
```

- **Rate limits.** GitHub's limit is shared with your agents, so CI Watch stays small: one GraphQL query per account
  per poll for all entries, 20 s only while something runs, 60 s for open PRs, minutes otherwise, never for finished
  entries. Below 20% of the remaining limit it polls half as often; below 5% it pauses until the reset and says so.
- **Cleanup.** Entries belong to the Herdr space they appeared in and are dropped when that space is closed. A removed
  worktree doesn't drop an entry — that is exactly when the post-merge pipeline runs.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

The tests use a temporary home and fake `gh`, `glab`, `git` and `ssh`; they never touch your configs or the network.
Before every commit run `scripts/check-private.sh .`.

## License

[MIT](LICENSE). Herdr and gpui-kit are Apache-2.0 and are not redistributed here; the generated `gpui-kit.d.ts`,
`herdr.d.ts` and `jsconfig.json` are rewritten by Herdr on every start and are git-ignored.

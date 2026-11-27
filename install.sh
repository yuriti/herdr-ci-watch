#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.config/herdr-app/mods" "$HOME/.local/bin"
ln -sfn "$root/mod/ci-watch" "$HOME/.config/herdr-app/mods/ci-watch"
for file in "$root"/bin/*; do
  ln -sfn "$file" "$HOME/.local/bin/$(basename "$file")"
done
cat <<'SNIPPETS'
Add this PostToolUse hook to ~/.claude/settings.json:
{
  "hooks": {
    "PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "$HOME/.local/bin/ci-watch-hook"}]}]
  }
}

Add this PostToolUse hook to ~/.codex/hooks.json:
{
  "hooks": {
    "PostToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "$HOME/.local/bin/ci-watch-hook"}]}]
  }
}
SNIPPETS

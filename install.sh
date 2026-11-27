#!/usr/bin/env bash
# Links the mod and the commands from this checkout. Nothing is copied.
# A real file or folder (not a symlink) already at a target is never overwritten:
# the script says what to do and skips it.
set -u
root="$(cd "$(dirname "$0")" && pwd)"
status=0

link() {  # link <source> <target>
  src="$1"; dst="$2"
  mkdir -p "$(dirname "$dst")"
  if [ -L "$dst" ]; then
    ln -sfn "$src" "$dst" && echo "linked   $dst -> $src"
  elif [ -e "$dst" ]; then
    echo "SKIPPED  $dst exists and is not a symlink. Move it away, then run install.sh again:" >&2
    echo "           mv \"$dst\" \"$dst.bak\"" >&2
    status=1
  else
    ln -s "$src" "$dst" && echo "linked   $dst -> $src"
  fi
}

link "$root/mods/ci-watch" "$HOME/.config/herdr-app/mods/ci-watch"
for file in "$root"/bin/*; do
  link "$file" "$HOME/.local/bin/$(basename "$file")"
done

case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "NOTE: ~/.local/bin is not on your PATH; add it to your shell profile." ;; esac

cat <<'SNIPPETS'

Optional: per-account GitHub settings and poll intervals:
  mkdir -p ~/.config/ci-watch && cp config.example.json ~/.config/ci-watch/config.json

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
exit $status

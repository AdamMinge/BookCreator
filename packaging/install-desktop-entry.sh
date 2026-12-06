#!/usr/bin/env bash
# Adds BookCreator to the application menu of this user (nothing is installed system-wide).
#
#   packaging/install-desktop-entry.sh
#
# Writes ~/.local/share/applications/bookcreator.desktop, with Exec pointing at this checkout's
# .venv/bin/bookcreator, and copies the icon next to it. Run `uv sync` first so that the launcher
# exists. Run it again after moving the checkout.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(dirname "$here")"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
launcher="$repo/.venv/bin/bookcreator"

if [ ! -x "$launcher" ]; then
  echo "Missing $launcher. Run 'uv sync' in $repo first." >&2
  exit 1
fi
case "$repo" in
  *[[:space:]]*) echo "The checkout path must not contain spaces: $repo" >&2; exit 1 ;;
esac

mkdir -p "$data/applications" "$data/icons/hicolor/scalable/apps"
cp "$here/bookcreator.svg" "$data/icons/hicolor/scalable/apps/bookcreator.svg"
sed "s|@REPO@|$repo|g" "$here/bookcreator.desktop" > "$data/applications/bookcreator.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$data/applications" 2>/dev/null || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t "$data/icons/hicolor" 2>/dev/null || true
fi
echo "Installed $data/applications/bookcreator.desktop"

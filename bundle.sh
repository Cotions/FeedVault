#!/bin/bash
# FeedVlt — build one self-contained executable.
#
#   ./bundle.sh             build ./dist/feedvlt
#   ./bundle.sh --install   build, then install to ~/.local/bin + app menu entry
#   ./bundle.sh --uninstall remove the installed copy (config and data stay)
#
# The binary carries its own Python, the backend, the native part (native/:
# the front server and the dHash library, built with cargo), the built UI and
# the userscript. It reads ~/.config/feedvlt/config.json like ./run.sh does and
# writes nothing next to itself. The downloaders and ffmpeg are not in it.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV="$ROOT/backend/venv"
OUT="$ROOT/dist/feedvlt"

BIN_DIR="$HOME/.local/bin"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
APP_DIR="$DATA_HOME/applications"

say()  { printf '\033[1;32m▸\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

MODE=build
for arg in "$@"; do
  case "$arg" in
    --install)   MODE=install ;;
    --uninstall) MODE=uninstall ;;
    # The comment block under the #! line, up to the first line that is not one.
    --help|-h) awk 'NR == 1 { next } !/^#/ { exit } { sub(/^# ?/, ""); print }' "$0"; exit 0 ;;
    *) die "Unknown option: $arg (try --help)" ;;
  esac
done

refresh_menu() {
  command -v update-desktop-database &>/dev/null && update-desktop-database "$APP_DIR" 2>/dev/null || true
  # An icon-theme.cache left there by another app's installer lists the icons
  # it knew then, and GTK believes it for as long as it is not older than the
  # theme directory: the menu entry shows with no icon. The touch outdates the
  # cache, the rebuild (where the tool exists) puts the new icon in it.
  local theme="${ICON_DIR%/scalable/apps}"
  [ -d "$theme" ] || return 0
  touch "$theme"
  command -v gtk-update-icon-cache &>/dev/null \
    && gtk-update-icon-cache -q -t -f "$theme" 2>/dev/null || true
}

# --- uninstall ------------------------------------------------------------
if [ "$MODE" = uninstall ]; then
  rm -f "$BIN_DIR/feedvlt" "$ICON_DIR/feedvlt.svg" "$APP_DIR/FeedVlt.desktop"
  rm -f "$BIN_DIR/feedvault" "$ICON_DIR/feedvault.svg" "$APP_DIR/FeedVault.desktop"
  refresh_menu
  say "Uninstalled. Your config, database and media were left untouched."
  exit 0
fi

command -v python3 &>/dev/null || die "python3 not found"

# --- UI -------------------------------------------------------------------
if command -v bun &>/dev/null; then PM=bun
elif command -v npm &>/dev/null; then PM=npm
else die "Need bun or npm to build the UI"; fi

# Installed again when package.json or the lockfile is newer than the last
# install, as ./run.sh does: a dependency added since fails the build otherwise.
STAMP="$ROOT/frontend/node_modules/.deps-ok"
if [ ! -f "$STAMP" ] || [ "$ROOT/frontend/package.json" -nt "$STAMP" ] \
   || [ "$ROOT/frontend/package-lock.json" -nt "$STAMP" ]; then
  if command -v npm &>/dev/null; then
    say "Installing UI dependencies (npm)"
    (cd "$ROOT/frontend" && npm ci)
  else
    say "Installing UI dependencies (bun)"
    (cd "$ROOT/frontend" && bun install --no-save)
  fi
  touch "$STAMP"
fi
say "Building UI ($PM)"
(cd "$ROOT/frontend" && "$PM" run build)
[ -f "$ROOT/frontend/dist/index.html" ] || die "UI build produced no index.html"

# --- native part ----------------------------------------------------------
# The front server and the dHash library (native/, Rust), frozen into the
# binary beside the backend. No Rust, no build: there is no Python stand-in.
command -v cargo &>/dev/null \
  || die "cargo not found: FeedVlt's native part (native/) is Rust and the binary needs it. Install it from https://rustup.rs"
say "Building the native part (cargo)"
cargo build --release --locked --manifest-path "$ROOT/native/Cargo.toml"
for f in feedvlt-front libfeedvlt_native.so; do
  [ -f "$ROOT/native/target/release/$f" ] || die "The native build produced no $f"
done

# --- binary ---------------------------------------------------------------
if [ ! -d "$VENV" ]; then
  say "Creating virtualenv"
  python3 -m venv "$VENV"
fi
say "Installing build dependencies"
"$VENV/bin/pip" install -q -r "$ROOT/backend/requirements.txt" -r "$ROOT/packaging/requirements-build.txt"

say "Freezing with PyInstaller (this takes a minute)"
rm -rf "$ROOT/build" "$ROOT/dist"
"$VENV/bin/pyinstaller" \
  --distpath "$ROOT/dist" \
  --workpath "$ROOT/build" \
  --noconfirm --clean --log-level WARN \
  "$ROOT/packaging/feedvlt.spec"

[ -f "$OUT" ] || die "Build failed: $OUT not found"
say "Built $OUT ($(du -h "$OUT" | cut -f1), $("$OUT" --version))"

if [ "$MODE" = build ]; then
  say "Run it:      $OUT"
  say "Install it:  ./bundle.sh --install"
  exit 0
fi

# --- install --------------------------------------------------------------
mkdir -p "$BIN_DIR" "$ICON_DIR" "$APP_DIR"
# The install from before the rename (FeedVault): its binary looks for the
# config and database under the old names, so its menu entry would open an
# empty library.
rm -f "$BIN_DIR/feedvault" "$ICON_DIR/feedvault.svg" "$APP_DIR/FeedVault.desktop"
install -m 755 "$OUT" "$BIN_DIR/feedvlt"
install -m 644 "$ROOT/packaging/feedvlt.svg" "$ICON_DIR/feedvlt.svg"
# Quoted as the desktop entry spec wants, so a space in $HOME does not split
# it. A path with a character that needs more than quotes there (or that sed
# reads) gets no menu entry rather than a wrong one.
case "$BIN_DIR" in
  *[\\\"\`\$%\|\&]*|*$'\n'*)
    warn "No app menu entry: $BIN_DIR has a character a desktop entry cannot hold as it is."
    say "Installed $BIN_DIR/feedvlt"
    exit 0 ;;
esac
sed -e "s|__EXEC__|\"$BIN_DIR/feedvlt\"|" -e "s|__ICON__|feedvlt|" \
  "$ROOT/packaging/FeedVlt.desktop" > "$APP_DIR/FeedVlt.desktop"
chmod 644 "$APP_DIR/FeedVlt.desktop"
refresh_menu

say "Installed $BIN_DIR/feedvlt. Launch it from your app menu, or run: feedvlt"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) warn "$BIN_DIR is not on your PATH." ;;
esac
say "It reads the same config as ./run.sh, so it opens the same library: run one or the other, not both."

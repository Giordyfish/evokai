#!/bin/sh
# Install Evokai Desktop for this person on Linux or macOS, with no administrator password:
#   curl -fsSL https://github.com/Giordyfish/evokai/releases/latest/download/install.sh | sh
# It downloads one file of the latest release, checks its SHA-256 and puts it in place. Run it again to update by hand.
#   EVOKAI_VERSION=0.21.0   that version instead of the latest
#   sh install.sh --remove  take the program away (your data stays)
set -eu

main() {
  releases=https://github.com/Giordyfish/evokai/releases
  if [ -n "${EVOKAI_VERSION:-}" ]; then from="$releases/download/v$EVOKAI_VERSION"; else from="$releases/latest/download"; fi
  [ "$(id -u)" != 0 ] || fail "run it as yourself, not as root: it installs for one person"
  case "$(uname -s)" in
    Linux) system=linux ;;
    Darwin) system=darwin ;;
    *) fail "this script is for Linux and macOS; on Windows use install.ps1" ;;
  esac
  case "$(uname -m)" in
    x86_64 | amd64) processor=x86_64 ;;
    arm64 | aarch64) processor=aarch64 ;;
    *) fail "there is no installer for $(uname -m)" ;;
  esac
  # A shell under Rosetta says x86_64 on an Apple processor.
  if [ "$system" = darwin ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = 1 ]; then processor=aarch64; fi
  [ "$system-$processor" != darwin-x86_64 ] || [ "${1:-}" = --remove ] || fail "there is no installer for a Mac with an Intel processor"
  if [ "${1:-}" = --remove ]; then remove_$system; return; fi

  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  if [ "$system" = linux ]; then file="evokai-desktop-linux-$processor.AppImage"; else file="evokai-desktop-darwin-$processor.app.tar.gz"; fi
  say "Downloading $file"
  get "$from/SHA256SUMS" "$tmp/SHA256SUMS"
  expected=$(awk -v f="$file" '$2 == f { print $1 }' "$tmp/SHA256SUMS")
  # The Mac's file is built apart and may come some hours after the others.
  [ -n "$expected" ] || [ "$system" != darwin ] || fail "the Mac's file of this version is not ready yet: try again later, or choose an earlier one with EVOKAI_VERSION"
  [ -n "$expected" ] || fail "the release does not list $file"
  get "$from/$file" "$tmp/$file"
  if command -v sha256sum >/dev/null 2>&1; then got=$(sha256sum "$tmp/$file"); else got=$(shasum -a 256 "$tmp/$file"); fi
  [ "${got%% *}" = "$expected" ] || fail "the file downloaded is not the one of the release: nothing was installed"
  install_$system "$tmp/$file"
}

say() { printf '%s\n' "$*"; }
fail() { printf 'Evokai Desktop: %s\n' "$*" >&2; exit 1; }
get() { curl --proto '=https' --tlsv1.2 -fsSL --retry 3 -o "$2" "$1" || fail "cannot download $1"; }

inside="Evokai Desktop.app/Contents/MacOS/evokai-desktop"

# Ask a running Evokai to quit and give it time to put the AI tools back.
leave() {
  "$1" --quit >/dev/null 2>&1 || true
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    pgrep -f "evokai.cli desktop run --window" >/dev/null 2>&1 || return 0
    sleep 1
  done
  fail "Evokai is still running: quit it from its icon and try again"
}

# Before the program goes: the AI tools as they were, also after a crash, and the certificate of the chats not trusted.
put_back() {
  leave "$1"
  "$1" --restore >/dev/null 2>&1 || say "The AI tools could not be checked: if one does not answer, see docs/desktop.md."
}

install_linux() {
  data=${XDG_DATA_HOME:-$HOME/.local/share}
  app="$HOME/.local/bin/evokai-desktop"
  mkdir -p "$HOME/.local/bin" "$data/applications" "$data/icons/hicolor/256x256/apps"
  chmod 755 "$1"
  # Taken out of the package: the icon and nothing else.
  (cd "$tmp" && "$1" --appimage-extract 'usr/share/icons/hicolor/256x256*/apps/*.png' >/dev/null 2>&1 || true)
  icon=$(find "$tmp/squashfs-root" -name '*.png' 2>/dev/null | head -n 1)
  if [ -n "$icon" ]; then
    cp "$icon" "$data/icons/hicolor/256x256/apps/evokai-desktop.png"
    # An index another program left here does not know the new icon, and the desktop would show a generic one. It is
    # not used when the folder is newer; the command, where there is one, writes it again.
    touch "$data/icons/hicolor"
    gtk-update-icon-cache -q -f -t "$data/icons/hicolor" >/dev/null 2>&1 || true
  fi
  [ ! -x "$app" ] || leave "$app"
  # A new file in place of the old one: a running program keeps the one it opened.
  mv -f "$1" "$app.new" && mv -f "$app.new" "$app"
  cat > "$data/applications/evokai-desktop.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Evokai Desktop
Comment=Decide what your AI tools may see
Comment[it]=Decidi cosa possono vedere i tuoi strumenti di IA
Exec="$app"
Icon=evokai-desktop
StartupWMClass=evokai-desktop
Categories=Utility;
Terminal=false
EOF
  say "Installed in $app. Open Evokai Desktop from your applications, or run: $app"
}

remove_linux() {
  data=${XDG_DATA_HOME:-$HOME/.local/share}
  [ ! -x "$HOME/.local/bin/evokai-desktop" ] || put_back "$HOME/.local/bin/evokai-desktop"
  rm -f "$HOME/.local/bin/evokai-desktop" "$data/applications/evokai-desktop.desktop" \
    "$data/icons/hicolor/256x256/apps/evokai-desktop.png" "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/Evokai Desktop.desktop"
  say "Removed. Your data is still in $data/evokai-desktop: delete that folder to remove it too."
}

install_darwin() {
  mkdir -p "$HOME/Applications"
  tar -xzf "$1" -C "$tmp"
  [ -d "$tmp/Evokai Desktop.app" ] || fail "the package is not what it should be"
  [ ! -x "$HOME/Applications/$inside" ] || leave "$HOME/Applications/$inside"
  rm -rf "$HOME/Applications/Evokai Desktop.app"
  mv "$tmp/Evokai Desktop.app" "$HOME/Applications/"
  say "Installed in $HOME/Applications. Opening it."
  open "$HOME/Applications/Evokai Desktop.app"
}

remove_darwin() {
  [ ! -x "$HOME/Applications/$inside" ] || put_back "$HOME/Applications/$inside"
  rm -rf "$HOME/Applications/Evokai Desktop.app"
  rm -f "$HOME/Library/LaunchAgents/Evokai Desktop.plist"
  say "Removed. Your data is still in $HOME/Library/Application Support/Evokai Desktop: delete that folder to remove it too."
}

main "$@"

#!/usr/bin/env bash
# Install the Frostmax 240 LCD driver for the current user.
#
#   ./install.sh               normal install
#   ./install.sh --no-udev     skip the system rule (you'll need to be in the
#                              dialout/uucp group yourself)
#   ./install.sh --no-service  don't enable/start the background service
#
# What it does (nothing outside your home folder except step 3):
#   1. checks Python 3.11+, venv, ffmpeg
#   2. creates ~/.local/share/frostmax-lcd/venv and installs the app into it
#   3. installs a udev rule (asks for sudo) so you can use the screen without
#      joining a group, and so ModemManager leaves it alone
#   4. sets up a systemd user service that starts at login
#   5. adds "Frostmax 240 LCD" to your application menu
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPDIR="${XDG_DATA_HOME:-$HOME/.local/share}/frostmax-lcd"
BIN="$APPDIR/venv/bin"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/frostmax-lcd"
RULE=/etc/udev/rules.d/60-frostmax-lcd.rules

DO_UDEV=1
DO_SERVICE=1
for arg in "$@"; do
    case "$arg" in
        --no-udev) DO_UDEV=0 ;;
        --no-service) DO_SERVICE=0 ;;
        -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
        *) echo "unknown option: $arg (try --help)"; exit 1 ;;
    esac
done

step() { printf '\n\033[1;34m==>\033[0m \033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*"; exit 1; }

if [ "$(id -u)" -eq 0 ]; then
    die "run this as your normal user, not with sudo (it asks for sudo itself when needed)"
fi

# ---------------------------------------------------------------- 1. checks
step "Checking requirements"
command -v python3 >/dev/null || die "python3 not found"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || die "Python 3.11 or newer is needed (you have $(python3 --version 2>&1))"
python3 -c 'import venv, ensurepip' 2>/dev/null \
    || die "Python's venv module is missing. Debian/Ubuntu: sudo apt install python3-venv"
echo "Python: $(python3 --version)"
if command -v ffmpeg >/dev/null; then
    echo "ffmpeg: found (videos will work)"
else
    warn "ffmpeg not found: pictures and GIFs work, videos won't. Install the 'ffmpeg' package to fix."
fi
command -v systemctl >/dev/null || { warn "systemd not found: the service won't be set up"; DO_SERVICE=0; }

# ---------------------------------------------------------------- 2. app
step "Installing the app into $APPDIR"
mkdir -p "$APPDIR"
if [ ! -x "$BIN/python" ]; then
    python3 -m venv "$APPDIR/venv"
fi
"$BIN/pip" install --quiet --upgrade pip
"$BIN/pip" install --quiet --upgrade "$SRC"
echo "installed: $("$BIN/pip" show frostmax-lcd | grep ^Version)"

# command-line shortcuts in ~/.local/bin (usually on your PATH)
mkdir -p "$HOME/.local/bin"
for cmd in frostmax-lcd frostmax-lcd-settings frostmax-lcd-test; do
    ln -sf "$BIN/$cmd" "$HOME/.local/bin/$cmd"
done

# a commented config file to start from (kept if you already have one)
mkdir -p "$CONF_DIR"
if [ ! -f "$CONF_DIR/config.toml" ]; then
    cp "$SRC/packaging/config.example.toml" "$CONF_DIR/config.toml"
    echo "created $CONF_DIR/config.toml"
fi

# ---------------------------------------------------------------- 3. udev
if [ "$DO_UDEV" -eq 1 ]; then
    step "Screen access rule (needs sudo)"
    if [ -f "$RULE" ] && cmp -s "$RULE" "$SRC/packaging/60-frostmax-lcd.rules"; then
        echo "already installed: $RULE"
    else
        echo "This copies a small rule to $RULE so that whoever is logged in"
        echo "can use the screen, and ModemManager doesn't mistake it for a modem."
        sudo install -m 644 "$SRC/packaging/60-frostmax-lcd.rules" "$RULE"
        sudo udevadm control --reload-rules
        sudo udevadm trigger --action=change --subsystem-match=tty
        echo "installed: $RULE"
    fi
fi

# ---------------------------------------------------------------- 4. service
mkdir -p "$UNIT_DIR"
sed "s|@BIN@|$BIN|g" "$SRC/packaging/frostmax-lcd.service" > "$UNIT_DIR/frostmax-lcd.service"
if [ "$DO_SERVICE" -eq 1 ]; then
    step "Starting the background service (and at every login)"
    systemctl --user daemon-reload
    systemctl --user enable --now frostmax-lcd.service
    systemctl --user restart frostmax-lcd.service      # pick up a new version on re-install
    sleep 3
    systemctl --user --no-pager --lines=3 status frostmax-lcd.service || true
fi

# ---------------------------------------------------------------- 5. menu
step "Adding \"Frostmax 240 LCD\" to the application menu"
mkdir -p "$APPS_DIR"
sed "s|@BIN@|$BIN|g" "$SRC/packaging/frostmax-lcd.desktop" > "$APPS_DIR/frostmax-lcd.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" 2>/dev/null || true

step "Done"
cat <<EOF
Open "Frostmax 240 LCD" from your application menu to change what the screen shows.

Useful commands:
  frostmax-lcd-settings                     settings window
  systemctl --user status frostmax-lcd      is the service running?
  journalctl --user -u frostmax-lcd -f      live log
  frostmax-lcd-test                         connection test (stop the service first)
EOF
if [ "$DO_UDEV" -eq 0 ]; then
    echo
    echo "You skipped the udev rule: make sure you're in the group that owns /dev/ttyACM*"
    echo "(ls -l /dev/ttyACM0), e.g.  sudo usermod -aG dialout \$USER  then log out and in."
fi
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *)
    echo; warn "$HOME/.local/bin isn't on your PATH, so type the full path: $BIN/frostmax-lcd-settings" ;;
esac

#!/usr/bin/env bash
# Remove the Frostmax 240 LCD driver installed by install.sh.
#   ./uninstall.sh              remove the app, service, menu entry and udev rule
#   ./uninstall.sh --purge      also delete your settings (~/.config/frostmax-lcd)
set -uo pipefail

APPDIR="${XDG_DATA_HOME:-$HOME/.local/share}/frostmax-lcd"
UNIT="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/frostmax-lcd.service"
DESKTOP="${XDG_DATA_HOME:-$HOME/.local/share}/applications/frostmax-lcd.desktop"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/frostmax-lcd"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/frostmax-lcd"
RULE=/etc/udev/rules.d/60-frostmax-lcd.rules

echo "==> Stopping the service"
systemctl --user disable --now frostmax-lcd.service 2>/dev/null || true
rm -f "$UNIT"
systemctl --user daemon-reload 2>/dev/null || true

echo "==> Removing the app and menu entry"
rm -rf "$APPDIR" "$CACHE_DIR"
rm -f "$DESKTOP"
for cmd in frostmax-lcd frostmax-lcd-settings frostmax-lcd-test; do
    [ -L "$HOME/.local/bin/$cmd" ] && rm -f "$HOME/.local/bin/$cmd"
done

if [ -f "$RULE" ]; then
    echo "==> Removing the udev rule (needs sudo)"
    sudo rm -f "$RULE" && sudo udevadm control --reload-rules
fi

if [ "${1:-}" = "--purge" ]; then
    rm -rf "$CONF_DIR"
    echo "==> Settings deleted"
else
    echo "Your settings are kept in $CONF_DIR (use --purge to delete them)."
fi
echo "Done."

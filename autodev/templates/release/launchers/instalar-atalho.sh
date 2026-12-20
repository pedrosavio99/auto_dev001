#!/usr/bin/env bash
# Cria o ícone "AutoDev" no menu de aplicativos (Linux). Para remover: rm ~/.local/share/applications/autodev.desktop
SELF="$(readlink -f "${BASH_SOURCE[0]}")"; DIR="$(dirname "$SELF")"
if [ -f "$DIR/autodev/cli.py" ]; then HERE="$DIR"; else HERE="$(cd "$DIR/.." && pwd)"; fi
APPS="$HOME/.local/share/applications"; mkdir -p "$APPS"
cat > "$APPS/autodev.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=AutoDev
Comment=Laço autônomo de desenvolvimento
Exec=bash "$HERE/bin/autodev-app"
Icon=$HERE/autodev/app/icon.svg
Terminal=true
Categories=Development;
DESK
chmod +x "$APPS/autodev.desktop"
echo "Pronto: procure 'AutoDev' no menu de aplicativos."

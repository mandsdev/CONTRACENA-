#!/bin/bash
DESTINO="$HOME/Library/LaunchAgents/com.contracena.servidor.plist"
launchctl bootout "gui/$(id -u)" "$DESTINO" 2>/dev/null || true
rm -f "$DESTINO"
echo "Servidor do Contracena desligado. Ele não vai mais ligar sozinho."

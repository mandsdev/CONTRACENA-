#!/bin/bash
set -e
PASTA="$(cd "$(dirname "$0")" && pwd)"
DESTINO="$HOME/Library/LaunchAgents/com.contracena.servidor.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cp "$PASTA/com.contracena.servidor.plist" "$DESTINO"
launchctl bootout "gui/$(id -u)" "$DESTINO" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$DESTINO"
sleep 3
if curl -s http://127.0.0.1:8000/status > /dev/null; then
    echo "Servidor do Contracena ligado em http://localhost:8000"
    echo "Ele liga sozinho sempre que você entrar no Mac e reinicia se cair."
else
    echo "Ainda está ligando. Se demorar, veja o que aconteceu com:"
    echo "tail -n 30 $PASTA/data/servidor.log"
fi

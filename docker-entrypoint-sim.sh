#!/usr/bin/env bash
set -euo pipefail

echo "[SIM] A iniciar servidor XMPP (pyjabber) em localhost:5222..."
pyjabber --database_in_memory --host localhost --client_port 5222 -f &
XMPP_PID=$!

cleanup() {
  echo "[SIM] A encerrar pyjabber..."
  kill "$XMPP_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Esperar até a porta 5222 aceitar ligações
for i in $(seq 1 30); do
  if python3 -c "import socket; s=socket.create_connection(('localhost', 5222), 1); s.close()" 2>/dev/null; then
    echo "[SIM] Servidor XMPP pronto."
    break
  fi
  sleep 1
done

echo "[SIM] A iniciar simulação multi-agente (main.py)..."
exec python3 main.py

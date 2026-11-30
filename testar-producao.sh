#!/bin/bash
set -e
cd "$HOME/filmes"
bash atualizar-site.sh
export PORT=8080
export PASTA_DOS_DADOS=/tmp/contracena-producao
export MOSTRAR_DOCUMENTACAO=nao
export CRIAR_PERFIS_DE_TESTE=nao
export ENDERECO_DO_SITE=http://localhost:8080
echo "Abrindo em http://localhost:8080  (Ctrl+C para parar)"
.venv/bin/python -m app.iniciar

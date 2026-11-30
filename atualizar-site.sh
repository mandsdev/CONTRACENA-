#!/bin/bash
set -e
cd "$HOME/frontend"
npm run build
rm -rf "$HOME/filmes/site"
cp -R dist "$HOME/filmes/site"
echo "Site compilado e copiado para ~/filmes/site"

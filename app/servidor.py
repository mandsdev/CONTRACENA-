import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.main import CABECALHOS_DE_SEGURANCA
from app.main import app as api

PASTA_DO_SITE = Path(os.getenv("PASTA_DO_SITE") or Path(__file__).resolve().parent.parent / "site")

servidor = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@servidor.middleware("http")
async def colocar_cabecalhos_de_seguranca(request: Request, chamar_rota):
    resposta = await chamar_rota(request)
    for nome, valor in CABECALHOS_DE_SEGURANCA.items():
        resposta.headers.setdefault(nome, valor)
    if request.url.path.startswith("/assets/"):
        resposta.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    elif not request.url.path.startswith("/api/"):
        resposta.headers.setdefault("Cache-Control", "no-cache")
    return resposta


@servidor.get("/saude")
def saude():
    return {"ok": True}


servidor.mount("/api", api)

if (PASTA_DO_SITE / "index.html").exists():
    servidor.mount("/", StaticFiles(directory=PASTA_DO_SITE, html=True), name="site")
else:

    @servidor.get("/")
    def sem_site():
        return {"aviso": "O site ainda não foi compilado. Rode o atualizar-site.sh e suba de novo."}

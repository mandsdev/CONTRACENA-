import os

import httpx
from dotenv import load_dotenv

load_dotenv()

TMDB_API_KEY = os.getenv("TMDB_API_KEY", "")
TMDB_URL = "https://api.themoviedb.org/3"
IMAGEM_URL = "https://image.tmdb.org/t/p/w500"


def chave_configurada():
    return bool(TMDB_API_KEY) and TMDB_API_KEY != "cole_sua_chave_aqui"


def pedir(caminho, **params):
    if len(TMDB_API_KEY) > 40:
        headers = {"Authorization": f"Bearer {TMDB_API_KEY}"}
    else:
        headers = {}
        params["api_key"] = TMDB_API_KEY

    resposta = httpx.get(
        f"{TMDB_URL}{caminho}",
        params={"language": "pt-BR", **params},
        headers=headers,
        timeout=15,
    )
    resposta.raise_for_status()
    return resposta.json()

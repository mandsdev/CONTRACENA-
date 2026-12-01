import time

import httpx

from app.database import conectar, criar_tabelas, salvar_titulo, salvar_traducao
from app.idioma import IDIOMAS_EXTRAS, LINGUA_DO_TMDB
from app.tmdb import IMAGEM_URL, chave_configurada, pedir

PAGINAS_FILMES_POPULARES = 50
PAGINAS_FILMES_MAIS_VOTADOS = 50
PAGINAS_SERIES_POPULARES = 25
PAGINAS_SERIES_MAIS_VOTADAS = 50

VERSAO_DO_CATALOGO = 4

GENEROS_DE_SERIE = {
    10759: [28, 12],
    10765: [878, 14],
    10768: [10752],
    10762: [10751],
}
SERIES_IGNORADAS = {10763, 10764, 10766, 10767}


def converter_generos_de_serie(genero_ids):
    convertidos = []
    for genero_id in genero_ids:
        convertidos.extend(GENEROS_DE_SERIE.get(genero_id, [genero_id]))
    return list(dict.fromkeys(convertidos))


def importar_generos(conexao):
    generos = pedir("/genre/movie/list")["genres"]
    for genero in generos:
        conexao.execute(
            "INSERT OR REPLACE INTO generos (id, nome) VALUES (?, ?)",
            (genero["id"], genero["name"]),
        )
    return len(generos)


def salvar_do_tmdb(conexao, item, tipo, exigir_sinopse=True):
    if not item.get("poster_path") or item.get("adult"):
        return None
    if exigir_sinopse and not item.get("overview"):
        return None

    genero_ids = item.get("genre_ids", [])
    if tipo == "serie":
        if exigir_sinopse and SERIES_IGNORADAS.intersection(genero_ids):
            return None
        genero_ids = converter_generos_de_serie(genero_ids)

    return salvar_titulo(
        conexao,
        tmdb_id=item["id"],
        tipo=tipo,
        titulo=item.get("title") or item.get("name"),
        sinopse=item.get("overview") or "",
        poster=IMAGEM_URL + item["poster_path"],
        lancamento=item.get("release_date") or item.get("first_air_date"),
        nota=item.get("vote_average"),
        popularidade=item.get("popularity"),
        genero_ids=genero_ids,
    )


def importar_lista(conexao, tipo, ordem, paginas, avisar):
    caminho = "/discover/movie" if tipo == "filme" else "/discover/tv"
    nome = "Filmes" if tipo == "filme" else "Séries"
    total = 0
    for pagina in range(1, paginas + 1):
        dados = pedir(
            caminho,
            sort_by=ordem,
            include_adult="false",
            page=pagina,
            **{"vote_count.gte": 200},
        )
        for item in dados["results"]:
            if salvar_do_tmdb(conexao, item, tipo):
                total += 1
        conexao.commit()
        avisar(f"{nome} ({ordem}): página {pagina}/{paginas} ({total} até agora)")
        time.sleep(0.1)
    return total


LISTAS_DO_CATALOGO = (
    ("filme", "popularity.desc", PAGINAS_FILMES_POPULARES),
    ("serie", "popularity.desc", PAGINAS_SERIES_POPULARES),
    ("filme", "vote_count.desc", PAGINAS_FILMES_MAIS_VOTADOS),
    ("serie", "vote_count.desc", PAGINAS_SERIES_MAIS_VOTADAS),
)


def guardar_traducao_do_tmdb(conexao, item, tipo, idioma):
    linha = conexao.execute(
        "SELECT id FROM titulos WHERE tmdb_id = ? AND tipo = ?", (item["id"], tipo)
    ).fetchone()
    if not linha:
        return False
    poster = IMAGEM_URL + item["poster_path"] if item.get("poster_path") else None
    salvar_traducao(conexao, linha["id"], idioma, item.get("title") or item.get("name"), item.get("overview"), poster)
    return True


def importar_traducoes(conexao, avisar):
    for idioma in IDIOMAS_EXTRAS:
        total = 0
        for tipo, ordem, paginas in LISTAS_DO_CATALOGO:
            caminho = "/discover/movie" if tipo == "filme" else "/discover/tv"
            for pagina in range(1, paginas + 1):
                dados = pedir(
                    caminho,
                    language=LINGUA_DO_TMDB[idioma],
                    sort_by=ordem,
                    include_adult="false",
                    page=pagina,
                    **{"vote_count.gte": 200},
                )
                for item in dados["results"]:
                    if guardar_traducao_do_tmdb(conexao, item, tipo, idioma):
                        total += 1
                conexao.commit()
                time.sleep(0.1)
        avisar(f"Traduções em {idioma}: {total} títulos.")


def importar_mais_votados(conexao, avisar):
    filmes = importar_lista(conexao, "filme", "vote_count.desc", PAGINAS_FILMES_MAIS_VOTADOS, avisar)
    series = importar_lista(conexao, "serie", "vote_count.desc", PAGINAS_SERIES_MAIS_VOTADAS, avisar)
    return filmes, series


def importar_tudo(avisar=print):
    if not chave_configurada():
        avisar("Coloque a sua chave do TMDB no arquivo .env antes de importar.")
        return

    criar_tabelas()
    with conectar() as conexao:
        avisar(f"{importar_generos(conexao)} gêneros salvos.")
        importar_lista(conexao, "filme", "popularity.desc", PAGINAS_FILMES_POPULARES, avisar)
        importar_lista(conexao, "serie", "popularity.desc", PAGINAS_SERIES_POPULARES, avisar)
        importar_mais_votados(conexao, avisar)
        importar_traducoes(conexao, avisar)
    avisar("Pronto! Catálogo importado.")


def atualizar_catalogo(avisar=print):
    with conectar() as conexao:
        importar_mais_votados(conexao, avisar)
        importar_traducoes(conexao, avisar)
    avisar("Pronto! Catálogo atualizado.")


ORDEM_DAS_CLASSIFICACOES = ["L", "10", "12", "14", "16", "18"]

EQUIVALENTES_DOS_EUA = {
    "G": "L",
    "PG": "10",
    "PG-13": "14",
    "R": "16",
    "NC-17": "18",
    "TV-Y": "L",
    "TV-G": "L",
    "TV-Y7": "10",
    "TV-PG": "10",
    "TV-14": "14",
    "TV-MA": "18",
}


def normalizar_classificacao_brasileira(valor):
    valor = valor.strip().upper()
    if valor in ("L", "AL", "LIVRE"):
        return "L"
    valor = valor.removeprefix("A")
    return valor if valor in ORDEM_DAS_CLASSIFICACOES else None


def mais_restritiva(classificacoes):
    validas = [c for c in classificacoes if c in ORDEM_DAS_CLASSIFICACOES]
    return max(validas, key=ORDEM_DAS_CLASSIFICACOES.index) if validas else None


def classificacao_do_tmdb(tmdb_id, tipo):
    if tipo == "filme":
        resultados = pedir(f"/movie/{tmdb_id}/release_dates").get("results", [])
        por_pais = {
            r["iso_3166_1"]: [d.get("certification") or "" for d in r.get("release_dates", [])] for r in resultados
        }
    else:
        resultados = pedir(f"/tv/{tmdb_id}/content_ratings").get("results", [])
        por_pais = {r["iso_3166_1"]: [r.get("rating") or ""] for r in resultados}

    brasileira = mais_restritiva(normalizar_classificacao_brasileira(c) for c in por_pais.get("BR", []))
    if brasileira:
        return brasileira
    americana = mais_restritiva(EQUIVALENTES_DOS_EUA.get(c.strip().upper()) for c in por_pais.get("US", []))
    return americana or ""


def preencher_classificacoes(avisar=print):
    with conectar() as conexao:
        pendentes = conexao.execute("SELECT id, tmdb_id, tipo FROM titulos WHERE classificacao IS NULL").fetchall()
        if not pendentes:
            return
        avisar(f"Buscando a classificação indicativa de {len(pendentes)} títulos...")
        for posicao, linha in enumerate(pendentes, 1):
            try:
                classificacao = classificacao_do_tmdb(linha["tmdb_id"], linha["tipo"])
            except httpx.HTTPError as erro:
                avisar(f"Não consegui a classificação do título {linha['id']}: {erro}")
                continue
            conexao.execute("UPDATE titulos SET classificacao = ? WHERE id = ?", (classificacao, linha["id"]))
            if posicao % 50 == 0:
                conexao.commit()
                avisar(f"Classificações: {posicao}/{len(pendentes)}")
            time.sleep(0.05)
    avisar("Pronto! Classificações salvas.")


if __name__ == "__main__":
    from app.perfis_teste import criar_perfis_teste

    importar_tudo()
    criar_perfis_teste()

import asyncio
import contextlib
import hashlib
import hmac
import os
import html
import base64
import json
import re
import secrets
import shutil
import threading
import time
import math
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher, get_close_matches
from datetime import date, datetime, timezone
from typing import Annotated, Any

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from app.backup import iniciar_copias_diarias, montar_backup_completo
from app.correio import enviar_email
from app.database import (
    NOMES_DE_USUARIO_RESERVADOS,
    PASTA_DOS_DADOS,
    conectar,
    contar_titulos,
    criar_tabelas,
    ler_configuracao,
    ler_traducoes,
    salvar_configuracao,
    salvar_titulo,
    salvar_traducao,
)
from app.idioma import (
    EMAIL_DE_CONFIRMACAO,
    EMAIL_DE_NOVA_SENHA,
    IDIOMAS_EXTRAS,
    LINGUA_DO_TMDB,
    ROTULOS_DA_EQUIPE,
    escolher_idioma,
    idioma_atual,
    lingua_do_tmdb,
    traduzir,
)
from app.importar import (
    ORDEM_DAS_CLASSIFICACOES,
    VERSAO_DO_CATALOGO,
    atualizar_catalogo,
    classificacao_do_tmdb,
    guardar_traducao_do_tmdb,
    importar_tudo,
    preencher_classificacoes,
    salvar_do_tmdb,
)
from app.match import calcular_sintonia, perfil_de_generos
from app.perfis_teste import criar_perfis_teste
from app.seguranca import conferir_senha, gerar_hash, novo_token, precisa_refazer_o_hash, problema_na_senha
from app.tmdb import IMAGEM_URL, chave_configurada, pedir

UM_DIA = 60 * 60 * 24
EMAIL_DO_SUPORTE = os.getenv("EMAIL_DO_SUPORTE", "amandaafsoarees@gmail.com")
ADMINS = {email.strip().lower() for email in os.getenv("ADMINS", "").split(",") if email.strip()}
FOTO_URL = "https://image.tmdb.org/t/p/w185"
GENEROS_ESCONDIDOS = ("Cinema TV",)

MOSTRAR_DOCUMENTACAO = os.getenv("MOSTRAR_DOCUMENTACAO", "sim").lower() == "sim"
CRIAR_PERFIS_DE_TESTE = os.getenv("CRIAR_PERFIS_DE_TESTE", "nao").lower() == "sim"
ENDERECOS_PERMITIDOS = [
    endereco.strip().rstrip("/")
    for endereco in os.getenv("ENDERECO_DO_SITE", "").split(",")
    if endereco.strip().startswith("https://")
]

app = FastAPI(
    title="Contracena API",
    docs_url="/docs" if MOSTRAR_DOCUMENTACAO else None,
    redoc_url="/redoc" if MOSTRAR_DOCUMENTACAO else None,
    openapi_url="/openapi.json" if MOSTRAR_DOCUMENTACAO else None,
)

CABECALHOS_DE_SEGURANCA = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def colocar_cabecalhos_de_seguranca(request: Request, chamar_rota):
    idioma_atual.set(escolher_idioma(request.headers.get("x-idioma"), request.headers.get("accept-language")))
    resposta = await chamar_rota(request)
    for nome, valor in CABECALHOS_DE_SEGURANCA.items():
        resposta.headers.setdefault(nome, valor)
    return resposta


app.add_middleware(
    CORSMiddleware,
    allow_origins=ENDERECOS_PERMITIDOS,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)

criar_tabelas()


@app.exception_handler(HTTPException)
async def responder_erro_traduzido(request: Request, erro: HTTPException):
    idioma = escolher_idioma(request.headers.get("x-idioma"), request.headers.get("accept-language"))
    return JSONResponse(
        {"detail": traduzir(erro.detail, idioma)}, status_code=erro.status_code, headers=getattr(erro, "headers", None)
    )


if ler_configuracao("sessoes_com_hash", "nao") != "sim":
    with conectar() as _conexao:
        _conexao.execute("DELETE FROM sessoes")
    salvar_configuracao("sessoes_com_hash", "sim")

with conectar() as _conexao:
    _conexao.execute(
        "DELETE FROM sessoes WHERE ultimo_uso IS NOT NULL AND ultimo_uso < ?", (time.time() - 30 * 24 * 60 * 60,)
    )

estado = {"importando": False}


traducoes: dict[tuple[int, str], tuple[str | None, str | None, str | None]] = ler_traducoes()


def recarregar_traducoes():
    traducoes.clear()
    traducoes.update(ler_traducoes())


def preparar_banco():
    estado["importando"] = True
    try:
        importar_tudo()
        if CRIAR_PERFIS_DE_TESTE:
            criar_perfis_teste()
        salvar_configuracao("versao_do_catalogo", VERSAO_DO_CATALOGO)
        recarregar_traducoes()
        preencher_classificacoes()
    finally:
        estado["importando"] = False


def completar_banco():
    estado["importando"] = True
    try:
        atualizar_catalogo()
        salvar_configuracao("versao_do_catalogo", VERSAO_DO_CATALOGO)
        recarregar_traducoes()
        preencher_classificacoes()
    except Exception as erro:
        print("Não consegui atualizar o catálogo agora:", erro)
    finally:
        estado["importando"] = False


if chave_configurada():
    if contar_titulos() == 0:
        threading.Thread(target=preparar_banco, daemon=True).start()
    elif int(ler_configuracao("versao_do_catalogo", "1")) < VERSAO_DO_CATALOGO:
        threading.Thread(target=completar_banco, daemon=True).start()
    else:
        threading.Thread(target=preencher_classificacoes, daemon=True).start()

iniciar_copias_diarias()

cache: dict[str, Any] = {"filmes": [], "atualizado_em": 0.0}
cache_detalhes: dict[tuple[int, str], Any] = {}


SELECT_TITULOS = """
    SELECT t.*, GROUP_CONCAT(g.nome) AS generos
    FROM titulos t
    LEFT JOIN titulo_generos tg ON tg.titulo_id = t.id
    LEFT JOIN generos g ON g.id = tg.genero_id
"""


def titulo_para_site(linha):
    titulo, sinopse, poster = traducoes.get((linha["id"], idioma_atual.get()), (None, None, None))
    return {
        "id": linha["id"],
        "type": linha["tipo"],
        "title": titulo or linha["titulo"],
        "description": sinopse or linha["sinopse"] or "",
        "posterUrl": poster or linha["poster"],
        "genres": linha["generos"].split(",") if linha["generos"] else [],
        "rating": linha["nota"],
        "year": (linha["lancamento"] or "")[:4],
        "ageRating": linha["classificacao"] or None,
    }


def buscar_titulos_por_id(conexao, ids):
    if not ids:
        return []
    marcadores = ",".join("?" for _ in ids)
    linhas = conexao.execute(
        SELECT_TITULOS + f" WHERE t.id IN ({marcadores}) GROUP BY t.id", list(ids)
    ).fetchall()
    por_id = {linha["id"]: titulo_para_site(linha) for linha in linhas}
    return [por_id[i] for i in ids if i in por_id]


def buscar_em_alta():
    resultados = pedir("/trending/movie/week")["results"]
    ids = []
    with conectar() as conexao:
        for filme in resultados:
            if not filme.get("poster_path"):
                continue
            ids.append(
                salvar_titulo(
                    conexao,
                    tmdb_id=filme["id"],
                    tipo="filme",
                    titulo=filme["title"],
                    sinopse=filme.get("overview") or "",
                    poster=IMAGEM_URL + filme["poster_path"],
                    lancamento=filme.get("release_date"),
                    nota=filme.get("vote_average"),
                    popularidade=filme.get("popularity"),
                    genero_ids=filme.get("genre_ids", []),
                )
            )
        for idioma in IDIOMAS_EXTRAS:
            for filme in pedir("/trending/movie/week", language=LINGUA_DO_TMDB[idioma])["results"]:
                guardar_traducao_do_tmdb(conexao, filme, "filme", idioma)
    recarregar_traducoes()
    return ids


@app.get("/")
def inicio():
    return {"mensagem": "API do Contracena funcionando"}


@app.get("/status")
def status():
    return {"importando": estado["importando"], "titulos": contar_titulos()}


@app.get("/top5")
def top5():
    if not chave_configurada():
        raise HTTPException(status_code=500, detail="Coloque a sua chave do TMDB no arquivo .env")

    passou = time.time() - cache["atualizado_em"]

    if not cache["filmes"] or passou > UM_DIA:
        try:
            cache["filmes"] = buscar_em_alta()
            cache["atualizado_em"] = time.time()
        except httpx.HTTPError:
            if not cache["filmes"]:
                raise HTTPException(status_code=502, detail="Não consegui falar com o TMDB") from None

    with conectar() as conexao:
        return buscar_titulos_por_id(conexao, cache["filmes"][:5])


@app.get("/generos")
def listar_generos():
    marcadores = ",".join("?" for _ in GENEROS_ESCONDIDOS)
    with conectar() as conexao:
        linhas = conexao.execute(
            f"""
            SELECT g.nome, COUNT(tg.titulo_id) AS quantidade
            FROM generos g
            JOIN titulo_generos tg ON tg.genero_id = g.id
            WHERE g.nome NOT IN ({marcadores})
            GROUP BY g.id
            HAVING quantidade >= 5
            ORDER BY quantidade DESC
            """,
            GENEROS_ESCONDIDOS,
        ).fetchall()
    return [linha["nome"] for linha in linhas]


TEMPO_DO_CACHE_DE_BUSCA = 60 * 60
cache_de_busca: dict[str, tuple[float, list[int]]] = {}


def buscar_no_tmdb(termo):
    chave = termo.lower()
    guardado = cache_de_busca.get(chave)
    if guardado and time.time() - guardado[0] < TEMPO_DO_CACHE_DE_BUSCA:
        return guardado[1]
    if not chave_configurada():
        return []

    try:
        resultados = pedir("/search/multi", query=termo, include_adult="false")["results"]
    except Exception:
        return []

    ids = []
    with conectar() as conexao:
        for item in resultados:
            tipo = {"movie": "filme", "tv": "serie"}.get(item.get("media_type"))
            if not tipo:
                continue
            titulo_id = salvar_do_tmdb(conexao, item, tipo, exigir_sinopse=False)
            if titulo_id:
                ids.append(titulo_id)

    cache_de_busca[chave] = (time.time(), ids)
    return ids


TITULOS_TRADUZIDOS = "SELECT titulo_id FROM titulo_traducoes WHERE titulo LIKE ?"


def normalizar_texto(texto):
    sem_acento = unicodedata.normalize("NFKD", texto or "")
    sem_acento = "".join(letra for letra in sem_acento if not unicodedata.combining(letra))
    return " ".join(sem_acento.casefold().split())


def buscar_parecidos(termo):
    termo = normalizar_texto(termo)
    if len(termo) < 4:
        return []
    with conectar() as conexao:
        linhas = conexao.execute(
            "SELECT id, titulo FROM titulos UNION ALL SELECT titulo_id, titulo FROM titulo_traducoes WHERE titulo IS NOT NULL"
        ).fetchall()
    ids_por_nome: dict[str, set[int]] = {}
    for linha in linhas:
        ids_por_nome.setdefault(normalizar_texto(linha["titulo"]), set()).add(linha["id"])
    parecidos = get_close_matches(termo, ids_por_nome.keys(), n=10, cutoff=0.8)
    comecos = [
        nome
        for nome in ids_por_nome
        if len(nome) > len(termo) and SequenceMatcher(None, termo, nome[: len(termo)]).ratio() >= 0.85
    ]
    nomes = list(dict.fromkeys([*parecidos, *comecos]))[:30]
    return [titulo_id for nome in nomes for titulo_id in ids_por_nome[nome]]


def relevancia(termo, filme, popularidade):
    termo = normalizar_texto(termo)
    nome = normalizar_texto(filme["title"])
    if nome == termo:
        nivel = 4
    elif nome.startswith(termo):
        nivel = 3
    elif termo in nome:
        nivel = 2
    elif SequenceMatcher(None, termo, nome).ratio() >= 0.8:
        nivel = 1.5
    else:
        nivel = 1
    return (nivel, popularidade or 0)


@app.get("/filmes")
def listar_filmes(
    genero: str | None = None,
    busca: str | None = None,
    tipo: str | None = None,
    ordem: str = "popularidade",
    limite: int = 20,
    idade: int | None = None,
):
    condicoes = []
    valores: list[str | int] = []

    if genero:
        condicoes.append(
            """t.id IN (
                SELECT tg2.titulo_id FROM titulo_generos tg2
                JOIN generos g2 ON g2.id = tg2.genero_id
                WHERE g2.nome = ?
            )"""
        )
        valores.append(genero)

    busca = (busca or "").strip()
    encontrados_no_tmdb = buscar_no_tmdb(busca) if len(busca) >= 2 else []
    if busca:
        encontrados_no_tmdb = list(dict.fromkeys([*encontrados_no_tmdb, *buscar_parecidos(busca)]))

    if busca:
        if encontrados_no_tmdb:
            marcadores = ",".join("?" for _ in encontrados_no_tmdb)
            condicoes.append(f"(t.titulo LIKE ? OR t.id IN ({TITULOS_TRADUZIDOS}) OR t.id IN ({marcadores}))")
            valores.extend([f"%{busca}%", f"%{busca}%", *encontrados_no_tmdb])
        else:
            condicoes.append(f"(t.titulo LIKE ? OR t.id IN ({TITULOS_TRADUZIDOS}))")
            valores.extend([f"%{busca}%", f"%{busca}%"])

    if tipo in ("filme", "serie"):
        condicoes.append("t.tipo = ?")
        valores.append(tipo)

    if idade is not None:
        permitidas = [c for c in ORDEM_DAS_CLASSIFICACOES if c == "L" or int(c) <= idade]
        condicoes.append(f"t.classificacao IN ({','.join('?' for _ in permitidas)})")
        valores.extend(permitidas)

    sql = SELECT_TITULOS
    if condicoes:
        sql += " WHERE " + " AND ".join(condicoes)

    colunas = {"nota": "t.nota", "recentes": "t.lancamento"}
    coluna = colunas.get(ordem, "t.popularidade")
    limite = max(1, min(limite, 100))
    sql += f" GROUP BY t.id ORDER BY {coluna} DESC LIMIT ?"
    valores.append(300 if busca else limite)

    with conectar() as conexao:
        linhas = conexao.execute(sql, valores).fetchall()

    filmes = [(titulo_para_site(linha), linha["popularidade"]) for linha in linhas]
    if busca:
        filmes.sort(key=lambda par: relevancia(busca, par[0], par[1]), reverse=True)
    return [filme for filme, _ in filmes[:limite]]


@app.get("/filmes/{titulo_id}")
def detalhes_filme(titulo_id: int):
    idioma = idioma_atual.get()
    if (titulo_id, idioma) in cache_detalhes:
        return cache_detalhes[(titulo_id, idioma)]

    with conectar() as conexao:
        linha = conexao.execute(
            SELECT_TITULOS + " WHERE t.id = ? GROUP BY t.id", (titulo_id,)
        ).fetchone()
    if not linha:
        raise HTTPException(status_code=404, detail="Título não encontrado")

    if not chave_configurada():
        raise HTTPException(status_code=500, detail="Coloque a sua chave do TMDB no arquivo .env")

    e_filme = linha["tipo"] == "filme"
    caminho = f"/movie/{linha['tmdb_id']}" if e_filme else f"/tv/{linha['tmdb_id']}"
    try:
        dados = pedir(
            caminho,
            language=lingua_do_tmdb(),
            append_to_response=("credits" if e_filme else "aggregate_credits") + ",watch/providers",
        )
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Não consegui falar com o TMDB") from None

    creditos = dados.get("credits" if e_filme else "aggregate_credits", {})
    elenco = []
    for ator in creditos.get("cast", [])[:6]:
        personagem = ator.get("character")
        if not personagem and ator.get("roles"):
            personagem = ator["roles"][0].get("character")
        elenco.append(
            {
                "name": ator["name"],
                "character": personagem or "",
                "photoUrl": FOTO_URL + ator["profile_path"] if ator.get("profile_path") else None,
            }
        )

    if idioma != "pt" and (dados.get("title") or dados.get("name") or dados.get("overview")):
        novo_titulo = dados.get("title") or dados.get("name")
        nova_sinopse = dados.get("overview")
        novo_poster = IMAGEM_URL + dados["poster_path"] if dados.get("poster_path") else None
        with conectar() as conexao:
            salvar_traducao(conexao, titulo_id, idioma, novo_titulo, nova_sinopse, novo_poster)
        antigo = traducoes.get((titulo_id, idioma), (None, None, None))
        traducoes[(titulo_id, idioma)] = (
            novo_titulo or antigo[0],
            nova_sinopse or antigo[1],
            novo_poster or antigo[2],
        )

    detalhes = titulo_para_site(linha)
    rotulo_direcao, rotulo_criacao = ROTULOS_DA_EQUIPE[idioma]
    detalhes["cast"] = elenco

    if e_filme:
        detalhes["runtime"] = dados.get("runtime")
        detalhes["directorsLabel"] = rotulo_direcao
        detalhes["directors"] = [
            pessoa["name"] for pessoa in creditos.get("crew", []) if pessoa.get("job") == "Director"
        ]
    else:
        detalhes["seasons"] = dados.get("number_of_seasons")
        detalhes["directorsLabel"] = rotulo_criacao
        detalhes["directors"] = [pessoa["name"] for pessoa in dados.get("created_by", [])]

    detalhes["watch"] = onde_assistir(dados)

    cache_detalhes[(titulo_id, idioma)] = detalhes
    return detalhes


LOGO_URL = "https://image.tmdb.org/t/p/w92"


def onde_assistir(dados):
    brasil = dados.get("watch/providers", {}).get("results", {}).get("BR")
    if not brasil:
        return None

    def lista(chave):
        return [
            {"nome": p["provider_name"], "logoUrl": LOGO_URL + p["logo_path"] if p.get("logo_path") else None}
            for p in sorted(brasil.get(chave, []), key=lambda p: p.get("display_priority", 99))
        ]

    resultado = {
        "link": brasil.get("link"),
        "assinatura": lista("flatrate"),
        "aluguel": lista("rent"),
        "compra": lista("buy"),
    }
    if not (resultado["assinatura"] or resultado["aluguel"] or resultado["compra"]):
        return None
    return resultado


class DadosCadastro(BaseModel):
    nome: str
    email: str
    senha: str
    generos: list[str] = []
    aceitouTermos: bool = False
    mostrarSessoes: bool = False
    usuario: str = ""
    nascimento: str = ""


class DadosLogin(BaseModel):
    email: str
    senha: str


def caminho_da_imagem(nome_do_arquivo):
    return f"/imagens/{nome_do_arquivo}" if nome_do_arquivo else None


def ler_destaques(usuario):
    try:
        ids = json.loads(usuario["destaques"] or "[]")
    except (ValueError, TypeError):
        return []
    return [i for i in ids if isinstance(i, int)]


def destaques_ainda_favoritos(conexao, usuario):
    favoritos = {
        linha["titulo_id"]
        for linha in conexao.execute("SELECT titulo_id FROM favoritos WHERE usuario_id = ?", (usuario["id"],))
    }
    return [i for i in ler_destaques(usuario) if i in favoritos]


def perfil_publico(conexao, usuario):
    generos = conexao.execute(
        "SELECT genero FROM usuario_generos WHERE usuario_id = ? ORDER BY genero", (usuario["id"],)
    ).fetchall()
    total_favoritos = conexao.execute(
        "SELECT COUNT(*) AS total FROM favoritos WHERE usuario_id = ?", (usuario["id"],)
    ).fetchone()["total"]
    return {
        "id": usuario["id"],
        "nome": usuario["nome"],
        "usuario": usuario["usuario"],
        "idade": idade_de(usuario["nascimento"]),
        "teste": bool(usuario["teste"]),
        "generos": [linha["genero"] for linha in generos],
        "fotoUrl": caminho_da_imagem(usuario["foto"]),
        "bannerUrl": caminho_da_imagem(usuario["banner"]),
        "bio": usuario["bio"] or "",
        "cidade": usuario["cidade"] or "",
        "pronomes": usuario["pronomes"] or "",
        "destaques": buscar_titulos_por_id(conexao, destaques_ainda_favoritos(conexao, usuario)),
        "totalFavoritos": total_favoritos,
    }


def eh_admin(usuario):
    return bool(usuario["email_confirmado_em"]) and usuario["email"].lower() in ADMINS


def usuario_para_site(conexao, usuario):
    return {
        **perfil_publico(conexao, usuario),
        "email": usuario["email"],
        "admin": eh_admin(usuario),
        "mostrarSessoes": bool(usuario["mostrar_sessoes"]),
        "nascimento": usuario["nascimento"],
        "emailConfirmado": bool(usuario["email_confirmado_em"]),
    }


def abrir_sessao(conexao, usuario):
    token = novo_token()
    conexao.execute(
        "INSERT INTO sessoes (token, usuario_id, ultimo_uso) VALUES (?, ?, ?)",
        (hash_do_token(token), usuario["id"], time.time()),
    )
    return {"token": token, "usuario": usuario_para_site(conexao, usuario)}


VALIDADE_DA_SESSAO = 30 * UM_DIA
ATUALIZAR_USO_A_CADA = 60 * 60


def usuario_pelo_token(token):
    if not token:
        return None
    agora = time.time()
    token = hash_do_token(token)
    with conectar() as conexao:
        linha = conexao.execute(
            """
            SELECT u.*, s.ultimo_uso AS sessao_ultimo_uso FROM sessoes s
            JOIN usuarios u ON u.id = s.usuario_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
        if not linha:
            return None
        ultimo_uso = linha["sessao_ultimo_uso"]
        if ultimo_uso is not None and agora - ultimo_uso > VALIDADE_DA_SESSAO:
            conexao.execute("DELETE FROM sessoes WHERE token = ?", (token,))
            return None
        if ultimo_uso is None or agora - ultimo_uso > ATUALIZAR_USO_A_CADA:
            conexao.execute("UPDATE sessoes SET ultimo_uso = ? WHERE token = ?", (agora, token))
    usuario = dict(linha)
    usuario.pop("sessao_ultimo_uso", None)
    return usuario


def mensagem_de_conta_suspensa():
    return f"Sua conta foi suspensa por desrespeitar os Termos de uso. Se acha que foi engano, escreva para {EMAIL_DO_SUPORTE}."


def usuario_logado(authorization: Annotated[str | None, Header()] = None):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Faça login para continuar")
    usuario = usuario_pelo_token(authorization.removeprefix("Bearer ").strip())
    if not usuario:
        raise HTTPException(status_code=401, detail="Sua sessão expirou. Entre de novo.")
    if usuario["suspenso_em"]:
        raise HTTPException(status_code=403, detail=mensagem_de_conta_suspensa())
    return usuario


JANELA_DE_TENTATIVAS = 15 * 60
TENTATIVAS_PERMITIDAS = 5
tentativas_erradas: dict[str, list[float]] = {}
trava_das_tentativas = threading.Lock()


def tentativas_recentes(email):
    limite = time.time() - JANELA_DE_TENTATIVAS
    lista = [t for t in tentativas_erradas.get(email, []) if t > limite]
    if lista:
        tentativas_erradas[email] = lista
    else:
        tentativas_erradas.pop(email, None)
    return lista


def tentativas_demais(email):
    with trava_das_tentativas:
        return len(tentativas_recentes(email)) >= TENTATIVAS_PERMITIDAS


def anotar_tentativa_errada(email):
    with trava_das_tentativas:
        tentativas_erradas[email] = [*tentativas_recentes(email), time.time()]


def limpar_tentativas(email):
    with trava_das_tentativas:
        tentativas_erradas.pop(email, None)


UsuarioLogado = Annotated[dict, Depends(usuario_logado)]


TEMPO_DO_CACHE_DE_PARECIDOS = 24 * 60 * 60
FAVORITOS_USADOS_NA_RECOMENDACAO = 15
NOTA_MINIMA_RECOMENDADA = 6.0
CLASSIFICACAO_PADRAO_SEM_FAVORITOS = "14"
cache_de_parecidos: dict[int, tuple[float, list[int]]] = {}


def parecidos_no_tmdb(titulo_id, tmdb_id, tipo):
    guardado = cache_de_parecidos.get(titulo_id)
    if guardado and time.time() - guardado[0] < TEMPO_DO_CACHE_DE_PARECIDOS:
        return guardado[1]
    caminho = f"/movie/{tmdb_id}/recommendations" if tipo == "filme" else f"/tv/{tmdb_id}/recommendations"
    try:
        resultados = pedir(caminho)["results"]
    except Exception:
        return guardado[1] if guardado else []
    ids = []
    with conectar() as conexao:
        for item in resultados:
            novo_id = salvar_do_tmdb(conexao, item, tipo)
            if novo_id:
                ids.append(novo_id)
    cache_de_parecidos[titulo_id] = (time.time(), ids)
    return ids


def completar_classificacao(linha):
    try:
        classificacao = classificacao_do_tmdb(linha["tmdb_id"], linha["tipo"])
    except Exception:
        return None
    with conectar() as conexao:
        conexao.execute("UPDATE titulos SET classificacao = ? WHERE id = ?", (classificacao, linha["id"]))
    return classificacao


def nivel_da_classificacao(classificacao):
    return ORDEM_DAS_CLASSIFICACOES.index(classificacao) if classificacao in ORDEM_DAS_CLASSIFICACOES else None


@app.get("/recomendacoes")
def recomendar_titulos(usuario: UsuarioLogado, limite: int = 20):
    limite = max(1, min(limite, 50))
    with conectar() as conexao:
        generos_escolhidos = [
            linha["genero"]
            for linha in conexao.execute("SELECT genero FROM usuario_generos WHERE usuario_id = ?", (usuario["id"],))
        ]
        favoritos = conexao.execute(
            """SELECT t.id, t.tmdb_id, t.tipo, t.classificacao FROM favoritos f
            JOIN titulos t ON t.id = f.titulo_id
            WHERE f.usuario_id = ?
            ORDER BY f.criado_em DESC""",
            (usuario["id"],),
        ).fetchall()
        generos_dos_favoritos = [
            linha["nome"]
            for linha in conexao.execute(
                """SELECT g.nome FROM favoritos f
                JOIN titulo_generos tg ON tg.titulo_id = f.titulo_id
                JOIN generos g ON g.id = tg.genero_id
                WHERE f.usuario_id = ?""",
                (usuario["id"],),
            )
        ]
    perfil = perfil_de_generos(generos_dos_favoritos, generos_escolhidos)
    if not perfil and not favoritos:
        return []

    ids_favoritos = {linha["id"] for linha in favoritos}
    niveis_dos_favoritos = [
        nivel for nivel in (nivel_da_classificacao(f["classificacao"]) for f in favoritos) if nivel is not None
    ]
    teto = (
        max(niveis_dos_favoritos)
        if niveis_dos_favoritos
        else ORDEM_DAS_CLASSIFICACOES.index(CLASSIFICACAO_PADRAO_SEM_FAVORITOS)
    )

    pontos_do_tmdb: dict[int, float] = {}
    usados = favoritos[:FAVORITOS_USADOS_NA_RECOMENDACAO]
    if usados and chave_configurada():
        with ThreadPoolExecutor(max_workers=5) as executor:
            listas = executor.map(lambda f: parecidos_no_tmdb(f["id"], f["tmdb_id"], f["tipo"]), usados)
            for lista in listas:
                for posicao, titulo_id in enumerate(lista):
                    pontos_do_tmdb[titulo_id] = pontos_do_tmdb.get(titulo_id, 0) + 1 / (1 + posicao * 0.1)
    maior_pontuacao = max(pontos_do_tmdb.values(), default=0) or 1

    tamanho_do_perfil = math.sqrt(sum(peso**2 for peso in perfil.values()))
    with conectar() as conexao:
        linhas = conexao.execute(SELECT_TITULOS + " GROUP BY t.id").fetchall()

    pontuados = []
    for linha in linhas:
        if linha["id"] in ids_favoritos:
            continue
        if (linha["nota"] or 0) < NOTA_MINIMA_RECOMENDADA:
            continue
        nivel = nivel_da_classificacao(linha["classificacao"])
        if nivel is not None and nivel > teto:
            continue
        generos = set(linha["generos"].split(",")) if linha["generos"] else set()
        produto = sum(perfil[genero] for genero in set(perfil) & generos)
        semelhanca = (
            produto / (tamanho_do_perfil * math.sqrt(len(generos))) if tamanho_do_perfil and generos else 0
        )
        do_tmdb = pontos_do_tmdb.get(linha["id"], 0) / maior_pontuacao
        if semelhanca <= 0 and do_tmdb <= 0:
            continue
        nota = 0.55 * do_tmdb + 0.3 * semelhanca + 0.15 * (linha["nota"] or 0) / 10
        pontuados.append((nota, linha))

    pontuados.sort(key=lambda item: item[0], reverse=True)

    escolhidos = []
    sem_classificacao = []
    for _, linha in pontuados:
        if len(escolhidos) >= limite:
            break
        if linha["classificacao"] is None:
            sem_classificacao.append(linha)
            if len(sem_classificacao) > 30:
                continue
            classificacao = completar_classificacao(linha)
            nivel = nivel_da_classificacao(classificacao)
            if nivel is not None and nivel > teto:
                continue
        escolhidos.append(linha)
    return [titulo_para_site(linha) for linha in escolhidos]


VALIDADE_DO_CODIGO = 30 * 60
ESPERA_PARA_REENVIAR = 60
TENTATIVAS_DO_CODIGO = 5


def email_de_confirmacao(nome, codigo, idioma="pt"):
    frases = EMAIL_DE_CONFIRMACAO[idioma]
    primeiro_nome = nome.replace(" (teste)", "").split(" ")[0]
    assunto = frases["assunto"].format(codigo=codigo)
    texto = "\n\n".join(
        [frases["oi"].format(nome=primeiro_nome), frases["pedido"], codigo, frases["aviso"], "Contracena"]
    )
    corpo = f"""
    <div style="background:#fdf6f6;padding:32px 16px;font-family:Arial,sans-serif;color:#111111">
      <div style="max-width:480px;margin:0 auto;background:#ffffff;border:1px solid #111111;padding:32px">
        <p style="margin:0 0 24px;font-size:28px;font-weight:bold;letter-spacing:-0.5px">
          CONTRA<span style="color:#e0143c">CENA</span>
        </p>
        <p style="margin:0 0 16px;font-size:16px">{html.escape(frases["oi"].format(nome=primeiro_nome))}</p>
        <p style="margin:0 0 16px;font-size:16px;line-height:1.5">{html.escape(frases["pedido"])}</p>
        <p style="margin:0 0 24px;font-size:36px;font-weight:bold;letter-spacing:8px;color:#e0143c">{codigo}</p>
        <p style="margin:0;font-size:13px;line-height:1.5;color:#555555">{html.escape(frases["aviso"])}</p>
      </div>
    </div>
    """
    return assunto, texto, corpo


def mandar_codigo_de_confirmacao(conexao, usuario, tarefas):
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    agora = time.time()
    conexao.execute(
        """INSERT INTO confirmacoes_de_email (usuario_id, codigo_hash, expira_em, tentativas, enviado_em)
        VALUES (?, ?, ?, 0, ?)
        ON CONFLICT (usuario_id) DO UPDATE SET
            codigo_hash = excluded.codigo_hash,
            expira_em = excluded.expira_em,
            tentativas = 0,
            enviado_em = excluded.enviado_em""",
        (usuario["id"], hash_do_token(codigo), agora + VALIDADE_DO_CODIGO, agora),
    )
    assunto, texto, corpo = email_de_confirmacao(usuario["nome"], codigo, idioma_atual.get())
    tarefas.add_task(enviar_email, usuario["email"], assunto, texto, corpo)


def usuario_confirmado(usuario: UsuarioLogado):
    if not usuario["email_confirmado_em"]:
        raise HTTPException(
            status_code=403,
            detail="Confirme seu e-mail para usar essa parte do Contracena. O código está na sua caixa de entrada.",
        )
    return usuario


UsuarioConfirmado = Annotated[dict, Depends(usuario_confirmado)]


class CodigoDeConfirmacao(BaseModel):
    codigo: str


@app.post("/eu/email/reenviar")
def reenviar_codigo(usuario: UsuarioLogado, tarefas: BackgroundTasks):
    if usuario["email_confirmado_em"]:
        return {"ok": True}
    with conectar() as conexao:
        ultimo = conexao.execute(
            "SELECT enviado_em FROM confirmacoes_de_email WHERE usuario_id = ?", (usuario["id"],)
        ).fetchone()
        if ultimo and time.time() - ultimo["enviado_em"] < ESPERA_PARA_REENVIAR:
            raise HTTPException(status_code=429, detail="Espere um minutinho antes de pedir outro código.")
        mandar_codigo_de_confirmacao(conexao, usuario, tarefas)
    return {"ok": True}


@app.post("/eu/email/confirmar")
def confirmar_email(dados: CodigoDeConfirmacao, usuario: UsuarioLogado):
    with conectar() as conexao:
        if usuario["email_confirmado_em"]:
            return usuario_para_site(conexao, usuario)
        pedido = conexao.execute(
            "SELECT * FROM confirmacoes_de_email WHERE usuario_id = ?", (usuario["id"],)
        ).fetchone()
        if not pedido or pedido["expira_em"] < time.time():
            raise HTTPException(status_code=400, detail="Esse código expirou. Peça um novo.")
        if pedido["tentativas"] >= TENTATIVAS_DO_CODIGO:
            raise HTTPException(status_code=429, detail="Muitas tentativas erradas. Peça um código novo.")
        codigo = re.sub(r"\D", "", dados.codigo)
        if not hmac.compare_digest(hash_do_token(codigo), pedido["codigo_hash"]):
            conexao.execute(
                "UPDATE confirmacoes_de_email SET tentativas = tentativas + 1 WHERE usuario_id = ?", (usuario["id"],)
            )
            raise HTTPException(status_code=400, detail="Código incorreto. Confere e tenta de novo.")
        conexao.execute(
            "UPDATE usuarios SET email_confirmado_em = CURRENT_TIMESTAMP WHERE id = ?", (usuario["id"],)
        )
        conexao.execute("DELETE FROM confirmacoes_de_email WHERE usuario_id = ?", (usuario["id"],))
        atualizado = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (usuario["id"],)).fetchone()
        return usuario_para_site(conexao, atualizado)


@app.post("/cadastro")
def cadastrar(dados: DadosCadastro, tarefas: BackgroundTasks):
    nome = dados.nome.strip()
    email = dados.email.strip().lower()

    if not nome:
        raise HTTPException(status_code=400, detail="Digite o seu nome.")
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Digite um e-mail válido.")
    problema = problema_na_senha(dados.senha, email)
    if problema:
        raise HTTPException(status_code=400, detail=problema)
    if not dados.aceitouTermos:
        raise HTTPException(
            status_code=400,
            detail="Para criar a conta, confirme que tem 18 anos ou mais e que aceita os Termos de uso e a Política de privacidade.",
        )

    nome_de_usuario = normalizar_nome_de_usuario(dados.usuario)
    problema = problema_no_nome_de_usuario(nome_de_usuario) or problema_no_nascimento(dados.nascimento)
    if problema:
        raise HTTPException(status_code=400, detail=problema)

    with conectar() as conexao:
        if conexao.execute("SELECT 1 FROM usuarios WHERE email = ?", (email,)).fetchone():
            raise HTTPException(status_code=409, detail="Já existe uma conta com esse e-mail.")
        if nome_de_usuario_em_uso(conexao, nome_de_usuario):
            raise HTTPException(status_code=409, detail="Esse nome de usuário já está em uso.")

        cursor = conexao.execute(
            """INSERT INTO usuarios (nome, email, senha_hash, termos_aceitos_em, mostrar_sessoes, usuario, nascimento)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP, ?, ?, ?)""",
            (nome, email, gerar_hash(dados.senha), int(dados.mostrarSessoes), nome_de_usuario, dados.nascimento),
        )
        for genero in dados.generos:
            conexao.execute(
                "INSERT OR IGNORE INTO usuario_generos (usuario_id, genero) VALUES (?, ?)",
                (cursor.lastrowid, genero),
            )
        usuario = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (cursor.lastrowid,)).fetchone()
        mandar_codigo_de_confirmacao(conexao, usuario, tarefas)
        return abrir_sessao(conexao, usuario)


ENDERECO_DO_SITE = os.getenv("ENDERECO_DO_SITE", "http://localhost:5173").rstrip("/")
VALIDADE_DO_LINK = 60 * 60
PEDIDOS_POR_HORA = 3


class PedidoDeNovaSenha(BaseModel):
    email: str


class NovaSenha(BaseModel):
    token: str
    senha: str


def hash_do_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def email_de_nova_senha(nome, link, idioma="pt"):
    frases = EMAIL_DE_NOVA_SENHA[idioma]
    primeiro_nome = nome.replace(" (teste)", "").split(" ")[0]
    texto = "\n\n".join(
        [
            frases["oi"].format(nome=primeiro_nome),
            frases["pedido"],
            f"{frases['abrir']}\n{link}",
            frases["aviso"],
            "Contracena",
        ]
    )
    saudacao = html.escape(frases["oi"].format(nome=primeiro_nome))
    link_seguro = html.escape(link, quote=True)
    corpo = f"""
    <div style="background:#fdf6f6;padding:32px 16px;font-family:Arial,sans-serif;color:#111111">
      <div style="max-width:480px;margin:0 auto;background:#ffffff;border:1px solid #111111;padding:32px">
        <p style="margin:0 0 24px;font-size:28px;font-weight:bold;letter-spacing:-0.5px">
          CONTRA<span style="color:#e0143c">CENA</span>
        </p>
        <p style="margin:0 0 16px;font-size:16px">{saudacao}</p>
        <p style="margin:0 0 24px;font-size:16px;line-height:1.5">{html.escape(frases["botao_texto"])}</p>
        <a href="{link_seguro}" style="display:inline-block;background:#e0143c;color:#ffffff;text-decoration:none;
          padding:14px 24px;font-size:16px;font-weight:bold">{html.escape(frases["botao"])}</a>
        <p style="margin:24px 0 0;font-size:13px;line-height:1.5;color:#555555">{html.escape(frases["aviso"])}</p>
      </div>
    </div>
    """
    return frases["assunto"], texto, corpo


@app.post("/senha/esqueci")
def esqueci_a_senha(dados: PedidoDeNovaSenha, tarefas: BackgroundTasks):
    resposta = {"ok": True}
    email = dados.email.strip().lower()
    if "@" not in email:
        return resposta

    agora = time.time()
    with conectar() as conexao:
        usuario = conexao.execute("SELECT * FROM usuarios WHERE email = ? AND teste = 0", (email,)).fetchone()
        if not usuario:
            return resposta

        pedidos_recentes = conexao.execute(
            "SELECT COUNT(*) AS total FROM redefinicoes_de_senha WHERE usuario_id = ? AND criado_em > ?",
            (usuario["id"], agora - 60 * 60),
        ).fetchone()["total"]
        if pedidos_recentes >= PEDIDOS_POR_HORA:
            return resposta

        token = secrets.token_urlsafe(32)
        conexao.execute("UPDATE redefinicoes_de_senha SET usado = 1 WHERE usuario_id = ?", (usuario["id"],))
        conexao.execute(
            "INSERT INTO redefinicoes_de_senha (token_hash, usuario_id, expira_em, criado_em) VALUES (?, ?, ?, ?)",
            (hash_do_token(token), usuario["id"], agora + VALIDADE_DO_LINK, agora),
        )

    link = f"{ENDERECO_DO_SITE}/?redefinir={token}"
    assunto, texto, corpo = email_de_nova_senha(usuario["nome"], link, idioma_atual.get())
    tarefas.add_task(enviar_email, usuario["email"], assunto, texto, corpo)
    return resposta


@app.post("/senha/redefinir")
def redefinir_a_senha(dados: NovaSenha):
    problema = problema_na_senha(dados.senha)
    if problema:
        raise HTTPException(status_code=400, detail=problema)

    with conectar() as conexao:
        pedido = conexao.execute(
            "SELECT * FROM redefinicoes_de_senha WHERE token_hash = ?", (hash_do_token(dados.token),)
        ).fetchone()
        if not pedido or pedido["usado"] or pedido["expira_em"] < time.time():
            raise HTTPException(
                status_code=400,
                detail="Esse link não vale mais. Ele pode ter expirado ou já ter sido usado. Peça um novo.",
            )

        conexao.execute("UPDATE redefinicoes_de_senha SET usado = 1 WHERE usuario_id = ?", (pedido["usuario_id"],))
        conexao.execute(
            "UPDATE usuarios SET senha_hash = ? WHERE id = ?", (gerar_hash(dados.senha), pedido["usuario_id"])
        )
        conexao.execute("DELETE FROM sessoes WHERE usuario_id = ?", (pedido["usuario_id"],))
        usuario = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (pedido["usuario_id"],)).fetchone()
        return abrir_sessao(conexao, usuario)


HASH_DE_MENTIRA = gerar_hash(secrets.token_urlsafe(16))


@app.post("/login")
def entrar(dados: DadosLogin):
    email = dados.email.strip().lower()
    if tentativas_demais(email):
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas erradas. Por segurança, espere 15 minutos ou use \"Esqueci minha senha\".",
        )
    with conectar() as conexao:
        usuario = conexao.execute("SELECT * FROM usuarios WHERE email = ?", (email,)).fetchone()
        senha_certa = conferir_senha(dados.senha, usuario["senha_hash"] if usuario else HASH_DE_MENTIRA)
        if not usuario or not senha_certa:
            anotar_tentativa_errada(email)
            raise HTTPException(status_code=401, detail="E-mail ou senha incorretos.")
        if usuario["suspenso_em"]:
            raise HTTPException(status_code=403, detail=mensagem_de_conta_suspensa())
        limpar_tentativas(email)
        if precisa_refazer_o_hash(usuario["senha_hash"]):
            conexao.execute(
                "UPDATE usuarios SET senha_hash = ? WHERE id = ?", (gerar_hash(dados.senha), usuario["id"])
            )
        return abrir_sessao(conexao, usuario)


@app.get("/eu")
def quem_sou_eu(usuario: UsuarioLogado):
    with conectar() as conexao:
        return usuario_para_site(conexao, usuario)


@app.post("/sair")
def sair(usuario: UsuarioLogado, authorization: Annotated[str | None, Header()] = None):
    token = (authorization or "").removeprefix("Bearer ").strip()
    with conectar() as conexao:
        conexao.execute("DELETE FROM sessoes WHERE token = ?", (hash_do_token(token),))
    return {"ok": True}


class ConfirmacaoDeSenha(BaseModel):
    senha: str


@app.delete("/eu")
async def excluir_conta(dados: ConfirmacaoDeSenha, usuario: UsuarioLogado):
    if not conferir_senha(dados.senha, usuario["senha_hash"]):
        raise HTTPException(status_code=401, detail="Senha incorreta.")
    with conectar() as conexao:
        conexao.execute("DELETE FROM usuarios WHERE id = ?", (usuario["id"],))
    apagar_arquivo_de_imagem(usuario["foto"])
    apagar_arquivo_de_imagem(usuario["banner"])
    for websocket in list(conexoes_abertas.pop(usuario["id"], set())):
        with contextlib.suppress(Exception):
            await websocket.close()
    return {"ok": True}


PASTA_DAS_IMAGENS = PASTA_DOS_DADOS / "imagens"
TAMANHO_MAXIMO_DA_IMAGEM = 2 * 1024 * 1024
NOME_DE_IMAGEM_VALIDO = re.compile(r"^[a-f0-9]{32}\.jpg$")
TIPOS_DE_IMAGEM = {"foto", "banner"}

NOME_DE_USUARIO_VALIDO = re.compile(r"^[a-z0-9_.]{3,20}$")


def normalizar_nome_de_usuario(texto):
    return (texto or "").strip().lstrip("@").lower()


def problema_no_nome_de_usuario(usuario):
    if not NOME_DE_USUARIO_VALIDO.match(usuario):
        return "O nome de usuário precisa ter de 3 a 20 caracteres, usando só letras, números, _ e ponto."
    if usuario.startswith(".") or usuario.endswith(".") or ".." in usuario:
        return "O nome de usuário não pode começar nem terminar com ponto, nem ter dois pontos seguidos."
    if usuario in NOMES_DE_USUARIO_RESERVADOS:
        return "Esse nome de usuário não pode ser usado."
    return None


def nome_de_usuario_em_uso(conexao, usuario, menos_o_id=None):
    return bool(
        conexao.execute(
            "SELECT 1 FROM usuarios WHERE usuario = ? AND id != ?", (usuario, menos_o_id or 0)
        ).fetchone()
    )


def idade_de(nascimento):
    try:
        data = date.fromisoformat(nascimento or "")
    except ValueError:
        return None
    hoje = date.today()
    return hoje.year - data.year - ((hoje.month, hoje.day) < (data.month, data.day))


def problema_no_nascimento(nascimento):
    idade = idade_de(nascimento)
    if idade is None or idade > 120 or idade < 0:
        return "Digite uma data de nascimento válida."
    if idade < 18:
        return "O Contracena é só para maiores de 18 anos."
    return None


@app.get("/usuarios/disponivel")
def nome_de_usuario_disponivel(usuario: str, authorization: Annotated[str | None, Header()] = None):
    nome = normalizar_nome_de_usuario(usuario)
    problema = problema_no_nome_de_usuario(nome)
    if problema:
        return {"disponivel": False, "motivo": problema}
    eu = usuario_pelo_token(authorization.removeprefix("Bearer ").strip()) if authorization else None
    with conectar() as conexao:
        if nome_de_usuario_em_uso(conexao, nome, eu["id"] if eu else None):
            return {"disponivel": False, "motivo": "Esse nome de usuário já está em uso."}
    return {"disponivel": True, "motivo": None}


LIMITES_DO_PERFIL = {"nome": 40, "bio": 300, "cidade": 60, "pronomes": 20}
MAXIMO_DE_DESTAQUES = 4


class DadosDoPerfil(BaseModel):
    nome: str
    bio: str = ""
    cidade: str = ""
    pronomes: str = ""
    destaques: list[int] = []
    usuario: str | None = None
    nascimento: str | None = None


class NovaImagem(BaseModel):
    imagem: str


def apagar_arquivo_de_imagem(nome_do_arquivo):
    if nome_do_arquivo and NOME_DE_IMAGEM_VALIDO.match(nome_do_arquivo):
        (PASTA_DAS_IMAGENS / nome_do_arquivo).unlink(missing_ok=True)


@app.put("/eu/perfil")
def atualizar_perfil(dados: DadosDoPerfil, usuario: UsuarioLogado):
    campos = {
        "nome": dados.nome.strip(),
        "bio": dados.bio.strip(),
        "cidade": dados.cidade.strip(),
        "pronomes": dados.pronomes.strip(),
    }
    if not campos["nome"]:
        raise HTTPException(status_code=400, detail="Seu nome não pode ficar vazio.")
    nomes_bonitos = {"nome": "O nome", "bio": "A descrição", "cidade": "A cidade", "pronomes": "Os pronomes"}
    for campo, limite in LIMITES_DO_PERFIL.items():
        if len(campos[campo]) > limite:
            raise HTTPException(
                status_code=400, detail=f"{nomes_bonitos[campo]} pode ter no máximo {limite} caracteres."
            )

    destaques = list(dict.fromkeys(dados.destaques))
    if len(destaques) > MAXIMO_DE_DESTAQUES:
        raise HTTPException(status_code=400, detail=f"Escolha no máximo {MAXIMO_DE_DESTAQUES} destaques.")

    with conectar() as conexao:
        favoritos = {
            linha["titulo_id"]
            for linha in conexao.execute("SELECT titulo_id FROM favoritos WHERE usuario_id = ?", (usuario["id"],))
        }
        if any(i not in favoritos for i in destaques):
            raise HTTPException(status_code=400, detail="Os destaques precisam estar nos seus favoritos.")

        nome_de_usuario = usuario["usuario"]
        if dados.usuario is not None:
            nome_de_usuario = normalizar_nome_de_usuario(dados.usuario)
            problema = problema_no_nome_de_usuario(nome_de_usuario)
            if problema:
                raise HTTPException(status_code=400, detail=problema)
            if nome_de_usuario_em_uso(conexao, nome_de_usuario, usuario["id"]):
                raise HTTPException(status_code=409, detail="Esse nome de usuário já está em uso.")

        nascimento = usuario["nascimento"]
        if dados.nascimento:
            problema = problema_no_nascimento(dados.nascimento)
            if problema:
                raise HTTPException(status_code=400, detail=problema)
            nascimento = dados.nascimento

        conexao.execute(
            """UPDATE usuarios SET nome = ?, bio = ?, cidade = ?, pronomes = ?, destaques = ?, usuario = ?, nascimento = ?
            WHERE id = ?""",
            (
                campos["nome"],
                campos["bio"],
                campos["cidade"],
                campos["pronomes"],
                json.dumps(destaques),
                nome_de_usuario,
                nascimento,
                usuario["id"],
            ),
        )
        atualizado = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (usuario["id"],)).fetchone()
        return usuario_para_site(conexao, atualizado)


class DadosDePrivacidade(BaseModel):
    mostrarSessoes: bool


@app.put("/eu/privacidade")
def atualizar_privacidade(dados: DadosDePrivacidade, usuario: UsuarioLogado):
    with conectar() as conexao:
        conexao.execute(
            "UPDATE usuarios SET mostrar_sessoes = ? WHERE id = ?", (int(dados.mostrarSessoes), usuario["id"])
        )
        atualizado = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (usuario["id"],)).fetchone()
        return usuario_para_site(conexao, atualizado)


@app.post("/eu/imagem/{tipo}")
def enviar_imagem(tipo: str, dados: NovaImagem, usuario: UsuarioLogado):
    if tipo not in TIPOS_DE_IMAGEM:
        raise HTTPException(status_code=404, detail="Tipo de imagem desconhecido.")

    prefixo = "data:image/jpeg;base64,"
    if not dados.imagem.startswith(prefixo):
        raise HTTPException(status_code=400, detail="Envie a imagem em JPEG.")
    try:
        conteudo = base64.b64decode(dados.imagem[len(prefixo):], validate=True)
    except ValueError:
        raise HTTPException(status_code=400, detail="Imagem inválida.") from None

    if len(conteudo) > TAMANHO_MAXIMO_DA_IMAGEM:
        raise HTTPException(status_code=400, detail="A imagem pode ter no máximo 2 MB.")
    if not conteudo.startswith(b"\xff\xd8\xff"):
        raise HTTPException(status_code=400, detail="Esse arquivo não é uma imagem JPEG.")

    PASTA_DAS_IMAGENS.mkdir(parents=True, exist_ok=True)
    nome_do_arquivo = secrets.token_hex(16) + ".jpg"
    (PASTA_DAS_IMAGENS / nome_do_arquivo).write_bytes(conteudo)

    with conectar() as conexao:
        conexao.execute(f"UPDATE usuarios SET {tipo} = ? WHERE id = ?", (nome_do_arquivo, usuario["id"]))
        atualizado = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (usuario["id"],)).fetchone()
        resposta = usuario_para_site(conexao, atualizado)

    apagar_arquivo_de_imagem(usuario[tipo])
    return resposta


@app.delete("/eu/imagem/{tipo}")
def remover_imagem(tipo: str, usuario: UsuarioLogado):
    if tipo not in TIPOS_DE_IMAGEM:
        raise HTTPException(status_code=404, detail="Tipo de imagem desconhecido.")
    with conectar() as conexao:
        conexao.execute(f"UPDATE usuarios SET {tipo} = NULL WHERE id = ?", (usuario["id"],))
        atualizado = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (usuario["id"],)).fetchone()
        resposta = usuario_para_site(conexao, atualizado)
    apagar_arquivo_de_imagem(usuario[tipo])
    return resposta


@app.get("/imagens/{nome_do_arquivo}")
def mostrar_imagem(nome_do_arquivo: str):
    if not NOME_DE_IMAGEM_VALIDO.match(nome_do_arquivo):
        raise HTTPException(status_code=404, detail="Imagem não encontrada")
    caminho = PASTA_DAS_IMAGENS / nome_do_arquivo
    if not caminho.is_file():
        raise HTTPException(status_code=404, detail="Imagem não encontrada")
    return FileResponse(
        caminho,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"},
    )


@app.get("/eu/dados")
def baixar_meus_dados(usuario: UsuarioLogado):
    uid = usuario["id"]
    with conectar() as conexao:
        def linhas(sql, *valores):
            return [dict(linha) for linha in conexao.execute(sql, valores).fetchall()]

        dados = {
            "geradoEm": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "conta": {
                "id": uid,
                "nome": usuario["nome"],
                "email": usuario["email"],
                "criadaEm": usuario["criado_em"],
                "termosAceitosEm": usuario["termos_aceitos_em"],
            },
            "perfil": {
                "bio": usuario["bio"],
                "cidade": usuario["cidade"],
                "pronomes": usuario["pronomes"],
                "foto": caminho_da_imagem(usuario["foto"]),
                "banner": caminho_da_imagem(usuario["banner"]),
                "destaques": [t["title"] for t in buscar_titulos_por_id(conexao, ler_destaques(usuario))],
            },
            "generosEscolhidos": [linha["genero"] for linha in linhas("SELECT genero FROM usuario_generos WHERE usuario_id = ?", uid)],
            "favoritos": linhas(
                """
                SELECT t.titulo, t.tipo, f.criado_em AS favoritadoEm FROM favoritos f
                JOIN titulos t ON t.id = f.titulo_id WHERE f.usuario_id = ? ORDER BY f.criado_em
                """,
                uid,
            ),
            "matchesQueVoceDeu": linhas(
                """
                SELECT u.nome AS para, c.criado_em AS em FROM curtidas c
                JOIN usuarios u ON u.id = c.para_id WHERE c.de_id = ? ORDER BY c.criado_em
                """,
                uid,
            ),
            "mensagens": linhas(
                """
                SELECT CASE WHEN m.de_id = ? THEN 'você' ELSE de.nome END AS de,
                       CASE WHEN m.para_id = ? THEN 'você' ELSE para.nome END AS para,
                       m.texto, m.criado_em AS em
                FROM mensagens m
                JOIN usuarios de ON de.id = m.de_id
                JOIN usuarios para ON para.id = m.para_id
                WHERE m.de_id = ? OR m.para_id = ? ORDER BY m.id
                """,
                uid, uid, uid, uid,
            ),
            "sessoesQueVoceAbriu": linhas(
                "SELECT titulo, fonte, criado_em AS em FROM salas WHERE dono_id = ? ORDER BY criado_em", uid
            ),
            "mensagensEmSessoes": linhas(
                """
                SELECT s.titulo AS sessao, sm.texto, sm.criado_em AS em FROM sala_mensagens sm
                JOIN salas s ON s.id = sm.sala_id WHERE sm.de_id = ? ORDER BY sm.id
                """,
                uid,
            ),
            "pessoasQueVoceBloqueou": linhas(
                """
                SELECT u.nome, b.criado_em AS em FROM bloqueios b
                JOIN usuarios u ON u.id = b.para_id WHERE b.de_id = ? ORDER BY b.criado_em
                """,
                uid,
            ),
            "denunciasQueVoceFez": linhas(
                "SELECT motivo, detalhes, criado_em AS em FROM denuncias WHERE de_id = ? ORDER BY criado_em", uid
            ),
        }

    return Response(
        content=json.dumps(dados, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="meus-dados-contracena.json"'},
    )


@app.get("/pessoas")
def buscar_pessoas(busca: str, usuario: UsuarioLogado):
    termo = busca.strip()
    so_usuario = termo.startswith("@")
    termo_do_usuario = normalizar_nome_de_usuario(termo)
    if len(termo_do_usuario) < 2 and len(termo) < 2:
        return []
    condicoes = ["u.id != ?", "u.suspenso_em IS NULL", "u.email_confirmado_em IS NOT NULL"]
    valores: list[str | int] = [usuario["id"]]
    if not usuario["teste"]:
        condicoes.append("u.teste = 0")
    if so_usuario:
        condicoes.append("u.usuario LIKE ?")
        valores.append(f"{termo_do_usuario}%")
    else:
        condicoes.append("(u.usuario LIKE ? OR u.nome LIKE ?)")
        valores.extend([f"{termo_do_usuario}%", f"%{termo}%"])
    with conectar() as conexao:
        bloqueados = ids_bloqueados(conexao, usuario["id"])
        linhas = conexao.execute(
            f"""SELECT u.* FROM usuarios u WHERE {" AND ".join(condicoes)}
            ORDER BY u.usuario = ? DESC, u.usuario LIKE ? DESC, u.nome LIMIT 40""",
            (*valores, termo_do_usuario, f"{termo_do_usuario}%"),
        ).fetchall()
        return [
            {**pessoa_resumida(linha), "match": tem_match(conexao, usuario["id"], linha["id"])}
            for linha in linhas
            if linha["id"] not in bloqueados
        ][:20]


@app.get("/perfis/{outro_id}")
def ver_perfil(outro_id: int, usuario: UsuarioLogado):
    with conectar() as conexao:
        outro = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (outro_id,)).fetchone()
        if not outro or outro_id in ids_bloqueados(conexao, usuario["id"]):
            raise HTTPException(status_code=404, detail="Perfil não encontrado")
        perfil = perfil_publico(conexao, outro)
        perfil["match"] = tem_match(conexao, usuario["id"], outro_id)
        return perfil


@app.get("/favoritos")
def listar_favoritos(usuario: UsuarioLogado):
    with conectar() as conexao:
        linhas = conexao.execute(
            SELECT_TITULOS
            + """
            JOIN favoritos f ON f.titulo_id = t.id
            WHERE f.usuario_id = ?
            GROUP BY t.id
            ORDER BY MAX(f.criado_em) DESC
            """,
            (usuario["id"],),
        ).fetchall()
    return [titulo_para_site(linha) for linha in linhas]


@app.post("/favoritos/{titulo_id}")
def favoritar(titulo_id: int, usuario: UsuarioLogado):
    with conectar() as conexao:
        if not conexao.execute("SELECT 1 FROM titulos WHERE id = ?", (titulo_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Título não encontrado")
        conexao.execute(
            "INSERT OR IGNORE INTO favoritos (usuario_id, titulo_id) VALUES (?, ?)",
            (usuario["id"], titulo_id),
        )
    return {"ok": True}


@app.delete("/favoritos/{titulo_id}")
def desfavoritar(titulo_id: int, usuario: UsuarioLogado):
    with conectar() as conexao:
        conexao.execute(
            "DELETE FROM favoritos WHERE usuario_id = ? AND titulo_id = ?",
            (usuario["id"], titulo_id),
        )
    return {"ok": True}


SINTONIA_MINIMA = 30


@app.get("/matches")
def listar_matches(usuario: UsuarioLogado):
    with conectar() as conexao:
        favoritos: dict[int, set[int]] = {}
        for linha in conexao.execute("SELECT usuario_id, titulo_id FROM favoritos"):
            favoritos.setdefault(linha["usuario_id"], set()).add(linha["titulo_id"])

        generos_escolhidos: dict[int, list[str]] = {}
        for linha in conexao.execute("SELECT usuario_id, genero FROM usuario_generos"):
            generos_escolhidos.setdefault(linha["usuario_id"], []).append(linha["genero"])

        generos_dos_titulos: dict[int, list[str]] = {}
        for linha in conexao.execute(
            "SELECT tg.titulo_id, g.nome FROM titulo_generos tg JOIN generos g ON g.id = tg.genero_id"
        ):
            generos_dos_titulos.setdefault(linha["titulo_id"], []).append(linha["nome"])

        popularidade = {
            linha["id"]: linha["popularidade"] or 0
            for linha in conexao.execute("SELECT id, popularidade FROM titulos")
        }

        def perfil(usuario_id):
            favs = favoritos.get(usuario_id, set())
            generos = [g for titulo_id in favs for g in generos_dos_titulos.get(titulo_id, [])]
            return favs, perfil_de_generos(generos, generos_escolhidos.get(usuario_id, []))

        meus_favoritos, meu_perfil = perfil(usuario["id"])

        curtidas = {
            (linha["de_id"], linha["para_id"])
            for linha in conexao.execute("SELECT de_id, para_id FROM curtidas")
        }

        bloqueados = ids_bloqueados(conexao, usuario["id"])

        resultados = []
        consulta = "SELECT * FROM usuarios WHERE id != ? AND suspenso_em IS NULL AND email_confirmado_em IS NOT NULL"
        if not usuario["teste"]:
            consulta += " AND teste = 0"
        for outro in conexao.execute(consulta, (usuario["id"],)).fetchall():
            if outro["id"] in bloqueados:
                continue
            favs, perfil_outro = perfil(outro["id"])
            sintonia = calcular_sintonia(meus_favoritos, meu_perfil, favs, perfil_outro)
            voce_curtiu = (usuario["id"], outro["id"]) in curtidas
            curtiu_voce = (outro["id"], usuario["id"]) in curtidas
            if sintonia < SINTONIA_MINIMA and not (voce_curtiu or curtiu_voce):
                continue
            em_comum = sorted(meus_favoritos & favs, key=lambda i: popularidade.get(i, 0), reverse=True)
            resultados.append(
                {
                    "usuario": {
                        "id": outro["id"],
                        "nome": outro["nome"],
                        "usuario": outro["usuario"],
                        "teste": bool(outro["teste"]),
                        "fotoUrl": caminho_da_imagem(outro["foto"]),
                        "generos": generos_escolhidos.get(outro["id"], []),
                    },
                    "sintonia": sintonia,
                    "voceDeuMatch": voce_curtiu,
                    "match": voce_curtiu and curtiu_voce,
                    "totalEmComum": len(em_comum),
                    "emComum": em_comum[:8],
                }
            )

        resultados.sort(key=lambda r: (r["sintonia"], r["totalEmComum"]), reverse=True)
        resultados = resultados[:20]

        for resultado in resultados:
            resultado["emComum"] = buscar_titulos_por_id(conexao, resultado["emComum"])

        return resultados


@app.post("/matches/{outro_id}")
async def dar_match(outro_id: int, usuario: UsuarioConfirmado):
    if outro_id == usuario["id"]:
        raise HTTPException(status_code=400, detail="Você não pode dar match em você mesma.")

    with conectar() as conexao:
        outro = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (outro_id,)).fetchone()
        if not outro or outro_id in ids_bloqueados(conexao, usuario["id"]):
            raise HTTPException(status_code=404, detail="Pessoa não encontrada")

        nova_curtida = conexao.execute(
            "INSERT OR IGNORE INTO curtidas (de_id, para_id) VALUES (?, ?)", (usuario["id"], outro_id)
        ).rowcount

        if outro["teste"]:
            conexao.execute(
                "INSERT OR IGNORE INTO curtidas (de_id, para_id) VALUES (?, ?)", (outro_id, usuario["id"])
            )

        reciproco = conexao.execute(
            "SELECT 1 FROM curtidas WHERE de_id = ? AND para_id = ?", (outro_id, usuario["id"])
        ).fetchone()

    if reciproco and nova_curtida and not outro["teste"]:
        await enviar_para_usuario(outro_id, {"tipo": "match", "pessoa": pessoa_resumida(usuario)})
    return {"match": bool(reciproco)}


@app.delete("/matches/{outro_id}")
def desfazer_match(outro_id: int, usuario: UsuarioLogado):
    with conectar() as conexao:
        conexao.execute(
            "DELETE FROM curtidas WHERE de_id = ? AND para_id = ?", (usuario["id"], outro_id)
        )
    return {"ok": True}


class NovaMensagem(BaseModel):
    texto: str


LIMITE_DA_MENSAGEM = 1000

conexoes_abertas: dict[int, set[WebSocket]] = {}
respostas_pendentes: set[asyncio.Task] = set()

RESPOSTAS_DE_TESTE = [
    "Oi! Que bom que deu match, nosso gosto é parecido mesmo 😄",
    "Qual foi o último filme que você viu e amou?",
    "Topa fazer uma maratona qualquer dia?",
    "Eu sou do time que assiste os créditos até o fim. E você?",
    "Me indica uma série que eu ainda não vi!",
]


def ids_bloqueados(conexao, usuario_id):
    linhas = conexao.execute(
        """
        SELECT para_id AS outro FROM bloqueios WHERE de_id = ?
        UNION
        SELECT de_id AS outro FROM bloqueios WHERE para_id = ?
        UNION
        SELECT id AS outro FROM usuarios WHERE suspenso_em IS NOT NULL AND id != ?
        """,
        (usuario_id, usuario_id, usuario_id),
    ).fetchall()
    return {linha["outro"] for linha in linhas}


def tem_match(conexao, a, b):
    if b in ids_bloqueados(conexao, a):
        return False
    linhas = conexao.execute(
        """
        SELECT COUNT(*) AS total FROM curtidas
        WHERE (de_id = ? AND para_id = ?) OR (de_id = ? AND para_id = ?)
        """,
        (a, b, b, a),
    ).fetchone()
    return linhas["total"] == 2


def mensagem_para_site(linha, usuario_id):
    return {
        "id": linha["id"],
        "de": linha["de_id"],
        "para": linha["para_id"],
        "texto": linha["texto"],
        "criadoEm": linha["criado_em"],
        "minha": linha["de_id"] == usuario_id,
    }


def salvar_mensagem(de_id, para_id, texto):
    with conectar() as conexao:
        cursor = conexao.execute(
            "INSERT INTO mensagens (de_id, para_id, texto) VALUES (?, ?, ?)", (de_id, para_id, texto)
        )
        return conexao.execute("SELECT * FROM mensagens WHERE id = ?", (cursor.lastrowid,)).fetchone()


async def enviar_para_usuario(usuario_id, aviso):
    for websocket in list(conexoes_abertas.get(usuario_id, set())):
        try:
            await websocket.send_json(aviso)
        except Exception:
            conexoes_abertas.get(usuario_id, set()).discard(websocket)


async def avisar_pelo_websocket(usuario_id, conversa_com, linha, remetente=None):
    aviso = {"tipo": "mensagem", "conversaCom": conversa_com, "mensagem": mensagem_para_site(linha, usuario_id)}
    if remetente:
        aviso["de"] = remetente
    await enviar_para_usuario(usuario_id, aviso)


async def entregar(linha):
    with conectar() as conexao:
        autor = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (linha["de_id"],)).fetchone()
    remetente = pessoa_resumida(autor) if autor else None
    await avisar_pelo_websocket(linha["de_id"], linha["para_id"], linha, remetente)
    await avisar_pelo_websocket(linha["para_id"], linha["de_id"], linha, remetente)


async def responder_como_perfil_de_teste(perfil_id, usuario_id):
    await asyncio.sleep(1.5)
    with conectar() as conexao:
        if not tem_match(conexao, perfil_id, usuario_id):
            return
        em_comum = conexao.execute(
            """
            SELECT t.titulo FROM favoritos a
            JOIN favoritos b ON b.titulo_id = a.titulo_id
            JOIN titulos t ON t.id = a.titulo_id
            WHERE a.usuario_id = ? AND b.usuario_id = ?
            ORDER BY t.popularidade DESC LIMIT 1
            """,
            (perfil_id, usuario_id),
        ).fetchone()

    opcoes = list(RESPOSTAS_DE_TESTE)
    if em_comum:
        opcoes.append(f"Vi que você também gosta de {em_comum['titulo']}! O que achou?")
    linha = salvar_mensagem(perfil_id, usuario_id, secrets.choice(opcoes))
    await entregar(linha)


@app.get("/conversas")
def listar_conversas(usuario: UsuarioLogado):
    with conectar() as conexao:
        pessoas = conexao.execute(
            """
            SELECT u.* FROM usuarios u
            WHERE u.id IN (
                SELECT a.para_id FROM curtidas a
                JOIN curtidas b ON b.de_id = a.para_id AND b.para_id = a.de_id
                WHERE a.de_id = ?
            )
            AND u.id NOT IN (SELECT para_id FROM bloqueios WHERE de_id = ?)
            AND u.id NOT IN (SELECT de_id FROM bloqueios WHERE para_id = ?)
            AND u.suspenso_em IS NULL
            """,
            (usuario["id"], usuario["id"], usuario["id"]),
        ).fetchall()

        conversas = []
        for pessoa in pessoas:
            ultima = conexao.execute(
                """
                SELECT * FROM mensagens
                WHERE (de_id = ? AND para_id = ?) OR (de_id = ? AND para_id = ?)
                ORDER BY id DESC LIMIT 1
                """,
                (usuario["id"], pessoa["id"], pessoa["id"], usuario["id"]),
            ).fetchone()

            em_comum = conexao.execute(
                """
                SELECT t.id FROM favoritos a
                JOIN favoritos b ON b.titulo_id = a.titulo_id
                JOIN titulos t ON t.id = a.titulo_id
                WHERE a.usuario_id = ? AND b.usuario_id = ?
                ORDER BY t.popularidade DESC LIMIT 1
                """,
                (usuario["id"], pessoa["id"]),
            ).fetchone()

            conversas.append(
                {
                    "usuario": {
                        "id": pessoa["id"],
                        "nome": pessoa["nome"],
                        "usuario": pessoa["usuario"],
                        "teste": bool(pessoa["teste"]),
                        "fotoUrl": caminho_da_imagem(pessoa["foto"]),
                    },
                    "ultimaMensagem": mensagem_para_site(ultima, usuario["id"]) if ultima else None,
                    "emComum": buscar_titulos_por_id(conexao, [em_comum["id"]])[0] if em_comum else None,
                }
            )

    conversas.sort(
        key=lambda c: c["ultimaMensagem"]["id"] if c["ultimaMensagem"] else 0,
        reverse=True,
    )
    return conversas


@app.get("/conversas/{outro_id}")
def ler_conversa(outro_id: int, usuario: UsuarioLogado):
    with conectar() as conexao:
        if not tem_match(conexao, usuario["id"], outro_id):
            raise HTTPException(status_code=403, detail="Vocês precisam dar match para conversar.")
        linhas = conexao.execute(
            """
            SELECT * FROM mensagens
            WHERE (de_id = ? AND para_id = ?) OR (de_id = ? AND para_id = ?)
            ORDER BY id
            """,
            (usuario["id"], outro_id, outro_id, usuario["id"]),
        ).fetchall()
    return [mensagem_para_site(linha, usuario["id"]) for linha in linhas]


@app.post("/conversas/{outro_id}")
async def enviar_mensagem(outro_id: int, dados: NovaMensagem, usuario: UsuarioConfirmado):
    texto = dados.texto.strip()
    if not texto:
        raise HTTPException(status_code=400, detail="Escreva alguma coisa antes de enviar.")
    if len(texto) > LIMITE_DA_MENSAGEM:
        raise HTTPException(status_code=400, detail=f"A mensagem pode ter no máximo {LIMITE_DA_MENSAGEM} caracteres.")

    with conectar() as conexao:
        if not tem_match(conexao, usuario["id"], outro_id):
            raise HTTPException(status_code=403, detail="Vocês precisam dar match para conversar.")
        outro = conexao.execute("SELECT teste FROM usuarios WHERE id = ?", (outro_id,)).fetchone()

    linha = salvar_mensagem(usuario["id"], outro_id, texto)
    await entregar(linha)

    if outro and outro["teste"]:
        tarefa = asyncio.create_task(responder_como_perfil_de_teste(outro_id, usuario["id"]))
        respostas_pendentes.add(tarefa)
        tarefa.add_done_callback(respostas_pendentes.discard)

    return mensagem_para_site(linha, usuario["id"])


MOTIVOS_DE_DENUNCIA = {
    "spam": "Spam ou propaganda",
    "ofensa": "Ofensas ou assédio",
    "perfil_falso": "Perfil falso",
    "conteudo_improprio": "Conteúdo impróprio",
    "outro": "Outro motivo",
}
LIMITE_DOS_DETALHES = 500


class NovaDenuncia(BaseModel):
    motivo: str
    detalhes: str = ""


def bloquear_no_banco(conexao, quem, quem_bloqueou):
    conexao.execute(
        "INSERT OR IGNORE INTO bloqueios (de_id, para_id) VALUES (?, ?)", (quem, quem_bloqueou)
    )
    conexao.execute(
        "DELETE FROM curtidas WHERE (de_id = ? AND para_id = ?) OR (de_id = ? AND para_id = ?)",
        (quem, quem_bloqueou, quem_bloqueou, quem),
    )


def pessoa_existe(conexao, outro_id, usuario_id):
    if outro_id == usuario_id:
        raise HTTPException(status_code=400, detail="Você não pode fazer isso com você mesma.")
    if not conexao.execute("SELECT 1 FROM usuarios WHERE id = ?", (outro_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Pessoa não encontrada")


@app.get("/bloqueios")
def listar_bloqueios(usuario: UsuarioLogado):
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT u.id, u.nome, b.criado_em FROM bloqueios b
            JOIN usuarios u ON u.id = b.para_id
            WHERE b.de_id = ?
            ORDER BY b.criado_em DESC
            """,
            (usuario["id"],),
        ).fetchall()
    return [{"id": linha["id"], "nome": linha["nome"], "criadoEm": linha["criado_em"]} for linha in linhas]


@app.post("/bloqueios/{outro_id}")
def bloquear(outro_id: int, usuario: UsuarioLogado):
    with conectar() as conexao:
        pessoa_existe(conexao, outro_id, usuario["id"])
        bloquear_no_banco(conexao, usuario["id"], outro_id)
    return {"ok": True}


@app.delete("/bloqueios/{outro_id}")
def desbloquear(outro_id: int, usuario: UsuarioLogado):
    with conectar() as conexao:
        conexao.execute(
            "DELETE FROM bloqueios WHERE de_id = ? AND para_id = ?", (usuario["id"], outro_id)
        )
    return {"ok": True}


@app.post("/denuncias/{outro_id}")
def denunciar(outro_id: int, dados: NovaDenuncia, usuario: UsuarioLogado):
    if dados.motivo not in MOTIVOS_DE_DENUNCIA:
        raise HTTPException(status_code=400, detail="Escolha um motivo para a denúncia.")
    detalhes = dados.detalhes.strip()
    if len(detalhes) > LIMITE_DOS_DETALHES:
        raise HTTPException(
            status_code=400, detail=f"Os detalhes podem ter no máximo {LIMITE_DOS_DETALHES} caracteres."
        )

    with conectar() as conexao:
        pessoa_existe(conexao, outro_id, usuario["id"])
        conexao.execute(
            "INSERT INTO denuncias (de_id, para_id, motivo, detalhes) VALUES (?, ?, ?, ?)",
            (usuario["id"], outro_id, dados.motivo, detalhes or None),
        )
        bloquear_no_banco(conexao, usuario["id"], outro_id)
    return {"ok": True}


MEIA_VIDA_EM_DIAS = 7


def idade_em_dias(criado_em, agora):
    try:
        data = datetime.strptime(criado_em, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return 0
    return max((agora - data).total_seconds() / UM_DIA, 0)


@app.get("/em-alta-contracena")
def em_alta_no_contracena(limite: int = 20):
    limite = max(1, min(limite, 50))
    agora = datetime.now(timezone.utc)
    pontos: dict[int, float] = {}
    with conectar() as conexao:
        for linha in conexao.execute("SELECT titulo_id, criado_em FROM favoritos"):
            peso = 0.5 ** (idade_em_dias(linha["criado_em"], agora) / MEIA_VIDA_EM_DIAS)
            pontos[linha["titulo_id"]] = pontos.get(linha["titulo_id"], 0) + peso

        popularidade = {
            linha["id"]: linha["popularidade"] or 0
            for linha in conexao.execute("SELECT id, popularidade FROM titulos")
        }
        ranking = sorted(pontos, key=lambda i: (pontos[i], popularidade.get(i, 0)), reverse=True)
        return buscar_titulos_por_id(conexao, ranking[:limite])


ID_DO_YOUTUBE = re.compile(r"^[A-Za-z0-9_-]{11}$")
ID_DO_DRIVE = re.compile(r"^[A-Za-z0-9_-]{20,120}$")
ID_DA_SALA = re.compile(r"^[a-z0-9]{8}$")
LIMITE_DO_TITULO_DA_SALA = 120
LIMITE_DA_MENSAGEM_DA_SALA = 500
DURACAO_DA_SALA = 24 * 60 * 60
POSICAO_MAXIMA = 24 * 60 * 60

presencas: dict[str, dict[WebSocket, dict]] = {}


class NovaSala(BaseModel):
    link: str
    titulo: str = ""
    publica: bool | None = None


class NovaMensagemDaSala(BaseModel):
    texto: str


def ler_link_de_video(link):
    link = link.strip()
    if not link or len(link) > 500:
        return None
    try:
        url = urllib.parse.urlparse(link if "://" in link else "https://" + link)
    except ValueError:
        return None

    host = (url.hostname or "").lower()
    for prefixo in ("www.", "m.", "music."):
        host = host.removeprefix(prefixo)
    partes = [parte for parte in url.path.split("/") if parte]
    consulta = urllib.parse.parse_qs(url.query)

    if host in ("youtube.com", "youtube-nocookie.com", "youtu.be"):
        if host == "youtu.be":
            codigo = partes[0] if partes else None
        elif partes[:1] == ["watch"] or not partes:
            codigo = consulta.get("v", [None])[0]
        elif partes[0] in ("embed", "shorts", "live", "v") and len(partes) > 1:
            codigo = partes[1]
        else:
            codigo = None
        return ("youtube", codigo) if codigo and ID_DO_YOUTUBE.match(codigo) else None

    if host in ("drive.google.com", "docs.google.com"):
        codigo = None
        if "d" in partes and partes.index("d") + 1 < len(partes):
            codigo = partes[partes.index("d") + 1]
        elif "id" in consulta:
            codigo = consulta["id"][0]
        return ("drive", codigo) if codigo and ID_DO_DRIVE.match(codigo) else None

    return None


def titulo_do_youtube(codigo):
    try:
        resposta = httpx.get(
            "https://www.youtube.com/oembed",
            params={"url": f"https://www.youtube.com/watch?v={codigo}", "format": "json"},
            timeout=10,
        )
    except httpx.HTTPError:
        return None
    if resposta.status_code in (401, 403):
        raise HTTPException(
            status_code=400, detail="Esse vídeo só pode ser visto no próprio YouTube. Escolhe outro?"
        )
    if resposta.status_code == 404:
        raise HTTPException(status_code=400, detail="Não achei esse vídeo. Pode ser que ele seja privado.")
    if resposta.status_code != 200:
        return None
    return resposta.json().get("title")


def pode_ver_sala(conexao, sala, usuario_id):
    return sala["dono_id"] == usuario_id or tem_match(conexao, sala["dono_id"], usuario_id)


def sala_aparece_na_lista(conexao, sala, usuario_id):
    if sala["dono_id"] == usuario_id:
        return True
    return bool(sala["publica"]) and tem_match(conexao, sala["dono_id"], usuario_id)


def estado_da_sala(sala):
    return {
        "tocando": bool(sala["tocando"]),
        "posicao": sala["posicao"],
        "atualizadoEm": sala["atualizado_em"] * 1000,
    }


def pessoa_resumida(usuario):
    return {
        "id": usuario["id"],
        "nome": usuario["nome"],
        "usuario": usuario["usuario"],
        "fotoUrl": caminho_da_imagem(usuario["foto"]),
    }


def quem_esta_na_sala(sala_id):
    pessoas = {}
    for usuario in presencas.get(sala_id, {}).values():
        pessoas[usuario["id"]] = pessoa_resumida(usuario)
    return list(pessoas.values())


def sala_para_site(conexao, sala):
    dono = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (sala["dono_id"],)).fetchone()
    return {
        "id": sala["id"],
        "fonte": sala["fonte"],
        "videoId": sala["video_id"],
        "titulo": sala["titulo"],
        "tituloId": sala["titulo_id"],
        "dono": pessoa_resumida(dono),
        "ativa": bool(sala["ativa"]),
        "publica": bool(sala["publica"]),
        "criadoEm": sala["criado_em"],
        "presentes": quem_esta_na_sala(sala["id"]),
    }


def mensagem_da_sala_para_site(conexao, linha):
    autor = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (linha["de_id"],)).fetchone()
    return {
        "id": linha["id"],
        "de": pessoa_resumida(autor) if autor else None,
        "texto": linha["texto"],
        "criadoEm": linha["criado_em"],
    }


async def avisar_na_sala(sala_id, aviso):
    for websocket in list(presencas.get(sala_id, {})):
        try:
            await websocket.send_json(aviso)
        except Exception:
            presencas.get(sala_id, {}).pop(websocket, None)


async def avisar_presenca(sala_id):
    await avisar_na_sala(sala_id, {"tipo": "sala:presenca", "sala": sala_id, "presentes": quem_esta_na_sala(sala_id)})


async def avisar_matches_da_sala_nova(conexao, sala, dono):
    if not sala["publica"]:
        return
    resumo = sala_para_site(conexao, sala)
    matches = conexao.execute(
        """
        SELECT a.para_id AS id FROM curtidas a
        JOIN curtidas b ON b.de_id = a.para_id AND b.para_id = a.de_id
        WHERE a.de_id = ?
        """,
        (dono["id"],),
    ).fetchall()
    for linha in matches:
        if not tem_match(conexao, dono["id"], linha["id"]):
            continue
        for websocket in list(conexoes_abertas.get(linha["id"], set())):
            try:
                await websocket.send_json({"tipo": "sala:nova", "sala": resumo})
            except Exception:
                conexoes_abertas.get(linha["id"], set()).discard(websocket)


async def criar_sala(usuario, fonte, video_id, titulo, titulo_id=None, publica=None):
    sala_id = secrets.token_hex(4)
    if publica is None:
        publica = bool(usuario["mostrar_sessoes"])
    with conectar() as conexao:
        antigas = conexao.execute(
            "SELECT id FROM salas WHERE dono_id = ? AND ativa = 1", (usuario["id"],)
        ).fetchall()
        conexao.execute("UPDATE salas SET ativa = 0 WHERE dono_id = ? AND ativa = 1", (usuario["id"],))
        conexao.execute(
            """
            INSERT INTO salas (id, dono_id, fonte, video_id, titulo, titulo_id, atualizado_em, publica)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sala_id,
                usuario["id"],
                fonte,
                video_id,
                titulo[:LIMITE_DO_TITULO_DA_SALA],
                titulo_id,
                time.time(),
                int(publica),
            ),
        )

    with conectar() as conexao:
        sala = conexao.execute("SELECT * FROM salas WHERE id = ?", (sala_id,)).fetchone()
        dono = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (usuario["id"],)).fetchone()
        resposta = sala_para_site(conexao, sala)
        await avisar_matches_da_sala_nova(conexao, sala, dono)

    for antiga in antigas:
        await encerrar_presencas(antiga["id"])
    return resposta


async def encerrar_presencas(sala_id):
    await avisar_na_sala(sala_id, {"tipo": "sala:encerrada", "sala": sala_id})
    presencas.pop(sala_id, None)


def buscar_sala(conexao, sala_id, usuario):
    if not ID_DA_SALA.match(sala_id):
        raise HTTPException(status_code=404, detail="Sessão não encontrada")
    sala = conexao.execute("SELECT * FROM salas WHERE id = ?", (sala_id,)).fetchone()
    if not sala or not pode_ver_sala(conexao, sala, usuario["id"]):
        raise HTTPException(status_code=404, detail="Sessão não encontrada")
    return sala


@app.post("/salas")
async def nova_sala(dados: NovaSala, usuario: UsuarioConfirmado):
    lido = ler_link_de_video(dados.link)
    if not lido:
        raise HTTPException(
            status_code=400,
            detail="Esse link não parece ser do YouTube nem do Google Drive. Confere e tenta de novo?",
        )
    fonte, video_id = lido
    titulo = dados.titulo.strip()
    if fonte == "youtube":
        titulo = titulo or await asyncio.to_thread(titulo_do_youtube, video_id) or "Vídeo do YouTube"
    else:
        titulo = titulo or "Vídeo do Google Drive"
    return await criar_sala(usuario, fonte, video_id, titulo, publica=dados.publica)


@app.post("/salas/trailer/{titulo_id}")
async def sala_do_trailer(titulo_id: int, usuario: UsuarioConfirmado):
    with conectar() as conexao:
        titulo = conexao.execute("SELECT * FROM titulos WHERE id = ?", (titulo_id,)).fetchone()
    if not titulo:
        raise HTTPException(status_code=404, detail="Título não encontrado")

    caminho = f"/{'movie' if titulo['tipo'] == 'filme' else 'tv'}/{titulo['tmdb_id']}/videos"
    trailer = None
    for idioma in ("pt-BR", "en-US"):
        try:
            videos = (await asyncio.to_thread(pedir, caminho, language=idioma)).get("results", [])
        except Exception:
            videos = []
        candidatos = [v for v in videos if v.get("site") == "YouTube" and ID_DO_YOUTUBE.match(v.get("key", ""))]
        candidatos.sort(key=lambda v: (v.get("type") == "Trailer", bool(v.get("official"))), reverse=True)
        if candidatos:
            trailer = candidatos[0]
            break
    if not trailer:
        raise HTTPException(status_code=404, detail="Esse título ainda não tem trailer no YouTube.")

    return await criar_sala(usuario, "youtube", trailer["key"], f"Trailer: {titulo['titulo']}", titulo_id)


@app.get("/salas")
def listar_salas(usuario: UsuarioLogado):
    limite = datetime.fromtimestamp(time.time() - DURACAO_DA_SALA, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with conectar() as conexao:
        salas = conexao.execute(
            "SELECT * FROM salas WHERE ativa = 1 AND criado_em >= ? ORDER BY criado_em DESC", (limite,)
        ).fetchall()
        visiveis = [sala_para_site(conexao, s) for s in salas if sala_aparece_na_lista(conexao, s, usuario["id"])]
    visiveis.sort(key=lambda s: (s["dono"]["id"] == usuario["id"], len(s["presentes"])), reverse=True)
    return visiveis


@app.get("/salas/{sala_id}")
def abrir_sala(sala_id: str, usuario: UsuarioLogado):
    with conectar() as conexao:
        sala = buscar_sala(conexao, sala_id, usuario)
        mensagens = conexao.execute(
            "SELECT * FROM (SELECT * FROM sala_mensagens WHERE sala_id = ? ORDER BY id DESC LIMIT 100) ORDER BY id",
            (sala_id,),
        ).fetchall()
        return {
            **sala_para_site(conexao, sala),
            "estado": estado_da_sala(sala),
            "agora": time.time() * 1000,
            "mensagens": [mensagem_da_sala_para_site(conexao, m) for m in mensagens],
        }


@app.delete("/salas/{sala_id}")
async def encerrar_sala(sala_id: str, usuario: UsuarioLogado):
    with conectar() as conexao:
        sala = buscar_sala(conexao, sala_id, usuario)
        if sala["dono_id"] != usuario["id"]:
            raise HTTPException(status_code=403, detail="Só quem abriu a sessão pode fechar.")
        conexao.execute("UPDATE salas SET ativa = 0 WHERE id = ?", (sala_id,))
    await encerrar_presencas(sala_id)
    return {"ok": True}


@app.post("/salas/{sala_id}/mensagens")
async def mensagem_na_sala(sala_id: str, dados: NovaMensagemDaSala, usuario: UsuarioConfirmado):
    texto = dados.texto.strip()
    if not texto:
        raise HTTPException(status_code=400, detail="Escreva alguma coisa antes de enviar.")
    if len(texto) > LIMITE_DA_MENSAGEM_DA_SALA:
        raise HTTPException(
            status_code=400, detail=f"A mensagem pode ter no máximo {LIMITE_DA_MENSAGEM_DA_SALA} caracteres."
        )
    with conectar() as conexao:
        sala = buscar_sala(conexao, sala_id, usuario)
        if not sala["ativa"]:
            raise HTTPException(status_code=400, detail="Essa sessão já acabou.")
        cursor = conexao.execute(
            "INSERT INTO sala_mensagens (sala_id, de_id, texto) VALUES (?, ?, ?)", (sala_id, usuario["id"], texto)
        )
        linha = conexao.execute("SELECT * FROM sala_mensagens WHERE id = ?", (cursor.lastrowid,)).fetchone()
        mensagem = mensagem_da_sala_para_site(conexao, linha)
    await avisar_na_sala(sala_id, {"tipo": "sala:mensagem", "sala": sala_id, "mensagem": mensagem})
    return mensagem


async def tratar_aviso_da_sala(websocket, usuario, dados):
    tipo = dados.get("tipo")
    sala_id = dados.get("sala")
    if not isinstance(sala_id, str) or not ID_DA_SALA.match(sala_id):
        return

    if tipo == "sala:entrar":
        with conectar() as conexao:
            sala = conexao.execute("SELECT * FROM salas WHERE id = ?", (sala_id,)).fetchone()
            if not sala or not sala["ativa"] or not pode_ver_sala(conexao, sala, usuario["id"]):
                await websocket.send_json({"tipo": "sala:encerrada", "sala": sala_id})
                return
        presencas.setdefault(sala_id, {})[websocket] = usuario
        await websocket.send_json(
            {"tipo": "sala:estado", "sala": sala_id, "estado": estado_da_sala(sala), "agora": time.time() * 1000}
        )
        await avisar_presenca(sala_id)

    elif tipo == "sala:sair":
        if presencas.get(sala_id, {}).pop(websocket, None):
            await avisar_presenca(sala_id)

    elif tipo == "sala:controle":
        if websocket not in presencas.get(sala_id, {}):
            return
        acao = dados.get("acao")
        posicao = dados.get("posicao")
        if acao not in ("play", "pause", "seek"):
            return
        if not isinstance(posicao, (int, float)) or not math.isfinite(posicao):
            return
        posicao = min(max(float(posicao), 0), POSICAO_MAXIMA)

        with conectar() as conexao:
            sala = conexao.execute("SELECT * FROM salas WHERE id = ?", (sala_id,)).fetchone()
            if not sala or not sala["ativa"]:
                return
            tocando = acao == "play" or (acao == "seek" and bool(sala["tocando"]))
            agora = time.time()
            conexao.execute(
                "UPDATE salas SET tocando = ?, posicao = ?, atualizado_em = ? WHERE id = ?",
                (int(tocando), posicao, agora, sala_id),
            )
            estado = {"tocando": tocando, "posicao": posicao, "atualizadoEm": agora * 1000}

        await avisar_na_sala(
            sala_id,
            {
                "tipo": "sala:estado",
                "sala": sala_id,
                "estado": estado,
                "agora": time.time() * 1000,
                "acao": acao,
                "por": {"id": usuario["id"], "nome": usuario["nome"]},
            },
        )


DECISOES = {"arquivar": "arquivada", "suspender": "suspensa"}
LIMITE_DA_NOTA = 500


class DecisaoDeModeracao(BaseModel):
    acao: str
    nota: str = ""


def admin_logado(usuario: UsuarioLogado):
    if not eh_admin(usuario):
        raise HTTPException(status_code=404, detail="Página não encontrada")
    return usuario


AdminLogado = Annotated[dict, Depends(admin_logado)]


def pessoa_na_moderacao(conexao, usuario_id):
    if usuario_id is None:
        return None
    pessoa = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
    if not pessoa:
        return None
    recebidas = conexao.execute("SELECT COUNT(*) AS total FROM denuncias WHERE para_id = ?", (usuario_id,)).fetchone()
    return {
        "id": pessoa["id"],
        "nome": pessoa["nome"],
        "fotoUrl": caminho_da_imagem(pessoa["foto"]),
        "teste": bool(pessoa["teste"]),
        "suspensoEm": pessoa["suspenso_em"],
        "denunciasRecebidas": recebidas["total"],
        "criadaEm": pessoa["criado_em"],
    }


def denuncia_para_moderacao(conexao, denuncia):
    conversa = []
    if denuncia["de_id"] and denuncia["para_id"]:
        linhas = conexao.execute(
            """
            SELECT * FROM (
                SELECT * FROM mensagens
                WHERE (de_id = ? AND para_id = ?) OR (de_id = ? AND para_id = ?)
                ORDER BY id DESC LIMIT 20
            ) ORDER BY id
            """,
            (denuncia["de_id"], denuncia["para_id"], denuncia["para_id"], denuncia["de_id"]),
        ).fetchall()
        conversa = [
            {
                "id": m["id"],
                "doDenunciado": m["de_id"] == denuncia["para_id"],
                "texto": m["texto"],
                "criadoEm": m["criado_em"],
            }
            for m in linhas
        ]
    return {
        "id": denuncia["id"],
        "motivo": denuncia["motivo"],
        "motivoTexto": MOTIVOS_DE_DENUNCIA.get(denuncia["motivo"], denuncia["motivo"]),
        "detalhes": denuncia["detalhes"],
        "criadaEm": denuncia["criado_em"],
        "status": denuncia["status"],
        "decisao": denuncia["decisao"],
        "nota": denuncia["nota"],
        "resolvidaEm": denuncia["resolvida_em"],
        "denunciante": pessoa_na_moderacao(conexao, denuncia["de_id"]),
        "denunciado": pessoa_na_moderacao(conexao, denuncia["para_id"]),
        "conversa": conversa,
    }


async def tirar_do_ar(usuario_id):
    for websocket in list(conexoes_abertas.pop(usuario_id, set())):
        with contextlib.suppress(Exception):
            await websocket.close()
    for sala_id, quem in list(presencas.items()):
        for websocket, pessoa in list(quem.items()):
            if pessoa["id"] == usuario_id:
                quem.pop(websocket, None)
        await avisar_presenca(sala_id)
    with conectar() as conexao:
        salas = conexao.execute("SELECT id FROM salas WHERE dono_id = ? AND ativa = 1", (usuario_id,)).fetchall()
        conexao.execute("UPDATE salas SET ativa = 0 WHERE dono_id = ?", (usuario_id,))
    for sala in salas:
        await encerrar_presencas(sala["id"])


@app.get("/moderacao/backup")
def baixar_backup(admin: AdminLogado, tarefas: BackgroundTasks):
    arquivo = montar_backup_completo(PASTA_DAS_IMAGENS)
    tarefas.add_task(shutil.rmtree, arquivo.parent, ignore_errors=True)
    return FileResponse(arquivo, media_type="application/zip", filename=arquivo.name)


@app.get("/moderacao/denuncias")
def listar_denuncias(admin: AdminLogado, status: str = "aberta"):
    if status not in ("aberta", "resolvida"):
        status = "aberta"
    ordem = "d.criado_em ASC" if status == "aberta" else "d.resolvida_em DESC"
    with conectar() as conexao:
        denuncias = conexao.execute(
            f"SELECT d.* FROM denuncias d WHERE d.status = ? ORDER BY {ordem} LIMIT 200", (status,)
        ).fetchall()
        abertas = conexao.execute("SELECT COUNT(*) AS total FROM denuncias WHERE status = 'aberta'").fetchone()
        return {
            "abertas": abertas["total"],
            "denuncias": [denuncia_para_moderacao(conexao, d) for d in denuncias],
        }


@app.post("/moderacao/denuncias/{denuncia_id}")
async def decidir_denuncia(denuncia_id: int, dados: DecisaoDeModeracao, admin: AdminLogado):
    if dados.acao not in DECISOES:
        raise HTTPException(status_code=400, detail="Escolha arquivar ou suspender.")
    nota = dados.nota.strip()
    if len(nota) > LIMITE_DA_NOTA:
        raise HTTPException(status_code=400, detail=f"A anotação pode ter no máximo {LIMITE_DA_NOTA} caracteres.")

    with conectar() as conexao:
        denuncia = conexao.execute("SELECT * FROM denuncias WHERE id = ?", (denuncia_id,)).fetchone()
        if not denuncia:
            raise HTTPException(status_code=404, detail="Denúncia não encontrada")
        if denuncia["status"] != "aberta":
            raise HTTPException(status_code=400, detail="Essa denúncia já foi resolvida.")

        suspender = dados.acao == "suspender"
        denunciado = None
        if suspender:
            if denuncia["para_id"] is None:
                raise HTTPException(status_code=400, detail="Essa conta não existe mais.")
            denunciado = conexao.execute("SELECT * FROM usuarios WHERE id = ?", (denuncia["para_id"],)).fetchone()
            if not denunciado:
                raise HTTPException(status_code=400, detail="Essa conta não existe mais.")
            if denunciado["id"] == admin["id"] or eh_admin(denunciado):
                raise HTTPException(status_code=400, detail="Não dá para suspender uma conta de moderação.")
            conexao.execute(
                "UPDATE usuarios SET suspenso_em = CURRENT_TIMESTAMP WHERE id = ? AND suspenso_em IS NULL",
                (denunciado["id"],),
            )
            conexao.execute("DELETE FROM sessoes WHERE usuario_id = ?", (denunciado["id"],))
            conexao.execute(
                """
                UPDATE denuncias SET status = 'resolvida', decisao = 'suspensa', resolvida_em = CURRENT_TIMESTAMP
                WHERE para_id = ? AND status = 'aberta' AND id != ?
                """,
                (denunciado["id"], denuncia_id),
            )

        conexao.execute(
            """
            UPDATE denuncias SET status = 'resolvida', decisao = ?, nota = ?, resolvida_em = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (DECISOES[dados.acao], nota or None, denuncia_id),
        )

    if suspender and denunciado is not None:
        await tirar_do_ar(denunciado["id"])
    return {"ok": True}


@app.get("/moderacao/suspensos")
def listar_suspensos(admin: AdminLogado):
    with conectar() as conexao:
        linhas = conexao.execute(
            "SELECT id FROM usuarios WHERE suspenso_em IS NOT NULL ORDER BY suspenso_em DESC"
        ).fetchall()
        return [pessoa_na_moderacao(conexao, linha["id"]) for linha in linhas]


@app.post("/moderacao/usuarios/{usuario_id}/reativar")
def reativar_conta(usuario_id: int, admin: AdminLogado):
    with conectar() as conexao:
        cursor = conexao.execute(
            "UPDATE usuarios SET suspenso_em = NULL WHERE id = ? AND suspenso_em IS NOT NULL", (usuario_id,)
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Conta suspensa não encontrada")
    return {"ok": True}


async def ler_token_do_websocket(websocket: WebSocket):
    try:
        texto = await asyncio.wait_for(websocket.receive_text(), timeout=10)
        dados = json.loads(texto)
    except (TimeoutError, ValueError, WebSocketDisconnect):
        return ""
    if isinstance(dados, dict) and dados.get("tipo") == "entrar" and isinstance(dados.get("token"), str):
        return dados["token"]
    return ""


@app.websocket("/ws")
async def canal_em_tempo_real(websocket: WebSocket):
    await websocket.accept()
    usuario = usuario_pelo_token(await ler_token_do_websocket(websocket))
    if not usuario or usuario["suspenso_em"]:
        with contextlib.suppress(Exception):
            await websocket.close(code=1008)
        return

    conexoes_abertas.setdefault(usuario["id"], set()).add(websocket)
    try:
        while True:
            texto = await websocket.receive_text()
            if len(texto) > 2000:
                continue
            try:
                dados = json.loads(texto)
            except ValueError:
                continue
            if isinstance(dados, dict):
                await tratar_aviso_da_sala(websocket, usuario, dados)
    except WebSocketDisconnect:
        pass
    finally:
        conexoes_abertas.get(usuario["id"], set()).discard(websocket)
        for sala_id in [s for s, quem in presencas.items() if websocket in quem]:
            presencas[sala_id].pop(websocket, None)
            await avisar_presenca(sala_id)

import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

PASTA_DOS_DADOS = Path(os.getenv("PASTA_DOS_DADOS") or Path(__file__).resolve().parent.parent / "data")
CAMINHO_BANCO = PASTA_DOS_DADOS / "contracena.db"


@contextmanager
def conectar():
    CAMINHO_BANCO.parent.mkdir(parents=True, exist_ok=True)
    conexao = sqlite3.connect(CAMINHO_BANCO, timeout=30)
    conexao.row_factory = sqlite3.Row
    conexao.execute("PRAGMA foreign_keys = ON")
    conexao.execute("PRAGMA busy_timeout = 30000")
    try:
        yield conexao
        conexao.commit()
    except BaseException:
        conexao.rollback()
        raise
    finally:
        conexao.close()


def criar_tabelas():
    with conectar() as conexao:
        conexao.executescript(
            """
            CREATE TABLE IF NOT EXISTS titulos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tmdb_id INTEGER NOT NULL,
                tipo TEXT NOT NULL CHECK (tipo IN ('filme', 'serie')),
                titulo TEXT NOT NULL,
                sinopse TEXT,
                poster TEXT,
                lancamento TEXT,
                nota REAL,
                popularidade REAL,
                UNIQUE (tmdb_id, tipo)
            );

            CREATE TABLE IF NOT EXISTS generos (
                id INTEGER PRIMARY KEY,
                nome TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS titulo_generos (
                titulo_id INTEGER NOT NULL REFERENCES titulos(id) ON DELETE CASCADE,
                genero_id INTEGER NOT NULL REFERENCES generos(id),
                PRIMARY KEY (titulo_id, genero_id)
            );

            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                senha_hash TEXT NOT NULL,
                teste INTEGER NOT NULL DEFAULT 0,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS usuario_generos (
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                genero TEXT NOT NULL,
                PRIMARY KEY (usuario_id, genero)
            );

            CREATE TABLE IF NOT EXISTS sessoes (
                token TEXT PRIMARY KEY,
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS curtidas (
                de_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                para_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (de_id, para_id)
            );

            CREATE TABLE IF NOT EXISTS mensagens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                de_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                para_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                texto TEXT NOT NULL,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS mensagens_conversa ON mensagens (de_id, para_id);

            CREATE TABLE IF NOT EXISTS titulo_traducoes (
                titulo_id INTEGER NOT NULL REFERENCES titulos(id) ON DELETE CASCADE,
                idioma TEXT NOT NULL,
                titulo TEXT,
                sinopse TEXT,
                PRIMARY KEY (titulo_id, idioma)
            );

            CREATE TABLE IF NOT EXISTS favoritos (
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                titulo_id INTEGER NOT NULL REFERENCES titulos(id) ON DELETE CASCADE,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (usuario_id, titulo_id)
            );

            CREATE TABLE IF NOT EXISTS salas (
                id TEXT PRIMARY KEY,
                dono_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                fonte TEXT NOT NULL CHECK (fonte IN ('youtube', 'drive')),
                video_id TEXT NOT NULL,
                titulo TEXT NOT NULL,
                titulo_id INTEGER REFERENCES titulos(id) ON DELETE SET NULL,
                tocando INTEGER NOT NULL DEFAULT 0,
                posicao REAL NOT NULL DEFAULT 0,
                atualizado_em REAL NOT NULL,
                ativa INTEGER NOT NULL DEFAULT 1,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS sala_mensagens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sala_id TEXT NOT NULL REFERENCES salas(id) ON DELETE CASCADE,
                de_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                texto TEXT NOT NULL,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS sala_mensagens_sala ON sala_mensagens (sala_id, id);

            CREATE TABLE IF NOT EXISTS confirmacoes_de_email (
                usuario_id INTEGER PRIMARY KEY REFERENCES usuarios(id) ON DELETE CASCADE,
                codigo_hash TEXT NOT NULL,
                expira_em REAL NOT NULL,
                tentativas INTEGER NOT NULL DEFAULT 0,
                enviado_em REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS redefinicoes_de_senha (
                token_hash TEXT PRIMARY KEY,
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                expira_em REAL NOT NULL,
                usado INTEGER NOT NULL DEFAULT 0,
                criado_em REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS configuracoes (
                chave TEXT PRIMARY KEY,
                valor TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bloqueios (
                de_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                para_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (de_id, para_id)
            );

            CREATE TABLE IF NOT EXISTS denuncias (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                de_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
                para_id INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
                motivo TEXT NOT NULL,
                detalhes TEXT,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        ja_tinha_confirmacao = "email_confirmado_em" in {
            linha["name"] for linha in conexao.execute("PRAGMA table_info(usuarios)")
        }
        adicionar_colunas_que_faltam(conexao)
        if not ja_tinha_confirmacao:
            conexao.execute("UPDATE usuarios SET email_confirmado_em = CURRENT_TIMESTAMP")
        preencher_nomes_de_usuario(conexao)
        criar_indices(conexao)
        conexao.commit()
        conexao.execute("PRAGMA journal_mode = WAL")


INDICES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS usuarios_usuario ON usuarios (usuario)",
    "CREATE INDEX IF NOT EXISTS favoritos_titulo ON favoritos (titulo_id)",
    "CREATE INDEX IF NOT EXISTS curtidas_para ON curtidas (para_id)",
    "CREATE INDEX IF NOT EXISTS mensagens_para ON mensagens (para_id, de_id)",
    "CREATE INDEX IF NOT EXISTS sessoes_usuario ON sessoes (usuario_id)",
    "CREATE INDEX IF NOT EXISTS salas_dono ON salas (dono_id, ativa)",
    "CREATE INDEX IF NOT EXISTS salas_ativas ON salas (ativa, criado_em)",
    "CREATE INDEX IF NOT EXISTS denuncias_para ON denuncias (para_id, status)",
    "CREATE INDEX IF NOT EXISTS titulo_generos_genero ON titulo_generos (genero_id)",
    "CREATE INDEX IF NOT EXISTS titulos_popularidade ON titulos (popularidade)",
    "CREATE INDEX IF NOT EXISTS bloqueios_para ON bloqueios (para_id)",
    "CREATE INDEX IF NOT EXISTS redefinicoes_usuario ON redefinicoes_de_senha (usuario_id, criado_em)",
]


def criar_indices(conexao):
    for comando in INDICES:
        conexao.execute(comando)


COLUNAS_NOVAS_DE_USUARIOS = {
    "foto": "TEXT",
    "banner": "TEXT",
    "bio": "TEXT NOT NULL DEFAULT ''",
    "cidade": "TEXT NOT NULL DEFAULT ''",
    "pronomes": "TEXT NOT NULL DEFAULT ''",
    "destaques": "TEXT NOT NULL DEFAULT '[]'",
    "termos_aceitos_em": "TEXT",
    "suspenso_em": "TEXT",
    "mostrar_sessoes": "INTEGER NOT NULL DEFAULT 0",
    "usuario": "TEXT",
    "nascimento": "TEXT",
    "email_confirmado_em": "TEXT",
}

COLUNAS_NOVAS = {
    "usuarios": COLUNAS_NOVAS_DE_USUARIOS,
    "sessoes": {"ultimo_uso": "REAL"},
    "denuncias": {
        "status": "TEXT NOT NULL DEFAULT 'aberta'",
        "decisao": "TEXT",
        "nota": "TEXT",
        "resolvida_em": "TEXT",
    },
    "titulo_traducoes": {"poster": "TEXT"},
    "titulos": {"classificacao": "TEXT"},
    "salas": {"publica": "INTEGER NOT NULL DEFAULT 0"},
}


NOMES_DE_USUARIO_RESERVADOS = {
    "admin",
    "administrador",
    "api",
    "contracena",
    "moderacao",
    "moderador",
    "root",
    "sistema",
    "suporte",
}


def base_do_nome_de_usuario(nome):
    sem_acento = unicodedata.normalize("NFKD", (nome or "").replace("(teste)", ""))
    texto = "".join(letra for letra in sem_acento if not unicodedata.combining(letra)).lower()
    texto = re.sub(r"[^a-z0-9]+", "_", texto).strip("_")[:16].strip("_")
    return texto if len(texto) >= 3 else f"{texto}_cine".strip("_")


def nome_de_usuario_livre(conexao, nome):
    base = base_do_nome_de_usuario(nome)
    candidato = base
    numero = 1
    while candidato in NOMES_DE_USUARIO_RESERVADOS or conexao.execute(
        "SELECT 1 FROM usuarios WHERE usuario = ?", (candidato,)
    ).fetchone():
        numero += 1
        candidato = f"{base}{numero}"
    return candidato


def preencher_nomes_de_usuario(conexao):
    for linha in conexao.execute("SELECT id, nome FROM usuarios WHERE usuario IS NULL ORDER BY id").fetchall():
        conexao.execute(
            "UPDATE usuarios SET usuario = ? WHERE id = ?", (nome_de_usuario_livre(conexao, linha["nome"]), linha["id"])
        )


def adicionar_colunas_que_faltam(conexao):
    for tabela, colunas in COLUNAS_NOVAS.items():
        existentes = {linha["name"] for linha in conexao.execute(f"PRAGMA table_info({tabela})")}
        for coluna, definicao in colunas.items():
            if coluna not in existentes:
                conexao.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {definicao}")


def salvar_titulo(
    conexao, *, tmdb_id, tipo, titulo, sinopse, poster, lancamento, nota, popularidade, genero_ids
):
    conexao.execute(
        """
        INSERT INTO titulos (tmdb_id, tipo, titulo, sinopse, poster, lancamento, nota, popularidade)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (tmdb_id, tipo) DO UPDATE SET
            titulo = excluded.titulo,
            sinopse = excluded.sinopse,
            poster = excluded.poster,
            lancamento = excluded.lancamento,
            nota = excluded.nota,
            popularidade = excluded.popularidade
        """,
        (tmdb_id, tipo, titulo, sinopse, poster, lancamento, nota, popularidade),
    )
    titulo_id = conexao.execute(
        "SELECT id FROM titulos WHERE tmdb_id = ? AND tipo = ?", (tmdb_id, tipo)
    ).fetchone()["id"]

    conexao.execute("DELETE FROM titulo_generos WHERE titulo_id = ?", (titulo_id,))
    for genero_id in genero_ids:
        conexao.execute(
            "INSERT OR IGNORE INTO titulo_generos (titulo_id, genero_id) SELECT ?, id FROM generos WHERE id = ?",
            (titulo_id, genero_id),
        )
    return titulo_id


def contar_titulos():
    with conectar() as conexao:
        return conexao.execute("SELECT COUNT(*) AS total FROM titulos").fetchone()["total"]


def ler_configuracao(chave, padrao=None):
    with conectar() as conexao:
        linha = conexao.execute("SELECT valor FROM configuracoes WHERE chave = ?", (chave,)).fetchone()
    return linha["valor"] if linha else padrao


def salvar_configuracao(chave, valor):
    with conectar() as conexao:
        conexao.execute(
            "INSERT INTO configuracoes (chave, valor) VALUES (?, ?) "
            "ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor",
            (chave, str(valor)),
        )


def salvar_traducao(conexao, titulo_id, idioma, titulo, sinopse, poster=None):
    conexao.execute(
        """
        INSERT INTO titulo_traducoes (titulo_id, idioma, titulo, sinopse, poster) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(titulo_id, idioma) DO UPDATE SET
            titulo = COALESCE(excluded.titulo, titulo_traducoes.titulo),
            sinopse = COALESCE(excluded.sinopse, titulo_traducoes.sinopse),
            poster = COALESCE(excluded.poster, titulo_traducoes.poster)
        """,
        (titulo_id, idioma, titulo or None, sinopse or None, poster or None),
    )


def ler_traducoes():
    with conectar() as conexao:
        linhas = conexao.execute("SELECT titulo_id, idioma, titulo, sinopse, poster FROM titulo_traducoes").fetchall()
    return {
        (linha["titulo_id"], linha["idioma"]): (linha["titulo"], linha["sinopse"], linha["poster"]) for linha in linhas
    }

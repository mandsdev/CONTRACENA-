import sqlite3
from pathlib import Path

CAMINHO_BANCO = Path(__file__).resolve().parent.parent / "data" / "contracena.db"


def conectar():
    CAMINHO_BANCO.parent.mkdir(exist_ok=True)
    conexao = sqlite3.connect(CAMINHO_BANCO, timeout=30)
    conexao.row_factory = sqlite3.Row
    conexao.execute("PRAGMA foreign_keys = ON")
    return conexao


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
        adicionar_colunas_que_faltam(conexao)


COLUNAS_NOVAS_DE_USUARIOS = {
    "foto": "TEXT",
    "banner": "TEXT",
    "bio": "TEXT NOT NULL DEFAULT ''",
    "cidade": "TEXT NOT NULL DEFAULT ''",
    "pronomes": "TEXT NOT NULL DEFAULT ''",
    "destaques": "TEXT NOT NULL DEFAULT '[]'",
    "termos_aceitos_em": "TEXT",
    "suspenso_em": "TEXT",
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
}


def adicionar_colunas_que_faltam(conexao):
    for tabela, colunas in COLUNAS_NOVAS.items():
        existentes = {linha["name"] for linha in conexao.execute(f"PRAGMA table_info({tabela})")}
        for coluna, definicao in colunas.items():
            if coluna not in existentes:
                conexao.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {definicao}")


def salvar_titulo(conexao, tmdb_id, tipo, titulo, sinopse, poster, lancamento, nota, popularidade, genero_ids):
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

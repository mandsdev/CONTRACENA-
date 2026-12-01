import random
import unicodedata

from app.database import conectar, nome_de_usuario_livre
from app.seguranca import gerar_hash

SENHA_DOS_TESTES = "teste123"

PERFIS = [
    ("Ana", ["Animação", "Fantasia", "Família"]),
    ("Bruno", ["Terror", "Thriller", "Mistério"]),
    ("Carla", ["Romance", "Comédia", "Drama"]),
    ("Diego", ["Ação", "Ficção científica", "Aventura"]),
    ("Elisa", ["Drama", "Crime", "História"]),
    ("Fábio", ["Comédia", "Animação", "Ação"]),
    ("Gabi", ["Ficção científica", "Mistério", "Thriller"]),
    ("Heitor", ["Guerra", "História", "Drama"]),
]


def sem_acento(texto):
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def criar_perfis_teste(avisar=print):
    criados = 0
    with conectar() as conexao:
        for nome, generos in PERFIS:
            email = f"{sem_acento(nome)}@teste.contracena"
            if conexao.execute("SELECT 1 FROM usuarios WHERE email = ?", (email,)).fetchone():
                continue

            cursor = conexao.execute(
                """INSERT INTO usuarios (nome, email, senha_hash, teste, usuario, email_confirmado_em)
                VALUES (?, ?, ?, 1, ?, CURRENT_TIMESTAMP)""",
                (f"{nome} (teste)", email, gerar_hash(SENHA_DOS_TESTES), nome_de_usuario_livre(conexao, nome)),
            )
            usuario_id = cursor.lastrowid

            for genero in generos:
                conexao.execute(
                    "INSERT OR IGNORE INTO usuario_generos (usuario_id, genero) VALUES (?, ?)",
                    (usuario_id, genero),
                )

            candidatos: list[int] = []
            for genero in generos:
                linhas = conexao.execute(
                    """
                    SELECT t.id FROM titulos t
                    JOIN titulo_generos tg ON tg.titulo_id = t.id
                    JOIN generos g ON g.id = tg.genero_id
                    WHERE g.nome = ?
                    ORDER BY t.popularidade DESC
                    LIMIT 25
                    """,
                    (genero,),
                ).fetchall()
                candidatos.extend(linha["id"] for linha in linhas)

            sorteio = random.Random(nome)
            escolhidos = sorteio.sample(sorted(set(candidatos)), min(14, len(set(candidatos))))
            for titulo_id in escolhidos:
                conexao.execute(
                    "INSERT OR IGNORE INTO favoritos (usuario_id, titulo_id) VALUES (?, ?)",
                    (usuario_id, titulo_id),
                )
            criados += 1

    avisar(f"{criados} perfis de teste criados (senha: {SENHA_DOS_TESTES}).")

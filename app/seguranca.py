import hashlib
import hmac
import secrets

ITERACOES = 600_000
TAMANHO_MINIMO_DA_SENHA = 8

SENHAS_COMUNS = frozenset(
    {
        "12345678", "123456789", "1234567890", "12345678910", "87654321", "11111111", "00000000",
        "123123123", "12341234", "11223344", "1q2w3e4r", "1qaz2wsx", "qwertyui", "qwerty123",
        "qwertyuiop", "asdfghjk", "asdfasdf", "zxcvbnm1", "abcd1234", "abc12345", "a1b2c3d4",
        "password", "password1", "password123", "passw0rd", "senha123", "senha1234", "minhasenha",
        "senhasenha", "mudar123", "trocar123", "iloveyou", "teamo123", "amor1234", "princess",
        "sunshine", "football", "baseball", "superman", "batman123", "starwars", "whatever",
        "letmein1", "welcome1", "admin123", "administrador", "flamengo", "corinthians",
        "palmeiras", "vasco123", "botafogo", "fluminense", "saopaulo", "brasil123",
        "gabriel1", "contracena", "contracena123", "netflix1", "cinema123", "filmes123",
    }
)


def gerar_hash(senha):
    sal = secrets.token_hex(16)
    resultado = hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), ITERACOES)
    return f"pbkdf2${ITERACOES}${sal}${resultado.hex()}"


def problema_na_senha(senha, email=""):
    if len(senha) < TAMANHO_MINIMO_DA_SENHA:
        return f"A senha precisa ter pelo menos {TAMANHO_MINIMO_DA_SENHA} caracteres."
    simplificada = senha.strip().lower()
    if simplificada in SENHAS_COMUNS or len(set(simplificada)) <= 2:
        return "Essa senha é muito fácil de adivinhar. Tenta uma mais original."
    if email and simplificada in (email.lower(), email.lower().split("@")[0]):
        return "A senha não pode ser igual ao seu e-mail."
    return None


def precisa_refazer_o_hash(senha_hash):
    try:
        return int(senha_hash.split("$")[1]) < ITERACOES
    except (IndexError, ValueError):
        return True


def conferir_senha(senha, senha_hash):
    try:
        _, iteracoes, sal, esperado = senha_hash.split("$")
    except ValueError:
        return False
    resultado = hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), int(iteracoes))
    return hmac.compare_digest(resultado.hex(), esperado)


def novo_token():
    return secrets.token_urlsafe(32)

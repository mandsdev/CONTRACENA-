import hashlib
import hmac
import secrets

ITERACOES = 200_000


def gerar_hash(senha):
    sal = secrets.token_hex(16)
    resultado = hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), ITERACOES)
    return f"pbkdf2${ITERACOES}${sal}${resultado.hex()}"


def conferir_senha(senha, senha_hash):
    try:
        _, iteracoes, sal, esperado = senha_hash.split("$")
    except ValueError:
        return False
    resultado = hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), int(iteracoes))
    return hmac.compare_digest(resultado.hex(), esperado)


def novo_token():
    return secrets.token_urlsafe(32)

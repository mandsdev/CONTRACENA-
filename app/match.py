import math
from collections import Counter

PESO_GENERO_ESCOLHIDO = 2


def perfil_de_generos(generos_dos_favoritos, generos_escolhidos):
    perfil = Counter(generos_dos_favoritos)
    for genero in generos_escolhidos:
        perfil[genero] += PESO_GENERO_ESCOLHIDO
    return perfil


def semelhanca_de_generos(perfil_a, perfil_b):
    comuns = set(perfil_a) & set(perfil_b)
    produto = sum(perfil_a[g] * perfil_b[g] for g in comuns)
    tamanho_a = math.sqrt(sum(v * v for v in perfil_a.values()))
    tamanho_b = math.sqrt(sum(v * v for v in perfil_b.values()))
    if tamanho_a == 0 or tamanho_b == 0:
        return 0.0
    return produto / (tamanho_a * tamanho_b)


def semelhanca_de_favoritos(favoritos_a, favoritos_b):
    if not favoritos_a or not favoritos_b:
        return 0.0
    em_comum = len(favoritos_a & favoritos_b)
    return em_comum / min(len(favoritos_a), len(favoritos_b))


def calcular_sintonia(favoritos_a, perfil_a, favoritos_b, perfil_b):
    generos = semelhanca_de_generos(perfil_a, perfil_b)
    if favoritos_a and favoritos_b:
        nota = 0.6 * semelhanca_de_favoritos(favoritos_a, favoritos_b) + 0.4 * generos
    else:
        nota = generos
    return round(nota * 100)

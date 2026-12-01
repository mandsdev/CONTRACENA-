import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import date
from pathlib import Path

from app.database import CAMINHO_BANCO, PASTA_DOS_DADOS

PASTA_DOS_BACKUPS = PASTA_DOS_DADOS / "backups"
DIAS_GUARDADOS = 7
INTERVALO_DE_CONFERENCIA = 60 * 60


def copiar_banco(destino):
    origem = sqlite3.connect(CAMINHO_BANCO, timeout=30)
    copia = sqlite3.connect(destino)
    try:
        origem.backup(copia)
    finally:
        copia.close()
        origem.close()


def fazer_copia_do_dia():
    PASTA_DOS_BACKUPS.mkdir(parents=True, exist_ok=True)
    destino = PASTA_DOS_BACKUPS / f"contracena-{date.today().isoformat()}.db"
    if not destino.exists():
        temporario = destino.with_suffix(".tmp")
        copiar_banco(temporario)
        temporario.replace(destino)
    copias = sorted(PASTA_DOS_BACKUPS.glob("contracena-*.db"))
    for antiga in copias[:-DIAS_GUARDADOS]:
        antiga.unlink(missing_ok=True)


def manter_copias_diarias():
    while True:
        try:
            fazer_copia_do_dia()
        except Exception as erro:
            print("Não consegui fazer a cópia diária do banco:", erro)
        time.sleep(INTERVALO_DE_CONFERENCIA)


def iniciar_copias_diarias():
    threading.Thread(target=manter_copias_diarias, daemon=True).start()


def montar_backup_completo(pasta_das_imagens):
    pasta_temporaria = Path(tempfile.mkdtemp())
    copia = pasta_temporaria / "contracena.db"
    copiar_banco(copia)
    arquivo = pasta_temporaria / f"backup-contracena-{date.today().isoformat()}.zip"
    with zipfile.ZipFile(arquivo, "w", zipfile.ZIP_DEFLATED) as zip_final:
        zip_final.write(copia, "contracena.db")
        if pasta_das_imagens.exists():
            for imagem in pasta_das_imagens.iterdir():
                if imagem.is_file():
                    zip_final.write(imagem, f"imagens/{imagem.name}")
    copia.unlink(missing_ok=True)
    return arquivo

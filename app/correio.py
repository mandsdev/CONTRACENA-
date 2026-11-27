import os
import smtplib
from email.message import EmailMessage

from dotenv import load_dotenv

load_dotenv()

SMTP_SERVIDOR = os.getenv("SMTP_SERVIDOR", "smtp.gmail.com")
SMTP_PORTA = int(os.getenv("SMTP_PORTA", "465"))
SMTP_USUARIO = os.getenv("SMTP_USUARIO", "")
SMTP_SENHA = os.getenv("SMTP_SENHA", "").replace(" ", "").strip()
NOME_DO_REMETENTE = os.getenv("SMTP_NOME", "Contracena")


def email_configurado():
    return bool(SMTP_USUARIO and SMTP_SENHA)


def enviar_email(para, assunto, texto, html):
    if not email_configurado():
        print(f"\n[e-mail não configurado] Para: {para}\nAssunto: {assunto}\n{texto}\n", flush=True)
        return

    mensagem = EmailMessage()
    mensagem["From"] = f"{NOME_DO_REMETENTE} <{SMTP_USUARIO}>"
    mensagem["To"] = para
    mensagem["Subject"] = assunto
    mensagem.set_content(texto)
    mensagem.add_alternative(html, subtype="html")

    try:
        with smtplib.SMTP_SSL(SMTP_SERVIDOR, SMTP_PORTA, timeout=20) as servidor:
            servidor.login(SMTP_USUARIO, SMTP_SENHA)
            servidor.send_message(mensagem)
    except Exception as erro:
        print(f"[e-mail] Não consegui enviar para {para}: {erro}", flush=True)

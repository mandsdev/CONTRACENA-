import re
from contextvars import ContextVar

IDIOMAS = ("pt", "en", "es")
IDIOMAS_EXTRAS = ("en", "es")
LINGUA_DO_TMDB = {"pt": "pt-BR", "en": "en-US", "es": "es-MX"}

idioma_atual: ContextVar[str] = ContextVar("idioma_atual", default="pt")


def escolher_idioma(cabecalho_do_site, cabecalho_do_navegador):
    for valor in (cabecalho_do_site, cabecalho_do_navegador):
        for parte in (valor or "").split(","):
            codigo = parte.split(";")[0].strip().lower()[:2]
            if codigo in IDIOMAS:
                return codigo
    return "pt"


def lingua_do_tmdb():
    return LINGUA_DO_TMDB[idioma_atual.get()]


MENSAGENS = {
    "Título não encontrado": ("Title not found", "Título no encontrado"),
    "Vocês precisam dar match para conversar.": (
        "You need to match before chatting.",
        "Necesitan hacer match para conversar.",
    ),
    "Tipo de imagem desconhecido.": ("Unknown image type.", "Tipo de imagen desconocido."),
    "Sessão não encontrada": ("Session not found", "Sesión no encontrada"),
    "Pessoa não encontrada": ("Person not found", "Persona no encontrada"),
    "Não consegui falar com o TMDB": ("Couldn't reach TMDB", "No pude conectar con TMDB"),
    "Imagem não encontrada": ("Image not found", "Imagen no encontrada"),
    "Essa conta não existe mais.": ("This account no longer exists.", "Esta cuenta ya no existe."),
    "Escreva alguma coisa antes de enviar.": ("Write something before sending.", "Escribe algo antes de enviar."),
    "Coloque a sua chave do TMDB no arquivo .env": (
        "Add your TMDB key to the .env file",
        "Pon tu clave de TMDB en el archivo .env",
    ),
    "Você não pode fazer isso com você mesma.": ("You can't do that to yourself.", "No puedes hacer eso contigo misma."),
    "Você não pode dar match em você mesma.": ("You can't match with yourself.", "No puedes hacer match contigo misma."),
    "Só quem abriu a sessão pode fechar.": (
        "Only the person who opened the session can close it.",
        "Solo quien abrió la sesión puede cerrarla.",
    ),
    "Sua sessão expirou. Entre de novo.": ("Your login expired. Please sign in again.", "Tu sesión expiró. Entra de nuevo."),
    "Seu nome não pode ficar vazio.": ("Your name can't be empty.", "Tu nombre no puede quedar vacío."),
    "Senha incorreta.": ("Wrong password.", "Contraseña incorrecta."),
    "Página não encontrada": ("Page not found", "Página no encontrada"),
    "Perfil não encontrado": ("Profile not found", "Perfil no encontrado"),
    "Para criar a conta, confirme que tem 18 anos ou mais e que aceita os Termos de uso e a Política de privacidade.": (
        "To create your account, confirm you are 18 or older and accept the Terms of Use and the Privacy Policy.",
        "Para crear la cuenta, confirma que tienes 18 años o más y que aceptas los Términos de uso y la Política de privacidad.",
    ),
    "Os destaques precisam estar nos seus favoritos.": (
        "Highlights must be in your favorites.",
        "Los destacados tienen que estar en tus favoritos.",
    ),
    "Não dá para suspender uma conta de moderação.": (
        "A moderator account can't be suspended.",
        "No se puede suspender una cuenta de moderación.",
    ),
    "Não achei esse vídeo. Pode ser que ele seja privado.": (
        "I couldn't find that video. It may be private.",
        "No encontré ese video. Puede que sea privado.",
    ),
    'Muitas tentativas erradas. Por segurança, espere 15 minutos ou use "Esqueci minha senha".': (
        'Too many wrong attempts. For your safety, wait 15 minutes or use "Forgot my password".',
        'Demasiados intentos fallidos. Por seguridad, espera 15 minutos o usa "Olvidé mi contraseña".',
    ),
    "Já existe uma conta com esse e-mail.": (
        "There's already an account with this email.",
        "Ya existe una cuenta con ese correo.",
    ),
    "Imagem inválida.": ("Invalid image.", "Imagen no válida."),
    "Faça login para continuar": ("Sign in to continue", "Inicia sesión para continuar"),
    "Esse vídeo só pode ser visto no próprio YouTube. Escolhe outro?": (
        "This video can only be watched on YouTube itself. Pick another one?",
        "Este video solo se puede ver en YouTube. ¿Eliges otro?",
    ),
    "Esse título ainda não tem trailer no YouTube.": (
        "This title doesn't have a trailer on YouTube yet.",
        "Este título todavía no tiene tráiler en YouTube.",
    ),
    "Esse link não vale mais. Ele pode ter expirado ou já ter sido usado. Peça um novo.": (
        "This link is no longer valid. It may have expired or already been used. Ask for a new one.",
        "Este enlace ya no sirve. Puede haber vencido o ya haberse usado. Pide uno nuevo.",
    ),
    "Esse link não parece ser do YouTube nem do Google Drive. Confere e tenta de novo?": (
        "This link doesn't look like YouTube or Google Drive. Check it and try again?",
        "Este enlace no parece ser de YouTube ni de Google Drive. ¿Lo revisas e intentas de nuevo?",
    ),
    "Esse arquivo não é uma imagem JPEG.": ("This file isn't a JPEG image.", "Este archivo no es una imagen JPEG."),
    "Essa sessão já acabou.": ("This session has already ended.", "Esta sesión ya terminó."),
    "Essa denúncia já foi resolvida.": ("This report has already been resolved.", "Esta denuncia ya fue resuelta."),
    "Escolha um motivo para a denúncia.": ("Choose a reason for the report.", "Elige un motivo para la denuncia."),
    "Escolha arquivar ou suspender.": ("Choose archive or suspend.", "Elige archivar o suspender."),
    "Envie a imagem em JPEG.": ("Send the image as a JPEG.", "Envía la imagen en JPEG."),
    "E-mail ou senha incorretos.": ("Wrong email or password.", "Correo o contraseña incorrectos."),
    "Digite um e-mail válido.": ("Enter a valid email.", "Escribe un correo válido."),
    "Digite o seu nome.": ("Enter your name.", "Escribe tu nombre."),
    "Denúncia não encontrada": ("Report not found", "Denuncia no encontrada"),
    "Conta suspensa não encontrada": ("Suspended account not found", "Cuenta suspendida no encontrada"),
    "A imagem pode ter no máximo 2 MB.": ("The image can be at most 2 MB.", "La imagen puede tener como máximo 2 MB."),
    "Essa senha é muito fácil de adivinhar. Tenta uma mais original.": (
        "That password is too easy to guess. Try something more original.",
        "Esa contraseña es muy fácil de adivinar. Prueba una más original.",
    ),
    "A senha não pode ser igual ao seu e-mail.": (
        "Your password can't be the same as your email.",
        "La contraseña no puede ser igual a tu correo.",
    ),
}

CAMPOS = {
    "O nome": ("The name", "El nombre"),
    "A descrição": ("The description", "La descripción"),
    "A cidade": ("The city", "La ciudad"),
    "Os pronomes": ("The pronouns", "Los pronombres"),
    "A mensagem": ("The message", "El mensaje"),
    "A anotação": ("The note", "La nota"),
    "Os detalhes": ("The details", "Los detalles"),
}

PADROES = [
    (
        re.compile(r"^(.+) podem? ter no máximo (\d+) caracteres\.$"),
        lambda m, i: (
            f"{CAMPOS.get(m[1], (m[1], m[1]))[i]} can have at most {m[2]} characters.",
            f"{CAMPOS.get(m[1], (m[1], m[1]))[i]} puede tener como máximo {m[2]} caracteres.",
        )[i],
    ),
    (
        re.compile(r"^Escolha no máximo (\d+) destaques\.$"),
        lambda m, i: (f"Choose at most {m[1]} highlights.", f"Elige como máximo {m[1]} destacados.")[i],
    ),
    (
        re.compile(r"^A senha precisa ter pelo menos (\d+) caracteres\.$"),
        lambda m, i: (
            f"Your password needs at least {m[1]} characters.",
            f"La contraseña necesita al menos {m[1]} caracteres.",
        )[i],
    ),
    (
        re.compile(r"^Sua conta foi suspensa por desrespeitar os Termos de uso\. Se acha que foi engano, escreva para (.+)\.$"),
        lambda m, i: (
            f"Your account was suspended for breaking the Terms of Use. If you think this is a mistake, write to {m[1]}.",
            f"Tu cuenta fue suspendida por no respetar los Términos de uso. Si crees que es un error, escribe a {m[1]}.",
        )[i],
    ),
]


def traduzir(mensagem, idioma=None):
    idioma = idioma or idioma_atual.get()
    if idioma == "pt" or not isinstance(mensagem, str):
        return mensagem
    indice = IDIOMAS_EXTRAS.index(idioma)
    if mensagem in MENSAGENS:
        return MENSAGENS[mensagem][indice]
    for padrao, montar in PADROES:
        encontrado = padrao.match(mensagem)
        if encontrado:
            return montar(encontrado, indice)
    return mensagem


EMAIL_DE_CONFIRMACAO = {
    "pt": {
        "assunto": "Seu código do Contracena: {codigo}",
        "oi": "Oi, {nome}!",
        "pedido": "Use este código para confirmar seu e-mail no Contracena:",
        "aviso": "O código vale por 30 minutos. Se você não criou uma conta no Contracena, pode ignorar este e-mail.",
    },
    "en": {
        "assunto": "Your Contracena code: {codigo}",
        "oi": "Hi, {nome}!",
        "pedido": "Use this code to confirm your email on Contracena:",
        "aviso": "The code works for 30 minutes. If you didn't create a Contracena account, you can ignore this email.",
    },
    "es": {
        "assunto": "Tu código de Contracena: {codigo}",
        "oi": "¡Hola, {nome}!",
        "pedido": "Usa este código para confirmar tu correo en Contracena:",
        "aviso": "El código vale por 30 minutos. Si no creaste una cuenta en Contracena, puedes ignorar este correo.",
    },
}

EMAIL_DE_NOVA_SENHA = {
    "pt": {
        "assunto": "Crie uma senha nova no Contracena",
        "oi": "Oi, {nome}!",
        "pedido": "Alguém (esperamos que você) pediu para trocar a senha da sua conta no Contracena.",
        "abrir": "Para criar uma senha nova, abra este link:",
        "botao_texto": "Alguém (esperamos que você) pediu para trocar a senha da sua conta. É só clicar no botão para criar uma nova.",
        "botao": "Criar senha nova",
        "aviso": "O link vale por 1 hora e só funciona uma vez. Se não foi você, pode ignorar este e-mail: sua senha continua a mesma.",
    },
    "en": {
        "assunto": "Create a new Contracena password",
        "oi": "Hi, {nome}!",
        "pedido": "Someone (hopefully you) asked to change the password of your Contracena account.",
        "abrir": "To create a new password, open this link:",
        "botao_texto": "Someone (hopefully you) asked to change your account password. Just click the button to create a new one.",
        "botao": "Create new password",
        "aviso": "The link works for 1 hour and only once. If it wasn't you, you can ignore this email: your password stays the same.",
    },
    "es": {
        "assunto": "Crea una contraseña nueva en Contracena",
        "oi": "¡Hola, {nome}!",
        "pedido": "Alguien (esperamos que tú) pidió cambiar la contraseña de tu cuenta de Contracena.",
        "abrir": "Para crear una contraseña nueva, abre este enlace:",
        "botao_texto": "Alguien (esperamos que tú) pidió cambiar la contraseña de tu cuenta. Solo haz clic en el botón para crear una nueva.",
        "botao": "Crear contraseña nueva",
        "aviso": "El enlace vale por 1 hora y funciona una sola vez. Si no fuiste tú, puedes ignorar este correo: tu contraseña sigue igual.",
    },
}

ROTULOS_DA_EQUIPE = {
    "pt": ("Direção", "Criação"),
    "en": ("Directed by", "Created by"),
    "es": ("Dirección", "Creación"),
}

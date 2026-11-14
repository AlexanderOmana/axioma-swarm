"""Skills de lectura web para NEXUS.

`web_reader_tool` es síncrona a propósito: el motor ReAct la ejecuta en un
hilo aparte (`asyncio.to_thread`) para no bloquear el event loop de Telegram.
"""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

MAX_TEXTO = 2500
MAX_ENLACES = 15
MAX_TRADUCCION = 3000
MAX_SEGUNDOS_TRADUCCION = 10.0
TIMEOUT_TRADUCCION = 6.0

# Palabras muy frecuentes en español: sirven para no traducir lo que ya está
# en español y ahorrar una llamada externa.
PALABRAS_ES = {
    "el", "la", "de", "que", "y", "en", "los", "se", "del", "las", "por",
    "un", "para", "con", "una", "su", "al", "lo", "como", "más", "pero",
    "sus", "le", "ya", "o", "este", "sí", "porque", "esta", "entre",
    "cuando", "muy", "sin", "sobre", "también", "me", "hasta", "hay",
    "donde", "quien", "desde", "todo", "nos", "durante", "todos", "uno",
    "les", "ni", "contra", "otros", "ese", "eso", "ante", "ellos", "esto",
    "antes", "algunos", "qué", "unos", "yo", "otro", "otras", "otra", "él",
    "tanto", "esa", "estos", "mucho", "quienes", "nada", "muchos", "cual",
    "poco", "ella", "estar", "estas", "algunas", "algo", "nosotros",
}

# Cabeceras de un navegador real: muchos sitios rechazan user-agents de bots.
NAVEGADOR = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


def _normalizar_url(url: str) -> str:
    limpia = (url or "").strip()
    if not limpia:
        raise ValueError("URL vacía")
    if not limpia.startswith(("http://", "https://")):
        limpia = "https://" + limpia
    parsed = urlparse(limpia)
    if not parsed.netloc:
        raise ValueError(f"URL inválida: {url}")
    return limpia


def web_reader_tool(url: str, idioma: str = "es") -> str:
    """Lee una página y devuelve título, paleta, enlaces y texto.

    Devuelve siempre texto plano legible: el motor ReAct lo envuelve en su
    propia observación JSON, así que no hay que serializar nada aquí.

    `idioma` es el idioma de salida del contenido (por defecto "es"). Usa
    "original" para no traducir nada.
    """
    try:
        destino = _normalizar_url(url)
    except ValueError as exc:
        return f"Error: {exc!s}"

    try:
        with httpx.Client(
            timeout=20.0,
            follow_redirects=True,
            headers={"User-Agent": NAVEGADOR, "Accept-Language": "es,en;q=0.8"},
        ) as client:
            respuesta = client.get(destino)
            if respuesta.status_code >= 400:
                return f"Error HTTP {respuesta.status_code} al abrir {destino}"

            soup = BeautifulSoup(respuesta.text, "html.parser")
            base = str(getattr(respuesta, "url", destino) or destino)

            # Paleta: estilos inline + hasta 3 hojas CSS externas.
            estilos = " ".join(
                etiqueta.get_text(" ") for etiqueta in soup.find_all("style")
            )
            estilos += " ".join(
                etiqueta.get("style", "") for etiqueta in soup.find_all(style=True)
            )
            estilos += _colores_de_css_externo(soup, base, client)

            colores = _extraer_colores(estilos)
            titulo = (
                soup.title.string.strip()
                if soup.title and soup.title.string
                else "N/A"
            )

            # Enlaces absolutos y sin duplicados.
            enlaces: list[tuple[str, str]] = []
            vistos: set[str] = set()
            for ancla in soup.find_all("a", href=True):
                href = str(ancla["href"]).strip()
                if not href or href.startswith(
                    ("javascript:", "mailto:", "#", "tel:")
                ):
                    continue
                absoluto = urljoin(base, href)
                if absoluto in vistos:
                    continue
                vistos.add(absoluto)
                texto_ancla = ancla.get_text(" ", strip=True) or "(sin texto)"
                enlaces.append((texto_ancla[:80], absoluto))
                if len(enlaces) >= MAX_ENLACES:
                    break

            for etiqueta in soup(
                ["script", "style", "nav", "footer", "iframe", "noscript"]
            ):
                etiqueta.extract()
            texto = re.sub(
                r"\s+", " ", soup.get_text(separator=" ", strip=True)
            ).strip()
    except httpx.HTTPError as exc:
        return f"Error de red al abrir {destino}: {exc!s}"

    texto = texto[:MAX_TEXTO]
    idioma_destino = _normalizar_idioma(idioma)
    if idioma_destino:
        titulo = _traducir_texto(titulo, idioma_destino)
        enlaces = _traducir_enlaces(enlaces, idioma_destino)
        texto = _traducir_texto(texto, idioma_destino)

    resumen_enlaces = "\n".join(f"- {t} ({h})" for t, h in enlaces)
    return (
        "DATOS DE LA WEB\n"
        f"URL final: {base}\n"
        f"Título: {titulo}\n"
        f"Paleta detectada: {', '.join(colores[:10]) or 'no detectada'}\n"
        f"Enlaces: {len(enlaces)} encontrados\n{resumen_enlaces or '- (ninguno)'}\n"
        f"Texto: {texto or '(sin texto visible)'}"
    )


def _normalizar_idioma(idioma: str) -> str | None:
    """Devuelve un código de idioma válido; None significa "no traducir"."""
    limpio = (idioma or "").strip().lower()
    if limpio in ("", "original", "ninguno", "none"):
        return None
    if re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", limpio):
        return limpio
    # Un valor inesperado (por ejemplo "/web" pegado de otro comando) no debe
    # romper la traducción: se usa español.
    logger.debug("Idioma no válido %r; se usa español", idioma)
    return "es"


def _parece_espanol(texto: str) -> bool:
    palabras = re.findall(r"[a-záéíóúüñ]+", texto.lower())
    if len(palabras) < 12:
        return False
    coincidencias = sum(1 for palabra in palabras if palabra in PALABRAS_ES)
    return (coincidencias / len(palabras)) >= 0.15


def _dividir_texto(texto: str, maximo: int = 1800) -> list[str]:
    partes: list[str] = []
    restante = texto.strip()
    while restante:
        if len(restante) <= maximo:
            partes.append(restante)
            break
        corte = restante.rfind(" ", 0, maximo)
        if corte <= 0:
            corte = maximo
        partes.append(restante[:corte])
        restante = restante[corte:].lstrip()
    return partes


MOTOR_TRADUCCION = "https://clients5.google.com/translate_a/t"
MOTOR_TRADUCCION_RESPALDO = "https://translate.googleapis.com/translate_a/single"
MOTOR_TRADUCCION_TERCERO = "https://api.mymemory.translated.net/get"

# Nombres propios que no deben "traducirse" (Google convertiría Python en
# "pitón" y Mastodon en "mastodonte").
MARCAS = {
    "python": "Python",
    "github": "GitHub",
    "copilot": "Copilot",
    "codespaces": "Codespaces",
    "linkedin": "LinkedIn",
    "mastodon": "Mastodon",
    "twitter": "Twitter",
    "pypi": "PyPI",
    "psf": "PSF",
    "javascript": "JavaScript",
    "typescript": "TypeScript",
    "devops": "DevOps",
    "irc": "IRC",
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "openai": "OpenAI",
    "chatgpt": "ChatGPT",
    "google": "Google",
    "microsoft": "Microsoft",
    "amazon": "Amazon",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "linux": "Linux",
    "windows": "Windows",
    "android": "Android",
    "ios": "iOS",
}


def _enmascarar_marcas(texto: str) -> tuple[str, dict[str, str]]:
    """Sustituye nombres propios por marcadores antes de traducir."""
    mapa: dict[str, str] = {}
    resultado = texto
    for indice, (clave, valor) in enumerate(MARCAS.items()):
        patron = re.compile(rf"\b{re.escape(clave)}\b", re.IGNORECASE)
        if not patron.search(resultado):
            continue
        token = f"[[[M{indice}]]]"
        resultado = patron.sub(token, resultado)
        mapa[token] = valor
    return resultado, mapa


def _desenmascarar_marcas(texto: str, mapa: dict[str, str]) -> str:
    for token, valor in mapa.items():
        texto = texto.replace(token, valor)
    return texto


def _trozo_clients5(client: httpx.Client, trozo: str, idioma: str) -> str:
    respuesta = client.post(
        MOTOR_TRADUCCION,
        params={"client": "dict-chrome-ex", "sl": "auto", "tl": idioma},
        data={"q": trozo},
    )
    if respuesta.status_code != 200:
        return ""
    datos = respuesta.json()
    if not isinstance(datos, list) or not datos:
        return ""
    if isinstance(datos[0], str):
        return datos[0]
    partes = [
        segmento[0]
        for segmento in datos
        if isinstance(segmento, list)
        and segmento
        and isinstance(segmento[0], str)
    ]
    return "".join(partes)


def _trozo_googleapis(client: httpx.Client, trozo: str, idioma: str) -> str:
    respuesta = client.post(
        MOTOR_TRADUCCION_RESPALDO,
        params={"client": "gtx", "sl": "auto", "tl": idioma, "dt": "t"},
        data={"q": trozo},
    )
    if respuesta.status_code != 200:
        return ""
    datos = respuesta.json()
    segmentos = datos[0] if datos and isinstance(datos[0], list) else []
    return "".join(
        segmento[0]
        for segmento in segmentos
        if segmento and isinstance(segmento[0], str)
    )


def _trozo_mymemory(client: httpx.Client, trozo: str, idioma: str) -> str:
    # MyMemory exige un par de idiomas explícito y limita el tamaño.
    if idioma != "es" or len(trozo) > 480:
        return ""
    respuesta = client.get(
        MOTOR_TRADUCCION_TERCERO, params={"q": trozo, "langpair": "en|es"}
    )
    if respuesta.status_code != 200:
        return ""
    datos = respuesta.json()
    traducido = (datos.get("responseData") or {}).get("translatedText") or ""
    return traducido if isinstance(traducido, str) else ""


def _traducir_trozo(
    client: httpx.Client, trozo: str, idioma: str, limite: float
) -> str:
    """Prueba varios motores gratuitos hasta que uno responda."""
    for motor in (_trozo_clients5, _trozo_googleapis, _trozo_mymemory):
        if time.monotonic() > limite:
            break
        try:
            resultado = motor(client, trozo, idioma)
        except Exception as exc:  # noqa: BLE001 - se prueba el siguiente motor
            logger.debug("Motor de traducción descartado: %s", exc)
            continue
        if resultado.strip():
            return resultado
    return ""


def _traducir_texto(texto: str, idioma: str = "es") -> str:
    """Traduce con motores públicos gratuitos; si fallan, deja el original."""
    limpio = texto.strip()
    if not limpio or len(limpio) > MAX_TRADUCCION or _parece_espanol(limpio):
        return texto

    enmascarado, marcas = _enmascarar_marcas(limpio)
    limite = time.monotonic() + MAX_SEGUNDOS_TRADUCCION
    partes: list[str] = []
    try:
        with httpx.Client(
            timeout=TIMEOUT_TRADUCCION,
            follow_redirects=True,
            headers={"User-Agent": NAVEGADOR},
        ) as client:
            for trozo in _dividir_texto(enmascarado):
                traducido = _traducir_trozo(client, trozo, idioma, limite)
                if not traducido.strip():
                    return texto
                partes.append(traducido.strip())
    except Exception:  # noqa: BLE001 - la traducción es opcional
        return texto

    unido = " ".join(parte for parte in partes if parte)
    return _desenmascarar_marcas(unido, marcas) or texto


def _traducir_enlaces(enlaces: list[tuple[str, str]], idioma: str) -> list[tuple[str, str]]:
    """Traduce los textos de los enlaces en una sola petición."""
    if not enlaces:
        return enlaces
    unidos = "\n".join(texto for texto, _ in enlaces)
    traducidos = _traducir_texto(unidos, idioma)
    lineas = [linea.strip() for linea in traducidos.splitlines() if linea.strip()]
    if len(lineas) != len(enlaces):
        return enlaces
    return [(linea, url) for linea, (_, url) in zip(lineas, enlaces, strict=False)]


def _extraer_colores(css: str) -> list[str]:
    """Extrae hexadecimales y rgb()/rgba() únicos, en orden de aparición."""
    patrones = (
        r"#[0-9a-fA-F]{3,8}\b",
        r"rgba?\([^)]{3,40}\)",
    )
    encontrados: list[str] = []
    for patron in patrones:
        encontrados.extend(re.findall(patron, css))
    limpios = [color.strip() for color in encontrados]
    return list(dict.fromkeys(limpios))


def _colores_de_css_externo(
    soup: BeautifulSoup, base: str, client: httpx.Client
) -> str:
    """Descarga hasta 3 hojas de estilo enlazadas y devuelve su contenido."""
    css_total: list[str] = []
    vistos: set[str] = set()
    for enlace in soup.find_all("link", href=True):
        rel = " ".join(enlace.get("rel", [])).lower()
        if "stylesheet" not in rel:
            continue
        css_url = urljoin(base, str(enlace["href"]).strip())
        if css_url in vistos or not css_url.startswith(("http://", "https://")):
            continue
        vistos.add(css_url)
        try:
            hoja = client.get(css_url)
        except httpx.HTTPError:
            continue
        if hoja.status_code == 200 and len(hoja.text) <= 500_000:
            css_total.append(hoja.text)
        if len(css_total) >= 3:
            break
    return " ".join(css_total)


def security_header_check_tool(url: str) -> str:
    """Audita cabeceras de seguridad HTTP de una URL pública."""
    try:
        destino = _normalizar_url(url)
    except ValueError as exc:
        return f"Error: {exc!s}"

    esperadas = {
        "content-security-policy": "CSP",
        "x-frame-options": "X-Frame-Options",
        "x-content-type-options": "X-Content-Type-Options",
        "strict-transport-security": "HSTS",
        "referrer-policy": "Referrer-Policy",
    }
    try:
        with httpx.Client(
            timeout=15.0,
            follow_redirects=True,
            headers={"User-Agent": NAVEGADOR},
        ) as client:
            respuesta = client.get(destino)
    except httpx.HTTPError as exc:
        return f"Error de red al auditar {destino}: {exc!s}"

    presentes = {clave.lower() for clave in respuesta.headers}
    hay = [nombre for clave, nombre in esperadas.items() if clave in presentes]
    faltan = [nombre for clave, nombre in esperadas.items() if clave not in presentes]
    return (
        f"CABECERAS DE SEGURIDAD para {getattr(respuesta, 'url', destino) or destino} "
        f"(status {respuesta.status_code}):\n"
        f"Presentes: {', '.join(hay) or 'ninguna'}\n"
        f"Ausentes: {', '.join(faltan) or 'ninguna'}"
    )

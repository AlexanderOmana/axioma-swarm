"""ARGO — Explorador de leads (Fase 2).

Busca negocios en OpenStreetMap (Nominatim para geocodificar + Overpass
API para los POIs), calcula la brecha digital de cada prospecto y los
registra en la memoria de NEXUS.

Fuentes abiertas y gratuitas, sin API key. Los datos externos se tratan
como no confiables: todo pasa por normalización y deduplicación antes de
tocar la base de datos. ARGO nunca contacta a nadie; solo investiga y
reporta a NEXUS.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

from agents.argo_enrich import enrich_many, probe_website
from core.llm import LLMClient
from core.security import InvalidPhoneError, normalize_phone

if TYPE_CHECKING:
    from core.memory import MemoryStore
    from core.models import Prospect

logger = logging.getLogger(__name__)

USER_AGENT = "AxiomaSwarm/0.2 (lector de prospectos B2B; contacto: owner)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
MAX_POIS = 40
WEBSITE_TIMEOUT = 6.0

# Clases de POI en Nominatim que representan negocios reales
# (no calles, barrios ni direcciones sueltas).
POI_CLASSES = {
    "amenity",
    "shop",
    "healthcare",
    "tourism",
    "leisure",
    "office",
    "craft",
}

# Palabras de vía: un "nombre" que empieza por ellas y trae número es una
# dirección, no un negocio.
CALLE_WORDS = {
    "calle", "avenida", "av", "cra", "carretera", "urb", "urbanizacion",
    "sector", "edificio", "transversal", "diagonal", "callejon", "carrera",
}

# Etiquetas de contacto que delatan un negocio aprovechable.
CONTACT_TAGS = {
    "phone",
    "contact:phone",
    "phone:mobile",
    "contact:mobile",
    "mobile",
    "website",
    "contact:website",
    "url",
    "contact:instagram",
    "instagram",
}

# Palabras que no aportan al sector buscado.
STOPWORDS = {
    "buscar", "busca", "encuentra", "encontrar", "dame", "quiero", "necesito",
    "lista", "listado", "negocios", "negocio", "empresas", "empresa", "locales",
    "local", "sitios", "sitio", "comercios", "comercio", "tiendas", "tienda",
    "de", "del", "la", "el", "los", "las", "un", "una", "unos", "unas", "en",
    "con", "sin", "que", "tengan", "tenga", "tienen", "tiene", "para", "por",
    "web", "pagina", "página", "presencia", "digital", "todo", "todos",
    "mas", "más", "cerca", "cercanos", "sobre", "donde", "hay",
}

# Sinónimos de sector para ampliar la búsqueda en Nominatim cuando la
# primera consulta devuelve pocos resultados. Claves normalizadas.
SECTOR_SYNONYMS: dict[str, list[str]] = {
    "dentista": ["odontologo", "odontologia", "clinica dental"],
    "odontologo": ["dentista", "odontologia"],
    "barberia": ["peluqueria", "barberia"],
    "taller": ["mecanica", "servicio tecnico"],
    "gimnasio": ["fitness", "gimnasio"],
    "restaurante": ["arepera", "restaurant", "comida"],
    "arepera": ["restaurante", "comida"],
    "comida": ["restaurante", "arepera"],
    "farmacia": ["drogueria"],
    "veterinaria": ["veterinario", "mascotas"],
    "panaderia": ["reposteria", "panaderia"],
    "cafe": ["cafeteria"],
    "bar": ["cerveceria", "pub"],
    "hotel": ["posada", "hospedaje"],
    "posada": ["hotel", "hospedaje"],
    "hospedaje": ["posada", "hotel"],
    "ferreteria": ["materiales construccion"],
    "licoreria": ["vinoteca"],
    "medico": ["clinica", "consultorio"],
    "clinica": ["consultorio", "medico"],
    "consultorio": ["clinica", "medico"],
    "spa": ["masajes"],
}



@dataclass(frozen=True, slots=True)
class BusinessLead:
    """Un POI candidato, todavía sin validar del todo."""

    name: str
    phone_raw: str | None
    website: str | None
    instagram: str | None
    sector: str | None
    city: str | None
    lat: float | None
    lon: float | None
    source_ref: str | None = None


@dataclass(slots=True)
class SearchReport:
    query_text: str
    sector: str
    city: str
    found: int = 0
    registered: int = 0
    skipped_no_phone: int = 0
    skipped_bad_phone: int = 0
    errors: int = 0
    gap_counts: dict[str, int] = field(default_factory=dict)
    businesses: list[BusinessLead] = field(default_factory=list)
    prospects: list[Prospect] = field(default_factory=list)


def _norm(text: str) -> str:
    """Minúsculas y sin acentos, para comparar sectores en español."""
    sin_acentos = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in sin_acentos if not unicodedata.combining(c))


def _lead_e164(raw_phone: str) -> str:
    """Normaliza un teléfono de lead a E.164.

    Acepta cualquier E.164 explícito ('+...', '00...') y, para datos
    locales de Venezuela, '58...' y '04XX-XXXXXXX'. Formatos ambiguos
    sin prefijo internacional se rechazan: no se adivinan países.
    """
    compact = re.sub(r"[\s\-().]", "", raw_phone.strip())
    if compact.startswith(("+", "00")):
        return normalize_phone(compact)
    digits = re.sub(r"\D", "", compact)
    if digits.startswith("58") and len(digits) == 12:
        return "+" + digits
    if digits.startswith("0") and len(digits) == 11:
        return "+58" + digits[1:]
    raise InvalidPhoneError("Formato de teléfono no venezolano o inválido")


# Vocabulario de sectores que ARGO sabe reconocer en texto libre.
# Se usa para extraer el sector de instrucciones complejas (por ejemplo
# las que redacta NEXUS con criterios, exclusiones y objetivos).
SECTOR_VOCAB = set(SECTOR_SYNONYMS) | {
    "optica", "floristeria", "lavanderia", "joyeria", "zapateria",
}

# Fronteras que delimitan el nombre de la ciudad dentro de la frase.
_CITY_BOUNDARY = (
    "de", "del", "en", "con", "sin", "los", "las", "el", "la", "y", "o",
    "u", "para", "por", "que", "criterios?", "objetivo", "extraer",
    "guardar", "señales?", "senales?", "incluir", "excluir", "filtrar",
    "priorizar", "buscar", "tamaño", "tamano", "negocios?", "empresas?",
    "tener", "tengan", "tenga", "tienen", "tiene", "muy", "mas", "menos",
    "cerca", "sobre", "donde", "hay", "detectable", "reales?", "locales?",
    "fijos?", "sobre", "dedicados?", "especializados?",
)


def _singulares(palabra: str) -> list[str]:
    """Variantes singular/plural de una palabra normalizada."""
    candidatos = [palabra]
    if palabra.endswith("es") and len(palabra) > 4:
        candidatos.append(palabra[:-2])
    if palabra.endswith("s"):
        candidatos.append(palabra[:-1])
    return candidatos


def _sector_matches(texto_norm: str) -> list[str]:
    """Sectores del vocabulario presentes en el texto, en orden de aparición."""
    sectores: list[str] = []
    for palabra in re.split(r"\W+", texto_norm):
        if not palabra:
            continue
        for candidato in _singulares(palabra):
            if candidato in SECTOR_VOCAB and candidato not in sectores:
                sectores.append(candidato)
                break
    return sectores


# Países que el propietario puede nombrar; valor = código ISO para
# el filtro countrycodes de Nominatim.
PAISES = {
    "venezuela": "ve", "colombia": "co", "mexico": "mx",
    "argentina": "ar", "chile": "cl", "peru": "pe", "ecuador": "ec",
    "bolivia": "bo", "uruguay": "uy", "paraguay": "py", "panama": "pa",
    "costa rica": "cr", "guatemala": "gt", "honduras": "hn",
    "el salvador": "sv", "nicaragua": "ni", "cuba": "cu",
    "dominicana": "do", "puerto rico": "pr", "espana": "es",
    "estados unidos": "us",
}

# Palabras clave que introducen una lista de zonas/barrios.
ZONA_KEYWORDS = (
    "zonas?", "barrios?", "urbanizaciones?", "lugares?", "alrededores?",
)


def _detecta_pais(texto: str) -> str:
    """Devuelve 'latam' (sin filtro), un código ISO, o 've' por defecto."""
    if re.search(r"\b(latinoamerica|latam|america latina)\b", texto):
        return "latam"
    for nombre, codigo in PAISES.items():
        if re.search(rf"\b{re.escape(nombre)}\b", texto):
            return codigo
    return "ve"


def _extrae_zonas(texto: str) -> list[str]:
    """Zonas/barrios: 'zonas chacao, chacaito' o paréntesis con lista
    de lugares (sin dígitos)."""
    zonas: list[str] = []
    patron = re.compile(
        r"(?:" + "|".join(ZONA_KEYWORDS) + r")\s*[:\-]?\s*([^.]{3,160}?)(?=[.!?]|$)"
    )
    coincidencia = patron.search(texto)
    if coincidencia:
        for item in re.split(r",|\sy\s", coincidencia.group(1)):
            item = item.strip(" .,")
            if item and len(item.split()) <= 4 and item not in STOPWORDS:
                zonas.append(item)
    if not zonas:
        for m_paren in re.finditer(r"\(([^)]*)\)", texto):
            contenido = m_paren.group(1)
            if "," in contenido and not re.search(r"\d", contenido):
                for item in contenido.split(","):
                    item = item.strip()
                    if item and len(item.split()) <= 4:
                        zonas.append(item)
    vistas: set[str] = set()
    unicas: list[str] = []
    for z in zonas:
        if z not in vistas:
            vistas.add(z)
            unicas.append(z)
    return unicas[:5]


def parse_instructions(
    text: str, *, default_city: str = ""
) -> tuple[str, str, list[str], str]:
    """Extrae (sector, ciudad, zonas, pais) de una instrucción.

    Tolera instrucciones ricas: quita paréntesis del texto principal,
    detecta la ciudad tras 'en', listas de zonas/barrios y el país
    (o 'latinoamérica' genérica). Devuelve sectores del vocabulario en
    orden de aparición.
    """
    limpio = _norm(text)
    zonas = _extrae_zonas(limpio)
    limpio = re.sub(r"\([^)]*\)", " ", limpio)  # quita paréntesis
    limpio = re.sub(r"\s+", " ", limpio).strip(" .,")
    if not limpio:
        raise ValueError("Instrucción vacía")

    pais = _detecta_pais(limpio)

    ciudad = ""
    sector_txt = limpio
    patron_ciudad = re.compile(
        r"\ben\s+([a-zñüáéíóú][a-zñüáéíóú ]{0,38}?)"
        r"(?=\s+(?:" + "|".join(_CITY_BOUNDARY) + r")\b|[.,;:]|$)"
    )
    coincidencia = patron_ciudad.search(limpio)
    if coincidencia:
        posible = coincidencia.group(1).strip(" .,")
        if posible and len(posible.split()) <= 3:
            ciudad = posible
            sector_txt = (
                limpio[: coincidencia.start()] + " " + limpio[coincidencia.end() :]
            ).strip(" .,")

    sectores = _sector_matches(sector_txt)
    if sectores:
        sector = " ".join(sectores)
    else:
        palabras = [p for p in re.split(r"\W+", sector_txt) if p]
        contenido = [p for p in palabras if p not in STOPWORDS and len(p) > 1]
        sector = " ".join(contenido) or sector_txt.strip()
    return sector, ciudad or default_city, zonas, pais


class ArgoScraper:
    """Agente explorador: busca, puntúa y registra prospectos."""

    def __init__(
        self,
        memory: MemoryStore,
        *,
        client: httpx.Client | None = None,
        llm: LLMClient | None = None,
    ) -> None:
        self.memory = memory
        self._client = client
        self.llm = llm

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def run_query(
        self,
        instructions: str,
        *,
        limit: int = MAX_POIS,
        enrich: bool = True,
    ) -> SearchReport:
        """Ejecuta una búsqueda libre y devuelve el reporte con el resumen."""
        identidad = self.memory.get_identity()
        default_city = ""
        if identidad and identidad.location:
            # 'Caracas, Venezuela' -> 'Caracas'
            default_city = identidad.location.split(",")[0].strip()
        sector, ciudad, zonas, pais = parse_instructions(
            instructions, default_city=default_city
        )
        if not sector:
            raise ValueError(
                "No identifiqué el sector. Usa algo como "
                "'/tarea argo dentistas en Caracas'."
            )
        if not ciudad and not zonas:
            raise ValueError(
                "No identifiqué la ciudad ni las zonas. "
                "Añádelas: 'dentistas en Caracas' o 'farmacias, zonas: chacao'."
            )

        report = SearchReport(query_text=instructions, sector=sector, city=ciudad)
        with self._http() as client:
            leads = self._search_all(client, sector, ciudad, zonas, pais, limit)
            report.found = len(leads)
            report.businesses = leads
            self._ingest(report, client=client)
            self._rescue(client, report)
        if enrich:
            self._enrich(report)
        return report

    def _rescue(self, client: httpx.Client, report: SearchReport) -> None:
        """Intenta promover leads crudos recién guardados vía búsqueda web."""
        from agents.argo_rescue import rescue_raw_leads

        try:
            resultado = rescue_raw_leads(
                self.memory, limit=5, client=client, delay=1.5
            )
        except Exception as exc:  # noqa: BLE001 - rescate nunca rompe la búsqueda
            logger.warning("Rescate ARGO falló: %s", exc)
            return
        if resultado.promoted or resultado.found_instagram:
            report.errors.append(
                f"rescate: {resultado.promoted} promovidos, "
                f"{resultado.found_instagram} con IG"
            )

    def _enrich(self, report: SearchReport) -> None:
        """Sonda web + clasificación IA local sobre los mejores prospectos."""
        if not report.prospects or self.llm is None:
            return
        prioridad = {"alto": 0, "medio": 1, "bajo": 2}
        objetivos = sorted(
            report.prospects,
            key=lambda p: prioridad.get(p.digital_gap or "", 3),
        )
        try:
            actualizaciones = asyncio.run(
                enrich_many(objetivos, llm=self.llm)
            )
        except Exception as exc:  # noqa: BLE001 - nunca rompe la búsqueda
            logger.warning("Enriquecimiento ARGO falló: %s", exc)
            return
        for item in actualizaciones:
            try:
                actual = self.memory.find_prospect(item["phone"])
                if actual is None:
                    continue
                self.memory.register_prospect(
                    business_name=actual.business_name,
                    phone=actual.phone_e164,
                    email=item["email"] or actual.email,
                    sector=actual.sector,
                    city=actual.city,
                    website=actual.website,
                    instagram=item["instagram"] or actual.instagram,
                    source=actual.source,
                    digital_gap=item["digital_gap"] or actual.digital_gap,
                    notes=item["notes"],
                )
            except Exception as exc:  # noqa: BLE001 - un prospecto no tumba el lote
                logger.warning("No se pudo enriquecer %s: %s", item["phone"], exc)

    def run_task(self, task_id: int) -> str:
        """Ejecuta una tarea 'argo' pendiente y devuelve el resumen."""
        task = self.memory.get_task(task_id)
        if task is None:
            return f"La tarea #{task_id} no existe."
        if task["agent"] != "argo":
            return f"La tarea #{task_id} no es de ARGO."

        self.memory.update_task(task_id, status="running")
        try:
            payload = json.loads(task.get("payload_json") or "{}")
            instructions = str(payload.get("instructions") or "").strip()
            if not instructions:
                raise ValueError("La tarea no trae instrucciones")
            report = self.run_query(instructions)
        except Exception as exc:
            logger.exception("ARGO falló en la tarea #%s", task_id)
            self.memory.update_task(
                task_id, status="failed", error=str(exc)[:400]
            )
            return f"ARGO no pudo completar la búsqueda: {exc}"

        resultado = {
            "sector": report.sector,
            "city": report.city,
            "found": report.found,
            "registered": report.registered,
            "skipped_no_phone": report.skipped_no_phone,
            "skipped_bad_phone": report.skipped_bad_phone,
            "errors": report.errors,
            "gap_counts": report.gap_counts,
        }
        self.memory.update_task(task_id, status="done", result=resultado)
        return self.summary(report)

    def process_pending(self, *, limit: int = 3) -> list[str]:
        """Drena hasta `limit` tareas argo pendientes. Devuelve resúmenes."""
        tareas = [
            t
            for t in self.memory.list_tasks(status="pending", limit=50)
            if t["agent"] == "argo"
        ][:limit]
        return [self.run_task(int(t["id"])) for t in tareas]

    # ------------------------------------------------------------------
    # Búsqueda en fuentes abiertas
    # ------------------------------------------------------------------
    @staticmethod
    def _lead_key(lead: BusinessLead) -> tuple[Any, ...]:
        return (
            _norm(lead.name),
            round(lead.lat or 0.0, 3),
            round(lead.lon or 0.0, 3),
        )

    def _search_all(
        self,
        client: httpx.Client,
        sector: str,
        ciudad: str,
        zonas: list[str],
        pais: str,
        limit: int,
    ) -> list[BusinessLead]:
        """Busca en cada zona (o la ciudad) con el sector y sinónimos.

        Nominatim permite ~1 req/s: espaciamos las consultas y paramos
        en cuanto hay resultados suficientes. `pais` es 've' por
        defecto, un código ISO, o 'latam' sin filtro de país.
        """
        lugares = zonas[:5] or [ciudad]
        palabras_sector = [p for p in re.split(r"\W+", sector) if p]
        terminos = [sector] + palabras_sector[:3]
        for palabra in palabras_sector:
            for candidato in _singulares(palabra):
                for sinonimo in SECTOR_SYNONYMS.get(candidato, []):
                    if sinonimo not in terminos:
                        terminos.append(sinonimo)
        terminos = terminos[:8]

        country_code = None if pais == "latam" else pais
        leads: list[BusinessLead] = []
        vistos: set[tuple[Any, ...]] = set()
        consultas = 0
        for lugar in lugares:
            for termino in terminos:
                if consultas >= 10 or len(leads) >= 30:
                    break
                if consultas:
                    time.sleep(1.1)  # cortesía con Nominatim
                consultas += 1
                try:
                    lote = self._search_q(
                        client, termino, lugar, country_code, limit
                    )
                except httpx.HTTPError as exc:
                    logger.warning("Nominatim falló con %r: %s", termino, exc)
                    continue
                for lead in lote:
                    clave = self._lead_key(lead)
                    if clave in vistos:
                        continue
                    vistos.add(clave)
                    leads.append(lead)
                if len(leads) >= 12:
                    break
            if consultas >= 10 or len(leads) >= 30:
                break
        return leads

    def _search_q(
        self,
        client: httpx.Client,
        sector: str,
        lugar: str,
        country_code: str | None,
        limit: int,
    ) -> list[BusinessLead]:
        """Busca POIs en Nominatim por sector y lugar (ciudad o zona).

        `country_code` es el filtro duro de país; None = sin restricción
        (modo 'latinoamérica').
        """
        consulta = f"{sector} en {lugar}"
        params = {
            "q": consulta,
            "format": "jsonv2",
            "addressdetails": 1,
            "extratags": 1,
            "limit": min(limit, MAX_POIS),
            "accept-language": "es",
        }
        if country_code:
            params["countrycodes"] = country_code
        respuesta = client.get(
            NOMINATIM_URL,
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=20.0,
        )
        respuesta.raise_for_status()
        resultados = respuesta.json()
        leads: list[BusinessLead] = []
        vistos: set[tuple[Any, ...]] = set()
        for item in resultados:
            if not isinstance(item, dict):
                continue
            lead = self._result_to_lead(item, sector, lugar, country_code)
            if lead is None or not lead.name:
                continue
            # Dedup por nombre+zona: Nominatim repite POIs con variantes.
            clave = self._lead_key(lead)
            if clave in vistos:
                continue
            vistos.add(clave)
            leads.append(lead)
        return leads

    @staticmethod
    def _result_to_lead(
        item: dict[str, Any],
        sector: str,
        city: str,
        country_code: str | None = None,
    ) -> BusinessLead | None:
        """Convierte un resultado Nominatim en lead; None si no es POI útil."""
        clase = str(item.get("class") or "")
        extratags = item.get("extratags") or {}
        address = item.get("address") or {}
        if not isinstance(extratags, dict):
            extratags = {}
        if not isinstance(address, dict):
            address = {}
        else:
            # Doble filtro de país: countrycodes en la query y esta
            # verificación por si Nominatim relaja el filtro.
            if (
                country_code
                and address.get("country_code")
                and str(address["country_code"]).lower() != country_code
            ):
                return None

        tiene_contacto = any(
            clave in extratags or clave in address for clave in CONTACT_TAGS
        )
        # Nominatim a veces omite 'class'; 'type' también delata un POI
        # categorizado. Las calles se filtran después por el nombre.
        if (
            clase not in POI_CLASSES
            and not item.get("type")
            and not tiene_contacto
        ):
            return None

        nombre = str(item.get("name") or "").strip()
        if not nombre:
            partes = str(item.get("display_name") or "").split(",")
            nombre = partes[0].strip() if partes else ""
        if not nombre:
            return None
        # Direcciones que Nominatim cuela como POIs: empiezan por palabra
        # de vía y contienen un número ('Calle Falsa 123').
        tokens = _norm(nombre).split()
        if tokens and any(
            t.strip(".") in CALLE_WORDS for t in tokens[:2]
        ) and any(re.search(r"\d", t) for t in tokens):
            return None

        phone_raw = next(
            (
                str(extratags[k])
                for k in ("phone", "contact:phone", "phone:mobile", "contact:mobile", "mobile")
                if extratags.get(k)
            ),
            None,
        ) or address.get("phone")

        website = next(
            (
                str(extratags[k])
                for k in ("website", "contact:website", "url")
                if extratags.get(k)
            ),
            None,
        )
        instagram = next(
            (
                str(extratags[k])
                for k in ("contact:instagram", "instagram")
                if extratags.get(k)
            ),
            None,
        )
        osm_type = item.get("osm_type")
        osm_id = item.get("osm_id")
        return BusinessLead(
            name=nombre,
            phone_raw=phone_raw,
            website=website,
            instagram=instagram,
            sector=str(item.get("type") or sector),
            city=(
                address.get("city")
                or address.get("town")
                or address.get("municipality")
                or address.get("village")
                or city
            ),
            lat=float(item["lat"]) if item.get("lat") is not None else None,
            lon=float(item["lon"]) if item.get("lon") is not None else None,
            source_ref=f"osm:{osm_type}/{osm_id}" if osm_type and osm_id else None,
        )

    # ------------------------------------------------------------------
    # Brecha digital e ingesta
    # ------------------------------------------------------------------
    def _website_ok(self, client: httpx.Client, url: str) -> bool:
        try:
            respuesta = client.head(url, follow_redirects=True, timeout=WEBSITE_TIMEOUT)
            if respuesta.status_code == 405:
                respuesta = client.get(
                    url, follow_redirects=True, timeout=WEBSITE_TIMEOUT
                )
            return respuesta.status_code < 400
        except httpx.HTTPError:
            return False

    @staticmethod
    def score_gap(*, has_website: bool, website_ok: bool, has_instagram: bool) -> str:
        """Rubrica de brecha digital (menor = más sano digitalmente)."""
        if has_website and website_ok:
            return "bajo"
        if has_website or has_instagram:
            return "medio"
        return "alto"

    def _ingest(self, report: SearchReport, *, client: httpx.Client) -> None:
        """Registra cada lead válido en la memoria de NEXUS."""
        recuperaciones = 0
        for lead in report.businesses:
            phone: str | None = None
            if lead.phone_raw:
                try:
                    phone = _lead_e164(lead.phone_raw)
                except InvalidPhoneError:
                    report.skipped_bad_phone += 1
                    continue
            elif lead.website and recuperaciones < 12:
                # Sin teléfono en OSM pero con web: la página puede
                # publicar tel: o un número visible. Se intenta rescatar.
                recuperaciones += 1
                sonda = probe_website(lead.website)
                for candidato in sonda.phones:
                    try:
                        phone = _lead_e164(candidato)
                        break
                    except InvalidPhoneError:
                        continue
            if phone is None:
                # No se bota: queda como lead crudo para enriquecer
                # después (buscar IG/web o cruzar con otra fuente).
                report.skipped_no_phone += 1
                self.memory.save_raw_lead(
                    name=lead.name,
                    sector=lead.sector,
                    city=lead.city,
                    zone=report.city,
                    lat=lead.lat,
                    lon=lead.lon,
                    phone_raw=lead.phone_raw,
                    website=lead.website,
                    instagram=lead.instagram,
                    source_ref=lead.source_ref,
                )
                continue

            website_ok = False
            if lead.website:
                try:
                    website_ok = self._website_ok(client, lead.website)
                except Exception:  # noqa: BLE001 - dato externo no fiable
                    website_ok = False

            gap = self.score_gap(
                has_website=bool(lead.website),
                website_ok=website_ok,
                has_instagram=bool(lead.instagram),
            )
            notas = []
            if lead.website:
                notas.append("web " + ("responde" if website_ok else "no responde"))
            if lead.instagram:
                notas.append("instagram")
            if not notas:
                notas.append("sin presencia web detectada")

            try:
                prospecto = self.memory.register_prospect(
                    business_name=lead.name,
                    phone=phone,
                    sector=lead.sector,
                    city=lead.city,
                    website=lead.website,
                    instagram=lead.instagram,
                    source="argo_osm",
                    digital_gap=gap,
                    notes="; ".join(notas)
                    + (f" | ref: {lead.source_ref}" if lead.source_ref else ""),
                )
                report.registered += 1
                report.gap_counts[gap] = report.gap_counts.get(gap, 0) + 1
                report.prospects.append(prospecto)
            except Exception as exc:  # noqa: BLE001 - un lead no tumba el lote
                report.errors += 1
                logger.warning("ARGO omitió %r: %s", lead.name, exc)

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def _http(self) -> httpx.Client:
        if self._client is not None:
            return _ClientProxy(self._client)
        return httpx.Client(
            timeout=20.0,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )

    @staticmethod
    def summary(report: SearchReport) -> str:
        gaps = ", ".join(
            f"{k}={v}" for k, v in sorted(report.gap_counts.items())
        ) or "sin datos"
        return (
            f"ARGO completó «{report.query_text}»:\n"
            f"- {report.found} negocios encontrados en OpenStreetMap\n"
            f"- {report.registered} registrados/actualizados como prospectos\n"
            f"- {report.skipped_no_phone} guardados como leads crudos "
            f"(sin teléfono válido, enriquecibles después), "
            f"{report.skipped_bad_phone} con teléfono inválido\n"
            f"- Brecha digital: {gaps}\n"
            "Revisa la lista con /prospectos."
        )


class _ClientProxy:
    """Envoltorio para usar un cliente inyectado como context manager."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def __enter__(self) -> httpx.Client:
        return self._client

    def __exit__(self, *args: object) -> None:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ARGO — buscador de prospectos")
    parser.add_argument("query", nargs="?", help="Ej: 'dentistas en Caracas'")
    parser.add_argument(
        "--tasks", action="store_true", help="Procesar tareas argo pendientes"
    )
    parser.add_argument(
        "--no-enrich",
        action="store_true",
        help="Saltar el enriquecimiento con IA local",
    )
    parser.add_argument("--limit", type=int, default=MAX_POIS)
    args = parser.parse_args(argv)

    from config.settings import Settings
    from core.database import Database
    from core.logging import configure_logging
    from core.memory import MemoryStore

    settings = Settings()
    configure_logging(settings)
    memory = MemoryStore(Database(settings.database_path))
    memory.initialize()
    argo = ArgoScraper(memory, llm=LLMClient.local(settings))

    if args.tasks:
        for resumen in argo.process_pending(limit=args.limit):
            print(resumen)
        return 0
    if args.query:
        try:
            reporte = argo.run_query(
                args.query, limit=args.limit, enrich=not args.no_enrich
            )
            print(argo.summary(reporte))
        except Exception as exc:  # noqa: BLE001 - CLI debe mostrar el error
            print(f"Error: {exc}")
            return 1
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

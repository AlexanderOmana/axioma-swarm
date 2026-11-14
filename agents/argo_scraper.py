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
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx

from core.security import InvalidPhoneError, normalize_phone

if TYPE_CHECKING:
    from core.memory import MemoryStore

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


def parse_instructions(text: str, *, default_city: str = "") -> tuple[str, str]:
    """Extrae (sector, ciudad) de una instrucción en lenguaje natural.

    Ejemplos: 'dentistas en Caracas' -> ('dentistas', 'Caracas');
    'buscar restaurantes sin web en Valencia' -> ('restaurantes', 'Valencia').
    """
    limpio = _norm(text).strip()
    if not limpio:
        raise ValueError("Instrucción vacía")

    ciudad = ""
    sector_txt = limpio
    coincidencia = re.search(r"\ben\s+(.+)$", limpio)
    if coincidencia:
        posible_ciudad = coincidencia.group(1).strip(" .,")
        if posible_ciudad and len(posible_ciudad.split()) <= 3:
            ciudad = posible_ciudad
            sector_txt = limpio[: coincidencia.start()].strip(" .,")

    palabras = [p for p in re.split(r"\W+", sector_txt) if p]
    contenido = [p for p in palabras if p not in STOPWORDS and len(p) > 1]
    sector = " ".join(contenido) or sector_txt.strip()
    return sector, ciudad or default_city


class ArgoScraper:
    """Agente explorador: busca, puntúa y registra prospectos."""

    def __init__(
        self,
        memory: MemoryStore,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self.memory = memory
        self._client = client

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def run_query(self, instructions: str, *, limit: int = MAX_POIS) -> SearchReport:
        """Ejecuta una búsqueda libre y devuelve el reporte con el resumen."""
        identidad = self.memory.get_identity()
        default_city = ""
        if identidad and identidad.location:
            # 'Caracas, Venezuela' -> 'Caracas'
            default_city = identidad.location.split(",")[0].strip()
        sector, ciudad = parse_instructions(
            instructions, default_city=default_city
        )
        if not sector:
            raise ValueError(
                "No identifiqué el sector. Usa algo como "
                "'/tarea argo dentistas en Caracas'."
            )
        if not ciudad:
            raise ValueError(
                "No identifiqué la ciudad. Añádela: 'dentistas en Caracas'."
            )

        report = SearchReport(query_text=instructions, sector=sector, city=ciudad)
        with self._http() as client:
            leads = self._search(client, sector, ciudad, limit)
            report.found = len(leads)
            report.businesses = leads
            self._ingest(report, client=client)
        return report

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
    def _search(
        self,
        client: httpx.Client,
        sector: str,
        ciudad: str,
        limit: int,
    ) -> list[BusinessLead]:
        """Busca POIs en Nominatim (OpenStreetMap) por sector y ciudad.

        Nominatim respeta el país si la ciudad no lo trae: 'Valencia'
        sola es ambigua, 'Valencia, Venezuela' no.
        """
        destino = ciudad if "," in ciudad else f"{ciudad}, Venezuela"
        # Si el usuario no especificó país, se asumió Venezuela: filtramos
        # resultados de otros países que Nominatim devuelve por fuzzy match.
        solo_venezuela = "," not in ciudad
        consulta = f"{sector} en {destino}"
        respuesta = client.get(
            NOMINATIM_URL,
            params={
                "q": consulta,
                "format": "jsonv2",
                "addressdetails": 1,
                "extratags": 1,
                "limit": min(limit, MAX_POIS),
                "accept-language": "es",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=20.0,
        )
        respuesta.raise_for_status()
        resultados = respuesta.json()
        leads: list[BusinessLead] = []
        vistos: set[str] = set()
        for item in resultados:
            if not isinstance(item, dict):
                continue
            lead = self._result_to_lead(item, sector, ciudad, solo_venezuela)
            if lead is None or not lead.name:
                continue
            # Dedup por nombre+zona: Nominatim repite POIs con variantes.
            clave = (
                _norm(lead.name),
                round(lead.lat or 0.0, 3),
                round(lead.lon or 0.0, 3),
            )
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
        solo_venezuela: bool = False,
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
            # Filtro de país: Nominatim devuelve falsos positivos de otros
            # países cuando la consulta es ambigua.
            if (
                solo_venezuela
                and address.get("country_code")
                and str(address["country_code"]).lower() != "ve"
            ):
                return None

        tiene_contacto = any(
            clave in extratags or clave in address for clave in CONTACT_TAGS
        )
        if clase not in POI_CLASSES and not tiene_contacto:
            return None

        nombre = str(item.get("name") or "").strip()
        if not nombre:
            partes = str(item.get("display_name") or "").split(",")
            nombre = partes[0].strip() if partes else ""
        if not nombre:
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
        for lead in report.businesses:
            if not lead.phone_raw:
                report.skipped_no_phone += 1
                continue
            try:
                phone = _lead_e164(lead.phone_raw)
            except InvalidPhoneError:
                report.skipped_bad_phone += 1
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
                self.memory.register_prospect(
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
            f"- {report.skipped_no_phone} omitidos sin teléfono, "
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
    argo = ArgoScraper(memory)

    if args.tasks:
        for resumen in argo.process_pending(limit=args.limit):
            print(resumen)
        return 0
    if args.query:
        try:
            print(argo.summary(argo.run_query(args.query, limit=args.limit)))
        except Exception as exc:  # noqa: BLE001 - CLI debe mostrar el error
            print(f"Error: {exc}")
            return 1
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

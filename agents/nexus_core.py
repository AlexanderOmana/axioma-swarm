"""NEXUS: cerebro, memoria, comandos y bucle ReAct de Axioma Swarm."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import shlex
import sys
from collections.abc import Sequence
from typing import Any

from agents.argo_scraper import ArgoScraper
from agents.hermes_outreach import HermesOutreach
from agents.lumiere_media import LumiereMedia
from agents.lumin_auditor import LuminAuditor
from agents.themis_legal import ThemisLegal
from config.settings import BASE_DIR, Settings
from core.database import Database
from core.identity import owner_identity_from_settings
from core.llm import LLMClient, LLMError
from core.logging import configure_logging
from core.memory import AGENTS, MemoryStore
from core.models import OwnerIdentity, Prospect
from core.react import ReActEngine, ReActResult, ToolSpec
from core.security import WhatsAppGuard, mask_phone
from core.skills.nexus_advanced import security_header_check_tool, web_reader_tool

logger = logging.getLogger(__name__)

PROMPT_PATH = BASE_DIR / "config" / "prompts" / "nexus_system.md"


class NexusCore:
    """Orquestador único de Fase 1."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.memory = MemoryStore(Database(settings.database_path))
        self.guard = WhatsAppGuard(self.memory)
        # Arquitectura híbrida: NEXUS razona en nube u Ollama local
        # según NEXUS_LLM_PROVIDER; los obreros siempre usan Ollama.
        provider = (settings.nexus_llm_provider or "cloud").strip().lower()
        self.llm_provider = provider if provider in {"cloud", "local"} else "cloud"
        self.llm = (
            LLMClient.local(settings)
            if self.llm_provider == "local"
            else LLMClient.cloud(settings)
        )
        self.local_llm = LLMClient.local(settings)
        self.engine = ReActEngine(self.llm)
        self.identity: OwnerIdentity | None = None
        self.system_prompt = ""
        self.tools = self._build_tools()
        self._argo: ArgoScraper | None = None
        self._lumin: LuminAuditor | None = None
        self._themis: ThemisLegal | None = None
        self._lumiere: LumiereMedia | None = None
        self._hermes: HermesOutreach | None = None

    def drain_pending_tasks(self, *, limit: int = 2) -> list[str]:
        """Ejecuta tareas pendientes de todos los agentes (worker).

        Devuelve los resúmenes de las tareas procesadas. Es seguro
        llamarlo desde un hilo: los agentes son síncronos/bloqueantes.
        """
        resúmenes: list[str] = []
        if self._argo is None:
            self._argo = ArgoScraper(self.memory, llm=self.local_llm)
        resúmenes.extend(self._argo.process_pending(limit=limit))
        if self._lumin is None:
            self._lumin = LuminAuditor(
                self.memory,
                llm=LLMClient.local(
                    self.settings, model=self.settings.lumin_llm_model
                ),
            )
        resúmenes.extend(self._lumin.process_pending(limit=limit))
        if self._themis is None:
            self._themis = ThemisLegal(self.memory, llm=self.local_llm)
        resúmenes.extend(self._themis.process_pending(limit=limit))
        if self._lumiere is None:
            self._lumiere = LumiereMedia(
                self.memory, llm=self.local_llm, settings=self.settings
            )
        resúmenes.extend(self._lumiere.process_pending(limit=limit))
        if self._hermes is None:
            self._hermes = HermesOutreach(self.memory, llm=self.local_llm)
        resúmenes.extend(self._hermes.process_pending(limit=limit))
        return resúmenes

    # ------------------------------------------------------------------
    # Arranque
    # ------------------------------------------------------------------
    def initialize(self) -> None:
        self.memory.initialize()
        self.memory.seed_identity(owner_identity_from_settings(self.settings))
        identity = self.memory.get_identity()
        if identity is None:
            raise RuntimeError("No se pudo asimilar la identidad del propietario")
        self.identity = identity
        self.system_prompt = self._load_system_prompt(identity)
        self.memory.audit(
            actor="nexus",
            action="startup",
            decision="info",
            details={
                "environment": self.settings.environment,
                "llm_enabled": self.llm.enabled,
                "cloud_llm_model": self.llm.model,
                "local_llm_model": self.local_llm.model,
                "telegram_enabled": self.settings.telegram_ready,
                "whatsapp_provider": self.settings.whatsapp_provider,
                "dry_run": self.settings.dry_run,
            },
        )
        logger.info(
            "NEXUS listo | DB=%s | LLM NEXUS=%s/%s | LLM local=%s | "
            "Telegram=%s | WhatsApp=%s | DRY_RUN=%s",
            self.settings.database_path,
            self.llm_provider,
            self.llm.model if self.llm.enabled else "off",
            self.local_llm.model,
            "on" if self.settings.telegram_ready else "off",
            self.settings.whatsapp_provider,
            self.settings.dry_run,
        )

    def status_text(self) -> str:
        if self.identity is None:
            raise RuntimeError("NEXUS no ha sido inicializado")
        stats = self.memory.stats()
        by_status = stats["prospects_by_status"]
        prospect_summary = (
            ", ".join(f"{key}={value}" for key, value in sorted(by_status.items()))
            or "sin prospectos"
        )
        return (
            f"NEXUS operativo.\n"
            f"Propietario: {self.identity.full_name}\n"
            f"Base de datos: {self.settings.database_path}\n"
            f"Prospectos: {prospect_summary}\n"
            f"Opt-in WhatsApp autorizados: {stats['whatsapp_authorized']}\n"
            f"Tareas pendientes: {stats['pending_tasks']} | Mensajes: {stats['messages']}\n"
            f"LLM NEXUS ({self.llm_provider}): "
            f"{'activo (' + self.llm.model + ')' if self.llm.enabled else 'modo comandos'}\n"
            f"LLM obreros (local): "
            f"{self.local_llm.model if self.local_llm.enabled else 'no configurado'}\n"
            f"Telegram: {'configurado' if self.settings.telegram_ready else 'no configurado'}\n"
            f"WhatsApp: {self.settings.whatsapp_provider} (Fase 1, dry_run={self.settings.dry_run})"
        )

    # ------------------------------------------------------------------
    # Entrada del propietario
    # ------------------------------------------------------------------
    async def handle_owner_message(
        self,
        text: str,
        *,
        channel: str = "telegram",
        external_id: str | None = None,
    ) -> str:
        clean = text.strip()
        if not clean:
            return "Mensaje vacío."

        # La historia se toma antes de guardar el mensaje actual para no duplicarlo.
        history = self.memory.recent_messages(channel=channel, limit=8)
        self.memory.record_message(
            channel=channel,
            direction="inbound",
            body=clean,
            external_id=external_id,
        )

        try:
            first_token = clean.split(maxsplit=1)[0].lower().split("@", 1)[0]
            if first_token == "/react":
                prompt = (
                    clean.split(maxsplit=1)[1].strip()
                    if len(clean.split(maxsplit=1)) > 1
                    else ""
                )
                if not prompt:
                    response = "Uso: /react <instrucción para el razonamiento>"
                elif not self.llm.enabled:
                    response = (
                        "No hay LLM configurado. Añade CLOUD_LLM_API_KEY al .env "
                        "o usa los comandos deterministas con /ayuda."
                    )
                else:
                    response = await self._run_react(prompt, history)
            elif clean.startswith("/"):
                response = await self._handle_commands(clean)
            elif self.llm.enabled:
                response = await self._run_react(clean, history)
            else:
                response = self._no_llm_help()
        except LLMError as exc:
            logger.error("Fallo del LLM: %s", exc)
            self.memory.audit(
                actor="nexus",
                action="llm_error",
                decision="denied",
                details={"error": str(exc)[:400]},
            )
            url = self._extraer_url_del_texto(clean)
            if url:
                # Respaldo determinista: aunque el LLM esté caído, leemos la web.
                datos = await asyncio.to_thread(web_reader_tool, url)
                response = (
                    "El proveedor de IA no está disponible en este momento, pero "
                    "leí la página directamente:\n\n" + datos
                )
            else:
                response = (
                    "El proveedor de IA no respondió correctamente. No se ejecutó "
                    "ninguna acción. Revisa la configuración del LLM o usa /estado."
                )
        except Exception as exc:
            logger.exception("Error procesando mensaje del propietario")
            self.memory.audit(
                actor="nexus",
                action="message_error",
                decision="denied",
                details={"error": str(exc)[:400]},
            )
            response = (
                "NEXUS encontró un error controlado. No se ejecutó ninguna acción."
            )

        self.memory.record_message(
            channel=channel,
            direction="outbound",
            body=response,
        )
        return response

    # ------------------------------------------------------------------
    # Comandos deterministas
    # ------------------------------------------------------------------
    async def _handle_commands(self, text: str) -> str:
        """Procesa uno o varios comandos pegados en el mismo mensaje."""
        lineas = [linea.strip() for linea in text.splitlines() if linea.strip()]
        if len(lineas) <= 1 or not all(linea.startswith("/") for linea in lineas):
            return await self._handle_command(text)
        respuestas = [await self._handle_command(linea) for linea in lineas]
        return "\n\n".join(respuestas)

    async def _handle_command(self, text: str) -> str:
        try:
            parts = shlex.split(text)
        except ValueError:
            return "Comando mal formado. Usa /ayuda."
        if not parts:
            return "Comando vacío."
        command = parts[0].lower().split("@", 1)[0]
        args = parts[1:]
        self.memory.audit(
            actor="owner",
            action="command",
            decision="info",
            details={"command": command, "args": args},
        )

        if command in ("/start", "/ayuda", "/help"):
            return self._help_text()
        if command in ("/web", "/leer"):
            if not args:
                return "Uso: /web https://ejemplo.com [es|original]"
            idioma = args[1].lower() if len(args) > 1 else "es"
            if idioma not in ("es", "original"):
                idioma = "es"
            return await asyncio.to_thread(web_reader_tool, args[0], idioma)
        if command in ("/seguridad", "/headers"):
            if not args:
                return "Uso: /seguridad https://ejemplo.com"
            return await asyncio.to_thread(security_header_check_tool, args[0])
        if command == "/estado":
            return self.status_text()
        if command == "/identidad":
            if self.identity is None:
                return "Identidad no cargada."
            return "Identidad asimilada:\n" + self.identity.prompt_block()
        if command == "/prospectos":
            limit = 20
            if args:
                try:
                    limit = int(args[0])
                except ValueError:
                    return "El límite debe ser un número entero."
            prospects = self.memory.list_prospects(limit=limit)
            if not prospects:
                return "No hay prospectos registrados."
            return "\n".join(self._format_prospect_line(item) for item in prospects)
        if command == "/prospecto":
            try:
                phone = self._require_phone(args)
            except ValueError as exc:
                return str(exc)
            prospect = self.memory.find_prospect(phone)
            if prospect is None:
                return f"No existe el prospecto {phone}."
            return self._format_prospect_detail(prospect)
        if command == "/verificar":
            try:
                phone = self._require_phone(args)
            except ValueError as exc:
                return str(exc)
            decision = self.guard.authorize(phone, actor="owner", purpose="owner_check")
            if decision.allowed:
                return (
                    f"AUTORIZADO para {mask_phone(decision.phone)}: "
                    f"{decision.reason}. (Fase 1 no envía mensajes reales)."
                )
            return (
                f"BLOQUEADO para {mask_phone(decision.phone)}: "
                f"{decision.reason}. El guardián impide el envío."
            )
        if command == "/autorizar":
            try:
                phone = self._require_phone(args)
            except ValueError as exc:
                return str(exc)
            try:
                prospect = self.memory.set_whatsapp_opt_in(
                    phone, True, consent_source="owner_command"
                )
            except (LookupError, ValueError) as exc:
                return f"No autorizado: {exc}"
            self.memory.audit(
                actor="owner",
                action="whatsapp_opt_in",
                target_type="phone",
                target_id=mask_phone(prospect.phone_e164),
                decision="allowed",
                details={"prospect_id": prospect.id, "source": "owner_command"},
            )
            return (
                f"Opt-in registrado para {prospect.business_name} "
                f"({mask_phone(prospect.phone_e164)}).\n"
                "Recuerda: solo debes hacerlo con consentimiento verificable del "
                "negocio. El guardián seguirá exigiendo status='prospect'."
            )
        if command == "/revocar":
            try:
                phone = self._require_phone(args)
            except ValueError as exc:
                return str(exc)
            try:
                prospect = self.memory.set_whatsapp_opt_in(
                    phone, False, consent_source="owner_revoked"
                )
            except (LookupError, ValueError) as exc:
                return f"No se pudo revocar: {exc}"
            self.memory.audit(
                actor="owner",
                action="whatsapp_opt_in",
                target_type="phone",
                target_id=mask_phone(prospect.phone_e164),
                decision="denied",
                details={"prospect_id": prospect.id, "source": "owner_revoked"},
            )
            return f"Opt-in revocado para {prospect.business_name}."
        if command == "/tarea":
            return await self._queue_manual_task(args)
        if command == "/auditoria":
            limit = 10
            if args:
                try:
                    limit = int(args[0])
                except ValueError:
                    return "El límite debe ser un número entero."
            rows = self.memory.recent_audit(limit=limit)
            if not rows:
                return "Auditoría vacía."
            return "\n".join(
                f"#{row['id']} {row['created_at']} {row['actor']} "
                f"{row['action']} -> {row['decision']} {row['target_id'] or ''}"
                for row in rows
            )
        return f"Comando no reconocido: {command}\n\n{self._help_text()}"

    async def _queue_manual_task(self, args: Sequence[str]) -> str:
        if len(args) < 2:
            return "Uso: /tarea <argo|lumin|themis|lumiere|hermes> <instrucción>"
        agent = args[0].lower()
        if agent not in AGENTS or agent == "nexus":
            return f"Agente inválido: {agent}. Usa: {', '.join(AGENTS[1:])}"
        instructions = " ".join(args[1:]).strip()
        task_id = self.memory.create_task(
            agent=agent,
            task_type="manual_request",
            payload={"instructions": instructions, "requested_by": "owner"},
        )
        return (
            f"Tarea #{task_id} encolada para {agent.upper()}. "
            "El worker automático la ejecuta en ~90s y te llega el "
            "resumen por aquí."
        )

    @staticmethod
    def _require_phone(args: Sequence[str]) -> str:
        if not args:
            raise ValueError("Falta el teléfono en formato +584120000000")
        return args[0]

    def _help_text(self) -> str:
        return (
            "Comandos de NEXUS:\n"
            "/estado — salud del sistema y contadores\n"
            "/identidad — perfil asimilado del propietario\n"
            "/prospectos [n] — listar prospectos\n"
            "/prospecto <tel> — detalle de un prospecto\n"
            "/verificar <tel> — probar el guardián de WhatsApp\n"
            "/autorizar <tel> — registrar opt-in explícito (solo propietario)\n"
            "/revocar <tel> — retirar opt-in\n"
            "/web <url> [es|original] — leer una página en español (título, "
            "paleta, enlaces y texto)\n"
            "/seguridad <url> — auditar cabeceras HTTP de seguridad\n"
            "/tarea <agente> <instrucción> — encolar trabajo futuro\n"
            "/auditoria [n] — últimas decisiones de seguridad\n"
            "/react <texto> — forzar el bucle ReAct con el LLM\n"
            "/ayuda — esta ayuda\n\n"
            "Sin LLM configurado, NEXUS funciona en modo comandos determinista."
        )

    def _no_llm_help(self) -> str:
        return (
            "Estoy en modo comandos porque no hay LLM configurado.\n"
            "Puedo operar la memoria y el guardián con /estado, /prospectos, "
            "/verificar y /tarea. Para razonamiento libre, añade CLOUD_LLM_API_KEY "
            "al .env y reinicia.\n\n" + self._help_text()
        )

    # ------------------------------------------------------------------
    # ReAct y herramientas
    # ------------------------------------------------------------------
    async def _run_react(self, prompt: str, history: Sequence[dict[str, Any]]) -> str:
        if self.identity is None:
            raise RuntimeError("NEXUS no inicializado")
        llm_history: list[dict[str, str]] = []
        for item in history:
            if item["direction"] not in ("inbound", "outbound"):
                continue
            role = "user" if item["direction"] == "inbound" else "assistant"
            body = str(item["body"]).strip()
            if body:
                llm_history.append({"role": role, "content": body[:2000]})

        result: ReActResult = await self.engine.run(
            user_message=prompt,
            system_prompt=self.system_prompt,
            tools=self.tools,
            history=llm_history,
        )
        self.memory.audit(
            actor="nexus",
            action="react_run",
            decision="info",
            details={
                "steps": result.steps,
                "tools_used": list(result.tools_used),
            },
        )
        return result.answer

    def _build_tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="estado_sistema",
                description="Devuelve el estado operativo y contadores de Axioma Swarm.",
                input_schema={"type": "object", "properties": {}},
                handler=self._tool_status,
            ),
            ToolSpec(
                name="listar_prospectos",
                description="Lista prospectos registrados, más recientes primero.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "limit": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 50,
                            "default": 10,
                        }
                    },
                },
                handler=self._tool_list_prospects,
            ),
            ToolSpec(
                name="registrar_prospecto",
                description=(
                    "Registra un prospecto nuevo o actualiza sus datos comerciales. "
                    "Nunca concede opt-in de WhatsApp."
                ),
                input_schema={
                    "type": "object",
                    "required": ["business_name", "phone"],
                    "properties": {
                        "business_name": {"type": "string"},
                        "phone": {
                            "type": "string",
                            "description": "Formato E.164, ejemplo +584120000000",
                        },
                        "contact_name": {"type": "string"},
                        "email": {"type": "string"},
                        "sector": {"type": "string"},
                        "city": {"type": "string"},
                        "website": {"type": "string"},
                        "instagram": {"type": "string"},
                        "digital_gap": {"type": "string"},
                        "notes": {"type": "string"},
                    },
                },
                handler=self._tool_register_prospect,
            ),
            ToolSpec(
                name="verificar_whatsapp",
                description=(
                    "Consulta si WhatsAppGuard autorizaría un número. No envía nada. "
                    "allowed=false es un bloqueo absoluto."
                ),
                input_schema={
                    "type": "object",
                    "required": ["phone"],
                    "properties": {
                        "phone": {"type": "string"},
                        "purpose": {"type": "string", "default": "outreach"},
                    },
                },
                handler=self._tool_verify_whatsapp,
            ),
            ToolSpec(
                name="listar_tareas",
                description=(
                    "Lista las tareas encoladas en agent_tasks con su estado "
                    "real (pending/running/done/failed), resultados y errores. "
                    "Úsala para verificar qué ejecutó ARGO u otro agente."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "status": {
                            "type": "string",
                            "enum": ["pending", "running", "done", "failed", ""],
                            "default": "",
                        },
                        "limit": {"type": "integer", "default": 20},
                    },
                },
                handler=self._tool_list_tasks,
            ),
            ToolSpec(
                name="crear_tarea",
                description=(
                    "Encola una tarea para un agente (argo, lumin, themis, "
                    "lumiere, hermes). Para agent=argo el worker automático "
                    "la ejecuta solo en ~90s; otros agentes quedan pending "
                    "hasta que se implementen."
                ),
                input_schema={
                    "type": "object",
                    "required": ["agent", "task_type", "instructions"],
                    "properties": {
                        "agent": {
                            "type": "string",
                            "enum": list(AGENTS[1:]),
                        },
                        "task_type": {"type": "string"},
                        "instructions": {"type": "string"},
                        "prospect_phone": {"type": "string"},
                    },
                },
                handler=self._tool_create_task,
            ),
            ToolSpec(
                name="leer_web",
                description=(
                    "Lee una página web pública y devuelve su título, texto, "
                    "paleta de colores y los enlaces que contiene, traducidos al "
                    "español por defecto. Solo consultas de lectura."
                ),
                input_schema={
                    "type": "object",
                    "required": ["url"],
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "URL pública a leer, ejemplo https://ejemplo.com",
                        },
                        "idioma": {
                            "type": "string",
                            "enum": ["es", "original"],
                            "default": "es",
                            "description": (
                                "Idioma de salida del contenido. 'es' traduce al "
                                "español; 'original' deja el texto tal cual."
                            ),
                        },
                    },
                },
                handler=self._tool_read_web,
            ),
            ToolSpec(
                name="auditar_seguridad_web",
                description=(
                    "Revisa las cabeceras HTTP de seguridad de un sitio (CSP, HSTS, "
                    "X-Frame-Options, etc.) y lista las que faltan. Solo lectura."
                ),
                input_schema={
                    "type": "object",
                    "required": ["url"],
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "URL pública, ejemplo https://ejemplo.com",
                        }
                    },
                },
                handler=self._tool_security_check,
            ),
        ]

    async def _tool_read_web(self, args: dict[str, Any]) -> dict[str, Any]:
        url = self._extraer_url(args)
        if not url:
            return {"ok": False, "error": "Falta la URL. Ejemplo: {\"url\": \"https://ejemplo.com\"}"}
        idioma = str(args.get("idioma") or "es").strip() or "es"
        try:
            texto = await asyncio.to_thread(web_reader_tool, url, idioma)
        except Exception as exc:  # noqa: BLE001 - se devuelve al LLM
            return {"ok": False, "error": f"Fallo leyendo la web: {exc!s}"}
        return {"ok": True, "result": texto}

    @staticmethod
    def _extraer_url_del_texto(texto: str) -> str:
        """Encuentra la primera URL http(s) escrita en un mensaje libre."""
        coincidencia = re.search(r"https?://[^\s<>\"']+", texto or "")
        return coincidencia.group(0).rstrip(".,;:!?)") if coincidencia else ""

    @staticmethod
    def _extraer_url(args: dict[str, Any]) -> str:
        """Tolera que el LLM anide la URL dentro de un objeto."""
        valor: Any = args.get("url") or args.get("URL") or args.get("href") or ""
        if isinstance(valor, dict):
            valor = valor.get("url") or valor.get("href") or ""
        return str(valor).strip()

    async def _tool_status(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "estado": "operativo",
            "llm_nube": {
                "activo": self.llm.enabled,
                "modelo": self.llm.model,
            },
            "llm_local": {
                "activo": self.local_llm.enabled,
                "modelo": self.local_llm.model,
            },
            "herramientas": sorted(tool.name for tool in self.tools),
        }

    async def _tool_security_check(self, args: dict[str, Any]) -> dict[str, Any]:
        url = self._extraer_url(args)
        if not url:
            return {"ok": False, "error": "Falta la URL a auditar"}
        try:
            texto = await asyncio.to_thread(security_header_check_tool, url)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"Fallo auditando: {exc!s}"}
        return {"ok": True, "result": texto}

    async def _tool_list_prospects(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            limit = int(args.get("limit", 10))
        except (TypeError, ValueError):
            limit = 10
        return [item.to_dict() for item in self.memory.list_prospects(limit=limit)]

    async def _tool_register_prospect(self, args: dict[str, Any]) -> dict[str, Any]:
        business_name = str(args.get("business_name", "")).strip()
        phone = str(args.get("phone", "")).strip()
        if not business_name or not phone:
            raise ValueError("business_name y phone son obligatorios")
        prospect = self.memory.register_prospect(
            business_name=business_name,
            phone=phone,
            contact_name=args.get("contact_name"),
            email=args.get("email"),
            sector=args.get("sector"),
            city=args.get("city"),
            website=args.get("website"),
            instagram=args.get("instagram"),
            source="nexus_react",
            digital_gap=args.get("digital_gap"),
            notes=args.get("notes"),
        )
        self.memory.audit(
            actor="nexus",
            action="prospect_registered",
            target_type="prospect",
            target_id=str(prospect.id),
            decision="allowed",
            details={"source": "react_tool", "opt_in": False},
        )
        return prospect.to_dict()

    async def _tool_verify_whatsapp(self, args: dict[str, Any]) -> dict[str, Any]:
        phone = str(args.get("phone", "")).strip()
        if not phone:
            raise ValueError("phone es obligatorio")
        purpose = str(args.get("purpose", "outreach"))[:80]
        decision = self.guard.authorize(phone, actor="nexus", purpose=purpose)
        return {
            "allowed": decision.allowed,
            "reason": decision.reason,
            "phone": mask_phone(decision.phone),
            "prospect_id": decision.prospect.id if decision.prospect else None,
            "business_name": (
                decision.prospect.business_name if decision.prospect else None
            ),
        }

    async def _tool_create_task(self, args: dict[str, Any]) -> dict[str, Any]:
        agent = str(args.get("agent", "")).lower()
        task_type = str(args.get("task_type", "")).strip()
        instructions = str(args.get("instructions", "")).strip()
        if not task_type or not instructions:
            raise ValueError("task_type e instructions son obligatorios")
        task_id = self.memory.create_task(
            agent=agent,
            task_type=task_type,
            payload={"instructions": instructions, "requested_by": "nexus_react"},
            prospect_phone=args.get("prospect_phone") or None,
        )
        self.memory.audit(
            actor="nexus",
            action="task_queued",
            target_type="task",
            target_id=str(task_id),
            decision="allowed",
            details={"agent": agent, "task_type": task_type},
        )
        return {"task_id": task_id, "agent": agent, "status": "pending"}

    async def _tool_list_tasks(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        status = str(args.get("status") or "").strip() or None
        limit = int(args.get("limit") or 20)
        tareas = self.memory.list_tasks(status=status, limit=limit)
        salida = []
        for t in tareas:
            result: Any = None
            try:
                result = json.loads(t.get("result_json") or "null")
            except (TypeError, ValueError):
                result = None
            salida.append(
                {
                    "id": t["id"],
                    "agent": t["agent"],
                    "task_type": t.get("task_type"),
                    "status": t["status"],
                    "created_at": t.get("created_at"),
                    "completed_at": t.get("completed_at"),
                    "error": t.get("error"),
                    "result": result,
                    "instructions": (t.get("payload_json") or "")[:200],
                }
            )
        return salida

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def _load_system_prompt(self, identity: OwnerIdentity) -> str:
        template = PROMPT_PATH.read_text(encoding="utf-8")
        return template.replace("{{IDENTITY}}", identity.prompt_block())

    @staticmethod
    def _format_prospect_line(prospect: Prospect) -> str:
        opt_in = "sí" if prospect.whatsapp_opt_in else "no"
        return (
            f"#{prospect.id} {prospect.business_name} | {mask_phone(prospect.phone_e164)} "
            f"| {prospect.status}/{prospect.stage} | opt-in: {opt_in}"
        )

    def _format_prospect_detail(self, prospect: Prospect) -> str:
        d = prospect.to_dict()
        return (
            f"#{d['id']} {d['business_name']}\n"
            f"Contacto: {d['contact_name'] or '—'}\n"
            f"Teléfono: {d['phone_e164']}\n"
            f"Email: {d['email'] or '—'}\n"
            f"Sector/ciudad: {d['sector'] or '—'} / {d['city'] or '—'}\n"
            f"Web/Instagram: {d['website'] or '—'} / {d['instagram'] or '—'}\n"
            f"Estatus: {d['status']} | Etapa: {d['stage']}\n"
            f"Brecha digital: {d['digital_gap'] or '—'}\n"
            f"Opt-in WhatsApp: {'sí' if d['whatsapp_opt_in'] else 'no'} "
            f"({d['consent_source'] or 'sin fuente'})\n"
            f"No contactar: {'sí' if d['do_not_contact'] else 'no'}\n"
            f"Notas: {d['notes'] or '—'}"
        )


# ----------------------------------------------------------------------
# Punto de entrada
# ----------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NEXUS — Axioma Swarm")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cli", action="store_true", help="Forzar consola local")
    mode.add_argument("--telegram", action="store_true", help="Forzar bot de Telegram")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Inicializar, comprobar salud y salir",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    configure_logging(settings)
    nexus = NexusCore(settings)

    try:
        nexus.initialize()
    except Exception:
        logger.exception("No se pudo inicializar NEXUS")
        return 1

    if args.check:
        print(json.dumps(nexus.memory.database.ping(), ensure_ascii=False))
        print(nexus.status_text())
        return 0

    if args.telegram:
        if not settings.telegram_ready:
            logger.error(
                "Telegram no configurado: faltan TELEGRAM_BOT_TOKEN y OWNER_TELEGRAM_ID"
            )
            return 2
        from channels.telegram_bot import TelegramChannel

        try:
            TelegramChannel(nexus, settings).run()
        except Exception:
            logger.exception("El canal de Telegram se detuvo por un error")
            return 1
        return 0

    if args.cli or not settings.telegram_ready:
        if not sys.stdin.isatty() and not args.cli:
            logger.error(
                "Sin Telegram configurado y sin TTY. Usa --cli o configura Telegram."
            )
            return 2
        from channels.cli import CLIChannel

        try:
            asyncio.run(CLIChannel(nexus).run())
        except KeyboardInterrupt:
            print("\nNEXUS apagado.")
        return 0

    from channels.telegram_bot import TelegramChannel

    try:
        TelegramChannel(nexus, settings).run()
    except Exception:
        logger.exception("El canal de Telegram se detuvo por un error")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

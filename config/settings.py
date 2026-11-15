"""Configuración tipada del enjambre."""

from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[1]

CLOUD_LLM_BASE_URL_DEFAULT = "https://openrouter.ai/api/v1"
CLOUD_LLM_MODEL_DEFAULT = "anthropic/claude-3.5-sonnet"
LOCAL_LLM_BASE_URL_DEFAULT = "http://127.0.0.1:11434/v1"
LOCAL_LLM_MODEL_DEFAULT = "qwen2.5-coder:7b"


class Settings(BaseSettings):
    """Variables de entorno con valores seguros por defecto.

    El archivo .env se lee desde la raíz del proyecto. Las variables reales
    del sistema siempre tienen prioridad sobre .env.
    """

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Axioma Swarm"
    environment: str = "local"
    log_level: str = "INFO"
    database_path: Path = BASE_DIR / "data" / "axioma.db"

    # Identidad. Es la fuente inicial; luego vive en SQLite (owner_profile).
    owner_full_name: str = "Alexander Omaña"
    owner_role: str = (
        "CTO en Axioma-EMET Holding (DIPIA) / Estudiante de Ingeniería en la UNIMET"
    )
    owner_company: str = "Axioma-EMET Holding (DIPIA)"
    owner_location: str = "Caracas, Venezuela"
    owner_email: str = ""
    owner_phone: str = ""
    owner_website: str = ""
    owner_bio: str = (
        "Especialista en IA, visión computacional (YOLOv8) y desarrollo web "
        "(React, Supabase, Python). CTO en Axioma-EMET Holding (proyecto DIPIA)."
    )
    owner_skills: str = (
        "IA, visión computacional, YOLOv8, React, Supabase, Python, "
        "desarrollo web, ciberseguridad"
    )
    owner_services: str = (
        "desarrollo web, auditorías de ciberseguridad, integraciones de IA"
    )

    # Canal de mando. Sin ambos valores, el bot de Telegram no arranca.
    telegram_bot_token: SecretStr | None = None
    owner_telegram_id: int | None = None

    # --- Arquitectura híbrida de LLM ---
    # NEXUS (orquestador, ReAct y contexto amplio): modelo en la nube.
    cloud_llm_api_key: SecretStr | None = None
    cloud_llm_base_url: str = CLOUD_LLM_BASE_URL_DEFAULT
    cloud_llm_model: str = CLOUD_LLM_MODEL_DEFAULT

    # Modelo local para los resúmenes de LUMIN (auditoría de webs).
    lumin_llm_model: str = "llama3.1:latest"

    # Directorio donde LUMIERE-VIDEO guarda los HTML animados.
    # En Docker se monta como bind a ./exports del host.
    video_export_dir: str = "/app/exports/videos"

    # Quién razona NEXUS: "cloud" (OpenRouter) o "local" (Ollama del host).
    # "local" es el bypass cuando el tier gratis de OpenRouter se satura.
    nexus_llm_provider: str = "cloud"

    # Agentes obreros (scraping, pentesting, redacción): Ollama local.
    local_llm_base_url: str = LOCAL_LLM_BASE_URL_DEFAULT
    local_llm_model: str = LOCAL_LLM_MODEL_DEFAULT
    # Ollama no exige clave; se admite por si el servidor local la pide.
    local_llm_api_key: SecretStr | None = None

    # Variables antiguas (Fase 1). Se migran solas a la configuración cloud
    # para que un .env existente siga funcionando sin edits manuales.
    llm_api_key: SecretStr | None = None
    llm_base_url: str = ""
    llm_model: str = ""

    llm_timeout_seconds: float = 120.0
    llm_max_tokens: int = 1200

    # Fase 1: WhatsApp deshabilitado. HERMES lo activará con su proveedor.
    whatsapp_provider: str = "disabled"
    whatsapp_api_url: str = ""
    whatsapp_api_token: SecretStr | None = None

    # En Fase 1 se mantiene en true: ninguna accion de outreach real.
    dry_run: bool = True

    @field_validator("database_path", mode="before")
    @classmethod
    def resolve_database_path(cls, value: object) -> Path:
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = BASE_DIR / path
        return path.resolve()

    @field_validator("cloud_llm_base_url", "local_llm_base_url", mode="before")
    @classmethod
    def normalize_base_url(cls, value: object) -> str:
        return str(value or "").strip().rstrip("/")

    @field_validator("cloud_llm_model", "local_llm_model", mode="before")
    @classmethod
    def normalize_model(cls, value: object) -> str:
        return str(value or "").strip()

    @model_validator(mode="after")
    def migrate_legacy_llm(self) -> Settings:
        """Un .env de Fase 1 (LLM_*) sigue alimentando el cliente cloud."""
        if self.cloud_llm_api_key is None and self.llm_api_key is not None:
            self.cloud_llm_api_key = self.llm_api_key
        legacy_url = self.llm_base_url.strip()
        if legacy_url and self.cloud_llm_base_url == CLOUD_LLM_BASE_URL_DEFAULT:
            self.cloud_llm_base_url = legacy_url.rstrip("/")
        legacy_model = self.llm_model.strip()
        if legacy_model and self.cloud_llm_model == CLOUD_LLM_MODEL_DEFAULT:
            self.cloud_llm_model = legacy_model
        return self

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        level = value.upper().strip()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(f"LOG_LEVEL inválido: {value}")
        return level

    @property
    def owner_skills_list(self) -> tuple[str, ...]:
        return tuple(
            item.strip() for item in self.owner_skills.split(",") if item.strip()
        )

    @property
    def owner_services_list(self) -> tuple[str, ...]:
        return tuple(
            item.strip() for item in self.owner_services.split(",") if item.strip()
        )

    @property
    def telegram_ready(self) -> bool:
        return bool(
            self.telegram_bot_token
            and self.telegram_bot_token.get_secret_value()
            and self.owner_telegram_id
        )

    @property
    def cloud_llm_ready(self) -> bool:
        return bool(
            self.cloud_llm_api_key and self.cloud_llm_api_key.get_secret_value()
        )

    @property
    def local_llm_ready(self) -> bool:
        return bool(self.local_llm_base_url and self.local_llm_model)

    @property
    def llm_ready(self) -> bool:
        """Compatibilidad: indica si el orquestador (cloud) puede razonar."""
        return self.cloud_llm_ready

"""Clientes LLM compatibles con OpenAI para la arquitectura híbrida.

Dos destinos, dos responsabilidades:

- ``LLMClient.cloud(settings)``: NEXUS (orquestador y ReAct) en la nube,
  por defecto OpenRouter con Claude 3.5 Sonnet.
- ``LLMClient.local(settings)``: agentes obreros (ARGO, LUMIN, THEMIS,
  LUMIERE, HERMES) contra Ollama en el puerto 11434.

Ambos comparten el mismo protocolo, así que el mismo cliente sirve para
cualquier endpoint compatible con ``/chat/completions``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import SecretStr

from config.settings import Settings

logger = logging.getLogger(__name__)

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _reescribir_loopback(base_url: str) -> str:
    """Dentro de Docker, 127.0.0.1 es el contenedor, no el host."""
    partes = urlsplit(base_url)
    if partes.hostname not in LOOPBACK:
        return base_url
    netloc = "host.docker.internal"
    if partes.port:
        netloc += f":{partes.port}"
    return urlunsplit((partes.scheme, netloc, partes.path, partes.query, partes.fragment))


def _base_url_local(base_url: str) -> str:
    if Path("/.dockerenv").exists():
        return _reescribir_loopback(base_url)
    return base_url


class LLMError(RuntimeError):
    pass


class LLMClient:
    """Cliente para un endpoint compatible con la API de OpenAI."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr | str | None = None,
        timeout_seconds: float = 120.0,
        max_tokens: int = 1200,
        name: str = "llm",
        requires_key: bool = True,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.model = (model or "").strip()
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.max_tokens = max_tokens
        self.name = name
        self.requires_key = requires_key

    # ------------------------------------------------------------------
    # Constructores de la arquitectura híbrida
    # ------------------------------------------------------------------
    @classmethod
    def cloud(cls, settings: Settings) -> LLMClient:
        """Cliente de NEXUS: razonamiento complejo en la nube."""
        return cls(
            base_url=settings.cloud_llm_base_url,
            model=settings.cloud_llm_model,
            api_key=settings.cloud_llm_api_key,
            timeout_seconds=settings.llm_timeout_seconds,
            max_tokens=settings.llm_max_tokens,
            name="nube",
            requires_key=True,
        )

    @classmethod
    def local(cls, settings: Settings, *, model: str | None = None) -> LLMClient:
        """Cliente de los agentes obreros: Ollama en la máquina local.

        Si corre dentro de Docker, ``127.0.0.1`` se reescribe a
        ``host.docker.internal`` para alcanzar el Ollama del host.
        """
        return cls(
            base_url=_base_url_local(settings.local_llm_base_url),
            model=model or settings.local_llm_model,
            api_key=settings.local_llm_api_key,
            timeout_seconds=settings.llm_timeout_seconds,
            max_tokens=settings.llm_max_tokens,
            name="local",
            requires_key=False,
        )

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    @property
    def api_key_value(self) -> str | None:
        if self.api_key is None:
            return None
        if isinstance(self.api_key, SecretStr):
            return self.api_key.get_secret_value() or None
        return str(self.api_key) or None

    @property
    def enabled(self) -> bool:
        if not self.base_url or not self.model:
            return False
        return bool(self.api_key_value) or not self.requires_key

    def describe(self) -> str:
        if not self.enabled:
            return f"{self.name}: no configurado"
        return f"{self.name}: {self.model} @ {self.base_url}"

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            # OpenRouter usa esta cabecera para atribuir el consumo.
            "X-Title": "Axioma Swarm",
        }
        clave = self.api_key_value
        if clave:
            headers["Authorization"] = f"Bearer {clave}"
        return headers

    # ------------------------------------------------------------------
    # Llamada
    # ------------------------------------------------------------------
    async def complete(
        self,
        *,
        system: str,
        messages: Sequence[dict[str, str]],
        temperature: float = 0.1,
    ) -> str:
        if not self.enabled:
            if self.requires_key and not self.api_key_value:
                raise LLMError(
                    f"LLM {self.name} no configurado: falta la API key "
                    "(CLOUD_LLM_API_KEY para la nube)."
                )
            raise LLMError(
                f"LLM {self.name} no configurado: revisa "
                "LOCAL_LLM_BASE_URL / LOCAL_LLM_MODEL."
            )

        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "temperature": temperature,
            "max_tokens": self.max_tokens,
        }

        last_error: Exception | None = None
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds
                ) as client:
                    response = await client.post(
                        url, headers=self._headers(), json=payload
                    )
                if response.status_code in (429, 500, 502, 503, 504):
                    raise LLMError(
                        f"Proveedor LLM ({self.name}) temporalmente no disponible "
                        f"({response.status_code})"
                    )
                if response.status_code >= 400:
                    body = response.text[:400]
                    raise LLMError(
                        f"Error del proveedor LLM ({self.name}) "
                        f"{response.status_code}: {body}"
                    )
                data = response.json()
                eleccion = data["choices"][0]
                content = eleccion["message"]["content"]
                if not isinstance(content, str) or not content.strip():
                    if eleccion.get("finish_reason") == "length":
                        raise LLMError(
                            f"El LLM ({self.name}) agotó LLM_MAX_TOKENS razonando "
                            "antes de responder; súbelo (por ejemplo a 2000)."
                        )
                    raise LLMError(
                        f"El LLM ({self.name}) devolvió una respuesta vacía"
                    )
                return content.strip()
            except (httpx.HTTPError, KeyError, json.JSONDecodeError, LLMError) as exc:
                last_error = exc
                if attempt < 2:
                    await asyncio.sleep(2**attempt)
                    logger.warning(
                        "Reintento LLM %s (%s) %s/3: %s",
                        self.name,
                        self.model,
                        attempt + 1,
                        exc,
                    )
        raise LLMError(
            f"No se pudo obtener respuesta del LLM ({self.name}): {last_error}"
        )

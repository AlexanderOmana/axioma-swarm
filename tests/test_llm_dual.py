"""Pruebas de la arquitectura híbrida: nube para NEXUS, local para obreros."""

from __future__ import annotations

import asyncio
from typing import ClassVar

import pytest

from agents.nexus_core import NexusCore
from config.settings import Settings
from core.llm import LLMClient, LLMError, _reescribir_loopback

LEGACY = (
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "CLOUD_LLM_API_KEY",
    "CLOUD_LLM_BASE_URL",
    "CLOUD_LLM_MODEL",
    "LOCAL_LLM_BASE_URL",
    "LOCAL_LLM_MODEL",
    "LOCAL_LLM_API_KEY",
)


def _settings(tmp_path, **kwargs) -> Settings:
    return Settings(_env_file=None, database_path=tmp_path / "nexus.db", **kwargs)


def test_valores_por_defecto_hibridos(tmp_path, monkeypatch) -> None:
    for variable in LEGACY:
        monkeypatch.delenv(variable, raising=False)
    settings = _settings(tmp_path)

    assert settings.cloud_llm_base_url == "https://openrouter.ai/api/v1"
    assert settings.cloud_llm_model == "anthropic/claude-3.5-sonnet"
    assert settings.local_llm_base_url == "http://127.0.0.1:11434/v1"
    assert settings.local_llm_model == "qwen2.5-coder:7b"
    assert settings.cloud_llm_ready is False
    assert settings.local_llm_ready is True
    assert settings.llm_ready is False


def test_migra_variables_legadas(tmp_path) -> None:
    settings = _settings(
        tmp_path,
        llm_api_key="clave-vieja",
        llm_base_url="http://127.0.0.1:3001/v1",
        llm_model="claude-sonnet-4-5",
    )

    assert settings.cloud_llm_api_key is not None
    assert settings.cloud_llm_api_key.get_secret_value() == "clave-vieja"
    assert settings.cloud_llm_base_url == "http://127.0.0.1:3001/v1"
    assert settings.cloud_llm_model == "claude-sonnet-4-5"
    assert settings.llm_ready is True


def test_lee_variables_de_entorno_nuevas(tmp_path, monkeypatch) -> None:
    for variable in LEGACY:
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("CLOUD_LLM_API_KEY", "openrouter-key")
    monkeypatch.setenv("CLOUD_LLM_MODEL", "anthropic/claude-3.5-sonnet")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "llama3.1")

    settings = _settings(tmp_path)

    assert settings.cloud_llm_api_key is not None
    assert settings.cloud_llm_api_key.get_secret_value() == "openrouter-key"
    assert settings.cloud_llm_model == "anthropic/claude-3.5-sonnet"
    assert settings.local_llm_model == "llama3.1"


def test_loopback_se_reescribe_para_docker() -> None:
    assert (
        _reescribir_loopback("http://127.0.0.1:11434/v1")
        == "http://host.docker.internal:11434/v1"
    )
    assert (
        _reescribir_loopback("http://localhost:11434/v1")
        == "http://host.docker.internal:11434/v1"
    )
    assert (
        _reescribir_loopback("http://172.17.0.1:11434/v1")
        == "http://172.17.0.1:11434/v1"
    )


class _FakeResponse:
    status_code = 200
    text = ""

    def json(self) -> dict:
        return {"choices": [{"message": {"content": "respuesta del modelo"}}]}


class _FakeResponseSinTokens:
    status_code = 200
    text = ""

    def json(self) -> dict:
        return {
            "choices": [
                {
                    "message": {"content": None, "reasoning": "pensando..."},
                    "finish_reason": "length",
                }
            ]
        }


class _FakeAsyncClient:
    ultima: ClassVar[dict] = {}

    def __init__(self, **_kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def post(self, url, headers=None, json=None):
        _FakeAsyncClient.ultima = {"url": url, "headers": headers, "json": json}
        return _FakeResponse()


def test_cliente_nube_envia_clave_y_modelo(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("core.llm.httpx.AsyncClient", _FakeAsyncClient)
    settings = _settings(
        tmp_path,
        cloud_llm_api_key="openrouter-key",
        cloud_llm_base_url="https://openrouter.ai/api/v1",
        cloud_llm_model="anthropic/claude-3.5-sonnet",
    )
    cliente = LLMClient.cloud(settings)

    salida = asyncio.run(
        cliente.complete(
            system="eres nexus",
            messages=[{"role": "user", "content": "hola"}],
        )
    )

    assert salida == "respuesta del modelo"
    assert _FakeAsyncClient.ultima["url"] == (
        "https://openrouter.ai/api/v1/chat/completions"
    )
    assert _FakeAsyncClient.ultima["headers"]["Authorization"] == "Bearer openrouter-key"
    assert _FakeAsyncClient.ultima["json"]["model"] == "anthropic/claude-3.5-sonnet"
    assert _FakeAsyncClient.ultima["json"]["messages"][0] == {
        "role": "system",
        "content": "eres nexus",
    }


def test_cliente_local_funciona_sin_clave(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("core.llm.httpx.AsyncClient", _FakeAsyncClient)
    settings = _settings(tmp_path, local_llm_model="deepseek-coder:6.7b")
    cliente = LLMClient.local(settings)

    assert cliente.enabled is True
    assert cliente.name == "local"

    asyncio.run(cliente.complete(system="obrero", messages=[]))

    assert "Authorization" not in _FakeAsyncClient.ultima["headers"]
    assert _FakeAsyncClient.ultima["json"]["model"] == "deepseek-coder:6.7b"
    assert _FakeAsyncClient.ultima["url"].endswith("/chat/completions")


def test_nexus_inyecta_cliente_cloud_en_react(tmp_path) -> None:
    settings = _settings(tmp_path, cloud_llm_api_key="openrouter-key")
    nexus = NexusCore(settings)

    assert nexus.llm.name == "nube"
    assert nexus.engine.llm is nexus.llm
    assert nexus.local_llm.name == "local"
    assert nexus.local_llm.model == settings.local_llm_model


def test_error_claro_si_agota_los_tokens(tmp_path, monkeypatch) -> None:
    class ClienteSinTokens(_FakeAsyncClient):
        async def post(self, url, headers=None, json=None):
            return _FakeResponseSinTokens()

    async def dormir_sin_esperar(_segundos: float) -> None:
        return None

    monkeypatch.setattr("core.llm.httpx.AsyncClient", ClienteSinTokens)
    monkeypatch.setattr("core.llm.asyncio.sleep", dormir_sin_esperar)
    settings = _settings(tmp_path, cloud_llm_api_key="clave")

    with pytest.raises(LLMError, match="LLM_MAX_TOKENS"):
        asyncio.run(
            LLMClient.cloud(settings).complete(system="s", messages=[])
        )

from __future__ import annotations

import asyncio
import json
from typing import ClassVar
from unittest.mock import patch

from core.react import ReActEngine, ToolSpec


class FakeClient:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, headers=None):
        return FakeResponse()


class FakeResponse:
    status_code = 200
    text = (
        "<html><head><title>Pagina Ejemplo</title></head><body>"
        "<a href='https://ejemplo.com/contacto'>Contacto</a>"
        "<a href='https://ejemplo.com/servicios'>Servicios</a>"
        "<p>Texto de la pagina.</p>"
        "</body></html>"
    )
    headers: ClassVar[dict] = {}


def test_web_reader_extrae_enlaces() -> None:
    from core.skills.nexus_advanced import web_reader_tool

    with patch("core.skills.nexus_advanced.httpx.Client", return_value=FakeClient()):
        out = web_reader_tool("https://ejemplo.com/", "original")
    assert "Enlaces:" in out
    assert "https://ejemplo.com/contacto" in out
    assert "https://ejemplo.com/servicios" in out
    assert "Pagina Ejemplo" in out
    assert "Texto de la pagina" in out


def test_web_reader_traduce_al_espanol() -> None:
    from core.skills import nexus_advanced

    def traducir(texto: str, idioma: str = "es") -> str:
        assert idioma == "es"
        return texto.replace("Pagina Ejemplo", "Página de ejemplo")

    with (
        patch("core.skills.nexus_advanced.httpx.Client", return_value=FakeClient()),
        patch.object(nexus_advanced, "_traducir_texto", side_effect=traducir),
    ):
        out = nexus_advanced.web_reader_tool("https://ejemplo.com/")
    assert "Página de ejemplo" in out


def test_web_reader_modo_original_no_traduce() -> None:
    from core.skills import nexus_advanced

    def fallar(*_args, **_kwargs):  # pragma: no cover - debe no ejecutarse
        raise AssertionError("no debió traducirse")

    with (
        patch("core.skills.nexus_advanced.httpx.Client", return_value=FakeClient()),
        patch.object(nexus_advanced, "_traducir_texto", side_effect=fallar),
    ):
        out = nexus_advanced.web_reader_tool("https://ejemplo.com/", "original")
    assert "Pagina Ejemplo" in out


def test_marcas_no_se_traducen() -> None:
    from core.skills import nexus_advanced

    enmascarado, marcas = nexus_advanced._enmascarar_marcas(
        "Python, GitHub, PyPI y Mastodon"
    )
    assert "Python" not in enmascarado
    assert "GitHub" not in enmascarado
    assert nexus_advanced._desenmascarar_marcas(enmascarado, marcas) == (
        "Python, GitHub, PyPI y Mastodon"
    )


def test_normalizar_idioma() -> None:
    from core.skills import nexus_advanced as n

    assert n._normalizar_idioma("es") == "es"
    assert n._normalizar_idioma("EN") == "en"
    assert n._normalizar_idioma("original") is None
    assert n._normalizar_idioma("") is None
    assert n._normalizar_idioma("/web") == "es"


def test_leer_web_registrado(tmp_path) -> None:
    from agents.nexus_core import NexusCore
    from config.settings import Settings

    settings = Settings(_env_file=None, database_path=tmp_path / "nexus.db")
    nexus = NexusCore(settings)
    nombres = {tool.name for tool in nexus.tools}
    assert "leer_web" in nombres


class FakeLLM:
    def __init__(self, responses: list[str]) -> None:
        self.responses = responses
        self.calls = 0

    async def complete(self, *, system: str, messages, temperature: float = 0.1) -> str:
        assert "HERRAMIENTAS DISPONIBLES" in system
        response = self.responses[self.calls]
        self.calls += 1
        return response


def test_react_executes_tool_and_finishes() -> None:
    seen: list[dict] = []

    async def handler(args: dict) -> dict:
        seen.append(args)
        return {"status": "ok"}

    first = json.dumps(
        {
            "thought": "consultar estado",
            "action": "estado_sistema",
            "action_input": {"verbose": True},
        }
    )
    second = json.dumps({"thought": "listo", "final_answer": "Todo operativo"})
    engine = ReActEngine(FakeLLM([first, second]))  # type: ignore[arg-type]

    result = asyncio.run(
        engine.run(
            user_message="¿Cómo está el sistema?",
            system_prompt="Eres NEXUS.",
            tools=[
                ToolSpec(
                    name="estado_sistema",
                    description="Estado",
                    input_schema={"type": "object"},
                    handler=handler,
                )
            ],
        )
    )
    assert result.answer == "Todo operativo"
    assert result.steps == 2
    assert result.tools_used == ("estado_sistema",)
    assert seen == [{"verbose": True}]


def test_react_tool_error_is_observed_then_answers() -> None:
    async def failing_handler(args: dict) -> dict:
        raise RuntimeError("fallo controlado")

    first = json.dumps({"thought": "probar", "action": "fallar", "action_input": {}})
    second = json.dumps({"thought": "recuperado", "final_answer": "Hubo un fallo"})
    engine = ReActEngine(FakeLLM([first, second]))  # type: ignore[arg-type]

    result = asyncio.run(
        engine.run(
            user_message="prueba",
            system_prompt="Eres NEXUS.",
            tools=[
                ToolSpec(
                    name="fallar",
                    description="Falla",
                    input_schema={"type": "object"},
                    handler=failing_handler,
                )
            ],
        )
    )
    assert result.answer == "Hubo un fallo"
    assert result.tools_used == ("fallar",)


def test_handler_leer_web_acepta_dict_y_devuelve_observacion(tmp_path) -> None:
    from agents import nexus_core

    settings = nexus_core.Settings(_env_file=None, database_path=tmp_path / "n.db")
    nexus = nexus_core.NexusCore(settings)
    nexus.initialize()

    with patch.object(nexus_core, "web_reader_tool", return_value="DATOS DE LA WEB") as spy:
        out = asyncio.run(nexus._tool_read_web({"url": "https://ejemplo.com"}))
        out_anidado = asyncio.run(
            nexus._tool_read_web({"url": {"url": "https://ejemplo.com"}})
        )

    assert out["ok"] is True
    assert "DATOS DE LA WEB" in out["result"]
    assert out_anidado["ok"] is True
    assert spy.call_count == 2


def test_handler_leer_web_sin_url_no_lanza(tmp_path) -> None:
    from agents.nexus_core import NexusCore
    from config.settings import Settings

    nexus = NexusCore(
        Settings(_env_file=None, database_path=tmp_path / "n.db")
    )
    out = asyncio.run(nexus._tool_read_web({}))
    assert out["ok"] is False
    assert "Falta la URL" in out["error"]


def test_react_usa_leer_web_sin_error_de_serializacion(tmp_path) -> None:
    """Regresión: leer_web debe devolver texto y el motor debe seguir vivo."""
    from agents import nexus_core
    from core.react import ReActEngine

    settings = nexus_core.Settings(_env_file=None, database_path=tmp_path / "n.db")
    nexus = nexus_core.NexusCore(settings)
    nexus.initialize()

    primera = json.dumps(
        {
            "thought": "necesito leer la web",
            "action": "leer_web",
            "action_input": {"url": "https://ejemplo.com"},
        }
    )
    segunda = json.dumps({"thought": "ya tengo los datos", "final_answer": "Leída"})
    nexus.engine = ReActEngine(FakeLLM([primera, segunda]))  # type: ignore[arg-type]

    with patch.object(nexus_core, "web_reader_tool", return_value="DATOS DE LA WEB"):
        respuesta = asyncio.run(nexus._run_react("lee https://ejemplo.com", []))

    assert respuesta == "Leída"

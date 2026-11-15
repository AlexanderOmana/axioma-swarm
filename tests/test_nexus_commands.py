from __future__ import annotations

import asyncio
from pathlib import Path

from agents.nexus_core import NexusCore
from config.settings import Settings


def build_nexus(tmp_path: Path) -> NexusCore:
    settings = Settings(
        _env_file=None,
        database_path=tmp_path / "nexus.db",
        owner_full_name="Alexander Omaña",
        owner_phone="+584140000000",
        llm_api_key=None,
        telegram_bot_token=None,
        owner_telegram_id=None,
    )
    nexus = NexusCore(settings)
    nexus.initialize()
    return nexus


def test_commands_and_guard(tmp_path: Path) -> None:
    nexus = build_nexus(tmp_path)

    answer = asyncio.run(nexus.handle_owner_message("/estado", channel="cli"))
    assert "NEXUS operativo" in answer

    nexus.memory.register_prospect(
        business_name="Negocio Demo",
        phone="+584120000001",
        source="test",
    )
    blocked = asyncio.run(
        nexus.handle_owner_message("/verificar +584120000001", channel="cli")
    )
    assert "BLOQUEADO" in blocked
    assert "no_opt_in" in blocked

    authorized = asyncio.run(
        nexus.handle_owner_message("/autorizar +584120000001", channel="cli")
    )
    assert "Opt-in registrado" in authorized
    allowed = asyncio.run(
        nexus.handle_owner_message("/verificar +584120000001", channel="cli")
    )
    assert "AUTORIZADO" in allowed

    missing_arg = asyncio.run(nexus.handle_owner_message("/verificar", channel="cli"))
    assert "Falta el teléfono" in missing_arg


def test_queue_task(tmp_path: Path) -> None:
    nexus = build_nexus(tmp_path)
    answer = asyncio.run(
        nexus.handle_owner_message(
            "/tarea lumin Revisar SSL de example.com", channel="cli"
        )
    )
    assert "Tarea #" in answer
    tasks = nexus.memory.list_tasks(status="pending")
    assert tasks[0]["agent"] == "lumin"


def test_tarea_argo_se_encola_y_el_worker_la_ejecuta(tmp_path: Path) -> None:
    """Todos los agentes se encolan; el worker los drena (~90s)."""
    nexus = build_nexus(tmp_path)

    class FakeArgo:
        def process_pending(self, *, limit: int = 3) -> list[str]:
            return ["ARGO resumen del worker"]

    nexus._argo = FakeArgo()
    answer = asyncio.run(
        nexus.handle_owner_message(
            "/tarea argo dentistas en caracas", channel="cli"
        )
    )
    assert "Tarea #" in answer
    assert "worker" in answer.lower()
    tasks = nexus.memory.list_tasks()
    assert tasks[0]["agent"] == "argo"


def test_web_command_funciona_sin_llm(tmp_path: Path, monkeypatch) -> None:
    nexus = build_nexus(tmp_path)
    assert nexus.llm.enabled is False
    monkeypatch.setattr(
        "agents.nexus_core.web_reader_tool",
        lambda url, idioma="es": f"DATOS DE LA WEB: {url}",
    )
    answer = asyncio.run(
        nexus.handle_owner_message("/web https://example.com", channel="cli")
    )
    assert "DATOS DE LA WEB: https://example.com" in answer


def test_web_command_pasa_idioma(tmp_path: Path, monkeypatch) -> None:
    nexus = build_nexus(tmp_path)
    recibidos: list[str] = []

    def falso(url: str, idioma: str = "es") -> str:
        recibidos.append(idioma)
        return f"DATOS: {url}"

    monkeypatch.setattr("agents.nexus_core.web_reader_tool", falso)
    asyncio.run(nexus.handle_owner_message("/web https://example.com", channel="cli"))
    asyncio.run(
        nexus.handle_owner_message("/web https://example.com original", channel="cli")
    )
    assert recibidos == ["es", "original"]


def test_web_command_idioma_invalido_usa_espanol(tmp_path: Path, monkeypatch) -> None:
    """Pegar varios comandos juntos no debe romper la traducción."""
    nexus = build_nexus(tmp_path)
    recibidos: list[str] = []

    def falso(url: str, idioma: str = "es") -> str:
        recibidos.append(idioma)
        return f"DATOS: {url}"

    monkeypatch.setattr("agents.nexus_core.web_reader_tool", falso)
    asyncio.run(
        nexus.handle_owner_message(
            "/web https://example.com /web https://github.com", channel="cli"
        )
    )
    assert recibidos == ["es"]


def test_varios_comandos_en_un_solo_mensaje(tmp_path: Path, monkeypatch) -> None:
    nexus = build_nexus(tmp_path)
    monkeypatch.setattr(
        "agents.nexus_core.web_reader_tool",
        lambda url, idioma="es": f"LEIDO: {url} [{idioma}]",
    )
    monkeypatch.setattr(
        "agents.nexus_core.security_header_check_tool",
        lambda url: f"CABECERAS DE SEGURIDAD: {url}",
    )

    answer = asyncio.run(
        nexus.handle_owner_message(
            "/web https://example.com\n"
            "/web https://github.com original\n"
            "/seguridad https://example.com",
            channel="cli",
        )
    )
    assert "LEIDO: https://example.com [es]" in answer
    assert "LEIDO: https://github.com [original]" in answer
    assert "CABECERAS DE SEGURIDAD" in answer


def test_web_command_sin_url(tmp_path: Path) -> None:
    nexus = build_nexus(tmp_path)
    answer = asyncio.run(nexus.handle_owner_message("/web", channel="cli"))
    assert "Uso: /web" in answer


def test_fallback_lee_web_si_el_llm_falla(tmp_path: Path, monkeypatch) -> None:
    from core.llm import LLMError

    settings = Settings(
        _env_file=None,
        database_path=tmp_path / "nexus.db",
        llm_api_key="clave-de-prueba",
        llm_base_url="http://127.0.0.1:1/v1",
    )
    nexus = NexusCore(settings)
    nexus.initialize()

    async def fallar(_prompt, _history):
        raise LLMError("proveedor caído")

    monkeypatch.setattr(nexus, "_run_react", fallar)
    monkeypatch.setattr(
        "agents.nexus_core.web_reader_tool",
        lambda url, idioma="es": f"DATOS LEIDOS DE {url}",
    )

    answer = asyncio.run(
        nexus.handle_owner_message("mira esta web https://example.com, dime qué hay", channel="cli")
    )
    assert "Datos" in answer or "DATOS LEIDOS DE https://example.com" in answer


def test_extraer_url_limpia_puntuacion() -> None:
    assert (
        NexusCore._extraer_url_del_texto("entra a https://example.com, por favor.")
        == "https://example.com"
    )
    assert NexusCore._extraer_url_del_texto("sin enlaces aquí") == ""


def test_chunks_de_telegram_respetan_el_limite() -> None:
    from channels.telegram_bot import MAX_MESSAGE_LENGTH, TelegramChannel

    lineas = [f"Linea {i} con una url https://ejemplo.com/pagina/{i}" for i in range(400)]
    texto = "\n".join(lineas)
    trozos = TelegramChannel._chunks(texto)

    assert all(len(trozo) <= MAX_MESSAGE_LENGTH for trozo in trozos)
    assert "\n".join(trozos).replace("\n", "") == texto.replace("\n", "")
    assert all("https://ejemplo.com/pagina/" in trozo for trozo in trozos)

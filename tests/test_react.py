from __future__ import annotations

from core.react import ReActEngine


def test_parse_plain_json() -> None:
    parsed = ReActEngine._parse('{"thought":"x","final_answer":"ok"}')
    assert parsed is not None
    assert parsed["final_answer"] == "ok"


def test_parse_fenced_json() -> None:
    raw = '```json\n{"thought":"x","action":"estado_sistema","action_input":{}}\n```'
    parsed = ReActEngine._parse(raw)
    assert parsed is not None
    assert parsed["action"] == "estado_sistema"


def test_parse_plain_text_returns_none() -> None:
    assert ReActEngine._parse("Hola, soy NEXUS") is None


def test_parse_json_con_texto_alrededor() -> None:
    raw = "Aquí está el resultado: {\"thought\":\"x\",\"final_answer\":\"ok\"} fin del mensaje."
    parsed = ReActEngine._parse(raw)
    assert parsed is not None
    assert parsed["final_answer"] == "ok"


def test_parse_llaves_anidadas() -> None:
    raw = '{"thought":"x","action_input":{"a":{"b":1}},"final_answer":"ok"}'
    parsed = ReActEngine._parse(raw)
    assert parsed is not None
    assert parsed["final_answer"] == "ok"


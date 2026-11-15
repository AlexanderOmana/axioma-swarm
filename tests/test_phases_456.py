"""Pruebas de Fases 4-6: THEMIS, LUMIERE y HERMES.

Regla común verificada: todo output nace pendiente de revisión humana
y HERMES jamás envía ni redacta para prospectos sin opt-in.
"""

from __future__ import annotations

from agents.hermes_outreach import HermesOutreach
from agents.lumiere_media import LumiereMedia
from agents.themis_legal import ThemisLegal
from core.memory import MemoryStore


# ------------------------------------------------------------------
# THEMIS — documentos con revisión humana
# ------------------------------------------------------------------
def test_themis_genera_documento_pending_review(memory: MemoryStore, prospect) -> None:
    themis = ThemisLegal(memory, llm=None)
    res = themis.generate_document(
        doc_type="propuesta",
        instructions="propuesta de tienda online para Negocio Demo",
        prospect=prospect,
    )
    assert res["doc_type"] == "propuesta"
    docs = memory.list_documents(status="pending_review")
    assert len(docs) == 1
    assert docs[0]["business_name"] == "Negocio Demo"
    assert "BORRADOR" in docs[0]["body_md"]


def test_themis_run_task_end_to_end(memory: MemoryStore, prospect) -> None:
    themis = ThemisLegal(memory, llm=None)
    task_id = memory.create_task(
        agent="themis",
        task_type="manual_request",
        payload={"instructions": "contrato para Negocio Demo"},
    )
    out = themis.run_task(task_id)
    assert "pendiente de tu revisión" in out
    task = memory.get_task(task_id)
    assert task["status"] == "done"


def test_themis_sin_prospecto_genera_otro(memory: MemoryStore) -> None:
    themis = ThemisLegal(memory, llm=None)
    res = themis.generate_document(
        doc_type="nda", instructions="NDA genérico para nuevo cliente"
    )
    assert res["doc_type"] == "nda"


# ------------------------------------------------------------------
# LUMIERE — contenido con revisión humana
# ------------------------------------------------------------------
def test_lumiere_genera_contenido_pending_review(memory: MemoryStore) -> None:
    lumiere = LumiereMedia(memory, llm=None)
    res = lumiere.generate(
        kind="post", instructions="post de producto para panadería"
    )
    assert res["kind"] == "post"
    items = memory.list_content(status="pending_review")
    assert len(items) == 1
    assert "BORRADOR" in items[0]["body"]


def test_lumiere_run_task_end_to_end(memory: MemoryStore) -> None:
    lumiere = LumiereMedia(memory, llm=None)
    task_id = memory.create_task(
        agent="lumiere",
        task_type="manual_request",
        payload={"instructions": "caption para oferta de fin de semana"},
    )
    out = lumiere.run_task(task_id)
    assert "pendiente de tu revisión" in out
    assert memory.get_task(task_id)["status"] == "done"


# ------------------------------------------------------------------
# HERMES — outreach compliant
# ------------------------------------------------------------------
def test_hermes_bloquea_sin_opt_in(memory: MemoryStore, prospect) -> None:
    hermes = HermesOutreach(memory, llm=None)
    res = hermes.draft_message(
        prospect=prospect, instructions="mensaje inicial de contacto"
    )
    assert res["status"] == "rejected"
    assert res["reason"] == "no_opt_in"
    drafts = memory.list_outreach_drafts(status="rejected")
    assert len(drafts) == 1
    assert drafts[0]["guard_decision"] == "denied:no_opt_in"


def test_hermes_redacta_con_opt_in(memory: MemoryStore, prospect) -> None:
    memory.set_whatsapp_opt_in(
        prospect.phone_e164, True, consent_source="test_consent"
    )
    hermes = HermesOutreach(memory, llm=None)
    res = hermes.draft_message(
        prospect=prospect, instructions="mensaje inicial de contacto"
    )
    assert res["status"] == "pending_approval"
    assert "Negocio Demo" in res["body"]
    drafts = memory.list_outreach_drafts(status="pending_approval")
    assert len(drafts) == 1
    assert drafts[0]["guard_decision"] == "allowed"


def test_hermes_bloquea_do_not_contact(memory: MemoryStore, prospect) -> None:
    memory.set_whatsapp_opt_in(
        prospect.phone_e164, True, consent_source="test_consent"
    )
    memory.set_prospect_status(prospect.phone_e164, "customer")
    hermes = HermesOutreach(memory, llm=None)
    res = hermes.draft_message(
        prospect=prospect, instructions="seguimiento"
    )
    assert res["status"] == "rejected"


def test_hermes_run_task_end_to_end(memory: MemoryStore, prospect) -> None:
    memory.set_whatsapp_opt_in(
        prospect.phone_e164, True, consent_source="test_consent"
    )
    hermes = HermesOutreach(memory, llm=None)
    task_id = memory.create_task(
        agent="hermes",
        task_type="manual_request",
        payload={"instructions": "mensaje para Negocio Demo"},
    )
    out = hermes.run_task(task_id)
    assert "borrador" in out
    assert memory.get_task(task_id)["status"] == "done"


def test_hermes_run_task_sin_prospecto_falla(memory: MemoryStore) -> None:
    hermes = HermesOutreach(memory, llm=None)
    task_id = memory.create_task(
        agent="hermes",
        task_type="manual_request",
        payload={"instructions": "mensaje para negocio inexistente xyz"},
    )
    out = hermes.run_task(task_id)
    assert "No encontré el prospecto" in out
    assert memory.get_task(task_id)["status"] == "failed"


# ------------------------------------------------------------------
# LUMIERE-VIDEO — reels animados (agente "video")
# ------------------------------------------------------------------
from agents.lumiere_video import LumiereVideo, _extract_json, _palette_for, _slug


def test_video_slug_y_paleta() -> None:
    assert _slug("Panadería La Crocantina — Reel") == "panaderia-la-crocantina-reel"
    assert _palette_for("video para panadería artesanal") == __import__(
        "agents.lumiere_video", fromlist=["PALETTES"]
    ).PALETTES["bakery"]


def test_video_extract_json() -> None:
    raw = 'bla {"title":"T","scenes":[{"text":"a","seconds":3}]}'
    data = _extract_json(raw)
    assert data and data["title"] == "T"
    assert _extract_json("sin json") is None


def test_video_genera_html_pending_review(memory: MemoryStore, tmp_path) -> None:
    video = LumiereVideo(memory, llm=None, export_dir=tmp_path / "videos")
    res = video.generate_video(
        instructions="reel de 15s para taquería El Taco Ardiente en Chacao"
    )
    assert (tmp_path / "videos" / f"{_slug(res['title'])}.html").exists()
    html = (tmp_path / "videos" / f"{_slug(res['title'])}.html").read_text()
    assert "data-duration" in html and "1080" in html
    items = memory.list_content(status="pending_review")
    assert any(i["kind"] == "video_guion" for i in items)


def test_video_run_task_end_to_end(memory: MemoryStore, tmp_path) -> None:
    """Las peticiones de video van por el agente 'lumiere'."""
    from agents.lumiere_media import LumiereMedia

    media = LumiereMedia(memory, llm=None)
    media._video = LumiereVideo(memory, llm=None, export_dir=tmp_path / "v")
    task_id = memory.create_task(
        agent="lumiere",
        task_type="manual_request",
        payload={"instructions": "reel para ferretería del centro"},
    )
    out = media.run_task(task_id)
    assert "LUMIERE-VIDEO generó" in out
    assert memory.get_task(task_id)["status"] == "done"

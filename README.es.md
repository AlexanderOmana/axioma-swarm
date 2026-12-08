# Axioma Swarm

Enjambre de agentes autónomos que uso para operar mi propio negocio:
prospección B2B, auditoría digital, borradores de outreach y generación de
contenido. No es una demo — es la herramienta que uso todos los días,
controlada desde un bot de Telegram.

La idea fue simple: en vez de hacer investigación repetitiva y seguimiento a
mano, cada trabajo va a un agente especializado y un coordinador (NEXUS)
decide qué sigue. Cada agente razona con un LLM, guarda memoria en SQLite y
cada acción queda registrada.

## Cómo funciona

```
Bot de Telegram (solo el propietario)
        |
      NEXUS  — coordinador. Bucle ReAct, comandos, cola de tareas,
               lectura web, auditoría de cabeceras HTTP, traducción con LLM
        |
   +----+----+--------+----------+----------+
   ARGO    LUMIN     THEMIS     LUMIERE    HERMES
 scraper  pentest    legal       media      outreach
 (activo) (Fase 3)   (Fase 4)    (Fase 5)   (Fase 6)
```

- **NEXUS** es el cerebro. Acepta comandos como `/tarea argo dentistas en
  Caracas`, lee páginas públicas, audita cabeceras HTTP y responde en
  español. Corre en la nube (OpenRouter) pero también funciona en modo
  comandos determinista sin API key.
- **ARGO** encuentra negocios locales en OpenStreetMap/Nominatim (gratis,
  sin API key), detecta su "brecha digital" (sin web, sin Instagram),
  enriquece los mejores prospectos sondeando su presencia web real y los
  clasifica con un modelo local de Ollama: tamaño, encaje con mis servicios,
  ángulo de venta.
- Los agentes obreros están diseñados para correr en un **LLM local
  (Ollama)**: el sistema no depende de APIs de pago para el trabajo pesado.
  NEXUS razona en la nube, los obreros razonan local — una arquitectura
  híbrida que elegí para mantener costos casi en cero sin perder capacidad.
- Todo está pensado para correr 24/7 en un VPS: imagen Docker, usuario
  no-root, filesystem de solo lectura, healthchecks, SQLite persistente.

## Qué me enseñó construir esto sobre el trabajo con IA

Construir este sistema me enseñó más sobre IA aplicada que cualquier curso:

- **Integrar un LLM es fácil; orquestar es lo difícil.** Conectar un chat
  completion toma un día. Decidir qué agente corre cuándo, cómo comparten
  memoria y cómo evitar que se pisen el trabajo — eso es la ingeniería real.
- **Los fallbacks deterministas importan.** Cada llamada al LLM tiene un
  respaldo sin IA. Si Ollama cae, ARGO sigue devolviendo datos de
  prospectos estructurados. Si el proveedor de nube falla, NEXUS sigue
  respondiendo comandos. Un sistema que solo funciona cuando el modelo
  coopera no es un sistema.
- **Las reglas van en código, no en prompts.** El guardián de WhatsApp
  bloquea envíos no autorizados en tres capas: restricciones de base de
  datos, una vista SQL y un auditor a nivel de aplicación — porque un
  prompt es una sugerencia, no una regla.
- **Los modelos locales alcanzan para el trabajo bruto.** El razonamiento
  pesado ocurre una vez en NEXUS; la clasificación y extracción repetitiva
  corre en un modelo local de 7B y los resultados son buenos.

## Regla de oro y defensa en profundidad

La regla de oro (nunca contactar números sin consentimiento) se implementa
en tres capas, no solo en el prompt:

1. **Base de datos:** solo existen prospectos B2B. `status='personal'`
   existe para bloquear explícitamente cualquier intento de clasificar un
   contacto personal como prospecto.
2. **Vista SQL:** `v_whatsapp_authorized` exige simultáneamente
   `status='prospect'`, `whatsapp_opt_in=1` y `do_not_contact=0`.
3. **WhatsAppGuard:** audita cada intento (permitido o denegado), rechaza
   números no registrados, el número del propietario, contactos personales,
   números sin opt-in y números con DNC.

En producción, HERMES deberá usar un **número de WhatsApp Business
dedicado**, nunca la cuenta personal del propietario.

## Stack

Python 3.12 · SQLite (WAL) · python-telegram-bot · clientes LLM compatibles
con OpenAI (nube + Ollama) · OpenStreetMap/Nominatim · Docker Compose

## Inicio rápido

```bash
sudo apt install -y python3.12-venv python3-dev build-essential
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # completa tus valores
python -m scripts.init_db
python -m scripts.seed_test_client
python -m agents.nexus_core --cli        # consola local
python -m agents.nexus_core --telegram   # bot de Telegram
```

### Telegram

1. Crea un bot con **@BotFather** y copia el token.
2. Obtén tu ID numérico con **@userinfobot**.
3. Configura `.env` de forma segura:

```bash
.venv/bin/python -m scripts.configurar_env
```

Solo se aceptan mensajes privados del `OWNER_TELEGRAM_ID`. Cualquier otro
usuario se ignora y queda auditado. El bot usa long polling; no hay que
abrir puertos.

### Arquitectura híbrida de LLM

| Rol | Dónde | Variables | Por defecto |
|---|---|---|---|
| NEXUS (orquestador + ReAct) | Nube | `CLOUD_LLM_API_KEY`, `CLOUD_LLM_BASE_URL`, `CLOUD_LLM_MODEL` | OpenRouter + `anthropic/claude-3.5-sonnet` |
| ARGO, LUMIN, THEMIS, LUMIERE, HERMES | Local | `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL` | Ollama + `qwen2.5-coder:7b` |

Ambos hablan el protocolo de OpenAI (`POST /chat/completions`).

## Docker / VPS

```bash
cp .env.example .env   # completa secretos en el VPS
docker compose build
docker compose up -d
docker compose logs -f nexus
docker compose exec nexus python -m scripts.healthcheck
```

La imagen usa Python 3.12 slim, usuario no-root (`axioma`, UID 10001),
`.env` nunca se hornea en la imagen, SQLite en volumen `axioma_data`, y
corre con `read_only`, `cap_drop: ALL`, `no-new-privileges` y healthcheck.

## Pruebas

```bash
pytest -q
ruff check .
```

Resultado actual: 57 pruebas en verde.

## Estado del proyecto

Fase 1 + ARGO implementados y probados. LUMIN, THEMIS, LUMIERE y HERMES
están en cola — cada uno sale con su propia suite de pruebas y revisión de
seguridad antes de conectar automatizaciones reales.

- **Fase 2 — ARGO:** implementado con OpenStreetMap/Nominatim.
- **Fase 3 — LUMIN:** auditoría pasiva de SSL, cabeceras y puertos.
- **Fase 4 — THEMIS:** contratos/NDA con revisión humana obligatoria.
- **Fase 5 — LUMIERE:** guiones y video; publicación con aprobación.
- **Fase 6 — HERMES:** propuestas PDF y WhatsApp Business con el guardián
  actual, opt-in y límites de frecuencia.

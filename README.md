# Axioma Swarm — Fase 1

Enjambre de agentes autónomos para prospección B2B, auditoría técnica,
propuestas y contenido. Patrón **ReAct** (Reason → Act → Observe), memoria
SQLite y diseño **Cloud-Ready** para un VPS 24/7.

> **Estado:** Fase 1 + ARGO (Fase 2). NEXUS, ARGO, identidad, memoria,
> comandos, guardián de WhatsApp y Docker están implementados y probados.
> LUMIN, THEMIS, LUMIERE y HERMES todavía **no** tienen lógica; solo existe
> su lugar en la arquitectura y la cola de tareas.

## 1. Arquitectura

```text
Axioma_Swarm/
├── agents/
│   ├── nexus_core.py           ✅ Cerebro ReAct + comandos + orquestación
│   ├── argo_scraper.py         ✅ Fase 2: OpenStreetMap/Nominatim
│   ├── lumin_pentest.py        ⏳ Fase 3
│   ├── themis_legal.py         ⏳ Fase 4
│   ├── lumiere_media.py        ⏳ Fase 5
│   └── hermes_outreach.py      ⏳ Fase 6
├── channels/
│   ├── telegram_bot.py         ✅ Canal de mando (solo propietario)
│   ├── cli.py                  ✅ Consola local
│   └── whatsapp_gateway.py     ✅ Frontera segura (sin envío real)
├── config/
│   ├── settings.py             ✅ Configuración tipada (.env)
│   └── prompts/nexus_system.md ✅ Prompt de identidad y reglas
├── core/
│   ├── database.py             ✅ SQLite WAL y esquema
│   ├── schema.sql              ✅ Tablas, índices y vista autorizada
│   ├── memory.py               ✅ Memoria de negocio y auditoría
│   ├── models.py               ✅ Identidad, prospecto, autorización
│   ├── security.py             ✅ WhatsAppGuard (regla de oro)
│   ├── react.py                ✅ Motor ReAct con herramientas
│   ├── llm.py                  ✅ Clientes LLM: nube (NEXUS) + Ollama (obreros)
│   ├── identity.py             ✅ Identidad desde entorno
│   └── logging.py              ✅ Logs a stdout para Docker
├── scripts/
│   ├── init_db.py              ✅ Crear esquema + identidad
│   ├── seed_test_client.py     ✅ Cliente de prueba + demo del guard
│   └── healthcheck.py          ✅ Healthcheck de Docker
├── tests/                      ✅ 21 pruebas
├── data/                       ← SQLite (ignorado por Git)
├── logs/                       ← reservado (ignorado por Git)
├── Dockerfile                  ✅ Imagen no-root + healthcheck
├── docker-compose.yml          ✅ Endurecido para VPS
├── requirements.txt
├── requirements-dev.txt
├── Makefile
└── .env.example
```

## 2. Los seis agentes

| # | Agente | Componente | Estado Fase 1 |
|---|--------|------------|---------------|
| 01 | NEXUS | `agents/nexus_core.py` | Operativo: memoria, ReAct, comandos, guardián |
| 02 | ARGO | `agents/argo_scraper.py` | Operativo: búsqueda en OpenStreetMap, brecha digital, `/tarea argo` ejecuta al momento |
| 03 | LUMIN | `agents/lumin_pentest.py` | Fase 3 |
| 04 | THEMIS | `agents/themis_legal.py` | Fase 4 |
| 05 | LUMIERE | `agents/lumiere_media.py` | Fase 5 |
| 06 | HERMES | `agents/hermes_outreach.py` | Fase 6 |

NEXUS ya puede encolar tareas para cualquiera de los cinco agentes:

```text
/tarea argo Buscar dentistas sin web en Caracas
```

ARGO está implementado: `/tarea argo <sector> en <ciudad>` ejecuta la
búsqueda en el momento (OpenStreetMap/Nominatim, gratis y sin API key),
registra los prospectos con su brecha digital y devuelve el resumen.
Después enriquece los 5 prospectos con mayor brecha: sonda la web real
(título, mobile, emails, Instagram) y los clasifica con el **LLM local
de Ollama** (tamaño, encaje con tus servicios, ángulo de venta y ficha).
Si Ollama está caído, ARGO sigue funcionando con datos deterministas.
También se puede drenar la cola desde CLI:

```bash
python -m agents.argo_scraper "farmacias en caracas" --limit 20
python -m agents.argo_scraper --tasks
python -m agents.argo_scraper "dentistas en caracas" --no-enrich
```

Los datos externos se tratan como no confiables: ARGO normaliza teléfonos
(VE → E.164), filtra por país cuando la ciudad no lo especifica, omite
POIs sin teléfono y nunca concede opt-in de WhatsApp.

### Skills de lectura web de NEXUS

NEXUS puede leer páginas públicas y devolver título, paleta de colores,
enlaces y texto. Funciona de dos formas:

```text
/web https://example.com              → lectura traducida al español
/web https://example.com original     → contenido en su idioma original
/seguridad https://example.com        → auditoría de cabeceras HTTP
```

La traducción usa motores públicos gratuitos (sin depender del LLM) y
protege nombres propios como Python, GitHub, PyPI o Mastodon. Si todos los
motores fallan, devuelve el texto original sin romper la lectura.

También puedes pedírselo en lenguaje natural: si el proveedor de IA falla y
el mensaje contiene una URL, NEXUS lee la página igualmente en modo
determinista.

## 3. Regla de oro y defensa en profundidad

La regla se implementa en tres capas, no solo en el prompt:

1. **Base de datos:** solo existen prospectos B2B. `status='personal'` existe
   para bloquear explícitamente cualquier intento de clasificar un contacto
   personal como prospecto.
2. **Vista SQL:** `v_whatsapp_authorized` exige simultáneamente
   `status='prospect'`, `whatsapp_opt_in=1` y `do_not_contact=0`.
3. **WhatsAppGuard:** audita cada intento (permitido o denegado), rechaza
   números no registrados, el número del propietario, contactos personales,
   números sin opt-in y números con DNC. El futuro gateway de HERMES solo
   aceptará una `AuthorizationDecision` con `allowed=True`.

En producción, HERMES deberá usar un **número de WhatsApp Business dedicado**,
nunca la cuenta personal del propietario. Así el agente no tiene acceso
técnico a la bandeja personal. Los mensajes de números no registrados se
ignoran y se auditan.

Comandos de prueba:

```text
/verificar +584120000000   → BLOQUEADO (no_opt_in)
/autorizar +584120000000   → simula consentimiento verificable
/verificar +584120000000   → AUTORIZADO
/revocar +584120000000     → retira el consentimiento
/auditoria 10              → revisa las decisiones del guardián
```

## 4. Entorno local (Linux Mint)

```bash
sudo apt update
sudo apt install -y python3.12-venv python3-dev build-essential

cd ~/Documentos/Axioma_Swarm
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip wheel
pip install -r requirements-dev.txt

cp .env.example .env
# Edita .env: identidad, LLM y (después) Telegram.

python -m scripts.init_db
python -m scripts.seed_test_client
python -m agents.nexus_core --cli
```

`init_db` refresca la identidad desde `.env`; vuelve a ejecutarlo si cambias tu
perfil. `seed_test_client` es idempotente y no concede opt-in.

Sin `CLOUD_LLM_API_KEY`, NEXUS funciona en **modo comandos determinista**.
Con una clave de OpenRouter, el texto libre pasa por el bucle ReAct.

### Telegram

1. Crea un bot con **@BotFather** y copia el token.
2. Obtén tu ID numérico con **@userinfobot**.
3. Configura `.env` de forma segura:

```bash
.venv/bin/python -m scripts.configurar_env
```

El configurador pide el token de forma oculta, lo valida contra Telegram y
actualiza `.env` con permisos 600. También permite añadir la API key del LLM y
tu teléfono personal.

Alternativa manual en `.env`:

```dotenv
TELEGRAM_BOT_TOKEN=123456789:ABC...
OWNER_TELEGRAM_ID=123456789

# NEXUS razona en la nube
CLOUD_LLM_API_KEY=sk-or-...
CLOUD_LLM_BASE_URL=https://openrouter.ai/api/v1
CLOUD_LLM_MODEL=anthropic/claude-3.5-sonnet

# Agentes obreros en Ollama local
LOCAL_LLM_BASE_URL=http://127.0.0.1:11434/v1
LOCAL_LLM_MODEL=qwen2.5-coder:7b
```

4. Arranca:

```bash
python -m agents.nexus_core --telegram
```

Controles: solo se aceptan mensajes privados del `OWNER_TELEGRAM_ID`. Cualquier
otro usuario se ignora y queda auditado. El bot usa long polling; no hay que
abrir puertos en el router ni en el VPS.

### Arquitectura híbrida de LLM

| Rol | Dónde | Variables | Por defecto |
|---|---|---|---|
| NEXUS (orquestador + ReAct) | Nube | `CLOUD_LLM_API_KEY`, `CLOUD_LLM_BASE_URL`, `CLOUD_LLM_MODEL` | OpenRouter + `anthropic/claude-3.5-sonnet` |
| ARGO, LUMIN, THEMIS, LUMIERE, HERMES | Local | `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL` | Ollama + `qwen2.5-coder:7b` |

Ambos hablan el protocolo de OpenAI (`POST /chat/completions`). En código:

```python
from core.llm import LLMClient

nube = LLMClient.cloud(settings)   # NEXUS
obrero = LLMClient.local(settings) # agentes obreros
```

Ollama no exige API key. Dentro de Docker, `127.0.0.1` se reescribe
automáticamente a `host.docker.internal`, así que el contenedor alcanza el
Ollama de tu laptop sin cambiar nada.

Las variables antiguas `LLM_*` siguen funcionando: se migran solas al cliente
cloud para no romper un `.env` de Fase 1.

## 5. Docker / VPS

### Docker local en Linux Mint

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
# Cierra sesión y vuelve a entrar, o ejecuta: newgrp docker
docker --version
docker compose version
```

En este equipo ya quedó instalado Docker 29.1.3 + Compose 2.40.3 y el usuario
`alexnader` fue añadido al grupo `docker`.

### Operación

```bash
cp .env.example .env
# completar secretos en el VPS
docker compose build
docker compose up -d
docker compose logs -f nexus
docker compose exec nexus python -m scripts.healthcheck
```

La imagen:

- Usa Python 3.12 slim y usuario no-root (`axioma`, UID 10001).
- Copia solo el código; `.env` nunca se hornea en la imagen.
- Guarda SQLite en el volumen `axioma_data` y logs en `axioma_logs`.
- Corre con `read_only`, `cap_drop: ALL`, `no-new-privileges` y healthcheck.
- `restart: unless-stopped` para operación 24/7.

Para respaldar la base:

```bash
docker compose stop nexus
docker run --rm -v axioma-swarm_axioma_data:/data -v "$PWD":/backup \
  alpine tar czf /backup/axioma-data-$(date +%F).tar.gz -C /data .
docker compose start nexus
```

## 6. Pruebas

```bash
source .venv/bin/activate
pytest -q
ruff check .
```

Resultado actual: **57 passed**.

## 7. Siguientes fases

- **Fase 2 — ARGO:** ✅ implementado con OpenStreetMap/Nominatim. La
  cobertura de OSM en Venezuela es irregular; si hace falta más volumen,
  evaluar Google Places API (de pago) en una iteración futura.
- **Fase 3 — LUMIN:** auditoría pasiva de SSL, cabeceras y puertos con permiso.
- **Fase 4 — THEMIS:** contratos/NDA con revisión humana obligatoria.
- **Fase 5 — LUMIERE:** guiones y video; publicación con aprobación.
- **Fase 6 — HERMES:** propuestas PDF y WhatsApp Business con el guardián
  actual, opt-in y límites de frecuencia.

Cada fase debe pasar sus pruebas y una revisión de seguridad antes de conectar
automatizaciones reales.

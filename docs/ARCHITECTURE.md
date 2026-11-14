# Arquitectura — Axioma Swarm

## Principio rector

NEXUS razona y orquesta; los agentes especializados ejecutan. Toda decisión
operativa pasa por una memoria común y toda salida sensible pasa por un guardián
determinista. El LLM no es la última línea de defensa.

## Flujo de Fase 1

```text
Propietario
   │ Telegram privado (owner_id) o CLI
   ▼
TelegramChannel / CLIChannel
   │ (ignora y audita a cualquier otro remitente)
   ▼
NEXUS
   ├── comandos deterministas (/estado, /verificar, /autorizar, /tarea…)
   └── bucle ReAct (solo si LLM_API_KEY)
          │ Reason → Action → Observation
          ▼
       Herramientas
       ├── estado_sistema
       ├── listar_prospectos
       ├── registrar_prospecto  (nunca concede opt-in)
       ├── verificar_whatsapp   (consulta al guardián; no envía)
       └── crear_tarea          (cola para agentes futuros)
          │
          ▼
      MemoryStore (SQLite WAL)
      ├── owner_profile
      ├── prospects
      ├── messages
      ├── agent_tasks
      ├── audit_log
      └── memory_kv
```

## Seguridad de WhatsApp

```text
HERMES (futuro)
   │ solicita enviar a +58...
   ▼
WhatsAppGuard.authorize()
   ├── E.164 válido
   ├── no es el número del propietario
   ├── prospecto registrado
   ├── status == "prospect" (nunca "personal")
   ├── do_not_contact == 0
   ├── whatsapp_opt_in == 1
   └── aparece en v_whatsapp_authorized
          │
          ├── denied → auditoría + OutreachBlocked
          └── allowed → AuthorizationDecision
                           │
                           ▼
                    WhatsApp Gateway
                    (dedicado, Business API)
```

El prompt refuerza la regla, pero no es la defensa principal. Aunque el LLM sea
manipulado, no tiene una herramienta de envío y el gateway rechaza cualquier
decisión no autorizada.

### Requisito de producción

Usar un número de WhatsApp Business exclusivo del enjambre. La cuenta personal
del propietario no debe iniciar sesión en el mismo cliente. Los webhooks de
mensajes entrantes solo se procesan si el `from` corresponde a un prospecto
registrado; el resto se descarta y se audita. Esto evita que HERMES pueda leer
o responder la bandeja personal.

## Por qué SQLite y cómo migrar a Supabase

SQLite con WAL es suficiente para un solo proceso 24/7 en un VPS pequeño,
ofrece backups atómicos y no añade latencia de red. La capa `MemoryStore` aísla
el acceso. Para escalar horizontalmente o compartir datos con un panel web:

1. Añadir PostgreSQL/Supabase como implementación alternativa de `MemoryStore`.
2. Mantener `v_whatsapp_authorized` como vista/consulta equivalente.
3. Migrar `audit_log` con retención y sin secretos.
4. No cambiar la interfaz del guardián: `authorize()` debe seguir siendo la
   única puerta.

## Ciclo ReAct

1. NEXUS recibe un mensaje del propietario y recupera historial reciente.
2. Construye el prompt de sistema con identidad + reglas + catálogo de
   herramientas.
3. El LLM responde un JSON:
   `{"thought": "...", "action": "...", "action_input": {...}}`.
4. NEXUS ejecuta la herramienta con timeout y devuelve la observación.
5. El ciclo se repite hasta `final_answer` o un máximo de 6 pasos.
6. Cada ejecución y cada decisión de seguridad se audita.

El motor tolera respuestas no-JSON para no entrar en bucles, pero registra la
desviación. Los pensamientos no se guardan en la auditoría; solo las
herramientas usadas y el resultado operativo.

## Despliegue

```text
Internet
   │ (solo salida: long polling y APIs)
   ▼
VPS Linux
   └── Docker Compose
        ├── nexus (usuario no-root, rootfs read-only)
        ├── volumen axioma_data  (SQLite)
        └── volumen axioma_logs
```

No se exponen puertos en Fase 1. Telegram usa long polling. Cuando HERMES
incorpore webhooks de WhatsApp, se añadirá un reverse proxy con TLS, rate
limiting y verificación de firma; el guardián seguirá siendo obligatorio.

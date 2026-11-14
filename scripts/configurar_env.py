"""Configurador seguro de .env para Telegram, LLM y teléfono del propietario.

Uso:
    .venv/bin/python -m scripts.configurar_env

El token se introduce de forma oculta, se valida contra la API de Telegram y
nunca se imprime. El archivo .env se actualiza de forma atómica con permisos 600.
"""

from __future__ import annotations

import getpass
import os
import re
from pathlib import Path

import httpx

from core.security import InvalidPhoneError, normalize_phone

ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
TOKEN_PATTERN = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")
OWNER_ID_PATTERN = re.compile(r"^\d{5,15}$")


def update_env(path: Path, updates: dict[str, str]) -> None:
    """Reemplaza o añade claves sin tocar el resto del archivo."""
    if not path.exists():
        raise FileNotFoundError(f"No existe {path}")
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    for key, value in updates.items():
        pattern = re.compile(rf"^\s*#?\s*{re.escape(key)}\s*=")
        replaced = False
        for index, line in enumerate(lines):
            if pattern.match(line):
                lines[index] = f"{key}={value}\n"
                replaced = True
                break
        if not replaced:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.append(f"{key}={value}\n")

    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("".join(lines), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    os.chmod(path, 0o600)


def validate_telegram_token(token: str) -> tuple[bool, str]:
    if not TOKEN_PATTERN.fullmatch(token):
        return (
            False,
            (
                "El formato no parece un token de @BotFather. Ejemplo real: "
                "1234567890:AAH... (sin puntos suspensivos)."
            ),
        )
    try:
        response = httpx.get(
            f"https://api.telegram.org/bot{token}/getMe", timeout=15.0
        )
        data = response.json()
    except Exception as exc:  # noqa: BLE001 - se informa sin exponer el token
        return False, f"No se pudo contactar con Telegram: {exc}"
    if not data.get("ok"):
        return False, f"Telegram rechazó el token: {data.get('description', 'error')}"
    username = data.get("result", {}).get("username", "desconocido")
    return True, f"@{username}"


def main() -> int:
    print("=== Configurador de Axioma Swarm ===")
    print("No se mostrará ningún token ni clave en pantalla.\n")

    token = getpass.getpass("Token de @BotFather (oculto): ").strip()
    valid, detail = validate_telegram_token(token)
    if not valid:
        print(f"\nERROR: {detail}")
        print("No se modificó .env.")
        return 1
    print(f"Token validado correctamente: {detail}")

    owner_id = input("Tu ID numérico de @userinfobot: ").strip()
    if not OWNER_ID_PATTERN.fullmatch(owner_id):
        print("ERROR: el ID debe ser numérico (5-15 dígitos). No se modificó .env.")
        return 1

    updates = {
        "TELEGRAM_BOT_TOKEN": token,
        "OWNER_TELEGRAM_ID": owner_id,
    }

    if (
        input("¿Configurar CLOUD_LLM_API_KEY (OpenRouter) ahora? [s/N]: ")
        .strip()
        .lower()
        == "s"
    ):
        cloud_key = getpass.getpass("API key de OpenRouter (oculta): ").strip()
        if cloud_key:
            updates["CLOUD_LLM_API_KEY"] = cloud_key

    if input("¿Cambiar el modelo local de Ollama? [s/N]: ").strip().lower() == "s":
        local_model = input(
            "Modelo local (ej. qwen2.5-coder:7b, deepseek-coder:6.7b): "
        ).strip()
        if local_model:
            updates["LOCAL_LLM_MODEL"] = local_model

    phone = input(
        "Tu teléfono personal para bloquearlo (E.164, opcional, Enter para omitir): "
    ).strip()
    if phone:
        try:
            updates["OWNER_PHONE"] = normalize_phone(phone)
        except InvalidPhoneError as exc:
            print(f"ERROR: {exc}. No se modificó .env.")
            return 1

    try:
        update_env(ENV_PATH, updates)
    except Exception as exc:  # noqa: BLE001 - error de escritura controlado
        print(f"ERROR al guardar .env: {exc}")
        return 1

    print("\n.env actualizado con permisos 600.")
    print("Siguiente paso:")
    print("  .venv/bin/python -m scripts.init_db")
    print("  .venv/bin/python -m agents.nexus_core --telegram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

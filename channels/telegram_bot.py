"""Canal de mando por Telegram. Solo el propietario puede usarlo."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    ContextTypes,
    MessageHandler,
    filters,
)

from config.settings import Settings

if TYPE_CHECKING:
    from agents.nexus_core import NexusCore

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 4000


class TelegramChannel:
    """Long polling: no requiere abrir puertos en el VPS."""

    def __init__(self, nexus: NexusCore, settings: Settings) -> None:
        if not settings.telegram_ready or settings.telegram_bot_token is None:
            raise ValueError("Telegram no está configurado")
        if settings.owner_telegram_id is None:
            raise ValueError("Falta OWNER_TELEGRAM_ID")
        self.nexus = nexus
        self.settings = settings
        self.owner_id = settings.owner_telegram_id

    def run(self) -> None:
        token = self.settings.telegram_bot_token
        assert token is not None
        app = (
            Application.builder()
            .token(token.get_secret_value())
            .post_init(self._post_init)
            .build()
        )
        app.add_handler(
            MessageHandler(
                filters.TEXT & filters.ChatType.PRIVATE,
                self._handle_message,
            )
        )
        app.add_error_handler(self._on_error)
        logger.info("Telegram iniciado en long polling; propietario=%s", self.owner_id)
        app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)

    async def _post_init(self, app: Application) -> None:
        try:
            # Saludo corto y profesional para no saturar el chat
            saludo = "⚡ *NEXUS en línea* | Sistema operativo y herramientas cargadas."
            await app.bot.send_message(
                chat_id=self.owner_id, 
                text=saludo, 
                parse_mode="Markdown"
            )
        except Exception:
            logger.exception("No se pudo enviar el saludo de arranque por Telegram")
        # Worker automático: drena tareas ARGO pendientes cada 90s.
        app.create_task(self._task_worker(app))

    async def _task_worker(self, app: Application) -> None:
        """Ejecuta tareas pendientes de agentes y avisa al propietario."""
        import asyncio

        while True:
            await asyncio.sleep(90)
            try:
                resúmenes = await asyncio.to_thread(
                    self.nexus.drain_pending_tasks, limit=2
                )
            except Exception:
                logger.exception("Worker de tareas falló")
                continue
            for texto in resúmenes:
                try:
                    for chunk in self._chunks(texto):
                        await app.bot.send_message(
                            chat_id=self.owner_id, text=chunk
                        )
                except Exception:
                    logger.exception("No se pudo notificar tarea completada")

    async def _handle_message(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        message = update.message
        user = update.effective_user
        chat = update.effective_chat
        if message is None or user is None or chat is None:
            return
        if user.id != self.owner_id:
            self.nexus.memory.audit(
                actor=f"telegram:{user.id}",
                action="unauthorized_channel_access",
                target_type="telegram_user",
                target_id=str(user.id),
                decision="denied",
                details={"username": user.username or ""},
            )
            logger.warning("Mensaje ignorado de usuario no autorizado: %s", user.id)
            return

        text = message.text or ""
        try:
            await chat.send_action(ChatAction.TYPING)
            answer = await self.nexus.handle_owner_message(
                text,
                channel="telegram",
                external_id=str(message.message_id),
            )
        except Exception:
            logger.exception("Error en el canal de Telegram")
            answer = "NEXUS encontró un error interno. No se ejecutó ninguna acción."
        for chunk in self._chunks(answer):
            await message.reply_text(chunk)

    async def _on_error(
        self, update: object, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        logger.error("Error de Telegram: %s", context.error, exc_info=context.error)

    @staticmethod
    def _chunks(text: str) -> list[str]:
        clean = text.strip()
        if not clean:
            return ["(sin respuesta)"]
        chunks: list[str] = []
        restante = clean
        while len(restante) > MAX_MESSAGE_LENGTH:
            corte = restante.rfind("\n", 0, MAX_MESSAGE_LENGTH)
            if corte <= 0:
                corte = restante.rfind(" ", 0, MAX_MESSAGE_LENGTH)
            if corte <= 0:
                corte = MAX_MESSAGE_LENGTH
            chunks.append(restante[:corte].rstrip())
            restante = restante[corte:].lstrip("\n")
        if restante:
            chunks.append(restante)
        return chunks

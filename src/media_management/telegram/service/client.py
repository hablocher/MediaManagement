"""Operações de cliente Telethon, listagem de canais e utilitários comuns."""

from __future__ import annotations

import asyncio
import datetime
import os
import threading
from typing import List, Optional

from telethon import TelegramClient


class TelegramClientMixin:
    def _create_client(self) -> TelegramClient:
        return TelegramClient(
            self.config.session_path, self.config.api_id, self.config.api_hash
        )

    async def list_subscribed_channels(
        self, cancel_event: Optional[threading.Event] = None
    ) -> List[dict]:
        """Lista os canais e supergrupos assinados pela conta do Telegram."""
        self._emit("[CANAIS] Buscando canais assinados pela conta do Telegram...")
        channels: List[dict] = []
        client = self._create_client()
        try:
            await client.start()
            async for dialog in client.iter_dialogs():
                if cancel_event and cancel_event.is_set():
                    self._emit("[CANAIS] Busca interrompida pelo usuário.")
                    break
                if not (dialog.is_channel or dialog.is_group):
                    continue
                entity = dialog.entity
                username = str(getattr(entity, "username", "") or "")
                is_broadcast = bool(getattr(entity, "broadcast", False))
                channels.append(
                    {
                        "channel_id": int(dialog.id),
                        "name": str(dialog.name or dialog.title or dialog.id),
                        "username": username,
                        "is_broadcast": is_broadcast,
                    }
                )
            channels.sort(key=lambda c: c["name"].lower())
            self._emit(f"[CANAIS] {len(channels)} canal(is)/grupo(s) encontrado(s).")
            return channels
        except asyncio.CancelledError:
            self._emit("[CANAIS] Busca interrompida imediatamente.")
            return []
        finally:
            await self._safe_disconnect(client)

    async def get_latest_message_id(
        self, channel_id: int, cancel_event: Optional[threading.Event] = None
    ) -> int:
        """Retorna o ID da última mensagem de um canal (ou 1 se estiver vazio)."""
        self._emit(
            f"[CANAIS] Buscando o ID da última mensagem do canal {channel_id}..."
        )
        client = self._create_client()
        try:
            await client.start()
            if cancel_event and cancel_event.is_set():
                return 1
            entity = await client.get_entity(int(channel_id))
            messages = await client.get_messages(entity, limit=1)
            if messages and getattr(messages[0], "id", None) is not None:
                latest_id = int(messages[0].id)
                self._emit(
                    f"[CANAIS] Última mensagem do canal {channel_id}: ID {latest_id}."
                )
                return latest_id
            self._emit(
                f"[CANAIS] Nenhuma mensagem encontrada no canal {channel_id}; usando ID 1."
            )
            return 1
        except asyncio.CancelledError:
            self._emit("[CANAIS] Busca do último ID interrompida.")
            return 1
        finally:
            await self._safe_disconnect(client)


    @staticmethod
    def _extract_document_info(message) -> Optional[tuple[str, str, int]]:
        """Extrai (filename, ext, size) se a mensagem contiver um documento."""
        if not message.media or not hasattr(message.media, "document"):
            return None
        doc = message.media.document
        filename = ""
        for attr in getattr(doc, "attributes", []) or []:
            if hasattr(attr, "file_name"):
                filename = attr.file_name or ""
                break
        ext = os.path.splitext(filename)[1].lower()
        size = int(getattr(doc, "size", 0) or 0)
        return filename, ext, size

    @staticmethod
    def _format_local_date(dt: Optional[datetime.datetime]) -> tuple[str, str]:
        if dt is None:
            return "", ""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        local_dt = dt.astimezone()
        return local_dt.strftime("%d/%m/%Y %H:%M"), dt.isoformat()

    @staticmethod
    async def _safe_disconnect(client: TelegramClient) -> None:
        """Desconecta o cliente Telethon com timeout curto para nunca travar no encerramento."""
        try:
            await asyncio.wait_for(client.disconnect(), timeout=2.0)
        except Exception:
            pass


    @staticmethod
    async def _cancellable_sleep(
        seconds: float, cancel_event: Optional[threading.Event]
    ) -> None:
        if seconds <= 0:
            return
        if not cancel_event:
            await asyncio.sleep(seconds)
            return
        remaining = seconds
        while remaining > 0:
            if cancel_event.is_set():
                return
            step = min(0.25, remaining)
            await asyncio.sleep(step)
            remaining -= step


__all__ = ["TelegramClientMixin"]

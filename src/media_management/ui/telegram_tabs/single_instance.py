"""Garante que apenas uma instância do aplicativo seja executada por vez."""

from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import QObject
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

DEFAULT_SERVER_NAME = "telegram_calibre_downloader_single_instance"


class SingleInstanceGuard(QObject):
    """Impede múltiplas instâncias usando QLocalServer/QLocalSocket.

    Quando uma segunda instância tenta abrir, envia 'SHOW' para a instância
    ativa (restaurando a janela caso esteja na bandeja) e encerra.
    """

    def __init__(
        self,
        server_name: str = DEFAULT_SERVER_NAME,
        on_activate: Optional[Callable[[], None]] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.server_name = server_name
        self._on_activate = on_activate
        self._server: Optional[QLocalServer] = None

    def try_acquire(self, timeout_ms: int = 300) -> bool:
        """Retorna True se esta for a única instância; False se já houver outra aberta."""
        probe = QLocalSocket()
        probe.connectToServer(self.server_name)
        if probe.waitForConnected(timeout_ms):
            probe.write(b"SHOW")
            probe.flush()
            probe.waitForBytesWritten(timeout_ms)
            probe.disconnectFromServer()
            return False

        # Limpa socket órfão (ex.: após fechamento inesperado) e inicia escuta
        QLocalServer.removeServer(self.server_name)
        server = QLocalServer(self)
        if not server.listen(self.server_name):
            return False
        server.newConnection.connect(self._handle_connection)
        self._server = server
        return True

    def set_activate_callback(self, callback: Callable[[], None]) -> None:
        self._on_activate = callback

    def _handle_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            if sock.bytesAvailable() == 0:
                sock.waitForReadyRead(200)
            payload = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip()
            sock.disconnectFromServer()
            sock.deleteLater()
            if payload in ("SHOW", "") and self._on_activate is not None:
                self._on_activate()

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            QLocalServer.removeServer(self.server_name)
            self._server = None

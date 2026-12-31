"""Testes para SingleInstanceGuard (impede múltiplas instâncias)."""

import time
import uuid

from PyQt6.QtCore import QCoreApplication

from media_management.ui.telegram_tabs.single_instance import SingleInstanceGuard

_APP = None


def _ensure_app():
    global _APP
    if _APP is None:
        _APP = QCoreApplication.instance() or QCoreApplication([])
    return _APP


def test_single_instance_blocks_second_and_activates_first():
    app = _ensure_app()
    server_name = f"tg_dl_test_{uuid.uuid4().hex}"
    activated = []

    g1 = SingleInstanceGuard(server_name=server_name)
    g1.set_activate_callback(lambda: activated.append(True))
    assert g1.try_acquire() is True

    g2 = SingleInstanceGuard(server_name=server_name)
    assert g2.try_acquire() is False

    deadline = time.monotonic() + 1.0
    while not activated and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert activated == [True]

    g1.release()

    # Após liberar a primeira instância, uma nova pode adquirir
    g3 = SingleInstanceGuard(server_name=server_name)
    assert g3.try_acquire() is True
    g3.release()

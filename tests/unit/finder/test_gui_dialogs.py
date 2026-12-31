"""Testes unitários para gui/dialogs.py usando mocks leves de Tkinter."""

from unittest.mock import MagicMock, patch

from media_management.finder.database import Database
from media_management.finder.library_service import LibraryService
from random_file_picker.gui import dialogs


def _mock_tk_module():
    """Cria mocks mínimos para Toplevel, Text, Listbox, Frame, Label, Button, Entry, StringVar."""
    fake_tk = MagicMock()
    created_buttons = {}
    created_listboxes = []
    created_texts = []

    def make_button(_parent, text="", command=None, **_kwargs):
        btn = MagicMock()
        created_buttons[text] = command
        return btn

    def make_listbox(_parent, **_kwargs):
        lb = MagicMock()
        lb.items = []
        lb.delete.side_effect = lambda *_a: lb.items.clear()
        lb.insert.side_effect = lambda _idx, val: lb.items.append(val)
        lb.get.side_effect = lambda idx: lb.items[idx]
        lb.curselection.return_value = (0,)
        created_listboxes.append(lb)
        return lb

    def make_text(_parent, **_kwargs):
        t = MagicMock()
        created_texts.append(t)
        return t

    var = MagicMock()
    var.get.return_value = "batman"
    fake_tk.StringVar.return_value = var
    fake_tk.Listbox.side_effect = make_listbox
    fake_tk.Text.side_effect = make_text
    fake_tk.Toplevel.return_value = MagicMock()
    fake_tk.END = "end"
    fake_tk.BOTH = "both"
    fake_tk.LEFT = "left"
    fake_tk.RIGHT = "right"
    fake_tk.X = "x"
    fake_tk.W = "w"
    fake_tk.E = "e"
    fake_tk.WORD = "word"
    fake_tk.DISABLED = "disabled"

    fake_ttk = MagicMock()
    fake_ttk.Button.side_effect = make_button
    return fake_tk, fake_ttk, created_buttons, created_listboxes, created_texts, var


def test_show_stats_dialog():
    fake_tk, fake_ttk, buttons, _lbs, texts, _var = _mock_tk_module()
    with Database(":memory:") as db:
        svc = LibraryService(db)
        svc.record_file_opened("/a/01.cbz")
        with patch.object(dialogs, "tk", fake_tk), patch.object(dialogs, "ttk", fake_ttk):
            dialogs.show_stats_dialog(MagicMock(), svc)
        assert texts[0].insert.called
        assert "Fechar" in buttons


def test_show_favorites_dialog_open_and_remove():
    fake_tk, fake_ttk, buttons, lbs, _texts, _var = _mock_tk_module()
    opened = []
    with Database(":memory:") as db:
        svc = LibraryService(db)
        svc.toggle_favorite("/comics/01.cbz", label="Comic 1")
        with patch.object(dialogs, "tk", fake_tk), patch.object(dialogs, "ttk", fake_ttk):
            dialogs.show_favorites_dialog(MagicMock(), svc, on_open=opened.append)
        assert len(lbs[0].items) == 1
        buttons["Abrir"]()
        assert opened == ["/comics/01.cbz"]
        buttons["Remover"]()
        assert svc.list_favorites() == []


def test_show_instant_search_dialog():
    fake_tk, fake_ttk, buttons, lbs, _texts, _var = _mock_tk_module()
    opened = []
    with Database(":memory:") as db:
        db.replace_folder_cache(
            "/lib", "h", 1.0, [{"path": "/lib/batman_01.cbz", "name": "batman_01.cbz"}]
        )
        svc = LibraryService(db)
        with patch.object(dialogs, "tk", fake_tk), patch.object(dialogs, "ttk", fake_ttk):
            dialogs.show_instant_search_dialog(MagicMock(), svc, on_open=opened.append)
            # Simula digitação disparando trace_add callback
            callback = _var.trace_add.call_args[0][1]
            callback()
        assert len(lbs[0].items) == 1
        buttons["Abrir"]()
        assert opened == ["/lib/batman_01.cbz"]


def test_show_presets_dialog_save_apply_delete():
    fake_tk, fake_ttk, buttons, lbs, _texts, _var = _mock_tk_module()
    applied = []
    with Database(":memory:") as db:
        svc = LibraryService(db)
        with patch.object(dialogs, "tk", fake_tk), patch.object(
            dialogs, "ttk", fake_ttk
        ), patch.object(dialogs.simpledialog, "askstring", return_value="MeuPreset"), patch.object(
            dialogs.messagebox, "showinfo"
        ):
            dialogs.show_presets_dialog(
                MagicMock(),
                svc,
                get_current_config=lambda: {"keywords": "matrix"},
                apply_config=applied.append,
            )
            buttons["Salvar Atual"]()
            assert lbs[0].items == ["MeuPreset"]
            buttons["Aplicar"]()
            assert applied == [{"keywords": "matrix"}]
            buttons["Excluir"]()
            assert svc.list_presets() == []


def test_show_progress_dialog_and_reset(tmp_path):
    fake_tk, fake_ttk, buttons, lbs, _texts, _var = _mock_tk_module()
    folder = tmp_path / "Saga"
    folder.mkdir()
    (folder / "01.cbz").touch()
    (folder / "02.cbz").touch()

    with Database(":memory:") as db:
        svc = LibraryService(db)
        svc.mark_file_read(str(folder / "01.cbz"))
        with patch.object(dialogs, "tk", fake_tk), patch.object(dialogs, "ttk", fake_ttk):
            dialogs.show_progress_dialog(MagicMock(), svc, [str(folder)])
        assert "[1/2 - 50.0%]" in lbs[0].items[0]
        buttons["Resetar Pasta Selecionada"]()
        assert svc.get_folder_progress(str(folder))["read_count"] == 0

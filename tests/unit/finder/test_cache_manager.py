"""Testes unitários para CacheManager (serialização segura JSON)."""

import json
import os
import time

from media_management.finder.cache_manager import CacheManager


class TestCacheManager:
    def _make_cache(self, tmp_path):
        return CacheManager(cache_dir=str(tmp_path / ".cache"))

    def test_save_load_uses_json_not_pickle(self, tmp_path):
        folder = tmp_path / "media"
        folder.mkdir()
        f1 = folder / "Batman_01.cbz"
        f2 = folder / "Superman_02.cbz"
        f1.touch()
        f2.touch()

        cm = self._make_cache(tmp_path)
        files = [
            {"path": str(f1), "name": f1.name, "size": 0},
            {"path": str(f2), "name": f2.name, "size": 0},
        ]
        assert cm.save_cache(files, [str(folder)], "_L_", ".", [], True) is True

        # Verifica que não há arquivos .pkl
        assert list(cm.cache_dir.glob("*.pkl")) == []
        assert len(list(cm.cache_dir.glob("folder_*.json"))) == 1
        assert (cm.cache_dir / "keyword_index.json").exists()

        # Recarrega em nova instância
        cm2 = self._make_cache(tmp_path)
        assert cm2.is_cache_valid([str(folder)], "_L_", ".", [], True) is True
        consolidated = cm2.load_cache()
        assert consolidated["metadata"]["file_count"] == 2

        # Cache em memória já carregado
        assert cm2.load_cache()["metadata"]["file_count"] == 2

    def test_is_cache_valid_detects_config_and_mtime_changes(self, tmp_path):
        folder = tmp_path / "media"
        folder.mkdir()
        f1 = folder / "book_01.pdf"
        f1.touch()

        cm = self._make_cache(tmp_path)
        assert cm.is_cache_valid([str(folder)], "_L_", ".", [], True) is False

        cm.save_cache([{"path": str(f1), "name": f1.name}], [str(folder)], "_L_", ".", [], True)
        # Configuração diferente
        assert cm.is_cache_valid([str(folder)], "_X_", ".", [], True) is False

        # Simula mtime mais novo na pasta
        future = time.time() + 10
        os.utime(folder, (future, future))
        assert cm.is_cache_valid([str(folder)], "_L_", ".", [], True) is False

    def test_is_cache_valid_handles_corrupted_json(self, tmp_path):
        folder = tmp_path / "media"
        folder.mkdir()
        cm = self._make_cache(tmp_path)
        cache_file = cm._get_cache_file(str(folder))
        cache_file.write_text("{corrupted", encoding="utf-8")
        assert cm.is_cache_valid([str(folder)], "_L_", ".", [], True) is False

        cache_file.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
        assert cm.is_cache_valid([str(folder)], "_L_", ".", [], True) is False

    def test_keyword_index_or_and_search(self, tmp_path):
        folder = tmp_path / "comics"
        folder.mkdir()
        f1 = folder / "batman_arkham_01.cbz"
        f2 = folder / "superman_red_01.cbz"
        f3 = folder / "batman_superman_01.cbz"
        for f in (f1, f2, f3):
            f.touch()

        cm = self._make_cache(tmp_path)
        cm.save_cache(
            [{"path": str(f), "name": f.name} for f in (f1, f2, f3)],
            [str(folder)],
            "_L_",
            ".",
            [],
            False,
        )

        # Sem keywords
        assert len(cm.get_cached_files()) == 3
        # OR
        or_res = cm.get_cached_files(["arkham", "red"], keywords_match_all=False)
        assert len(or_res) == 2
        # AND
        and_res = cm.get_cached_files(["batman", "superman"], keywords_match_all=True)
        assert len(and_res) == 1
        assert "batman_superman" in and_res[0]["name"]
        # AND sem match
        assert cm.get_cached_files(["batman", "zzz"], keywords_match_all=True) == []

    def test_linear_search_fallback(self, tmp_path):
        cm = self._make_cache(tmp_path)
        files = [
            {"path": str(tmp_path / "alpha_beta.txt")},
            {"path": str(tmp_path / "gamma.txt")},
        ]
        assert len(cm._search_linear(files, ["alpha", "gamma"], False)) == 2
        assert len(cm._search_linear(files, ["alpha", "beta"], True)) == 1
        assert len(cm._search_linear(files, ["alpha", "gamma"], True)) == 0

    def test_clear_cache_and_info(self, tmp_path):
        folder = tmp_path / "data"
        folder.mkdir()
        f1 = folder / "item_01.txt"
        f1.touch()

        cm = self._make_cache(tmp_path)
        assert cm.get_cache_info() is None

        cm.save_cache([{"path": str(f1), "name": f1.name}], [str(folder)], "_L_", ".", [], False)
        info = cm.get_cache_info()
        assert info is not None
        assert info["file_count"] == 1
        assert info["has_keyword_index"] is True

        # Cria arquivo legado .pkl para confirmar limpeza
        legacy = cm.cache_dir / "old.pkl"
        legacy.write_bytes(b"legacy")

        assert cm.clear_cache() is True
        assert not legacy.exists()
        assert cm.get_cache_info() is None

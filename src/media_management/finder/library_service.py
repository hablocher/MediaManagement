"""Serviço de biblioteca unificando favoritos, tags, presets, busca FTS5 e estatísticas."""

from pathlib import Path
from typing import Any, Dict, List, Optional

from .database import Database


class LibraryService:
    """Camada de aplicação sobre o ``Database`` SQLite."""

    def __init__(self, db: Database):
        self.db = db

    # ---------- Favoritos ----------

    def toggle_favorite(self, file_path: str, label: str = "") -> bool:
        """Alterna favorito; retorna ``True`` se adicionado, ``False`` se removido."""
        existing = {f["file_path"] for f in self.db.list_favorites()}
        if file_path in existing:
            self.db.remove_favorite(file_path)
            return False
        self.db.add_favorite(file_path, label=label or Path(file_path).name)
        return True

    def list_favorites(self) -> List[Dict[str, str]]:
        """Lista todos os favoritos."""
        return self.db.list_favorites()

    # ---------- Tags ----------

    def add_tags(self, file_path: str, tags: List[str]) -> List[str]:
        """Adiciona múltiplas tags a um arquivo e retorna as tags atualizadas."""
        for tag in tags:
            self.db.add_tag(file_path, tag)
        return self.db.get_file_tags(file_path)

    def remove_tag(self, file_path: str, tag: str) -> None:
        """Remove uma tag de um arquivo."""
        self.db.remove_tag(file_path, tag)

    def get_file_tags(self, file_path: str) -> List[str]:
        """Obtém as tags de um arquivo."""
        return self.db.get_file_tags(file_path)

    def find_by_tag(self, tag: str) -> List[str]:
        """Lista arquivos associados a uma tag."""
        return self.db.get_files_by_tag(tag)

    # ---------- Presets de filtros ----------

    def save_preset(self, name: str, config: Dict[str, Any]) -> None:
        """Salva um preset de filtros."""
        self.db.save_preset(name, config)

    def load_preset(self, name: str) -> Optional[Dict[str, Any]]:
        """Carrega um preset salvo pelo nome."""
        return self.db.get_preset(name)

    def list_presets(self) -> List[str]:
        """Lista os nomes de todos os presets salvos."""
        return self.db.list_presets()

    def delete_preset(self, name: str) -> None:
        """Remove um preset salvo."""
        self.db.delete_preset(name)

    # ---------- Busca instantânea (FTS5) ----------

    def instant_search(self, query: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Busca instantânea no índice SQLite FTS5 (com fallback LIKE)."""
        return self.db.search_instant(query, limit=limit)

    # ---------- Estatísticas & progresso ----------

    def record_file_opened(self, file_path: str, collection: Optional[str] = None) -> None:
        """Registra abertura de arquivo para estatísticas de consumo."""
        col = collection if collection is not None else Path(file_path).parent.name
        self.db.record_access(file_path, collection=col)

    def get_stats_summary(self, limit_top: int = 10) -> Dict[str, Any]:
        """Retorna resumo de estatísticas de consumo."""
        return self.db.get_consumption_stats(limit_top=limit_top)

    def format_stats_report(self) -> str:
        """Formata estatísticas de consumo como texto legível para a UI."""
        stats = self.get_stats_summary()
        lines = [
            f"Total de arquivos abertos: {stats['total_opened']}",
            f"Total marcados como lidos: {stats['total_read']}",
            f"Total de favoritos: {stats['total_favorites']}",
        ]
        if stats["top_collections"]:
            lines.append("\nColeções mais acessadas:")
            for item in stats["top_collections"]:
                lines.append(f"  • {item['collection']}: {item['cnt']} acesso(s)")
        if stats["daily_activity"]:
            lines.append("\nAtividade recente:")
            for item in stats["daily_activity"][:7]:
                lines.append(f"  • {item['day']}: {item['cnt']} arquivo(s)")
        return "\n".join(lines)

    def get_folder_progress(self, folder: str, filenames: Optional[List[str]] = None) -> Dict[str, Any]:
        """Calcula progresso de leitura de uma pasta (X/Y lidos e %)."""
        if filenames is None:
            path = Path(folder)
            if path.exists() and path.is_dir():
                filenames = sorted(p.name for p in path.iterdir() if p.is_file())
            else:
                filenames = []
        return self.db.get_collection_progress(folder, filenames)

    def mark_file_read(self, file_path: str) -> None:
        """Marca um arquivo como lido no rastreador SQLite."""
        p = Path(file_path)
        self.db.mark_file_read(str(p.parent), p.name)

    def reset_folder_progress(self, folder: str) -> None:
        """Reseta seletivamente o progresso de leitura de uma pasta."""
        self.db.reset_folder_read(folder)

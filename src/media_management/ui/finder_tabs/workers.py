"""Workers QThread do Media Finder (seleção em background e geração de prévia)."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import List, Optional

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QWidget

from media_management.database import UnifiedDatabase
from media_management.finder.archive_extractor import ArchiveExtractor
from media_management.finder.file_picker import pick_random_file_with_zip_support
from media_management.finder.sequential_selector import select_file_with_sequence_logic

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
_EBOOK_EXTS = {".epub", ".mobi", ".azw", ".azw3", ".fb2", ".lit", ".pdf"}


def pil_to_qpixmap(pil_image) -> QPixmap:
    """Converte uma imagem PIL para QPixmap sem dependências extras."""
    buf = BytesIO()
    img = pil_image.convert("RGB") if pil_image.mode not in ("RGB", "RGBA") else pil_image
    img.save(buf, format="PNG")
    pixmap = QPixmap()
    pixmap.loadFromData(buf.getvalue(), "PNG")
    return pixmap


class PickWorker(QThread):
    """Executa a seleção de arquivo em background sem travar a UI."""

    finished_pick = pyqtSignal(object, str)  # (resultado_dict | None, mensagem_log)
    failed_pick = pyqtSignal(str)

    def __init__(
        self,
        folders: List[str],
        use_sequence: bool,
        keywords: List[str],
        keywords_match_all: bool,
        exclude_prefix: str,
        ignored_extensions: List[str],
        process_zip: bool,
        use_cache: bool,
        check_accessibility: bool,
        db: Optional[UnifiedDatabase] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.folders = folders
        self.use_sequence = use_sequence
        self.keywords = keywords
        self.keywords_match_all = keywords_match_all
        self.exclude_prefix = exclude_prefix
        self.ignored_extensions = ignored_extensions
        self.process_zip = process_zip
        self.use_cache = use_cache
        self.check_accessibility = check_accessibility
        self.db = db

    def run(self) -> None:
        try:
            logs: List[str] = []
            if self.use_sequence:
                result, info = select_file_with_sequence_logic(
                    self.folders,
                    exclude_prefix=self.exclude_prefix,
                    use_sequence=True,
                    keywords=self.keywords or None,
                    keywords_match_all=self.keywords_match_all,
                    process_zip=self.process_zip,
                    use_cache=self.use_cache,
                    ignored_extensions=self.ignored_extensions or None,
                )
                if info.get("sequence_detected"):
                    logs.append(
                        f"Sequência detectada em {info.get('folder') or 'pasta'} "
                        f"(método: {info.get('method', 'sequence')})."
                    )
                else:
                    logs.append("Nenhuma sequência pendente; seleção aleatória aplicada.")
                self.finished_pick.emit(result, "\n".join(logs))
                return

            if (
                self.use_cache
                and self.db is not None
                and not self.check_accessibility
                and not self.process_zip
            ):
                prefixes = [p.strip() for p in self.exclude_prefix.split(",") if p.strip()]
                fast_hit = self.db.finder.pick_random_cached_file(
                    keywords=self.keywords or None,
                    keywords_match_all=self.keywords_match_all,
                    exclude_prefixes=prefixes,
                    ignored_extensions=self.ignored_extensions or None,
                )
                if fast_hit and Path(fast_hit).exists():
                    self.finished_pick.emit(
                        {
                            "file_path": fast_hit,
                            "is_from_zip": False,
                            "zip_path": None,
                            "file_in_zip": None,
                            "temp_dir": None,
                        },
                        "Seleção aleatória instantânea (índice SQLite).",
                    )
                    return

            result = pick_random_file_with_zip_support(
                self.folders,
                exclude_prefix=self.exclude_prefix,
                check_accessibility=self.check_accessibility,
                keywords=self.keywords or None,
                keywords_match_all=self.keywords_match_all,
                process_zip=self.process_zip,
                use_cache=self.use_cache,
                ignored_extensions=self.ignored_extensions or None,
            )
            self.finished_pick.emit(result, "Seleção aleatória concluída.")
        except ValueError as exc:
            self.finished_pick.emit(None, str(exc))
        except Exception as exc:  # pragma: no cover - proteção de thread de UI
            self.failed_pick.emit(str(exc))


class PreviewWorker(QThread):
    """Extrai prévia (cover.jpg Calibre, imagem, PDF, CBZ/CBR/ZIP/RAR, vídeo/TMDb)."""

    preview_ready = pyqtSignal(str, object, str)  # (path, QPixmap | None, legenda)

    def __init__(
        self,
        file_path: str,
        tmdb_api_key: Optional[str],
        db: UnifiedDatabase,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.file_path = file_path
        self.tmdb_api_key = tmdb_api_key
        self.db = db

    def run(self) -> None:
        path = Path(self.file_path)
        if not path.exists():
            self.preview_ready.emit(self.file_path, None, f"Arquivo inacessível:\n{path.name}")
            return
        ext = path.suffix.lower()
        sibling_cover = path.parent / "cover.jpg"
        if ext in _EBOOK_EXTS and sibling_cover.exists():
            pixmap = QPixmap(str(sibling_cover))
            if not pixmap.isNull():
                self.preview_ready.emit(self.file_path, pixmap, "")
                return
        if ext in _IMAGE_EXTS:
            pixmap = QPixmap(self.file_path)
            if not pixmap.isNull():
                self.preview_ready.emit(self.file_path, pixmap, "")
                return
        try:
            extractor = ArchiveExtractor(tmdb_api_key=self.tmdb_api_key, db=self.db.finder)
            pil_img, count, status = extractor.extract_first_image_from_file(self.file_path)
            if pil_img is not None:
                pixmap = pil_to_qpixmap(pil_img)
                caption = f"{path.name} ({count})" if count else ""
                self.preview_ready.emit(self.file_path, pixmap, caption)
                return
            self.preview_ready.emit(self.file_path, None, status or path.name)
        except Exception as exc:  # pragma: no cover - proteção de prévia
            self.preview_ready.emit(self.file_path, None, f"{path.name}\n({exc})")


__all__ = ["PickWorker", "PreviewWorker", "pil_to_qpixmap"]

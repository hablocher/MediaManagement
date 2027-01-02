"""Gerenciamento de configurações via arquivo config.ini."""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from typing import List, Optional, Set

DEFAULT_CONFIG_FILENAME = "config.ini"

EXTENSION_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "E-books",
        (".epub", ".mobi", ".azw3", ".azw", ".fb2", ".lit", ".lrf", ".pdb", ".rtf", ".txt"),
    ),
    (
        "Documentos",
        (".pdf", ".doc", ".docx", ".odt", ".djvu", ".xps"),
    ),
    (
        "Quadrinhos / Mangás",
        (".cbr", ".cbz", ".cb7", ".cbt"),
    ),
    (
        "Áudio / Audiolivros",
        (".mp3", ".m4b", ".m4a", ".flac", ".ogg", ".opus"),
    ),
    (
        "Compactados",
        (".zip", ".rar", ".7z", ".tar", ".gz"),
    ),
    (
        "Imagens",
        (".jpg", ".jpeg", ".png", ".webp", ".gif"),
    ),
    (
        "Vídeos / Filmes / Séries",
        (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v", ".ts", ".mpg", ".mpeg", ".vob"),
    ),
    (
        "Legendas",
        (".srt", ".sub", ".ass", ".ssa", ".vtt", ".idx", ".smi", ".sup"),
    ),
)

KNOWN_EXTENSIONS: frozenset[str] = frozenset(
    ext for _, exts in EXTENSION_CATEGORIES for ext in exts
)


@dataclass
class AppConfig:
    """Configurações tipadas da aplicação."""

    # Telegram
    api_id: int = 0
    api_hash: str = ""

    # Download
    channel_id: int = 0
    default_start_message_id: int = 1
    download_path: str = ""
    delay_between_downloads: int = 2
    allowed_extensions: List[str] = field(
        default_factory=lambda: [".epub", ".pdf", ".mobi", ".azw3", ".cbr", ".cbz"]
    )
    state_file: str = "download_state.json"
    ignored_log_file: str = "ignored_files.jsonl"
    imported_history_file: str = "imported_history.jsonl"
    database_file: str = "telegram_downloads.db"

    # Agendador global anti-flood (Round-Robin)
    global_download_interval: int = 3
    interval_jitter_percent: int = 25
    files_per_turn: int = 1
    max_downloads_per_session: int = 0  # 0 = ilimitado
    max_concurrent_downloads: int = 2
    auto_check_enabled: bool = False
    auto_check_interval_minutes: int = 30
    minimize_to_tray: bool = True
    check_on_startup: bool = False
    mark_read_after_download: bool = False
    search_history_limit: int = 30

    # Calibre
    calibre_library_path: str = ""
    calibredb_path: str = "calibredb"
    ebook_meta_path: str = "ebook-meta"
    calibre_log_file: str = "calibre_duplicates.log"

    # Metadados internos
    base_dir: str = ""

    @property
    def allowed_extensions_set(self) -> Set[str]:
        """Conjunto normalizado (minúsculo, com ponto inicial) das extensões permitidas."""
        result: Set[str] = set()
        for ext in self.allowed_extensions:
            cleaned = ext.strip().lower()
            if not cleaned:
                continue
            if not cleaned.startswith("."):
                cleaned = f".{cleaned}"
            result.add(cleaned)
        return result

    def resolve_path(self, relative_or_absolute: str) -> str:
        """Resolve um caminho relativo em relação ao diretório base do config.ini."""
        if not relative_or_absolute:
            return ""
        if os.path.isabs(relative_or_absolute):
            return relative_or_absolute
        return os.path.join(self.base_dir or os.getcwd(), relative_or_absolute)

    @property
    def state_file_path(self) -> str:
        return self.resolve_path(self.state_file)

    @property
    def ignored_log_file_path(self) -> str:
        return self.resolve_path(self.ignored_log_file)

    @property
    def imported_history_file_path(self) -> str:
        return self.resolve_path(self.imported_history_file)

    @property
    def database_file_path(self) -> str:
        return self.resolve_path(self.database_file)

    @property
    def calibre_log_file_path(self) -> str:
        return self.resolve_path(self.calibre_log_file)

    @property
    def session_path(self) -> str:
        return os.path.join(self.base_dir or os.getcwd(), "session_name")

    def validate(self) -> List[str]:
        """Retorna lista de mensagens de erro para campos globais obrigatórios inválidos."""
        errors: List[str] = []
        if not self.api_id or self.api_id <= 0:
            errors.append("API ID inválido (deve ser um inteiro positivo).")
        if not self.api_hash.strip():
            errors.append("API Hash não pode estar vazio.")
        if not self.database_file.strip():
            errors.append("Arquivo do banco SQLite não pode estar vazio.")
        if self.global_download_interval < 0:
            errors.append("Intervalo global não pode ser negativo.")
        if not (0 <= self.interval_jitter_percent <= 90):
            errors.append("Jitter deve estar entre 0% e 90%.")
        if self.files_per_turn < 1:
            errors.append("Arquivos por turno deve ser ao menos 1.")
        if self.max_downloads_per_session < 0:
            errors.append("Limite por sessão não pode ser negativo (use 0 para ilimitado).")
        if self.max_concurrent_downloads < 1:
            errors.append("Downloads simultâneos deve ser ao menos 1.")
        if self.auto_check_interval_minutes < 1:
            errors.append("Intervalo de verificação automática deve ser ao menos 1 minuto.")
        if self.search_history_limit < 1:
            errors.append("Limite do histórico de buscas deve ser ao menos 1.")
        return errors


@dataclass
class ChannelConfig:
    """Configuração individual de um canal Telegram."""

    channel_id: int
    name: str
    username: str = ""
    enabled: bool = True
    default_start_message_id: int = 1
    next_message_id: int = 1
    download_path: str = ""
    delay_between_downloads: int = 2
    allowed_extensions: List[str] = field(
        default_factory=lambda: [".epub", ".pdf", ".mobi", ".azw3"]
    )
    import_to_calibre: bool = True
    calibre_library_path: str = ""
    include_keywords: str = ""
    exclude_keywords: str = ""
    min_size_mb: int = 0
    max_size_mb: int = 0
    subfolder_mode: str = "none"  # "none" | "extension" | "month"

    @property
    def allowed_extensions_set(self) -> Set[str]:
        result: Set[str] = set()
        for ext in self.allowed_extensions:
            cleaned = ext.strip().lower()
            if not cleaned:
                continue
            if not cleaned.startswith("."):
                cleaned = f".{cleaned}"
            result.add(cleaned)
        return result

    def to_app_config(self, base: AppConfig) -> AppConfig:
        """Gera um AppConfig efetivo combinando credenciais globais com este canal."""
        return AppConfig(
            api_id=base.api_id,
            api_hash=base.api_hash,
            channel_id=self.channel_id,
            default_start_message_id=self.default_start_message_id,
            download_path=self.download_path or base.download_path,
            delay_between_downloads=self.delay_between_downloads,
            allowed_extensions=list(self.allowed_extensions_set)
            or list(base.allowed_extensions_set),
            state_file=base.state_file,
            ignored_log_file=base.ignored_log_file,
            imported_history_file=base.imported_history_file,
            database_file=base.database_file,
            global_download_interval=base.global_download_interval,
            interval_jitter_percent=base.interval_jitter_percent,
            files_per_turn=base.files_per_turn,
            max_downloads_per_session=base.max_downloads_per_session,
            max_concurrent_downloads=base.max_concurrent_downloads,
            auto_check_enabled=base.auto_check_enabled,
            auto_check_interval_minutes=base.auto_check_interval_minutes,
            minimize_to_tray=base.minimize_to_tray,
            check_on_startup=base.check_on_startup,
            search_history_limit=base.search_history_limit,
            calibre_library_path=(
                self.calibre_library_path if self.import_to_calibre else ""
            ),
            calibredb_path=base.calibredb_path,
            ebook_meta_path=base.ebook_meta_path,
            calibre_log_file=base.calibre_log_file,
            base_dir=base.base_dir,
        )


class ConfigRepository:
    """Responsável por ler e persistir AppConfig em config.ini (+ settings SQLite opcional)."""

    def __init__(self, config_path: str, db_path: Optional[str] = None) -> None:
        self.config_path = os.path.abspath(config_path)
        self.base_dir = os.path.dirname(self.config_path)
        self.db_path = db_path

    def load(self) -> AppConfig:
        if not os.path.exists(self.config_path):
            raise FileNotFoundError(
                f"Arquivo de configuração não encontrado: {self.config_path}"
            )

        parser = configparser.ConfigParser()
        parser.read(self.config_path, encoding="utf-8")

        raw_exts = parser.get(
            "download",
            "allowed_extensions",
            fallback=".epub,.pdf,.mobi,.azw3,.cbr,.cbz",
        )
        exts = [e.strip().lower() for e in raw_exts.split(",") if e.strip()]

        db_file = parser.get(
            "database",
            "file",
            fallback=parser.get(
                "download", "database_file", fallback="telegram_downloads.db"
            ),
        ).strip()

        env_api_id = os.environ.get("TELEGRAM_API_ID", "").strip()
        env_api_hash = os.environ.get("TELEGRAM_API_HASH", "").strip()
        api_id = (
            int(env_api_id)
            if env_api_id.isdigit()
            else parser.getint("telegram", "api_id", fallback=0)
        )
        api_hash = env_api_hash or parser.get("telegram", "api_hash", fallback="").strip()

        cfg = AppConfig(
            api_id=api_id,
            api_hash=api_hash,
            channel_id=parser.getint("download", "channel_id", fallback=0),
            default_start_message_id=parser.getint(
                "download", "default_start_message_id", fallback=1
            ),
            download_path=parser.get("download", "download_path", fallback="").strip(),
            delay_between_downloads=parser.getint(
                "download", "delay_between_downloads", fallback=2
            ),
            allowed_extensions=exts,
            state_file=parser.get(
                "download", "state_file", fallback="download_state.json"
            ).strip(),
            ignored_log_file=parser.get(
                "download", "ignored_log_file", fallback="ignored_files.jsonl"
            ).strip(),
            imported_history_file=parser.get(
                "download", "imported_history_file", fallback="imported_history.jsonl"
            ).strip(),
            database_file=self.db_path or db_file,
            global_download_interval=parser.getint(
                "scheduler", "global_download_interval", fallback=3
            ),
            interval_jitter_percent=parser.getint(
                "scheduler", "interval_jitter_percent", fallback=25
            ),
            files_per_turn=parser.getint("scheduler", "files_per_turn", fallback=1),
            max_downloads_per_session=parser.getint(
                "scheduler", "max_downloads_per_session", fallback=0
            ),
            max_concurrent_downloads=parser.getint(
                "scheduler", "max_concurrent_downloads", fallback=2
            ),
            auto_check_enabled=parser.getboolean(
                "scheduler", "auto_check_enabled", fallback=False
            ),
            auto_check_interval_minutes=parser.getint(
                "scheduler", "auto_check_interval_minutes", fallback=30
            ),
            minimize_to_tray=parser.getboolean(
                "scheduler", "minimize_to_tray", fallback=True
            ),
            check_on_startup=parser.getboolean(
                "scheduler", "check_on_startup", fallback=False
            ),
            mark_read_after_download=parser.getboolean(
                "scheduler", "mark_read_after_download", fallback=False
            ),
            search_history_limit=parser.getint("search", "history_limit", fallback=30),
            calibre_library_path=parser.get("calibre", "library_path", fallback="").strip(),
            calibredb_path=parser.get("calibre", "calibredb_path", fallback="calibredb").strip(),
            ebook_meta_path=parser.get("calibre", "ebook_meta_path", fallback="ebook-meta").strip(),
            calibre_log_file=parser.get(
                "calibre", "log_file", fallback="calibre_duplicates.log"
            ).strip(),
            base_dir=self.base_dir,
        )

        # Quando integrado ao banco unificado, sobrepõe preferências não secretas
        if self.db_path:
            from media_management.database import UnifiedDatabase

            try:
                with UnifiedDatabase(self.db_path) as udb:
                    for field_name in (
                        "global_download_interval",
                        "interval_jitter_percent",
                        "files_per_turn",
                        "max_downloads_per_session",
                        "max_concurrent_downloads",
                        "auto_check_enabled",
                        "auto_check_interval_minutes",
                        "minimize_to_tray",
                        "check_on_startup",
                        "mark_read_after_download",
                        "search_history_limit",
                        "calibredb_path",
                        "ebook_meta_path",
                    ):
                        prefix = (
                            "calibre_"
                            if field_name in {"calibredb_path", "ebook_meta_path"}
                            else "tg_scheduler_"
                        )
                        if field_name == "search_history_limit":
                            prefix = "tg_"
                        val = udb.finder.get_setting(f"{prefix}{field_name}", None)
                        if val is not None:
                            cur = getattr(cfg, field_name)
                            if isinstance(cur, bool):
                                setattr(cfg, field_name, bool(val))
                            elif isinstance(cur, int):
                                setattr(cfg, field_name, int(val))
                            else:
                                setattr(cfg, field_name, str(val))
            except Exception:
                pass
        return cfg

    def save(self, config: AppConfig) -> None:
        parser = configparser.ConfigParser()
        parser["telegram"] = {
            "api_id": str(config.api_id),
            "api_hash": config.api_hash.strip(),
        }
        parser["database"] = {
            "file": (self.db_path or config.database_file.strip() or "telegram_downloads.db"),
        }
        if self.db_path:
            from media_management.database import UnifiedDatabase

            with UnifiedDatabase(self.db_path) as udb:
                udb.finder.set_many_settings(
                    {
                        "tg_scheduler_global_download_interval": max(0, config.global_download_interval),
                        "tg_scheduler_interval_jitter_percent": min(90, max(0, config.interval_jitter_percent)),
                        "tg_scheduler_files_per_turn": max(1, config.files_per_turn),
                        "tg_scheduler_max_downloads_per_session": max(0, config.max_downloads_per_session),
                        "tg_scheduler_max_concurrent_downloads": max(1, config.max_concurrent_downloads),
                        "tg_scheduler_auto_check_enabled": bool(config.auto_check_enabled),
                        "tg_scheduler_auto_check_interval_minutes": max(1, config.auto_check_interval_minutes),
                        "tg_scheduler_minimize_to_tray": bool(config.minimize_to_tray),
                        "tg_scheduler_check_on_startup": bool(config.check_on_startup),
                        "tg_scheduler_mark_read_after_download": bool(config.mark_read_after_download),
                        "tg_search_history_limit": max(1, config.search_history_limit),
                        "calibre_calibredb_path": config.calibredb_path.strip() or "calibredb",
                        "calibre_ebook_meta_path": config.ebook_meta_path.strip() or "ebook-meta",
                    }
                )
        else:
            parser["scheduler"] = {
                "global_download_interval": str(max(0, config.global_download_interval)),
                "interval_jitter_percent": str(
                    min(90, max(0, config.interval_jitter_percent))
                ),
                "files_per_turn": str(max(1, config.files_per_turn)),
                "max_downloads_per_session": str(max(0, config.max_downloads_per_session)),
                "max_concurrent_downloads": str(max(1, config.max_concurrent_downloads)),
                "auto_check_enabled": "true" if config.auto_check_enabled else "false",
                "auto_check_interval_minutes": str(
                    max(1, config.auto_check_interval_minutes)
                ),
                "minimize_to_tray": "true" if config.minimize_to_tray else "false",
                "check_on_startup": "true" if config.check_on_startup else "false",
                "mark_read_after_download": "true" if config.mark_read_after_download else "false",
            }
            parser["search"] = {
                "history_limit": str(max(1, config.search_history_limit)),
            }
            parser["calibre"] = {
                "calibredb_path": config.calibredb_path.strip() or "calibredb",
                "ebook_meta_path": config.ebook_meta_path.strip() or "ebook-meta",
            }

        with open(self.config_path, "w", encoding="utf-8") as fh:
            parser.write(fh)

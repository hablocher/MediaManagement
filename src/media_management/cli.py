"""CLI unificado do MediaManagement."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from media_management.database import migrate_legacy_dbs
from media_management.finder.file_picker import pick_random_file_with_zip_support
from media_management.paths import get_default_db_path


def _cmd_gui(_args: argparse.Namespace) -> int:
    from media_management.ui.main_window import main as gui_main

    return gui_main()


def _cmd_migrate(args: argparse.Namespace) -> int:
    report = migrate_legacy_dbs(
        target_db_path=args.target_db,
        finder_db_path=args.finder_db,
        telegram_db_path=args.telegram_db,
    )
    print(f"Banco unificado: {report.target_db}")
    print(f"Total de linhas migradas: {report.total_rows}")
    if report.finder_copied:
        print("Finder:")
        for table, count in report.finder_copied.items():
            print(f"  - {table}: {count}")
    if report.telegram_copied:
        print("Telegram:")
        for table, count in report.telegram_copied.items():
            print(f"  - {table}: {count}")
    for warn in report.warnings:
        print(f"AVISO: {warn}", file=sys.stderr)
    return 0


def _cmd_pick(args: argparse.Namespace) -> int:
    folders = [str(Path(f)) for f in args.folders]
    result = pick_random_file_with_zip_support(
        folders,
        exclude_prefix=args.exclude_prefix,
        keywords=args.keyword or None,
    )
    chosen = result[0] if isinstance(result, tuple) else result
    if isinstance(chosen, dict):
        chosen = chosen.get("file_path")
    if not chosen:
        print("Nenhum arquivo encontrado.", file=sys.stderr)
        return 1
    print(chosen)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="media-cli",
        description="CLI unificado do MediaManagement (Telegram/Calibre + Media Finder).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gui = sub.add_parser("gui", help="Abre a interface gráfica PyQt6.")
    p_gui.set_defaults(func=_cmd_gui)

    p_migrate = sub.add_parser(
        "migrate",
        help="Migra bancos SQLite legados (somente leitura) para o banco unificado.",
    )
    p_migrate.add_argument(
        "--target-db",
        default=str(get_default_db_path()),
        help="Caminho do banco unificado de destino (padrão: media_management.db).",
    )
    p_migrate.add_argument("--finder-db", help="Caminho para media_finder.db legado.")
    p_migrate.add_argument("--telegram-db", help="Caminho para telegram_downloads.db legado.")
    p_migrate.set_defaults(func=_cmd_migrate)

    p_pick = sub.add_parser("pick", help="Seleciona um arquivo aleatório nas pastas informadas.")
    p_pick.add_argument("folders", nargs="+", help="Pastas onde procurar arquivos.")
    p_pick.add_argument("--exclude-prefix", default="_L_", help="Prefixos a excluir.")
    p_pick.add_argument("--keyword", action="append", help="Palavra-chave de filtro (repetível).")
    p_pick.set_defaults(func=_cmd_pick)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

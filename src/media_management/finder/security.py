"""Utilitários de segurança para extração de arquivos e validação de entrada."""

import os
import re
import zipfile
from pathlib import Path
from typing import Optional

# Limites seguros contra decompression bombs (Zip/RAR bombs)
MAX_ARCHIVE_MEMBERS = 10_000
MAX_ARCHIVE_TOTAL_BYTES = 500 * 1024 * 1024  # 500 MB
MAX_ARCHIVE_MEMBER_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_IMAGE_ENTRY_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_POSTER_DOWNLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

_POSTER_PATH_RE = re.compile(r"^/[A-Za-z0-9._/-]+$")
_SAFE_EXT_RE = re.compile(r"^\.[A-Za-z0-9_-]{1,20}$")


def resolve_safe_member_path(dest_dir: str, member_name: str) -> Path:
    """Resolve o caminho de destino de um membro de arquivo e impede path traversal (Zip Slip).

    Args:
        dest_dir: Diretório raiz permitido para extração.
        member_name: Caminho relativo do membro dentro do arquivo compactado.

    Returns:
        Path absoluto validado dentro de ``dest_dir``.

    Raises:
        ValueError: Se o membro tentar escapar de ``dest_dir``.
    """
    base_path = Path(dest_dir).resolve()
    target_path = (base_path / member_name).resolve()
    try:
        target_path.relative_to(base_path)
    except ValueError as exc:
        raise ValueError(
            f"Caminho inseguro detectado no arquivo compactado (Zip Slip): {member_name!r}"
        ) from exc
    return target_path


def safe_extract_zip_member(
    zip_file: zipfile.ZipFile,
    member_name: str,
    dest_dir: str,
    max_member_bytes: int = MAX_ARCHIVE_MEMBER_BYTES,
) -> str:
    """Extrai um único membro de um ``ZipFile`` com proteção contra Zip Slip e Zip Bomb.

    Args:
        zip_file: Instância aberta de ``zipfile.ZipFile``.
        member_name: Nome do membro dentro do ZIP.
        dest_dir: Diretório de destino.
        max_member_bytes: Tamanho máximo descompactado permitido para o membro.

    Returns:
        Caminho absoluto do arquivo extraído.
    """
    info = zip_file.getinfo(member_name)
    if info.file_size > max_member_bytes:
        raise ValueError(
            f"Membro '{member_name}' excede o tamanho máximo permitido "
            f"({info.file_size} > {max_member_bytes} bytes)."
        )

    target_path = resolve_safe_member_path(dest_dir, info.filename)
    if info.is_dir():
        target_path.mkdir(parents=True, exist_ok=True)
        return str(target_path)

    target_path.parent.mkdir(parents=True, exist_ok=True)
    bytes_written = 0
    with zip_file.open(info, "r") as src, open(target_path, "wb") as dst:
        while True:
            chunk = src.read(64 * 1024)
            if not chunk:
                break
            bytes_written += len(chunk)
            if bytes_written > max_member_bytes:
                dst.close()
                if target_path.exists():
                    target_path.unlink(missing_ok=True)
                raise ValueError(
                    f"Membro '{member_name}' excede o limite de bytes durante descompactação."
                )
            dst.write(chunk)
    return str(target_path)


def safe_extract_zip(
    zip_path: str,
    dest_dir: str,
    max_members: int = MAX_ARCHIVE_MEMBERS,
    max_total_bytes: int = MAX_ARCHIVE_TOTAL_BYTES,
    max_member_bytes: int = MAX_ARCHIVE_MEMBER_BYTES,
) -> None:
    """Extrai um arquivo ZIP com validação contra Zip Slip e Zip Bomb."""
    with zipfile.ZipFile(zip_path, "r") as zip_file:
        members = zip_file.infolist()
        if len(members) > max_members:
            raise ValueError(
                f"Arquivo ZIP excede o número máximo de itens ({len(members)} > {max_members})."
            )

        total_size = sum(m.file_size for m in members)
        if total_size > max_total_bytes:
            raise ValueError(
                f"Arquivo ZIP excede o tamanho máximo descompactado "
                f"({total_size} > {max_total_bytes} bytes)."
            )

        for member in members:
            safe_extract_zip_member(
                zip_file, member.filename, dest_dir, max_member_bytes=max_member_bytes
            )


def safe_extract_rar(
    rar_path: str,
    dest_dir: str,
    max_members: int = MAX_ARCHIVE_MEMBERS,
    max_total_bytes: int = MAX_ARCHIVE_TOTAL_BYTES,
    max_member_bytes: int = MAX_ARCHIVE_MEMBER_BYTES,
) -> None:
    """Extrai um arquivo RAR com validação contra path traversal e decompression bomb."""
    import rarfile

    with rarfile.RarFile(rar_path, "r") as rar_file:
        members = rar_file.infolist()
        if len(members) > max_members:
            raise ValueError(
                f"Arquivo RAR excede o número máximo de itens ({len(members)} > {max_members})."
            )

        total_size = sum(m.file_size for m in members)
        if total_size > max_total_bytes:
            raise ValueError(
                f"Arquivo RAR excede o tamanho máximo descompactado "
                f"({total_size} > {max_total_bytes} bytes)."
            )

        for member in members:
            if member.file_size > max_member_bytes:
                raise ValueError(
                    f"Membro RAR '{member.filename}' excede o tamanho máximo permitido."
                )
            resolve_safe_member_path(dest_dir, member.filename)

        for member in members:
            target_path = resolve_safe_member_path(dest_dir, member.filename)
            if member.isdir():
                target_path.mkdir(parents=True, exist_ok=True)
                continue
            target_path.parent.mkdir(parents=True, exist_ok=True)
            bytes_written = 0
            with rar_file.open(member, "r") as src, open(target_path, "wb") as dst:
                while True:
                    chunk = src.read(64 * 1024)
                    if not chunk:
                        break
                    bytes_written += len(chunk)
                    if bytes_written > max_member_bytes:
                        dst.close()
                        if target_path.exists():
                            target_path.unlink(missing_ok=True)
                        raise ValueError(
                            f"Membro RAR '{member.filename}' excede o limite de bytes."
                        )
                    dst.write(chunk)


def validate_poster_path(poster_path: Optional[str]) -> bool:
    """Valida caminho relativo de imagem retornado pela API do TMDb."""
    if not poster_path or not isinstance(poster_path, str):
        return False
    if ".." in poster_path or "\\" in poster_path:
        return False
    return bool(_POSTER_PATH_RE.match(poster_path))


def is_safe_extension(file_ext: str) -> bool:
    """Valida se uma extensão de arquivo contém apenas caracteres seguros."""
    if not file_ext or not isinstance(file_ext, str):
        return False
    return bool(_SAFE_EXT_RE.match(file_ext))


def sanitize_filename(name: str) -> str:
    """Retorna apenas o nome base seguro de um arquivo, sem diretórios."""
    return os.path.basename(name)

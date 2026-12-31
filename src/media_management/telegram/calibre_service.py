"""Integração com o Calibre (ebook-meta e calibredb) e detecção de duplicatas."""

from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import unicodedata
import urllib.parse
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from media_management.telegram.config import AppConfig

LogCallback = Callable[[str], None]

_CATALOG_CACHE_LOCK = threading.Lock()
_CATALOG_CACHE: Dict[str, Tuple[float, "CalibreCatalog"]] = {}
_CATALOG_CACHE_TTL_SECONDS = 120.0


def invalidate_catalog_cache(library_path: Optional[str] = None) -> None:
    """Invalida o cache em memória do catálogo Calibre."""
    with _CATALOG_CACHE_LOCK:
        if library_path:
            key = os.path.normcase(os.path.abspath(library_path))
            _CATALOG_CACHE.pop(key, None)
        else:
            _CATALOG_CACHE.clear()


def normalize_text(text: str) -> str:
    """Normaliza texto para comparação tolerante (sem acentos, minúsculo, alfanumérico)."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-zA-Z0-9]+", " ", stripped).strip().lower()
    return cleaned


@dataclass
class CalibreImportResult:
    """Resultado da tentativa de importação de um arquivo no Calibre."""

    status: str  # "imported" | "duplicate" | "skipped" | "error"
    message: str
    matched_ids: Optional[List[int]] = None


class CalibreCatalog:
    """Índice em memória da biblioteca Calibre para verificação rápida durante varreduras."""

    def __init__(self, books: List[dict]) -> None:
        self.books = books
        self._by_title_norm: Dict[str, List[dict]] = {}
        self._entries: List[tuple[dict, str, str, frozenset[str], int]] = []
        for book in books:
            title_raw = str(book.get("title", "")).strip()
            authors_raw = str(book.get("authors", "")).strip()
            title_norm = normalize_text(title_raw)
            # Título principal antes de subtítulo (:, —, – ou " - ")
            short_title_raw = re.split(r"\s*(?::|—|–|\s-\s)\s*", title_raw, maxsplit=1)[0]
            short_title_norm = normalize_text(short_title_raw)
            authors_norm = normalize_text(authors_raw)
            size = int(book.get("size") or 0)
            tokens = frozenset(
                tok for tok in (f"{short_title_norm} {authors_norm}").split() if len(tok) >= 3
            )

            if title_norm:
                self._by_title_norm.setdefault(title_norm, []).append(book)
            if short_title_norm and short_title_norm != title_norm:
                self._by_title_norm.setdefault(short_title_norm, []).append(book)
            self._entries.append((book, title_norm, short_title_norm, tokens, size))

    def __len__(self) -> int:
        return len(self.books)

    @staticmethod
    def _size_matches(file_size: int, book_size: int, ratio: float, min_bytes: int) -> bool:
        if file_size <= 0 or book_size <= 0:
            return False
        tolerance = max(min_bytes, int(file_size * ratio))
        return abs(book_size - file_size) <= tolerance

    def find_match_by_filename(
        self, filename: str, file_size: int = 0
    ) -> Optional[dict]:
        """Tenta encontrar um livro correspondente na biblioteca a partir do nome e tamanho.

        Estratégias (em ordem de precisão):
        1. Correspondência exata pelo título completo ou título principal (antes de ':').
        2. Para nomes com underscores ou subtítulos ausentes, filtra por tamanho compatível
           (5% ou 50 KB) e verifica se o título principal está contido no nome normalizado
           ou se há alta sobreposição de palavras-chave (≥ 70%).
        """
        stem = os.path.splitext(filename)[0]
        stem_norm = normalize_text(stem)
        if not stem_norm:
            return None

        # Segmentos separados por " - ", " — " ou " – "
        parts = [
            normalize_text(p)
            for p in re.split(r"\s+(?:-|—|–)\s+", stem)
            if p.strip()
        ]
        candidates_to_check: List[str] = []
        if parts:
            candidates_to_check.append(parts[0])
            if len(parts) > 1:
                candidates_to_check.append(parts[-1])
        if stem_norm not in candidates_to_check:
            candidates_to_check.append(stem_norm)

        # 1. Match exato (título completo ou título principal antes de ':')
        seen_ids: set[int] = set()
        for key in candidates_to_check:
            if not key or len(key) < 3:
                continue
            matches = self._by_title_norm.get(key)
            if not matches:
                continue
            if file_size > 0:
                for book in matches:
                    book_id = int(book.get("id", -1))
                    if book_id in seen_ids:
                        continue
                    seen_ids.add(book_id)
                    book_size = int(book.get("size") or 0)
                    if self._size_matches(file_size, book_size, ratio=0.10, min_bytes=100 * 1024):
                        return book
            else:
                return matches[0]

        # 2. Match tolerante guiado pelo tamanho do arquivo (captura underscores e subtítulos)
        if file_size > 0:
            stem_tokens = frozenset(tok for tok in stem_norm.split() if len(tok) >= 3)
            stem_padded = f" {stem_norm} "
            best_book: Optional[dict] = None
            best_score = 0.0

            for book, title_norm, short_title_norm, book_tokens, book_size in self._entries:
                if not self._size_matches(file_size, book_size, ratio=0.05, min_bytes=50 * 1024):
                    continue

                # 2a. Título principal inteiro contido no nome do arquivo normalizado
                if short_title_norm and len(short_title_norm) >= 5:
                    if f" {short_title_norm} " in stem_padded:
                        return book

                # 2b. Sobreposição de palavras entre título principal e arquivo
                short_tokens = frozenset(
                    tok for tok in short_title_norm.split() if len(tok) >= 3
                )
                if short_tokens and len(short_tokens) >= 2:
                    overlap_short = len(short_tokens & stem_tokens) / len(short_tokens)
                    if overlap_short >= 0.80:
                        return book

                # 2c. Sobreposição geral (título principal + autor)
                if book_tokens and stem_tokens:
                    overlap = len(book_tokens & stem_tokens) / len(book_tokens)
                    if overlap >= 0.70 and overlap > best_score:
                        best_score = overlap
                        best_book = book

            if best_book is not None:
                return best_book

        return None


class CalibreService:
    """Encapsula chamadas CLI ao ebook-meta e calibredb."""

    def __init__(
        self, config: AppConfig, log_callback: Optional[LogCallback] = None
    ) -> None:
        self.config = config
        self._log = log_callback or print

    def _emit(self, message: str) -> None:
        self._log(message)

    def extract_book_metadata(self, file_path: str) -> dict:
        """Extrai metadados do arquivo de livro usando ebook-meta CLI."""
        meta: dict = {"file_size": os.path.getsize(file_path)}
        try:
            result = subprocess.run(
                [self.config.ebook_meta_path, file_path],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            for line in result.stdout.splitlines():
                if ":" in line:
                    key, _, value = line.partition(":")
                    k = key.strip().lower()
                    v = value.strip()
                    if v and v.lower() not in ("unknown", "none", ""):
                        meta[k] = v
        except FileNotFoundError:
            self._emit(
                f"[CALIBRE] Aviso: '{self.config.ebook_meta_path}' não encontrado. "
                "Extração de metadados pulada."
            )
        except Exception as exc:
            self._emit(
                f"[CALIBRE] Aviso ao extrair metadados de "
                f"'{os.path.basename(file_path)}': {exc}"
            )
        return meta

    def list_books(self, search_query: str = "") -> List[dict]:
        """Executa calibredb list com query opcional e retorna lista de livros."""
        if not self.config.calibre_library_path:
            return []
        cmd = [
            self.config.calibredb_path,
            "list",
            "--with-library",
            self.config.calibre_library_path,
            "--fields",
            "id,title,authors,isbn,size",
            "--for-machine",
        ]
        if search_query:
            cmd.extend(["--search", search_query])
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if result.returncode == 0 and result.stdout.strip():
                data = json.loads(result.stdout)
                if isinstance(data, list):
                    return data
            if result.returncode != 0:
                err = (result.stderr or result.stdout or "").strip()
                if err:
                    self._emit(f"[CALIBRE] calibredb list falhou: {err}")
        except FileNotFoundError:
            self._emit(
                f"[CALIBRE] Aviso: '{self.config.calibredb_path}' não encontrado."
            )
        except Exception as exc:
            self._emit(f"[CALIBRE] Erro ao buscar na biblioteca: {exc}")
        return []

    def _run_subprocess_cancellable(
        self,
        cmd: List[str],
        timeout: int,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[int, str, str]:
        """Executa subprocesso com suporte a cancelamento cooperativo imediato."""
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        deadline = time.monotonic() + timeout
        while True:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise InterruptedError("Subprocesso interrompido pelo usuário.")
            try:
                stdout, stderr = proc.communicate(timeout=0.15)
                return proc.returncode, stdout or "", stderr or ""
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    proc.kill()
                    proc.communicate()
                    raise subprocess.TimeoutExpired(cmd, timeout)

    def _read_catalog_from_metadata_db(self) -> List[dict]:
        """Lê o catálogo diretamente de metadata.db em modo somente leitura (mode=ro).

        Funciona mesmo com o Calibre aberto (quando 'calibredb list' é bloqueado)
        e é muito mais rápido que invocar o CLI.
        """
        db_path = os.path.join(self.config.calibre_library_path, "metadata.db")
        if not os.path.exists(db_path):
            return []
        uri = "file:" + urllib.parse.quote(db_path.replace("\\", "/"), safe=":/") + "?mode=ro"
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=5)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT
                    b.id AS id,
                    b.title AS title,
                    COALESCE(GROUP_CONCAT(DISTINCT a.name), '') AS authors,
                    COALESCE(MAX(d.uncompressed_size), 0) AS size,
                    COALESCE(MAX(CASE WHEN i.type = 'isbn' THEN i.val END), '') AS isbn
                FROM books b
                LEFT JOIN books_authors_link bal ON bal.book = b.id
                LEFT JOIN authors a ON a.id = bal.author
                LEFT JOIN data d ON d.book = b.id
                LEFT JOIN identifiers i ON i.book = b.id
                GROUP BY b.id
                """
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as exc:
            self._emit(f"[CALIBRE] Aviso ao ler metadata.db (somente leitura): {exc}")
            return []
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def load_catalog(
        self,
        force_refresh: bool = False,
        ttl_seconds: float = _CATALOG_CACHE_TTL_SECONDS,
    ) -> Optional[CalibreCatalog]:
        """Carrega o catálogo da biblioteca Calibre em memória com cache TTL.

        Tenta primeiro leitura direta somente-leitura de metadata.db (funciona
        mesmo com o Calibre aberto) e usa 'calibredb list' como fallback.
        """
        if not self.config.calibre_library_path:
            self._emit(
                "[CALIBRE] Biblioteca não configurada; verificação no Calibre ignorada."
            )
            return None

        key = os.path.normcase(os.path.abspath(self.config.calibre_library_path))
        if not force_refresh and ttl_seconds > 0:
            with _CATALOG_CACHE_LOCK:
                cached = _CATALOG_CACHE.get(key)
                if cached and (time.monotonic() - cached[0]) <= ttl_seconds:
                    self._emit(
                        f"[CALIBRE] Catálogo reutilizado do cache ({len(cached[1])} livro(s))."
                    )
                    return cached[1]

        self._emit("[CALIBRE] Carregando catálogo da biblioteca para conferência...")
        books = self._read_catalog_from_metadata_db()
        source_label = "metadata.db (somente leitura)"
        if not books:
            books = self.list_books()
            source_label = "calibredb list"

        if not books:
            self._emit(
                "[CALIBRE] Nenhum livro retornado ou biblioteca inacessível."
            )
            return None
        catalog = CalibreCatalog(books)
        with _CATALOG_CACHE_LOCK:
            _CATALOG_CACHE[key] = (time.monotonic(), catalog)
        self._emit(
            f"[CALIBRE] Catálogo carregado com {len(catalog)} livro(s) via {source_label}."
        )
        return catalog

    def add_to_library(
        self,
        file_path: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> CalibreImportResult:
        """Verifica duplicatas no Calibre e adiciona o livro caso não exista."""
        if not self.config.calibre_library_path:
            msg = (
                "[CALIBRE] Aviso: 'library_path' não configurado em config.ini. "
                "Integração Calibre pulada."
            )
            self._emit(msg)
            return CalibreImportResult(status="skipped", message=msg)

        basename = os.path.basename(file_path)
        self._emit(f"[CALIBRE] Verificando '{basename}'...")
        meta = self.extract_book_metadata(file_path)
        file_size = int(meta.get("file_size", 0))
        matches: List[dict] = []

        # 1. Busca por ISBN
        isbn_raw = str(meta.get("isbn", "")).strip()
        if isbn_raw:
            isbn = re.sub(r"[^0-9Xx]", "", isbn_raw).upper()
            if len(isbn) >= 10:
                candidates = self.list_books(f"isbn:{isbn}")
                if candidates:
                    matches = candidates
                    self._emit(
                        f"[CALIBRE] Correspondência por ISBN ({isbn}): "
                        f"IDs {[c['id'] for c in candidates]}"
                    )

        # 2. Busca por título + autor + tamanho
        if not matches:
            title = str(meta.get("title", "")).strip()
            authors_raw = str(meta.get("author(s)", meta.get("authors", ""))).strip()
            first_author = (
                re.split(r"\s*[,&]\s*", authors_raw)[0].strip() if authors_raw else ""
            )

            if title and first_author:
                candidates = self.list_books(
                    f'title:"{title}" and authors:"{first_author}"'
                )
            elif title:
                candidates = self.list_books(f'title:"{title}"')
            else:
                candidates = []

            if candidates:
                if file_size > 0:
                    tolerance = max(50 * 1024, int(file_size * 0.05))
                    size_matched = [
                        c
                        for c in candidates
                        if abs(int(c.get("size", 0)) - file_size) <= tolerance
                    ]
                    if size_matched:
                        matches = size_matched
                        self._emit(
                            f"[CALIBRE] Correspondência por título+autor+tamanho: "
                            f"IDs {[c['id'] for c in size_matched]}"
                        )
                    else:
                        self._emit(
                            f"[CALIBRE] Título+autor encontrado "
                            f"(IDs {[c['id'] for c in candidates]}) mas tamanhos "
                            "diferem — tratando como edição distinta, adicionando."
                        )
                else:
                    matches = candidates
                    self._emit(
                        f"[CALIBRE] Correspondência por título+autor: "
                        f"IDs {[c['id'] for c in candidates]}"
                    )

        if matches:
            display_title = meta.get("title", basename)
            matched_ids = [int(m["id"]) for m in matches]
            msg = (
                f"[CALIBRE] Livro já existe na biblioteca: '{display_title}' "
                f"(IDs Calibre: {matched_ids})"
            )
            self._emit(msg)
            return CalibreImportResult(
                status="duplicate",
                message=msg,
                matched_ids=matched_ids,
            )

        # 3. Adiciona à biblioteca Calibre
        try:
            returncode, stdout, stderr = self._run_subprocess_cancellable(
                [
                    self.config.calibredb_path,
                    "add",
                    "--with-library",
                    self.config.calibre_library_path,
                    file_path,
                ],
                timeout=120,
                cancel_event=cancel_event,
            )
            if returncode == 0:
                invalidate_catalog_cache(self.config.calibre_library_path)
                self._emit(f"[CALIBRE] Adicionado com sucesso: '{basename}'")
                if stdout.strip():
                    self._emit(f"[CALIBRE]   {stdout.strip()}")
                try:
                    os.remove(file_path)
                    self._emit(
                        f"[CALIBRE] Arquivo removido da pasta de download: '{file_path}'"
                    )
                except OSError as rm_exc:
                    self._emit(
                        f"[CALIBRE] Aviso: não foi possível remover '{file_path}': {rm_exc}"
                    )
                return CalibreImportResult(
                    status="imported", message=f"Adicionado: {basename}"
                )
            else:
                err = stderr.strip() or stdout.strip()
                msg = f"[CALIBRE] Erro ao adicionar '{basename}': {err}"
                self._emit(msg)
                return CalibreImportResult(status="error", message=msg)
        except InterruptedError:
            msg = f"[CALIBRE] Importação interrompida pelo usuário: '{basename}'"
            self._emit(msg)
            return CalibreImportResult(status="skipped", message=msg)
        except FileNotFoundError:
            msg = (
                f"[CALIBRE] Erro: '{self.config.calibredb_path}' não encontrado. "
                "Verifique a instalação do Calibre."
            )
            self._emit(msg)
            return CalibreImportResult(status="error", message=msg)
        except Exception as exc:
            msg = f"[CALIBRE] Erro inesperado ao adicionar à biblioteca: {exc}"
            self._emit(msg)
            return CalibreImportResult(status="error", message=msg)

# Arquitetura Técnica — MediaManagement

Este documento descreve a arquitetura interna do `MediaManagement`, sua organização de pacotes, persistência unificada, concorrência na interface PyQt6 e empacotamento.

## Visão Geral

O `MediaManagement` unifica dois sistemas independentes em um único processo desktop PyQt6 com banco SQLite compartilhado em modo WAL:

```text
MediaManagementWindow (QMainWindow)
├── Telegram & Calibre (telegram_tabs/main_window.py)
│   └── TelegramConfigRepository -> UnifiedDatabase (media_management.db)
├── Media Finder (finder_tabs/picker_tab.py + dialogs.py)
│   └── FinderConfigManager + LibraryService -> UnifiedDatabase (media_management.db)
└── Biblioteca (finder_tabs/library_tab.py)
    └── LibraryService (FTS5, favoritos, estatísticas) -> UnifiedDatabase (media_management.db)
```

## Camada Central (`src/media_management/`)

| Arquivo | Responsabilidade |
| :--- | :--- |
| `paths.py` | Resolve caminhos tanto em modo desenvolvimento (`Path.cwd()`) quanto empacotado com PyInstaller (`sys.executable` / `sys._MEIPASS`). |
| `config.py` | Fábricas `create_telegram_config_repo()` e `create_finder_config_manager()`, garantindo que ambos os módulos apontem para o `media_management.db` unificado. |
| `database.py` | Define `UnifiedDatabase` (SQLite em modo WAL) e `migrate_legacy_dbs()` para migrar bancos legados em modo somente leitura (`mode=ro`). |
| `cli.py` | Entry point `media-cli` com subcomandos `gui`, `migrate` e `pick`. |

## Persistência Unificada (`media_management.db`)

Todos os dados do Telegram e do Media Finder ficam em um único arquivo SQLite configurado em modo WAL (`PRAGMA journal_mode=WAL`).

### Tabelas do Media Finder
- `settings` — configurações persistidas (espelhadas/importadas de `config.json`).
- `file_history` — histórico de arquivos selecionados.
- `read_files` — arquivos marcados como lidos por pasta (sincronizado com `read_files_tracker.json`).
- `cached_folders`, `cached_files` e índice virtual `cached_files_fts` (FTS5) — índice local para busca instantânea.
- `favorites` — arquivos favoritados com rótulo.
- `tags`, `file_tags` — tags por arquivo.
- `filter_presets` — presets de filtros salvos.
- `access_stats` — registro de aberturas para estatísticas de consumo.
- `tmdb_cache` — cache de metadados de filmes/séries TMDb.

### Tabelas do Telegram & Calibre
- `channels` — canais configurados e estado de monitoramento.
- `app_state` — estado global do agendador/aplicação.
- `imported_files` — arquivos já baixados/importados.
- `legacy_duplicates` — registros de duplicatas legadas.
- `ignored_files` — arquivos ignorados.
- `period_scans` e `period_scan_items` — resultados das varreduras por período.
- `search_history` — histórico de buscas globais.

## Módulo Media Finder (`src/media_management/finder/`)

| Módulo | Função |
| :--- | :--- |
| `file_picker.py` | Coleta de arquivos com filtros (prefixos, palavras-chave AND/OR, extensões e pastas ignoradas), suporte recursivo a ZIP/RAR e `open_folder()`. |
| `sequential_selector.py` | Detecção de coleções e numeração (decimal, volume, capítulo, romano) via `select_file_with_sequence_logic()`, retornando `(result_dict, info_dict)`. |
| `library_service.py` | Camada de aplicação sobre o banco do Finder: favoritos, tags, presets, busca FTS5, estatísticas e progresso por coleção. |
| `archive_extractor.py` | Extração de primeira imagem/capa via magic bytes (`ZIP`/`CBZ`, `RAR`/`CBR`, `PDF`, vídeos via `ffmpeg` e capas via `MoviePosterFetcher`). |
| `movie_poster.py` | Busca de capas na API TMDb usando `tmdb_api_key` ou `TMDB_API_KEY`. |
| `thumbnail_generator.py` | Geração de miniaturas e imagens padrão. |
| `cache_manager.py` | Cache de listagem de pastas em `.file_cache/`. |
| `file_loader.py` | Detecção de placeholders de nuvem (OneDrive / Google Drive). |
| `security.py` | Proteções contra Zip Slip, limites de tamanho em extração e download de capas. |

## Interface PyQt6 (`src/media_management/ui/`)

### `finder_tabs/`
- **`picker_tab.py`:**
  - Executa seleção de arquivo em `_PickWorker` (`QThread`) para não bloquear a interface.
  - Executa geração de prévia em `_PreviewWorker` (`QThread`) usando `ArchiveExtractor` (com fallback seguro para nome do arquivo).
  - Usa `QMovie` em `assets/spinning.gif` durante buscas e `assets/roulette.png` em repouso.
  - Mantém histórico numerado com `QToolButton` + `QMenu` para ações por item.
  - Respeita `open_file`, `open_folder`, `history_limit`, `keywords_match_all`, `use_sequence`, `process_zip`, `use_cache` e `enable_cloud_hydration`.
- **`dialogs.py`:** diálogos modulares PyQt6 (`AdvancedSettingsDialog`, `FavoritesDialog`, `InstantSearchDialog`, `PresetsDialog`, `ProgressDialog`, `StatsDialog`).
- **`library_tab.py`:** busca instantânea FTS5, favoritos e estatísticas com ações diretas (`Abrir`, `Abrir pasta`, `Favoritar`, `Remover`).

### `telegram_tabs/`
- Janela principal embarcada como aba (`MainWindow`), com abas para canais, downloads, varredura por período, busca global, histórico e configurações.
- Utiliza `styles.py` (`APP_STYLESHEET`) para o tema escuro global, alternável via botão **Tema** no Media Finder.

## Empacotamento (PyInstaller)

- `build_exe.cmd` executa `poetry run pyinstaller --noconfirm --clean MediaManagement.spec`.
- Os assets em `assets/` são resolvidos via `get_assets_dir()` (`sys._MEIPASS` no executável).
- Dados mutáveis (`config.ini`, `config.json`, `media_management.db`, `session_name.session`, `.file_cache/`) são resolvidos em relação à pasta do executável (`get_app_dir()`).

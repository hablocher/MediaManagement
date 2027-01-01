# Arquitetura Técnica — MediaManagement

Este documento descreve a arquitetura interna do `MediaManagement`, sua organização de pacotes, persistência SQLite em modo WAL, sistema de plugins e interface PyQt6.

## Visão Geral

O `MediaManagement` é um aplicativo desktop PyQt6 organizado por responsabilidade, com um único banco SQLite (`media_management.db`) em modo WAL:

```text
MediaManagementWindow (QMainWindow — tela cheia borderless, barra lateral + QStackedWidget)
├── Media Finder        (ui/finder_tabs/picker_tab.py + reading_list_tab.py + panels.py + history_panel.py)
├── Sugestão Telegram   (ui/suggestion_tab.py + telegram/suggestion_pool.py)
├── Telegram            (ui/telegram_tabs/main_window.py — Qt.WindowType.Widget)
├── Calibre             (ui/calibre_tab.py)
├── Bibliotecas         (ui/libraries_tab.py — YAC, Filmes, Séries, Desenhos)
├── Plugins             (ui/plugins_tab.py)
├── Dashboard           (ui/dashboard_tab.py — métricas, duplicatas, WatchTracker, Reindexar)
└── Nuvem               (ui/cloud_tab.py — WebDAV, Google Drive v3, OneDrive Graph)
```

## Camada Central (`src/media_management/`)

| Arquivo | Responsabilidade |
| :--- | :--- |
| `paths.py` | Resolve caminhos em desenvolvimento (`Path.cwd()`) e empacotado com PyInstaller (`sys.executable` / `sys._MEIPASS`). |
| `config.py` | Fábricas `create_telegram_config_repo()` e `create_finder_config_manager()` apontando para o `media_management.db`. |
| `database.py` | Define `UnifiedDatabase` (SQLite em modo WAL), aplicando automaticamente as migrações de schema. |
| `migrations.py` | Migrações versionadas (`v1`–`v3`): `calibre_libraries`, `media_type`/`ext`, `settings.namespace`, `media_items` e `media_items_fts`. |
| `security.py` | Proteções contra Zip Slip, validação de caminhos e limites de tamanho em extração e download. |
| `cli.py` | Entry point `media-cli` com subcomandos `gui` e `pick`. |

## Persistência (`media_management.db`)

Todos os dados e configurações não secretas são armazenados em um único arquivo SQLite (`PRAGMA journal_mode=WAL`).

### Tabelas Principais
- `schema_migrations` — controle de versão do schema.
- `settings` — configurações gerais do aplicativo, agendador, busca, temas e preferências do Finder (com `namespace`).
- `calibre_libraries` — bibliotecas Calibre cadastradas (nome, caminho e biblioteca padrão).
- `media_items` / `media_items_fts` — catálogo unificado com busca instantânea FTS5.
- `file_history`, `read_files`, `favorites`, `tags`, `file_tags`, `filter_presets`, `access_stats`, `tmdb_cache` — estado, histórico categorizado e métricas do Media Finder.
- `channels`, `app_state`, `imported_files`, `ignored_files`, `period_scans`, `period_scan_items`, `search_history`, `suggestion_pool` — estado, canais, histórico e pool de sugestões do Telegram.
- `plugin_configs`, `plugin_actions_log` — configuração JSON, prioridade, habilitação e auditoria/desfazer dos plugins pós-download.

## Módulos de Domínio

### `calibre/`
- `service.py` — wrapper para `calibredb` e `ebook-meta`.
- `picker.py` — sorteio aleatório somente leitura no `metadata.db` do Calibre com priorização de `cover.jpg`.

### `finder/`
- `file_picker.py` — varredura recursiva rápida com `os.scandir()`, filtros (prefixos, palavras-chave AND/OR, extensões e pastas ignoradas) e suporte a arquivos compactados.
- `sequential_selector.py` — detecção de coleções e numeração (inteiro, decimal, volume, capítulo, romano).
- `missing_issues.py` — análise de séries locais para detecção de edições faltantes e geração inteligente de consultas.
- `library_service.py` — favoritos, tags, presets, busca FTS5, estatísticas e progresso por coleção.
- `archive_extractor.py` — extração assíncrona de capa/miniatura (`ZIP`/`CBZ`, `RAR`/`CBR`, `PDF` via `pymupdf`, vídeos via `ffmpeg`, capas de ebooks `cover.jpg` e `MoviePosterFetcher`).
- `movie_poster.py` — consulta opcional à API TMDb via `TMDB_API_KEY`.
- `config_manager.py` — leitura e gravação de configurações exclusivamente via `UnifiedDatabase`.

### `telegram/`
- `config.py` — repositório `TelegramConfigRepository` (credenciais mínimas em `config.ini`/env + preferências no SQLite).
- `database.py` — operações de canais, histórico e varreduras no `UnifiedDatabase`.
- `concurrency.py` — controle de concorrência com redução automática para `1` em `FloodWaitError`.
- `file_utils.py` — verificação de espaço em disco e utilitários de arquivo.
- `telegram_service.py` — fachada compatível sobre os submódulos em `telegram/service/`:
  - `models.py` — dataclasses e tipos de resultado.
  - `client.py` — gerenciamento de conexão única `TelegramClient`.
  - `scanner.py` — download incremental e varredura por período.
  - `global_search.py` — busca global oficial (`messages.searchGlobal`) com filtro booleano local (`AND` / `OR`) em nome + legenda.
  - `downloader.py` — fila de downloads, *jitter* e tratamento conservador de `FloodWaitError`.

### `plugins/`
- `base.py` — contratos `PostDownloadPlugin`, `PluginContext` e `PluginResult`.
- `manager.py` — registro, persistência, execução ordenada por prioridade com **encadeamento** (quando um plugin retorna `action="moved"`, o próximo recebe o novo caminho), registro em `plugin_actions_log` e `undo_move()`.
- `builtin/`:
  - `calibre_importer.py` (`p=10`) — importação de ebooks para o Calibre.
  - `smart_organizer.py` (`p=20`) — organização em 3 camadas (séries existentes, heurística e IA opcional).
  - `comic_renamer.py` (`p=30`) — padronização `[L_]<Série> #<NNN> (<Ano>).<ext>` sem sobrescrever duplicatas.

### `integrations/`
- `pipeline.py` — indexação automática de novos arquivos no índice FTS5 do Finder.

## Interface PyQt6 (`src/media_management/ui/`)

- `main_window.py` — shell principal com barra lateral (`Media Finder`, `Sugestão Telegram`, `Telegram`, `Calibre`, `Plugins`), seletor de tema e botão `Sair (Esc)`.
- `theme.py` — sistema QSS unificado com múltiplos temas (escuro, claro, pastéis e intermediários).
- `unified_settings_dialog.py` — diálogo unificado de configurações.
- `finder_tabs/` — `picker_tab.py`, `panels.py`, `history_panel.py`, `workers.py` e `helpers.py`.
- `telegram_tabs/` — `main_window.py`, `download_tab.py`, `scan_tab.py`, `search_tab.py`, `history_tab.py`, `channels_tab.py`, `settings_tab.py`, `workers.py`, `styles.py`, `table_utils.py` e `single_instance.py`.
- `suggestion_tab.py` — sorteio e atualização do pool local de sugestões via busca global oficial.
- `calibre_tab.py` — CRUD de bibliotecas Calibre e configuração de executáveis CLI.
- `plugins_tab.py` — abas `Plugins Instalados` (com execução manual em arquivo/pasta), `Triagem Manual`, `Histórico & Desfazer` e `Edições Faltantes`.

## Empacotamento (PyInstaller)

- `build_exe.cmd` executa `poetry run pyinstaller --noconfirm --clean MediaManagement.spec`.
- Assets em `assets/` são resolvidos via `get_assets_dir()` (`sys._MEIPASS` no executável).
- Dados mutáveis (`config.ini`, `media_management.db`, `*.session`) são resolvidos em relação à pasta do executável (`get_app_dir()`).

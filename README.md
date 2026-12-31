# MediaManagement

Aplicação desktop unificada em **Python + PyQt6 + Telethon + SQLite (WAL)** que reúne dois projetos em uma única interface com banco de dados compartilhado (`media_management.db`):

- **Telegram & Calibre:** download multicanal com agendador Round-Robin anti-flood, busca global, varredura por período, histórico e integração opcional com bibliotecas **Calibre**.
- **Media Finder:** seleção aleatória e sequencial inteligente de arquivos locais e compactados (`.zip`, `.rar`, `.cbz`, `.cbr`), prévia rica em background (imagens, PDFs, quadrinhos, vídeos e capas TMDb), botão da roleta animado, log colorido com ajuste de fonte, histórico numerado com menu de ações, tema claro/escuro e diálogos modulares.
- **Biblioteca:** busca instantânea (SQLite FTS5), gerenciamento de favoritos, tags, presets e estatísticas de consumo.

> **Licença:** [PolyForm Noncommercial License 1.0.0](LICENSE) — consulte [NOTICE](NOTICE) e [COMMERCIAL.md](COMMERCIAL.md).

---

## Requisitos

- **Python** `>=3.11,<3.14` (consulte [pyproject.toml](pyproject.toml))
- **Poetry** (`2.x` recomendado)
- **Ferramentas externas opcionais:**
  - **UnRAR** (WinRAR ou `unrar` no `PATH`) para prévia e extração de arquivos `.rar`/`.cbr`.
  - **FFmpeg** no `PATH` para extração de frames de vídeos (`.mp4`, `.mkv`, `.avi`, etc.).
  - **Calibre** (`calibredb` e `ebook-meta`) para importação automática de ebooks do módulo Telegram.

## Instalação

```powershell
poetry install
```

Para mais detalhes sobre a arquitetura interna e os fluxos de dados, consulte [docs/ARQUITETURA.md](docs/ARQUITETURA.md).

## Configuração

1. Copie [config.ini.example](config.ini.example) para `config.ini` na raiz do projeto.
2. Configure `api_id` e `api_hash` do Telegram:
   - **Recomendado:** defina as variáveis de ambiente `TELEGRAM_API_ID` e `TELEGRAM_API_HASH`.
   - Alternativamente, preencha `api_id` e `api_hash` na seção `[telegram]` do `config.ini`.
   - O `config.ini` deve manter `[database] file = media_management.db` para usar o banco unificado.
   - Use `api_id = 0` enquanto não preencher suas credenciais (valores não numéricos como `SEU_API_ID` causam `ValueError` em `configparser.getint`).
3. *(Opcional)* Defina a variável de ambiente `TMDB_API_KEY` (ou `tmdb_api_key` em `[finder]` / `config.json`) para busca automática de capas de filmes e séries.
4. *(Opcional)* Caso migre do Media Finder legado, copie `config.json`, `read_files_tracker.json` e `.file_cache/` para a raiz do projeto.

> **Segurança:** nunca versione `config.ini`, `config.json`, `read_files_tracker.json`, `*.session`, `*.db*` ou chaves de API. Todos já estão listados em [.gitignore](.gitignore).

### Principais seções de `config.ini`

| Seção | Chaves | Descrição |
| :--- | :--- | :--- |
| `[telegram]` | `api_id`, `api_hash` | Credenciais da API oficial do Telegram (sobrescritas pelas variáveis de ambiente). |
| `[database]` | `file` | Caminho do banco SQLite unificado (`media_management.db`). |
| `[scheduler]` | `global_download_interval`, `interval_jitter_percent`, `files_per_turn`, `max_downloads_per_session`, `max_concurrent_downloads`, `auto_check_enabled`, `auto_check_interval_minutes`, `minimize_to_tray` | Controle de taxa com *jitter* e agendamento Round-Robin anti-flood. |
| `[search]` | `history_limit` | Limite de itens no histórico de buscas do Telegram. |
| `[calibre]` | `calibredb_path`, `ebook_meta_path` | Caminhos dos executáveis do Calibre. |
| `[finder]` | `tmdb_api_key` | Chave opcional da API TMDb para capas de filmes/séries. |

## Como executar

### Interface Gráfica (PyQt6)

```powershell
poetry run media-management
```

No Windows, você também pode executar ou dar duplo clique em [run_gui.cmd](run_gui.cmd).

### CLI (`media-cli`)

```powershell
# Ajuda geral
poetry run media-cli --help

# Abrir a interface gráfica PyQt6
poetry run media-cli gui

# Migrar bancos SQLite legados (somente leitura) para media_management.db
poetry run media-cli migrate --finder-db <media_finder.db> --telegram-db <telegram_downloads.db>

# Sortear um arquivo via terminal
poetry run media-cli pick <pasta1> [<pasta2> ...] --exclude-prefix "_L_" --keyword "batman"
```

## Funcionalidades da Interface

### 1. Aba **Telegram & Calibre**
- Gerenciamento de canais monitorados e status em tempo real.
- Fila de downloads com agendador Round-Robin, intervalos com *jitter* e tratamento conservador de `FloodWaitError` (redução automática de concorrência para `1`).
- Busca global (`messages.searchGlobal` via `client.iter_messages(None, ...)`), varredura por período e histórico de arquivos importados/ignorados/duplicados.
- Integração opcional com Calibre (`calibredb` / `ebook-meta`).

### 2. Aba **Media Finder**
- **Barra de ferramentas superior:**
  - **Configurações:** diálogo completo ([dialogs.py](src/media_management/ui/finder_tabs/dialogs.py)) com prefixos a excluir, limite de histórico (1–50), palavras-chave + AND/OR, extensões ignoradas, pastas ignoradas, abrir arquivo/pasta automaticamente, seleção sequencial, processar ZIP/RAR, uso de cache e hidratação de nuvem (OneDrive/Google Drive).
  - **Tema:** alternância imediata entre tema escuro e tema claro.
  - **Favoritos:** listagem, abertura de arquivo/pasta e remoção de favoritos.
  - **Buscar:** busca instantânea (SQLite FTS5) conforme digita, com ações de abrir arquivo/pasta e favoritar.
  - **Presets:** salvar a configuração atual, aplicar ou excluir presets persistidos no SQLite.
  - **Progresso:** exibição `[lidos/total - %]` por pasta com reset seletivo.
  - **Stats:** relatório consolidado de arquivos abertos, lidos, favoritos, coleções mais acessadas e atividade recente.
- **Pastas para Buscar:** lista com botões `+ Adicionar`, `- Remover` e `Limpar`, além do **botão da roleta** (`assets/roulette.png`) com animação (`assets/spinning.gif`) durante a busca.
- **Filtros rápidos:** modo (`Aleatório` / `Sequencial`), palavras-chave, checkbox `AND`, prefixos excluídos, extensões ignoradas e `Ignorar lidos`.
- **Log de Execução:** timestamps coloridos por nível (`info`, `success`, `warning`, `error`), botões `-` / `+` para tamanho da fonte e `Limpar log`.
- **Prévia em background:** extração assíncrona via `ArchiveExtractor` para imagens, PDFs, `.cbz`/`.cbr`/`.zip`/`.rar`, vídeos e capas TMDb.
- **Histórico numerado:** nomes curtos com tooltip do caminho completo e menu **`...`** por item (`Abrir arquivo`, `Abrir pasta`, `Marcar como lido`, `Favoritar / Desfavoritar`, `Copiar caminho`).
- **Barra de status inferior:** indica o estado atual (`Pronto`, `Buscando arquivo...`, erro/aviso).

### 3. Aba **Biblioteca**
- Busca instantânea FTS5, lista de favoritos e painel de estatísticas.
- Botões de **Abrir**, **Abrir pasta**, **Favoritar** e **Remover** (além de duplo clique para abrir).

## Migração dos Projetos Originais

Consulte o guia completo em [docs/MIGRACAO.md](docs/MIGRACAO.md). Em resumo, para migrar os bancos legados em modo somente leitura (sem alterar os originais):

```powershell
poetry run media-cli migrate --finder-db ..\search_random_file_and_pickup\media_finder.db --telegram-db ..\telegram\telegram_downloads.db
```

## Gerar Executável (Windows)

```powershell
.\build_exe.cmd
```

O script usa [MediaManagement.spec](MediaManagement.spec) com PyInstaller e gera `dist\MediaManagement\MediaManagement.exe`.

## Testes

No PowerShell (Windows):

```powershell
$env:QT_QPA_PLATFORM="offscreen"; poetry run pytest -v
```

No Linux/macOS:

```bash
QT_QPA_PLATFORM=offscreen poetry run pytest -v
```

> **Nota sobre testes:**
> - Os 3 testes em `tests/unit/finder/test_movie_poster.py::TestMoviePosterFetcherIntegration` exigem `TMDB_API_KEY` e acesso à internet.
> - O teste `tests/unit/test_database_migration.py::test_register_download_folder_in_finder_no_duplicates` assume ausência de `config.json` pré-populado na raiz do projeto.

## Estrutura do Projeto

```text
MediaManagement/
├── assets/                          # Imagens e animações (roulette.png, spinning.gif)
├── docs/                            # Documentação técnica detalhada
│   ├── ARQUITETURA.md               # Arquitetura, módulos e persistência unificada
│   └── MIGRACAO.md                  # Guia de migração e validação dos dados originais
├── src/media_management/
│   ├── cli.py                       # CLI unificado (gui, migrate, pick)
│   ├── config.py                    # Acesso unificado às configurações
│   ├── database.py                  # UnifiedDatabase (WAL) e migração legada
│   ├── paths.py                     # Resolução centralizada de caminhos (dev/PyInstaller)
│   ├── finder/                      # Backend do Media Finder (picker, cache, FTS5, prévia, etc.)
│   ├── telegram/                    # Backend do Telegram & Calibre (Telethon, scheduler, DB)
│   └── ui/
│       ├── main_window.py           # Janela principal PyQt6 com abas
│       ├── finder_tabs/             # Media Finder (picker_tab, library_tab, dialogs)
│       └── telegram_tabs/           # Abas do módulo Telegram & Calibre
├── tests/                           # Suíte pytest (unitários e integração)
├── build_exe.cmd                    # Script de build PyInstaller
├── config.ini.example               # Modelo de configuração
├── MediaManagement.spec             # Especificação PyInstaller
├── pyproject.toml                   # Dependências e configuração de ferramentas
└── run_gui.cmd                      # Atalho para iniciar a GUI no Windows
```

## Diretrizes de Segurança

- **Anti-ban Telegram:** utiliza apenas RPCs oficiais do cliente Telethon em conexão única, com *jitter* nos intervalos e redução automática de concorrência para `1` em `FloodWaitError`.
- **Segredos e dados locais:** `config.ini`, `config.json`, `read_files_tracker.json`, `*.session`, `*.db*` e `.file_cache/` são ignorados pelo Git.
- Consulte [AGENTS.md](AGENTS.md) para as regras do repositório.

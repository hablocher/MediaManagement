# MediaManagement

Aplicação desktop em **Python + PyQt6 + Telethon + SQLite (WAL)** para descoberta, seleção, download e organização de quadrinhos, livros e filmes em um único ambiente com banco de dados compartilhado (`media_management.db`).

> **Licença:** [PolyForm Noncommercial License 1.0.0](LICENSE) — consulte [NOTICE](NOTICE) e [COMMERCIAL.md](COMMERCIAL.md).

---

## Principais Módulos

### Media Finder
Seleção aleatória ou sequencial inteligente de arquivos locais e compactados (`.cbr`, `.cbz`, `.zip`, `.rar`, vídeos e PDFs), com busca rápida via SQLite FTS5, favoritos, presets, progresso por coleção, estatísticas, prévia assíncrona em background (imagens, quadrinhos, PDFs, vídeos via `ffmpeg` e capas via TMDb) e histórico categorizado (Quadrinhos, Filmes, Livros).

![Media Finder](docs/screenshots/media_finder.png)

### Sugestão Telegram
Descoberta aleatória de quadrinhos, livros e filmes usando a busca global oficial do Telegram (`messages.searchGlobal`) com pool local salvo no SQLite (`suggestion_pool`) para sortear sem penalizar a API.

![Sugestão Telegram](docs/screenshots/suggestion.png)

### Telegram
Download incremental multicanal com agendador Round-Robin anti-flood, varredura por período, busca global com operadores booleanos (`AND` / `OR`), gerenciamento de canais e histórico detalhado com nome do canal.

![Telegram](docs/screenshots/telegram.png)

### Calibre
Gerenciamento de múltiplas bibliotecas Calibre, configuração dos executáveis `calibredb` e `ebook-meta` e sorteio aleatório somente leitura de ebooks (`metadata.db`) com exibição de capa (`cover.jpg`).

![Calibre](docs/screenshots/calibre.png)

### Plugins Pós-Download e Edições Faltantes
Pipeline extensível de plugins encadeados por prioridade, com suporte a execução automática após downloads e execução manual em arquivo ou pasta:

- **Importador Calibre (`calibre_importer`, p=10):** importa ebooks baixados para a biblioteca Calibre configurada.
- **Organizador Inteligente (`smart_organizer`, p=20):** analisa a estrutura de pastas de destino (3 camadas: correspondência determinística de séries existentes, heurística de nomes e fallback opcional por IA via Gemini API) para mover quadrinhos e filmes.
- **Renomeador de Quadrinhos (`comic_renamer`, p=30):** padroniza nomes no formato `[L_]<Nome da Série> #<NNN> (<Ano>).<ext>` (suportando decimais como `#016.5`, preservando `L_` e extensão original, removendo tags de scan/duplicatas e sem sobrescrever arquivos existentes).
- **Edições Faltantes:** analisa a coleção local para identificar números ausentes e preencher buscas no Telegram.

> Todos os plugins destrutivos iniciam em modo *dry-run* (`simulate`) e registram ações em `plugin_actions_log` com suporte a **Desfazer** e **Triagem Manual**.

![Plugins](docs/screenshots/plugins.png)

---

## Temas

A interface suporta temas selecionáveis diretamente na barra lateral (persistidos no SQLite), incluindo opções escuras, claras, pastéis e intermediárias (como **Escuro**, **Claro**, **Pastel Pêssego**, **Ardósia Suave**, **Sépia / Areia** e **Nord Suave**).

## Requisitos

- **Python** `>=3.11,<3.14` (consulte [pyproject.toml](pyproject.toml))
- **Poetry** (`2.x` recomendado)
- **Ferramentas externas opcionais:**
  - **UnRAR** (`unrar` no `PATH`) para prévia e extração de arquivos `.rar`/`.cbr`.
  - **FFmpeg** no `PATH` para extração de frames de vídeos.
  - **Calibre** (`calibredb` e `ebook-meta`) para importação automática de ebooks.

## Instalação

```sh
poetry install
```

## Configuração

1. Copie [config.ini.example](config.ini.example) para `config.ini` na raiz do projeto.
2. Configure `api_id` e `api_hash` do Telegram:
   - **Recomendado:** defina as variáveis de ambiente `TELEGRAM_API_ID` e `TELEGRAM_API_HASH`.
   - Alternativamente, preencha `api_id` e `api_hash` na seção `[telegram]` do `config.ini` (use `api_id = 0` enquanto não preencher suas credenciais).
3. *(Opcional)* Defina `TMDB_API_KEY` para busca automática de capas de filmes e séries.
4. Todas as demais configurações (agendador, busca, bibliotecas Calibre, pastas do Finder, temas e plugins) são gerenciadas pela própria interface gráfica e salvas no banco `media_management.db`.

> **Segurança:** nunca versione `config.ini`, `*.session`, `*.db*` ou chaves de API. Todos já estão listados em [.gitignore](.gitignore).

### Seções de `config.ini`

| Seção | Chaves | Descrição |
| :--- | :--- | :--- |
| `[telegram]` | `api_id`, `api_hash` | Credenciais da API oficial do Telegram (sobrescritas pelas variáveis de ambiente). |
| `[database]` | `file` | Caminho do banco SQLite unificado (`media_management.db`). |

## Como Executar

### Interface Gráfica (PyQt6)

```sh
poetry run media-management
```

Opcionalmente, há o atalho [run_gui.cmd](run_gui.cmd) para Windows.

### CLI (`media-cli`)

```sh
# Ajuda geral
poetry run media-cli --help

# Abrir a interface gráfica PyQt6
poetry run media-cli gui

# Sortear um arquivo via terminal
poetry run media-cli pick <pasta1> [<pasta2> ...] --exclude-prefix "L_" --keyword "aventura"
```

## Gerar Executável

Em Windows, execute [build_exe.cmd](build_exe.cmd) (ou utilize diretamente o PyInstaller com [MediaManagement.spec](MediaManagement.spec)):

```sh
poetry run pyinstaller --noconfirm --clean MediaManagement.spec
```

## Testes

```sh
poetry run pytest -v
```

Em ambientes sem display gráfico (*headless*):

```sh
# Linux / macOS
QT_QPA_PLATFORM=offscreen poetry run pytest -v

# Windows (PowerShell)
$env:QT_QPA_PLATFORM="offscreen"; poetry run pytest -v
```

> Os testes de integração em `tests/unit/finder/test_movie_poster.py::TestMoviePosterFetcherIntegration` exigem `TMDB_API_KEY` e acesso à internet.

## Estrutura do Projeto

```text
MediaManagement/
├── assets/                          # Ícones e animações (roulette.png, spinning.gif)
├── docs/                            # Documentação técnica e screenshots
│   ├── ARQUITETURA.md               # Arquitetura, módulos e persistência SQLite
│   └── screenshots/                 # Capturas de tela da interface (dados fictícios)
├── src/media_management/
│   ├── cli.py                       # CLI (gui, pick)
│   ├── config.py                    # Fábricas de configuração unificadas
│   ├── database.py                  # UnifiedDatabase (SQLite em modo WAL)
│   ├── migrations.py                # Migrações versionadas de schema (v1–v3)
│   ├── paths.py                     # Resolução centralizada de caminhos (dev/PyInstaller)
│   ├── security.py                  # Proteções contra Zip Slip e limites de extração
│   ├── calibre/                     # Integração Calibre (service, picker somente leitura)
│   ├── finder/                      # Seleção, prévia, FTS5, faltantes e cache em memória/SQLite
│   ├── integrations/                # Pipeline de indexação pós-download
│   ├── plugins/                     # Sistema de plugins + plugins nativos (builtin/)
│   ├── telegram/                    # Cliente Telethon, serviço modular e repositório SQLite
│   └── ui/                          # Interface PyQt6 (main_window, theme, finder_tabs, telegram_tabs, ...)
├── tests/                           # Suíte pytest (unitários e integração)
├── build_exe.cmd                    # Script de build PyInstaller
├── config.ini.example               # Modelo mínimo de configuração
├── MediaManagement.spec             # Especificação PyInstaller
├── pyproject.toml                   # Dependências e configuração de ferramentas
└── run_gui.cmd                      # Atalho opcional para iniciar a GUI no Windows
```

Para detalhes internos, consulte [docs/ARQUITETURA.md](docs/ARQUITETURA.md).

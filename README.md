# MediaManagement

Aplicação desktop em **Python + PyQt6 + Telethon + SQLite (WAL)** para descoberta, seleção, download, acompanhamento de leitura/visualização e organização de quadrinhos, livros, filmes, séries e desenhos animados em um único ambiente com banco de dados compartilhado (`media_management.db`).

> **Licença:** [PolyForm Noncommercial License 1.0.0](LICENSE) — consulte [NOTICE](NOTICE) e [COMMERCIAL.md](COMMERCIAL.md).

---

## Principais Módulos

### Media Finder
Seleção aleatória (100% aleatória e instantânea via índice SQLite) ou sequencial (sempre o menor número não lido da mesma coleção, respeitando **`Excluir prefixo:`**, registros lidos, padrões `vN` e ignorando anos entre parênteses no fallback), busca rápida via SQLite FTS5, favoritos, presets, progresso, estatísticas, prévia assíncrona em background e histórico categorizado (Quadrinhos, Filmes, Livros).

- **Aba `Em Andamento`:** permite fixar pastas de sagas/séries (exibindo apenas o nome da pasta na lista, com caminho completo no tooltip), carregamento instantâneo via cache SQLite + sincronização assíncrona em `QThread` (`os.scandir()` + transação única em lote), diferenciação visual (lido, próximo, pendente), botão **`Sincronizar`** com tooltip explicativo e busca de edições faltantes no Telegram.
- **Modo ponteiro rápido (`Em Andamento`):** **`Marcar próximo como lido (L_/W_)`** avança automaticamente até o fim sem precisar selecionar linhas na tabela; **`Desmarcar último lido (voltar)`** pede confirmação (`No` como padrão) e retrocede até o primeiro item — ambos executados em `QThread` com atualização pontual da tabela.
- **Marcação inteligente (`Marcar como lido` / `Marcar como assistido`):** quadrinhos recebem prefixo `L_` e têm `read = 1, hasBeenOpened = 1` sincronizados no `library.ydb` do YAC Library correspondente (incluindo arquivos `.pdf` dentro de bibliotecas YAC); livros recebem a tag `LIDO` no Calibre (preservando tags existentes); vídeos (filmes, séries e desenhos) recebem prefixo `W_` junto com suas legendas companheiras e são registrados no `WatchTracker`.
- **Menu contextual global:** clique com o botão direito em qualquer célula de qualquer tabela para copiar o valor da célula ou a linha inteira.
- **Modo tela cheia *borderless*:** inicialização limpa em tela cheia com **`Esc`** para sair e **`F11`** para alternar.

![Media Finder](docs/screenshots/media_finder.png)

### Sugestão Telegram
Descoberta aleatória e pesquisa local de quadrinhos, livros e vídeos usando a busca global oficial do Telegram (`messages.searchGlobal`) com pool persistente em SQLite **FTS5** (`suggestion_pool` / `suggestion_pool_fts`):

- **Atualização em dois modos:** **Atualizar Incremental** (busca a partir da data mais recente salva) e **Atualizar Completo**, com seletor de quantidade (`50`, `100`, `250`, `500`, `1000` ou **`Tudo`**), filtro opcional por faixa de datas (`De:` / `Até:` usando `offset_date` nativo), filtro por canal e controle exclusivo do botão **`Parar`**.
- **Prévia estilo Telegram:** ao sortear ou selecionar um item, carrega em **1 única chamada RPC** o post do arquivo e até 2 posts anteriores, exibindo capa (em memória), texto formatado (`@menções` e `#hashtags`), visualizações, data e bolha do arquivo.
- **Wishlist e Descarte:** salve itens com **`Quero depois`** (`Ver Wishlist`, **`Baixar selecionados`** e **`Remover da Wishlist`**), descarte sugestões com **`Não sugerir mais`** e abra o post original no Telegram.
- **Verificação automática de posse:** verifica localmente em **todas** as bibliotecas configuradas (**Calibre**, **YAC Library**, **Filmes**, **Séries** e **Desenhos**), com cache em memória por `(caminho_db, mtime)`.
- **Fluxo unificado de download:** baixa pelo mesmo fluxo de **Buscar em Canais**, incluindo legenda companheira para vídeos e importação automática no Calibre para livros (com remoção do arquivo de download após importar).

![Sugestão Telegram](docs/screenshots/suggestion.png)

### Telegram
Download incremental multicanal com agendador Round-Robin anti-flood, criptografia acelerada por **`cryptg`**, transferência em blocos oficiais `part_size_kb=512` na mesma conexão, velocidade média + **`ETA MM:SS`**, varredura por período, busca global (`AND` / `OR`), gerenciamento de canais, histórico detalhado com nome do canal e opção configurável **`Marcar canais como lidos no Telegram após download`** (`send_read_acknowledge`, 1 chamada oficial por canal ao final do lote).

![Telegram](docs/screenshots/telegram.png)

### Calibre
Integração dedicada com bibliotecas **Calibre** (`metadata.db`, executáveis `calibredb` e `ebook-meta`) e sorteio aleatório somente leitura considerando múltiplas bibliotecas configuradas (com capa `cover.jpg` e indicação da biblioteca de origem).

![Calibre](docs/screenshots/calibre.png)

### Bibliotecas (YAC Library, Filmes, Séries e Desenhos Animados)
Página dedicada (separada de **Calibre**) para cadastrar múltiplas bibliotecas e definir a padrão de cada categoria:

- **Quadrinhos (YAC Library):** aceita tanto a raiz quanto a subpasta `.yacreaderlibrary` (`library.ydb`).
- **Filmes, Séries e Desenhos Animados:** utilizadas pelo classificador automático (`video_classifier.py`), pelo `SmartOrganizerPlugin`, pela verificação de posse na **Sugestão Telegram** e pela movimentação automática pós-download (incluindo legenda companheira).

![Bibliotecas](docs/screenshots/libraries.png)

### Plugins Pós-Download e Edições Faltantes
Pipeline extensível de plugins encadeados por prioridade, com execução automática em background após downloads (`downloaded > 0`) e execução manual em arquivo ou pasta:

- **Verificador de Integridade (`integrity_checker`, p=5):** valida tamanho e cabeçalhos de `.cbz`, `.cbr`, `.epub`, `.pdf` e `.zip` antes de importar ou mover.
- **Importador Calibre (`calibre_importer`, p=10):** importa ebooks baixados para a biblioteca Calibre padrão (e remove o arquivo da pasta de download após importar).
- **Organizador Inteligente (`smart_organizer`, p=20):** analisa a estrutura de pastas de destino (3 camadas) e usa `video_classifier.py` para rotear filmes, séries e desenhos.
- **Renomeador de Quadrinhos (`comic_renamer`, p=30):** padroniza nomes no formato `[L_]<Nome da Série> #<NNN> (<Ano>).<ext>` (suportando decimais como `#016.5`, preservando `L_` e extensão original, evitando falsos positivos com anos ou algarismos romanos e sem sobrescrever arquivos existentes).
- **Edições Faltantes:** analisa a coleção local para identificar números ausentes e preencher buscas no Telegram.

> Plugins destrutivos iniciam em modo *dry-run* (`simulate`) e registram ações em `plugin_actions_log` com suporte a **Desfazer** e **Triagem Manual**.

![Plugins](docs/screenshots/plugins.png)

### Dashboard e Publicação no Mastodon
Visão geral unificada da coleção com métricas do pool, Wishlist, Triagem Manual, índice local FTS5, progresso de séries/desenhos (`WatchTracker`), detecção de duplicatas cross-library e dois utilitários em background (`QThread`):

- **`Reindexar bibliotecas`:** cataloga arquivos das bibliotecas configuradas em `media_items`.
- **`Sincronizar L_ → YAC`:** varre todas as bibliotecas YAC configuradas e sincroniza arquivos com prefixo `L_` (incluindo `.pdf`) no `UnifiedDatabase` e nos `library.ydb`.
- **Mastodon (opcional, 100% gratuito):** checkbox para publicar automaticamente em segundo plano (`daemon thread`) ao marcar quadrinhos, livros, filmes, séries ou desenhos como lidos/assistidos — envia título sanitizado (sem caminhos, prefixos ou tags), capa (priorizando o cache do YAC `.yacreaderlibrary/covers/<hash>.jpg`, com fallback para `.cbz`/`.zip`/`.epub`/`.cbr`/pôster) e rodapé padronizado. Qualquer erro é apenas registrado em `logs/media_management.log` (acessível pelo botão **`Ver log`**) sem afetar o app. Inclui status do último envio e botão **`Testar post`**.

![Dashboard](docs/screenshots/dashboard.png)

### Nuvem
Suporte a **WebDAV**, **Google Drive API v3** e **OneDrive Graph**: listagem, navegação por pastas, prévia de imagem em memória e download sem acionar sincronização de placeholders locais (credenciais mantidas apenas em memória ou variáveis de ambiente).

![Nuvem](docs/screenshots/cloud.png)

---

## Temas e Logs

- **Temas:** opções escuras, claras, pastéis e intermediárias selecionáveis na barra lateral e persistidas no SQLite (com detecção automática de luminância para contraste de texto e botões desabilitados).
- **Progresso global:** barra de progresso integrada ao rodapé, visível em qualquer página da barra lateral.
- **Logs rotativos:** registro automático em `logs/media_management.log` (`5 MB × 3` backups), incluindo progresso periódico de downloads grandes e resultados de publicação no Mastodon.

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
3. *(Opcional)* Variáveis de ambiente adicionais:
   - `TMDB_API_KEY` — busca automática de capas de filmes e séries.
   - `MASTODON_INSTANCE_URL` e `MASTODON_ACCESS_TOKEN` *(escopos `write:statuses` e `write:media`)* — publicação automática no Mastodon.
4. Todas as demais configurações (agendador, busca, bibliotecas padrão, pastas do Finder, temas, plugins e auto-post) são gerenciadas pela interface gráfica e salvas no banco `media_management.db`.

> **Segurança:** nunca versione `config.ini`, `*.session`, `*.db*`, `*.log` ou chaves de API. Todos já estão listados em [.gitignore](.gitignore).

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
│   ├── logging_setup.py             # Logging rotativo em arquivo
│   ├── migrations.py                # Migrações versionadas de schema (v1–v7)
│   ├── paths.py                     # Resolução centralizada de caminhos (dev/PyInstaller)
│   ├── security.py                  # Proteções contra Zip Slip e limites de extração
│   ├── calibre/                     # Integração Calibre (service, picker somente leitura)
│   ├── cloud/                       # Provedores WebDAV, Google Drive e OneDrive
│   ├── finder/                      # Seleção, prévia, FTS5, consumo unificado, faltantes e posse
│   ├── integrations/                # Pipeline pós-download e publicação no Mastodon
│   ├── plugins/                     # Sistema de plugins + plugins nativos (builtin/)
│   ├── telegram/                    # Cliente Telethon (cryptg), serviço modular e pool FTS5
│   └── ui/                          # Interface PyQt6 (main_window, dashboard, reading_list, ...)
├── tests/                           # Suíte pytest (unitários e integração)
├── build_exe.cmd                    # Script opcional de build PyInstaller para Windows
├── config.ini.example               # Modelo mínimo de configuração
├── MediaManagement.spec             # Especificação PyInstaller
├── pyproject.toml                   # Dependências e configuração de ferramentas
└── run_gui.cmd                      # Atalho opcional para iniciar a GUI no Windows
```

Para detalhes internos, consulte [docs/ARQUITETURA.md](docs/ARQUITETURA.md).

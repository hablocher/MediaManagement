# MediaManagement

Aplicação desktop unificada em **Python + PyQt6 + Telethon + SQLite** que reúne:

- **Telegram → Calibre Downloader:** download multicanal com agendador Round-Robin anti-flood, busca global, varredura por período e integração opcional com bibliotecas **Calibre**.
- **Media Finder:** seleção aleatória e sequencial inteligente de arquivos locais e compactados (`.zip`, `.rar`, `.cbz`, `.cbr`), prévia de imagens/vídeos/PDFs, capas TMDb, favoritos, tags, presets e busca instantânea (FTS5).

> **Licença:** [PolyForm Noncommercial License 1.0.0](LICENSE) — consulte [NOTICE](NOTICE) e [COMMERCIAL.md](COMMERCIAL.md).

## Instalação

```bash
poetry install
```

## Configuração

1. Copie `config.ini.example` para `config.ini`.
2. Configure `api_id` e `api_hash` (ou defina `TELEGRAM_API_ID` e `TELEGRAM_API_HASH` no ambiente).
3. Opcionalmente, defina `TMDB_API_KEY` para busca automática de capas de filmes/séries.

## Como executar

- **Interface Gráfica (PyQt6):**
  ```bash
  poetry run media-management
  ```
  ou `run_gui.cmd` no Windows.

- **CLI:**
  ```bash
  poetry run media-cli --help
  poetry run media-cli migrate --finder-db <media_finder.db> --telegram-db <telegram_downloads.db>
  poetry run media-cli telegram
  poetry run media-cli pick <pasta>
  ```

## Migração dos bancos legados

O banco unificado é `media_management.db`. Você pode migrar os bancos antigos (`media_finder.db` e `telegram_downloads.db`) em modo somente leitura, sem alterar os originais:

```bash
poetry run media-cli migrate --finder-db ..\search_random_file_and_pickup\media_finder.db --telegram-db ..\telegram\telegram_downloads.db
```

## Testes

```bash
QT_QPA_PLATFORM=offscreen poetry run pytest -v
```

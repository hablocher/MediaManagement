# Guia de Migração dos Projetos Originais

Este guia documenta como migrar configurações, dados, sessão, cache e assets dos dois projetos originais (`search_random_file_and_pickup` e `telegram`) para o `MediaManagement` **sem modificar os arquivos originais**.

## Checklist de Itens a Migrar

| Origem | Destino em `MediaManagement` | Observação |
| :--- | :--- | :--- |
| `..\telegram\config.ini` | `config.ini` | Ajustar `[database] file = media_management.db` para usar o banco unificado. **Sem BOM UTF-8.** |
| `..\telegram\session_name.session` | `session_name.session` | Mantém a sessão do Telegram já autenticada. |
| `..\telegram\telegram_downloads.db` | `media_management.db` | Migrado via `media-cli migrate` (modo somente leitura). |
| `..\search_random_file_and_pickup\config.json` | `config.json` | Pastas, prefixos, extensões/pastas ignoradas, histórico e flags. |
| `..\search_random_file_and_pickup\read_files_tracker.json` | `read_files_tracker.json` | Rastreamento de arquivos lidos. |
| `..\search_random_file_and_pickup\media_finder.db` | `media_management.db` | Migrado via `media-cli migrate` (modo somente leitura). |
| `..\search_random_file_and_pickup\.file_cache\*` | `.file_cache\*` | Cache local de índices de pastas para buscas rápidas. |
| `..\search_random_file_and_pickup\assets\*` | `assets\*` | `roulette.png` e `spinning.gif` (já presentes no repositório). |

> Todos os arquivos de dados, sessão, cache e configuração local estão listados em [.gitignore](../.gitignore).

## Passo a Passo (Windows / PowerShell)

### 1. Instalar dependências

```powershell
poetry install
```

### 2. Copiar configurações, sessão e caches

```powershell
# Configuração do Telegram (ajustando banco para media_management.db e sem BOM UTF-8)
Copy-Item "..\telegram\config.ini" "config.ini" -Force
python -c "import re; from pathlib import Path; p=Path('config.ini'); t=p.read_text(encoding='utf-8-sig'); t=re.sub(r'(?m)^(\s*file\s*=\s*).*$', r'\g<1>media_management.db', t); p.write_text(t, encoding='utf-8')"

# Sessão do Telegram
Copy-Item "..\telegram\session_name.session" "session_name.session" -Force

# Configuração e tracker do Media Finder
Copy-Item "..\search_random_file_and_pickup\config.json" "config.json" -Force
Copy-Item "..\search_random_file_and_pickup\read_files_tracker.json" "read_files_tracker.json" -Force

# Cache de pastas (.file_cache)
New-Item -ItemType Directory -Path ".file_cache" -Force | Out-Null
Get-ChildItem "..\search_random_file_and_pickup\.file_cache" -File | ForEach-Object {
    $dst = Join-Path ".file_cache" $_.Name
    if (-not (Test-Path $dst)) { Copy-Item $_.FullName $dst }
}
```

### 3. Migrar os bancos SQLite

```powershell
poetry run media-cli migrate `
  --finder-db ..\search_random_file_and_pickup\media_finder.db `
  --telegram-db ..\telegram\telegram_downloads.db
```

O comando abre ambos os bancos em modo somente leitura (`mode=ro`) e exibe a contagem de linhas migradas por tabela.

### 4. Executar a aplicação

```powershell
poetry run media-management
```

## Validação Pós-Migração

Após migrar, confira:
- **Assets:** `assets/roulette.png` e `assets/spinning.gif` presentes.
- **`config.ini`:** seções `telegram`, `database`, `scheduler` e `calibre` preservadas com `file = media_management.db`.
- **`config.json`:** todas as chaves do Finder preservadas.
- **`session_name.session`:** presente na raiz (ignorado pelo Git).
- **`read_files_tracker.json` e `.file_cache/`:** copiados localmente (ignorados pelo Git).
- **`media_management.db`:** contagens reportadas pelo `media-cli migrate` conferem com as tabelas dos bancos legados.

## Solução de Problemas

### `configparser.MissingSectionHeaderError: '\ufeff[telegram]\n'`
O `Set-Content -Encoding UTF8` do PowerShell 5.1 adiciona um BOM UTF-8 no início do arquivo. Regrave `config.ini` sem BOM:

```powershell
python -c "from pathlib import Path; p=Path('config.ini'); p.write_text(p.read_text(encoding='utf-8-sig'), encoding='utf-8')"
```

### `ValueError: invalid literal for int() with base 10: 'SEU_API_ID'`
O campo `api_id` em `config.ini` precisa ser um número inteiro (use `0` enquanto não configurar suas credenciais, ou defina a variável de ambiente `TELEGRAM_API_ID`).

### Prévias de vídeos sem capa TMDb
Sem `TMDB_API_KEY` (ou `tmdb_api_key` em `config.json` / `[finder]` no `config.ini`), o app tenta extrair um frame local usando `ffmpeg`. Se `ffmpeg` não estiver no `PATH`, a prévia exibirá o nome do arquivo.

### Prévias de `.rar` / `.cbr`
Certifique-se de que o **UnRAR** esteja instalado (ex.: `C:\Program Files\WinRAR\UnRAR.exe` ou `unrar` no `PATH`).

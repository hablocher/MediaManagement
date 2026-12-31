# Regras do Projeto (`MediaManagement`)

- **Segurança da conta Telegram (anti-ban):** sempre utilizar os meios/RPCs oficiais utilizados pelo cliente oficial do Telegram (ex.: `messages.searchGlobal` via `client.iter_messages(None, ...)` para busca global, `offset_date` / `offset_id` nativos, conexão única `TelegramClient`, intervalos com *jitter* e tratamento conservador de `FloodWaitError` com redução automática de concorrência para 1). Evitar padrões agressivos de scraping ou múltiplas conexões paralelas.
- **Persistência unificada:** usar `media_management.database.UnifiedDatabase` (`media_management.db` em modo WAL) em vez de bancos SQLite isolados ou `pickle`.
- **Segredos:** nunca commitar `config.ini`, `config.json`, `*.session`, `*.db*` ou chaves de API (`TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, `TMDB_API_KEY`). Preferir variáveis de ambiente.
- **Interface gráfica:** toda nova tela/diálogo deve ser implementada em **PyQt6** sob `src/media_management/ui/`.

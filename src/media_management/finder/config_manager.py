"""Gerenciamento de configuração da aplicação."""

import json
import os
import tempfile
from pathlib import Path
from typing import Dict, Any, Optional

from .database import Database


class ConfigManager:
    """Gerencia carregamento, salvamento e validação de configurações.

    Suporta persistência unificada via SQLite (quando ``db`` é fornecido)
    e mantém compatibilidade retroativa com arquivo JSON.
    """
    
    def __init__(self, config_file: Path, db: Optional[Database] = None):
        """Inicializa o gerenciador de configuração.
        
        Args:
            config_file: Caminho para o arquivo de configuração JSON (usado como fallback ou migração).
            db: Instância opcional de ``Database`` SQLite para persistência principal.
        """
        self.config_file = config_file
        self.db = db
        self.initial_config: Dict[str, Any] = {}
        self._config_cache: Optional[Dict[str, Any]] = None
    
    def get(self, key: str, default: Any = None) -> Any:
        """Obtém valor de configuração.
        
        Para ``tmdb_api_key``, prioriza a variável de ambiente ``TMDB_API_KEY``.
        """
        if key == "tmdb_api_key":
            env_key = os.environ.get("TMDB_API_KEY", "").strip()
            if env_key:
                return env_key
        if self._config_cache is None:
            self._config_cache = self.load_config()
        return self._config_cache.get(key, default)
        
    def load_config(self) -> Dict[str, Any]:
        """Carrega a configuração do SQLite (se configurado) ou do arquivo JSON.
        
        Returns:
            Dicionário com a configuração carregada e validada.
        """
        if self.db is not None:
            # Migra automaticamente do JSON legado na primeira execução
            if self.config_file.exists():
                self.db.migrate_from_json_config(self.config_file)
            settings = self.db.get_all_settings()
            if not settings:
                config = self._get_default_config()
            else:
                settings["file_history"] = self.db.get_history(limit=50)
                config = self.validate_config(settings)
            self._config_cache = config
            return config

        if not self.config_file.exists():
            config = self._get_default_config()
        else:
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    loaded = json.load(f)
                config = self.validate_config(loaded) if isinstance(loaded, dict) else self._get_default_config()
            except (json.JSONDecodeError, OSError, ValueError) as e:
                print(f"Erro ao carregar configuração: {e}")
                config = self._get_default_config()
        
        # Atualiza cache
        self._config_cache = config
        return config
    
    def save_config(self, config: Dict[str, Any]) -> bool:
        """Salva a configuração no SQLite (se configurado) ou no arquivo JSON de forma atômica.
        
        Args:
            config: Dicionário com a configuração a salvar.
            
        Returns:
            True se salvou com sucesso, False caso contrário.
        """
        if self.db is not None:
            try:
                validated = self.validate_config(config)
                settings_only = {k: v for k, v in validated.items() if k != "file_history"}
                self.db.set_many_settings(settings_only)
                self.db.replace_history(
                    validated.get("file_history", []),
                    limit=max(50, validated.get("history_limit", 5)),
                )
                self._config_cache = validated
                return True
            except Exception as e:
                print(f"Erro ao salvar configuração no SQLite: {e}")
                return False

        tmp_path: Optional[str] = None
        try:
            validated = self.validate_config(config)
            self.config_file.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode='w',
                encoding='utf-8',
                dir=self.config_file.parent,
                delete=False,
                suffix='.tmp',
            ) as tmp:
                json.dump(validated, tmp, indent=4, ensure_ascii=False)
                tmp_path = tmp.name
            os.replace(tmp_path, self.config_file)
            self._config_cache = validated
            return True
        except (OSError, TypeError, ValueError) as e:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            print(f"Erro ao salvar configuração: {e}")
            return False
    
    def store_initial_config(self, config: Dict[str, Any]):
        """Armazena configuração inicial para comparação.
        
        Args:
            config: Configuração a ser armazenada.
        """
        self.initial_config = config.copy()
    
    def has_changed(self, current_config: Dict[str, Any]) -> bool:
        """Verifica se a configuração foi alterada.
        
        Args:
            current_config: Configuração atual para comparar.
            
        Returns:
            True se houve mudanças, False caso contrário.
        """
        return current_config != self.initial_config
    
    def _get_default_config(self) -> Dict[str, Any]:
        """Retorna configuração padrão.
        
        Returns:
            Dicionário com valores padrão.
        """
        return {
            "folders": [],
            "exclude_prefix": "_L_",
            "open_folder": True,
            "open_file": True,
            "use_sequence": True,
            "history_limit": 5,
            "keywords": "",
            "keywords_match_all": False,
            "process_zip": True,
            "use_cache": True,
            "ignored_extensions": "",
            "ignored_folders": [],
            "enable_cloud_hydration": False,
            "tmdb_api_key": "",
            "theme": "light",
            "file_history": [],
            "last_opened_folder": None,
        }
    
    def validate_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Valida e corrige configuração se necessário.
        
        Args:
            config: Configuração a validar.
            
        Returns:
            Configuração validada e corrigida.
        """
        default = self._get_default_config()
        validated = {}
        
        # Valida cada campo
        validated['folders'] = config.get('folders', default['folders'])
        if not isinstance(validated['folders'], list):
            validated['folders'] = default['folders']
        
        validated['exclude_prefix'] = config.get('exclude_prefix', default['exclude_prefix'])
        if not isinstance(validated['exclude_prefix'], str):
            validated['exclude_prefix'] = default['exclude_prefix']
        
        validated['open_folder'] = config.get('open_folder', default['open_folder'])
        if not isinstance(validated['open_folder'], bool):
            validated['open_folder'] = default['open_folder']
        
        validated['open_file'] = config.get('open_file', default['open_file'])
        if not isinstance(validated['open_file'], bool):
            validated['open_file'] = default['open_file']
        
        validated['use_sequence'] = config.get('use_sequence', default['use_sequence'])
        if not isinstance(validated['use_sequence'], bool):
            validated['use_sequence'] = default['use_sequence']
        
        validated['history_limit'] = config.get('history_limit', default['history_limit'])
        if not isinstance(validated['history_limit'], int) or not (1 <= validated['history_limit'] <= 50):
            validated['history_limit'] = default['history_limit']
        
        validated['keywords'] = config.get('keywords', default['keywords'])
        if not isinstance(validated['keywords'], str):
            validated['keywords'] = default['keywords']
        
        validated['process_zip'] = config.get('process_zip', default['process_zip'])
        if not isinstance(validated['process_zip'], bool):
            validated['process_zip'] = default['process_zip']
        
        validated['use_cache'] = config.get('use_cache', True)
        if not isinstance(validated['use_cache'], bool):
            validated['use_cache'] = True
        
        validated['keywords_match_all'] = config.get('keywords_match_all', False)
        if not isinstance(validated['keywords_match_all'], bool):
            validated['keywords_match_all'] = False
        
        validated['ignored_extensions'] = config.get('ignored_extensions', "")
        if not isinstance(validated['ignored_extensions'], (str, list)):
            validated['ignored_extensions'] = ""
        
        validated['ignored_folders'] = config.get('ignored_folders', [])
        if isinstance(validated['ignored_folders'], str):
            validated['ignored_folders'] = [f.strip() for f in validated['ignored_folders'].split(',') if f.strip()]
        elif not isinstance(validated['ignored_folders'], list):
            validated['ignored_folders'] = []
        
        validated['enable_cloud_hydration'] = config.get('enable_cloud_hydration', False)
        if not isinstance(validated['enable_cloud_hydration'], bool):
            validated['enable_cloud_hydration'] = False
        
        validated['tmdb_api_key'] = config.get('tmdb_api_key', default['tmdb_api_key'])
        if not isinstance(validated['tmdb_api_key'], str):
            validated['tmdb_api_key'] = default['tmdb_api_key']
        
        theme_val = config.get('theme', default['theme'])
        validated['theme'] = theme_val if theme_val in ('light', 'dark') else default['theme']
        
        validated['file_history'] = config.get('file_history', default['file_history'])
        if not isinstance(validated['file_history'], list):
            validated['file_history'] = default['file_history']
        
        last_folder = config.get('last_opened_folder', default['last_opened_folder'])
        validated['last_opened_folder'] = last_folder if isinstance(last_folder, str) or last_folder is None else None
        
        return validated

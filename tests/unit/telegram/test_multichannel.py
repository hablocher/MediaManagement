"""Testes unitários para suporte multicanal (ChannelConfig, SQLite e StateRepository)."""

from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.state import StateRepository


def test_multichannel_crud_and_isolated_state(tmp_path):
    base_cfg = AppConfig(
        api_id=12345,
        api_hash="hash123",
        channel_id=-100111222333,
        default_start_message_id=100,
        download_path=str(tmp_path / "dl_default"),
        delay_between_downloads=2,
        allowed_extensions=[".epub", ".pdf"],
        calibre_library_path=str(tmp_path / "calibre_default"),
        base_dir=str(tmp_path),
    )

    repo_a = StateRepository(
        state_file_path=str(tmp_path / "state.json"),
        ignored_log_path=str(tmp_path / "ignored.jsonl"),
        imported_history_path=str(tmp_path / "imported.jsonl"),
        calibre_log_path=str(tmp_path / "dups.log"),
        default_start_message_id=100,
        database_path=str(tmp_path / "test.db"),
        channel_id=-100111222333,
    )

    default_ch = repo_a.ensure_default_channel(base_cfg)
    assert default_ch.name == "Canal -100111222333"
    assert default_ch.channel_id == -100111222333
    assert default_ch.next_message_id == 100

    # Adiciona segundo canal com configurações próprias
    ch2 = ChannelConfig(
        channel_id=-100999888777,
        name="Biblioteca Sci-Fi",
        username="scifibooks",
        enabled=True,
        default_start_message_id=500,
        next_message_id=500,
        download_path=str(tmp_path / "dl_scifi"),
        delay_between_downloads=5,
        allowed_extensions=[".epub", ".azw3"],
        calibre_library_path=str(tmp_path / "calibre_scifi"),
    )
    repo_a.save_channel(ch2)

    all_channels = repo_a.list_channels()
    assert len(all_channels) == 2

    # Avançar o ID do canal 2 não afeta o canal 1
    repo_b = StateRepository(
        state_file_path=str(tmp_path / "state.json"),
        ignored_log_path=str(tmp_path / "ignored.jsonl"),
        imported_history_path=str(tmp_path / "imported.jsonl"),
        calibre_log_path=str(tmp_path / "dups.log"),
        default_start_message_id=100,
        database_path=str(tmp_path / "test.db"),
        channel_id=ch2.channel_id,
    )
    repo_b.save_next_message_id(542)

    assert repo_a.load_next_message_id() == 100
    assert repo_b.load_next_message_id() == 542

    # Verifica geração de AppConfig efetivo por canal
    eff_cfg = ch2.to_app_config(base_cfg)
    assert eff_cfg.channel_id == -100999888777
    assert eff_cfg.download_path == str(tmp_path / "dl_scifi")
    assert eff_cfg.calibre_library_path == str(tmp_path / "calibre_scifi")
    assert eff_cfg.allowed_extensions_set == {".epub", ".azw3"}
    assert eff_cfg.api_id == 12345

    # Remove canal 2
    repo_a.delete_channel(ch2.channel_id)
    assert len(repo_a.list_channels()) == 1

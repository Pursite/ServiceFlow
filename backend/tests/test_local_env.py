import logging
import os

from config.local_env import read_local_env


def test_local_env_keeps_secrets_out_of_process_and_logs(tmp_path, caplog):
    path = tmp_path / ".env"
    path.write_text(
        "SERVICEFLOW_SYNTHETIC_KEY='synthetic-only'\nmalformed-private-content\n",
        encoding="utf-8",
    )
    before = os.environ.get("SERVICEFLOW_SYNTHETIC_KEY")
    with caplog.at_level(logging.DEBUG, logger="environ.environ"):
        result = read_local_env(path)
    assert result == {"SERVICEFLOW_SYNTHETIC_KEY": "synthetic-only"}
    assert os.environ.get("SERVICEFLOW_SYNTHETIC_KEY") == before
    assert "malformed-private-content" not in caplog.text
    assert "synthetic-only" not in caplog.text

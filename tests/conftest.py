import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """No test may read or edit the real ~/.claude, ~/.codex or luseit state."""
    home = tmp_path / "home"
    home.mkdir()
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("LUSEIT_STATE_DIR", str(home / ".local" / "state" / "luseit"))
    for var in ("SSH_CONNECTION", "LUSEIT_SSH"):  # run over ssh, luseit opens no browser
        monkeypatch.delenv(var, raising=False)
    return home

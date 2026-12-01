def test_streamlit_app_smoke(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'app.db').as_posix()}")
    monkeypatch.setenv("DATABASE_AUTO_INIT", "true")
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_file(Path(__file__).parents[1] / "app.py", default_timeout=15).run()
    assert not app.exception
    assert app.title[0].value == "🔎 DealScout AI"

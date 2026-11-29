import pytest

from app.config import Settings
from tests.sites import SITES, FakeOllama, SiteServer


@pytest.fixture(scope="session")
def servers():
    started = {name: SiteServer(b).start() for name, b in SITES.items()}
    yield started
    for s in started.values():
        s.stop()


@pytest.fixture
def make_settings(tmp_path):
    def _make(**over) -> Settings:
        base = dict(allow_private_networks=True, use_browser=False, rate_limit_delay_seconds=0.0, max_retries=0,
                    request_timeout_seconds=5.0, database_url=f"sqlite:///{tmp_path}/t.db", screenshots_dir=str(tmp_path / "shots"), ai_provider="none", max_pages=10)
        base.update(over)
        return Settings(**base)
    return _make


@pytest.fixture
def fake_ollama():
    made = []

    def _make(**kw):
        f = FakeOllama(**kw).start()
        made.append(f)
        return f
    yield _make
    for f in made:
        f.stop()

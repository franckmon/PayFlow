import pytest

from app.core.config import get_settings
from app.main import create_app
from tests.unit.test_settings_production import _production_env


@pytest.mark.asyncio
async def test_production_app_hides_openapi(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in _production_env().items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    app = create_app()
    paths = {getattr(route, "path", None) for route in app.routes if getattr(route, "path", None)}
    assert "/openapi.json" not in paths
    assert "/docs" not in paths
    get_settings.cache_clear()

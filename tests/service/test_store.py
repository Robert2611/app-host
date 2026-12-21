import pytest
from pydantic import ValidationError

from app_host.config import AppConfig, Config, load_config
from app_host.state import AppState, load_state
from app_host.store import Store

IMAGE = "ghcr.io/robert2611/brau-app"


def app(port, version="v1.0.0"):
    return AppConfig(image=IMAGE, installed_version=version, port=port)


def test_put_app_config_merges_into_the_current_config(paths):
    store = Store(paths)
    old = store.config
    store.put_app_config("a", app(8081))
    store.put_app_config("b", app(8082))  # e.g. from another thread, which held the old copy
    assert set(store.config.apps) == {"a", "b"}
    assert load_config(paths) == store.config
    assert old.apps == {}  # copies handed out never change


def test_put_app_config_checks_the_merged_whole(paths):
    store = Store(paths)
    store.put_app_config("a", app(8081))
    with pytest.raises(ValidationError):
        store.put_app_config("b", app(8081))
    assert set(load_config(paths).apps) == {"a"}
    assert set(store.config.apps) == {"a"}


def test_put_app_state_merges_and_saves(paths):
    store = Store(paths)
    store.put_app_state("a", AppState(latest_version="v1.0.0"))
    store.put_app_state("b", AppState(latest_version="v2.0.0"))
    assert load_state(paths).apps["a"].latest_version == "v1.0.0"
    assert store.app_state("b").latest_version == "v2.0.0"
    assert store.app_state("unknown") == AppState()


def test_load(paths):
    store = Store(paths)
    store.put_app_config("a", app(8081))
    store.put_app_state("a", AppState(latest_version="v1.1.0"))
    loaded = Store.load(paths)
    assert loaded.config == Config(apps={"a": app(8081)})
    assert loaded.app_state("a").latest_version == "v1.1.0"

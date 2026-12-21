"""The one place where config.json and state.json are held and written.

The scheduler and actions from the UI (adding, updating, backing up by
button) run at the same time. Each works on one app and hands only that
app's new configuration or state to the store, which merges it into the
current whole under a lock and saves it. So nobody overwrites what another
changed meanwhile, as saving a whole Config or State from an older copy would.

Whoever reads the state of an app to change it holds the lock of that app
(locks.py) from reading to put_app_state(), so a backup and an update of the
same app never lose each other's changes.
"""

import threading

from .config import AppConfig, Config, load_config, save_config
from .paths import Paths
from .state import AppState, State, load_state, save_state


class Store:
    def __init__(self, paths: Paths, config: Config | None = None, state: State | None = None):
        self.paths = paths
        self._config = config or Config()
        self._state = state or State()
        self._lock = threading.Lock()

    @classmethod
    def load(cls, paths: Paths) -> "Store":
        """Raises ConfigError when config.json is broken; a broken state.json
        is moved aside and starts empty (see load_state)."""
        return cls(paths, load_config(paths), load_state(paths))

    # Config and State are frozen, so handing out the current objects is safe:
    # they never change, a change replaces them.

    @property
    def config(self) -> Config:
        with self._lock:
            return self._config

    @property
    def state(self) -> State:
        with self._lock:
            return self._state

    def app_state(self, app: str) -> AppState:
        with self._lock:
            return self._state.apps.get(app, AppState())

    def put_app_config(self, app: str, app_config: AppConfig) -> Config:
        """Add or replace one app in config.json. A new Config runs the
        checks of the model (unique ports, app names) on the merged whole."""
        with self._lock:
            config = Config(format_version=self._config.format_version,
                            apps={**self._config.apps, app: app_config})
            save_config(self.paths, config)
            self._config = config
            return config

    def put_app_state(self, app: str, app_state: AppState) -> State:
        with self._lock:
            state = State(format_version=self._state.format_version,
                          apps={**self._state.apps, app: app_state})
            save_state(self.paths, state)
            self._state = state
            return state

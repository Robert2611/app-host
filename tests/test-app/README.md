# Test app

A tiny app with SQLite for the integration tests of app-host
(`tests/integration/`). It is built locally in the tests and never published.

The tests build it as `v1.0.0` and as `v1.1.0` (build argument
`TEST_APP_VERSION`, visible in the container's environment) to test updates.

It also shows how an app uses `app-host-client`: it reads the status file
(`/app-host-status`) and its page (`index.html`) shows the warning component.
The image installs `app-host-client` from `wheels/`, which the integration
tests build next to a copy of this folder, so a plain `docker build` of this
folder doesn't work.

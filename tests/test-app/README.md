# Test app

A tiny app with SQLite for the integration tests of app-host
(`tests/integration/`). It is built locally in the tests and never published.

The tests build it as `v1.0.0` and as `v1.1.0` (build argument
`TEST_APP_VERSION`, visible in the container's environment) to test updates.

from importlib.metadata import version

import app_host
import app_host_client


def test_packages_import():
    assert app_host.__doc__
    assert app_host_client.__doc__


def test_both_packages_have_the_same_version():
    assert version("app-host") == version("app-host-client")

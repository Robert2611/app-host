import dataclasses


def test_fixture_keeps_every_path_in_tmp(paths, tmp_path):
    for field in dataclasses.fields(paths):
        assert getattr(paths, field.name).is_relative_to(tmp_path), field.name

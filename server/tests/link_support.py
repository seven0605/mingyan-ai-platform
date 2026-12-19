"""Keep shared test coverage on Windows accounts without symlink privileges."""
import pytest


def make_test_link(path, target):
    try:
        path.symlink_to(target)
    except OSError as exc:
        if getattr(exc, 'winerror', None) != 1314:
            raise
        pytest.skip("Windows account lacks symbolic link creation privileges (1314)")

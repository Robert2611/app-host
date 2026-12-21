from app_host.locks import AppLocks


def test_try_hold_skips_a_busy_app_but_not_others():
    locks = AppLocks()
    with locks.try_hold("a") as held:
        assert held
        with locks.try_hold("a") as again:
            assert not again
        with locks.try_hold("b") as other:
            assert other
    with locks.try_hold("a") as held:
        assert held  # released again

from datetime import timedelta

import httpx

from app_host.health import wait_healthy


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def client_answering(statuses):
    answers = iter(statuses)

    def handler(request):
        status = next(answers)
        if status is None:
            raise httpx.ConnectError("refused")
        return httpx.Response(status)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_healthy_after_the_app_started():
    clock = Clock()
    healthy, message = wait_healthy("http://127.0.0.1:8081/health", timedelta(seconds=30),
                                    client_answering([None, 503, 200]), clock=clock, sleep=clock.sleep)
    assert healthy
    assert message.endswith("answered 200")
    assert clock.now == 2


def test_not_healthy_within_the_timeout():
    clock = Clock()
    healthy, message = wait_healthy("http://127.0.0.1:8081/health", timedelta(seconds=3),
                                    client_answering([503] * 10), clock=clock, sleep=clock.sleep)
    assert not healthy
    assert message == "not healthy after 3 s, last: http://127.0.0.1:8081/health answered 503"

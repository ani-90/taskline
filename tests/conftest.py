"""Fixtures shared by the queue tests."""

import pytest

from helpers import Clock
from taskline import Queue


def request(run_id="r1", **overrides):
    return {"run_id": run_id, "user_id": 1, "task": "book a bus to Mysuru", **overrides}


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "taskline.db")


@pytest.fixture
def open_queue(db_path, clock):
    """open_queue(**options) -> a Queue on the shared file; all are closed at the end."""
    opened = []

    def open_one(**options):
        queue = Queue(db_path, clock, **options)
        opened.append(queue)
        return queue

    yield open_one
    for queue in opened:
        queue.close()


@pytest.fixture
def queue(open_queue):
    return open_queue()

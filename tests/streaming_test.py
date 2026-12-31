import threading
from io import BytesIO

from errbot.backends.base import Stream
from errbot.backends.test import TestPerson
from errbot.streaming import CHUNK_SIZE, Tee


class StreamingClient(object):
    def callback_stream(self, stream):
        self.response = stream.read()


class EarlyExitClient(object):
    name = "early_exit"

    def __init__(self, done_event):
        self.done_event = done_event

    def callback_stream(self, stream):
        stream.read(10)
        self.done_event.set()


class ChunkedBytesIO(BytesIO):
    def __init__(self, data, wait_after_first):
        super().__init__(data)
        self._first = True
        self._wait_after_first = wait_after_first

    def read(self, size=-1):
        chunk = super().read(size)
        if self._first:
            self._first = False
        else:
            self._wait_after_first.wait(timeout=2)
        return chunk


def test_streaming():
    canary = b"this is my test" * 1000
    source = Stream(TestPerson("gbin@gootz.net"), BytesIO(canary))
    clients = [StreamingClient() for _ in range(50)]
    Tee(source, clients).run()
    for client in clients:
        assert client.response == canary


def test_streaming_early_exit_does_not_affect_other_clients():
    canary = b"x" * (CHUNK_SIZE * 20)
    early_done = threading.Event()
    source = Stream(TestPerson("gbin@gootz.net"), ChunkedBytesIO(canary, early_done))
    early = EarlyExitClient(early_done)
    full = StreamingClient()
    thread_exceptions = []
    orig_excepthook = threading.excepthook
    threading.excepthook = lambda args: thread_exceptions.append(args.exc_value)
    try:
        Tee(source, [early, full]).run()
    finally:
        threading.excepthook = orig_excepthook
    assert not thread_exceptions
    assert full.response == canary

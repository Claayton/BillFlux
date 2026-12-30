"""Testes da fila de gravações (uma escrita por vez, sem travar na SEFAZ)."""

import threading

import pytest

from billflux.services.fiscal.brasilnfe import BrasilNFeProvider
from billflux.services.write_queue import WriteQueueMiddleware, queued, released

WAIT = 5


def _run(app, method, path):
    thread = threading.Thread(
        target=app,
        args=({"REQUEST_METHOD": method, "PATH_INFO": path}, None),
        daemon=True,
    )
    thread.start()
    return thread


def test_writes_are_serialized_and_reads_are_not():
    inside, finish = threading.Event(), threading.Event()
    done = {"write": threading.Event(), "read": threading.Event()}

    def wsgi(environ, _start):
        if environ["PATH_INFO"] == "slow":
            inside.set()
            assert finish.wait(WAIT)
        else:
            done[environ["PATH_INFO"]].set()

    app = WriteQueueMiddleware(wsgi)
    _run(app, "POST", "slow")
    assert inside.wait(WAIT)
    _run(app, "GET", "read")
    _run(app, "POST", "write")

    assert done["read"].wait(WAIT)
    assert not done["write"].wait(0.2)
    finish.set()
    assert done["write"].wait(WAIT)


def test_provider_call_lets_other_writes_through():
    """Enquanto a SEFAZ não responde, outra venda consegue ser gravada."""
    sold = threading.Event()

    def transport(_url, _headers, _body, _timeout):
        _run(WriteQueueMiddleware(lambda *_: sold.set()), "POST", "sale")
        assert sold.wait(WAIT)
        return 200, "{}"

    with queued():
        BrasilNFeProvider("token", transport=transport).test_connection()
        # de volta à fila: ninguém mais grava até este pedido terminar
        blocked = threading.Event()
        _run(WriteQueueMiddleware(lambda *_: blocked.set()), "POST", "sale")
        assert not blocked.wait(0.2)
    assert blocked.wait(WAIT)


def test_queue_is_freed_after_errors():
    with pytest.raises(ValueError):
        with queued():
            with released():
                raise ValueError
    with queued():
        pass
    with released():  # fora da fila não faz nada
        pass

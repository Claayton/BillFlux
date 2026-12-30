"""Fila de gravações: um pedido de escrita por vez dentro do processo.

O gunicorn atende vários pedidos em paralelo (threads) para que uma NFC-e
lenta não trave a loja. As escritas, porém, leem e regravam saldos (estoque,
caixa, fiado) e contam com execução em série: por isso passam por esta fila.
Quem espera um serviço externo sai da fila com `released()`.

Vale para UM processo: não aumente `--workers` sem antes trocar esta fila por
travas no banco.
"""

import threading
from contextlib import contextmanager

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_lock = threading.Lock()
_state = threading.local()


@contextmanager
def queued():
    """Executa o bloco com exclusividade entre as escritas."""
    with _lock:
        _state.held = True
        try:
            yield
        finally:
            _state.held = False


@contextmanager
def released():
    """Libera a fila durante uma espera externa e volta para ela no fim.

    Não use com transação aberta. Fora da fila (GET, cron) não faz nada."""
    if not getattr(_state, "held", False):
        yield
        return
    _state.held = False
    _lock.release()
    try:
        yield
    finally:
        _lock.acquire()
        _state.held = True


class WriteQueueMiddleware:
    """Põe na fila todo pedido que pode gravar."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        if environ.get("REQUEST_METHOD", "GET") in SAFE_METHODS:
            return self.wsgi_app(environ, start_response)
        with queued():
            return self.wsgi_app(environ, start_response)

"""HTTP server construction for the webhook."""

from __future__ import annotations

from http.server import ThreadingHTTPServer

from .handler import MatrixAliceHandler


class AliceHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = True

    def __init__(self, server_address, application):
        super().__init__(server_address, MatrixAliceHandler)
        self.application = application


def create_server(application, host="127.0.0.1", port=8080):
    return AliceHTTPServer((host, port), application)


def serve_forever(application, host="127.0.0.1", port=8080):
    server = create_server(application, host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()

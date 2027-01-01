"""Shared HTTP connection pool."""

from .pool import HttpConnectionPool, HttpResponse

__all__ = [
    "HttpConnectionPool",
    "HttpResponse",
]

"""One management layer behind the command line and Telegram."""

__all__ = ["Console", "Reply"]


def __getattr__(name: str):
    # The command line reads only ``catalog``; the console pulls in most of Matrix.
    if name in __all__:
        from . import console

        return getattr(console, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

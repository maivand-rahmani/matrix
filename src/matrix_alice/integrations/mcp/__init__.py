"""A small Model Context Protocol client over stdio."""

from .client import McpClient, McpError

__all__ = ["McpClient", "McpError"]

"""Architecture and asset boundaries for the Mini App frontend."""

from __future__ import annotations

import fnmatch
import json
import posixpath
import re
import unittest
from pathlib import Path

from matrix_alice.services.miniapp import assets
from matrix_alice.services.miniapp.service import _page

_STATIC = Path(assets.__file__).with_name("static")
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_LAYER_ORDER = {"shared": 0, "features": 1, "widgets": 2, "pages": 3, "app": 4}
_JS_IMPORT = re.compile(
    r"""(?:\bfrom\s+|\bimport\s*\(\s*|\bimport\s+)["']([^"']+)["']"""
)
_CSS_IMPORT = re.compile(r"""@import\s+url\(\s*["']([^"']+)["']\s*\)""")
_LAYERS = frozenset(_LAYER_ORDER)


def _layer(name: str) -> str | None:
    return name.split("/", 1)[0] if "/" in name else None


def _slice(name: str) -> str:
    parts = name.split("/")
    return parts[1] if len(parts) > 2 else ""


def _resolve_import(source: str, spec: str) -> str:
    if not spec.startswith("."):
        raise AssertionError(f"{source} has non-relative import {spec!r}")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), spec))
    if resolved.startswith("../") or resolved == "..":
        raise AssertionError(f"{source} escapes static root via {spec!r}")
    return resolved


class MiniAppAssetTests(unittest.TestCase):
    def test_manifest_matches_every_frontend_file(self):
        found = {
            path.relative_to(_STATIC).as_posix()
            for path in _STATIC.rglob("*")
            if path.is_file() and path.suffix in (".js", ".css", ".woff2")
        }
        self.assertEqual(set(assets.ASSET_MANIFEST), found)
        self.assertEqual(len(found), len(assets.ASSET_MANIFEST))
        self.assertFalse((_STATIC / "app.js").exists())
        self.assertFalse((_STATIC / "app.css").exists())
        for name, content_type in assets.ASSET_MANIFEST.items():
            expected = (
                "text/javascript; charset=utf-8"
                if name.endswith(".js")
                else "text/css; charset=utf-8"
                if name.endswith(".css")
                else "font/woff2"
            )
            self.assertEqual(content_type, expected, name)
            self.assertIn(_layer(name), _LAYERS, name)
        self.assertEqual(
            {path.relative_to(_STATIC).as_posix() for path in _STATIC.iterdir() if path.is_file()},
            {"index.html"},
        )

    def test_dependency_direction_slices_and_cycles(self):
        edges: dict[str, list[str]] = {}
        for name in sorted(assets.ASSET_MANIFEST):
            if name.endswith(".js"):
                text = (_STATIC / name).read_text(encoding="utf-8")
                specs = _JS_IMPORT.findall(text)
            elif name.endswith(".css"):
                text = (_STATIC / name).read_text(encoding="utf-8")
                specs = _CSS_IMPORT.findall(text)
            else:
                continue
            source_layer = _layer(name)
            targets = []
            for spec in specs:
                target = _resolve_import(name, spec)
                self.assertIn(target, assets.ASSET_MANIFEST, f"{name} -> {target}")
                target_layer = _layer(target)
                self.assertIsNotNone(target_layer, target)
                self.assertLessEqual(
                    _LAYER_ORDER[target_layer],
                    _LAYER_ORDER[source_layer],
                    f"{name} may not import upward into {target}",
                )
                if (
                    source_layer == target_layer
                    and source_layer in ("pages", "features", "widgets")
                    and _slice(name) != _slice(target)
                ):
                    self.fail(f"{name} may not import sibling slice {target}")
                targets.append(target)
            edges[name] = targets

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node: str, trail: list[str]) -> None:
            if node in visiting:
                cycle = " -> ".join(trail + [node])
                self.fail(f"frontend import cycle: {cycle}")
            if node in visited:
                return
            visiting.add(node)
            for child in edges.get(node, []):
                visit(child, trail + [node])
            visiting.remove(node)
            visited.add(node)

        # Start from all files so even unreachable modules are checked.
        for name in assets.ASSET_MANIFEST:
            visit(name, [])

    def test_index_uses_external_modules_and_strict_csp(self):
        html, policy = _page()
        page = html.decode("utf-8")
        prefix = assets.VERSIONED_ASSET_PREFIX
        self.assertIn(f'<link rel="stylesheet" href="{prefix}app/styles.css">', page)
        self.assertIn(f'<script type="module" src="{prefix}app/main.js"></script>', page)
        self.assertNotIn("/*app.css*/", page)
        self.assertNotIn("/*app.js*/", page)
        self.assertNotIn("<style", page)
        self.assertNotIn("<script>", page)
        self.assertEqual(
            policy,
            "default-src 'none'; "
            "script-src 'self' https://telegram.org; "
            "style-src 'self' 'unsafe-inline'; img-src data:; font-src 'self'; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; "
            "frame-ancestors https://web.telegram.org https://*.telegram.org",
        )

    def test_package_data_patterns_cover_every_static_file(self):
        # Python 3.10 has no tomllib; this one-line list of strings is also JSON.
        config = (_PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        patterns = json.loads(re.search(
            r"^\[tool\.setuptools\.package-data\]\nmatrix_alice = (\[.*\])$",
            config, re.MULTILINE,
        ).group(1))
        for path in _STATIC.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(_PROJECT_ROOT / "src" / "matrix_alice").as_posix()
            self.assertTrue(
                any(fnmatch.fnmatch(relative, pattern) for pattern in patterns),
                f"package-data does not include {relative}",
            )

    def test_get_asset_serves_manifest_bytes_and_rejects_unsafe_paths(self):
        for name, content_type in assets.ASSET_MANIFEST.items():
            for prefix in (assets.ASSET_PREFIX, assets.VERSIONED_ASSET_PREFIX):
                with self.subTest(name=name, prefix=prefix):
                    result = assets.get_asset(prefix + name)
                    self.assertIsNotNone(result)
                    body, kind = result
                    self.assertEqual(body, (_STATIC / name).read_bytes())
                    self.assertEqual(kind, content_type)

        bad_paths = [
            None,
            123,
            "",
            "/assets/app/main.js",
            "/app/assets",
            "/app/assets/",
            "/app/assets/app",
            "/app/assets/app/",
            "/app/assets/../index.html",
            "/app/assets/%2e%2e/index.html",
            "/app/assets/%2E%2E%2Fapp%2Fmain.js",
            "/app/assets/app/../app/main.js",
            "/app/assets/app/main.js?cache=1",
            "/app/assets/app/main.js#x",
            "/app/assets/app//main.js",
            "/app/assets/app\\main.js",
            "/app/assets/app/main.js%00",
            "/app/assets/app/main.js\x00",
            "/app/assets/index.html",
            "/app/assets/app/missing.js",
        ]
        for path in bad_paths:
            with self.subTest(path=path):
                self.assertIsNone(assets.get_asset(path))


if __name__ == "__main__":
    unittest.main()

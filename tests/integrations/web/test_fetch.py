import unittest

from matrix_alice.integrations.web.fetch import (
    FetchError,
    fetch_page,
    html_to_text,
    public_address,
)


def resolver(*addresses):
    return lambda host, port, type=0: [(None, None, None, "", (a, port)) for a in addresses]


class FetchTests(unittest.TestCase):
    def test_private_local_and_tailscale_addresses_are_refused(self):
        for address in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "100.64.0.10",
                        "169.254.169.254", "::1", "fd00::1"):
            with self.subTest(address=address), self.assertRaises(FetchError):
                public_address("host", 80, resolve=resolver(address))

    def test_one_private_answer_among_public_ones_is_enough_to_refuse(self):
        with self.assertRaises(FetchError):
            public_address("host", 80, resolve=resolver("93.184.216.34", "127.0.0.1"))

    def test_other_schemes_and_ports_are_refused(self):
        for url in ("file:///etc/passwd", "ftp://example.com", "http://example.com:4096/"):
            with self.subTest(url=url), self.assertRaises(FetchError):
                fetch_page(url)

    def test_html_becomes_text_with_links(self):
        html = (
            "<head><title>x</title></head><script>bad()</script>"
            "<h1>Заголовок</h1><p>Текст <a href='/a'>тут</a></p>"
        )
        self.assertEqual(
            html_to_text(html, "https://example.com/"),
            "Заголовок\nТекст тут (https://example.com/a)",
        )

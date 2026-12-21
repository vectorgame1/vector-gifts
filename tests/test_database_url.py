"""Small regression tests for configuration helpers."""
import unittest

from vector_gifts.db.session import normalize_database_url


class DatabaseUrlTests(unittest.TestCase):
    def test_render_postgres_url_is_asyncpg(self):
        self.assertEqual(normalize_database_url("postgres://user:pass@host/db"), "postgresql+asyncpg://user:pass@host/db")

    def test_standard_postgres_url_is_asyncpg(self):
        self.assertEqual(normalize_database_url("postgresql://user:pass@host/db"), "postgresql+asyncpg://user:pass@host/db")

    def test_sqlite_url_is_async(self):
        self.assertEqual(normalize_database_url("sqlite:///./local.db"), "sqlite+aiosqlite:///./local.db")

    def test_already_async_url_is_unchanged(self):
        url = "sqlite+aiosqlite:///./local.db"
        self.assertEqual(normalize_database_url(url), url)


if __name__ == "__main__":
    unittest.main()

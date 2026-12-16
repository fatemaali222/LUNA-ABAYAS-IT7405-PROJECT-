"""
Shared MongoDB test isolation helper for LUNA ABAYAS automated tests.

Redirects all PyMongo repository calls in tests to the dedicated
`abaya_store_test` database so automated tests NEVER touch or mutate
the production `abaya_store` database.
"""

from __future__ import annotations

import os
from typing import Any

from django.conf import settings

from apps.core.mongo import get_db, get_mongo_client

TEST_MONGODB_DB_NAME = os.getenv("TEST_MONGODB_DB_NAME", "abaya_store_test").strip() or "abaya_store_test"


class MongoTestIsolationMixin:
    """
    Mixin for unittest / Django TestCase classes that pins MongoDB to
    `abaya_store_test` for the duration of the test class.
    """

    _orig_mongodb_db_name: str = ""
    _orig_default_db_name: str = ""
    _orig_env_db_name: str | None = None

    @classmethod
    def setUpClass(cls) -> None:
        if TEST_MONGODB_DB_NAME == "abaya_store":
            raise RuntimeError("Refusing to run automated tests against production `abaya_store` database.")
        cls._orig_mongodb_db_name = getattr(settings, "MONGODB_DB_NAME", "abaya_store")
        cls._orig_default_db_name = str(settings.DATABASES.get("default", {}).get("NAME", "abaya_store"))
        cls._orig_env_db_name = os.environ.get("MONGODB_DB_NAME")

        os.environ["MONGODB_DB_NAME"] = TEST_MONGODB_DB_NAME
        settings.MONGODB_DB_NAME = TEST_MONGODB_DB_NAME
        if "default" in settings.DATABASES:
            settings.DATABASES["default"]["NAME"] = TEST_MONGODB_DB_NAME
        get_mongo_client.cache_clear()

        super().setUpClass()  # type: ignore[misc]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            super().tearDownClass()  # type: ignore[misc]
        finally:
            if cls._orig_env_db_name is None:
                os.environ.pop("MONGODB_DB_NAME", None)
            else:
                os.environ["MONGODB_DB_NAME"] = cls._orig_env_db_name
            settings.MONGODB_DB_NAME = cls._orig_mongodb_db_name
            if "default" in settings.DATABASES:
                settings.DATABASES["default"]["NAME"] = cls._orig_default_db_name
            get_mongo_client.cache_clear()

    def get_isolated_test_db(self) -> Any:
        db = get_db()
        if db.name == "abaya_store":
            raise RuntimeError("Safety guard triggered: test DB resolved to production `abaya_store`.")
        return db

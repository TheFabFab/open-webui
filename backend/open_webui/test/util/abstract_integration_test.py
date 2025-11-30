import logging
import os
import time

import docker
import pytest
from docker import DockerClient
from pytest_docker.plugin import get_docker_ip
from fastapi.testclient import TestClient
from sqlalchemy import text, create_engine


log = logging.getLogger(__name__)


def get_fast_api_client():
    # Importing as `open_webui.main` ensures a consistent module path so that
    # dependency overrides (set in test.util.mock_user) are applied to the same
    # FastAPI app instance used by the TestClient.
    from open_webui.main import app

    with TestClient(app) as c:
        return c


class AbstractIntegrationTest:
    BASE_PATH = None

    def create_url(self, path="", query_params=None):
        if self.BASE_PATH is None:
            raise Exception("BASE_PATH is not set")
        # Ensure the returned URL starts with a leading slash.
        # If `path` is empty, include a trailing slash so the app's router
        # (which defines routes like '/api/v1/auths/') is matched instead of
        # the SPA static files mount which can intercept requests without
        # a trailing slash and return the index.html page.
        parts = self.BASE_PATH.strip("/").split("/")
        parts = [part.strip() for part in parts if part.strip() != ""]
        path_parts = [p.strip() for p in (path or "").split("/") if p.strip() != ""]
        query_parts = ""
        if query_params:
            query_parts = "&".join(
                [f"{key}={value}" for key, value in query_params.items()]
            )
            query_parts = f"?{query_parts}"
        # Build candidates for the path both with and without a trailing slash.
        base = "/" + "/".join(parts)
        candidate_no_slash = base if not path_parts else base + "/" + "/".join(path_parts)
        candidate_slash = candidate_no_slash + ("/" if not candidate_no_slash.endswith("/") else "")

        # If the FastAPI app is importable, prefer the candidate that exactly
        # matches a registered route. This avoids cases where SPA static files
        # may intercept requests that don't match registered API routes.
        try:
            from open_webui.main import app as fastapi_app

            def route_exists(path):
                for r in fastapi_app.routes:
                    # Some route objects have a `path` attribute: compare those.
                    if getattr(r, "path", None) == path:
                        return True
                return False

            # Choose the candidate that matches an app route. If both match,
            # prefer no-slash variant. If none match, pick the no-slash candidate.
            if route_exists(candidate_no_slash):
                final_url = candidate_no_slash
            elif route_exists(candidate_slash):
                final_url = candidate_slash
            else:
                final_url = candidate_no_slash
        except Exception:
            # If app import fails for some reason (e.g. before app initialized),
            # fall back to no-slash candidate for compatibility.
            final_url = candidate_no_slash

        return final_url + query_parts

    @classmethod
    def setup_class(cls):
        pass

    def setup_method(self):
        pass

    @classmethod
    def teardown_class(cls):
        pass

    def teardown_method(self):
        pass


class AbstractPostgresTest(AbstractIntegrationTest):
    DOCKER_CONTAINER_NAME = "postgres-test-container-will-get-deleted"
    docker_client: DockerClient

    @classmethod
    def _create_db_url(cls, env_vars_postgres: dict) -> str:
        host = get_docker_ip()
        user = env_vars_postgres["POSTGRES_USER"]
        pw = env_vars_postgres["POSTGRES_PASSWORD"]
        port = 8081
        db = env_vars_postgres["POSTGRES_DB"]
        return f"postgresql://{user}:{pw}@{host}:{port}/{db}"

    @classmethod
    def setup_class(cls):
        super().setup_class()
        try:
            env_vars_postgres = {
                "POSTGRES_USER": "user",
                "POSTGRES_PASSWORD": "example",
                "POSTGRES_DB": "openwebui",
            }
            cls.docker_client = docker.from_env()
            cls.docker_client.containers.run(
                "postgres:16.2",
                detach=True,
                environment=env_vars_postgres,
                name=cls.DOCKER_CONTAINER_NAME,
                ports={5432: ("0.0.0.0", 8081)},
                command="postgres -c log_statement=all",
            )
            time.sleep(0.5)

            database_url = cls._create_db_url(env_vars_postgres)
            os.environ["DATABASE_URL"] = database_url
            retries = 10
            db = None
            while retries > 0:
                try:
                    from open_webui.config import OPEN_WEBUI_DIR

                    db = create_engine(database_url, pool_pre_ping=True)
                    db = db.connect()
                    log.info("postgres is ready!")
                    break
                except Exception as e:
                    log.warning(e)
                    time.sleep(3)
                    retries -= 1

            if db:
                # import must be after setting env!
                # Ensure alembic and peewee migrations run against the test DB
                try:
                    # Run alembic migrations explicitly to ensure SQLAlchemy tables are present
                    from open_webui.config import run_migrations as _run_migrations

                    _run_migrations()
                except Exception:
                    log.exception("Failed to run alembic migrations in test setup")

                try:
                    # Re-run peewee migrations explicitly to ensure function table exists
                    from open_webui.internal.db import handle_peewee_migration as _handle_peewee_migration

                    _handle_peewee_migration(database_url)
                except Exception:
                    log.exception("Failed to run peewee migrations in test setup")

                cls.fast_api_client = get_fast_api_client()
                db.close()
            else:
                raise Exception("Could not connect to Postgres")
        except Exception as ex:
            log.error(ex)
            cls.teardown_class()
            pytest.fail(f"Could not setup test environment: {ex}")

    def _check_db_connection(self):
        from open_webui.internal.db import Session

        retries = 10
        while retries > 0:
            try:
                Session.execute(text("SELECT 1"))
                Session.commit()
                break
            except Exception as e:
                Session.rollback()
                log.warning(e)
                time.sleep(3)
                retries -= 1

    def setup_method(self):
        super().setup_method()
        self._check_db_connection()

    @classmethod
    def teardown_class(cls) -> None:
        super().teardown_class()
        cls.docker_client.containers.get(cls.DOCKER_CONTAINER_NAME).remove(force=True)

    def teardown_method(self):
        from open_webui.internal.db import Session
        from open_webui.internal.db import engine

        # rollback everything not yet committed
        Session.commit()

        # truncate all tables
        tables = [
            "auth",
            "chat",
            "chatidtag",
            "document",
            "memory",
            "model",
            "prompt",
            "tag",
            '"user"',
        ]
        # Use CASCADE to truncate dependent tables referencing this table.
        # Use TRUNCATE CASCADE for Postgres, fallback to DELETE for SQLite.
        dialect = engine.dialect.name if hasattr(engine, "dialect") else "postgresql"
        for table in tables:
            if dialect == "sqlite":
                Session.execute(text(f"DELETE FROM {table}"))
            else:
                Session.execute(text(f"TRUNCATE TABLE {table} CASCADE"))
        Session.commit()

"""Проверки внешней конфигурации, приоритета CLI и внедрения настроек."""

from datetime import UTC, datetime, timedelta
from io import StringIO
from unittest.mock import Mock
from uuid import uuid4

import pytest

from kop_online_library import __main__ as cli
from kop_online_library.application.composition import build_application
from kop_online_library.application.config import AppConfig
from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import UserId
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.models import BookData
from kop_online_library.components.user.models import Credentials, ProfileData


def write_config(tmp_path, content):
    path = tmp_path / "config.toml"
    path.write_text(content, encoding="utf-8")
    return path


def test_load_toml_all_options(tmp_path):
    path = write_config(tmp_path, '''
catalog_provider = "sqlite"
catalog_database = "data/catalog.sqlite3"
notification_provider = "file"
notification_file = "data/notifications.jsonl"
session_ttl_seconds = 42
reservation_ttl_seconds = 120
''')
    config = AppConfig.from_toml(path)
    assert config.catalog_provider == "sqlite"
    assert config.catalog_database == "data/catalog.sqlite3"
    assert config.notification_provider == "file"
    assert config.notification_file == "data/notifications.jsonl"
    assert config.session_ttl == timedelta(seconds=42)
    assert config.reservation_ttl == timedelta(seconds=120)


def test_partial_toml_preserves_default_options(tmp_path):
    config = AppConfig.from_toml(write_config(tmp_path, 'session_ttl_seconds = 60'))
    defaults = AppConfig()
    assert config.catalog_provider == defaults.catalog_provider
    assert config.catalog_database == defaults.catalog_database
    assert config.notification_provider == defaults.notification_provider
    assert config.notification_file == defaults.notification_file
    assert config.reservation_ttl == defaults.reservation_ttl
    assert config.session_ttl == timedelta(minutes=1)


@pytest.mark.parametrize("content", [
    'unknown = 1',
    'catalog_provider = "unsupported"',
    'notification_provider = "unsupported"',
    'catalog_database = 42',
    'session_ttl_seconds = true',
    'session_ttl_seconds = 0',
    'reservation_ttl_seconds = -1',
    'reservation_ttl_seconds = 1.5',
    'reservation_ttl_seconds = 999999999999999999999999999999999999999',
    'catalog_provider = "sqlite"\nnotification_provider = "file"\n'
    'catalog_database = "same"\nnotification_file = "same"',
    'catalog_provider = "sqlite',
], ids=[
    "unknown-key", "catalog-provider", "notification-provider", "path-type",
    "boolean-ttl", "zero-ttl", "negative-ttl", "fractional-ttl", "overflow-ttl",
    "same-path", "invalid-toml",
])
def test_invalid_toml_is_rejected(tmp_path, content):
    with pytest.raises(ValueError):
        AppConfig.from_toml(write_config(tmp_path, content))


def test_cli_overrides_file_but_preserves_other_options(tmp_path, monkeypatch):
    path = write_config(tmp_path, '''
catalog_provider = "sqlite"
notification_provider = "file"
catalog_database = "original.sqlite3"
notification_file = "original.jsonl"
session_ttl_seconds = 45
''')
    run_demo = Mock()
    monkeypatch.setattr(cli, "run_demo", run_demo)
    assert cli.main([
        "--config", str(path), "--catalog", "memory", "--notification", "console",
        "--catalog-db", "override.sqlite3", "--notification-file", "override.jsonl",
    ]) == 0
    run_demo.assert_called_once()
    config = run_demo.call_args.args[0]
    assert config.catalog_provider == "memory"
    assert config.notification_provider == "console"
    assert config.catalog_database == "override.sqlite3"
    assert config.notification_file == "override.jsonl"
    assert config.session_ttl == timedelta(seconds=45)


def test_cli_without_config_uses_standard_defaults(monkeypatch):
    run_demo = Mock()
    monkeypatch.setattr(cli, "run_demo", run_demo)
    assert cli.main([]) == 0
    run_demo.assert_called_once_with(AppConfig())


@pytest.mark.parametrize("missing", [False, True], ids=["invalid", "missing"])
def test_cli_reports_config_error_before_build(tmp_path, monkeypatch, capsys, missing):
    path = tmp_path / "config.toml"
    if not missing:
        path.write_text('session_ttl_seconds = -1', encoding="utf-8")
    run_demo = Mock()
    monkeypatch.setattr(cli, "run_demo", run_demo)
    assert cli.main(["--config", str(path)]) == 1
    assert "Ошибка демонстрации:" in capsys.readouterr().err
    run_demo.assert_not_called()


def test_session_and_reservation_ttl_are_injected_from_toml(tmp_path):
    config = AppConfig.from_toml(write_config(tmp_path, '''
session_ttl_seconds = 30
reservation_ttl_seconds = 90
'''))
    now = datetime(2026, 12, 21, tzinfo=UTC)

    def clock():
        return now

    with StringIO() as stream, build_application(
        config, clock=clock, console_stream=stream,
    ) as app:
        credentials = Credentials("reader", "test-password")
        registered = app.users.register_reader(
            ProfileData("Читатель", "reader@example.org"), credentials,
        )
        assert registered.is_success
        token = app.authentication.login(credentials).data
        assert token is not None
        reader = app.authentication.validate_session(token).data
        assert reader is not None

        librarian = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
        book = app.catalog.add_book(librarian, BookData("Книга", "Автор")).data
        assert book is not None
        assert app.facade.add_copy(librarian, book.book_id, "INV-001", "Полка 1").result.is_success
        reservation = app.facade.create_reservation(reader, book.book_id).result.data
        assert reservation is not None
        assert reservation.expires_at == now + timedelta(seconds=90)

        now += timedelta(seconds=29)
        assert app.authentication.validate_session(token).is_success
        now += timedelta(seconds=1)
        assert app.authentication.validate_session(token).error_code is ErrorCode.SESSION_EXPIRED

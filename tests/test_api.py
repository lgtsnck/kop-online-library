"""Проверка взаимодействия HTTP API с предметными компонентами."""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from kop_online_library.api.app import create_app
from kop_online_library.common.identifiers import BookId


@pytest.fixture
def client() -> Iterator[TestClient]:
    # Контекст TestClient запускает lifespan и завершает его после теста.
    with TestClient(create_app()) as test_client:
        yield test_client


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_catalog_returns_real_component_data(client: TestClient) -> None:
    response = client.get("/api/books")
    assert response.status_code == 200
    books = response.json()
    assert len(books) == 6
    assert {book["available_count"] for book in books} == {0, 1, 2, 3}
    library = client.app.state.demo.library
    for book in books:
        book_id = BookId(UUID(book["book_id"]))
        source = library.catalog.get_book(book_id)
        assert source is not None
        assert source.data.title == book["title"]
        assert library.inventory.get_available_count(book_id) == book["available_count"]


def test_search_uses_catalog(client: TestClient) -> None:
    response = client.get("/api/books", params={"query": "МАККОННЕЛЛ"})
    assert response.status_code == 200
    assert [book["title"] for book in response.json()] == ["Совершенный код"]
    assert client.get("/api/books", params={"query": "несуществующая книга"}).json() == []


def test_available_filter(client: TestClient) -> None:
    response = client.get("/api/books", params={"available_only": "true"})
    assert response.status_code == 200
    assert len(response.json()) == 4
    assert all(book["available_count"] > 0 for book in response.json())


def test_favorites_with_empty_inventory_and_idempotence(client: TestClient) -> None:
    book = next(book for book in client.get("/api/books").json()
                if book["available_count"] == 0)
    book_id = book["book_id"]
    assert client.get("/api/favorites").json() == {"book_ids": []}
    path = f"/api/favorites/{book_id}"

    # Повторное добавление не создаёт дубликаты.
    for _ in range(2):
        response = client.put(path)
        assert response.status_code == 200
        assert response.json() == {"book_ids": [book_id]}

    # Проверяем состояние непосредственно через публичный контракт Favorites.
    context = client.app.state.demo
    result = context.library.favorites.list_favorites(context.reader)
    assert result.is_success
    assert result.data == [BookId(UUID(book_id))]
    assert client.get("/api/favorites").json() == {"book_ids": [book_id]}

    for _ in range(2):
        response = client.delete(path)
        assert response.status_code == 200
        assert response.json() == {"book_ids": []}


def test_unknown_book_and_invalid_id(client: TestClient) -> None:
    response = client.put(f"/api/favorites/{uuid4()}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "BookNotFound"
    assert client.put("/api/favorites/not-a-uuid").status_code == 422
    assert client.get("/api/favorites").json() == {"book_ids": []}


def test_delete_missing_favorite_is_idempotent(client: TestClient) -> None:
    response = client.delete(f"/api/favorites/{uuid4()}")
    assert response.status_code == 200
    assert response.json() == {"book_ids": []}


def test_independent_lifecycles(client: TestClient) -> None:
    book_id = client.get("/api/books").json()[0]["book_id"]
    assert client.put(f"/api/favorites/{book_id}").status_code == 200
    with TestClient(create_app()) as another:
        assert another.get("/api/favorites").json() == {"book_ids": []}
        assert another.app.state.demo.library is not client.app.state.demo.library
    assert client.get("/api/favorites").json() == {"book_ids": [book_id]}

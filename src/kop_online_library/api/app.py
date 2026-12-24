"""HTTP-адаптер онлайн-библиотеки. Используется только локально."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request

from ..application.composition import LibraryApplication, build_application
from ..application.config import AppConfig
from ..common.errors import ErrorCode
from ..common.identifiers import BookId
from ..common.result import Result
from ..common.security import ActorContext, Role
from ..components.catalog.models import BookFilters
from ..components.catalog.service import CatalogStorageError
from ..components.user.models import AccountStatus
from .demo_data import demo_identity, seed_demo
from .schemas import BookView, FavoritesView


@dataclass(frozen=True, slots=True)
class DemoContext:
    """Собранное приложение и выбранный сервером демонстрационный читатель."""

    library: LibraryApplication
    reader: ActorContext


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Для веб-демонстрации используются только новые хранилища в памяти.
    # Конфигурация и данные консольного сценария не затрагиваются.
    owner = demo_identity("web-owner", "Владелец системы")
    with build_application(AppConfig(), owner=owner) as library:
        reader = seed_demo(library, owner[1])
        app.state.demo = DemoContext(library, reader)
        try:
            yield
        finally:
            del app.state.demo


def get_context(request: Request) -> DemoContext:
    """Передаёт уже созданные компоненты обработчикам HTTP-запросов."""
    return request.app.state.demo


Context = Annotated[DemoContext, Depends(get_context)]


def _demo_reader(context: DemoContext) -> ActorContext:
    # Клиент не передаёт идентификатор читателя или роль. Это единая
    # локальная демонстрационная учётная запись, а не веб-аутентификация.
    access = context.library.users.get_access_info(context.reader.user_id)
    if access is None or access.account_status is not AccountStatus.ENABLED:
        raise HTTPException(403, detail={
            "code": "AccountDisabled", "message": "Учётная запись недоступна",
        })
    if access.role is not Role.READER:
        raise HTTPException(403, detail={
            "code": "AccessDenied", "message": "Требуется роль читателя",
        })
    return context.reader


def _check_result(result: Result) -> None:
    if result.is_success:
        return
    status, message = {
        ErrorCode.BOOK_NOT_FOUND: (404, "Книга не найдена"),
        ErrorCode.INVALID_BOOK_ID: (400, "Недопустимый идентификатор книги"),
        ErrorCode.UNAUTHORIZED: (401, "Недопустимый контекст пользователя"),
        ErrorCode.ACCESS_DENIED: (403, "Доступ запрещён"),
        ErrorCode.STORAGE_ERROR: (503, "Хранилище недоступно"),
    }.get(result.error_code, (500, "Ошибка выполнения операции"))

    # Технические подробности предметных ошибок не передаются клиенту.
    raise HTTPException(status, detail={
        "code": result.error_code.value if result.error_code else "InternalError",
        "message": message,
    })


def _favorite_view(context: DemoContext, reader: ActorContext) -> FavoritesView:
    result = context.library.favorites.list_favorites(reader)
    _check_result(result)
    if result.data is None:
        raise RuntimeError("Отсутствуют данные списка избранного")
    return FavoritesView(book_ids=result.data)


def create_app() -> FastAPI:
    """Создаёт веб-приложение с независимым жизненным циклом компонентов."""
    app = FastAPI(
        title="Онлайн-библиотека",
        description="Локальный демонстрационный HTTP API для ЛР № 5.",
        lifespan=lifespan,
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/books", response_model=list[BookView])
    def list_books(
        context: Context,
        query: Annotated[str, Query(max_length=200)] = "",
        available_only: bool = False,
    ) -> list[BookView]:
        # Поиск выполняет Catalog. Доступность предоставляет Inventory.
        # HTTP-адаптер только объединяет результаты для клиентского интерфейса.
        try:
            books = context.library.catalog.search_books(query, BookFilters())
            result = []
            for book in books:
                count = context.library.inventory.get_available_count(book.book_id)
                if available_only and count == 0:
                    continue
                data = book.data
                result.append(BookView(
                    book_id=book.book_id, title=data.title, author=data.author,
                    genre=data.genre, description=data.description,
                    available_count=count,
                ))
            return result
        except CatalogStorageError as error:
            raise HTTPException(503, detail={
                "code": "StorageError", "message": "Каталог недоступен",
            }) from error

    @app.get("/api/favorites", response_model=FavoritesView)
    def list_favorites(context: Context) -> FavoritesView:
        return _favorite_view(context, _demo_reader(context))

    @app.put("/api/favorites/{book_id}", response_model=FavoritesView)
    def add_favorite(book_id: UUID, context: Context) -> FavoritesView:
        reader = _demo_reader(context)
        _check_result(context.library.favorites.add_favorite(reader, BookId(book_id)))
        return _favorite_view(context, reader)

    @app.delete("/api/favorites/{book_id}", response_model=FavoritesView)
    def remove_favorite(book_id: UUID, context: Context) -> FavoritesView:
        reader = _demo_reader(context)
        _check_result(context.library.favorites.remove_favorite(reader, BookId(book_id)))
        return _favorite_view(context, reader)

    return app


app = create_app()

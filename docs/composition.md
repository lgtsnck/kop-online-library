# Композиционный корень приложения

Композиционный корень расположен в пакете application.
Функция build_application является простой фабрикой, которая создаёт
восемь компонентов, выбирает реализации и передаёт зависимости
через конструкторы. Существующие программные контракты не меняются.

## Конфигурация

| Параметр AppConfig | Допустимые значения | По умолчанию |
|---|---|---|
| catalog_provider | memory, sqlite | memory |
| notification_provider | console, file | console |
| catalog_database | Путь к SQLite или :memory: | runtime/catalog.sqlite3 |
| notification_file | Путь к файлу JSON Lines | runtime/notifications.jsonl |
| session_ttl | Положительный timedelta | 1 час |
| reservation_ttl | Положительный timedelta | 72 часа |

Относительные пути вычисляются относительно рабочего каталога
процесса. Родительские каталоги создаются только для выбранных
файловых реализаций. Каталог runtime исключён из Git. При использовании
других путей рабочие файлы также не следует включать в репозиторий.

Пример сборки через контекстный менеджер:

```python
from kop_online_library.application.config import AppConfig
from kop_online_library.application.composition import build_application

config = AppConfig(
    catalog_provider="sqlite",
    notification_provider="file",
)

with build_application(config) as app:
    # Здесь прикладной уровень использует собранные компоненты.
    print(type(app.catalog).__name__)
    print(type(app.notification).__name__)
```

## Архитектура выбора реализаций

```mermaid
flowchart TD
    Config["AppConfig"] --> Factory["build_application"]
    Factory --> Catalog["CatalogReader / CatalogManager"]
    Factory --> Notification["NotificationSender"]
    Catalog --> Memory["InMemoryCatalog"]
    Catalog --> SQLite["SQLiteCatalog"]
    Notification --> Console["ConsoleNotification"]
    Notification --> File["FileNotification"]
```

В композиционном корне создаются конкретные
реализации, а потребители получают их через существующие интерфейсы.
Потребители не выполняют выбор по значению конфигурации.

## Внедрение зависимостей

| Потребитель | Внедряемые зависимости |
|---|---|
| Authentication | User: CredentialReader, UserDirectory |
| Inventory | Catalog: CatalogReader |
| Reservation | Catalog, User, Inventory, Notification |
| Loan | User, Inventory, Reservation, Notification |
| Favorites | Catalog: CatalogReader |

Один и тот же экземпляр Catalog передаётся в Inventory, Reservation
и Favorites. Один экземпляр User используется для Authentication,
Reservation и Loan. Inventory, Reservation и Notification также
представлены общими экземплярами для всех своих потребителей.

Технические границы транзакций передаются функциями inventory.transaction
и reservations.transaction. Это сохраняет согласованность состояний,
не заставляя потребителей самостоятельно создавать зависимости.

## Жизненный цикл приложения

LibraryApplication хранит собранные экземпляры для прикладного уровня.
Компоненты не обращаются к LibraryApplication для поиска зависимостей.
Поэтому контейнер не используется в качестве Service Locator.

Каждый вызов build_application создаёт самостоятельное приложение.
При завершении вызывается close либо используется конструкция with.
SQLite-соединение закрывается через ExitStack, в том числе при
исключении во время сборки. Файловый канал открывает и закрывает файл
на каждую отправку. Переданный снаружи консольный поток принадлежит
вызывающему коду, поэтому приложение его не закрывает.

Учётная запись владельца может быть передана аргументом owner.
Фабрика не содержит паролей и не активирует аварийный доступ.
При отсутствии owner создаётся пустой компонент User.

Параметр clock позволяет использовать единый источник времени для
сессий, бронирований, выдач, избранного, фонда и уведомлений.
User использует собственный источник времени для аудита и аварийного
доступа согласно текущей реализации.

## Границы этапа

Композиционный корень создаёт и связывает компоненты, прикладной
обработчик BookAvailable и фасад LibraryFacade.
Фасад получает интерфейсы Inventory, Reservation и Loan, а также
функцию обработки подтверждённых событий. Подробности описаны в
[composition-patterns.md](composition-patterns.md).
Обработчик использует те же экземпляры Catalog, Favorites, User и Notification и получает
подтверждённые события через inventory.drain_available_events.
Демонстрационный сценарий реализован в application/demo.py.
Параметры запуска и результаты описаны в demo.md.
Интеграционные тесты описаны в integration-testing.md.

SQLite сохраняет только библиографические записи.
Остальные предметные хранилища пока находятся в памяти.
Выбор реализации выполняется при создании приложения, а не
путём переключения состояния работающего экземпляра.

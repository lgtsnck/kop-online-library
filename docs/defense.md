# Демонстрация изменений по лабораторным работам

Все команды выполняются в PowerShell из корневого каталога репозитория.
Теги позволяют сравнивать состояния проекта без скачивания отдельных
архивов, переключения веток и изменения рабочего дерева.

## Перед демонстрацией

```powershell
git status
git tag --list
git log --oneline --decorate -12
```

Рабочая директория должна быть чистой. В финальном состоянии ожидаются
теги v0.2.0, v0.3.0, v0.4.0, v0.5.0, v0.6.0, notification-v1.0.0,
notification-v1.1.0 и notification-v2.0.0.
Метка v0.6.0 ставится после заключительного коммита релиза приложения.

Для просмотра тегов в GitHub можно открыть список тегов или сравнение
двух версий. В локальном терминале ключ --no-pager показывает результат
без перехода в интерактивный просмотрщик. Команды diff и show ниже
не меняют код, зависимости и конфигурацию проекта.

## ЛР2. Интерфейсы и контракты

Показать интерфейс CatalogReader и CatalogManager в состоянии ЛР2
и наличие двух реализаций каталога.

```powershell
git --no-pager show v0.2.0:src/kop_online_library/components/catalog/interfaces.py
git ls-tree -r --name-only v0.2.0 -- src/kop_online_library/components/catalog
```

Подробности: [контракт Catalog](catalog-contract.md),
[интеграционное тестирование](integration-testing.md).

## ЛР3. Композиция компонентов и связанность

Показать появление LibraryFacade и изменение демонстрационного сценария.

```powershell
git --no-pager diff --stat v0.2.0 v0.3.0
git --no-pager diff v0.2.0 v0.3.0 -- src/kop_online_library/application/facade.py
git --no-pager diff v0.2.0 v0.3.0 -- src/kop_online_library/application/demo.py
```

Центральная мысль: часть координации вынесена из Demo в фасад.
Прямые зависимости Demo сократились с девяти до шести.
Не следует утверждать, что число всех связей в системе уменьшилось.

Подробности: [паттерны композиции](composition-patterns.md).

## ЛР4. DI-контейнер и внешняя конфигурация

Показать переход от сборки зависимостей вручную к провайдерам контейнера.

```powershell
git --no-pager diff --stat v0.3.0 v0.4.0
git --no-pager diff v0.3.0 v0.4.0 -- src/kop_online_library/application/composition.py
git --no-pager show v0.4.0:src/kop_online_library/application/container.py
git --no-pager show v0.4.0:config.toml
```

В терминале можно запустить оба сценария с разными конфигурациями
уже на финальной версии.

```powershell
uv run python -m kop_online_library --config config.toml
uv run python -m kop_online_library --config config.toml --catalog memory --notification console
```

Подробности: [DI и жизненные циклы](dependency-injection.md).

## ЛР5. Компонентный фронтенд

```powershell
git --no-pager diff --stat v0.4.0 v0.5.0
git --no-pager show v0.5.0:frontend/src/components/Button.jsx
git --no-pager show v0.5.0:frontend/src/App.jsx
```

Показать повторное использование Button, передачу Props, useState и
обратные вызовы. Для демонстрации в браузере запустить API и Vite
по инструкции [frontend](../frontend/README.md), найти книгу,
отфильтровать доступные книги, добавить книгу в избранное и убрать её.

Подробности: [дерево UI-компонентов и потоки данных](frontend.md).

## ЛР6. Отдельная библиотека и SemVer

```powershell
git --no-pager diff --stat v0.5.0 v0.6.0
git --no-pager diff notification-v1.0.0 notification-v1.1.0 -- packages/notification/src/kop_library_notification/interfaces.py
git --no-pager diff notification-v1.1.0 notification-v2.0.0 -- packages/notification/src/kop_library_notification/interfaces.py
git --no-pager diff notification-v1.1.0 notification-v2.0.0 -- src
```

Далее показать установленный пакет и доступные артефакты.

```powershell
Get-ChildItem wheelhouse
uv pip show kop-library-notification
uv tree --package kop-library-notification
```

По скриншотам в [документации ЛР6](package-versioning.md) показать
два ожидаемых отказа при замене 1.1.0 на 2.0.0 и результат 232 успешных
тестов после адаптации. История Git содержит рабочие состояния.
Ожидаемо неработающий промежуточный набор зависимостей и старого кода
не коммитился. Поэтому git diff показывает изменение интерфейса
и адаптацию, но не заменяет подтверждение результата запуска тестов.

## Заключительная демонстрация

```powershell
uv run python -m kop_online_library
uv run pytest -q
npm --prefix frontend test
```

Полный тестовый прогон можно выполнить заранее, если время защиты ограничено,
и показать результат. Просмотр diff и сохранённых результатов не требует
отдельных копий проекта. Если преподаватель попросит отдельный сценарий,
его можно запустить непосредственно в текущей рабочей версии.

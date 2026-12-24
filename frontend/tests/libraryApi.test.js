import assert from 'node:assert/strict'
import { test } from 'node:test'
import { getBooks, getFavorites, setFavorite } from '../src/api/libraryApi.js'

test('каталог передаёт параметры серверного поиска и фильтра', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => Response.json([]))
  assert.deepEqual(await getBooks({ query: ' Мартин Фаулер ', availableOnly: true }), [])
  const [url] = fetchMock.mock.calls[0].arguments
  const request = new URL(url, 'http://127.0.0.1')
  assert.equal(request.pathname, '/api/books')
  assert.equal(request.searchParams.get('query'), 'Мартин Фаулер')
  assert.equal(request.searchParams.get('available_only'), 'true')
})

test('каталог без фильтров запрашивает полный список', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => Response.json([]))
  await getBooks()
  assert.equal(fetchMock.mock.calls[0].arguments[0], '/api/books')
})

test('получение списка избранного', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => Response.json({ book_ids: [] }))
  assert.deepEqual(await getFavorites(), { book_ids: [] })
  assert.equal(fetchMock.mock.calls[0].arguments[0], '/api/favorites')
})

test('добавление и удаление избранного используют PUT и DELETE', async (t) => {
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => Response.json({ book_ids: [] }))
  const id = 'a9c7ba1c-e901-4d0c-8caf-0518ec6fe2da'
  await setFavorite(id, true)
  await setFavorite(id, false)
  assert.equal(fetchMock.mock.calls[0].arguments[0], `/api/favorites/${id}`)
  assert.equal(fetchMock.mock.calls[0].arguments[1].method, 'PUT')
  assert.equal(fetchMock.mock.calls[1].arguments[1].method, 'DELETE')
})

test('сообщение предметной ошибки передаётся клиенту', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({
    detail: { code: 'BookNotFound', message: 'Книга не найдена' },
  }, { status: 404 }))
  await assert.rejects(() => setFavorite('missing', true), /Книга не найдена/)
})

test('при недоступности сервера возвращается понятная ошибка', async (t) => {
  t.mock.method(globalThis, 'fetch', async () => {
    throw new TypeError('Failed to fetch')
  })
  await assert.rejects(() => getBooks(), /Не удалось связаться с сервером/)
})

test('отмена запроса не превращается в ошибку соединения', async (t) => {
  const controller = new AbortController()
  controller.abort()
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => {
    throw new DOMException('Aborted', 'AbortError')
  })
  await assert.rejects(() => getBooks({ signal: controller.signal }), { name: 'AbortError' })
  assert.equal(fetchMock.mock.calls[0].arguments[1].signal, controller.signal)
})

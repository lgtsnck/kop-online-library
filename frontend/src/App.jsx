import { useEffect, useState } from 'react'
import { getBooks, getFavorites, setFavorite } from './api/libraryApi.js'
import Header from './components/Header.jsx'
import CatalogFilters from './components/CatalogFilters.jsx'
import BookList from './components/BookList.jsx'
import Button from './components/Button.jsx'
import './App.css'

export default function App() {
  // Общее состояние принадлежит родительскому компоненту.
  const [query, setQuery] = useState('')
  const [request, setRequest] = useState({ query: '', availableOnly: false })
  const [favoritesOnly, setFavoritesOnly] = useState(false)
  const [books, setBooks] = useState([])
  const [favoriteIds, setFavoriteIds] = useState([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [actionError, setActionError] = useState('')
  const [pendingId, setPendingId] = useState(null)

  useEffect(() => {
    // Отменяем устаревшие запросы, в том числе при повторном
    // выполнении эффекта в React StrictMode.
    const controller = new AbortController()

    async function load() {
      try {
        const [catalog, favorites] = await Promise.all([
          getBooks({ ...request, signal: controller.signal }),
          getFavorites({ signal: controller.signal }),
        ])
        if (!controller.signal.aborted) {
          setBooks(catalog)
          setFavoriteIds(favorites.book_ids)
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          setLoadError(error.message)
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      }
    }

    load()
    return () => controller.abort()
  }, [request])

  function loadCatalog(nextQuery, availableOnly) {
    setLoading(true)
    setLoadError('')
    setActionError('')
    setRequest({ query: nextQuery.trim(), availableOnly })
  }

  function resetFilters() {
    setQuery('')
    setFavoritesOnly(false)
    loadCatalog('', false)
  }

  async function handleToggleFavorite(bookId, isFavorite) {
    if (loading || pendingId !== null) {
      return
    }
    setPendingId(bookId)
    setActionError('')
    try {
      // Список обновляется только после подтверждения предметной
      // операции сервером, а не изменяется оптимистически на клиенте.
      const favorites = await setFavorite(bookId, isFavorite)
      setFavoriteIds(favorites.book_ids)
    } catch (error) {
      setActionError(error.message)
    } finally {
      setPendingId(null)
    }
  }

  const busy = loading || pendingId !== null
  const visibleBooks = favoritesOnly
    ? books.filter((book) => favoriteIds.includes(book.book_id))
    : books

  return (
    <>
      <Header
        favoriteCount={favoriteIds.length}
        onRefresh={() => loadCatalog(request.query, request.availableOnly)}
        disabled={busy}
      />
      <main className="page">
        <div className="page-heading">
          <h1>Каталог книг</h1>
          <p>Найдите книгу, проверьте доступность и сохраните её в избранном.</p>
        </div>

        <CatalogFilters
          query={query}
          availableOnly={request.availableOnly}
          favoritesOnly={favoritesOnly}
          onQueryChange={setQuery}
          onSearch={() => loadCatalog(query, request.availableOnly)}
          onAvailableChange={(value) => loadCatalog(query, value)}
          onFavoritesChange={setFavoritesOnly}
          onReset={resetFilters}
          disabled={busy}
        />

        {actionError && <p className="error-message" role="alert">{actionError}</p>}

        <section className="results" aria-labelledby="results-heading" aria-busy={loading}>
          <div className="results-heading">
            <h2 id="results-heading">{favoritesOnly ? 'Избранные книги' : 'Книги'}</h2>
            {!loading && !loadError && (
              <span className="results-count" role="status">Найдено: {visibleBooks.length}</span>
            )}
          </div>

          {loading ? (
            <div className="state-panel" role="status">Загрузка каталога…</div>
          ) : loadError ? (
            <div className="state-panel" role="alert">
              <strong>Не удалось загрузить каталог</strong>
              <p>{loadError}</p>
              <Button onClick={() => loadCatalog(request.query, request.availableOnly)}>
                Повторить
              </Button>
            </div>
          ) : visibleBooks.length === 0 ? (
            <div className="state-panel">
              <strong>{favoritesOnly ? 'Нет подходящих избранных книг' : 'Книги не найдены'}</strong>
              <p>Измените поисковый запрос или сбросьте фильтры.</p>
              <Button variant="secondary" onClick={resetFilters} disabled={busy}>Сбросить фильтры</Button>
            </div>
          ) : (
            <BookList
              books={visibleBooks}
              favoriteIds={favoriteIds}
              onToggleFavorite={handleToggleFavorite}
              disabled={busy}
              pendingId={pendingId}
            />
          )}
        </section>

        <footer className="page-footer">
          Локальная демонстрация. Изменения хранятся на сервере до его перезапуска.
        </footer>
      </main>
    </>
  )
}

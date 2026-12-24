// Один модуль отвечает за HTTP-взаимодействие с Python-приложением.
async function requestJson(path, options = {}) {
  let response
  try {
    response = await fetch(path, {
      ...options,
      headers: { Accept: 'application/json' },
    })
  } catch (error) {
    if (error.name === 'AbortError') {
      throw error
    }
    throw new Error('Не удалось связаться с сервером библиотеки. Проверьте запуск API.', { cause: error })
  }

  let data
  try {
    data = await response.json()
  } catch (error) {
    if (!response.ok) {
      throw new Error(`Ошибка HTTP ${response.status}. Проверьте запуск API.`, { cause: error })
    }
    throw new Error('Сервер вернул некорректный ответ.', { cause: error })
  }

  if (!response.ok) {
    const message = data?.detail?.message
    throw new Error(typeof message === 'string' ? message : `Ошибка HTTP ${response.status}.`)
  }
  return data
}

export function getBooks({ query = '', availableOnly = false, signal } = {}) {
  const params = new URLSearchParams()
  if (query.trim()) {
    params.set('query', query.trim())
  }
  if (availableOnly) {
    params.set('available_only', 'true')
  }
  const suffix = params.size > 0 ? `?${params}` : ''
  return requestJson(`/api/books${suffix}`, { signal })
}

export function getFavorites({ signal } = {}) {
  return requestJson('/api/favorites', { signal })
}

export function setFavorite(bookId, isFavorite) {
  // PUT и DELETE идемпотентны. Сервер возвращает актуальный список.
  return requestJson(`/api/favorites/${encodeURIComponent(bookId)}`, {
    method: isFavorite ? 'PUT' : 'DELETE',
  })
}

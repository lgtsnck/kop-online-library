import Button from './Button.jsx'
import styles from './CatalogFilters.module.css'

// Компонент не хранит копии фильтров. События передаются родителю.
export default function CatalogFilters({
  query, availableOnly, favoritesOnly, onQueryChange, onSearch,
  onAvailableChange, onFavoritesChange, onReset, disabled,
}) {
  function handleSubmit(event) {
    event.preventDefault()
    onSearch()
  }

  return (
    <section className={styles.panel} aria-label="Фильтры каталога">
      <form className={styles.search} onSubmit={handleSubmit} role="search">
        <label className={styles.field} htmlFor="book-search">
          <span>Поиск по названию или автору</span>
          <input
            id="book-search"
            type="search"
            value={query}
            maxLength={200}
            placeholder="Например, Мартин Фаулер"
            onChange={(event) => onQueryChange(event.target.value)}
            disabled={disabled}
          />
        </label>
        <Button type="submit" disabled={disabled}>Найти</Button>
        <Button variant="secondary" onClick={onReset} disabled={disabled}>
          Сбросить
        </Button>
      </form>
      <div className={styles.filters}>
        <div className={styles.tabs} role="group" aria-label="Раздел каталога">
          <Button
            variant={!favoritesOnly ? 'selected' : 'secondary'}
            pressed={!favoritesOnly}
            onClick={() => onFavoritesChange(false)}
            disabled={disabled}
          >
            Все книги
          </Button>
          <Button
            variant={favoritesOnly ? 'selected' : 'secondary'}
            pressed={favoritesOnly}
            onClick={() => onFavoritesChange(true)}
            disabled={disabled}
          >
            Избранное
          </Button>
        </div>
        <label className={styles.checkbox}>
          <input
            type="checkbox"
            checked={availableOnly}
            onChange={(event) => onAvailableChange(event.target.checked)}
            disabled={disabled}
          />
          Только в наличии
        </label>
      </div>
    </section>
  )
}

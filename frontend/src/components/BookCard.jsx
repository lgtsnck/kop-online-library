import Button from './Button.jsx'
import styles from './BookCard.module.css'

export default function BookCard({
  book, isFavorite, onToggleFavorite, disabled, pending,
}) {
  const available = book.available_count > 0
  return (
    <article className={styles.card}>
      <div className={styles.metadata}>
        <span className={styles.genre}>{book.genre || 'Без жанра'}</span>
        <span className={available ? styles.available : styles.unavailable}>
          {available ? 'В наличии' : 'Нет в наличии'}
        </span>
      </div>
      <div className={styles.details}>
        <h3>{book.title}</h3>
        <p className={styles.author}>{book.author}</p>
        <p className={styles.description}>{book.description || 'Описание отсутствует.'}</p>
      </div>
      <div className={styles.footer}>
        <span className={styles.stock}>
          Свободных экземпляров: <strong>{book.available_count}</strong>
        </span>
        <Button
          variant={isFavorite ? 'selected' : 'secondary'}
          pressed={isFavorite}
          ariaLabel={`${isFavorite ? 'Удалить из избранного' : 'Добавить в избранное'}: ${book.title}`}
          onClick={() => onToggleFavorite(book.book_id, !isFavorite)}
          disabled={disabled}
        >
          {pending ? 'Сохранение…' : isFavorite ? 'В избранном' : 'В избранное'}
        </Button>
      </div>
    </article>
  )
}

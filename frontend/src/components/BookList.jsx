import BookCard from './BookCard.jsx'
import styles from './BookList.module.css'

export default function BookList({
  books, favoriteIds, onToggleFavorite, disabled, pendingId,
}) {
  return (
    <div className={styles.grid}>
      {books.map((book) => (
        <BookCard
          key={book.book_id}
          book={book}
          isFavorite={favoriteIds.includes(book.book_id)}
          onToggleFavorite={onToggleFavorite}
          disabled={disabled}
          pending={book.book_id === pendingId}
        />
      ))}
    </div>
  )
}

import Button from './Button.jsx'
import styles from './Header.module.css'

export default function Header({ favoriteCount, onRefresh, disabled }) {
  return (
    <header className={styles.header}>
      <div className={styles.inner}>
        <a className={styles.brand} href="/" aria-label="Онлайн-библиотека, главная">
          <span className={styles.mark} aria-hidden="true">Б</span>
          <span>Онлайн-библиотека</span>
        </a>
        <div className={styles.actions}>
          <div className={styles.reader}>
            <strong>Демонстрационный читатель</strong>
            <span>В избранном: {favoriteCount}</span>
          </div>
          <Button
            variant="secondary"
            onClick={onRefresh}
            disabled={disabled}
          >
            Обновить
          </Button>
        </div>
      </div>
    </header>
  )
}

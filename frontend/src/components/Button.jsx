import styles from './Button.module.css'

// Внешний вид и обработчик задаются через Props.
export default function Button({
  children, onClick, variant = 'primary', type = 'button',
  disabled = false, pressed, ariaLabel,
}) {
  return (
    <button
      type={type}
      className={`${styles.button} ${styles[variant]}`}
      onClick={onClick}
      disabled={disabled}
      aria-pressed={pressed}
      aria-label={ariaLabel}
    >
      {children}
    </button>
  )
}

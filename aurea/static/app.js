// Общие действия интерфейса, которые работают на всех страницах.

// Меню уведомлений закрывается при нажатии снаружи или по Escape.
const notices = document.querySelector(".notice-menu");

if (notices) {
  document.addEventListener("click", (event) => {
    if (notices.open && !notices.contains(event.target)) {
      notices.open = false;
    }
  });
  notices.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && notices.open) {
      notices.open = false;
      // Возвращаем фокус на кнопку, чтобы продолжить пользоваться клавиатурой.
      notices.querySelector("summary").focus();
    }
  });
}

// После проверки формы сразу переводим фокус на первое поле с ошибкой.
document.querySelector("[aria-invalid='true']")?.focus();

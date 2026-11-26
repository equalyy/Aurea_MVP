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
      notices.querySelector("summary").focus();
    }
  });
}

document.querySelector("[aria-invalid='true']")?.focus();

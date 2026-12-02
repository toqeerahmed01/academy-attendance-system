document.addEventListener("click", event => {
  const button = event.target.closest("[data-confirm]");
  if (button && !window.confirm(button.dataset.confirm)) {
    event.preventDefault();
    event.stopPropagation();
  }
});

const sidebarToggle = document.querySelector("[data-sidebar-toggle]");
const sidebar = document.getElementById("app-sidebar");
if (sidebarToggle && sidebar) {
  const setSidebarOpen = open => {
    document.body.classList.toggle("nav-collapsed", !open);
    sidebarToggle.setAttribute("aria-expanded", String(open));
  };
  if (window.matchMedia("(max-width: 991.98px)").matches) {
    setSidebarOpen(false);
  }
  sidebarToggle.addEventListener("click", () => {
    setSidebarOpen(document.body.classList.contains("nav-collapsed"));
  });
  sidebar.addEventListener("click", event => {
    if (event.target.closest("a") && window.matchMedia("(max-width: 991.98px)").matches) {
      setSidebarOpen(false);
    }
  });
}

const themeToggle = document.querySelector("[data-theme-toggle]");
if (themeToggle) {
  const applyTheme = dark => {
    document.body.classList.toggle("theme-dark", dark);
    themeToggle.setAttribute("aria-pressed", String(dark));
    themeToggle.textContent = dark ? "Light mode" : "Dark mode";
  };
  applyTheme(window.localStorage.getItem("academy-theme") === "dark");
  themeToggle.addEventListener("click", () => {
    const dark = !document.body.classList.contains("theme-dark");
    window.localStorage.setItem("academy-theme", dark ? "dark" : "light");
    applyTheme(dark);
  });
}

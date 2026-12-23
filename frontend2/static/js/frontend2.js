/* AI Resume Analyzer — Frontend2 Interactions */

document.addEventListener("DOMContentLoaded", () => {
  // 1. Loading state & duplicate submission prevention on analysis forms
  const analysisForms = document.querySelectorAll("form.analysis-form");
  const loadingOverlay = document.getElementById("loadingOverlay");

  analysisForms.forEach((form) => {
    form.addEventListener("submit", () => {
      const submitBtn = form.querySelector("button[type='submit']");
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Analyzing resume...";
      }
      if (loadingOverlay) {
        loadingOverlay.style.display = "flex";
      }
    });
  });

  // 2. Table live search filtering (#tableSearch or #tableFilter)
  const searchInputs = document.querySelectorAll("#tableSearch, #tableFilter");
  searchInputs.forEach((input) => {
    input.addEventListener("input", (event) => {
      const query = event.target.value.trim().toLowerCase();
      const rows = document.querySelectorAll(".data-table tbody tr");
      rows.forEach((row) => {
        const text = row.textContent.toLowerCase();
        row.style.display = text.includes(query) ? "" : "none";
      });
    });
  });

  // 3. Confirm deletion for permanent candidate record removal
  const deleteForms = document.querySelectorAll("form.delete-form");
  deleteForms.forEach((form) => {
    form.addEventListener("submit", (event) => {
      const ok = window.confirm(
        "Delete this analysis permanently? Associated skill gaps and learning progress will also be removed."
      );
      if (!ok) {
        event.preventDefault();
      }
    });
  });

  // 4. Password visibility toggle using Lucide SVG icons (zero emojis)
  const eyeSvg =
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>';
  const eyeOffSvg =
    '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M9.88 9.88a3 3 0 1 0 4.24 4.24"/><path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c7 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68"/><path d="M6.61 6.61A13.526 13.526 0 0 0 2 12s3 7 10 7a9.74 9.74 0 0 0 5.39-1.61"/><line x1="2" x2="22" y1="2" y2="22"/></svg>';

  const toggleButtons = document.querySelectorAll(".password-toggle-btn");
  toggleButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-target");
      const input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;
      const isPassword = input.getAttribute("type") === "password";
      input.setAttribute("type", isPassword ? "text" : "password");
      btn.setAttribute("aria-pressed", String(isPassword));
      btn.setAttribute("aria-label", isPassword ? "Hide password" : "Show password");
      btn.innerHTML = isPassword ? eyeOffSvg : eyeSvg;
    });
  });

  // 5. Responsive hamburger navigation across Desktop, Tablet, and Mobile
  const menuBtn = document.getElementById("mobileMenuBtn");
  const sidebar = document.getElementById("appSidebar");
  const backdrop = document.getElementById("sidebarBackdrop");
  const DESKTOP_STORAGE_KEY = "ai_resume_sidebar_desktop";
  const TABLET_STORAGE_KEY = "ai_resume_sidebar_tablet";

  function safeStorageGet(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (err) {
      return null;
    }
  }

  function safeStorageSet(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch (err) {
      // Ignore storage errors in restricted browsing contexts
    }
  }

  function getViewportMode() {
    const width = window.innerWidth;
    if (width <= 767) return "mobile";
    if (width <= 1024) return "tablet";
    return "desktop";
  }

  function isMenuOpenForViewport() {
    const mode = getViewportMode();
    if (mode === "mobile") {
      return document.body.classList.contains("sidebar-open");
    }
    if (mode === "tablet") {
      return document.body.classList.contains("tablet-sidebar-expanded");
    }
    return !document.body.classList.contains("sidebar-collapsed");
  }

  function syncToggleButton() {
    if (!menuBtn) return;
    const isOpen = isMenuOpenForViewport();
    menuBtn.setAttribute("aria-expanded", String(isOpen));
    menuBtn.setAttribute("aria-label", isOpen ? "Close navigation menu" : "Open navigation menu");
    if (backdrop) {
      backdrop.setAttribute("aria-hidden", String(!document.body.classList.contains("sidebar-open")));
    }
  }

  function applyStoredPreferences() {
    const mode = getViewportMode();
    if (mode === "desktop") {
      const desktopPref = safeStorageGet(DESKTOP_STORAGE_KEY);
      document.body.classList.toggle("sidebar-collapsed", desktopPref === "collapsed");
      document.body.classList.remove("sidebar-open");
    } else if (mode === "tablet") {
      const tabletPref = safeStorageGet(TABLET_STORAGE_KEY);
      document.body.classList.toggle("tablet-sidebar-expanded", tabletPref === "expanded");
      document.body.classList.remove("sidebar-open");
    }
    syncToggleButton();
  }

  function closeActiveMenu(returnFocus) {
    const mode = getViewportMode();
    if (mode === "mobile") {
      document.body.classList.remove("sidebar-open");
    } else if (mode === "tablet") {
      document.body.classList.remove("tablet-sidebar-expanded");
      safeStorageSet(TABLET_STORAGE_KEY, "compact");
    } else {
      document.body.classList.add("sidebar-collapsed");
      safeStorageSet(DESKTOP_STORAGE_KEY, "collapsed");
    }
    syncToggleButton();
    if (returnFocus && menuBtn) {
      menuBtn.focus();
    }
  }

  applyStoredPreferences();

  if (menuBtn) {
    menuBtn.addEventListener("click", () => {
      const mode = getViewportMode();
      if (mode === "mobile") {
        const nextOpen = !document.body.classList.contains("sidebar-open");
        document.body.classList.toggle("sidebar-open", nextOpen);
      } else if (mode === "tablet") {
        const nextExpanded = !document.body.classList.contains("tablet-sidebar-expanded");
        document.body.classList.toggle("tablet-sidebar-expanded", nextExpanded);
        safeStorageSet(TABLET_STORAGE_KEY, nextExpanded ? "expanded" : "compact");
      } else {
        const nextCollapsed = !document.body.classList.contains("sidebar-collapsed");
        document.body.classList.toggle("sidebar-collapsed", nextCollapsed);
        safeStorageSet(DESKTOP_STORAGE_KEY, nextCollapsed ? "collapsed" : "expanded");
      }
      syncToggleButton();
    });
  }

  if (backdrop) {
    backdrop.addEventListener("click", () => closeActiveMenu(true));
  }

  if (sidebar) {
    sidebar.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => {
        if (getViewportMode() === "mobile" && document.body.classList.contains("sidebar-open")) {
          document.body.classList.remove("sidebar-open");
          syncToggleButton();
        }
      });
    });
  }

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const mode = getViewportMode();
    if (mode === "mobile" && document.body.classList.contains("sidebar-open")) {
      closeActiveMenu(true);
    } else if (mode === "tablet" && document.body.classList.contains("tablet-sidebar-expanded")) {
      closeActiveMenu(true);
    } else if (
      mode === "desktop" &&
      !document.body.classList.contains("sidebar-collapsed") &&
      ((sidebar && sidebar.contains(document.activeElement)) || document.activeElement === menuBtn)
    ) {
      closeActiveMenu(true);
    }
  });

  window.addEventListener("resize", () => {
    applyStoredPreferences();
  });

  // 6. Light / Dark theme toggle persisted in localStorage
  const themeBtn = document.getElementById("themeToggleBtn");
  const THEME_STORAGE_KEY = "ai_resume_theme";

  function syncThemeButton() {
    if (!themeBtn) return;
    const isDark = document.documentElement.classList.contains("dark");
    themeBtn.setAttribute("aria-pressed", String(isDark));
    themeBtn.setAttribute("aria-label", isDark ? "Switch to light mode" : "Switch to dark mode");
  }

  const storedTheme = safeStorageGet(THEME_STORAGE_KEY);
  if (storedTheme === "dark") {
    document.documentElement.classList.add("dark");
  } else if (storedTheme === "light") {
    document.documentElement.classList.remove("dark");
  }
  syncThemeButton();

  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const nextDark = !document.documentElement.classList.contains("dark");
      document.documentElement.classList.toggle("dark", nextDark);
      safeStorageSet(THEME_STORAGE_KEY, nextDark ? "dark" : "light");
      syncThemeButton();
    });
  }
});

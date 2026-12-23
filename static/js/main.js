/* Enterprise AI Resume Analyzer: Client-Side Interactivity */

document.addEventListener("DOMContentLoaded", () => {
  // 1. Loading state & duplicate submission prevention on analysis forms
  const analysisForms = document.querySelectorAll("form.analysis-form");
  const loadingOverlay = document.getElementById("loadingOverlay");

  analysisForms.forEach((form) => {
    form.addEventListener("submit", () => {
      const submitBtn = form.querySelector("button[type='submit']");
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.innerText = "Analyzing Resume... Please wait";
      }

      if (loadingOverlay) {
        loadingOverlay.style.display = "flex";
      }
    });
  });

  // 2. Table search filtering
  const tableSearchInput = document.getElementById("tableSearch");
  if (tableSearchInput) {
    tableSearchInput.addEventListener("keyup", (e) => {
      const query = e.target.value.toLowerCase();
      const rows = document.querySelectorAll(".data-table tbody tr");
      rows.forEach((row) => {
        const text = row.textContent.toLowerCase();
        row.style.display = text.includes(query) ? "" : "none";
      });
    });
  }

  // 3. Confirm deletion
  const deleteForms = document.querySelectorAll("form.delete-form");
  deleteForms.forEach((form) => {
    form.addEventListener("submit", (e) => {
      if (!confirm("Are you sure you want to delete this analysis? All associated skill gaps and progress will be permanently removed.")) {
        e.preventDefault();
      }
    });
  });

  // 4. Password visibility toggle
  const toggleButtons = document.querySelectorAll(".password-toggle-btn");
  toggleButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-target");
      const input = document.getElementById(targetId);
      if (input) {
        const isPassword = input.getAttribute("type") === "password";
        input.setAttribute("type", isPassword ? "text" : "password");
        btn.textContent = isPassword ? "🙈" : "👁️";
      }
    });
  });

  // 5. Responsive hamburger navigation across Desktop, Tablet, and Mobile
  const menuBtn = document.getElementById("mobileMenuBtn");
  const sidebar = document.getElementById("appSidebar");
  const backdrop = document.getElementById("sidebarBackdrop");
  const DESKTOP_STORAGE_KEY = "ai_resume_sidebar_desktop";
  const TABLET_STORAGE_KEY = "ai_resume_sidebar_tablet";

  function safeStorageGet(key) {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }

  function safeStorageSet(key, value) {
    try { window.localStorage.setItem(key, value); } catch (e) {}
  }

  function getViewportMode() {
    const w = window.innerWidth;
    if (w <= 767) return "mobile";
    if (w <= 1024) return "tablet";
    return "desktop";
  }

  function isMenuOpenForViewport() {
    const mode = getViewportMode();
    if (mode === "mobile") return document.body.classList.contains("sidebar-open");
    if (mode === "tablet") return document.body.classList.contains("tablet-sidebar-expanded");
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
      document.body.classList.toggle("sidebar-collapsed", safeStorageGet(DESKTOP_STORAGE_KEY) === "collapsed");
      document.body.classList.remove("sidebar-open");
    } else if (mode === "tablet") {
      document.body.classList.toggle("tablet-sidebar-expanded", safeStorageGet(TABLET_STORAGE_KEY) === "expanded");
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
    if (returnFocus && menuBtn) menuBtn.focus();
  }

  applyStoredPreferences();

  if (menuBtn) {
    menuBtn.addEventListener("click", () => {
      const mode = getViewportMode();
      if (mode === "mobile") {
        document.body.classList.toggle("sidebar-open");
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

  window.addEventListener("resize", applyStoredPreferences);
});

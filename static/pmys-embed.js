(function () {
  if (window.pmysGatewayReady) return;
  window.pmysGatewayReady = true;
  try {
    const parentRoot = window.parent.document.documentElement;
    const updateTheme = () => {
      const preference = window.parent === window ? localStorage.getItem("theme") : null;
      const dark =
        window.parent !== window
          ? parentRoot.classList.contains("dark")
          : preference === "dark" ||
            (preference !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
      document.documentElement.classList.toggle("dark", dark);
      document.documentElement.setAttribute("data-bs-theme", dark ? "dark" : "light");
    };
    updateTheme();
    if (window.parent === window) {
      window.addEventListener("storage", updateTheme);
      window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", updateTheme);
    } else
      new MutationObserver(updateTheme).observe(parentRoot, {
        attributes: true,
        attributeFilter: ["class"],
      });
  } catch {}

  const originalFetch = window.fetch.bind(window);
  const prefix = "/apps/" + window.location.pathname.split("/")[2];
  let session;
  function loadSession() {
    if (!session) {
      session = originalFetch("/api/auth/me", {
        credentials: "same-origin",
        cache: "no-store",
      })
        .then(async (response) => {
          if (!response.ok) throw Error("PMYS oturumu doğrulanamadı.");
          const user = await response.json();
          if (!user.csrf) throw Error("Oturum bilgisi eksik.");
          return user;
        })
        .catch((error) => {
          session = null;
          throw error;
        });
    }
    return session;
  }
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) session = null;
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") session = null;
  });
  function scoped(input) {
    const url = new URL(input, window.location.href);
    if (
      url.origin === window.location.origin &&
      !url.pathname.startsWith("/apps/") &&
      !url.pathname.startsWith("/ui/") &&
      !url.pathname.startsWith("/api/")
    ) {
      url.pathname = prefix + url.pathname;
    } else if (
      url.origin === window.location.origin &&
      url.pathname.startsWith("/api/") &&
      !url.pathname.startsWith("/api/modules/") &&
      !url.pathname.startsWith("/api/auth/")
    ) {
      url.pathname = prefix + url.pathname;
    }
    return url.href;
  }
  window.fetch = async function (input, options) {
    const request = new Request(
      scoped(input instanceof Request ? input.url : input),
      input instanceof Request ? input : options,
    );
    if (
      request.method !== "GET" &&
      request.method !== "HEAD" &&
      new URL(request.url).origin === window.location.origin
    ) {
      const user = await loadSession();
      request.headers.set("X-PMYS-CSRF", user.csrf);
    }
    const response = await originalFetch(request);
    if (response.status === 401 || response.status === 403) session = null;
    return response;
  };
  const originalOpen = XMLHttpRequest.prototype.open;
  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.pmysMethod = method.toUpperCase();
    this.pmysUrl = scoped(url);
    return originalOpen.call(this, method, this.pmysUrl, ...rest);
  };
  XMLHttpRequest.prototype.send = function (body) {
    if (this.pmysMethod === "GET" || this.pmysMethod === "HEAD")
      return originalSend.call(this, body);
    loadSession()
      .then((user) => {
        if (new URL(this.pmysUrl).origin === window.location.origin)
          this.setRequestHeader("X-PMYS-CSRF", user.csrf);
        this.addEventListener(
          "loadend",
          () => {
            if (this.status === 401 || this.status === 403) session = null;
          },
          { once: true },
        );
        originalSend.call(this, body);
      })
      .catch(() => this.dispatchEvent(new Event("error")));
  };
})();

document.addEventListener("DOMContentLoaded", () => {
  for (const input of document.querySelectorAll("[data-pm-filter]")) {
    const message = document.createElement("p");
    message.className = "pm-search-empty";
    message.setAttribute("role", "status");
    message.hidden = true;
    const list = document.querySelector(input.dataset.pmFilter)?.closest("table, .list-group");
    (list || input.closest(".input-group") || input).after(message);
    const normalize = (value) =>
      value.toLocaleLowerCase("tr-TR").replaceAll("ı", "i").normalize("NFD").replace(/\p{M}/gu, "");
    input.addEventListener("input", () => {
      const query = normalize(input.value.trim());
      let found = false;
      for (const item of document.querySelectorAll(input.dataset.pmFilter)) {
        item.hidden = !normalize(item.textContent).includes(query);
        if (!item.hidden) found = true;
      }
      message.hidden = !query || found;
      message.textContent = message.hidden ? "" : "Aramanızla eşleşen kayıt bulunamadı.";
    });
  }
});

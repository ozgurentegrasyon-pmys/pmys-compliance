(function () {
  const root = document.documentElement;
  const listeners = new Set();
  const roles = [
    "accent",
    "secondary",
    "info",
    "success",
    "warning",
    "danger",
    "ink",
    "muted",
    "line",
    "surface",
  ];

  function palette() {
    const probe = document.createElement("span");
    probe.hidden = true;
    document.body.append(probe);
    const colors = { dark: root.classList.contains("dark") };
    for (const role of roles) {
      probe.style.color = "var(--pm-" + role + ")";
      colors[role] = getComputedStyle(probe).color;
    }
    probe.remove();
    return colors;
  }

  new MutationObserver(() => {
    if (!listeners.size) return;
    const colors = palette();
    for (const listener of listeners) listener(colors);
  }).observe(root, { attributes: true, attributeFilter: ["class"] });

  window.watchPmysChartTheme = function (listener) {
    listeners.add(listener);
    listener(palette());
  };

  window.enablePmysChartJsTheme = function () {
    let colors;
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.register({
      id: "pmys-theme",
      beforeUpdate(chart) {
        chart.options.color = colors.muted;
        chart.options.borderColor = colors.line;
        for (const dataset of chart.data.datasets) {
          const roles = dataset.pmysColors;
          if (Array.isArray(roles)) {
            dataset.backgroundColor = roles.map((role) => colors[role]);
            dataset.borderColor = colors.surface;
          } else if (roles) {
            dataset.backgroundColor = colors[roles];
          }
        }
      },
    });
    window.watchPmysChartTheme((palette) => {
      colors = palette;
      Chart.defaults.color = colors.muted;
      Chart.defaults.borderColor = colors.line;
      Object.values(Chart.instances).forEach((chart) => chart.update("none"));
    });
  };
})();

function watchComplianceOverview() {
  const readData = (source) => JSON.parse(source.getElementById("overviewData").textContent);
  const charts = {};
  const configs = {
    riskPolarChart: {
      type: "polarArea",
      dataset: { pmysColors: ["accent", "info", "secondary", "success", "warning", "muted"] },
      options: { scales: { r: { display: false, ticks: { callback: (value) => String(value) } } } },
    },
    topViolatorsChart: {
      type: "bar",
      dataset: { label: "Bulgu sayısı", pmysColors: "accent", borderRadius: 20, barThickness: 15 },
      options: {
        indexAxis: "y",
        plugins: { legend: { display: false } },
        scales: {
          x: {
            grid: { display: false },
            ticks: { precision: 0, callback: (value) => String(value) },
          },
          y: { grid: { display: false } },
        },
      },
    },
    riskDensityChart: {
      type: "doughnut",
      dataset: { pmysColors: ["danger", "warning", "info", "success"], hoverOffset: 4 },
      options: {
        plugins: { legend: { position: "bottom", labels: { usePointStyle: true, padding: 15 } } },
        cutout: "70%",
      },
    },
  };

  function updateCharts(series) {
    for (const [id, config] of Object.entries(configs)) {
      const canvas = document.getElementById(id);
      const labels = series[id].map((entry) => entry[0]);
      const data = series[id].map((entry) => entry[1]);
      if (!charts[id]) {
        charts[id] = new Chart(canvas, {
          type: config.type,
          data: { labels, datasets: [{ data, ...config.dataset }] },
          options: {
            animation: false,
            responsive: true,
            maintainAspectRatio: false,
            ...config.options,
          },
        });
        continue;
      }
      const chart = charts[id];
      const hidden = new Set(
        chart.data.labels.filter((_, index) => !chart.getDataVisibility(index)),
      );
      chart.data.labels = labels;
      chart.data.datasets[0].data = data;
      labels.forEach((label, index) => {
        if (chart.getDataVisibility(index) === hidden.has(label)) chart.toggleDataVisibility(index);
      });
      chart.update("none");
    }
  }

  updateCharts(readData(document));
  const refresh = document.getElementById("refreshOverview");
  const alert = document.getElementById("overviewError");
  const search = document.getElementById("agentSearch");
  const sections = [
    ".greeting-card p",
    ".integrity-card",
    ".kpi-total",
    ".kpi-kvkk .kpi-value",
    ".kpi-rekabet .kpi-value",
    ".kpi-active .kpi-value",
    "#recentFindings tbody",
    "#recentScans",
    "#agentTable tbody",
  ];
  let pending = false;

  async function reload() {
    if (pending || document.hidden) return;
    pending = true;
    refresh.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(location.href, {
        cache: "no-store",
        signal: AbortSignal.timeout(20000),
      });
      if (!response.ok) throw new Error("Özet alınamadı.");
      const next = new DOMParser().parseFromString(await response.text(), "text/html");
      const data = readData(next);
      const pairs = sections.map((selector) => [
        document.querySelector(selector),
        next.querySelector(selector),
      ]);
      if (pairs.some(([current, replacement]) => !current || !replacement))
        throw new Error("Özet eksik.");
      const focused = document.activeElement.closest("#agentTable a");
      const top = window.scrollY;
      for (const [current, replacement] of pairs) {
        if (current.className !== replacement.className) current.className = replacement.className;
        if (current.innerHTML !== replacement.innerHTML)
          current.replaceChildren(...replacement.childNodes);
      }
      for (const canvas of next.querySelectorAll(".chart-container canvas")) {
        const target = document.getElementById(canvas.id);
        const empty = canvas.parentElement.querySelector(".pm-chart-empty");
        const previous = target.parentElement.querySelector(".pm-chart-empty");
        if (empty && !previous) target.before(empty);
        if (!empty && previous) previous.remove();
      }
      updateCharts(data);
      search.dispatchEvent(new Event("input"));
      if (focused && !focused.isConnected) {
        const link = Array.from(document.querySelectorAll("#agentTable a")).find(
          (a) => a.href === focused.href,
        );
        (link || search).focus({ preventScroll: true });
      }
      alert.hidden = true;
      if (window.scrollY !== top) window.scrollTo({ top, behavior: "instant" });
    } catch {
      alert.hidden = false;
    } finally {
      refresh.removeAttribute("aria-busy");
      pending = false;
    }
  }

  refresh.addEventListener("click", reload);
  document.addEventListener("visibilitychange", reload);
  window.setInterval(reload, 30000);
}

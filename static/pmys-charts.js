(function () {
  const root = document.documentElement;
  const listeners = new Set();
  const roles = ["accent", "secondary", "info", "success", "warning", "danger", "ink", "muted", "line", "surface"];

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
            dataset.backgroundColor = roles.map(role => colors[role]);
            dataset.borderColor = colors.surface;
          } else if (roles) {
            dataset.backgroundColor = colors[roles];
          }
        }
      }
    });
    window.watchPmysChartTheme(palette => {
      colors = palette;
      Chart.defaults.color = colors.muted;
      Chart.defaults.borderColor = colors.line;
      Object.values(Chart.instances).forEach(chart => chart.update("none"));
    });
  };
})();

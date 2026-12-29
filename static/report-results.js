function mountComplianceReport({ module, root, label }) {
  const byId = (id) => document.getElementById(id);
  const category = module === "kvkk" ? "KVKK" : "Rekabet";
  const list = byId("filesList");
  const badge = byId("fileCountBadge");
  const modalElement = byId("violationDetailModal");
  const modal = new bootstrap.Modal(modalElement);
  const details = byId("violationListContainer");
  let fileRequest = 0;
  let detailRequest = 0;
  let opener;
  let refreshOnClose = false;
  const downloads = new WeakMap();

  function url(path, params) {
    return root + path + "/?" + new URLSearchParams({ module, ...params });
  }

  async function read(path, params) {
    const response = await fetch(url(path, params), {
      cache: "no-store",
      signal: AbortSignal.timeout(20000),
    });
    if (!response.ok) throw new Error("Rapor verisi alınamadı.");
    return response.json();
  }

  function message(target, text, retry, action = "Yeniden dene") {
    const node = document.createElement("div");
    node.className = retry ? "alert alert-warning m-2" : "text-center text-muted p-3";
    node.setAttribute("role", retry ? "alert" : "status");
    node.textContent = text;
    if (retry) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "pm-button btn btn-outline-primary btn-sm ms-2";
      button.textContent = action;
      button.addEventListener("click", retry);
      node.append(button);
    }
    target.replaceChildren(node);
  }

  function appendFile(row, file) {
    const entry = document.createElement("div");
    entry.className =
      "list-group-item file-item p-3 d-flex justify-content-between align-items-center gap-2 mb-2";
    entry.innerHTML = `
            <div class="flex-grow-1" style="min-width:0;overflow-wrap:anywhere">
                <code class="text-dark fw-bold" dir="auto"></code>
                <div class="d-flex flex-wrap gap-2 mt-2">
                    <span class="badge bg-label-info"></span>
                    <small class="text-muted"></small>
                </div>
            </div>
            <button type="button" class="pm-button btn btn-primary btn-sm">Ayrıntılar</button>`;
    entry.querySelector("code").textContent = file.file_path;
    entry.querySelector(".badge").textContent = file.v_count + " bulgu";
    entry.querySelector("small").textContent = file.last_detected;
    const button = entry.querySelector("button");
    button.addEventListener("click", () => showDetails(row, file.file_path, button));
    list.append(entry);
  }

  function selectRow(row) {
    for (const item of document.querySelectorAll(".agent-row")) {
      item.classList.toggle("agent-active", item === row);
      item.querySelector("button").setAttribute("aria-pressed", String(item === row));
    }
  }

  function clearSelection() {
    fileRequest++;
    id = null;
    selectRow(null);
    list.replaceChildren();
    badge.textContent = "";
    byId("selectedAgentTitle").textContent = "";
    byId("agentPdfBtn").removeAttribute("href");
    byId("agentPdfError").replaceChildren();
    byId("filesContainer").hidden = true;
    byId("emptyState").hidden = false;
  }

  async function loadFiles(row, background = false) {
    if (!row || row.hidden) return clearSelection();
    const request = ++fileRequest;
    const clientId = row.dataset.agentId;
    selectRow(row);
    byId("emptyState").hidden = true;
    byId("filesContainer").hidden = false;
    byId("selectedAgentTitle").textContent = row.dataset.agentName;
    const pdf = byId("agentPdfBtn");
    pdf.href = url("generate-pdf", { mode: "full", client_id: clientId });
    if (!downloads.get(pdf)?.has(pdf.href)) pdf.removeAttribute("aria-busy");
    byId("agentPdfError").replaceChildren();
    if (!background) {
      badge.textContent = "";
      message(list, "Dosyalar yükleniyor…");
    }
    try {
      const files = await read("agent-files-api/" + encodeURIComponent(clientId));
      if (request !== fileRequest) return;
      if (!Array.isArray(files)) throw new Error("Dosya listesi geçersiz.");
      if (
        !background &&
        files.reduce((sum, file) => sum + file.v_count, 0) !== Number(row.dataset.count)
      ) {
        refreshReport();
      }
      list.replaceChildren();
      badge.textContent = "";
      if (!files.length) {
        message(list, category + " bulgusu yok.");
        return;
      }
      badge.textContent = files.length + " dosya";
      for (const file of files) appendFile(row, file);
    } catch {
      if (request === fileRequest) {
        badge.textContent = "";
        message(list, "Dosya listesi alınamadı.", () => loadFiles(byId(row.id)));
      }
    }
  }

  function finding(item) {
    const node = byId("finding-template").content.cloneNode(true);
    const set = (name, value) => (node.querySelector("." + name).textContent = value || "—");
    const methods = {
      AI_ANALYSIS: "Yapay zekâ",
      BASIC_SCAN: "Temel tarama",
      REKABET_ANALYSIS: "Rekabet analizi",
    };
    const modes = { basic: "Temel", advanced: "Gelişmiş", hybrid: "Karma" };
    const colors = { Kritik: "danger", Yüksek: "warning", Orta: "info", Düşük: "success" };
    const color = colors[item.risk_level] || "secondary";
    const score = Math.min(100, Math.max(0, Number(item.risk_score) || 0));
    set("finding-type", item.pii_type);
    set("finding-description", item.explanation);
    set("finding-time", item.detected_at);
    set("finding-method", methods[item.method] || item.method);
    set("finding-mode", modes[item.scan_mode] || item.scan_mode);
    set("finding-level", item.risk_level + " · %" + score.toLocaleString("tr-TR"));
    node.querySelector(".finding-level").classList.add("text-" + color);
    node.querySelector(".analysis-item").style.borderLeftColor = "var(--pm-" + color + ")";
    const bar = node.querySelector(".progress-bar");
    bar.classList.add("bg-" + color);
    bar.style.width = score + "%";
    bar.setAttribute("aria-valuenow", score);
    return node;
  }

  async function loadDetails(params) {
    const request = ++detailRequest;
    byId("modalLoading").hidden = false;
    byId("modalData").hidden = true;
    byId("filePdfError").replaceChildren();
    const pdf = byId("fileSpecificPdfBtn");
    pdf.hidden = true;
    details.replaceChildren();
    try {
      const data = await read("violation-detail", params);
      if (request !== detailRequest) return;
      if (!Array.isArray(data.violations)) throw new Error("Bulgu listesi geçersiz.");
      if (!data.violations.length) {
        refreshOnClose = true;
        message(details, "Bu dosyada artık bulgu yok.");
        return;
      }
      const fragment = document.createDocumentFragment();
      for (const item of data.violations) fragment.append(finding(item));
      details.append(fragment);
      const report = { mode: "full", ...params };
      if (data.revision) report.revision = data.revision;
      pdf.href = url("generate-pdf", report);
      if (!downloads.get(pdf)?.has(pdf.href)) pdf.removeAttribute("aria-busy");
      pdf.hidden = false;
    } catch {
      if (request === detailRequest) {
        message(details, "Bulgu ayrıntıları alınamadı.", () => loadDetails(params));
      }
    } finally {
      if (request === detailRequest) {
        byId("modalLoading").hidden = true;
        byId("modalData").hidden = false;
      }
    }
  }

  function showDetails(row, path, button) {
    opener = button;
    byId("m_agent_user").textContent = row.dataset.agentName;
    byId("m_agent_ip").textContent = row.dataset.agentIp || "—";
    byId("m_agent_mac").textContent = row.dataset.agentMac || "—";
    byId("m_path").textContent = path;
    loadDetails({ client_id: row.dataset.agentId, file_path: path });
    modal.show();
  }

  modalElement.addEventListener("hidden.bs.modal", () => {
    detailRequest++;
    opener?.focus();
    if (refreshOnClose) {
      refreshOnClose = false;
      refreshReport();
    }
  });

  async function download(link) {
    const href = link.href;
    if (!href || downloads.get(link)?.has(href)) return;
    const active = downloads.get(link) || new Set();
    active.add(href);
    downloads.set(link, active);
    const status = byId(
      link.id === "fileSpecificPdfBtn"
        ? "filePdfError"
        : link.id === "agentPdfBtn"
          ? "agentPdfError"
          : "reportPdfError",
    );
    link.setAttribute("aria-busy", "true");
    message(status, "PDF hazırlanıyor…");
    try {
      const response = await fetch(href, { signal: AbortSignal.timeout(120000) });
      if (link.id === "fileSpecificPdfBtn" && [404, 409].includes(response.status)) {
        if (href !== link.href || !modalElement.classList.contains("show")) return;
        const focused = document.activeElement === link;
        link.hidden = true;
        refreshOnClose = true;
        status.replaceChildren();
        if (response.status === 409) {
          const query = new URL(href).searchParams;
          const params = { client_id: query.get("client_id"), file_path: query.get("file_path") };
          message(
            details,
            "Dosyanın bulguları değişti.",
            () => loadDetails(params),
            "Güncel bulguları getir",
          );
        } else {
          message(details, "Bu dosyada artık bulgu yok.");
        }
        if (focused) {
          details.tabIndex = -1;
          details.focus();
        }
        return;
      }
      if (!response.ok || !response.headers.get("Content-Type")?.startsWith("application/pdf")) {
        throw new Error("PDF hazırlanamadı.");
      }
      const blob = await response.blob();
      if (
        (await blob.slice(0, 5).text()) !== "%PDF-" ||
        !(await blob.slice(-1024).text()).trimEnd().endsWith("%%EOF")
      ) {
        throw new Error("PDF eksik veya geçersiz.");
      }
      const file = document.createElement("a");
      const disposition = response.headers.get("Content-Disposition") || "";
      file.download = disposition.match(/filename="([^"]+)"/)?.[1] || category + ".pdf";
      file.href = URL.createObjectURL(blob);
      file.click();
      setTimeout(() => URL.revokeObjectURL(file.href), 30000);
      if (href === link.href) status.replaceChildren();
    } catch {
      if (href === link.href) message(status, "PDF indirilemedi.", () => download(link));
    } finally {
      active.delete(href);
      if (!active.has(link.href)) link.removeAttribute("aria-busy");
    }
  }

  for (const link of document.querySelectorAll(
    ".dropdown-item, #agentPdfBtn, #fileSpecificPdfBtn",
  )) {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      download(link);
    });
  }
  const table = byId("agentTable");
  const refresh = byId("refreshReport");
  const syncError = byId("reportSyncError");
  let rows = table.tBodies[0].innerHTML;
  table.addEventListener("click", (event) => {
    const row = event.target.closest("tr.agent-row");
    if (row) loadFiles(row);
  });
  const search = byId("agentSearchInput");
  document.addEventListener("input", (event) => {
    if (event.target === search && table.querySelector(".agent-active[hidden]")) clearSelection();
  });
  let id = new URLSearchParams(window.location.search).get("id");
  if (id) {
    const row = byId("row-" + id);
    if (row?.matches("tr.agent-row")) loadFiles(row);
    else message(byId("emptyState"), "Cihaz bulunamadı.");
  }

  const chartElement = byId("violationChart");
  const labels = JSON.parse(byId("labels-data").textContent);
  let chart;
  let palette;

  function drawChart(theme) {
    palette = theme;
    const counts = JSON.parse(byId("counts-data").textContent);
    const total = counts.reduce((sum, value) => sum + value, 0);
    if (!total) {
      chart?.destroy();
      chart = null;
      message(chartElement, "Henüz bulgu kaydedilmedi.");
      return;
    }
    const options = {
      series: counts,
      labels,
      chart: {
        type: "donut",
        height: 260,
        fontFamily: getComputedStyle(document.body).fontFamily,
        foreColor: theme.muted,
        animations: { enabled: false },
      },
      colors: [theme.danger, theme.warning, theme.info, theme.success],
      stroke: { width: 4, colors: [theme.surface] },
      plotOptions: {
        pie: {
          donut: {
            size: "76%",
            labels: {
              show: true,
              value: { fontSize: "1.25rem", fontWeight: "600", color: theme.ink },
              total: {
                show: true,
                label,
                fontSize: "0.76rem",
                color: theme.muted,
                formatter: () => total,
              },
            },
          },
        },
      },
      dataLabels: { enabled: false },
      legend: {
        position: "bottom",
        fontSize: "13px",
        onItemClick: { toggleDataSeries: false },
        formatter: (name, options) => name + ": " + counts[options.seriesIndex] + " bulgu",
      },
      tooltip: {
        theme: theme.dark ? "dark" : "light",
        y: { formatter: (value) => value + " bulgu" },
      },
    };
    if (chart) chart.updateOptions(options, false, false);
    else {
      chartElement.replaceChildren();
      chart = new ApexCharts(chartElement, options);
      chart.render();
    }
  }

  function updateRows(body) {
    const selection = table.querySelector(".agent-active");
    const retryFiles = selection && list.querySelector('[role="alert"]');
    if (body.innerHTML === rows) {
      if (retryFiles) return loadFiles(selection, true);
      return;
    }
    const focused = document.activeElement.closest("tr.agent-row");
    rows = body.innerHTML;
    table.tBodies[0].replaceWith(body);
    search.dispatchEvent(new Event("input"));
    if (focused) byId(focused.id)?.querySelector("button").focus({ preventScroll: true });
    const current = selection ? byId(selection.id) : id && byId("row-" + id);
    if (current && !current.hidden) {
      const unchanged =
        selection &&
        Object.keys(current.dataset).every(
          (key) => current.dataset[key] === selection.dataset[key],
        );
      if (unchanged && !retryFiles) selectRow(current);
      else return loadFiles(current, Boolean(selection));
    } else if (selection || current) {
      clearSelection();
    }
  }

  async function refreshReport() {
    if (document.hidden || refresh.disabled || modalElement.classList.contains("show")) return;
    refresh.disabled = true;
    refresh.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(location.href, {
        cache: "no-store",
        signal: AbortSignal.timeout(20000),
      });
      if (!response.ok) throw new Error();
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const body = page.querySelector("#agentTable tbody");
      const metrics = page.querySelectorAll("strong.pm-metric");
      const counts = page.getElementById("counts-data")?.textContent;
      if (!body || metrics.length !== 2 || !counts) throw new Error();
      if (modalElement.classList.contains("show")) return;
      document.querySelectorAll("strong.pm-metric").forEach((metric, index) => {
        metric.textContent = metrics[index].textContent;
      });
      if (counts !== byId("counts-data").textContent) {
        byId("counts-data").textContent = counts;
        drawChart(palette);
      }
      await updateRows(body);
      syncError.replaceChildren();
    } catch {
      message(syncError, "Rapor güncellenemedi.", refreshReport);
    } finally {
      refresh.disabled = false;
      refresh.removeAttribute("aria-busy");
    }
  }

  watchPmysChartTheme(drawChart);
  refresh.addEventListener("click", refreshReport);
  document.addEventListener("visibilitychange", refreshReport);
  window.addEventListener("online", refreshReport);
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) refreshReport();
  });
  setInterval(refreshReport, 30000);
}

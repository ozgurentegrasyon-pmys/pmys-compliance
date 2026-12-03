async function readReportJson(url) {
    const response = await fetch(url);
    if (!response.ok) throw new Error("Rapor verisi alınamadı.");
    return response.json();
}

function showReportError(target, message) {
    const node = document.createElement("p");
    node.className = "alert alert-warning m-3";
    node.setAttribute("role", "alert");
    node.textContent = message;
    target.replaceChildren(node);
}

function reportText(value) {
    const span = document.createElement("span");
    span.textContent = value ?? "";
    return span.innerHTML;
}

function appendReportFile(list, file, displayType, moduleName, onOpen) {
    const row = document.createElement("div");
    row.className = "list-group-item file-item p-3 d-flex justify-content-between align-items-center bg-white shadow-sm mb-2";
    row.innerHTML = `
        <div class="text-truncate" style="max-width:80%">
            <div class="d-flex align-items-center mb-1">
                <svg aria-hidden="true" focusable="false" class="pm-icon text-danger me-2 fs-4"><use href="/ui/ikonlar.svg#file-text"></use></svg>
                <code class="text-dark fw-bold"></code>
            </div>
            <div class="ms-4">
                <span class="badge me-2"></span>
                <span class="badge bg-label-info me-2"></span>
                <small class="text-muted"><svg aria-hidden="true" focusable="false" class="pm-icon me-1"><use href="/ui/ikonlar.svg#calendar-days"></use></svg></small>
            </div>
        </div>
        <button type="button" class="pm-button btn btn-sm">Ayrıntılar</button>`;
    row.querySelector("code").textContent = file.file_path;
    const [count, type] = row.querySelectorAll(".badge");
    const isKvkk = moduleName === "kvkk";
    count.classList.add(isKvkk ? "bg-label-danger" : "bg-label-warning");
    count.textContent = file.v_count + " bulgu";
    type.textContent = displayType;
    row.querySelector("small").append(file.last_detected || "");
    const button = row.querySelector("button");
    button.classList.add(isKvkk ? "btn-primary" : "btn-warning");
    button.addEventListener("click", onOpen);
    list.append(row);
}

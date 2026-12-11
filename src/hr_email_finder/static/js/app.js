/* HR Email Finder frontend interactions */

function showToast(message) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = message;
  el.style.display = "block";
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => {
    el.style.display = "none";
  }, 2400);
}

async function copyText(text, event) {
  if (event) event.stopPropagation();
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    showToast(`Copied: ${text}`);
  } catch {
    showToast("Copy failed — clipboard unavailable");
  }
}

async function openContactDrawer(contactId) {
  const backdrop = document.getElementById("drawer-backdrop");
  const body = document.getElementById("drawer-content");
  if (!backdrop || !body) return;
  backdrop.classList.add("open");
  body.innerHTML = '<p class="muted">Loading contact evidence...</p>';
  try {
    const resp = await fetch(`/ui/contacts/${contactId}/drawer`);
    if (!resp.ok) throw new Error("Failed to load contact");
    body.innerHTML = await resp.text();
    if (window.lucide) window.lucide.createIcons();
  } catch (err) {
    body.innerHTML = `<div class="alert alert-warn">Unable to load details: ${err.message}</div>`;
  }
}

function closeContactDrawer(event) {
  if (event && event.target && event.target.id !== "drawer-backdrop") return;
  const backdrop = document.getElementById("drawer-backdrop");
  if (backdrop) backdrop.classList.remove("open");
}

async function saveDrawerOutreach(event, contactId) {
  event.preventDefault();
  const form = event.target;
  const payload = {
    outreach_status: form.outreach_status.value,
    follow_up_date: form.follow_up_date.value || null,
    notes: form.notes.value,
  };
  const resp = await fetch(`/api/contacts/${contactId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (resp.ok) {
    showToast("Saved outreach notes");
  } else {
    showToast("Failed to save notes");
  }
}

async function deleteHistoryItem(historyId) {
  const resp = await fetch(`/api/search/history/${historyId}`, { method: "DELETE" });
  if (resp.ok) {
    const row = document.getElementById(`history-row-${historyId}`);
    if (row) row.remove();
    showToast("Search history removed");
  }
}

/* Live SSE Search Controller on /find */
function setSearchMode(mode) {
  const modeInput = document.getElementById("search-mode-input");
  const personInput = document.getElementById("person-name-input");
  const personLabel = document.getElementById("person-name-label");
  const btnLabel = document.getElementById("search-btn-label");

  document.querySelectorAll(".mode-tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  });
  if (modeInput) modeInput.value = mode;
  if (personInput && personLabel && btnLabel) {
    if (mode === "person") {
      personInput.required = true;
      personLabel.textContent = "Recruiter / Person Name *";
      btnLabel.textContent = "Find Person Email";
    } else {
      personInput.required = false;
      personLabel.textContent = "Recruiter / Person (Optional)";
      btnLabel.textContent = "Discover Recruiters";
    }
  }
}

const STAGE_ORDER = [
  "company_id",
  "recruiter_discovery",
  "public_search",
  "email_extraction",
  "domain_validation",
  "ranking",
];

function resetStages() {
  STAGE_ORDER.forEach((key) => {
    const el = document.getElementById(`stage-${key}`);
    if (el) el.className = "stage-step";
  });
}

function markStageActive(stageKey, detail) {
  const idx = STAGE_ORDER.indexOf(stageKey);
  STAGE_ORDER.forEach((key, i) => {
    const el = document.getElementById(`stage-${key}`);
    if (!el) return;
    if (i < idx) el.className = "stage-step done";
    else if (i === idx) el.className = "stage-step active";
    else el.className = "stage-step";
  });
  const statusText = document.getElementById("progress-detail");
  if (statusText && detail) statusText.textContent = detail;
}

function markAllStagesDone() {
  STAGE_ORDER.forEach((key) => {
    const el = document.getElementById(`stage-${key}`);
    if (el) el.className = "stage-step done";
  });
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function statusBadgeHtml(status) {
  if (status === "Publicly Found") return '<span class="badge badge-public">Publicly Found</span>';
  if (status === "Pattern Inferred") return '<span class="badge badge-inferred">Pattern Inferred</span>';
  if (status === "Domain Valid") return '<span class="badge badge-valid">Domain Valid</span>';
  if (status === "Invalid") return '<span class="badge badge-invalid">Invalid</span>';
  return `<span class="badge badge-neutral">${escapeHtml(status)}</span>`;
}

function renderContactsTable(contacts) {
  const tbody = document.getElementById("results-tbody");
  const countEl = document.getElementById("results-count");
  if (!tbody) return;
  if (countEl) countEl.textContent = `${contacts.length} result(s)`;

  if (!contacts.length) {
    tbody.innerHTML =
      '<tr><td colspan="8" class="muted" style="text-align:center;padding:24px;">No matching public HR contacts or emails were found. Try supplying the company domain or checking provider status in Settings.</td></tr>';
    return;
  }

  tbody.innerHTML = contacts
    .map((c) => {
      const scoreClass = c.confidence_score >= 70 ? "high" : c.confidence_score >= 40 ? "mid" : "low";
      const src = c.sources && c.sources.length ? c.sources[0] : null;
      const emailHtml = c.email
        ? `<span class="mono">${escapeHtml(c.email)}</span>`
        : '<span class="muted small">Not discovered</span>';
      const profileBtn = c.profile_url
        ? `<a class="btn btn-sm" href="${escapeHtml(c.profile_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()" title="Open profile"><i data-lucide="user-round"></i></a>`
        : "";
      const sourceBtn = src
        ? `<a class="btn btn-sm" href="${escapeHtml(src.source_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()" title="Open source"><i data-lucide="external-link"></i></a>`
        : "";
      const copyBtn = c.email
        ? `<button type="button" class="btn btn-sm" onclick="copyText('${escapeHtml(c.email)}', event)" title="Copy email"><i data-lucide="copy"></i></button>`
        : "";

      return `
        <tr class="clickable" onclick="openContactDrawer(${c.id})">
          <td>
            <div style="font-weight:500;">${escapeHtml(c.name)}</div>
            ${c.location ? `<div class="small muted">${escapeHtml(c.location)}</div>` : ""}
          </td>
          <td>${escapeHtml(c.designation || "—")}</td>
          <td>${escapeHtml(c.company_name)}</td>
          <td>${emailHtml}</td>
          <td>
            <div class="confidence-wrap" title="${escapeHtml(c.confidence_reason)}">
              <div class="confidence-bar"><div class="confidence-fill ${scoreClass}" style="width:${c.confidence_score}%"></div></div>
              <span>${c.confidence_score}%</span>
            </div>
          </td>
          <td>${statusBadgeHtml(c.verification_status)}</td>
          <td class="small muted">${src ? escapeHtml(src.discovery_method) : "—"}</td>
          <td onclick="event.stopPropagation()">
            <div class="actions-row">
              ${copyBtn}
              ${sourceBtn}
              ${profileBtn}
              <button type="button" class="btn btn-sm" hx-post="/ui/contacts/${c.id}/toggle-save" hx-swap="outerHTML" title="Save contact">
                <i data-lucide="bookmark"></i>
              </button>
            </div>
          </td>
        </tr>`;
    })
    .join("");

  if (window.htmx) window.htmx.process(tbody);
  if (window.lucide) window.lucide.createIcons();
}

function startDiscoverySearch(event) {
  event.preventDefault();
  const form = event.target;
  const mode = form.mode.value;
  const companyName = form.company_name.value.trim();
  const personName = form.person_name.value.trim();
  if (!companyName) return;
  if (mode === "person" && !personName) {
    showToast("Please enter a recruiter or person name for Person search mode.");
    return;
  }

  const panel = document.getElementById("progress-panel");
  const warningsBox = document.getElementById("search-warnings");
  const btn = document.getElementById("search-submit-btn");

  if (panel) panel.style.display = "block";
  if (warningsBox) warningsBox.innerHTML = "";
  if (btn) btn.disabled = true;
  resetStages();

  const params = new URLSearchParams({
    mode,
    company_name: companyName,
    person_name: personName,
    company_domain: form.company_domain.value.trim(),
    location: form.location.value.trim() || "India",
    department: form.department.value.trim(),
  });

  if (window.__activeEventSource) {
    window.__activeEventSource.close();
  }

  const es = new EventSource(`/api/search/stream?${params.toString()}`);
  window.__activeEventSource = es;

  es.addEventListener("stage", (e) => {
    const data = JSON.parse(e.data);
    markStageActive(data.stage, data.detail || data.label);
  });

  es.addEventListener("complete", (e) => {
    es.close();
    markAllStagesDone();
    if (btn) btn.disabled = false;
    const result = JSON.parse(e.data);
    const statusText = document.getElementById("progress-detail");
    if (statusText) {
      statusText.textContent = `Completed for ${result.company.name}${result.company.domain ? ` (${result.company.domain})` : ""} — ${result.contacts.length} contact(s), ${result.cached_hits} cached / ${result.live_requests} live search request(s).`;
    }
    if (warningsBox && result.warnings && result.warnings.length) {
      warningsBox.innerHTML = result.warnings
        .map((w) => `<div class="alert alert-warn">${escapeHtml(w)}</div>`)
        .join("");
    }
    renderContactsTable(result.contacts || []);
  });

  es.addEventListener("error_event", (e) => {
    es.close();
    if (btn) btn.disabled = false;
    const data = JSON.parse(e.data);
    if (warningsBox) {
      warningsBox.innerHTML = `<div class="alert alert-warn">${escapeHtml(data.error || "Search failed")}</div>`;
    }
  });

  es.onerror = () => {
    es.close();
    if (btn) btn.disabled = false;
  };
}

document.addEventListener("DOMContentLoaded", () => {
  if (window.lucide) window.lucide.createIcons();
});

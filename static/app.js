// yt-insight 프론트엔드 (빌드 도구 없음)
"use strict";

const $ = (sel) => document.querySelector(sel);
const els = {
  form: $("#url-form"), input: $("#url-input"), fetchBtn: $("#fetch-btn"), autoPaste: $("#auto-paste"),
  status: $("#status"), result: $("#result"), empty: $("#empty"),
  thumb: $("#v-thumb"), thumbLink: $("#v-thumb-link"), title: $("#v-title"), sub: $("#v-sub"), cache: $("#v-cache"),
  refresh: $("#refresh-btn"), track: $("#track-select"), body: $("#body"),
  search: $("#search-input"), searchCount: $("#search-count"), copy: $("#copy-btn"),
  history: $("#history"), historyEmpty: $("#history-empty"), health: $("#health"), toast: $("#toast"),
};

const state = { transcript: null, tracks: [], view: "paragraphs", url: "", busy: false, matchIndex: -1 };

// ── 유틸 ────────────────────────────────────────────
const escapeHtml = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const escapeRegExp = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

function clock(sec) {
  const t = Math.floor(sec), h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function formatDate(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function toast(msg) {
  els.toast.textContent = msg;
  els.toast.classList.add("is-on");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => els.toast.classList.remove("is-on"), 1800);
}

const trackKey = (t) => `${t.language}|${t.is_generated ? 1 : 0}`;
const trackLabel = (t) => `${t.language_name || t.language} · ${t.is_generated ? "자동 생성" : "수동"}`;

// ── API ─────────────────────────────────────────────
async function api(path, options = {}) {
  let res;
  try {
    res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  } catch {
    throw { code: "network", message: "로컬 서버에 연결할 수 없습니다. start.sh가 실행 중인지 확인하세요.", detail: "" };
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw data.error || { code: "http_" + res.status, message: "요청에 실패했습니다.", detail: `HTTP ${res.status}` };
  return data;
}

// ── 상태 표시 ───────────────────────────────────────
function showLoading(text) {
  els.status.hidden = false;
  els.status.className = "status";
  els.status.innerHTML = `<div class="loading"><span class="spinner" aria-hidden="true"></span><span>${escapeHtml(text)}</span></div>`;
}

function showError(err) {
  els.status.hidden = false;
  els.status.className = "status is-error";
  const detailParts = [];
  if (err.code) detailParts.push(`코드: ${err.code}`);
  if (err.detail) detailParts.push(err.detail);
  const detail = detailParts.join("\n");
  els.status.innerHTML = `
    <p class="status-title">가져오지 못했습니다</p>
    <p class="status-msg">${escapeHtml(err.message || "알 수 없는 오류가 발생했습니다.")}</p>
    ${detail ? `<details><summary>자세히</summary><pre>${escapeHtml(detail)}</pre></details>` : ""}`;
}

function clearStatus() { els.status.hidden = true; els.status.innerHTML = ""; }

function setBusy(busy) {
  state.busy = busy;
  els.fetchBtn.disabled = busy;
  els.refresh.disabled = busy;
  els.track.disabled = busy;
}

// ── 가져오기 ────────────────────────────────────────
async function loadTranscript({ url, language = null, isGenerated = null, force = false }) {
  if (state.busy) return;
  setBusy(true);
  showLoading(force ? "YouTube에서 새로 가져오는 중…" : "자막을 가져오는 중…");
  try {
    const data = await api("/api/transcript", {
      method: "POST",
      body: JSON.stringify({ url, language, is_generated: isGenerated, force_refresh: force }),
    });
    state.url = url;
    state.transcript = data.transcript;
    state.tracks = data.tracks;
    clearStatus();
    render(data.cached);
    loadHistory();
  } catch (err) {
    showError(err);
  } finally {
    setBusy(false);
  }
}

// ── 렌더 ───────────────────────────────────────────
function render(cached) {
  const t = state.transcript;
  els.empty.hidden = true;
  els.result.hidden = false;
  els.thumb.src = `https://i.ytimg.com/vi/${t.video_id}/hqdefault.jpg`;
  els.thumbLink.href = t.url;
  els.title.textContent = t.title || t.video_id;
  els.sub.textContent = [t.channel, t.duration_sec ? clock(t.duration_sec) : null].filter(Boolean).join(" · ");
  els.cache.textContent = cached
    ? `캐시됨 · ${formatDate(t.fetched_at)}에 가져옴`
    : `방금 가져옴 · ${extractorName(t.extractor)}`;

  els.track.innerHTML = state.tracks
    .map((tr) => `<option value="${escapeHtml(trackKey(tr))}">${escapeHtml(trackLabel(tr))}</option>`)
    .join("");
  els.track.value = trackKey({ language: t.language, is_generated: t.is_generated });

  document.querySelectorAll("a[data-format]").forEach((a) => {
    const q = new URLSearchParams({ format: a.dataset.format, language: t.language, generated: String(t.is_generated) });
    a.href = `/api/export/${encodeURIComponent(t.video_id)}?${q}`;
  });
  renderBody();
}

function extractorName(name) {
  return { transcript_api: "youtube-transcript-api", ytdlp: "yt-dlp" }[name] || name;
}

function renderBody() {
  const t = state.transcript;
  if (!t) return;
  const items = state.view === "segments"
    ? t.segments.map((s) => ({ start: s.start, text: s.text }))
    : t.paragraphs.map((p) => ({ start: p.start, text: p.text }));
  const query = els.search.value.trim();
  const re = Boolean(query);
  let count = 0;

  const html = items.map(({ start, text }) => {
    const sec = Math.floor(start);
    let body = escapeHtml(text);
    if (re) {
      // 원문에서 먼저 나눈 뒤 조각별로 이스케이프 (엔티티 내부 매칭 방지)
      const parts = text.split(new RegExp(`(${escapeRegExp(query)})`, "gi"));
      body = parts.map((p, i) => {
        if (i % 2 === 0) return escapeHtml(p);
        count++;
        return `<mark>${escapeHtml(p)}</mark>`;
      }).join("");
    }
    return `<div class="row"><a class="ts" href="https://www.youtube.com/watch?v=${t.video_id}&t=${sec}s" target="_blank" rel="noopener" title="${clock(start)}부터 YouTube에서 보기">${clock(start)}</a><p class="text">${body}</p></div>`;
  }).join("");

  els.body.className = "body" + (state.view === "segments" ? " is-segments" : "");
  els.body.innerHTML = html || `<p class="muted">본문이 비어 있습니다.</p>`;
  els.searchCount.textContent = query ? (count ? `${count}개` : "없음") : "";
  state.matchIndex = -1;
}

function jumpToMatch(step) {
  const marks = els.body.querySelectorAll("mark");
  if (!marks.length) return;
  marks[state.matchIndex]?.classList.remove("is-current");
  state.matchIndex = (state.matchIndex + step + marks.length) % marks.length;
  const m = marks[state.matchIndex];
  m.classList.add("is-current");
  m.scrollIntoView({ block: "center" });
  els.searchCount.textContent = `${state.matchIndex + 1} / ${marks.length}`;
}

// ── 기록·상태 ───────────────────────────────────────
async function loadHistory() {
  try {
    const { items } = await api("/api/history");
    els.historyEmpty.hidden = items.length > 0;
    els.history.innerHTML = items.slice(0, 20).map((h) => `
      <li><button type="button" data-id="${escapeHtml(h.video_id)}" data-lang="${escapeHtml(h.language)}" data-gen="${h.is_generated ? 1 : 0}">
        <span class="h-title">${escapeHtml(h.title || h.video_id)}</span>
        <span class="h-sub">${escapeHtml(h.language)} · ${h.is_generated ? "자동" : "수동"} · ${escapeHtml(formatDate(h.fetched_at))}</span>
      </button></li>`).join("");
  } catch { /* 기록 실패는 조용히 무시 */ }
}

async function loadHealth() {
  try {
    const data = await api("/api/health");
    els.health.innerHTML = data.extractors.map((e) => `
      <li><span class="dot ${e.available ? "" : "is-off"}" aria-hidden="true"></span>
        <span>${escapeHtml(extractorName(e.name))}${e.note ? `<span class="note">${escapeHtml(e.note)}</span>` : ""}</span>
        <span class="ver">${e.version ? escapeHtml(e.version) : "사용 불가"}</span></li>`).join("");
  } catch (err) {
    els.health.innerHTML = `<li><span class="dot is-off"></span><span>${escapeHtml(err.message)}</span></li>`;
  }
}

// ── 이벤트 ─────────────────────────────────────────
els.form.addEventListener("submit", (e) => {
  e.preventDefault();
  const url = els.input.value.trim();
  if (!url || state.busy) return;
  // 새 영상을 요청하면 이전 결과를 숨긴다 (오류가 이전 영상의 것처럼 보이지 않도록)
  els.result.hidden = true;
  els.empty.hidden = true;
  loadTranscript({ url });
});

els.input.addEventListener("paste", () => {
  if (!els.autoPaste.checked) return;
  setTimeout(() => { if (els.input.value.trim()) els.form.requestSubmit(); }, 0);
});

els.autoPaste.checked = localStorage.getItem("yti.autoPaste") === "1";
els.autoPaste.addEventListener("change", () => localStorage.setItem("yti.autoPaste", els.autoPaste.checked ? "1" : "0"));

els.refresh.addEventListener("click", () => {
  const t = state.transcript;
  if (t) loadTranscript({ url: t.video_id, language: t.language, isGenerated: t.is_generated, force: true });
});

els.track.addEventListener("change", () => {
  const [language, gen] = els.track.value.split("|");
  loadTranscript({ url: state.transcript.video_id, language, isGenerated: gen === "1" });
});

document.querySelectorAll(".segmented button").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.view = btn.dataset.view;
    document.querySelectorAll(".segmented button").forEach((b) => b.setAttribute("aria-checked", String(b === btn)));
    renderBody();
  });
});

let searchTimer;
els.search.addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(renderBody, 120); });
els.search.addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); jumpToMatch(e.shiftKey ? -1 : 1); }
  if (e.key === "Escape") { els.search.value = ""; renderBody(); }
});

els.copy.addEventListener("click", async () => {
  const text = state.transcript?.full_text || "";
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = Object.assign(document.createElement("textarea"), { value: text });
    document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove();
  }
  toast(`복사했습니다 · ${text.length.toLocaleString("ko-KR")}자`);
});

els.history.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-id]");
  if (!btn) return;
  els.input.value = `https://www.youtube.com/watch?v=${btn.dataset.id}`;
  loadTranscript({ url: btn.dataset.id, language: btn.dataset.lang, isGenerated: btn.dataset.gen === "1" });
  window.scrollTo({ top: 0 });
});

loadHistory();
loadHealth();
els.input.focus();

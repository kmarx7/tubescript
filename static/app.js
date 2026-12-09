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
  searchGroup: $("#search-group"), transcriptActions: $("#transcript-actions"),
  playlist: $("#playlist"), back: $("#back-btn"), openList: $("#open-list-btn"),
  playlists: $("#playlists"), playlistsSection: $("#playlists-section"),
};

const state = {
  transcript: null, tracks: [], view: "paragraphs", url: "", busy: false, matchIndex: -1, asr: null,
  notes: null,              // /api/notes 응답 (현재 자막 기준)
  noteKind: localStorage.getItem("yti.noteKind") || "lecture",
  writer: localStorage.getItem("yti.writer") || "claude",
  writers: null,            // /api/writers 응답 (로그인 상태·사용량)
  chats: {},                // noteKey → { messages, pending: { question, partial, error } }
  chatDraft: {},            // noteKey → 쓰다 만 질문 (다시 그려도 지워지지 않게)
  noteJobs: {},             // "영상|언어|자동|종류|AI" → 진행 중 작업 스냅샷
};
state.playlist = null;      // /api/playlist 응답의 playlist
state.batchMax = 30;
state.picked = new Set();   // 가져오려고 고른 영상
state.batch = null;         // 진행 중인 재생목록 작업 { playlistId, job }
const ASR = "whisper";
const WRITER_NAMES = { claude: "Claude", chatgpt: "ChatGPT", gemini: "Gemini" };
const LANG_NAMES = { ko: "한국어", en: "영어", ja: "일본어", zh: "중국어" };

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
const isAsrTrack = (t) => (t.language_name || "").endsWith("(음성 인식)");
const trackLabel = (t) => isAsrTrack(t)
  ? `${LANG_NAMES[t.language] || t.language} · 음성 인식`
  : `${t.language_name || t.language} · ${t.is_generated ? "자동 생성" : "수동"}`;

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
    if (err.code === "no_transcript" && state.asr?.available) showNoCaptions(url);
    else showError(err);
  } finally {
    setBusy(false);
  }
}

// ── 음성 인식 (자막 없는 영상) ─────────────────────────
const ASR_LANGS = [["auto", "자동"], ["ko", "한국어"], ["en", "영어"]];

function showNoCaptions(url) {
  const lang = localStorage.getItem("yti.asrLang") || "auto";
  els.status.hidden = false;
  els.status.className = "status";
  els.status.innerHTML = `
    <p class="status-title">이 영상에는 자막이 없습니다</p>
    <p class="status-msg">음성을 내려받아 이 Mac에서 직접 받아 적을 수 있습니다.</p>
    <div class="asr-form">
      <div class="segmented" role="radiogroup" aria-label="말하는 언어">
        ${ASR_LANGS.map(([v, l]) => `<button type="button" role="radio" aria-checked="${v === lang}" data-asr-lang="${v}">${l}</button>`).join("")}
      </div>
      <button type="button" class="btn btn-primary" data-asr-start>음성 인식으로 받아 적기</button>
    </div>
    <p class="asr-hint muted small">한국어 설명과 영어 예문이 섞인 강의는 <b>한국어</b>를 고르세요.
      처음 한 번은 인식 모델(약 1.6GB)을 내려받습니다. ${state.asr.max_duration_min}분 이하 영상만 됩니다.</p>`;
  els.status.querySelectorAll("[data-asr-lang]").forEach((btn) => btn.addEventListener("click", () => {
    els.status.querySelectorAll("[data-asr-lang]").forEach((b) => b.setAttribute("aria-checked", String(b === btn)));
    localStorage.setItem("yti.asrLang", btn.dataset.asrLang);
  }));
  els.status.querySelector("[data-asr-start]").addEventListener("click", () => {
    const chosen = els.status.querySelector('[data-asr-lang][aria-checked="true"]')?.dataset.asrLang || "auto";
    startTranscribe(url, chosen === "auto" ? null : chosen);
  });
}

const ASR_STAGES = { queued: "순서를 기다리는 중", downloading: "음성 내려받는 중", transcribing: "받아 적는 중" };

function showJob(job) {
  const pct = Math.round((job.progress || 0) * 100);
  const step = job.status === "transcribing" ? 2 : 1;
  els.status.hidden = false;
  els.status.className = "status";
  els.status.innerHTML = `
    <div class="loading"><span class="spinner" aria-hidden="true"></span>
      <span>${ASR_STAGES[job.status] || "처리 중"} <span class="muted">· ${step}/2단계</span></span>
      <span class="asr-elapsed">${clock(job.elapsed_sec || 0)}</span></div>
    <div class="progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"
         aria-label="${ASR_STAGES[job.status] || "처리 중"}"><span style="width:${pct}%"></span></div>
    <p class="asr-hint muted small">받아 적는 동안 이 탭을 닫지 마세요. 영상 10분에 보통 1분 안팎 걸립니다.</p>`;
}

async function startTranscribe(url, language) {
  if (state.busy) return;
  setBusy(true);
  els.result.hidden = true;
  try {
    let { job } = await api("/api/transcribe", { method: "POST", body: JSON.stringify({ url, language }) });
    while (job.status !== "done" && job.status !== "error") {
      showJob(job);
      await new Promise((r) => setTimeout(r, 1000));
      ({ job } = await api(`/api/jobs/${job.id}`));
    }
    if (job.status === "error") throw job.error;
    state.url = url;
    state.transcript = job.result.transcript;
    state.tracks = job.result.tracks;
    clearStatus();
    render(false);
    loadHistory();
    toast(`받아 적었습니다 · ${clock(job.elapsed_sec)} 걸림`);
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
  els.playlist.hidden = true;
  els.result.hidden = false;
  const inList = state.playlist?.items.some((i) => i.video_id === t.video_id);
  els.back.hidden = !inList;
  if (inList) els.back.textContent = `← ${state.playlist.title}`;
  els.openList.hidden = inList || !listIdOf(state.url);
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
  loadNotes();
}

function extractorName(name) {
  return { transcript_api: "youtube-transcript-api", ytdlp: "yt-dlp", whisper: "음성 인식(Whisper)" }[name] || name;
}

function renderBody() {
  const t = state.transcript;
  if (!t) return;
  const notesView = state.view === "notes";
  els.searchGroup.hidden = notesView;
  els.transcriptActions.hidden = notesView;
  if (notesView) { renderNotes(); return; }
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

// ── 노트 (Claude · ChatGPT · Gemini) ───────────────────────────────────
const noteKey = (t, kind, writer) => `${t.video_id}|${t.language}|${t.is_generated ? 1 : 0}|${kind}|${writer}`;
/** 구독 사용량. Claude는 노트를 한 번 만든 뒤에, Gemini는 바로 알 수 있고 ChatGPT는 알려 주지 않는다. */
function limitsText(limits) {
  const pct = (w) => `${Math.round(w.used * 100)}%`;
  return [limits?.five_hour && `5시간 한도 ${pct(limits.five_hour)}`, limits?.seven_day && `주간 한도 ${pct(limits.seven_day)}`].filter(Boolean).join(", ");
}

async function loadNotes() {
  const t = state.transcript;
  if (!t) return;
  const q = new URLSearchParams({ language: t.language, generated: String(t.is_generated) });
  try {
    const data = await api(`/api/notes/${encodeURIComponent(t.video_id)}?${q}`);
    if (state.transcript !== t) return;  // 그 사이 다른 영상으로 바뀜
    state.notes = data;
  } catch { state.notes = null; }
  if (state.view === "notes") renderNotes();
}

function currentNote() {
  return state.notes?.notes.find((n) => n.kind === state.noteKind && n.writer === state.writer) || null;
}

function renderNotes() {
  const t = state.transcript, info = state.notes;
  els.body.className = "body is-notes";
  if (!info) { els.body.innerHTML = `<p class="muted">노트 정보를 불러오는 중…</p>`; return; }
  const kinds = info.kinds.map((k) =>
    `<button type="button" role="radio" aria-checked="${k.kind === state.noteKind}" data-note-kind="${k.kind}">${escapeHtml(k.label)}</button>`).join("");
  const label = info.kinds.find((k) => k.kind === state.noteKind)?.label || "";
  const writer = state.writers?.find((w) => w.key === state.writer);
  const ai = WRITER_NAMES[state.writer];
  const writerTabs = Object.entries(WRITER_NAMES).map(([key, name]) => {
    const made = info.notes.some((n) => n.kind === state.noteKind && n.writer === key);
    return `<button type="button" role="radio" aria-checked="${key === state.writer}" data-writer="${key}">${name}${made ? `<span class="made" title="만든 노트 있음"><span class="sr-only"> (만든 노트 있음)</span></span>` : ""}</button>`;
  }).join("");
  const job = state.noteJobs[noteKey(t, state.noteKind, state.writer)];
  const note = currentNote();
  let main;
  if (job) {
    main = `
      <div class="note-status loading"><span class="spinner" aria-hidden="true"></span>
        <span>${job.status === "queued" ? "앞선 노트가 끝나기를 기다리는 중" : `${ai} · ${escapeHtml(label)} 노트를 쓰는 중`}</span><span class="asr-elapsed">${clock(job.elapsed_sec || 0)}</span></div>
      ${job.partial ? `<div class="note-doc">${markdownToHtml(job.partial, t.video_id)}</div>` : `<p class="muted small">스크립트 전체를 읽고 있습니다. 보통 1~3분 걸립니다.${state.writer === "chatgpt" ? " ChatGPT는 다 쓴 뒤 한 번에 보여 줍니다." : ""}</p>`}`;
  } else if (note) {
    main = `
      <div class="note-meta">
        <span>${escapeHtml(formatDate(note.created_at))} · ${escapeHtml(modelName(note.model))}</span>
        <span class="note-actions">
          <button type="button" class="btn" data-note-copy><svg class="icon"><use href="#i-copy"/></svg><span>노트 복사</span></button>
          <a class="btn btn-quiet" download href="/api/notes/${encodeURIComponent(t.video_id)}/export?${new URLSearchParams({ language: t.language, generated: String(t.is_generated), kind: note.kind, writer: note.writer })}"><svg class="icon"><use href="#i-download"/></svg>Markdown</a>
          <button type="button" class="btn-link" data-note-make="force"><svg class="icon"><use href="#i-refresh"/></svg>다시 만들기</button>
        </span>
      </div>
      <div class="note-doc">${markdownToHtml(note.markdown, t.video_id)}</div>
      ${chatShell(note)}`;
  } else if (!state.writers) {
    main = `<p class="note-status muted">${ai} 연결을 확인하는 중…</p>`;
  } else if (writer?.available) {
    const used = limitsText(writer.limits);
    main = `
      <div class="note-empty">
        <p>${ai}가 스크립트 전체를 읽고 <b>${escapeHtml(label)}</b> 노트를 만듭니다.</p>
        <p class="muted small">${state.noteKind === "english"
          ? "핵심 표현마다 뜻·쓰임·예문을 정리하고, 따라 말하기 문장과 복습 퀴즈를 붙입니다."
          : "강의 흐름대로 요점을 정리하고, 핵심 개념과 복습 질문을 붙입니다."}
          ${ai} 구독 사용량을 쓰며, 만든 노트는 저장됩니다.${used ? ` 지금까지 쓴 양: ${used}.` : ""}</p>
        <button type="button" class="btn btn-primary" data-note-make>${ai}로 노트 만들기</button>
      </div>`;
  } else {
    main = `
      <div class="note-empty">
        <p>${ai} 구독 계정 연결이 필요합니다.</p>
        <p class="muted small">${escapeHtml(writer?.info || "")} 터미널에서 <code>${escapeHtml(writer?.login_command || "")}</code>를 실행해 로그인한 뒤 다시 확인하세요. API 키는 필요 없습니다.</p>
        <button type="button" class="btn" data-writers-check>다시 확인</button>
      </div>`;
  }
  els.body.innerHTML = `
    <div class="note-head">
      <div class="segmented" role="radiogroup" aria-label="노트 종류">${kinds}</div>
      <div class="segmented" role="radiogroup" aria-label="노트를 쓸 AI">${writerTabs}</div>
    </div>
    ${main}`;
  if (note && !job) renderChat();
}

function modelName(id) {
  return { "claude-opus-5-5": "Claude Opus 5.5", "claude-sonnet-5-5": "Claude Sonnet 5.5", "gpt-6.1-sol": "GPT-6.1 Sol", "gemini-4-neon-medium": "Gemini 4 Neon" }[id] || id;
}

async function makeNote(force) {
  const t = state.transcript, kind = state.noteKind, writer = state.writer, key = noteKey(t, kind, writer);
  if (state.noteJobs[key]) return;
  try {
    const data = await api("/api/notes", {
      method: "POST",
      body: JSON.stringify({ video_id: t.video_id, language: t.language, is_generated: t.is_generated, kind, writer, force_refresh: force }),
    });
    if (data.note) { await loadNotes(); return; }
    let job = data.job;
    state.noteJobs[key] = job;
    while (job.status !== "done" && job.status !== "error") {
      state.noteJobs[key] = job;
      if (state.view === "notes" && state.transcript === t && state.noteKind === kind && state.writer === writer) renderNotes();
      await new Promise((r) => setTimeout(r, 1000));
      ({ job } = await api(`/api/jobs/${job.id}`));
    }
    delete state.noteJobs[key];
    if (job.status === "error") throw job.error;
    toast(`${WRITER_NAMES[writer]} 노트를 만들었습니다 · ${clock(job.elapsed_sec)} 걸림`);
  } catch (err) {
    delete state.noteJobs[key];
    if (state.transcript === t && state.view === "notes") {
      showError(err);
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }
  loadWriters();
  if (state.transcript === t) await loadNotes();
}

async function loadWriters() {
  try { state.writers = (await api("/api/writers")).writers; } catch { state.writers = state.writers || []; }
  if (state.view === "notes" && state.transcript) renderNotes();
  renderHealth();
}

// ── 노트에 질문하기 ─────────────────────────────────
const currentKey = () => noteKey(state.transcript, state.noteKind, state.writer);
const chatQuery = (t, kind, writer) => new URLSearchParams({ language: t.language, generated: String(t.is_generated), kind, writer });
const CHAT_SUGGESTIONS = {
  english: ["이 표현들로 상황별 짧은 대화문을 만들어 줘", "헷갈리기 쉬운 표현끼리 차이를 비교해 줘", "핵심 표현으로 퀴즈 10개 내 줘"],
  lecture: ["가장 어려운 개념을 쉬운 예로 다시 설명해 줘", "강의 내용을 바탕으로 시험 문제 5개 내 줘", "노트에서 빠진 중요한 내용이 있어?"],
};

/** 대화창 틀. 대화 내용(#chat-log)은 renderChat이 따로 채운다 (입력 중인 글이 지워지지 않게). */
function chatShell(note) {
  const ai = WRITER_NAMES[note.writer];
  return `
    <section class="chat" aria-labelledby="chat-title">
      <div class="chat-head">
        <h3 id="chat-title" class="chat-title">이 노트에 질문하기</h3>
        <button type="button" class="btn-link" data-chat-clear hidden>대화 지우기</button>
      </div>
      <p class="muted small chat-intro">${ai}가 영상 스크립트 전체와 노트를 보고 답합니다. 질문할 때마다 ${ai} 구독 사용량을 씁니다.</p>
      <div id="chat-log" class="chat-log" aria-live="polite"></div>
      <form id="chat-form" class="chat-form">
        <label for="chat-input" class="sr-only">질문</label>
        <textarea id="chat-input" rows="2" maxlength="2000" placeholder="노트나 강의 내용에 대해 물어보세요 (Enter 보내기, Shift+Enter 줄바꿈)"></textarea>
        <button type="submit" class="btn btn-primary chat-send">보내기</button>
      </form>
    </section>`;
}

async function renderChat() {
  const t = state.transcript, key = currentKey(), log = $("#chat-log");
  if (!log) return;
  const input = $("#chat-input");
  if (input && input.dataset.key !== key) { input.value = state.chatDraft[key] || ""; input.dataset.key = key; }
  let chat = state.chats[key];
  if (!chat) {
    log.innerHTML = `<p class="muted small">대화를 불러오는 중…</p>`;
    const kind = state.noteKind, writer = state.writer;
    try {
      const data = await api(`/api/chats/${encodeURIComponent(t.video_id)}?${chatQuery(t, kind, writer)}`);
      chat = state.chats[key] = state.chats[key] || { messages: data.messages, pending: null };
      if (data.job && !chat.pending) {  // 새로 고치기 전에 보낸 질문의 답을 이어서 기다린다
        watchChat(key, "앞서 보낸 질문", data.job).catch((err) => {
          chat.pending = { question: "앞서 보낸 질문", error: err };
          if (currentKey() === key) renderChat();
        });
      }
    } catch (err) { log.innerHTML = `<p class="muted small">${escapeHtml(err.message)}</p>`; return; }
    if (currentKey() !== key) return;
  }
  const videoId = t.video_id;
  const items = chat.messages.map((m, i) => m.role === "user"
    ? `<div class="chat-q"><p>${escapeHtml(m.text)}</p></div>`
    : `<div class="chat-a"><div class="note-doc">${markdownToHtml(m.text, videoId)}</div>
        <div class="chat-a-actions">
          <button type="button" class="btn-link" data-chat-copy="${i}"><svg class="icon"><use href="#i-copy"/></svg>복사</button>
          ${m.appended ? `<span class="muted small">노트에 덧붙임</span>` : `<button type="button" class="btn-link" data-chat-append="${i}">노트에 덧붙이기</button>`}
        </div></div>`);
  const p = chat.pending;
  if (p) {
    items.push(`<div class="chat-q"><p>${escapeHtml(p.question)}</p></div>`);
    items.push(p.error
      ? `<div class="chat-a chat-error"><p>${escapeHtml(p.error.message || "답을 받지 못했습니다.")}</p></div>`
      : `<div class="chat-a">${p.partial ? `<div class="note-doc">${markdownToHtml(p.partial, videoId)}</div>` : `<div class="loading"><span class="spinner" aria-hidden="true"></span><span>${WRITER_NAMES[state.writer]}가 답을 쓰는 중</span></div>`}</div>`);
  }
  if (!items.length) {
    items.push(`<div class="chat-suggest">${CHAT_SUGGESTIONS[state.noteKind].map((q) => `<button type="button" class="chip" data-chat-suggest>${escapeHtml(q)}</button>`).join("")}</div>`);
  }
  log.innerHTML = items.join("");
  const busy = Boolean(p && !p.error);
  $(".chat-send").disabled = busy;
  $("[data-chat-clear]").hidden = busy || !chat.messages.length;
}

async function sendQuestion(question) {
  const t = state.transcript, kind = state.noteKind, writer = state.writer, key = currentKey();
  const chat = state.chats[key];
  question = question.trim();
  if (!question || !chat || (chat.pending && !chat.pending.error)) return;
  chat.pending = { question, partial: "" };
  state.chatDraft[key] = "";
  const input = $("#chat-input");
  if (input) input.value = "";
  renderChat();
  $("#chat-log")?.lastElementChild?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  try {
    const { job } = await api("/api/chats", {
      method: "POST",
      body: JSON.stringify({ video_id: t.video_id, language: t.language, is_generated: t.is_generated, kind, writer, question }),
    });
    await watchChat(key, question, job);
  } catch (err) {
    chat.pending = { question, error: err };
    state.chatDraft[key] = question;  // 실패하면 질문을 되돌려 다시 보낼 수 있게
    if (currentKey() === key) { renderChat(); const box = $("#chat-input"); if (box && !box.value) box.value = question; }
  }
}

async function watchChat(key, question, job) {
  const chat = state.chats[key];
  chat.pending = chat.pending || { question, partial: "" };
  while (job.status !== "done" && job.status !== "error") {
    chat.pending.partial = job.partial || "";
    if (currentKey() === key && state.view === "notes") renderChat();
    await new Promise((r) => setTimeout(r, 1000));
    ({ job } = await api(`/api/jobs/${job.id}`));
  }
  if (job.status === "error") throw job.error;
  chat.messages = job.result.messages;
  chat.pending = null;
  if (currentKey() === key && state.view === "notes") renderChat();
  loadWriters();
}

async function chatAction(path, body, method = "POST") {
  try { return await api(path, { method, body: body && JSON.stringify(body) }); } catch (err) { toast(err.message); return null; }
}

/** 노트용 작은 Markdown 렌더러: 제목, 목록, 인용, 굵게, 인라인 코드, [mm:ss] 링크만. */
function markdownToHtml(md, videoId) {
  const inline = (raw) => escapeHtml(raw)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\[((?:\d+:)?\d{1,2}:\d{2})\]/g, (m, ts) => {
      const sec = ts.split(":").reduce((acc, n) => acc * 60 + Number(n), 0);
      return `<a class="note-ts" href="https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}&t=${sec}s" target="_blank" rel="noopener">${ts}</a>`;
    });
  const out = [];
  let list = null;  // "ul" | "ol"
  const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const line of md.split("\n")) {
    const trimmed = line.trim();
    let m;
    if (!trimmed) { closeList(); continue; }
    if ((m = trimmed.match(/^(#{1,4})\s+(.*)$/))) {
      closeList();
      const level = Math.min(m[1].length + 1, 5);  // # → h2 (페이지 h1과 겹치지 않게)
      out.push(`<h${level}>${inline(m[2])}</h${level}>`);
    } else if ((m = trimmed.match(/^>\s?(.*)$/))) {
      closeList(); out.push(`<blockquote>${inline(m[1])}</blockquote>`);
    } else if ((m = line.match(/^(\s*)[-*]\s+(.*)$/))) {
      if (list !== "ul") { closeList(); out.push("<ul>"); list = "ul"; }
      out.push(`<li${m[1].length >= 2 ? ' class="sub"' : ""}>${inline(m[2])}</li>`);
    } else if ((m = line.match(/^(\s*)\d+[.)]\s+(.*)$/))) {
      if (list !== "ol") { closeList(); out.push("<ol>"); list = "ol"; }
      out.push(`<li>${inline(m[2])}</li>`);
    } else if (/^-{3,}$/.test(trimmed)) {
      closeList(); out.push("<hr>");
    } else {
      closeList(); out.push(`<p>${inline(trimmed)}</p>`);
    }
  }
  closeList();
  return out.join("");
}

els.body.addEventListener("click", async (e) => {
  const kindBtn = e.target.closest("[data-note-kind]");
  if (kindBtn) {
    state.noteKind = kindBtn.dataset.noteKind;
    localStorage.setItem("yti.noteKind", state.noteKind);
    renderNotes();
    return;
  }
  const writerBtn = e.target.closest("[data-writer]");
  if (writerBtn) {
    state.writer = writerBtn.dataset.writer;
    localStorage.setItem("yti.writer", state.writer);
    renderNotes();
    return;
  }
  const suggest = e.target.closest("[data-chat-suggest]");
  if (suggest) { sendQuestion(suggest.textContent); return; }
  const copyBtn = e.target.closest("[data-chat-copy]");
  if (copyBtn) {
    const text = state.chats[currentKey()]?.messages[Number(copyBtn.dataset.chatCopy)]?.text || "";
    try { await navigator.clipboard.writeText(text); toast("답을 복사했습니다"); } catch { toast("복사하지 못했습니다"); }
    return;
  }
  const appendBtn = e.target.closest("[data-chat-append]");
  if (appendBtn) {
    const t = state.transcript, key = currentKey();
    appendBtn.disabled = true;
    const data = await chatAction("/api/chats/append", { video_id: t.video_id, language: t.language, is_generated: t.is_generated, kind: state.noteKind, writer: state.writer, index: Number(appendBtn.dataset.chatAppend) });
    if (data) {
      state.chats[key].messages = data.messages;
      await loadNotes();
      toast("노트 끝에 덧붙였습니다");
    } else appendBtn.disabled = false;
    return;
  }
  if (e.target.closest("[data-chat-clear]")) {
    const t = state.transcript, key = currentKey();
    const data = await chatAction(`/api/chats/${encodeURIComponent(t.video_id)}?${chatQuery(t, state.noteKind, state.writer)}`, null, "DELETE");
    if (data) { state.chats[key] = { messages: [], pending: null }; renderChat(); toast("대화를 지웠습니다"); }
    return;
  }
  const check = e.target.closest("[data-writers-check]");
  if (check) { check.disabled = true; check.textContent = "확인하는 중…"; loadWriters(); return; }
  const make = e.target.closest("[data-note-make]");
  if (make) { clearStatus(); makeNote(make.dataset.noteMake === "force"); return; }
  if (e.target.closest("[data-note-copy]")) {
    const text = currentNote()?.markdown || "";
    try { await navigator.clipboard.writeText(text); } catch {
      const ta = Object.assign(document.createElement("textarea"), { value: text });
      document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove();
    }
    toast(`노트를 복사했습니다 · ${text.length.toLocaleString("ko-KR")}자`);
  }
});

// ── 재생목록 ────────────────────────────────────────
const SEC_PER_VIDEO = 13;  // 간격(5~8초)과 요청 시간(약 6초)을 더한 실측 어림값
const isPlaylistUrl = (url) => /youtube\.com\/playlist\b/i.test(url);
/** 영상 주소에 붙은 재생목록 ID. 믹스(RD)와 개인 목록(WL, LL)은 열 수 없으므로 뺀다. */
function listIdOf(url) {
  const id = url.match(/[?&]list=([\w-]+)/)?.[1];
  return id && !/^(RD|WL$|LL$)/.test(id) ? id : null;
}
const playlistUrl = (id) => `https://www.youtube.com/playlist?list=${id}`;
const runningHere = () => Boolean(state.batch && state.batch.playlistId === state.playlist?.playlist_id);

async function openPlaylist(url, force = false) {
  if (state.busy) return;
  setBusy(true);
  els.result.hidden = true;
  els.empty.hidden = true;
  els.playlist.hidden = true;
  showLoading("재생목록을 읽는 중…");
  try {
    const data = await api("/api/playlist", { method: "POST", body: JSON.stringify({ url, force_refresh: force }) });
    state.playlist = data.playlist;
    state.batchMax = data.batch_max;
    pickNext();
    clearStatus();
    renderPlaylist();
    loadPlaylists();
    if (data.job && !state.batch) watchBatch(data.playlist.playlist_id, data.job);
  } catch (err) {
    showError(err);
  } finally {
    setBusy(false);
  }
}

/** 아직 안 가져온 영상을 앞에서부터 한도만큼 고른다. */
function pickNext() {
  state.picked = new Set(state.playlist.items.filter((i) => i.status === "none").slice(0, state.batchMax).map((i) => i.video_id));
}

const ITEM_STATUS = { done: "가져옴", queued: "대기 중", fetching: "가져오는 중", none: "" };
const ITEM_ERRORS = { no_transcript: "자막 없음", video_unavailable: "볼 수 없는 영상", restricted_video: "로그인 필요" };
const itemStatus = (i) => (i.status === "failed" ? ITEM_ERRORS[i.error?.code] || "실패" : ITEM_STATUS[i.status] || "");

function renderPlaylist() {
  const p = state.playlist;
  els.playlist.hidden = false;
  els.playlist.innerHTML = `
    <h2 id="pl-title" class="video-title">${escapeHtml(p.title)}</h2>
    <p class="video-sub"><span id="pl-count"></span></p>
    <p class="video-cache">
      <a href="${escapeHtml(p.url)}" target="_blank" rel="noopener">YouTube에서 보기</a>
      <button type="button" class="btn-link" data-pl="refresh"><svg class="icon"><use href="#i-refresh"/></svg>목록 새로 읽기</button>
    </p>
    ${p.total > p.items.length ? `<p class="muted small">전체 ${p.total}편 중 볼 수 있는 ${p.items.length}편을 보여 줍니다.</p>` : ""}
    <div id="pl-panel" class="pl-panel" aria-live="polite"></div>
    <ol class="pl-items">${p.items.map((i, n) => `
      <li data-vid="${escapeHtml(i.video_id)}">
        <input type="checkbox" aria-label="${escapeHtml(i.title)} 고르기">
        <span class="pl-num">${n + 1}</span>
        <button type="button" class="pl-open">${escapeHtml(i.title || i.video_id)}</button>
        <span class="pl-status"></span>
        <span class="pl-dur">${i.duration_sec ? clock(i.duration_sec) : ""}</span>
      </li>`).join("")}</ol>`;
  updatePlaylist();
}

/** 줄을 다시 만들지 않고 상태만 고친다 (스크롤과 포커스 유지). */
function updatePlaylist() {
  const p = state.playlist;
  if (!p || els.playlist.hidden) return;
  const running = runningHere();
  const byId = new Map(p.items.map((i) => [i.video_id, i]));
  els.playlist.querySelectorAll(".pl-items li").forEach((li) => {
    const item = byId.get(li.dataset.vid), box = li.querySelector("input"), status = li.querySelector(".pl-status");
    li.dataset.status = item.status;
    box.checked = state.picked.has(item.video_id);
    box.disabled = running || item.status === "done";
    status.textContent = itemStatus(item);
    status.title = item.error?.message || "";
  });
  const done = p.items.filter((i) => i.status === "done").length;
  $("#pl-count").textContent = [p.channel, `${p.items.length}편 중 ${done}편 가져옴`].filter(Boolean).join(" · ");
  renderPanel(done);
}

function renderPanel(done) {
  const p = state.playlist, n = state.picked.size, panel = $("#pl-panel");
  const downloads = done ? `
    <div class="pl-downloads"><span class="actions-label"><svg class="icon"><use href="#i-download"/></svg>가져온 ${done}편을 파일 하나로</span>
      <a class="btn btn-quiet" download href="/api/playlists/${encodeURIComponent(p.playlist_id)}/export?format=md">Markdown</a>
      <a class="btn btn-quiet" download href="/api/playlists/${encodeURIComponent(p.playlist_id)}/export?format=txt">TXT</a></div>` : "";
  let html;
  if (runningHere()) {
    const job = state.batch.job, all = Object.values(job.items || {});
    const finished = all.filter((i) => i.status === "done" || i.status === "failed").length;
    const pct = all.length ? Math.round((finished / all.length) * 100) : 0;
    const label = job.cancelling ? "하던 영상까지만 마치고 멈춥니다" : job.status === "queued" ? "다른 재생목록이 끝나기를 기다리는 중" : `가져오는 중 · ${finished}/${all.length}편`;
    html = `
      <div class="loading"><span class="spinner" aria-hidden="true"></span><span>${label}</span>
        <button type="button" class="btn pl-stop" data-pl="stop" ${job.cancelling ? "disabled" : ""}>멈추기</button></div>
      <div class="progress" role="progressbar" aria-label="재생목록 가져오기" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><span style="width:${pct}%"></span></div>
      <p class="asr-hint muted small">YouTube가 막지 않도록 영상마다 5~8초씩 쉽니다. 이 탭을 닫아도 서버가 켜져 있으면 계속합니다.</p>`;
  } else {
    const left = p.items.some((i) => i.status === "none");
    const stop = p.stopNote ? `<p class="pl-note">${escapeHtml(p.stopNote)}</p>` : "";
    const start = n || left ? `
      <div class="pl-start">
        <button type="button" class="btn btn-primary" data-pl="start" ${n ? "" : "disabled"}>${n ? `${n}편 가져오기` : "영상을 고르세요"}</button>
        ${n ? `<span class="muted small">약 ${Math.max(1, Math.round((n * SEC_PER_VIDEO) / 60))}분</span>` : ""}
        <button type="button" class="btn-link" data-pl="${n ? "none" : "next"}">${n ? "모두 해제" : `안 가져온 영상 고르기`}</button>
      </div>
      <p class="asr-hint muted small">한 번에 ${state.batchMax}편까지 가져옵니다. 나머지는 끝난 뒤 이어서 가져오세요.</p>` : `<p class="pl-note">가져올 수 있는 영상을 모두 가져왔습니다.</p>`;
    html = stop + start;
  }
  html += downloads;
  if (panel._html !== html) {  // 바뀔 때만 다시 그린다 (누르려던 버튼이 사라지지 않게)
    const focused = panel.contains(document.activeElement) ? document.activeElement.dataset.pl : null;
    panel.innerHTML = panel._html = html;
    if (focused) panel.querySelector("[data-pl]")?.focus();
  }
}

function applyBatch(playlistId, job) {
  if (state.playlist?.playlist_id !== playlistId) return;
  for (const item of state.playlist.items) {
    const now = job.items?.[item.video_id];
    if (now) { item.status = now.status; item.error = now.error; }
  }
}

function stopNote(r) {
  if (r.stopped === "blocked") return `YouTube가 요청을 잠시 막아서 멈췄습니다. 30분쯤 뒤에 남은 ${r.remaining}편을 이어서 가져오세요.`;
  if (r.stopped === "errors") return `연달아 실패해서 멈췄습니다. 인터넷 연결을 확인하고 다시 시도하세요. (${r.error?.message || "알 수 없는 오류"})`;
  if (r.stopped === "cancelled") return `멈췄습니다. 남은 ${r.remaining}편은 언제든 이어서 가져올 수 있습니다.`;
  return r.failed ? `${r.fetched}편을 가져왔고 ${r.failed}편은 가져오지 못했습니다. 자막 없는 영상은 제목을 눌러 음성 인식으로 받아 적을 수 있습니다.` : "";
}

async function startBatch() {
  const p = state.playlist, ids = [...state.picked];
  if (!ids.length || state.batch) { if (state.batch) toast("다른 재생목록을 가져오는 중입니다"); return; }
  p.stopNote = "";
  try {
    const { job } = await api(`/api/playlists/${encodeURIComponent(p.playlist_id)}/fetch`, { method: "POST", body: JSON.stringify({ video_ids: ids }) });
    watchBatch(p.playlist_id, job);
  } catch (err) { showError(err); }
}

async function watchBatch(playlistId, job) {
  state.batch = { playlistId, job };
  let error = null;
  try {
    while (job.status !== "done" && job.status !== "error") {
      state.batch.job = job;
      applyBatch(playlistId, job);
      if (runningHere() && Object.keys(job.items || {}).length) {  // 새로 고친 뒤에도 이번에 가져오는 영상만 체크
        state.picked = new Set(Object.keys(job.items).filter((id) => job.items[id].status !== "done"));
      }
      updatePlaylist();
      await new Promise((r) => setTimeout(r, 1000));
      ({ job } = await api(`/api/jobs/${job.id}`));
    }
    if (job.status === "error") error = job.error;
  } catch (err) { error = err; }
  state.batch = null;
  applyBatch(playlistId, job);
  if (state.playlist?.playlist_id === playlistId) {
    for (const i of state.playlist.items) if (i.status === "queued" || i.status === "fetching") i.status = "none";
    state.playlist.stopNote = error ? error.message : stopNote(job.result);
    const left = state.playlist.items.filter((i) => i.status === "none" && job.items?.[i.video_id]);
    if (left.length) state.picked = new Set(left.map((i) => i.video_id));  // 멈췄으면 고른 것 중 남은 영상만
    else pickNext();
    updatePlaylist();
  }
  if (!error) toast(`재생목록에서 ${job.result.fetched}편을 가져왔습니다`);
  loadHistory();
  loadPlaylists();
}

els.playlist.addEventListener("click", async (e) => {
  const open = e.target.closest(".pl-open");
  if (open) {
    const id = open.closest("li").dataset.vid;
    els.playlist.hidden = true;
    window.scrollTo({ top: 0 });
    await loadTranscript({ url: id });
    if (!els.status.hidden) showBackInStatus();  // 자막 없음·오류여도 목록으로 돌아갈 수 있게
    return;
  }
  const action = e.target.closest("[data-pl]")?.dataset.pl;
  if (action === "start") startBatch();
  if (action === "refresh") openPlaylist(state.playlist.url, true);
  if (action === "none") { state.picked.clear(); updatePlaylist(); }
  if (action === "next") { pickNext(); updatePlaylist(); }
  if (action === "stop" && state.batch) {
    try {
      const { job } = await api(`/api/jobs/${state.batch.job.id}/cancel`, { method: "POST" });
      if (state.batch) { state.batch.job = job; updatePlaylist(); }
    } catch (err) { toast(err.message); }
  }
});

els.playlist.addEventListener("change", (e) => {
  const li = e.target.closest(".pl-items li");
  if (!li) return;
  if (!e.target.checked) state.picked.delete(li.dataset.vid);
  else if (state.picked.size >= state.batchMax) toast(`한 번에 ${state.batchMax}편까지 고를 수 있습니다`);
  else state.picked.add(li.dataset.vid);
  updatePlaylist();
});

function showBackInStatus() {
  const btn = Object.assign(document.createElement("button"), { type: "button", className: "btn-link back", textContent: `← ${state.playlist.title}` });
  btn.addEventListener("click", backToPlaylist);
  els.status.prepend(btn);
}

/** 목록으로 돌아간다. 그 사이 한 편을 새로 가져왔을 수 있어 저장된 목록을 다시 읽는다 (YouTube 요청 없음). */
function backToPlaylist() { openPlaylist(state.playlist.url); window.scrollTo({ top: 0 }); }

els.back.addEventListener("click", backToPlaylist);
els.openList.addEventListener("click", () => openPlaylist(playlistUrl(listIdOf(state.url))));

async function loadPlaylists() {
  try {
    const { items } = await api("/api/playlists");
    els.playlistsSection.hidden = !items.length;
    els.playlists.innerHTML = items.slice(0, 8).map((p) => `
      <li><button type="button" data-list="${escapeHtml(p.playlist_id)}">
        <span class="h-title">${escapeHtml(p.title)}</span>
        <span class="h-sub">${p.total}편 중 ${p.done}편 가져옴</span>
      </button></li>`).join("");
  } catch { /* 목록 실패는 조용히 무시 */ }
}

els.playlists.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-list]");
  if (!btn || state.busy) return;
  els.input.value = playlistUrl(btn.dataset.list);
  openPlaylist(els.input.value);
  window.scrollTo({ top: 0 });
});

els.body.addEventListener("submit", (e) => {
  if (e.target.id !== "chat-form") return;
  e.preventDefault();
  sendQuestion($("#chat-input").value);
});

els.body.addEventListener("keydown", (e) => {
  // 한글 조합 중의 Enter는 글자를 확정하는 것이라 보내지 않는다
  if (e.target.id !== "chat-input" || e.key !== "Enter" || e.shiftKey || e.isComposing) return;
  e.preventDefault();
  sendQuestion(e.target.value);
});

els.body.addEventListener("input", (e) => {
  if (e.target.id === "chat-input") state.chatDraft[currentKey()] = e.target.value;
});

// ── 기록·상태 ───────────────────────────────────────
async function loadHistory() {
  try {
    const { items } = await api("/api/history");
    els.historyEmpty.hidden = items.length > 0;
    els.history.innerHTML = items.slice(0, 20).map((h) => `
      <li><button type="button" data-id="${escapeHtml(h.video_id)}" data-lang="${escapeHtml(h.language)}" data-gen="${h.is_generated ? 1 : 0}">
        <span class="h-title">${escapeHtml(h.title || h.video_id)}</span>
        <span class="h-sub">${escapeHtml(h.language)} · ${h.extractor === ASR ? "음성 인식" : h.is_generated ? "자동" : "수동"} · ${escapeHtml(formatDate(h.fetched_at))}</span>
      </button></li>`).join("");
  } catch { /* 기록 실패는 조용히 무시 */ }
}

async function loadHealth() {
  try {
    const data = await api("/api/health");
    state.asr = data.transcriber || null;
    const rows = [...data.extractors];
    if (state.asr) rows.push({ ...state.asr, note: state.asr.note || "자막 없는 영상용" });
    state.healthRows = rows;
    renderHealth();
  } catch (err) {
    els.health.innerHTML = `<li><span class="dot is-off"></span><span>${escapeHtml(err.message)}</span></li>`;
  }
}

function renderHealth() {
  if (!state.healthRows) return;
  const ais = (state.writers || []).map((w) => ({ name: `노트 · ${w.label}`, available: w.available, version: w.available ? w.info : null, note: w.available ? null : w.info }));
  els.health.innerHTML = [...state.healthRows, ...ais].map((e) => `
      <li><span class="dot ${e.available ? "" : "is-off"}" aria-hidden="true"></span>
        <span>${escapeHtml(extractorName(e.name))}${e.note ? `<span class="note">${escapeHtml(e.note)}</span>` : ""}</span>
        <span class="ver">${e.version ? escapeHtml(e.version) : "사용 불가"}</span></li>`).join("");
}

// ── 이벤트 ─────────────────────────────────────────
els.form.addEventListener("submit", (e) => {
  e.preventDefault();
  const url = els.input.value.trim();
  if (!url || state.busy) return;
  // 새 영상을 요청하면 이전 결과를 숨긴다 (오류가 이전 영상의 것처럼 보이지 않도록)
  els.result.hidden = true;
  els.empty.hidden = true;
  els.playlist.hidden = true;
  if (isPlaylistUrl(url)) openPlaylist(url);
  else loadTranscript({ url });
});

els.input.addEventListener("paste", () => {
  if (!els.autoPaste.checked) return;
  setTimeout(() => { if (els.input.value.trim()) els.form.requestSubmit(); }, 0);
});

els.autoPaste.checked = localStorage.getItem("yti.autoPaste") === "1";
els.autoPaste.addEventListener("change", () => localStorage.setItem("yti.autoPaste", els.autoPaste.checked ? "1" : "0"));

els.refresh.addEventListener("click", () => {
  const t = state.transcript;
  if (!t) return;
  if (t.extractor === ASR) startTranscribe(t.video_id, t.language);
  else loadTranscript({ url: t.video_id, language: t.language, isGenerated: t.is_generated, force: true });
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
  if (!btn || state.busy) return;
  els.playlist.hidden = true;
  els.input.value = `https://www.youtube.com/watch?v=${btn.dataset.id}`;
  loadTranscript({ url: btn.dataset.id, language: btn.dataset.lang, isGenerated: btn.dataset.gen === "1" });
  window.scrollTo({ top: 0 });
});

loadHistory();
loadPlaylists();
loadHealth();
loadWriters();
els.input.focus();

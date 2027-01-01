// --- AI Assistant Panel ---
const _assistantBtn = document.getElementById("assistant-btn");
const _assistantMessagesEl = document.getElementById("assistant-messages");
const _assistantJumpLatestEl = document.getElementById("assistant-jump-latest");
const _assistantSetupEl = document.getElementById("assistant-setup");
const _assistantModelLabel = document.getElementById("assistant-model-label");
const _assistantForm = document.getElementById("assistant-form");
const _assistantInput = document.getElementById("assistant-input");
const _assistantSendBtn = document.getElementById("assistant-send-btn");
const _assistantUsageEl = document.getElementById("assistant-usage");
const _assistantGaugeEl = document.getElementById("assistant-meter-gauge");
const _assistantTokenEl = document.getElementById("assistant-meter-token");
const _assistantContextEl = document.getElementById("assistant-meter-context");
const _ASSISTANT_CONTEXT_WINDOW_DEFAULT = 32768;
const _ASSISTANT_CONTEXT_RING_CIRC = 56.55; // 2 * PI * r(9)

const _ASSISTANT_STORAGE_KEY = "mrt_assistant_chat_v1";
const _ASSISTANT_MAX_STORED = 40;
const _ASSISTANT_MAX_HISTORY = 30;

let _assistantStatus = { configured: false, model: "", baseUrl: "", noteBackfill: false, contextWindow: _ASSISTANT_CONTEXT_WINDOW_DEFAULT };
let _assistantMessages = [];
let _assistantBusy = false;
let _assistantError = "";
let _assistantLiveTrace = [];
let _assistantLiveRound = 0;
let _assistantAbort = null;
let _assistantBusyTimer = null;
let _assistantBusyStartedAt = 0;
let _assistantSavedScrollTop = null;
let _assistantLastUsage = null;
let _assistantSessionUsage = {
  prompt_tokens: 0, completion_tokens: 0, total_tokens: 0,
  rounds: 0, steps: 0, tool_cache_hits: 0,
  cached_tokens: 0, cached_reported: false,
};
// Footer meters survive page reloads and server restarts: the session
// totals and last turn's usage live in localStorage, not just in memory.
const _ASSISTANT_USAGE_STORAGE_KEY = "mrt_assistant_usage_v1";
try {
  const savedUsage = JSON.parse(localStorage.getItem(_ASSISTANT_USAGE_STORAGE_KEY) || "null");
  if (savedUsage && typeof savedUsage === "object") {
    if (savedUsage.last && typeof savedUsage.last === "object") {
      _assistantLastUsage = savedUsage.last;
    }
    if (savedUsage.session && typeof savedUsage.session === "object") {
      for (const key of Object.keys(_assistantSessionUsage)) {
        if (typeof savedUsage.session[key] === "number") {
          _assistantSessionUsage[key] = savedUsage.session[key];
        }
      }
      _assistantSessionUsage.cached_reported = savedUsage.session.cached_reported === true;
    }
  }
} catch { /* corrupted storage is fine, start from zero */ }
function _saveAssistantUsage() {
  try {
    localStorage.setItem(_ASSISTANT_USAGE_STORAGE_KEY, JSON.stringify({
      last: _assistantLastUsage,
      session: _assistantSessionUsage,
    }));
  } catch { /* storage full/blocked: meters just won't persist */ }
}
function _resetAssistantUsage() {
  _assistantLastUsage = null;
  _assistantSessionUsage = {
    prompt_tokens: 0, completion_tokens: 0, total_tokens: 0,
    rounds: 0, steps: 0, tool_cache_hits: 0,
    cached_tokens: 0, cached_reported: false,
  };
  _saveAssistantUsage();
  _updateAssistantUsageFooter();
}
// Keys ("s<msg>:<step>" / "L:<i>") of expanded trace rows, kept across
// re-renders so streaming events and proposal updates don't collapse them.
const _assistantOpenRows = new Set();
try {
  const savedOpenRows = JSON.parse(localStorage.getItem("mrt_assistant_open_rows") || "[]");
  if (Array.isArray(savedOpenRows)) {
    for (const key of savedOpenRows) if (typeof key === "string") _assistantOpenRows.add(key);
  }
} catch { /* corrupted storage is fine, start collapsed */ }
function _saveAssistantOpenRows() {
  try {
    localStorage.setItem("mrt_assistant_open_rows", JSON.stringify([..._assistantOpenRows].slice(-200)));
  } catch { /* storage full/blocked: open state just won't persist */ }
}

function _safeHttpUrl(value) {
  const text = String(value || "").trim();
  return /^https?:\/\//i.test(text) ? text.slice(0, 500) : "";
}

function _cleanAssistantProposal(raw) {
  if (!raw || typeof raw !== "object") return null;
  if (raw.kind === "link_source") {
    const source = ["musicbrainz", "itunes", "bandcamp", "soundcloud", "deezer"].includes(raw.source) ? raw.source : "";
    const identifier = String(raw.identifier || "").slice(0, 300);
    const url = _safeHttpUrl(raw.url);
    if (!source || !identifier || !url) return null;
    return {
      kind: "link_source",
      artist_id: Number(raw.artist_id) || 0,
      artist_name: String(raw.artist_name || "").slice(0, 120),
      source,
      label: String(raw.label || source).slice(0, 40),
      identifier,
      url,
      evidence: raw.evidence && typeof raw.evidence === "object" ? {
        mb_confirmed: raw.evidence.mb_confirmed === true,
        followers: Number(raw.evidence.followers) || 0,
        matching_releases: Number(raw.evidence.matching_releases) || 0,
      } : null,
    };
  }
  if (raw.kind === "artist_note") {
    const artistId = Number(raw.artist_id) || 0;
    const artistName = String(raw.artist_name || "").slice(0, 200);
    const note = String(raw.note || "").replace(/\s+/g, " ").trim().slice(0, 200);
    if (!artistId || !artistName || !note) return null;
    return {
      kind: "artist_note",
      artist_id: artistId,
      artist_name: artistName,
      note,
      previous_note: String(raw.previous_note || "").replace(/\s+/g, " ").trim().slice(0, 200),
      previous_source: String(raw.previous_source || "").slice(0, 20),
    };
  }
  if (raw.kind === "add_artist") {
    const name = String(raw.name || "").slice(0, 200);
    const sources = (Array.isArray(raw.sources) ? raw.sources : [])
      .slice(0, 5)
      .map(s => ({
        source: String((s && s.source) || "").slice(0, 20),
        id: String((s && s.id) || "").slice(0, 300),
        label: String((s && s.label) || "").slice(0, 40),
        url: _safeHttpUrl(s && s.url),
        evidence: s && s.evidence && typeof s.evidence === "object" ? {
          mb_confirmed: s.evidence.mb_confirmed === true,
        } : null,
      }))
      .filter(s => s.source && s.id && s.url);
    if (!name || !sources.length) return null;
    return {
      kind: "add_artist",
      name,
      disambiguation: String(raw.disambiguation || "").slice(0, 200),
      sources,
    };
  }
  if (raw.kind === "dedup_hide") {
    const cleanRelease = rel => {
      if (!rel || typeof rel !== "object") return null;
      const releaseId = Number(rel.release_id) || 0;
      const title = String(rel.title || "").slice(0, 300);
      const source = String(rel.source || "").toLowerCase().slice(0, 20);
      if (!releaseId || !title || !source) return null;
      const mbid = String(rel.mbid || "").trim().slice(0, 80);
      const tracksNum = Number(rel.tracks);
      return {
        release_id: releaseId,
        title,
        type: String(rel.type || "").slice(0, 20),
        date: String(rel.date || "").slice(0, 20),
        source,
        artwork_url: _safeHttpUrl(rel.artwork_url),
        mbid: /^[A-Za-z0-9-]+$/.test(mbid) ? mbid : "",
        tracks: Number.isFinite(tracksNum) && tracksNum > 0 ? Math.floor(tracksNum) : 0,
        url: _safeHttpUrl(rel.url),
      };
    };
    const hide = cleanRelease(raw.hide);
    const keeper = cleanRelease(raw.keeper);
    if (!hide || !keeper || hide.release_id === keeper.release_id) return null;
    const confidenceNum = Number(raw.confidence);
    const confidence = Number.isFinite(confidenceNum) && confidenceNum > 0
      ? Math.max(0, Math.min(1, confidenceNum))
      : null;
    return {
      kind: "dedup_hide",
      suggestion_id: Number(raw.suggestion_id) || 0,
      origin: raw.origin === "suggestion" ? "suggestion" : "candidate",
      artist_id: Number(raw.artist_id) || 0,
      artist_name: String(raw.artist_name || "").slice(0, 200),
      release_a_id: Number(raw.release_a_id) || 0,
      release_b_id: Number(raw.release_b_id) || 0,
      hide,
      keeper,
      reason: String(raw.reason || "").slice(0, 240),
      confidence,
    };
  }
  return null;
}

function _cleanAssistantTrace(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  const recentStart = Math.max(0, raw.length - 12);
  // Keep the last 12 steps plus every earlier step that carries a proposal
  // card (a batch of 10 cards spans far more than 12 trace entries).
  const kept = [];
  let proposalCount = 0;
  for (let i = raw.length - 1; i >= 0; i -= 1) {
    const entry = raw[i];
    if (!entry || typeof entry.name !== "string" || !entry.name) continue;
    const hasProposal = entry.proposal && typeof entry.proposal === "object";
    if (i >= recentStart || hasProposal) {
      if (hasProposal) {
        if (proposalCount >= 30) continue;
        proposalCount += 1;
      }
      kept.push(entry);
    }
  }
  kept.reverse();
  const seenDedupProposals = new Set();
  for (const entry of kept) {
    const durationMs = Number(entry.duration_ms) || 0;
    if (entry.name === "thinking") {
      // Model chain-of-thought for one round; kept for the expandable trace
      // and the chat export, capped so localStorage stays usable.
      out.push({
        name: "thinking",
        round: Number(entry.round) || 0,
        ok: entry.ok !== false,
        summary: typeof entry.summary === "string" ? entry.summary.slice(0, 200) : "",
        thinking: typeof entry.thinking === "string" ? entry.thinking.slice(0, 6000) : "",
        truncated: entry.truncated === true,
        duration_ms: durationMs,
      });
      continue;
    }
    const args = {};
    if (entry.arguments && typeof entry.arguments === "object") {
      for (const [key, value] of Object.entries(entry.arguments).slice(0, 4)) {
        args[String(key).slice(0, 40)] = String(value).slice(0, 80);
      }
    }
    let resolution = ["confirmed", "dismissed", "failed"].includes(entry.resolution) ? entry.resolution : "";
    let proposal = _cleanAssistantProposal(entry.proposal);
    if (proposal && proposal.kind === "dedup_hide") {
      // The model occasionally proposes the same pair twice in one turn; keep
      // a single confirmation card for it.
      const key = [proposal.hide.release_id, proposal.keeper.release_id].sort((a, b) => a - b).join(":");
      if (seenDedupProposals.has(key)) proposal = null;
      else seenDedupProposals.add(key);
    }
    out.push({
      name: entry.name.slice(0, 40),
      ok: entry.ok !== false,
      summary: typeof entry.summary === "string" ? entry.summary.slice(0, 200) : "",
      arguments: args,
      result: typeof entry.result === "string" ? entry.result.slice(0, 2000) : "",
      duration_ms: durationMs,
      proposal,
      resolution,
      resolutionMessage: typeof entry.resolutionMessage === "string" ? entry.resolutionMessage.slice(0, 200) : "",
      notDuplicatePersisted: entry.notDuplicatePersisted === true,
    });
  }
  return out;
}

function _loadAssistantMessages() {
  try {
    const parsed = JSON.parse(localStorage.getItem(_ASSISTANT_STORAGE_KEY) || "[]");
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(m => m && (m.role === "user" || m.role === "assistant") && typeof m.content === "string" && m.content.trim())
      .map(m => ({
        role: m.role,
        content: m.content,
        tools: Array.isArray(m.tools) ? m.tools.filter(t => typeof t === "string") : [],
        trace: _cleanAssistantTrace(m.trace),
      }))
      .slice(-_ASSISTANT_MAX_STORED);
  } catch {
    return [];
  }
}

function _saveAssistantMessages() {
  try {
    localStorage.setItem(_ASSISTANT_STORAGE_KEY, JSON.stringify(_assistantMessages.slice(-_ASSISTANT_MAX_STORED)));
  } catch {
    /* localStorage may be unavailable/full; chat still works in memory */
  }
}

function _trimAssistantMessages() {
  if (_assistantMessages.length > _ASSISTANT_MAX_STORED) {
    _assistantMessages = _assistantMessages.slice(-_ASSISTANT_MAX_STORED);
  }
}

function _assistantWelcomeHtml() {
  return html`
    <div class="assistant-welcome">
      <strong>Ask about your release library.</strong>
      <p>I can look up tracked artists, find possible duplicate releases, run regular dedup, fill or improve notes, trigger release checks, and summarize releases for any time period.</p>
      <div class="assistant-suggestions">
        <button type="button" class="assistant-suggestion" data-action="assistant-suggestion" data-prompt="Summarize releases from the last 90 days.">${uiIcon("document", "ui-icon-gap")}Summarize releases from the last 90 days</button>
        <button type="button" class="assistant-suggestion" data-action="assistant-suggestion" data-prompt="Run the regular rule-based dedup now and report what changed.">${uiIcon("tool-call-star", "ui-icon-gap")}Run regular dedup</button>
        <button type="button" class="assistant-suggestion" data-action="assistant-suggestion" data-prompt="Find visible releases that might be duplicates and propose any plausible ones so I can confirm.">${uiIcon("memory-search", "ui-icon-gap")}Find possible duplicates</button>
        <button type="button" class="assistant-suggestion" data-action="assistant-suggestion" data-prompt="Run a note backfill and tell me which artists are still missing a note.">${uiIcon("edit", "ui-icon-gap")}Fill missing notes and report who is left</button>
        <button type="button" class="assistant-suggestion" data-action="assistant-suggestion" data-prompt="Find artists with weak, too-short notes (like only a country or genre) and propose concise replacement notes as cards.">${uiIcon("edit", "ui-icon-gap")}Improve weak notes</button>
        <button type="button" class="assistant-suggestion" data-action="assistant-suggestion" data-prompt="Check all artists for new releases and report what you find.">${uiIcon("tool-call-star", "ui-icon-gap")}Check for new releases</button>
      </div>
    </div>
  `;
}

function _assistantInline(text) {
  // Format outside code spans only, so `snake_case_name` or `*args` in code
  // keeps its literal text.
  return String(text)
    .split(/(`[^`]+`)/g)
    .map(part => {
      if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
        return `<code>${part.slice(1, -1)}</code>`;
      }
      return part
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/__([^_]+)__/g, "<strong>$1</strong>")
        .replace(/~~([^~]+)~~/g, "<del>$1</del>")
        // Only http(s) links become anchors; anything else stays plain text.
        .replace(
          /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
          '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
        )
        .replace(/(^|[^*])\*([^*\s][^*]*?)\*(?!\*)/g, "$1<em>$2</em>")
        .replace(/(^|[^_\w])_([^_\s][^_]*?)_(?![_\w])/g, "$1<em>$2</em>");
    })
    .join("");
}

// Models sometimes emit LaTeX-ish math (e.g. $\rightarrow$). Convert the
// common commands to plain Unicode and unwrap $ pairs that only wrap those
// glyphs, so replies render as readable text. The unwrap is deliberately
// narrow: a name like CMC$ is never touched.
const _LATEX_SYMBOLS = {
  rightarrow: "\u2192", leftarrow: "\u2190",
  Rightarrow: "\u21D2", Leftarrow: "\u21D0",
  leftrightarrow: "\u2194", Leftrightarrow: "\u21D4",
  uparrow: "\u2191", downarrow: "\u2193",
  times: "\u00D7", cdot: "\u00B7", div: "\u00F7",
  pm: "\u00B1", mp: "\u2213",
  ldots: "\u2026", dots: "\u2026", cdots: "\u2026", vdots: "\u22EE",
  neq: "\u2260", ne: "\u2260", leq: "\u2264", le: "\u2264",
  geq: "\u2265", ge: "\u2265", approx: "\u2248", equiv: "\u2261",
  propto: "\u221D", infty: "\u221E",
  bullet: "\u2022", star: "\u2605", starf: "\u2606",
  checkmark: "\u2713", check: "\u2713",
  therefore: "\u2234", because: "\u2235",
  land: "\u2227", lor: "\u2228", neg: "\u00AC",
  sum: "\u03A3", prod: "\u03A0", int: "\u222B",
  alpha: "\u03B1", beta: "\u03B2", gamma: "\u03B3", delta: "\u03B4",
  epsilon: "\u03B5", zeta: "\u03B6", eta: "\u03B7", theta: "\u03B8",
  iota: "\u03B9", kappa: "\u03BA", lambda: "\u03BB", mu: "\u03BC",
  nu: "\u03BD", xi: "\u03BE", pi: "\u03C0", rho: "\u03C1",
  sigma: "\u03C3", tau: "\u03C4", upsilon: "\u03C5", phi: "\u03C6",
  chi: "\u03C7", psi: "\u03C8", omega: "\u03C9",
  Gamma: "\u0393", Delta: "\u0394", Theta: "\u0398", Lambda: "\u039B",
  Pi: "\u03A0", Sigma: "\u03A3", Upsilon: "\u03A5", Phi: "\u03A6",
  Psi: "\u03A8", Omega: "\u03A9",
};
const _LATEX_GLYPHS = "[\\u00B7\\u00B1\\u00D7\\u00F7\\u2022\\u2026\\u2190-\\u21FF\\u2200-\\u22FF\\u0391-\\u03C9\\u2713\\u2605\\u2606\\s]";

function _deLatex(text) {
  let out = String(text || "");
  // \textbf{x}, \mathrm{x} and friends keep their inner content.
  out = out.replace(
    /\\(?:text|textrm|textbf|textit|mathbf|mathit|mathrm|mathsf|mathtt|emph|boldsymbol)\s*\{([^{}]*)\}/g,
    "$1"
  );
  // Known commands become Unicode; unknown ones stay untouched.
  out = out.replace(/\\([a-zA-Z]+)/g, (match, name) => _LATEX_SYMBOLS[name] || match);
  // Unwrap inline/display math only when it contains converted glyphs.
  const unwrap = new RegExp(`\\$\\s*(${_LATEX_GLYPHS}{1,40}?)\\s*\\$`, "g");
  out = out.replace(unwrap, "$1");
  out = out.replace(new RegExp(`\\\\\\((${_LATEX_GLYPHS}{1,40}?)\\\\\\)`, "g"), "$1");
  return out;
}

// Safe Markdown subset for assistant replies: everything is escaped first,
// then a few block/inline structures are reassembled (headings, lists, quotes,
// rules, bold, italic, strikethrough, inline code, code blocks and http(s)
// links). Raw HTML is never emitted.
function renderAssistantMarkdown(text) {
  const lines = esc(_deLatex(text)).replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let para = [];
  let listType = "";
  let inCode = false;
  let codeLines = [];
  let quoteLines = [];

  const flushPara = () => {
    if (!para.length) return;
    out.push(`<p>${_assistantInline(para.join("<br>"))}</p>`);
    para = [];
  };
  const flushQuote = () => {
    if (!quoteLines.length) return;
    out.push(`<blockquote>${_assistantInline(quoteLines.join("<br>"))}</blockquote>`);
    quoteLines = [];
  };
  const closeList = () => {
    if (!listType) return;
    out.push(listType === "ul" ? "</ul>" : "</ol>");
    listType = "";
  };
  const openList = type => {
    if (listType === type) return;
    closeList();
    out.push(type === "ul" ? "<ul>" : "<ol>");
    listType = type;
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (trimmed.startsWith("```")) {
      flushPara();
      flushQuote();
      closeList();
      if (inCode) {
        out.push(`<pre class="assistant-code">${codeLines.join("\n")}</pre>`);
        codeLines = [];
        inCode = false;
      } else {
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      codeLines.push(rawLine);
      continue;
    }
    if (!trimmed) {
      flushPara();
      flushQuote();
      closeList();
      continue;
    }
    // Lines are escaped first, so a Markdown ">" quote arrives as "&gt;".
    const quote = trimmed.match(/^&gt;\s?(.*)$/);
    if (quote) {
      flushPara();
      closeList();
      quoteLines.push(quote[1]);
      continue;
    }
    flushQuote();
    const heading = trimmed.match(/^#{1,6}\s+(.*)$/);
    if (heading) {
      flushPara();
      closeList();
      out.push(`<div class="assistant-md-h">${_assistantInline(heading[1])}</div>`);
      continue;
    }
    if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      flushPara();
      closeList();
      out.push("<hr>");
      continue;
    }
    const bullet = trimmed.match(/^[-*•]\s+(.*)$/);
    if (bullet) {
      flushPara();
      openList("ul");
      out.push(`<li>${_assistantInline(bullet[1])}</li>`);
      continue;
    }
    const numbered = trimmed.match(/^\d+[.)]\s+(.*)$/);
    if (numbered) {
      flushPara();
      openList("ol");
      out.push(`<li>${_assistantInline(numbered[1])}</li>`);
      continue;
    }
    closeList();
    para.push(trimmed);
  }
  if (inCode) out.push(`<pre class="assistant-code">${codeLines.join("\n")}</pre>`);
  flushPara();
  flushQuote();
  closeList();
  return raw(`<div class="assistant-md">${out.join("")}</div>`);
}

// One trace step (thinking or tool call) as a nested <details>: the summary
// line stays compact, clicking expands arguments/result or the thinking text,
// like the step rows in coding-harness UIs.
function _assistantStepBodyHtml(entry) {
  const parts = [];
  if (entry.name === "thinking") {
    const text = String(entry.thinking || "");
    if (text) {
      parts.push(String(html`<pre class="assistant-thinking">${text}</pre>`));
      if (entry.truncated) {
        parts.push(String(html`<div class="assistant-step-note">…truncated</div>`));
      }
    }
    return parts.join("");
  }
  if (entry.arguments && Object.keys(entry.arguments).length) {
    let argsText = "";
    try { argsText = JSON.stringify(entry.arguments, null, 2); } catch { argsText = ""; }
    if (argsText) {
      parts.push(String(html`
        <div class="assistant-step-label">Arguments</div>
        <pre class="assistant-step-pre">${argsText}</pre>
      `));
    }
  }
  if (entry.result) {
    let resultText = String(entry.result);
    try { resultText = JSON.stringify(JSON.parse(resultText), null, 2); } catch { /* keep raw text */ }
    parts.push(String(html`
      <div class="assistant-step-label">Result</div>
      <pre class="assistant-step-pre">${resultText}</pre>
    `));
  }
  if (entry.proposal) {
    parts.push(String(html`<div class="assistant-step-note">Confirmation card shown below the reply</div>`));
  }
  return parts.join("");
}

// One trace entry as a DSH-style row: icon + label ("Think" or the tool
// name) + truncated preview + caret, collapsing to the full thinking text
// or the tool arguments/result when expanded. Open state lives in
// _assistantOpenRows so re-renders don't collapse rows the user opened.
function _assistantTracePreview(entry) {
  if (entry.name === "thinking") {
    const text = String(entry.thinking || "").replace(/\s+/g, " ").trim();
    if (text) return text.length > 160 ? `${text.slice(0, 160)}…` : text;
    return String(entry.summary || "");
  }
  if (entry.summary) return String(entry.summary);
  const values = entry.arguments
    ? Object.values(entry.arguments).filter(v => v != null && v !== "")
    : [];
  if (values.length) {
    const first = String(values[0]).replace(/\s+/g, " ").trim();
    return first.length > 160 ? `${first.slice(0, 160)}…` : first;
  }
  return entry.ok === false ? "failed" : "done";
}

function _assistantToolIconName(entry) {
  if (entry.name === "thinking") return "thinking-atom";
  if (entry.ok === false) return "close";
  switch (entry.name) {
    case "web_search": return "globe";
    case "search_artist_sources": return "keyword-search";
    case "find_dedup_candidates": return "search";
    case "list_dedup_suggestions": return "memory-search";
    case "list_artists": return "users-people";
    case "get_artist": return "user-person";
    case "list_releases": return "feed";
    case "get_release_details":
    case "summarize_releases": return "document";
    case "get_library_overview": return "toolbox";
    case "run_note_backfill":
    case "get_note_backfill_status": return "edit";
    case "propose_artist_link": return "add-link-horizontal";
    case "propose_artist_add": return "follow-add";
    case "propose_artist_note": return "edit";
    case "propose_dedup_hide": return "human-approval";
    case "run_ai_dedup":
    case "get_ai_dedup_status":
    case "run_regular_dedup":
    case "run_release_check":
    case "get_release_check_status": return "tool-call-star";
    default: return "tool-call-star";
  }
}

function _assistantTraceRowHtml(entry, key) {
  const isThinking = entry.name === "thinking";
  const duration = Number(entry.duration_ms) || 0;
  const durationLabel = duration >= 1000
    ? `${(duration / 1000).toFixed(1)}s`
    : duration > 0 ? `${duration}ms` : "";
  const running = !isThinking && String(entry.summary || "") === "running…";
  const icon = uiIcon(_assistantToolIconName(entry));
  const classes = [
    "assistant-trace-row",
    isThinking ? "thinking" : "",
    !isThinking && entry.ok === false ? "error" : "",
    running ? "running" : "",
  ].filter(Boolean).join(" ");
  const body = _assistantStepBodyHtml(entry);
  return String(html`
    <details class="${classes}" data-row-key="${key}"${_assistantOpenRows.has(key) ? " open" : ""}>
      <summary>
        <span class="atr-icon">${icon}</span>
        <span class="atr-label">${isThinking ? "Think" : entry.name}</span>
        <span class="atr-preview">${_assistantTracePreview(entry)}</span>
        ${durationLabel ? html`<span class="atr-duration">${durationLabel}</span>` : ""}
      </summary>
      ${body ? html`<div class="atr-body">${raw(body)}</div>` : ""}
    </details>
  `);
}

function _assistantTraceListHtml(trace, keyPrefix) {
  if (!Array.isArray(trace) || !trace.length) return "";
  const rows = trace
    .map((entry, i) => _assistantTraceRowHtml(entry, `${keyPrefix}:${i}`))
    .join("");
  return String(html`<div class="assistant-trace">${raw(rows)}</div>`);
}

function _assistantEvidenceTag(evidence) {
  if (!evidence) return "";
  if (evidence.mb_confirmed) {
    return html`<span class="mb-confirmed-tag" title="Profile confirmed via this artist's MusicBrainz page">✓ MB</span>`;
  }
  if (evidence.matching_releases) {
    return html`<span class="link-match-tag" title="Not confirmed by MusicBrainz; matched by release titles">name match · ${evidence.matching_releases} release(s)</span>`;
  }
  return html`<span class="link-match-tag" title="Not confirmed by MusicBrainz; check the profile before linking">unverified · ${evidence.followers} follower(s)</span>`;
}

function _assistantSourceLabel(source) {
  if (typeof sourceLabel === "function") return sourceLabel(source);
  return {
    musicbrainz: "MusicBrainz",
    itunes: "Apple Music",
    bandcamp: "Bandcamp",
    soundcloud: "SoundCloud",
    deezer: "Deezer",
  }[source] || String(source || "");
}

function _assistantResolutionText(resolution, resolutionMessage) {
  if (resolution === "confirmed") return resolutionMessage || "Done ✓";
  if (resolution === "dismissed") return "Dismissed";
  if (resolution === "pending") return "Working…";
  return resolutionMessage || "Failed";
}

function _assistantDedupNormTitle(value) {
  return String(value || "")
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function _assistantDedupMatched(hide, keeper) {
  if (!hide || !keeper) return [];
  const matched = [];
  const dateA = String(hide.date || "").trim();
  const dateB = String(keeper.date || "").trim();
  if (dateA && dateB) {
    if (dateA === dateB || dateA.startsWith(dateB) || dateB.startsWith(dateA)) {
      matched.push("date");
    } else {
      const a = Date.parse(`${dateA}T00:00:00Z`);
      const b = Date.parse(`${dateB}T00:00:00Z`);
      if (Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= 7 * 86400000) {
        matched.push("date");
      }
    }
  }
  const titleA = _assistantDedupNormTitle(hide.title);
  const titleB = _assistantDedupNormTitle(keeper.title);
  if (titleA && titleB) {
    matched.push(titleA === titleB ? "title" : "similar title");
  }
  const typeA = String(hide.type || "").trim().toLowerCase();
  const typeB = String(keeper.type || "").trim().toLowerCase();
  if (typeA && typeB) {
    const same = typeA === typeB
      || ((typeA === "album" || typeA === "ep") && (typeB === "album" || typeB === "ep"));
    if (same) matched.push("type");
  }
  return matched;
}

function _assistantDedupCoverHtml(release, artistName) {
  let coverUrl = "";
  if (release.source === "musicbrainz" && release.mbid) {
    coverUrl = `/api/covers/${encodeURIComponent(release.mbid)}`;
  } else if (release.artwork_url) {
    coverUrl = release.artwork_url;
  }
  const words = String(artistName || release.title || "?").trim().split(/\s+/).slice(0, 2);
  const fallback = words.map(w => (w[0] || "").toUpperCase()).join("") || "?";
  return html`
    <div class="assistant-dedup-cover">
      <span class="assistant-dedup-cover-fallback" aria-hidden="true">${fallback}</span>
      ${coverUrl
        ? html`<img src="${coverUrl}" alt="" width="48" height="48" loading="lazy" decoding="async" data-hide-on-error>`
        : ""}
    </div>
  `;
}

function _assistantDedupRowHtml(release, kind, artistName, artistId) {
  const isHide = kind === "hide";
  const tracks = Number(release.tracks) || 0;
  const meta = [
    release.type,
    release.date,
    tracks > 0 ? `${tracks} ${tracks === 1 ? "track" : "tracks"}` : "",
  ].filter(Boolean).join(" · ");
  const jumpTitle = `Show ${release.title} in the Feed`;
  return html`
    <button type="button" class="assistant-dedup-row ${isHide ? "hide" : "keeper"}"
      data-assistant-view-release
      data-artist-id="${artistId || ""}"
      data-title="${release.title}"
      data-artist-name="${artistName || ""}"
      title="${jumpTitle}"
      aria-label="${jumpTitle}">
      ${_assistantDedupCoverHtml(release, artistName)}
      <div class="assistant-dedup-info">
        <div class="assistant-dedup-row-head">
          <span class="assistant-dedup-tag ${isHide ? "hide" : "keep"}">${uiIcon(isHide ? "hidden" : "visible")}${isHide ? "HIDE" : "KEEP"}</span>
          <span class="assistant-dedup-source">
            ${typeof sourceIcon === "function" ? sourceIcon(release.source, 14) : ""}
            ${_assistantSourceLabel(release.source)}
          </span>
          ${meta ? html`<span class="assistant-dedup-meta">${meta}</span>` : ""}
        </div>
        <div class="assistant-dedup-title-line">
          <span class="assistant-dedup-title">${release.title}</span>
        </div>
      </div>
    </button>
  `;
}

function _assistantDedupProposalHtml(proposal, msgIndex, stepIndex, resolution, resolutionMessage) {
  const pct = proposal.confidence != null
    ? ` ${Math.round(proposal.confidence * 100)}%`
    : "";
  const matched = _assistantDedupMatched(proposal.hide, proposal.keeper);
  const statusText = resolution === "dismissed"
    ? "Not a duplicate"
    : _assistantResolutionText(resolution, resolutionMessage);
  return String(html`
    <div class="assistant-proposal assistant-proposal-dedup ${resolution ? `resolved ${resolution}` : ""}">
      <div class="assistant-proposal-head">
        <span class="assistant-proposal-title">
          ${uiIcon("memory-search", "ui-icon-gap")}${proposal.artist_name || "Duplicate release"}
        </span>
        <span class="tracked-pill">DUPLICATE?${pct}</span>
      </div>
      <div class="assistant-dedup-pair">
        ${_assistantDedupRowHtml(proposal.hide, "hide", proposal.artist_name, proposal.artist_id)}
        <div class="assistant-dedup-arrow" aria-hidden="true">↓</div>
        ${_assistantDedupRowHtml(proposal.keeper, "keeper", proposal.artist_name, proposal.artist_id)}
      </div>
      ${matched.length
        ? html`<div class="assistant-dedup-matched"><span class="assistant-dedup-check" aria-hidden="true">✓</span>Matched: ${matched.join(" • ")}</div>`
        : ""}
      ${resolution
        ? html`<div class="assistant-proposal-status">
            ${statusText}
            ${resolution === "confirmed" || resolution === "dismissed"
              ? html`<button type="button" class="link-btn" data-assistant-proposal="undo" data-msg="${msgIndex}" data-step="${stepIndex}">
                  ${uiIcon("undo", "ui-icon-gap")}Undo
                </button>`
              : ""}
          </div>`
        : html`
          <div class="assistant-proposal-actions">
            <button type="button" class="link-btn" data-assistant-proposal="dismiss" data-msg="${msgIndex}" data-step="${stepIndex}">
              ${uiIcon("user-non-approval", "ui-icon-gap")}Not a duplicate
            </button>
            <button type="button" class="check-btn" data-assistant-proposal="confirm" data-msg="${msgIndex}" data-step="${stepIndex}">
              ${uiIcon("human-approval", "ui-icon-gap")}Confirm hide
            </button>
          </div>
        `}
    </div>
  `);
}

function _assistantNoteProposalHtml(proposal, msgIndex, stepIndex, resolution, resolutionMessage) {
  const replacing = Boolean(proposal.previous_note);
  const statusText = _assistantResolutionText(resolution, resolutionMessage);
  return String(html`
    <div class="assistant-proposal assistant-proposal-note ${resolution ? `resolved ${resolution}` : ""}">
      <div class="assistant-proposal-head">
        <span class="assistant-proposal-title">${uiIcon("edit", "ui-icon-gap")}${proposal.artist_name}</span>
        <span class="tracked-pill">${replacing ? "REPLACE NOTE" : "NEW NOTE"}</span>
      </div>
      ${replacing
        ? html`<div class="assistant-note-current">
            <span class="assistant-note-label">Current</span>
            <span class="assistant-note-text">${proposal.previous_note}</span>
          </div>`
        : ""}
      <div class="assistant-note-proposed">
        <span class="assistant-note-label">${replacing ? "New" : "Note"}</span>
        ${resolution
          ? html`<span class="assistant-note-text">${proposal.note}</span>`
          : html`<input type="text" class="assistant-note-input"
              data-assistant-note-input
              data-msg="${msgIndex}"
              data-step="${stepIndex}"
              maxlength="200"
              value="${proposal.note}"
              aria-label="Note for ${proposal.artist_name}"
              placeholder="Write a short identity note..."
              autocomplete="off"
              spellcheck="false">`}
      </div>
      ${resolution
        ? html`<div class="assistant-proposal-status">${statusText}</div>`
        : html`
          <div class="assistant-proposal-actions">
            <button type="button" class="link-btn" data-assistant-proposal="dismiss" data-msg="${msgIndex}" data-step="${stepIndex}">
              ${uiIcon("user-non-approval", "ui-icon-gap")}Dismiss
            </button>
            <button type="button" class="check-btn" data-assistant-proposal="confirm" data-msg="${msgIndex}" data-step="${stepIndex}">
              ${uiIcon("human-approval", "ui-icon-gap")}Save note
            </button>
          </div>
        `}
    </div>
  `);
}

function _assistantProposalHtml(proposal, msgIndex, stepIndex, resolution, resolutionMessage) {
  if (!proposal) return "";
  if (proposal.kind === "dedup_hide") {
    return _assistantDedupProposalHtml(proposal, msgIndex, stepIndex, resolution, resolutionMessage);
  }
  if (proposal.kind === "artist_note") {
    return _assistantNoteProposalHtml(proposal, msgIndex, stepIndex, resolution, resolutionMessage);
  }
  const isLink = proposal.kind === "link_source";
  const title = isLink ? proposal.artist_name : proposal.name;
  const rows = isLink
    ? [{ source: proposal.source, label: proposal.label, url: proposal.url }]
    : proposal.sources;
  const rowsHtml = rows.map(row => {
    const icon = typeof sourceIcon === "function" ? sourceIcon(row.source, 14) : "";
    const evidenceData = row.evidence || proposal.evidence;
    const showEvidence = evidenceData && (
      evidenceData.mb_confirmed || row.source === "soundcloud"
    );
    const evidence = showEvidence ? _assistantEvidenceTag(evidenceData) : "";
    return html`
      <span class="assistant-proposal-row">
        <a class="result-pill assistant-proposal-pill" href="${row.url}" target="_blank" rel="noopener noreferrer" title="Open ${row.label} profile">
          ${icon} ${row.label} ↗
        </a>
        ${evidence}
      </span>
    `;
  });
  const subtitle = isLink
    ? `Link ${proposal.label} profile`
    : `${rows.length} source${rows.length === 1 ? "" : "s"} found`;
  const statusText = _assistantResolutionText(resolution, resolutionMessage);
  return String(html`
    <div class="assistant-proposal ${resolution ? `resolved ${resolution}` : ""}">
      <div class="assistant-proposal-head">
        <span class="assistant-proposal-title">${uiIcon("follow-add", "ui-icon-gap")}${title}</span>
        ${isLink ? html`<span class="tracked-pill">TRACKED</span>` : ""}
      </div>
      <div class="assistant-proposal-sub">${subtitle}${proposal.disambiguation ? ` · ${proposal.disambiguation}` : ""}</div>
      <div class="assistant-proposal-sources">${rowsHtml}</div>
      ${resolution
        ? html`<div class="assistant-proposal-status">${statusText}</div>`
        : html`
          <div class="assistant-proposal-actions">
            <button type="button" class="link-btn" data-assistant-proposal="dismiss" data-msg="${msgIndex}" data-step="${stepIndex}">
              ${uiIcon("user-non-approval", "ui-icon-gap")}Dismiss
            </button>
            <button type="button" class="check-btn" data-assistant-proposal="confirm" data-msg="${msgIndex}" data-step="${stepIndex}">
              ${uiIcon("human-approval", "ui-icon-gap")}${isLink ? "Link" : "Add artist"}
            </button>
          </div>
        `}
    </div>
  `);
}

function _renderAssistantMessages(options = {}) {
  const chunks = [];
  if (!_assistantMessages.length) {
    chunks.push(String(_assistantWelcomeHtml()));
  } else {
    for (let msgIndex = 0; msgIndex < _assistantMessages.length; msgIndex++) {
      const msg = _assistantMessages[msgIndex];
      if (msg.role === "user") {
        chunks.push(String(html`<div class="assistant-msg user">${msg.content}</div>`));
      } else {
        const trace = Array.isArray(msg.trace) ? msg.trace : [];
        const proposals = trace
          .map((entry, stepIndex) => _assistantProposalHtml(
            entry.proposal, msgIndex, stepIndex, entry.resolution, entry.resolutionMessage
          ))
          .join("");
        // Trace rows sit above the reply (coding-harness style): thinking and
        // tool steps in order, then the answer, then confirmation cards.
        const traceList = _assistantTraceListHtml(trace, `s${msgIndex}`);
        if (traceList) {
          chunks.push(String(raw(traceList)));
        }
        chunks.push(String(html`<div class="assistant-msg assistant">${renderAssistantMarkdown(msg.content)}</div>`));
        if (proposals) {
          chunks.push(String(html`<div class="assistant-below assistant-proposals">${raw(proposals)}</div>`));
        }
      }
    }
  }
  if (_assistantBusy) {
    // Live trace rows above the pending bubble, same look as saved ones.
    const liveTrace = _assistantTraceListHtml(_assistantLiveTrace, "L");
    if (liveTrace) {
      chunks.push(String(raw(liveTrace)));
    }
    const head = _assistantLiveRound > 1 ? `Working · step ${_assistantLiveRound}` : "Working";
    chunks.push(String(html`<div class="assistant-msg assistant assistant-pending" aria-label="Assistant is working">${head} · <span class="assistant-busy-elapsed" id="assistant-busy-elapsed">${_assistantElapsedSeconds()}s</span><span class="assistant-dots">…</span></div>`));
  }
  if (_assistantError) {
    chunks.push(String(html`<div class="assistant-error" role="alert">${_assistantError}</div>`));
  }
  // Keep the reader's place when the list re-renders: confirming/dismissing a
  // card or streaming updates must not yank an earlier proposal out of view.
  // Follow the stream only when the reader is already at the bottom, and force
  // it only when explicitly requested (e.g. after sending a new message).
  // Otherwise the Jump to latest button is the manual way back down.
  const el = _assistantMessagesEl;
  const forceBottom = options.scrollToLatest === true;
  const atBottom = el.scrollHeight > 0 &&
    (el.scrollHeight - el.scrollTop - el.clientHeight) <= 24;
  const prevTop = el.scrollTop;
  el.innerHTML = chunks.join("");
  if (forceBottom || (atBottom && options.preserveScroll !== true)) {
    el.scrollTop = el.scrollHeight;
  } else {
    el.scrollTop = prevTop;
  }
  if (el.clientHeight > 0) _assistantSavedScrollTop = el.scrollTop;
  _updateAssistantJumpLatest();
}

function _updateAssistantJumpLatest() {
  if (!_assistantJumpLatestEl) return;
  const el = _assistantMessagesEl;
  const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
  const show = el.scrollHeight > el.clientHeight + 1 && distance > 24;
  _assistantJumpLatestEl.classList.toggle("hidden", !show);
}

function jumpAssistantToLatest() {
  if (!_assistantMessagesEl) return;
  _assistantMessagesEl.scrollTo({
    top: _assistantMessagesEl.scrollHeight,
    behavior: "smooth",
  });
  _updateAssistantJumpLatest();
}

function _assistantElapsedSeconds() {
  if (!_assistantBusyStartedAt) return 0;
  return Math.max(0, Math.round((Date.now() - _assistantBusyStartedAt) / 1000));
}

// Ticks the elapsed seconds on the pending bubble without re-rendering the
// whole message list (which would collapse expanded steps and reset scroll).
function _startAssistantBusyTimer() {
  _stopAssistantBusyTimer();
  _assistantBusyStartedAt = Date.now();
  _assistantBusyTimer = window.setInterval(() => {
    const el = document.getElementById("assistant-busy-elapsed");
    if (el) el.textContent = `${_assistantElapsedSeconds()}s`;
  }, 1000);
}

function _stopAssistantBusyTimer() {
  if (_assistantBusyTimer) {
    window.clearInterval(_assistantBusyTimer);
    _assistantBusyTimer = null;
  }
  _assistantBusyStartedAt = 0;
}

// Footer meters, one schema for every harness:
//   gauge  — last turn: model rounds (turns), tool steps, generation speed
//   token  — session token total and prompt-cache hit rate
//   ring   — context-window fill from the last round's prompt tokens
// tok/s is completion tokens over the turn's model time. The cache-hit rate
// is only shown when a server actually reports cached prompt tokens; many
// local servers do not, and a fabricated 0% would be worse than "—%".
function _formatCompactTokens(n) {
  if (n >= 1000000) {
    const v = (n / 1000000).toFixed(2).replace(/\.?0+$/, "");
    return `${v} M`;
  }
  if (n >= 1000) {
    const v = (n / 1000).toFixed(1).replace(/\.0$/, "");
    return `${v}k`;
  }
  return `${n}`;
}

function _assistantContextRingMarkup(pct, label) {
  const offset = (_ASSISTANT_CONTEXT_RING_CIRC * (1 - Math.min(100, Math.max(0, pct)) / 100)).toFixed(2);
  return `<svg class="assistant-context-ring" viewBox="0 0 24 24" aria-hidden="true">`
    + `<circle class="assistant-context-track" cx="12" cy="12" r="9"></circle>`
    + `<circle class="assistant-context-fill" cx="12" cy="12" r="9" stroke-dasharray="${_ASSISTANT_CONTEXT_RING_CIRC}" stroke-dashoffset="${offset}"></circle></svg>`
    + `<span class="assistant-meter-text">${label}</span>`;
}

function _updateAssistantUsageFooter() {
  if (!_assistantGaugeEl || !_assistantTokenEl || !_assistantContextEl) return;
  const usage = _assistantLastUsage;
  if (!usage || typeof usage !== "object") {
    _assistantGaugeEl.innerHTML = `${uiIcon("meter-gauge", "ui-icon-gap")}<span class="assistant-meter-text">— turns · — steps · — tok/s</span>`;
    _assistantTokenEl.innerHTML = `${uiIcon("token-usage-storage", "ui-icon-gap")}<span class="assistant-meter-text">— tok · cache hit —%</span>`;
    _assistantTokenEl.title = "Session token total";
    _assistantContextEl.innerHTML = _assistantContextRingMarkup(0, "—%");
    return;
  }
  const completion = Number(usage.completion_tokens) || 0;
  const total = Number(usage.total_tokens) || 0;
  const modelMs = Number(usage.model_time_ms) || 0;
  const rounds = Number(usage.rounds) || 0;
  const steps = Number(usage.steps) || 0;
  const tokPerSec = modelMs > 0 && completion > 0
    ? `${(completion / (modelMs / 1000)).toFixed(1)} tok/s`
    : "— tok/s";
  _assistantGaugeEl.innerHTML = `${uiIcon("meter-gauge", "ui-icon-gap")}<span class="assistant-meter-text">${rounds} turn${rounds === 1 ? "" : "s"} · ${steps} step${steps === 1 ? "" : "s"} · ${tokPerSec}</span>`;

  if (!usage.reported && total === 0) {
    _assistantTokenEl.innerHTML = `${uiIcon("token-usage-storage", "ui-icon-gap")}<span class="assistant-meter-text">no usage · cache hit —%</span>`;
    _assistantTokenEl.title = "Server did not report token usage";
  } else {
    let cacheText = "—%";
    let cacheTitle = "Session token total";
    if (_assistantSessionUsage.cached_reported && _assistantSessionUsage.prompt_tokens > 0) {
      cacheText = `${Math.round((_assistantSessionUsage.cached_tokens / _assistantSessionUsage.prompt_tokens) * 100)}%`;
      cacheTitle = "Session token total · prompt-cache hit (cached prompt tokens / prompt tokens)";
    } else {
      cacheTitle = "Session token total · cache hit not reported by server";
    }
    _assistantTokenEl.innerHTML = `${uiIcon("token-usage-storage", "ui-icon-gap")}<span class="assistant-meter-text">${_formatCompactTokens(_assistantSessionUsage.total_tokens)} tok · cache hit ${cacheText}</span>`;
    _assistantTokenEl.title = cacheTitle;
  }

  const windowSize = Number(_assistantStatus.contextWindow) || Number(usage.context_window) || _ASSISTANT_CONTEXT_WINDOW_DEFAULT;
  const lastPrompt = Number(usage.last_prompt_tokens) || 0;
  if (!usage.reported || lastPrompt <= 0) {
    _assistantContextEl.innerHTML = _assistantContextRingMarkup(0, "—%");
    _assistantContextEl.title = "Context window fill (last request vs configured window)";
  } else {
    const pct = Math.min(100, (lastPrompt / windowSize) * 100);
    _assistantContextEl.innerHTML = _assistantContextRingMarkup(pct, `${Math.round(pct)}%`);
    _assistantContextEl.title = `Context window fill: ${lastPrompt.toLocaleString("en-US")} / ${windowSize.toLocaleString("en-US")} tokens (${Math.round(pct)}%)`;
  }
}

function _updateAssistantAvailability() {
  const configured = !!_assistantStatus.configured;
  _assistantSetupEl.classList.toggle("hidden", configured);
  _assistantInput.disabled = !configured || _assistantBusy;
  // While a reply streams this button becomes Stop, so it stays enabled then.
  _assistantSendBtn.disabled = !configured;
  _assistantSendBtn.classList.toggle("stop", _assistantBusy);
  _assistantSendBtn.setAttribute(
    "aria-label",
    _assistantBusy ? "Stop generating" : "Send message"
  );
  _assistantSendBtn.title = _assistantBusy ? "Stop" : "Send";
  _assistantInput.placeholder = configured
    ? "Enter to send · Shift+Enter for a new line"
    : "Configure a model in Settings first";
  if (configured) {
    const suffix = _assistantStatus.noteBackfill ? " · AI note backfill on" : "";
    _assistantModelLabel.textContent = `${_assistantStatus.model || "Model configured"}${suffix}`;
    _assistantModelLabel.title = _assistantStatus.baseUrl || "";
  } else {
    _assistantModelLabel.textContent = "Not configured";
    _assistantModelLabel.title = "";
  }
  _updateAssistantUsageFooter();
}

async function loadAssistantStatus() {
  try {
    const data = await api("/api/assistant/status");
    _assistantStatus = {
      configured: Boolean(data.configured),
      model: data.model || "",
      baseUrl: data.base_url || "",
      noteBackfill: Boolean(data.note_backfill_enabled),
      contextWindow: Number(data.context_window) || _ASSISTANT_CONTEXT_WINDOW_DEFAULT,
    };
  } catch {
    _assistantStatus = { configured: false, model: "", baseUrl: "", noteBackfill: false, contextWindow: _ASSISTANT_CONTEXT_WINDOW_DEFAULT };
  }
  _updateAssistantAvailability();
}

function toggleAssistantPanel() {
  if (assistantPanel.classList.contains("hidden")) {
    const otherWasOpen = !logsPanel.classList.contains("hidden") || !settingsPanel.classList.contains("hidden");
    _lastFocusedEl = document.activeElement;
    logsPanel.classList.add("hidden");
    settingsPanel.classList.add("hidden");
    stopLogsRefresh();
    assistantPanel.classList.remove("hidden");
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound(otherWasOpen ? "close" : "open", "normal");
    updateSidePanels();
    _renderAssistantMessages();
    if (_assistantSavedScrollTop == null) {
      _assistantMessagesEl.scrollTop = _assistantMessagesEl.scrollHeight;
    } else {
      _assistantMessagesEl.scrollTop = Math.min(
        _assistantSavedScrollTop,
        _assistantMessagesEl.scrollHeight
      );
    }
    _assistantSavedScrollTop = _assistantMessagesEl.scrollTop;
    _updateAssistantJumpLatest();
    loadAssistantStatus();
    if (!_assistantInput.disabled) _assistantInput.focus();
    else assistantPanel.querySelector(".popup-close-btn").focus();
  } else {
    assistantPanel.classList.add("hidden");
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
    updateSidePanels();
  }
}

function openAssistantSettings() {
  const assistantWasOpen = !assistantPanel.classList.contains("hidden");
  if (assistantWasOpen) {
    assistantPanel.classList.add("hidden");
    updateSidePanels();
  }
  if (settingsPanel.classList.contains("hidden")) toggleSettingsPanel();
  if (assistantWasOpen && typeof pulseInterfaceSound === "function") pulseInterfaceSound("close");
  const section = document.getElementById("settings-assistant-section");
  if (section) section.open = true;
  if (section && typeof section.scrollIntoView === "function") {
    section.scrollIntoView({ block: "start" });
  }
  const urlInput = document.getElementById("setting-llm-base-url");
  if (urlInput) urlInput.focus();
}

function _assistantContextLine() {
  // Sent as app-generated state (server appends it to the system prompt), not
  // as part of the assistant's own words - the model tends to parrot anything
  // embedded in its previous replies. Current card states are recomputed from
  // the stored messages every turn.
  const cards = [];
  const rejected = [];
  for (const msg of _assistantMessages.slice(-_ASSISTANT_MAX_HISTORY)) {
    if (msg.role !== "assistant" || !Array.isArray(msg.trace)) continue;
    for (const entry of msg.trace) {
      if (!entry) continue;
      if (entry.proposal) {
        const proposal = entry.proposal;
        let label;
        if (proposal.kind === "link_source") {
          label = `${proposal.artist_name} ${proposal.label}`;
        } else if (proposal.kind === "artist_note") {
          label = `note for ${proposal.artist_name}`;
        } else if (proposal.kind === "dedup_hide") {
          label = `hide ${proposal.hide.source} "${proposal.hide.title}" keep ${proposal.keeper.source} "${proposal.keeper.title}" (${proposal.artist_name})`;
        } else {
          label = proposal.name;
        }
        const state = entry.resolution === "confirmed"
          ? "confirmed"
          : entry.resolution === "dismissed"
            ? (proposal.kind === "dedup_hide" ? "not_duplicate" : "dismissed")
            : "pending";
        cards.push({ label, state });
      } else if (entry.name === "propose_artist_link" && entry.arguments) {
        rejected.push(`${entry.arguments.source || "source"} ${entry.arguments.identifier || ""}`.trim());
      }
    }
  }
  if (!cards.length && !rejected.length) return "";
  const byState = { pending: [], confirmed: [], dismissed: [], not_duplicate: [] };
  for (const card of cards) byState[card.state].push(card.label);
  const bits = [`Pending cards: ${byState.pending.join(", ") || "none"}`];
  if (byState.confirmed.length) bits.push(`Confirmed: ${byState.confirmed.join(", ")}`);
  if (byState.dismissed.length) bits.push(`Dismissed: ${byState.dismissed.join(", ")}`);
  if (byState.not_duplicate.length) {
    bits.push(`Not a duplicate (dismissed; never re-propose): ${byState.not_duplicate.join(", ")}`);
  }
  if (rejected.length) bits.push(`Rejected candidates: ${[...new Set(rejected)].join(", ")}`);
  // Data only: the system prompt already explains how to use this state.
  return `[${bits.join(". ")}.]`.slice(0, 2000);
}

async function _streamAssistantReply(history, onEvent, signal) {
  const resp = await fetch("/api/assistant/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages: history, context: _assistantContextLine(), stream: true }),
    signal,
  });
  if (!resp.ok || !resp.body) {
    throw new Error(`Assistant request failed (${resp.status})`);
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let final = null;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep;
    while ((sep = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      for (const line of chunk.split("\n")) {
        if (!line.startsWith("data: ")) continue;
        let event;
        try {
          event = JSON.parse(line.slice(6));
        } catch {
          continue;
        }
        if (event.type === "reply") {
          final = event;
        } else if (event.type === "error") {
          throw new Error(event.message || "Assistant request failed");
        } else {
          onEvent(event);
        }
      }
    }
  }
  if (!final) throw new Error("Assistant stream ended without a reply");
  return final;
}

async function sendAssistantMessage() {
  if (_assistantBusy) return;
  if (!_assistantStatus.configured) {
    showToast("Configure the AI assistant in Settings first");
    return;
  }
  const text = (_assistantInput.value || "").trim();
  if (!text) return;

  _assistantBusy = true;
  _assistantError = "";
  _assistantLiveTrace = [];
  for (const key of [..._assistantOpenRows]) {
    if (key.startsWith("L:")) _assistantOpenRows.delete(key);
  }
  _saveAssistantOpenRows();
  _assistantLiveRound = 0;
  _assistantAbort = new AbortController();
  _startAssistantBusyTimer();
  _assistantMessages.push({ role: "user", content: text, tools: [] });
  _assistantInput.value = "";
  _saveAssistantMessages();
  _updateAssistantAvailability();
  _renderAssistantMessages({ scrollToLatest: true });

  try {
    const history = _assistantMessages.slice(-_ASSISTANT_MAX_HISTORY).map(m => ({
      role: m.role,
      content: m.content,
    }));
    const data = await _streamAssistantReply(history, event => {
      if (event.type === "round") {
        _assistantLiveRound = Number(event.round) || 0;
      } else if (event.type === "thinking") {
        // One entry per round: the model's chain-of-thought arrives complete
        // when the (non-streaming) call finishes, so never merge these.
        const chars = Number(event.chars) || 0;
        const ms = Number(event.duration_ms) || 0;
        _assistantLiveTrace.push({
          name: "thinking",
          round: Number(event.round) || 0,
          ok: true,
          summary: `${chars} chars in ${(ms / 1000).toFixed(1)}s`,
          thinking: String(event.text || "").slice(0, 6000),
          truncated: event.truncated === true,
          duration_ms: ms,
        });
      } else if (event.type === "tool_start") {
        _assistantLiveTrace.push({
          name: String(event.name || "").slice(0, 40),
          arguments: event.arguments || {},
          ok: true,
          summary: "running…",
        });
      } else if (event.type === "tool_end") {
        const entry = {
          name: String(event.name || "").slice(0, 40),
          arguments: event.arguments || {},
          ok: event.ok !== false,
          summary: String(event.summary || "").slice(0, 200),
          duration_ms: Number(event.duration_ms) || 0,
          result: typeof event.result === "string" ? event.result.slice(0, 2000) : "",
        };
        if (event.proposal && typeof event.proposal === "object") {
          entry.proposal = event.proposal;
        }
        const last = _assistantLiveTrace[_assistantLiveTrace.length - 1];
        if (last && last.name === entry.name && last.name !== "thinking") {
          _assistantLiveTrace[_assistantLiveTrace.length - 1] = entry;
        } else {
          _assistantLiveTrace.push(entry);
        }
      }
      _renderAssistantMessages();
    }, _assistantAbort ? _assistantAbort.signal : undefined);
    if (!data || data.status !== "ok") {
      throw new Error((data && data.message) || "Assistant request failed");
    }
    const toolsUsed = Array.isArray(data.tools_used) ? data.tools_used : [];
    if (data.usage && typeof data.usage === "object") {
      _assistantLastUsage = data.usage;
      _assistantSessionUsage.prompt_tokens += Number(data.usage.prompt_tokens) || 0;
      _assistantSessionUsage.completion_tokens += Number(data.usage.completion_tokens) || 0;
      _assistantSessionUsage.total_tokens += Number(data.usage.total_tokens) || 0;
      _assistantSessionUsage.rounds += Number(data.usage.rounds) || 0;
      _assistantSessionUsage.steps += Number(data.usage.steps) || 0;
      _assistantSessionUsage.tool_cache_hits += Number(data.usage.tool_cache_hits) || 0;
      _assistantSessionUsage.cached_tokens += Number(data.usage.cached_tokens) || 0;
      if (data.usage.cached_reported) _assistantSessionUsage.cached_reported = true;
      _saveAssistantUsage();
      _updateAssistantUsageFooter();
    }
    _assistantMessages.push({
      role: "assistant",
      content: data.reply || "",
      tools: toolsUsed,
      trace: _cleanAssistantTrace(data.trace),
    });
    _trimAssistantMessages();
    _saveAssistantMessages();
    // Background jobs triggered from chat change data the main UI shows.
    if (toolsUsed.some(t => t === "run_note_backfill" || t === "get_note_backfill_status")) {
      if (typeof loadArtists === "function") loadArtists().catch(() => {});
      if (typeof _refreshArtistsCache === "function") _refreshArtistsCache();
    }
    if (toolsUsed.some(t => t === "run_release_check" || t === "get_release_check_status")) {
      // The check may still be running server-side after this turn ends; the
      // watch adopts its results into the last-scan dropdown, badge and feed
      // when it finishes (and does nothing if it already finished).
      if (typeof scheduleBackgroundCheckWatch === "function") scheduleBackgroundCheckWatch();
    }
    if (toolsUsed.some(t => t === "run_ai_dedup" || t === "get_ai_dedup_status" || t === "list_dedup_suggestions")) {
      if (typeof loadAiDedupSuggestions === "function") loadAiDedupSuggestions();
    }
    if (toolsUsed.includes("run_regular_dedup")) {
      if (typeof loadReleases === "function") loadReleases();
      if (typeof loadArtists === "function") loadArtists().catch(() => {});
      if (typeof _refreshArtistsCache === "function") _refreshArtistsCache();
      if (typeof updateUnseenBadge === "function") updateUnseenBadge();
    }
  } catch (err) {
    if (err && err.name === "AbortError") {
      // User pressed Stop: drop the optimistic turn and give the text back.
      _assistantMessages.pop();
      _assistantInput.value = text;
      _assistantError = "";
      _saveAssistantMessages();
      showToast("Stopped");
    } else {
      // Roll back the optimistic user turn so the text can be retried/edited.
      _assistantMessages.pop();
      _assistantInput.value = text;
      _assistantError = (err && err.message) || "Assistant request failed";
      _saveAssistantMessages();
    }
  } finally {
    _assistantBusy = false;
    _assistantAbort = null;
    _assistantLiveTrace = [];
    _assistantLiveRound = 0;
    _stopAssistantBusyTimer();
    _updateAssistantAvailability();
    _renderAssistantMessages();
    if (!_assistantInput.disabled) _assistantInput.focus();
  }
}

function stopAssistantMessage() {
  if (_assistantBusy && _assistantAbort) _assistantAbort.abort();
}

async function _executeAssistantProposal(proposal) {
  if (proposal.kind === "link_source") {
    const data = await api("/api/artists", {
      method: "POST",
      allowError: true,
      json: {
        source: proposal.source,
        id: proposal.identifier,
        name: proposal.artist_name,
        artist_id: proposal.artist_id,
      },
    });
    if (!data) throw new Error("No response from the server");
    if (data.status === "conflict") {
      throw new Error(`Already linked to ${((data.conflicting_artist || {}).name) || "another artist"}`);
    }
    if (data.status === "error") throw new Error(data.message || "Link failed");
    if (data.status === "already_exists") return "Already linked ✓";
    const imported = data.releases_imported;
    return `Linked ${proposal.label}${typeof imported === "number" ? ` · ${imported} release(s) imported` : ""} ✓`;
  }
  if (proposal.kind === "artist_note") {
    const data = await api(`/api/artists/${proposal.artist_id}/disambiguation`, {
      method: "POST",
      allowError: true,
      json: { disambiguation: proposal.note },
    });
    if (!data) throw new Error("No response from the server");
    if (data.status !== "ok") throw new Error(data.message || "Could not save note");
    return `${proposal.previous_note ? "Updated" : "Saved"} note for ${proposal.artist_name} ✓`;
  }
  if (proposal.kind === "add_artist") {
    let created = null;
    let imported = 0;
    const warnings = [];
    for (const source of proposal.sources) {
      let data;
      try {
        data = await api("/api/artists", {
          method: "POST",
          allowError: true,
          json: {
            source: source.source,
            id: source.id,
            name: proposal.name,
            disambiguation: proposal.disambiguation,
          },
        });
      } catch (err) {
        warnings.push(`${source.label}: ${(err && err.message) || "failed"}`);
        continue;
      }
      if (!data) continue;
      if (data.status === "conflict") {
        warnings.push(`${source.label}: already tracked as ${((data.conflicting_artist || {}).name) || "another artist"}`);
        continue;
      }
      if (data.status === "error") {
        warnings.push(`${source.label}: ${data.message || "failed"}`);
        continue;
      }
      if (data.artist) created = data.artist;
      if (typeof data.releases_imported === "number") imported += data.releases_imported;
    }
    if (!created) throw new Error(warnings[0] || "Artist was not added");
    const warningText = warnings.length ? ` · ${warnings.join("; ")}` : "";
    return `Added ${created.name || proposal.name}${imported ? ` · ${imported} release(s) imported` : ""}${warningText} ✓`;
  }
  if (proposal.kind === "dedup_hide") {
    const payload = proposal.suggestion_id
      ? { suggestion_id: proposal.suggestion_id }
      : { release_a_id: proposal.release_a_id, release_b_id: proposal.release_b_id };
    const data = await api("/api/dedup-proposals/confirm", {
      method: "POST",
      allowError: true,
      json: payload,
    });
    if (!data) throw new Error("No response from the server");
    if (data.status !== "ok") throw new Error(data.message || "Could not hide release");
    const hiddenTitle = data.title || proposal.hide.title;
    return `Hidden “${hiddenTitle}” ✓`;
  }
  throw new Error("Unknown proposal");
}

async function _undoAssistantDedupProposal(entry) {
  const proposal = entry.proposal || {};
  // Undo exists only on the dedup-hide card, and only once the user has
  // confirmed or dismissed it; link/add-artist cards are never undoable.
  if (proposal.kind !== "dedup_hide") return;
  if (entry.resolution !== "confirmed" && entry.resolution !== "dismissed") return;
  entry.resolution = "pending";
  entry.resolutionMessage = "";
  _saveAssistantMessages();
  _renderAssistantMessages({ preserveScroll: true });
  const hide = proposal.hide || {};
  const keeper = proposal.keeper || {};
  const payload = proposal.suggestion_id
    ? { suggestion_id: proposal.suggestion_id }
    : {
        release_a_id: proposal.release_a_id || hide.release_id,
        release_b_id: proposal.release_b_id || keeper.release_id,
        release_id: hide.release_id,
      };
  let message = "";
  try {
    const data = await api("/api/dedup-proposals/undo", {
      method: "POST",
      allowError: true,
      json: payload,
    });
    if (!data) throw new Error("No response from the server");
    if (data.status !== "ok") throw new Error(data.message || "Undo failed");
    // Back to a decidable card: Confirm hide / Dismiss again.
    entry.resolution = "";
    entry.resolutionMessage = "";
    message = data.restored
      ? `Restored “${data.title || "release"}” ✓`
      : "Undone ✓";
  } catch (err) {
    entry.resolution = "failed";
    entry.resolutionMessage = String((err && err.message) || "Undo failed")
      .slice(0, 200);
    message = entry.resolutionMessage;
  }
  _saveAssistantMessages();
  _renderAssistantMessages({ preserveScroll: true });
  if (typeof loadAiDedupSuggestions === "function") loadAiDedupSuggestions();
  if (typeof loadArtists === "function") loadArtists();
  if (typeof _refreshArtistsCache === "function") _refreshArtistsCache();
  if (typeof updateUnseenBadge === "function") updateUnseenBadge();
  if (typeof loadReleases === "function") loadReleases();
  showToast(message);
}

// Older chat history recorded "Not a duplicate" only in localStorage. Persist
// those dismissals once so heuristic candidate and AI dedup runs skip them
// too, instead of re-suggesting pairs the user already rejected.
async function _persistDismissedDedupCards() {
  let changed = false;
  for (const msg of _assistantMessages) {
    if (!msg || msg.role !== "assistant" || !Array.isArray(msg.trace)) continue;
    for (const entry of msg.trace) {
      if (!entry || entry.proposal?.kind !== "dedup_hide") continue;
      if (entry.resolution !== "dismissed" || entry.notDuplicatePersisted) continue;
      const proposal = entry.proposal;
      const hide = proposal.hide || {};
      const keeper = proposal.keeper || {};
      const payload = proposal.suggestion_id
        ? { suggestion_id: proposal.suggestion_id }
        : {
            release_a_id: proposal.release_a_id || hide.release_id,
            release_b_id: proposal.release_b_id || keeper.release_id,
          };
      try {
        const data = await api("/api/dedup-proposals/dismiss", {
          method: "POST",
          allowError: true,
          json: payload,
        });
        if (!data || data.status !== "ok") continue;
        entry.notDuplicatePersisted = true;
        entry.resolutionMessage = data.label || data.status_label || "Not a duplicate";
        changed = true;
      } catch {
        /* Retry on the next load; the card stays marked locally. */
      }
    }
  }
  if (changed) _saveAssistantMessages();
}

async function _resolveAssistantProposal(msgIndex, stepIndex, decision) {
  const msg = _assistantMessages[msgIndex];
  const entry = msg && Array.isArray(msg.trace) ? msg.trace[stepIndex] : null;
  if (!entry || !entry.proposal) return;
  if (decision === "undo") {
    _undoAssistantDedupProposal(entry);
    return;
  }
  if (entry.resolution) return;
  if (decision === "dismiss") {
    if (entry.proposal.kind === "dedup_hide") {
      // Persist "Not a duplicate" for both stored AI suggestions and
      // heuristic candidate cards so future candidate/AI runs skip the pair.
      entry.resolution = "pending";
      _renderAssistantMessages({ preserveScroll: true });
      let message = "";
      try {
        const proposal = entry.proposal;
        const hide = proposal.hide || {};
        const keeper = proposal.keeper || {};
        const payload = proposal.suggestion_id
          ? { suggestion_id: proposal.suggestion_id }
          : {
              release_a_id: proposal.release_a_id || hide.release_id,
              release_b_id: proposal.release_b_id || keeper.release_id,
            };
        const data = await api("/api/dedup-proposals/dismiss", {
          method: "POST",
          allowError: true,
          json: payload,
        });
        if (!data) throw new Error("No response from the server");
        if (data.status !== "ok") throw new Error(data.message || "Could not dismiss pair");
        entry.resolution = "dismissed";
        entry.resolutionMessage = data.label || data.status_label || "Not a duplicate";
        entry.notDuplicatePersisted = true;
        message = "Marked as Not a duplicate";
      } catch (err) {
        entry.resolution = "failed";
        entry.resolutionMessage = String((err && err.message) || "Could not dismiss pair")
          .slice(0, 200);
        message = entry.resolutionMessage;
      }
      _saveAssistantMessages();
      _renderAssistantMessages({ preserveScroll: true });
      if (typeof loadAiDedupSuggestions === "function") loadAiDedupSuggestions();
      if (entry.resolution === "dismissed") {
        if (typeof showToast === "function") showToast(message);
      } else if (typeof showToast === "function") {
        showToast(entry.resolutionMessage || "Could not dismiss pair");
      }
      return;
    }
    entry.resolution = "dismissed";
    entry.resolutionMessage = "";
    _saveAssistantMessages();
    _renderAssistantMessages({ preserveScroll: true });
    return;
  }
  entry.resolution = "pending";
  _renderAssistantMessages({ preserveScroll: true });
  let message = "";
  let ok = false;
  try {
    message = await _executeAssistantProposal(entry.proposal);
    ok = true;
    entry.resolution = "confirmed";
  } catch (err) {
    entry.resolution = "failed";
    message = (err && err.message) || "Action failed";
  }
  entry.resolutionMessage = String(message || "").slice(0, 200);
  _saveAssistantMessages();
  _renderAssistantMessages({ preserveScroll: true });
  // A rejected/stale confirm can still change the stored suggestion status.
  if (entry.proposal.kind === "dedup_hide" && typeof loadAiDedupSuggestions === "function") {
    loadAiDedupSuggestions();
  }
  if (!ok) {
    showToast(entry.resolutionMessage || "Action failed");
    return;
  }
  showToast(entry.resolutionMessage);
  if (typeof loadArtists === "function") loadArtists();
  if (typeof _refreshArtistsCache === "function") _refreshArtistsCache();
  if (typeof updateUnseenBadge === "function") updateUnseenBadge();
  if (typeof loadReleases === "function") loadReleases();
}

function exportAssistantChat() {
  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const payload = {
    exported_at: new Date().toISOString(),
    model: _assistantStatus.model || "",
    base_url: _assistantStatus.baseUrl || "",
    messages: _assistantMessages,
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `assistant-chat-${stamp}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  showToast("Chat log downloaded");
}

function clearAssistantChat() {
  if (_assistantBusy) {
    showToast("Wait for the current reply to finish");
    return;
  }
  _assistantMessages = [];
  _assistantError = "";
  _assistantLiveTrace = [];
  _assistantLiveRound = 0;
  _assistantSavedScrollTop = null;
  try {
    localStorage.removeItem(_ASSISTANT_STORAGE_KEY);
  } catch {
    /* ignore */
  }
  // Clearing the conversation also starts a fresh usage session: last-turn
  // and session token/round meters otherwise linger in memory and storage.
  _resetAssistantUsage();
  _renderAssistantMessages();
  showToast("Chat cleared");
  if (!_assistantInput.disabled) _assistantInput.focus();
}

function useAssistantSuggestion(prompt) {
  if (!_assistantStatus.configured) {
    showToast("Configure the AI assistant in Settings first");
    openAssistantSettings();
    return;
  }
  _assistantInput.value = prompt;
  sendAssistantMessage();
}

async function testAssistantConnection() {
  const statusEl = document.getElementById("assistant-test-status");
  const btn = document.querySelector('[data-action="test-assistant-connection"]');
  const baseUrl = (document.getElementById("setting-llm-base-url").value || "").trim();
  const model = (document.getElementById("setting-llm-model").value || "").trim();
  const apiKey = (document.getElementById("setting-llm-api-key").value || "").trim();
  const timeout = normalizeLlmTimeout(document.getElementById("setting-llm-timeout").value);
  const maxTokens = typeof normalizeLlmMaxTokens === "function"
    ? normalizeLlmMaxTokens(document.getElementById("setting-llm-max-tokens").value)
    : undefined;
  const maxTokensToggle = document.getElementById("setting-llm-max-tokens-enabled");
  const maxTokensEnabled = maxTokensToggle ? maxTokensToggle.checked : true;
  if (!baseUrl || !model) {
    statusEl.textContent = "Enter a Base URL and Model first";
    statusEl.className = "settings-status error";
    return;
  }
  statusEl.textContent = "Testing…";
  statusEl.className = "settings-status";
  if (btn) btn.disabled = true;
  try {
    const payload = {
      base_url: baseUrl,
      model,
      timeout,
      max_tokens_enabled: maxTokensEnabled,
    };
    if (maxTokens != null) payload.max_tokens = maxTokens;
    if (apiKey) payload.api_key = apiKey;
    const data = await api("/api/assistant/test", {
      method: "POST",
      json: payload,
    });
    if (!data || data.status !== "ok") {
      throw new Error((data && data.message) || "Connection failed");
    }
    statusEl.textContent = `Connected: ${data.model}`;
    statusEl.className = "settings-status success";
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("success");
    showToast(`AI assistant connected (${data.model})`);
    loadAssistantStatus();
  } catch (err) {
    statusEl.textContent = (err && err.message) || "Connection failed";
    statusEl.className = "settings-status error";
    if (typeof pulseInterfaceSound === "function") pulseInterfaceSound("error");
    showToast("AI connection test failed");
  } finally {
    if (btn) btn.disabled = false;
  }
}

_assistantBtn.addEventListener("click", toggleAssistantPanel);
if (_assistantJumpLatestEl) {
  _assistantJumpLatestEl.addEventListener("click", jumpAssistantToLatest);
}
_assistantMessagesEl.addEventListener("scroll", () => {
  _assistantSavedScrollTop = _assistantMessagesEl.scrollTop;
  _updateAssistantJumpLatest();
}, { passive: true });
window.addEventListener("resize", _updateAssistantJumpLatest);
document.getElementById("assistant-export-btn").addEventListener("click", exportAssistantChat);
function _assistantSyncNoteDraft(input, { save = false } = {}) {
  const msgIndex = parseInt(input.dataset.msg, 10);
  const stepIndex = parseInt(input.dataset.step, 10);
  if (!Number.isFinite(msgIndex) || !Number.isFinite(stepIndex)) return;
  const entry = _assistantMessages[msgIndex] && Array.isArray(_assistantMessages[msgIndex].trace)
    ? _assistantMessages[msgIndex].trace[stepIndex]
    : null;
  if (!entry || !entry.proposal || entry.proposal.kind !== "artist_note") return;
  entry.proposal.note = String(input.value || "").slice(0, 200);
  if (save) _saveAssistantMessages();
}
_assistantMessagesEl.addEventListener("input", e => {
  const input = e.target instanceof Element ? e.target.closest("[data-assistant-note-input]") : null;
  if (input) _assistantSyncNoteDraft(input);
});
_assistantMessagesEl.addEventListener("change", e => {
  const input = e.target instanceof Element ? e.target.closest("[data-assistant-note-input]") : null;
  if (input) _assistantSyncNoteDraft(input, { save: true });
});
_assistantMessagesEl.addEventListener("keydown", e => {
  const input = e.target instanceof Element ? e.target.closest("[data-assistant-note-input]") : null;
  if (!input || e.key !== "Enter" || e.isComposing) return;
  e.preventDefault();
  const card = input.closest(".assistant-proposal");
  const confirmBtn = card && card.querySelector('[data-assistant-proposal="confirm"]');
  if (confirmBtn) confirmBtn.click();
});
_assistantMessagesEl.addEventListener("click", e => {
  const jump = e.target.closest("[data-assistant-view-release]");
  if (jump) {
    if (typeof jumpToFeedReleases !== "function") return;
    // Collapse only when the panel overlays the feed (narrow screens); when
    // it extends beside the page, both stay visible after the jump.
    if (!document.body.classList.contains("side-panel-open")
        && !assistantPanel.classList.contains("hidden")) {
      assistantPanel.classList.add("hidden");
      updateSidePanels();
    }
    jumpToFeedReleases({
      artistId: jump.dataset.artistId || "",
      title: jump.dataset.title || "",
      artistName: jump.dataset.artistName || "",
    });
    return;
  }
  const btn = e.target.closest("[data-assistant-proposal]");
  if (!btn) return;
  const msgIndex = parseInt(btn.dataset.msg, 10);
  const stepIndex = parseInt(btn.dataset.step, 10);
  if (!Number.isFinite(msgIndex) || !Number.isFinite(stepIndex)) return;
  const action = btn.dataset.assistantProposal;
  const decision = action === "confirm" ? "confirm"
    : action === "undo" ? "undo" : "dismiss";
  if (decision === "confirm") {
    const card = btn.closest(".assistant-proposal");
    const noteInput = card ? card.querySelector("[data-assistant-note-input]") : null;
    if (noteInput) {
      const value = String(noteInput.value || "").replace(/\s+/g, " ").trim().slice(0, 200);
      if (!value) {
        showToast("Enter a note first");
        noteInput.focus();
        return;
      }
      const entry = _assistantMessages[msgIndex] && Array.isArray(_assistantMessages[msgIndex].trace)
        ? _assistantMessages[msgIndex].trace[stepIndex]
        : null;
      if (entry && entry.proposal && entry.proposal.kind === "artist_note") {
        if (entry.proposal.previous_note && value === String(entry.proposal.previous_note).trim()) {
          showToast("That is already the current note");
          noteInput.focus();
          return;
        }
        entry.proposal.note = value;
        _saveAssistantMessages();
      }
    }
  }
  _resolveAssistantProposal(msgIndex, stepIndex, decision);
});
// Remember which trace rows are open so re-renders (streaming events,
// proposal resolution) don't collapse them.
_assistantMessagesEl.addEventListener("toggle", e => {
  const row = e.target instanceof Element ? e.target.closest("details.assistant-trace-row") : null;
  if (!row || !row.dataset.rowKey) return;
  if (row.open) _assistantOpenRows.add(row.dataset.rowKey);
  else _assistantOpenRows.delete(row.dataset.rowKey);
  _saveAssistantOpenRows();
}, true);
_assistantForm.addEventListener("submit", e => {
  e.preventDefault();
  sendAssistantMessage();
});
_assistantSendBtn.addEventListener("click", e => {
  if (_assistantBusy) {
    e.preventDefault();
    stopAssistantMessage();
  }
});
_assistantInput.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (!_assistantInput.disabled) _assistantForm.requestSubmit();
  }
});

_assistantMessages = _loadAssistantMessages();
_renderAssistantMessages();
_updateAssistantAvailability();
loadAssistantStatus();
_persistDismissedDedupCards();

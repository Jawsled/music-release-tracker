// --- Calendar subscribe modal ---
// Builds subscription (http + webcal) URLs from the active feed filters, asks
// /api/calendar/info how many releases will be included, and explains skipped
// partial dates plus the reminders currently configured in Settings.
// Parked while CALENDAR_ENABLED (feed.js) is false: entry points are hidden
// and openCalendarModal() is a no-op, so this file is dormant.
const calendarModal = document.getElementById("calendar-modal");
const calendarModalClose = document.getElementById("calendar-modal-close");
const calendarModalSummary = document.getElementById("calendar-modal-summary");
const calendarModalPartial = document.getElementById("calendar-modal-partial");
const calendarSubscribeUrl = document.getElementById("calendar-subscribe-url");
const calendarWebcalUrl = document.getElementById("calendar-webcal-url");
const calendarCopyUrlBtn = document.getElementById("calendar-copy-url-btn");
const calendarCopyWebcalBtn = document.getElementById("calendar-copy-webcal-btn");
const calendarReminderNote = document.getElementById("calendar-reminder-note");
const calendarDownloadLink = document.getElementById("calendar-download-link");

let _calendarReturnFocus = null;
let _calendarInfoSeq = 0;

function _calendarUrls() {
  const params = typeof getCalendarFilterParams === "function"
    ? getCalendarFilterParams()
    : new URLSearchParams();
  const qs = params.toString();
  const path = `/api/calendar.ics${qs ? `?${qs}` : ""}`;
  const absolute = new URL(path, window.location.origin);
  const webcal = `webcal://${absolute.host}${absolute.pathname}${absolute.search}`;
  return { path, absolute: absolute.toString(), webcal, hasFilters: !!qs };
}

function _applyCalendarUrls() {
  const urls = _calendarUrls();
  if (calendarSubscribeUrl) calendarSubscribeUrl.value = urls.absolute;
  if (calendarWebcalUrl) calendarWebcalUrl.value = urls.webcal;
  if (calendarDownloadLink) calendarDownloadLink.href = urls.path;
  return urls;
}

function _renderCalendarInfo(info, urls) {
  const events = Number(info && info.events) || 0;
  const skipped = Number(info && info.skipped_partial) || 0;
  const reminders = Array.isArray(info && info.reminders) ? info.reminders : [];
  const refresh = Number(info && info.refresh_minutes) || 30;
  const scope = urls && urls.hasFilters
    ? " matching the current artist, type, search and source filters"
    : "";

  if (calendarModalSummary) {
    calendarModalSummary.textContent = events > 0
      ? `${events.toLocaleString()} upcoming release${events === 1 ? "" : "s"} with full dates${scope} will be added as all-day events.`
      : `No upcoming releases with full dates${scope} yet.`;
  }

  if (calendarModalPartial) {
    if (skipped > 0) {
      calendarModalPartial.textContent = `${skipped.toLocaleString()} release${skipped === 1 ? "" : "s"} with only a month or year ${skipped === 1 ? "is" : "are"} skipped because ${skipped === 1 ? "it doesn't" : "they don't"} have a full calendar day.`;
      calendarModalPartial.classList.remove("hidden");
    } else {
      calendarModalPartial.textContent = "";
      calendarModalPartial.classList.add("hidden");
    }
  }

  if (calendarReminderNote) {
    const parts = [];
    if (reminders.includes("day_before")) parts.push("09:00 the day before");
    if (reminders.includes("release_day")) parts.push("09:00 on release day");
    const refreshText = `Subscribed calendars refresh about every ${refresh} minutes.`;
    calendarReminderNote.textContent = parts.length
      ? `Reminders in the feed: ${parts.join(" and ")}. ${refreshText} Change reminders in Settings → Calendar.`
      : `No reminders included. ${refreshText} Add day-before or release-day reminders in Settings → Calendar.`;
  }
}

async function _loadCalendarInfo(urls) {
  const seq = ++_calendarInfoSeq;
  const params = typeof getCalendarFilterParams === "function"
    ? getCalendarFilterParams()
    : new URLSearchParams();
  const qs = params.toString();
  try {
    const info = await api(`/api/calendar/info${qs ? `?${qs}` : ""}`);
    if (seq !== _calendarInfoSeq || !calendarModal || calendarModal.classList.contains("hidden")) return;
    _renderCalendarInfo(info, urls);
  } catch {
    if (seq !== _calendarInfoSeq) return;
    if (calendarModalSummary) {
      calendarModalSummary.textContent = "Couldn't load calendar details. The links below still work.";
    }
    if (calendarModalPartial) {
      calendarModalPartial.textContent = "";
      calendarModalPartial.classList.add("hidden");
    }
    if (calendarReminderNote) calendarReminderNote.textContent = "";
  }
}

function openCalendarModal(trigger) {
  if (!CALENDAR_ENABLED) return;
  if (!calendarModal) return;
  _calendarReturnFocus = trigger || document.activeElement;
  const urls = _applyCalendarUrls();
  calendarModal.classList.remove("hidden");
  if (calendarModalSummary) calendarModalSummary.textContent = "Loading upcoming releases…";
  if (calendarModalPartial) {
    calendarModalPartial.textContent = "";
    calendarModalPartial.classList.add("hidden");
  }
  if (calendarReminderNote) calendarReminderNote.textContent = "";
  if (calendarSubscribeUrl) {
    calendarSubscribeUrl.focus();
    calendarSubscribeUrl.select();
  }
  _loadCalendarInfo(urls);
}

function closeCalendarModal() {
  if (!calendarModal || calendarModal.classList.contains("hidden")) return;
  _calendarInfoSeq++;
  calendarModal.classList.add("hidden");
  if (_calendarReturnFocus && _calendarReturnFocus.isConnected) {
    _calendarReturnFocus.focus();
  }
  _calendarReturnFocus = null;
}

function _selectCalendarInput(input) {
  if (!input) return;
  input.focus();
  input.select();
  try { input.setSelectionRange(0, input.value.length); } catch { /* ignore */ }
}

async function _copyCalendarField(input, btn) {
  if (!input || !btn) return;
  const text = input.value;
  let copied = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      copied = true;
    }
  } catch {
    copied = false;
  }
  if (!copied) {
    try {
      _selectCalendarInput(input);
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
  }
  if (copied) {
    if (!btn.dataset.label) btn.dataset.label = btn.textContent;
    btn.textContent = "Copied ✓";
    clearTimeout(btn._copyTimer);
    btn._copyTimer = setTimeout(() => {
      btn.textContent = btn.dataset.label || "Copy";
    }, 1500);
    showToast("Calendar URL copied");
  } else {
    _selectCalendarInput(input);
    showToast("Couldn't copy — URL selected, press Ctrl+C");
  }
}

if (CALENDAR_ENABLED && calendarCopyUrlBtn) {
  calendarCopyUrlBtn.addEventListener("click", () => _copyCalendarField(calendarSubscribeUrl, calendarCopyUrlBtn));
}
if (CALENDAR_ENABLED && calendarCopyWebcalBtn) {
  calendarCopyWebcalBtn.addEventListener("click", () => _copyCalendarField(calendarWebcalUrl, calendarCopyWebcalBtn));
}
if (CALENDAR_ENABLED && calendarModalClose) {
  calendarModalClose.addEventListener("click", closeCalendarModal);
}
if (CALENDAR_ENABLED && calendarModal) {
  calendarModal.addEventListener("click", e => {
    if (e.target === calendarModal) closeCalendarModal();
  });
}
if (CALENDAR_ENABLED) document.addEventListener("keydown", e => {
  if (e.key === "Escape" && calendarModal && !calendarModal.classList.contains("hidden")) {
    closeCalendarModal();
  }
});

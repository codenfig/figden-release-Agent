const $ = id => document.getElementById(id);
const fields = ["title", "date", "source", "language", "rights", "mood"];
const storeKey = "figden-drafts-v1";
const labels = {
  draft: "Draft", imported: "Imported · Needs review", ready: "Ready for review", sending: "Check Ditto",
  submitted: "Submitted", sent_to_stores: "Sent to stores", live: "Live", rejected: "Rejected",
};
const writeHeaders = { "X-Figden-Action": "dashboard" };
let drafts = JSON.parse(localStorage.getItem(storeKey) || "[]");
let releases = [];
let selected = null;
let view = "releases";
let step = "details";
let audioUrl;

function save() {
  localStorage.setItem(storeKey, JSON.stringify(drafts));
}

function render() {
  $("settings").hidden = view !== "settings";
  $("workspace").hidden = view === "settings";
  $("workspace").classList.toggle("cover-only", view === "cover");
  $("release-panel").hidden = view === "cover";
  $("page-title").textContent = view === "settings" ? "Settings" : view === "cover" ? "Cover art" : "Releases";
  document.querySelectorAll("[data-view]").forEach(button => {
    button.setAttribute("aria-current", button.dataset.view === view ? "page" : "false");
  });

  document.body.classList.toggle("review-mode", view === "releases" && step === "review" && Boolean(selected));
  if (view === "releases" && step === "review" && selected) $("page-title").textContent = "Review release";
  $("queue").replaceChildren();
  for (const release of [...drafts, ...releases]) {
    const button = document.createElement("button");
    const state = document.createElement("span");
    button.type = "button";
    button.className = "release";
    button.setAttribute("aria-pressed", String(release === selected));
    state.className = "state";
    state.textContent = [labels[release.state] || release.state, release.release_date].filter(Boolean).join(" · ");
    const title = document.createElement("span");
    title.textContent = release.title || "New single";
    button.append(title, state);
    button.addEventListener("click", () => select(release));
    $("queue").append(button);
  }
  $("editor").hidden = !selected;
  $("empty").hidden = Boolean(selected);
  const draft = selected?.state === "draft";
  const imported = selected?.state === "imported";
  $("art-controls").hidden = !draft || (view === "releases" && step === "review");
  $("pick").hidden = !draft;
  $("art-empty").hidden = draft;
  $("replace-art").hidden = !selected?.cover;
  if (!selected) return;

  for (const button of document.querySelectorAll("[data-step]")) {
    const name = button.dataset.step;
    button.disabled = !draft && ["details", "files"].includes(name);
    button.setAttribute("aria-current", name === step ? "step" : "false");
    $(name).hidden = name !== step;
  }
  $("next").hidden = step === "ditto" || step === "review";
  $("back").hidden = step !== "review";
  $("review-ditto").hidden = step !== "review";
  $("next").textContent = step === "review" ? "Continue to Ditto" : "Review release";
  $("receipt").textContent = draft
    ? "This local draft needs to be imported and validated with the release CLI before submission."
    : imported
      ? "Prepare the track manifest and run queue validation before submitting."
      : [labels[selected.state], selected.ref].filter(Boolean).join(" · ");
  const checks = draft ? [
    ["Audio", audioUrl ? "Preview selected" : "To select"],
    ["Kiswahili lyrics", selected.language?.trim() ? "Notes added" : "To review"],
    ["Distribution rights", selected.rights?.trim() ? "Notes added" : "To review"],
    ["Duplicate check", "Run queue validation"],
  ] : imported ? [
    ["Audio", "Downloaded from AIMusic.so"],
    ["Kiswahili lyrics", "To review"],
    ["Distribution rights", "To review"],
    ["Duplicate check", "Run queue validation"],
  ] : ["Audio", "Kiswahili lyrics", "Distribution rights", "Duplicate check"].map(name => [name, "Passed at queue entry"]);
  const shapes = [
    '<path d="M3 10v4m4-7v10m5-14v18m5-14v10m4-7v4"/>',
    '<rect x="4" y="3" width="16" height="18" rx="1"/><path d="M8 8h8m-8 4h8m-8 4h8"/>',
    '<path d="M12 2c3 3 7 3 10 3 0 9-3 14-10 17C5 19 2 14 2 5c3 0 7 0 10-3zM8 12l3 3 5-6"/>',
    '<circle cx="10" cy="10" r="7"/><path d="m15 15 7 7"/>',
  ];
  $("checklist").replaceChildren(...checks.map(([name, value], index) => {
    const row = document.createElement("li");
    const badge = document.createElement("span");
    badge.className = "state";
    badge.textContent = value;
    if (!draft && !imported) {
      badge.classList.add("passed");
      badge.title = value;
      badge.setAttribute("aria-label", value);
      badge.textContent = "✓";
    }
    const icon = document.createElement("span");
    icon.className = "check-icon";
    icon.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round">${shapes[index]}</svg>`;
    row.append(icon, name, badge);
    return row;
  }));

  const cover = draft && selected.cover;
  $("art").hidden = !cover;
  $("art-placeholder").hidden = Boolean(cover);
  $("download").hidden = !cover;
  if (cover) {
    $("art").src = cover;
    $("download").href = cover;
  }
}

function select(release) {
  if (audioUrl) URL.revokeObjectURL(audioUrl);
  audioUrl = undefined;
  $("audio").value = "";
  $("player").removeAttribute("src");
  $("player").hidden = true;
  $("art-status").textContent = "";
  selected = release;
  step = release.state === "draft" ? "details" : "review";
  for (const field of fields) $(field).value = release[field] || "";
  render();
}

async function loadQueue() {
  $("refresh").disabled = true;
  try {
    const response = await fetch("/api/releases");
    if (!response.ok) throw new Error();
    const previous = selected;
    releases = await response.json();
    if (previous?.state !== "draft") {
      const match = releases.find(release => release.source_id === previous?.source_id);
      if (match) selected = match;
      else if (drafts.length || releases.length) select(drafts[0] || releases[0]);
      else selected = null;
    }
    $("status").textContent = "";
    render();
  } catch {
    $("status").textContent = "Couldn’t load the release queue. Try refreshing.";
  } finally {
    $("refresh").disabled = false;
  }
}

async function artwork(file) {
  const draft = selected;
  if (draft?.state !== "draft") return;
  if (!file && !draft.title?.trim()) {
    $("art-status").textContent = "Enter the song title before creating a cover.";
    return;
  }
  $("generate").disabled = $("pick").disabled = true;
  $("art-status").textContent = file ? "Preparing JPEG…" : "Generating cover…";
  try {
    const contentType = file ? "application/octet-stream" : "application/json";
    const result = await fetch(`/api/cover?id=${draft.id}`, {
      method: "POST",
      headers: { ...writeHeaders, "Content-Type": contentType },
      body: file || JSON.stringify({ title: draft.title, mood: draft.mood || "Artwork inspired by the song title" }),
    });
    if (!result.ok) throw new Error(await result.text().then(text => result.status === 422 ? text : "Couldn’t prepare the cover."));
    draft.cover = `/api/cover/${draft.id}?v=${Date.now()}`;
    save();
    if (selected === draft) $("art-status").textContent = "3000 × 3000 JPEG ready. Check the artwork before submitting.";
    render();
  } catch (error) {
    $("art-status").textContent = error.message;
  } finally {
    $("generate").disabled = $("pick").disabled = false;
  }
}

$("new").addEventListener("click", () => {
  const draft = { id: crypto.randomUUID(), state: "draft" };
  drafts.unshift(draft);
  save();
  view = "releases";
  select(draft);
  $("title").focus();
});
for (const field of fields) $(field).addEventListener("input", event => {
  if (selected?.state !== "draft") return;
  selected[field] = event.target.value;
  save();
  if (field === "title") render();
});
for (const button of document.querySelectorAll("[data-step]")) button.addEventListener("click", () => {
  step = button.dataset.step;
  render();
});
for (const button of document.querySelectorAll("[data-view]")) button.addEventListener("click", () => {
  view = button.dataset.view;
  render();
});
$("next").addEventListener("click", () => {
  step = step === "review" ? "ditto" : "review";
  render();
});
$("audio").addEventListener("change", event => {
  if (audioUrl) URL.revokeObjectURL(audioUrl);
  const file = event.target.files[0];
  audioUrl = file ? URL.createObjectURL(file) : undefined;
  if (audioUrl) $("player").src = audioUrl;
  else $("player").removeAttribute("src");
  $("player").hidden = !audioUrl;
});
$("back").addEventListener("click", () => {
  if (selected?.state === "draft") step = "files";
  else {
    selected = null;
    step = "details";
    $("art").hidden = true;
    $("art-placeholder").hidden = false;
    $("download").hidden = true;
  }
  render();
});
$("review-ditto").addEventListener("click", () => {
  step = "ditto";
  render();
});
$("replace-art").addEventListener("click", () => $("art-file").click());
$("pick").addEventListener("click", () => $("art-file").click());
$("art-file").addEventListener("change", event => {
  if (event.target.files[0]) artwork(event.target.files[0]);
  event.target.value = "";
});
$("generate").addEventListener("click", () => artwork());
$("connect").addEventListener("click", async () => {
  $("connect").disabled = true;
  try {
    const response = await fetch("/api/connect", { method: "POST", headers: writeHeaders });
    if (response.status === 409) $("connection-status").textContent = "The connection browser is already open.";
    else if (response.ok) $("connection-status").textContent = "Sign in in the Figden browser, then close it.";
    else throw new Error();
  } catch {
    $("connection-status").textContent = "Couldn’t start the browser. Run python agent.py connect in Terminal.";
  } finally {
    $("connect").disabled = false;
  }
});
$("refresh").addEventListener("click", loadQueue);
render();
loadQueue();

$("import-open").addEventListener("click", () => {
  $("import-form").hidden = !$("import-form").hidden;
  if (!$("import-form").hidden) $("import-title").focus();
});
$("import-form").addEventListener("submit", async event => {
  event.preventDefault();
  $("import-start").disabled = true;
  try {
    const response = await fetch("/api/import-liked", {
      method: "POST",
      headers: { ...writeHeaders, "Content-Type": "application/json" },
      body: JSON.stringify({ title: $("import-title").value.trim() }),
    });
    if (response.status === 409) throw new Error("Close the other Figden browser window and try again.");
    if (!response.ok) throw new Error("Couldn’t start the import.");
    $("import-status").textContent = "Searching Liked Songs and downloading matching versions…";
    for (;;) {
      await new Promise(resolve => setTimeout(resolve, 1500));
      const update = await fetch("/api/import-status");
      if (!update.ok) throw new Error("Couldn’t check the import. Refresh the queue after downloading.");
      const { state, imported = 0, duplicates = 0 } = await update.json();
      if (state === "waiting") continue;
      await loadQueue();
      const result = `${imported} imported · ${duplicates} already imported`;
      $("import-status").textContent = state !== "done"
        ? `${result}. Some steps failed. Check .figden/import-liked.log.`
        : imported || duplicates ? result : "No matching title found in the Liked Songs pages checked.";
      break;
    }
  } catch (error) {
    $("import-status").textContent = error.message;
  } finally {
    $("import-start").disabled = false;
  }
});

const queue = document.querySelector("#queue");
const status = document.querySelector("#status");
const refresh = document.querySelector("#refresh");
let selected = null;

const labels = {
  ready: "Ready for review",
  sending: "Check Ditto draft or receipt",
  submitted: "Submitted",
  sent_to_stores: "Sent to stores",
  live: "Live",
  rejected: "Rejected",
};

function showRelease(release, button) {
  selected = release.source_id;
  for (const row of queue.children) row.setAttribute("aria-pressed", String(row === button));
  document.querySelector("#selection").textContent = release.title;
  document.querySelector("#release-state").textContent = labels[release.state] ?? release.state;
  document.querySelector("#release-date").textContent = release.release_date || "Not set";
  document.querySelector("#release-ref").textContent = release.ref || "Pending";
  document.querySelector("#details").hidden = false;
}

async function loadQueue() {
  refresh.disabled = true;
  status.textContent = "Loading releases…";
  try {
    const response = await fetch("/api/releases");
    if (!response.ok) throw new Error("Queue request failed");
    const releases = await response.json();
    queue.replaceChildren();
    status.textContent = releases.length ? "" : "No releases in the local queue. Run the agent’s scan command to add one.";
    document.querySelector("#selection").textContent = "Select a release from the queue.";
    document.querySelector("#details").hidden = true;
    for (const release of releases) {
      const button = document.createElement("button");
      button.className = "release";
      button.type = "button";
      button.setAttribute("aria-pressed", "false");
      const title = document.createElement("span");
      title.textContent = release.title;
      const state = document.createElement("span");
      state.className = "state";
      state.textContent = labels[release.state] ?? release.state;
      button.append(title, state);
      button.addEventListener("click", () => showRelease(release, button));
      queue.append(button);
      if (selected === release.source_id) showRelease(release, button);
    }
    if (releases.length && !releases.some(release => release.source_id === selected)) {
      showRelease(releases[0], queue.firstElementChild);
    }
  } catch {
    status.textContent = "Couldn’t load the release queue. Check the dashboard server and try again.";
  } finally {
    refresh.disabled = false;
  }
}

refresh.addEventListener("click", loadQueue);
loadQueue();

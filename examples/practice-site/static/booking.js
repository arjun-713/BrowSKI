"use strict";

// Opens the upload area when the server says so, and handles choosing or dropping the file.
// Sending is an ordinary form post, so the server always decides.

const MAX_BYTES = 10 * 1024 * 1024;
const TICK_MS = 500;
const RETRY_MS = 2000;
const form = document.getElementById("return-form");
if (form) startReturn();

function startReturn() {
  const closed = document.getElementById("closed");
  const clock = document.getElementById("countdown");
  const tide = document.getElementById("tide");
  const status = document.getElementById("return-status");
  const problem = document.getElementById("problem");
  const drop = document.getElementById("drop");
  const input = document.getElementById("invoice");
  const send = document.getElementById("send");
  const delay = Number(closed.dataset.delay);
  let opensAt = Date.now() + Number(closed.dataset.opensIn);
  let open = !form.hidden;
  let asking = false;
  let offline = false;
  let retryAt = 0;
  let sending = false;
  let timer = 0;

  function tick() {
    if (open) return;
    const left = Math.max(0, opensAt - Date.now());
    const seconds = Math.ceil(left / 1000);
    clock.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    tide.style.setProperty("--rise", delay > 0 ? Math.max(0, 1 - left / delay) : 1);
    if (left === 0 && Date.now() >= retryAt) askServer();
  }

  // The server's clock counts, so ask it before opening and after the tab was asleep.
  async function askServer() {
    if (asking || open) return;
    asking = true;
    try {
      const reply = await fetch(`${location.pathname}/status`, {
        cache: "no-store",
      });
      if (!reply.ok) throw new Error(`Status ${reply.status}`);
      const answer = await reply.json();
      if (answer.received) location.reload();
      else if (answer.open) openUpload();
      else opensAt = Date.now() + answer.opensInMs;
      if (offline && !open) showProblem("");
      offline = false;
    } catch {
      offline = true;
      retryAt = Date.now() + RETRY_MS;
      showProblem("We cannot reach the site right now. Trying again.");
    } finally {
      asking = false;
    }
  }

  function openUpload() {
    open = true;
    clearInterval(timer);
    tide.style.setProperty("--rise", 1);
    showProblem("");
    closed.hidden = true;
    form.hidden = false;
    input.disabled = false;
    send.disabled = false;
    status.textContent = "The upload is open. You can return your invoice now.";
    showFile();
  }

  function showProblem(text) {
    problem.textContent = text;
    problem.hidden = !text;
  }

  function showFile() {
    const file = input.files[0];
    document.getElementById("drop-empty").hidden = Boolean(file);
    document.getElementById("file").hidden = !file;
    document.getElementById("invoice-label").textContent = file
      ? "Choose a different PDF"
      : "Choose a PDF";
    send.hidden = !file;
    if (!file) return;
    document.getElementById("file-name").textContent = file.name;
    document.getElementById("file-size").textContent = readableSize(file.size);
  }

  function checkFile() {
    const file = input.files[0];
    let text = "";
    if (file && file.size > MAX_BYTES) {
      text = "That file is larger than 10 MB. Choose a smaller PDF.";
    } else if (file && file.type !== "application/pdf" && !/\.pdf$/i.test(file.name)) {
      text = `${file.name} is not a PDF. Choose the PDF you downloaded from this page.`;
    }
    if (text) input.value = "";
    showProblem(text);
    showFile();
  }

  input.addEventListener("change", checkFile);

  document.getElementById("remove").addEventListener("click", () => {
    input.value = "";
    checkFile();
    input.focus();
  });

  // A file dropped beside the area would otherwise replace the page.
  for (const type of ["dragover", "drop"]) {
    window.addEventListener(type, (event) => event.preventDefault());
  }
  window.addEventListener("drop", () => {
    if (!open)
      showProblem("The upload is not open yet. Drop your invoice when the time is up.");
  });

  let depth = 0;
  drop.addEventListener("dragenter", () => {
    depth += 1;
    drop.classList.add("over");
  });
  drop.addEventListener("dragleave", () => {
    depth -= 1;
    if (depth <= 0) endDrag();
  });
  drop.addEventListener("dragover", (event) => {
    event.dataTransfer.dropEffect = "copy";
  });
  drop.addEventListener("drop", (event) => {
    endDrag();
    const files = event.dataTransfer.files;
    if (files.length > 1) {
      showProblem("Drop one file: your invoice PDF.");
    } else if (files.length === 1) {
      input.files = files;
      checkFile();
    }
  });
  function endDrag() {
    depth = 0;
    drop.classList.remove("over");
  }

  form.addEventListener("submit", (event) => {
    if (sending || !input.files.length) {
      event.preventDefault();
      return;
    }
    sending = true;
    send.setAttribute("aria-disabled", "true");
    send.textContent = "Uploading…";
  });

  if (open) {
    showFile();
  } else {
    timer = setInterval(tick, TICK_MS);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) askServer();
    });
    tick();
  }
}

function readableSize(bytes) {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

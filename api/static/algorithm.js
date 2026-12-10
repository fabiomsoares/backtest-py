"use strict";

const sourceInput = document.querySelector("#source");
const message = document.querySelector("#editor-message");
const version = document.querySelector("#version");
const identifier = new URLSearchParams(location.search).get("setup_id");

async function request(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) {
    if (response.status === 401) location.assign("/");
    throw new Error(body.detail || "Request failed");
  }
  return body;
}

function showMessage(text, failed = false) {
  message.textContent = text;
  message.classList.toggle("error", failed);
}

async function loadSource() {
  if (!identifier) {
    showMessage("Open this page from a saved setup to edit its algorithm.", true);
    return;
  }
  try {
    const record = await request(`/api/setups/${encodeURIComponent(identifier)}`);
    const algorithm = await request(`/api/setups/${encodeURIComponent(identifier)}/algorithm`);
    document.querySelector("#page-title").textContent = `${record.setup.name} · Algorithm`;
    version.textContent = `Version ${algorithm.version}`;
    sourceInput.value = algorithm.source;
  } catch (error) {
    showMessage(`Unable to load algorithm: ${error.message}`, true);
  }
}

document.querySelector("#validate").addEventListener("click", async () => {
  try {
    const result = await request("/api/algorithms/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: sourceInput.value }),
    });
    showMessage(`Valid. Actions used: ${result.actions.join(", ") || "none"}.`);
  } catch (error) {
    showMessage(`Invalid algorithm: ${error.message}`, true);
  }
});

document.querySelector("#save").addEventListener("click", async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const result = await request(
      `/api/setups/${encodeURIComponent(identifier)}/algorithm`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: sourceInput.value }),
      }
    );
    version.textContent = `Version ${result.version}`;
    showMessage(`Saved version ${result.version}.`);
  } catch (error) {
    showMessage(`Unable to save algorithm: ${error.message}`, true);
  } finally {
    button.disabled = false;
  }
});

loadSource();

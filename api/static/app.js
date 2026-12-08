"use strict";

const loginPane = document.querySelector("#login-pane");
const workspace = document.querySelector("#workspace");
const loginForm = document.querySelector("#login-form");
const loginMessage = document.querySelector("#login-message");
const form = document.querySelector("#setup-form");
const message = document.querySelector("#form-message");
const setupList = document.querySelector("#setups");
const resultList = document.querySelector("#results");
const algorithmSelect = form.elements.algorithm;
const sourceSelect = form.elements.source_kind;
const moreResults = document.querySelector("#more-results");
let catalog = [];
let uploadedFile = null;
let uploadedId = null;
let resultOffset = 0;

function showLogin() {
  workspace.hidden = true;
  loginPane.hidden = false;
  setupList.replaceChildren();
  resultList.replaceChildren();
  catalog = [];
  uploadedFile = null;
  uploadedId = null;
}

async function request(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/auth/login") showLogin();
    const detail = Array.isArray(body.detail)
      ? body.detail.map(item => item.msg).join("; ")
      : body.detail;
    throw new Error(detail || "Request failed");
  }
  return body;
}

async function showWorkspace() {
  loginPane.hidden = true;
  workspace.hidden = false;
  loginMessage.textContent = "";
  resultOffset = 0;
  await Promise.all([loadAlgorithms(), loadSetups(), loadResults(true)]);
}

function renderParameters() {
  const current = catalog.find(item => item.id === algorithmSelect.value);
  const container = document.querySelector("#parameters");
  container.replaceChildren();
  if (!current) return;
  const schema = current.parameters;
  for (const [name, property] of Object.entries(schema.properties)) {
    const label = document.createElement("label");
    label.textContent = property.title || name.replaceAll("_", " ");
    const input = document.createElement("input");
    input.name = `parameter_${name}`;
    input.dataset.parameter = name;
    const choices = property.anyOf || [property];
    if (choices.some(choice => choice.format === "time")) {
      input.type = "time";
      input.step = "1";
    } else if (choices.some(choice => choice.type === "integer" || choice.type === "number")) {
      input.type = "number";
      input.step = choices.some(choice => choice.type === "integer") ? "1" : "any";
      if (property.minimum !== undefined) input.min = String(property.minimum);
    } else {
      input.type = "text";
    }
    if (property.default !== undefined && property.default !== null) input.value = String(property.default);
    input.required = (schema.required || []).includes(name);
    label.append(input);
    container.append(label);
  }
}

async function loadAlgorithms() {
  const container = document.querySelector("#algorithm");
  try {
    catalog = await request("/api/algorithms");
    container.replaceChildren();
    algorithmSelect.replaceChildren();
    for (const algorithm of catalog) {
      const item = document.createElement("p");
      item.textContent = `${algorithm.name} — ${algorithm.status}`;
      container.append(item);
      const option = document.createElement("option");
      option.value = algorithm.id;
      option.textContent = `${algorithm.name} (${algorithm.status})`;
      algorithmSelect.append(option);
    }
    renderParameters();
  } catch (error) {
    container.textContent = `Unable to load algorithms: ${error.message}`;
    container.classList.add("error");
  }
}

async function loadSetups() {
  try {
    const setups = await request("/api/setups");
    setupList.replaceChildren();
    if (!setups.length) {
      setupList.textContent = "No saved setups yet.";
      return;
    }
    for (const record of setups) {
      const card = document.createElement("details");
      card.className = "setup";
      const name = document.createElement("summary");
      name.textContent = record.setup.name;
      const detail = document.createElement("pre");
      detail.textContent = JSON.stringify(record.setup, null, 2);
      card.append(name, detail);
      setupList.append(card);
    }
  } catch (error) {
    setupList.textContent = `Unable to load setups: ${error.message}`;
    setupList.classList.add("error");
  }
}

async function loadResults(reset) {
  if (reset) {
    resultOffset = 0;
    resultList.replaceChildren();
  }
  moreResults.disabled = true;
  try {
    const page = await request(`/api/results?limit=50&offset=${resultOffset}`);
    if (!page.results.length && resultOffset === 0) resultList.textContent = "No saved results yet.";
    for (const result of page.results) {
      const card = document.createElement("details");
      card.className = "setup";
      const title = document.createElement("summary");
      title.textContent = `${result.completed_at} · Payoff: ${result.payoff}`;
      const detail = document.createElement("pre");
      detail.textContent = JSON.stringify(result.metrics, null, 2);
      const view = document.createElement("button");
      view.type = "button";
      view.textContent = "Load full result";
      view.addEventListener("click", async () => {
        view.disabled = true;
        try {
          detail.textContent = JSON.stringify(await request(`/api/results/${encodeURIComponent(result.id)}`), null, 2);
        } catch (error) {
          detail.textContent = `Unable to load result: ${error.message}`;
          view.disabled = false;
        }
      });
      card.append(title, detail, view);
      resultList.append(card);
    }
    resultOffset += page.results.length;
    moreResults.hidden = !page.has_more;
  } catch (error) {
    const problem = document.createElement("p");
    problem.className = "error";
    problem.textContent = `Unable to load results: ${error.message}`;
    resultList.append(problem);
  } finally {
    moreResults.disabled = false;
  }
}

function updateSource() {
  const isUpload = sourceSelect.value === "upload";
  document.querySelector("#url-field").hidden = isUpload;
  document.querySelector("#upload-field").hidden = !isUpload;
  form.elements.source_url.disabled = isUpload;
  form.elements.source_url.required = !isUpload;
  form.elements.source_file.disabled = !isUpload;
  form.elements.source_file.required = isUpload;
}

loginForm.addEventListener("submit", async event => {
  event.preventDefault();
  const button = loginForm.querySelector('button[type="submit"]');
  button.disabled = true;
  loginMessage.textContent = "Signing in…";
  try {
    await request("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: loginForm.elements.password.value }),
    });
    await showWorkspace();
  } catch (error) {
    loginMessage.textContent = `Unable to sign in: ${error.message}`;
    loginMessage.classList.add("error");
  } finally {
    loginForm.elements.password.value = "";
    button.disabled = false;
  }
});

document.querySelector("#logout").addEventListener("click", async () => {
  try {
    await request("/api/auth/logout", { method: "POST" });
    showLogin();
  } catch (error) {
    message.textContent = `Unable to sign out: ${error.message}`;
    message.classList.add("error");
  }
});

algorithmSelect.addEventListener("change", renderParameters);
sourceSelect.addEventListener("change", updateSource);
form.elements.source_file.addEventListener("change", () => { uploadedFile = null; uploadedId = null; });
moreResults.addEventListener("click", () => loadResults(false));

form.addEventListener("submit", async event => {
  event.preventDefault();
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  message.textContent = "Saving…";
  message.classList.remove("error");
  try {
    const setup = Object.fromEntries(new FormData(form).entries());
    setup.parameters = {};
    for (const input of document.querySelectorAll("#parameters input")) {
      if (input.value !== "") setup.parameters[input.dataset.parameter] = input.value;
      delete setup[input.name];
    }
    if (sourceSelect.value === "upload") {
      const file = form.elements.source_file.files[0];
      if (file !== uploadedFile) {
        const upload = await request("/api/uploads", {
          method: "POST",
          headers: { "Content-Type": "application/octet-stream" },
          body: file,
        });
        uploadedFile = file;
        uploadedId = upload.upload_id;
      }
      setup.source = { kind: "upload", upload_id: uploadedId };
    } else {
      setup.source = { kind: "url", url: setup.source_url };
    }
    delete setup.source_url;
    delete setup.source_file;
    delete setup.source_kind;
    await request("/api/setups", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(setup),
    });
    message.textContent = "Setup saved locally. Execution is not available yet.";
    await loadSetups();
  } catch (error) {
    message.classList.add("error");
    message.textContent = `Unable to save: ${error.message}`;
  } finally {
    button.disabled = false;
  }
});

updateSource();
request("/api/auth/session").then(showWorkspace).catch(error => {
  showLogin();
  if (error.message !== "Authentication required") {
    loginMessage.textContent = `Unable to contact the workspace: ${error.message}`;
    loginMessage.classList.add("error");
  }
});

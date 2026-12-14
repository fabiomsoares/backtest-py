"use strict";

const loginPane = document.querySelector("#login-pane");
const workspace = document.querySelector("#workspace");
const loginForm = document.querySelector("#login-form");
const loginMessage = document.querySelector("#login-message");
const form = document.querySelector("#setup-form");
const message = document.querySelector("#form-message");
const setupList = document.querySelector("#setups");
const resultList = document.querySelector("#results");
const runList = document.querySelector("#runs");
const optimizationForm = document.querySelector("#optimization-form");
const optimizationMessage = document.querySelector("#optimization-message");
const optimizationList = document.querySelector("#optimizations");
const rulesForm = document.querySelector("#rules-form");
const rulesMessage = document.querySelector("#rules-message");
const rulesList = document.querySelector("#trading-rules");
const algorithmSelect = form.elements.algorithm;
const sourceSelect = form.elements.source_kind;
const moreResults = document.querySelector("#more-results");
const moreRuns = document.querySelector("#more-runs");
const algorithmPseudocode = {
  "simple-moving-average": `For each completed bar:
  Add the close price to the price history.
  Once enough closes are available, calculate the fast and slow moving averages.
  If the fast average crosses above the slow average and no position is open:
    Open a long position.
  If the fast average crosses below the slow average and a position is open:
    Close the position.`,
  "two-candle-limit": `For each bar:
  If fewer than two bars are available, or a matching order/position is active:
    Do nothing.
  If the last two bars both closed above their opens:
    Set direction to long.
  Else if both bars closed below their opens:
    Set direction to short.
  Else:
    Do nothing.
  Place a limit order offset from the current close in the pullback direction.
  Attach the configured stop-loss, take-profit, and expiry.`,
  "one-bar-momentum": `For each completed bar:
  If a position is already open:
    Close it.
  Else if the bar closed above its open:
    Open a long position.
  Else:
    Do nothing.
  Execute market actions at the next available bar open.`,
  "consecutive-limit": `This algorithm is planned; its entry and exit rules have not been defined.
The configured parameters describe session times, consecutive bars, order levels,
position limits, and daily win/loss limits, but there is no executable logic yet.`,
  "daily-open-comparison": `For each trading day:
  Record the day's first open.
  At the configured decision time, compare the last completed close with that open.
  If the close is higher, enter long at the first available bar open at or after decision time.
  If the close is lower, enter short at that open.
  If they are equal, do not trade.
  Close the position at the first available bar open at or after hard-close time.

Planned behavior; this algorithm is not available to run yet.`
};
let catalog = [];
let savedSetups = [];
let uploadedFile = null;
let uploadedId = null;
let resultOffset = 0;
let runTimer = null;
let runOffset = 0;
let activeRuns = false;

function showLogin() {
  workspace.hidden = true;
  loginPane.hidden = false;
  setupList.replaceChildren();
  resultList.replaceChildren();
  runList.replaceChildren();
  clearTimeout(runTimer);
  rulesList.replaceChildren();
  optimizationList.replaceChildren();
  catalog = [];
  savedSetups = [];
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
  await Promise.all([loadAlgorithms(), loadSetups(), loadTradingRules(), loadOptimizations(), loadResults(true), loadRuns()]);
}

function renderParameters() {
  const current = catalog.find(item => item.id === algorithmSelect.value);
  const container = document.querySelector("#parameters");
  container.replaceChildren();
  document.querySelector("#algorithm-description").textContent = current?.parameters.description || "";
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
      const item = document.createElement("details");
      item.className = "algorithm-item";
      const summary = document.createElement("summary");
      summary.textContent = `${algorithm.name} — ${algorithm.status}; ${algorithm.executable ? "available to run" : "not available to run"}`;
      const pseudocode = document.createElement("pre");
      pseudocode.textContent = algorithmPseudocode[algorithm.id] || "Pseudocode is not available.";
      item.append(summary, pseudocode);
      container.append(item);
      const option = document.createElement("option");
      option.value = algorithm.id;
      option.textContent = `${algorithm.name} (${algorithm.status})`;
      algorithmSelect.append(option);
    }
    renderParameters();
    renderOptimizationRanges();
  } catch (error) {
    container.textContent = `Unable to load algorithms: ${error.message}`;
    container.classList.add("error");
  }
}

async function loadSetups() {
  try {
    const setups = await request("/api/setups");
    savedSetups = setups;
    const setupSelect = optimizationForm.elements.setup_id;
    const selected = setupSelect.value;
    setupSelect.replaceChildren();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Select a saved setup";
    setupSelect.append(placeholder);
    for (const record of setups) {
      const option = document.createElement("option");
      option.value = record.id;
      option.textContent = `${record.setup.name} · ${record.setup.trading_pair}`;
      setupSelect.append(option);
    }
    setupSelect.value = setups.some(record => record.id === selected) ? selected : "";
    renderOptimizationRanges();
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
      const editAlgorithm = document.createElement("a");
      editAlgorithm.href = `/algorithm-editor?setup_id=${encodeURIComponent(record.id)}`;
      editAlgorithm.textContent = "View or edit algorithm";
      const run = document.createElement("button");
      run.type = "button";
      run.textContent = "Run backtest";
      run.disabled = record.setup.algorithm !== "one-bar-momentum";
      run.addEventListener("click", async () => {
        run.disabled = true;
        try {
          await request("/api/runs", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ setup_id: record.id }),
          });
          message.textContent = `Backtest queued: ${record.setup.name}`;
          message.classList.remove("error");
          await loadRuns();
        } catch (error) {
          message.textContent = `Unable to start backtest: ${error.message}`;
          message.classList.add("error");
        } finally {
          run.disabled = false;
        }
      });
      card.append(name, editAlgorithm, run, detail);
      setupList.append(card);
    }
  } catch (error) {
    setupList.textContent = `Unable to load setups: ${error.message}`;
    setupList.classList.add("error");
  }
}

async function loadRuns(reset = true) {
  clearTimeout(runTimer);
  if (reset) {
    runOffset = 0;
    activeRuns = false;
    runList.replaceChildren();
  }
  moreRuns.disabled = true;
  try {
    const page = await request(`/api/runs?limit=50&offset=${runOffset}`);
    const records = page.runs;
    if (!records.length && runOffset === 0) runList.textContent = "No workspace runs yet.";
    for (const record of records) {
      const card = document.createElement("details");
      card.className = "setup";
      addText(card, "summary", `${record.setup.name} · ${record.setup.trading_pair} · ${record.status}`);
      if (record.error) addText(card, "p", record.error).className = "error";
      if (record.status === "completed") {
        const view = addText(card, "button", "Load run result");
        view.type = "button";
        const visual = document.createElement("div");
        card.append(visual);
        view.addEventListener("click", async () => {
          view.disabled = true;
          try {
            const full = await request(`/api/runs/${encodeURIComponent(record.id)}`);
            addText(visual, "p", `Payoff: ${full.result.payoff} ${record.rules.currency}`);
            renderResult(visual, full.result);
            addText(visual, "pre", JSON.stringify({
              rejected_orders: full.result.order_history.filter(order => order.status.startsWith("rejected")).length,
              open_position: full.result.open_position,
              open_positions: full.result.open_positions,
              pending_orders: full.result.order_history.filter(order => order.status === "pending"),
              tax_pending: full.result.tax_pending,
              tax_settlements: full.result.tax_settlements,
              source_sha256: full.result.source_sha256,
            }, null, 2));
          } catch (error) {
            addText(visual, "p", `Unable to load run: ${error.message}`).className = "error";
            view.disabled = false;
          }
        });
      }
      runList.append(card);
    }
    runOffset += records.length;
    moreRuns.hidden = !page.has_more;
    activeRuns ||= records.some(record => record.status === "queued" || record.status === "running");
    if (activeRuns) {
      runTimer = setTimeout(() => loadRuns(true), 2000);
    }
  } catch (error) {
    runList.textContent = `Unable to load runs: ${error.message}`;
    runList.classList.add("error");
  } finally {
    moreRuns.disabled = false;
  }
}

function renderOptimizationRanges() {
  const container = document.querySelector("#optimization-ranges");
  container.replaceChildren();
  const record = savedSetups.find(item => item.id === optimizationForm.elements.setup_id.value);
  const algorithm = record && catalog.find(item => item.id === record.setup.algorithm);
  if (!algorithm) {
    if (record && catalog.length) addText(container, "p", "This setup's algorithm is unavailable; save a current setup to configure optimization.");
    return;
  }
  for (const [name, property] of Object.entries(algorithm.parameters.properties)) {
    const choices = property.anyOf || [property];
    if (!choices.some(choice => choice.type === "integer" || choice.type === "number")) continue;
    const group = document.createElement("fieldset");
    group.dataset.parameter = name;
    const title = property.title || name.replaceAll("_", " ");
    const toggleLabel = document.createElement("label");
    toggleLabel.className = "checkbox";
    const toggle = document.createElement("input");
    toggle.type = "checkbox";
    toggleLabel.append(toggle, document.createTextNode(`Optimize ${title}`));
    group.append(toggleLabel);
    const fields = document.createElement("div");
    fields.className = "grid";
    for (const key of ["start", "end", "step"]) {
      const label = document.createElement("label");
      label.textContent = `${title} ${key}`;
      const input = document.createElement("input");
      input.type = "number";
      input.step = "any";
      input.dataset.range = key;
      input.disabled = true;
      input.required = true;
      input.value = key === "step" ? "1" : String(record.setup.parameters[name]);
      label.append(input);
      fields.append(label);
    }
    toggle.addEventListener("change", () => {
      for (const input of fields.querySelectorAll("input")) input.disabled = !toggle.checked;
    });
    group.append(fields);
    container.append(group);
  }
}

async function loadOptimizations() {
  try {
    const records = await request("/api/optimizations");
    optimizationList.replaceChildren();
    if (!records.length) {
      optimizationList.textContent = "No saved optimization drafts yet.";
      return;
    }
    for (const record of records) {
      const card = document.createElement("details");
      card.className = "setup";
      const title = document.createElement("summary");
      title.textContent = `${record.draft.name} · draft`;
      const detail = document.createElement("pre");
      detail.textContent = JSON.stringify(record.draft, null, 2);
      card.append(title, detail);
      optimizationList.append(card);
    }
  } catch (error) {
    optimizationList.textContent = `Unable to load optimization drafts: ${error.message}`;
    optimizationList.classList.add("error");
  }
}

async function loadTradingRules() {
  try {
    const records = await request("/api/trading-rules");
    rulesList.replaceChildren();
    if (!records.length) {
      rulesList.textContent = "No saved rule drafts yet.";
      return;
    }
    for (const record of records) {
      const card = document.createElement("details");
      card.className = "setup";
      const title = document.createElement("summary");
      title.textContent = `${record.rules.broker} · ${record.rules.trading_pair}`;
      const detail = document.createElement("pre");
      detail.textContent = JSON.stringify(record.rules, null, 2);
      card.append(title, detail);
      rulesList.append(card);
    }
  } catch (error) {
    rulesList.textContent = `Unable to load rule drafts: ${error.message}`;
    rulesList.classList.add("error");
  }
}

function addText(parent, tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  parent.append(element);
  return element;
}

function renderBalanceHistory(parent, history) {
  addText(parent, "h4", "Wealth evolution");
  if (!Array.isArray(history) || !history.length) {
    addText(parent, "p", "No balance history was saved for this result.");
    return;
  }
  if (history.some(row => !row || typeof row.account_id !== "string" ||
      typeof row.timestamp !== "string" || !Number.isFinite(Date.parse(row.timestamp)) ||
      (typeof row.equity !== "string" && typeof row.equity !== "number") ||
      String(row.equity).trim() === "" || !Number.isFinite(Number(row.equity)))) {
    addText(parent, "p", "Cannot display wealth: the saved balance history is invalid.");
    return;
  }
  const accounts = [...new Set(history.map(row => row.account_id))];
  const label = addText(parent, "label", "Account");
  const select = document.createElement("select");
  select.setAttribute("aria-label", "Account");
  for (const account of accounts) {
    const option = document.createElement("option");
    option.value = account;
    option.textContent = account;
    select.append(option);
  }
  label.append(select);
  const chart = document.createElement("div");
  parent.append(chart);
  function draw() {
    chart.replaceChildren();
    const rows = history.filter(row => row.account_id === select.value)
      .map(row => ({ timestamp: row.timestamp, time: Date.parse(row.timestamp), equity: Number(row.equity) }))
      .sort((a, b) => a.time - b.time);
    const times = rows.map(row => row.time);
    const values = rows.map(row => row.equity);
    const first = times[0], last = times[times.length - 1];
    let min = values[0], max = values[0];
    for (const value of values) { min = Math.min(min, value); max = Math.max(max, value); }
    if (!Number.isFinite(max - min)) {
      addText(chart, "p", "Cannot display wealth: the saved equity range is too large to chart.");
      return;
    }
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 800 240");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `Equity over time for account ${select.value}`);
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", "#126554");
    line.setAttribute("stroke-width", "2");
    line.setAttribute("points", rows.map(row => {
      const x = first === last ? 400 : 10 + 780 * ((row.time - first) / (last - first));
      const y = min === max ? 120 : 230 - 220 * ((row.equity - min) / (max - min));
      return `${x},${y}`;
    }).join(" "));
    svg.append(line);
    if (rows.length === 1) {
      const point = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      point.setAttribute("cx", "400");
      point.setAttribute("cy", "120");
      point.setAttribute("r", "4");
      point.setAttribute("fill", "#126554");
      svg.append(point);
    }
    chart.append(svg);
    addText(chart, "p", `Equity range: ${min} to ${max}; ${rows[0].timestamp} to ${rows[rows.length - 1].timestamp}. Chart values are approximate.`);
  }
  select.addEventListener("change", draw);
  draw();
}

function renderTrades(parent, trades) {
  addText(parent, "h4", "Closed trades");
  if (!Array.isArray(trades) || !trades.length) {
    addText(parent, "p", "No closed trades were saved for this result.");
    return;
  }
  const wrapper = document.createElement("div");
  wrapper.className = "table-scroll";
  const table = document.createElement("table");
  const head = document.createElement("thead");
  const heading = document.createElement("tr");
  const columns = [
    ["Opened", "opened_at"], ["Closed", "timestamp"], ["Pair", "pair_code"],
    ["Side", "side"], ["Volume", "volume"], ["Entry", "entry_price"],
    ["Exit", "exit_price"], ["Net P&L", "net_pnl"], ["Reason", "reason"],
  ];
  for (const [title] of columns) addText(heading, "th", title);
  head.append(heading);
  table.append(head);
  const body = document.createElement("tbody");
  table.append(body);
  wrapper.append(table);
  parent.append(wrapper);
  const more = addText(parent, "button", "Show more trades");
  more.type = "button";
  let offset = 0;
  function appendPage() {
    for (const trade of trades.slice(offset, offset + 100)) {
      const row = document.createElement("tr");
      for (const [, key] of columns) {
        let value = trade?.[key];
        if (key === "side") value = value === 1 ? "Long" : value === -1 ? "Short" : value;
        addText(row, "td", value === null || value === undefined ? "—" : String(value));
      }
      body.append(row);
    }
    offset += 100;
    more.hidden = offset >= trades.length;
  }
  more.addEventListener("click", appendPage);
  appendPage();
}

function renderHistoryTable(parent, title, records, columns) {
  addText(parent, "h4", title);
  if (!Array.isArray(records) || !records.length) {
    addText(parent, "p", `No ${title.toLowerCase()} were saved for this result.`);
    return;
  }
  const wrapper = document.createElement("div");
  wrapper.className = "table-scroll";
  const table = document.createElement("table");
  const header = document.createElement("tr");
  for (const [label] of columns) addText(header, "th", label);
  const thead = document.createElement("thead");
  thead.append(header);
  table.append(thead);
  const body = document.createElement("tbody");
  table.append(body);
  wrapper.append(table);
  parent.append(wrapper);
  const more = addText(parent, "button", `Show more ${title.toLowerCase()}`);
  more.type = "button";
  let offset = 0;
  function appendPage() {
    for (const record of records.slice(offset, offset + 100)) {
      const row = document.createElement("tr");
      for (const [, key] of columns) {
        const value = record?.[key];
        addText(row, "td", value === null || value === undefined ? "—" : String(value));
      }
      body.append(row);
    }
    offset += 100;
    more.hidden = offset >= records.length;
  }
  more.addEventListener("click", appendPage);
  appendPage();
}

function renderResult(parent, result) {
  renderBalanceHistory(parent, result.balance_history);
  renderTrades(parent, result.trades);
  renderHistoryTable(parent, "Orders", result.order_history, [
    ["Created", "created_at"], ["Action", "action"], ["Size", "size"],
    ["Direction", "direction"], ["Status", "status"], ["Position", "position_id"],
    ["Checked", "checked_at"], ["Fill price", "price"], ["Filled", "filled_at"],
  ]);
  renderHistoryTable(parent, "Position history", result.position_history, [
    ["Timestamp", "timestamp"], ["Position", "position_id"], ["Status", "status"],
    ["Signed size", "signed_volume"], ["Entry", "entry_price"],
    ["Mark", "current_price"], ["Unrealized P&L", "unrealized_pnl"],
    ["Realized P&L", "realized_pnl"], ["Stop", "stop_loss"],
    ["Stop order", "stop_order_type"], ["Take", "take_profit"],
    ["Take order", "take_profit_order_type"],
  ]);
  addText(parent, "p", "OHLC charts and signal debugging are not implemented for saved results; historical records lack market data and decision snapshots.");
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
      const visual = document.createElement("div");
      const view = document.createElement("button");
      view.type = "button";
      view.textContent = "Load full result";
      view.addEventListener("click", async () => {
        view.disabled = true;
        try {
          const full = await request(`/api/results/${encodeURIComponent(result.id)}`);
          detail.textContent = JSON.stringify(full, null, 2);
          renderResult(visual, full);
        } catch (error) {
          detail.textContent = `Unable to load result: ${error.message}`;
          view.disabled = false;
        }
      });
      card.append(title, visual, view, detail);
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
optimizationForm.elements.setup_id.addEventListener("change", renderOptimizationRanges);
form.elements.source_file.addEventListener("change", () => { uploadedFile = null; uploadedId = null; });
moreResults.addEventListener("click", () => loadResults(false));
moreRuns.addEventListener("click", () => loadRuns(false));

optimizationForm.addEventListener("submit", async event => {
  event.preventDefault();
  const button = optimizationForm.querySelector('button[type="submit"]');
  button.disabled = true;
  optimizationMessage.textContent = "Saving…";
  optimizationMessage.classList.remove("error");
  try {
    const draft = Object.fromEntries(new FormData(optimizationForm).entries());
    draft.ranges = {};
    for (const group of document.querySelectorAll("#optimization-ranges fieldset")) {
      if (!group.querySelector('input[type="checkbox"]').checked) continue;
      draft.ranges[group.dataset.parameter] = {};
      for (const input of group.querySelectorAll("[data-range]")) {
        draft.ranges[group.dataset.parameter][input.dataset.range] = input.value;
      }
    }
    await request("/api/optimizations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(draft),
    });
    optimizationMessage.textContent = "Optimization draft saved. Execution is not available yet.";
    await loadOptimizations();
  } catch (error) {
    optimizationMessage.classList.add("error");
    optimizationMessage.textContent = `Unable to save: ${error.message}`;
  } finally {
    button.disabled = false;
  }
});

rulesForm.addEventListener("submit", async event => {
  event.preventDefault();
  const button = rulesForm.querySelector('button[type="submit"]');
  button.disabled = true;
  rulesMessage.textContent = "Saving…";
  rulesMessage.classList.remove("error");
  try {
    const rules = Object.fromEntries(new FormData(rulesForm).entries());
    rules.carry_monthly_losses = rules.carry_monthly_losses === "true";
    rules.carry_unused_withholding = rules.carry_unused_withholding === "true";
    rules.allows_limit_orders = rules.allows_limit_orders === "true";
    for (const name of ["tax_settlement", "partial_month_settlement", "tax_rounding", "currency_places"]) {
      if (rules[name] === "") delete rules[name];
    }
    if (rules.currency_places !== undefined) rules.currency_places = Number(rules.currency_places);
    await request("/api/trading-rules", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(rules),
    });
    rulesMessage.textContent = "Rules saved locally.";
    await loadTradingRules();
  } catch (error) {
    rulesMessage.classList.add("error");
    rulesMessage.textContent = `Unable to save: ${error.message}`;
  } finally {
    button.disabled = false;
  }
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  message.textContent = "Saving…";
  message.classList.remove("error");
  try {
    const setup = Object.fromEntries(new FormData(form).entries());
    setup.allow_negative_balance = form.elements.allow_negative_balance.checked;
    setup.bar_minutes = Number(setup.bar_minutes);
    if (setup.working_timeframe_minutes === "") {
      delete setup.working_timeframe_minutes;
    } else {
      setup.working_timeframe_minutes = Number(setup.working_timeframe_minutes);
    }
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
    message.textContent = "Setup saved locally. Run it from Saved setups.";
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

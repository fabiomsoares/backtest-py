"use strict";

const form = document.querySelector("#setup-form");
const message = document.querySelector("#form-message");
const setupList = document.querySelector("#setups");

async function request(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) {
    const detail = Array.isArray(body.detail)
      ? body.detail.map(item => item.msg).join("; ")
      : body.detail;
    throw new Error(detail || "Request failed");
  }
  return body;
}

async function loadAlgorithm() {
  const container = document.querySelector("#algorithm");
  try {
    const algorithms = await request("/api/algorithms");
    const title = document.createElement("strong");
    title.textContent = `${algorithms[0].name} — planned`;
    const description = document.createElement("p");
    description.textContent = algorithms[0].description;
    container.replaceChildren(title, description);
  } catch (error) {
    container.textContent = `Unable to load algorithm: ${error.message}`;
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
      const dates = document.createElement("p");
      dates.textContent = `${record.setup.start_date} to ${record.setup.end_date}`;
      const source = document.createElement("p");
      source.textContent = record.setup.source_url;
      const market = document.createElement("p");
      market.textContent = `${record.setup.broker} · ${record.setup.trading_pair} · ${record.setup.bar_minutes} minutes · ${record.setup.timestamp_column}`;
      const session = document.createElement("p");
      session.textContent = `${record.setup.opening_time}–${record.setup.closing_time}, hard close ${record.setup.hard_close_time} (${record.setup.timezone})`;
      const parameters = document.createElement("p");
      parameters.textContent = `Bars: ${record.setup.consecutive_bars}; offset: ${record.setup.entry_offset}; channel: ${record.setup.channel_points}; reward/risk: ${record.setup.risk_reward}; volume: ${record.setup.volume}; initial balance: ${record.setup.initial_balance} BRL.`;
      const limits = document.createElement("p");
      limits.textContent = `Maximum positions and orders: ${record.setup.max_positions}; daily losses: ${record.setup.max_daily_losses}; daily wins: ${record.setup.max_daily_wins}.`;
      card.append(name, dates, source, market, session, parameters, limits);
      setupList.append(card);
    }
  } catch (error) {
    setupList.textContent = `Unable to load setups: ${error.message}`;
    setupList.classList.add("error");
  }
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  message.textContent = "Saving…";
  message.classList.remove("error");
  try {
    const setup = Object.fromEntries(new FormData(form).entries());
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

loadAlgorithm();
loadSetups();

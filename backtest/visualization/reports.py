"""Report generation utilities."""

import pandas as pd
from typing import Dict, Any, Optional
import matplotlib.pyplot as plt
from datetime import datetime
from html import escape
import json
from pathlib import Path
from typing import Mapping, Union

from backtest.models.simulation import SimulationResult
from backtest.repositories.simulation_results import SimulationResultStore


def generate_report(
    metrics: Dict[str, Any],
    portfolio_history: pd.DataFrame,
    transactions: Optional[pd.DataFrame] = None,
    output_path: Optional[str] = None,
) -> str:
    """
    Generate a comprehensive backtest report.

    Args:
        metrics: Dictionary of performance metrics
        portfolio_history: DataFrame with portfolio values over time
        transactions: Optional DataFrame with transaction history
        output_path: Optional path to save the report

    Returns:
        Report as a string

    Example:
        >>> report = generate_report(metrics, portfolio_history)
        >>> print(report)
    """
    report_lines = []

    # Header
    report_lines.append("=" * 80)
    report_lines.append("BACKTEST PERFORMANCE REPORT")
    report_lines.append("=" * 80)
    report_lines.append(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    report_lines.append("")

    # Summary metrics
    report_lines.append("-" * 80)
    report_lines.append("SUMMARY")
    report_lines.append("-" * 80)

    if "start_date" in metrics and "end_date" in metrics:
        report_lines.append(
            f"Period: {metrics['start_date'].date()} to {metrics['end_date'].date()}"
        )
        report_lines.append(f"Duration: {metrics.get('duration_years', 0):.2f} years")

    report_lines.append(f"Initial Capital: ${metrics.get('initial_capital', 0):,.2f}")
    report_lines.append(f"Final Value: ${metrics.get('final_value', 0):,.2f}")
    report_lines.append(f"Total Return: {metrics.get('total_return', 0):.2f}%")
    report_lines.append("")

    # Return metrics
    report_lines.append("-" * 80)
    report_lines.append("RETURN METRICS")
    report_lines.append("-" * 80)
    report_lines.append(f"Annualized Return: {metrics.get('annualized_return', 0):.2f}%")
    report_lines.append(f"CAGR: {metrics.get('cagr', 0):.2f}%")
    report_lines.append(f"Cumulative Returns: {metrics.get('cumulative_returns', 0):.2f}%")
    report_lines.append("")

    # Risk metrics
    report_lines.append("-" * 80)
    report_lines.append("RISK METRICS")
    report_lines.append("-" * 80)
    report_lines.append(f"Volatility (Annual): {metrics.get('volatility', 0):.2f}%")
    report_lines.append(f"Sharpe Ratio: {metrics.get('sharpe_ratio', 0):.3f}")
    report_lines.append(f"Sortino Ratio: {metrics.get('sortino_ratio', 0):.3f}")
    report_lines.append(f"Maximum Drawdown: {metrics.get('max_drawdown', 0):.2f}%")
    report_lines.append(f"Calmar Ratio: {metrics.get('calmar_ratio', 0):.3f}")
    report_lines.append(f"VaR (95%): {metrics.get('var_95', 0):.2f}%")
    report_lines.append(f"CVaR (95%): {metrics.get('cvar_95', 0):.2f}%")
    report_lines.append("")

    # Trading metrics
    if "num_trades" in metrics:
        report_lines.append("-" * 80)
        report_lines.append("TRADING METRICS")
        report_lines.append("-" * 80)
        report_lines.append(f"Total Trades: {metrics.get('num_trades', 0)}")

        if "win_rate" in metrics:
            report_lines.append(f"Win Rate: {metrics.get('win_rate', 0):.2f}%")
            report_lines.append(f"Winning Trades: {metrics.get('num_winning_trades', 0)}")
            report_lines.append(f"Losing Trades: {metrics.get('num_losing_trades', 0)}")

            if "avg_win" in metrics:
                report_lines.append(f"Average Win: ${metrics.get('avg_win', 0):.2f}")
            if "avg_loss" in metrics:
                report_lines.append(f"Average Loss: ${metrics.get('avg_loss', 0):.2f}")
            if "profit_factor" in metrics:
                report_lines.append(f"Profit Factor: {metrics.get('profit_factor', 0):.2f}")

        report_lines.append("")

    # Transaction summary
    if transactions is not None and len(transactions) > 0:
        report_lines.append("-" * 80)
        report_lines.append("RECENT TRANSACTIONS (Last 10)")
        report_lines.append("-" * 80)

        recent = transactions.tail(10)
        for _, txn in recent.iterrows():
            report_lines.append(
                f"{txn['timestamp'].strftime('%Y-%m-%d')}: "
                f"{txn['side']} {txn['quantity']:.0f} {txn['symbol']} @ "
                f"${txn['price']:.2f}"
            )

        report_lines.append("")

    # Footer
    report_lines.append("=" * 80)
    report_lines.append("END OF REPORT")
    report_lines.append("=" * 80)

    report = "\n".join(report_lines)

    # Save to file if path provided
    if output_path:
        with open(output_path, "w") as f:
            f.write(report)

    return report


def generate_html_report(
    metrics: Dict[str, Any],
    portfolio_history: pd.DataFrame,
    transactions: Optional[pd.DataFrame] = None,
    output_path: str = "backtest_report.html",
) -> str:
    """
    Generate an HTML backtest report with charts.

    Args:
        metrics: Dictionary of performance metrics
        portfolio_history: DataFrame with portfolio values over time
        transactions: Optional DataFrame with transaction history
        output_path: Path to save the HTML report

    Returns:
        Path to the generated HTML file

    Note:
        TODO: Implement full HTML report generation with embedded charts
    """
    # Placeholder for HTML report generation
    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Backtest Report</title>
        <style>
            body {{ font-family: Arial, sans-serif; margin: 20px; }}
            h1 {{ color: #2E86AB; }}
            table {{ border-collapse: collapse; width: 100%; }}
            th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; }}
            th {{ background-color: #2E86AB; color: white; }}
        </style>
    </head>
    <body>
        <h1>Backtest Performance Report</h1>
        <h2>Summary</h2>
        <table>
            <tr><th>Metric</th><th>Value</th></tr>
            <tr><td>Initial Capital</td><td>${metrics.get('initial_capital', 0):,.2f}</td></tr>
            <tr><td>Final Value</td><td>${metrics.get('final_value', 0):,.2f}</td></tr>
            <tr><td>Total Return</td><td>{metrics.get('total_return', 0):.2f}%</td></tr>
            <tr><td>Sharpe Ratio</td><td>{metrics.get('sharpe_ratio', 0):.3f}</td></tr>
            <tr><td>Max Drawdown</td><td>{metrics.get('max_drawdown', 0):.2f}%</td></tr>
        </table>
    </body>
    </html>
    """

    with open(output_path, "w") as f:
        f.write(html)

    return output_path


def generate_simulation_html_report(
    result: Union[SimulationResult, Mapping[str, Any]],
    output_path: Union[str, Path] = "data/backtest_report.html",
) -> Path:
    """Write all saved run records into an offline, browsable HTML document.

    Only the current table page is rendered into the DOM. All records remain
    embedded in the file and available to filtering, paging, and JSON export.
    """
    payload = (
        SimulationResultStore.serialize_result(result)
        if isinstance(result, SimulationResult)
        else dict(result)
    )
    required = ("id", "run", "metrics", "trades", "balance_history")
    missing = [key for key in required if key not in payload]
    if missing:
        raise ValueError("simulation report missing fields: {}".format(", ".join(missing)))
    # Keep data inert even if an algorithm label contains an HTML closing tag.
    encoded = (
        json.dumps(payload, default=str, ensure_ascii=True, allow_nan=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )
    title = escape(str(payload["run"].get("label") or "Simulation report"))
    document = _SIMULATION_HTML.replace("__REPORT_TITLE__", title).replace(
        "__REPORT_DATA__", encoded
    )
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(document, encoding="utf-8")
    return destination


_SIMULATION_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>__REPORT_TITLE__</title>
<style>
:root { color-scheme: light; font-family: system-ui, sans-serif; color: #172635;
 background: #f3f6fa; }
body { max-width: 1500px; margin: auto; padding: 24px; }
h1 { margin-bottom: 8px; } h2 { font-size: 1.2rem; }
p { line-height: 1.55; } button, input, select { font: inherit; padding: 8px; }
button { cursor: pointer; } button:disabled { cursor: default; }
a { color: #125b93; } nav { display: flex; flex-wrap: wrap; gap: 16px; }
section, details { background: white; border: 1px solid #d5dfe8;
 border-radius: 10px; padding: 18px; margin-top: 20px; }
.metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(195px, 1fr)); gap: 12px; }
.metric { background: #f3f6fa; padding: 14px; border-radius: 8px; overflow-wrap: anywhere; }
.metric strong { display: block; font-size: 1.2rem; margin-top: 6px; }
.muted { color: #4b6173; } .notice { background: #fff6db; padding: 12px; }
.toolbar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin: 12px 0; }
.table-wrap { overflow: auto; max-height: 650px; border: 1px solid #d5dfe8; }
table { border-collapse: collapse; width: 100%; font-size: .88rem; }
th, td { padding: 10px; border-bottom: 1px solid #dde5ec; text-align: left;
 white-space: nowrap; max-width: 420px; overflow: auto; }
th { background: #edf3fa; position: sticky; top: 0; }
th button { background: transparent; border: 0; font-weight: bold; padding: 0; color: #173c60; }
tbody tr:nth-child(even) { background: #f7f9fc; }
.positive { color: #12663f; } .negative { color: #a12934; }
pre { overflow: auto; max-height: 600px; font-size: .88rem; }
svg { width: 100%; height: auto; max-height: 300px; }
.chart-label { font-size: 13px; fill: #34495e; }
summary { cursor: pointer; font-weight: bold; }
@media (max-width: 640px) { body { padding: 10px; } section { padding: 12px; } }
</style>
</head>
<body>
<header>
<h1>__REPORT_TITLE__</h1>
<p id="identity" class="muted"></p>
<p>This file contains the complete saved records for one simulation run.
It works directly in your browser or through Live Server, without extensions,
CDNs, network requests, or a database connection.</p>
<nav aria-label="Report sections">
<a href="#summary">Summary</a><a href="#equity">Equity</a>
<a href="#trades">Closed trades</a><a href="#positions">Position history</a>
<a href="#orders">Order events</a><a href="#balances">Balances</a><a href="#setup">Setup</a>
</nav>
<p><button id="download" type="button">Download complete JSON</button></p>
</header>
<noscript><p class="notice">Enable JavaScript to browse the embedded report data.</p></noscript>
<section id="summary"><h2>Summary</h2><p id="completion"></p><div id="metrics" class="metrics"></div></section>
<section id="equity"><h2>Equity and cash by account</h2>
<p class="muted">Each account is plotted separately in its own currency.
The chart uses saved balance timestamps; the tables retain every saved record.</p>
<div id="charts"></div></section>
<section id="trades"><h2>Closed trades (including partial closes)</h2>
<p>Each row is a realized close. Search a position ID to see all its closes.
Entry timestamps are unavailable for runs saved before entry-time tracking.</p></section>
<section id="positions"><h2>Position history</h2>
<p>New runs record opens, increases, modifications, closes and per-bar mark-to-market
snapshots. This is OHLC history, not a reconstruction of intrabar ticks.</p>
<p id="position-notice" class="notice" hidden></p></section>
<section id="orders"><h2>Limit-order events</h2>
<p>Submissions, fills, rejections, explicit cancellations and expiries.
Market actions have no pending limit-order events.</p></section>
<section id="balances"><h2>Account balance history</h2></section>
<details id="setup"><summary>Algorithm parameters, broker rules and run setup</summary>
<pre id="setup-data"></pre></details>
<script id="report-data" type="application/json">__REPORT_DATA__</script>
<script>
"use strict";
const data = JSON.parse(document.getElementById("report-data").textContent);
const asText = value => value == null ? "" :
    (typeof value === "object" ? JSON.stringify(value) : String(value));
const label = key => key.replaceAll("_", " ");
document.getElementById("identity").textContent =
    `Result ${data.id} | Run ${data.run.id} | Completed ${data.completed_at || "unknown"}`;
document.getElementById("completion").textContent = data.stopped_early ?
    "Stopped early: this run ended before the full data period." : "Run completed.";
for (const [key, value] of Object.entries(data.metrics)) {
    const card = document.createElement("div");
    card.className = "metric";
    const name = document.createElement("span");
    name.textContent = label(key);
    const number = document.createElement("strong");
    number.textContent = asText(value);
    card.append(name, number);
    document.getElementById("metrics").append(card);
}
document.getElementById("setup-data").textContent =
    JSON.stringify({run: data.run, context: data.context || {}}, null, 2);
if (!Object.hasOwn(data, "position_history")) {
    const notice = document.getElementById("position-notice");
    notice.hidden = false;
    notice.textContent = "This older run did not save position snapshots. All available " +
        "closed trades, order events and balances are included; missing position history " +
        "cannot be recovered from this database. Run again to capture it.";
}
function makeTable(sectionId, rows, preferred) {
    const section = document.getElementById(sectionId);
    const keys = new Set(rows.flatMap(row => Object.keys(row)));
    const columns = [...preferred.filter(key => keys.has(key)),
        ...[...keys].filter(key => !preferred.includes(key))];
    const controls = document.createElement("div");
    controls.className = "toolbar";
    const searchLabel = document.createElement("label");
    searchLabel.textContent = "Search all rows ";
    const search = document.createElement("input");
    search.type = "search";
    search.setAttribute("aria-label", `Search ${sectionId}`);
    searchLabel.append(search);
    const sizeLabel = document.createElement("label");
    sizeLabel.textContent = "Rows per page ";
    const size = document.createElement("select");
    size.setAttribute("aria-label", `Rows per page ${sectionId}`);
    for (const count of [25, 50, 100, 250]) {
        const option = document.createElement("option");
        option.value = count;
        option.textContent = count;
        option.selected = count === 50;
        size.append(option);
    }
    sizeLabel.append(size);
    const previous = document.createElement("button");
    previous.type = "button";
    previous.textContent = "Previous";
    const next = document.createElement("button");
    next.type = "button";
    next.textContent = "Next";
    const count = document.createElement("span");
    count.setAttribute("role", "status");
    controls.append(searchLabel, sizeLabel, previous, next, count);
    const wrap = document.createElement("div");
    wrap.className = "table-wrap";
    const table = document.createElement("table");
    table.setAttribute("aria-label", `${sectionId} records`);
    const head = document.createElement("thead");
    const heading = document.createElement("tr");
    const body = document.createElement("tbody");
    let pageIndex = 0, filtered = rows.slice(), sortKey = null, direction = 1;
    function render() {
        const pageSize = Number(size.value);
        const start = pageIndex * pageSize;
        const end = Math.min(start + pageSize, filtered.length);
        body.replaceChildren();
        for (const row of filtered.slice(start, end)) {
            const tr = document.createElement("tr");
            for (const key of columns) {
                const td = document.createElement("td");
                td.textContent = asText(row[key]);
                if (key.endsWith("pnl")) {
                    td.className = Number(row[key]) < 0 ? "negative" : "positive";
                }
                tr.append(td);
            }
            body.append(tr);
        }
        count.textContent = `${filtered.length ? start + 1 : 0}-${end} of ` +
            `${filtered.length} matching / ${rows.length} total`;
        previous.disabled = pageIndex === 0;
        next.disabled = end >= filtered.length;
    }
    function update() {
        const query = search.value.toLowerCase();
        filtered = rows.filter(row => Object.values(row).some(
            value => asText(value).toLowerCase().includes(query)));
        if (sortKey) {
            filtered.sort((a, b) => {
                const left = asText(a[sortKey]), right = asText(b[sortKey]);
                const numeric = left !== "" && right !== "" &&
                    Number.isFinite(Number(left)) && Number.isFinite(Number(right));
                return direction * (numeric ? Number(left) - Number(right) :
                    left.localeCompare(right));
            });
        }
        pageIndex = 0;
        render();
    }
    for (const key of columns) {
        const th = document.createElement("th");
        th.scope = "col";
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label(key);
        button.title = "Sort by " + label(key);
        button.onclick = () => {
            direction = sortKey === key ? -direction : 1;
            sortKey = key;
            update();
        };
        th.append(button);
        heading.append(th);
    }
    search.oninput = update;
    size.onchange = () => {pageIndex = 0; render();};
    previous.onclick = () => {pageIndex--; render();};
    next.onclick = () => {pageIndex++; render();};
    head.append(heading);
    table.append(head, body);
    wrap.append(table);
    section.append(controls, wrap);
    if (!rows.length) {
        const empty = document.createElement("p");
        empty.textContent = "No saved records for this section.";
        section.append(empty);
    }
    render();
}
makeTable("trades", data.trades || [], [
    "opened_at", "timestamp", "pair_code", "side", "volume", "entry_price",
    "exit_price", "gross_pnl", "open_fees", "execution_fees", "close_fees",
    "withholding_tax", "net_pnl", "reason", "position_id"]);
makeTable("positions", data.position_history || [], [
    "timestamp", "status", "pair_code", "signed_volume", "entry_price", "current_price",
    "unrealized_pnl", "stop_loss", "take_profit", "net_pnl", "position_id"]);
makeTable("orders", data.order_history || [], [
    "timestamp", "status", "pair_code", "side", "volume", "limit_price", "fill_price",
    "stop_loss", "take_profit", "bars_waited", "reason", "order_id"]);
makeTable("balances", data.balance_history || [], [
    "timestamp", "account_id", "cash", "equity", "unrealized_pnl", "margin_reserved", "available"]);
const ns = "http://www.w3.org/2000/svg";
function svgElement(tag, attributes) {
    const element = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    return element;
}
const accounts = new Map();
for (const record of data.balance_history || []) {
    if (!accounts.has(record.account_id)) accounts.set(record.account_id, []);
    accounts.get(record.account_id).push(record);
}
for (const [account, records] of accounts) {
    records.sort((a, b) => a.timestamp.localeCompare(b.timestamp));
    const heading = document.createElement("p");
    heading.textContent = `Account ${account} | ${records[0].timestamp} to ` +
        `${records[records.length - 1].timestamp} | blue: equity; grey: cash`;
    const svg = svgElement("svg", {viewBox: "0 0 1000 260", role: "img",
        "aria-label": `Equity and cash curve for account ${account}`});
    let low = Infinity, high = -Infinity;
    for (const record of records) for (const key of ["equity", "cash"]) {
        const value = Number(record[key]);
        if (Number.isFinite(value)) {low = Math.min(low, value); high = Math.max(high, value);}
    }
    if (!Number.isFinite(low)) continue;
    const spread = high - low || 1;
    for (const [key, color] of [["cash", "#6c7887"], ["equity", "#155db2"]]) {
        const points = records.map((record, index) => {
            const x = 95 + index / Math.max(records.length - 1, 1) * 880;
            const y = 225 - (Number(record[key]) - low) / spread * 200;
            return `${x.toFixed(2)},${y.toFixed(2)}`;
        }).join(" ");
        svg.append(svgElement("polyline", {points, fill: "none", stroke: color,
            "stroke-width": "2", "vector-effect": "non-scaling-stroke"}));
    }
    for (const [value, y] of [[high, 25], [low, 225]]) {
        const text = svgElement("text", {x: 2, y, class: "chart-label"});
        text.textContent = value.toFixed(2);
        svg.append(text);
    }
    document.getElementById("charts").append(heading, svg);
}
document.getElementById("download").onclick = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)],
        {type: "application/json"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = `simulation-${data.id}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
};
</script>
</body>
</html>
"""

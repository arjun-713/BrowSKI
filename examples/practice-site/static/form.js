"use strict";

// Keeps the price slip up to date while the form is filled in. The server works out the
// price again when the form is sent, so this is only a preview.

const form = document.getElementById("booking-form");
const quote = document.getElementById("quote");
const prices = JSON.parse(document.getElementById("prices").textContent);
const rupees = new Intl.NumberFormat("en-IN");
let sending = false;

function addRow(section, name, amount, note) {
  const row = section.insertRow();
  const head = document.createElement("th");
  head.scope = "row";
  head.textContent = name;
  if (note) {
    const small = document.createElement("small");
    small.textContent = ` × ${note}`;
    head.append(small);
  }
  row.append(head);
  row.insertCell().textContent = `₹${rupees.format(amount)}`;
  return row;
}

function showPrice() {
  const data = new FormData(form);
  const room = prices.rooms.find((item) => item.key === data.get("room"));
  const people = Number(data.get("people"));
  if (!room || !Number.isInteger(people) || people < 1 || people > room.capacity) {
    const text = document.createElement("p");
    text.className = "quote-empty";
    text.textContent =
      room && people > room.capacity
        ? `The ${room.name.toLowerCase()} takes up to ${room.capacity} people.`
        : "Choose a room and enter the number of people.";
    quote.replaceChildren(text);
    return;
  }

  const table = document.createElement("table");
  table.className = "quote";
  const body = table.createTBody();
  const chosen = new Set(data.getAll("extras"));
  let subtotal = 0;
  for (const item of [room, ...prices.extras.filter((extra) => chosen.has(extra.key))]) {
    const amount = item.price * (item.perPerson ? people : 1);
    subtotal += amount;
    const count = people === 1 ? "1 person" : `${people} people`;
    addRow(body, item.name, amount, item.perPerson ? count : "");
  }
  const gst = Math.floor((subtotal * prices.gstPercent + 50) / 100);
  const foot = table.createTFoot();
  addRow(foot, "Subtotal", subtotal);
  addRow(foot, `GST ${prices.gstPercent}%`, gst);
  addRow(foot, "Total", subtotal + gst).className = "total";
  quote.replaceChildren(table);
}

// An error message goes away once its field changes; the server checks again on sending.
function clearError(name) {
  document.getElementById(`${name}-error`)?.remove();
  for (const control of form.querySelectorAll(`[name="${name}"][aria-invalid]`)) {
    control.removeAttribute("aria-invalid");
  }
}

form.addEventListener("input", (event) => {
  clearError(event.target.name);
  showPrice();
});
form.addEventListener("change", showPrice);

form.addEventListener("submit", (event) => {
  if (sending) event.preventDefault();
  sending = true;
});
window.addEventListener("pageshow", () => {
  sending = false;
  showPrice();
});

document.getElementById("error-summary")?.focus();

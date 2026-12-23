// Small helpers for every page. The app works without this file, apart from the sell screen.
"use strict";

// Send a form once, however many times its button is pressed.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
    event.preventDefault();
    return;
  }
  if (form.method !== "post") return;
  if (form.dataset.sent) {
    event.preventDefault();
    return;
  }
  form.dataset.sent = "yes";
});
// Coming back with the browser's Back button must not leave a form locked.
window.addEventListener("pageshow", () => {
  for (const form of document.querySelectorAll("form[data-sent]")) delete form.dataset.sent;
});

for (const button of document.querySelectorAll("[data-print]")) {
  button.addEventListener("click", () => window.print());
}

for (const chart of document.querySelectorAll("[data-chart]")) {
  const tip = chart.querySelector(".tip");
  for (const day of chart.querySelectorAll(".day")) {
    day.addEventListener("pointerenter", () => {
      const [date, revenue, items] = day.dataset.tip.split("|");
      const value = document.createElement("b");
      value.textContent = revenue;
      tip.replaceChildren(value, ` ${date}, ${items}`);
      tip.hidden = false;
      const box = chart.getBoundingClientRect();
      const slot = day.querySelector(".hit").getBoundingClientRect();
      const middle = slot.left - box.left + slot.width / 2;
      const edge = tip.offsetWidth / 2;
      tip.style.left = `${Math.min(Math.max(middle, edge), box.width - edge)}px`;
    });
  }
  chart.addEventListener("pointerleave", () => { tip.hidden = true; });
}

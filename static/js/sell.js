// The sell screen. Prices, totals and stock shown here are only a preview:
// the server works everything out again and has the last word.
"use strict";

const screen = document.getElementById("sell");
const $ = (id) => document.getElementById(id);
const settings = screen.dataset;
const taxIncluded = settings.taxIncluded === "yes";
const storageKey = `basket-${settings.person}`;

// Money is counted in whole cents, so 0.1 + 0.2 stays 0.30.
const toCents = (text) => Math.round(Number(text) * 100);
const plain = (cents) => (cents / 100).toFixed(2);
const money = (cents) => {
  const gap = /\p{L}$/u.test(settings.currency) ? " " : "";
  const amount = Math.abs(cents / 100).toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${cents < 0 ? "-" : ""}${settings.currency}${gap}${amount}`;
};

const newKey = () => {
  if (crypto.randomUUID) return crypto.randomUUID();
  // randomUUID needs HTTPS. A shop may open this over plain HTTP on its own network.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, "$1-$2-$3-$4-$5");
};

const emptyBasket = () => ({ key: newKey(), lines: [] });
let basket = emptyBasket();
let sending = false;

function restore() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey));
    if (saved && saved.key && Array.isArray(saved.lines)) basket = saved;
  } catch { /* a broken basket is replaced by an empty one */ }
}
const remember = () => sessionStorage.setItem(storageKey, JSON.stringify(basket));

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function showProblem(message) {
  $("problem").textContent = message || "";
  $("problem").hidden = !message;
}

function totals() {
  const typed = Math.min(100, Math.max(0, Number($("discount").value) || 0));
  const percent = Math.round(typed * 100) / 100;
  // A basket from before products had a rate of their own has none on its lines.
  const lines = basket.lines.map((line) => ({
    amount: toCents(line.price) * line.quantity,
    tax: Number(line.tax ?? settings.tax),
  }));
  return { percent, ...workOutTotals(lines, percent, taxIncluded) };
}

const payment = () => document.querySelector("input[name=payment]:checked").value;

function drawTotals() {
  const { subtotal, tax, total } = totals();
  $("subtotal").textContent = money(subtotal);
  $("tax").textContent = money(tax);
  $("tax-row").hidden = !tax && !Number(settings.tax);
  $("total").textContent = money(total);
  const cash = payment() === "cash";
  $("cash-row").hidden = !cash;
  const given = $("cash").value;
  $("change").textContent = !cash || given === "" ? ""
    : toCents(given) >= total ? `${money(toCents(given) - total)} change` : `${money(total - toCents(given))} short`;
  $("finish").disabled = sending || basket.lines.length === 0;
  $("finish").textContent = sending ? "Saving…" : basket.lines.length ? `Finish sale, ${money(total)}` : "Finish sale";
}

function setQuantity(line, quantity) {
  if (quantity < 1) basket.lines = basket.lines.filter((other) => other !== line);
  else line.quantity = quantity;
  const over = basket.lines.find((other) => other.quantity > other.stock);
  showProblem(over ? `Only ${over.stock} of ${over.name} in stock.` : "");
  drawBasket();
}

function drawBasket() {
  remember();
  $("nothing").hidden = basket.lines.length > 0;
  $("lines").replaceChildren(...basket.lines.map((line) => {
    const row = element("li");
    const text = element("div", "line-name", line.name);
    text.append(element("small", "", `${money(toCents(line.price))} each`));
    const steps = element("div", "steps");
    const less = element("button", "", "−");
    less.setAttribute("aria-label", `One less ${line.name}`);
    const amount = element("input", "");
    amount.type = "number";
    amount.min = "0";
    amount.value = line.quantity;
    amount.setAttribute("aria-label", `Quantity of ${line.name}`);
    const more = element("button", "", "+");
    more.setAttribute("aria-label", `One more ${line.name}`);
    less.type = more.type = "button";
    less.addEventListener("click", () => setQuantity(line, line.quantity - 1));
    more.addEventListener("click", () => setQuantity(line, line.quantity + 1));
    amount.addEventListener("change", () => setQuantity(line, Math.min(9999, Math.floor(Number(amount.value) || 0))));
    steps.append(less, amount, more);
    row.append(text, steps, element("b", "n", money(toCents(line.price) * line.quantity)));
    return row;
  }));
  drawTotals();
}

function add(product) {
  if (sending) return;
  const line = basket.lines.find((other) => other.id === product.id);
  if (line) {
    // Pick up a price or stock figure that changed since the first tap.
    line.price = product.price;
    line.tax = product.tax;
    line.stock = product.stock;
    setQuantity(line, line.quantity + 1);
  } else {
    const { id, name, price, tax, stock } = product;
    basket.lines.push({ id, name, price, tax, stock, quantity: 0 });
    setQuantity(basket.lines.at(-1), 1);
  }
}

let category = "";
let request = 0;

async function search() {
  const mine = ++request;
  const query = new URLSearchParams({ q: $("search").value.trim(), category });
  let found;
  try {
    const response = await fetch(`${settings.search}?${query}`, { headers: { Accept: "application/json" } });
    if (!response.ok || response.redirected) throw new Error();
    found = await response.json();
  } catch {
    if (mine === request) showProblem("The products didn't load. Check the connection, or reload to sign in again.");
    return null;
  }
  if (mine !== request) return null; // a newer search has started
  $("products").replaceChildren(...found.products.map((product) => {
    const card = element("button", "product");
    card.type = "button";
    card.disabled = product.stock === 0;
    card.append(element("span", "product-name", product.name), element("b", "", money(toCents(product.price))));
    card.append(element("small", product.low ? "low" : "", product.stock === 0 ? "None left" : `${product.stock} left`));
    card.addEventListener("click", () => add(product));
    return card;
  }));
  if (!found.products.length) $("products").append(element("p", "sub", "No products match."));
  return found;
}

let typing;
$("search").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(search, 150);
});
$("search").addEventListener("keydown", async (event) => {
  if (event.key !== "Enter") return;
  event.preventDefault();
  clearTimeout(typing);
  const typed = $("search").value;
  // A barcode scanner types the code and presses Enter. Clear the box straight away, so
  // the next scan doesn't get stuck on the end of this one.
  const scanned = /^\d{6,}$/.test(typed.trim());
  const answer = scanned ? lookUp(typed) : search();
  if (scanned) $("search").value = "";
  const found = await answer;
  if (!found) return;
  const product = found.exact || (found.products.length === 1 ? found.products[0] : null);
  if (!product) {
    if (scanned) showProblem(`No product has the barcode ${typed.trim()}.`);
    return;
  }
  add(product);
  if (!scanned) {
    $("search").value = "";
    search();
  }
});

async function lookUp(code) {
  try {
    const response = await fetch(`${settings.search}?${new URLSearchParams({ q: code.trim() })}`);
    if (!response.ok || response.redirected) throw new Error();
    return await response.json();
  } catch {
    showProblem("That scan didn't go through. Try again.");
    return null;
  }
}

$("categories").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  for (const other of $("categories").children) other.setAttribute("aria-pressed", String(other === button));
  category = button.dataset.category;
  search();
});

function startOver() {
  basket = emptyBasket();
  $("discount").value = "0";
  $("cash").value = "";
  showProblem("");
  drawBasket();
  search();
  $("search").focus();
}

$("clear").addEventListener("click", () => { if (!sending) startOver(); });
$("next").addEventListener("click", () => $("done").close());
$("done").addEventListener("close", startOver);
for (const input of document.querySelectorAll("#discount, #cash, input[name=payment]")) {
  input.addEventListener("input", drawTotals);
}

$("finish").addEventListener("click", async () => {
  if (sending || !basket.lines.length) return;
  sending = true;
  showProblem("");
  drawTotals();
  const { percent, total } = totals();
  try {
    const response = await fetch(settings.checkout, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": settings.csrf },
      body: JSON.stringify({
        key: basket.key, // the same basket always sends the same key, so a retry can't sell it twice
        items: basket.lines.map(({ id, quantity }) => ({ id, quantity })),
        payment: payment(),
        discount: percent.toFixed(2),
        cash: payment() === "cash" ? $("cash").value : "",
        total: plain(total),
      }),
    });
    const isJson = (response.headers.get("Content-Type") || "").includes("json");
    if (!isJson) throw new Error("You may have been signed out. Reload the page. Your basket is kept.");
    const answer = await response.json();
    if (!response.ok) {
      showProblem(answer.error);
      await refreshBasket();
      return;
    }
    $("done-text").textContent = answer.change === null || Number(answer.change) === 0
      ? `${answer.number} for ${money(toCents(answer.total))}.`
      : `${answer.number} for ${money(toCents(answer.total))}. Give ${money(toCents(answer.change))} change.`;
    $("receipt").href = answer.receipt;
    sessionStorage.removeItem(storageKey);
    $("done").showModal();
  } catch (error) {
    showProblem(error instanceof TypeError
      ? "The connection dropped. Press Finish again: the sale is only made once."
      : error.message);
  } finally {
    sending = false;
    drawTotals();
  }
});

// After a refusal, show the prices and stock as they are now.
async function refreshBasket() {
  const found = await Promise.all(basket.lines.map((line) => lookUpProduct(line)));
  basket.lines.forEach((line, index) => {
    if (!found[index]) return;
    const { price, tax, stock } = found[index];
    Object.assign(line, { price, tax, stock });
  });
  drawBasket();
  search();
}

async function lookUpProduct(line) {
  try {
    const response = await fetch(`${settings.search}?${new URLSearchParams({ q: line.name })}`);
    return (await response.json()).products.find((product) => product.id === line.id) || null;
  } catch {
    return null;
  }
}

restore();
drawBasket();
search();

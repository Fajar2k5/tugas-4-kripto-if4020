"use strict";

const state = { info: null, accounts: [], current: null };

const $ = (sel) => document.querySelector(sel);
const rupiah = new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", minimumFractionDigits: 2 });

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = body.error || {};
    throw new Error(`${err.code || res.status}: ${err.message || res.statusText}`);
  }
  return body;
}

function postJson(path, payload) {
  return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
}

function showError(message) {
  const box = $("#alert-error");
  box.textContent = message;
  box.classList.toggle("hidden", !message);
}

function updateAlerts(result) {
  if (!result || !("balance" in result)) return;
  $("#alert-negative").classList.toggle("hidden", !result.negative);
  const range = $("#alert-range");
  range.classList.toggle("hidden", !result.out_of_range);
  range.textContent = result.out_of_range
    ? "Nilai hasil dekripsi berada di luar rentang aman profil ini. Hasil CKKS tidak dapat dipercaya; gunakan profil dengan rantai modulus lebih besar."
    : "";
}

async function run(button, task) {
  showError("");
  if (button) button.disabled = true;
  try {
    return await task();
  } catch (err) {
    showError(err.message);
  } finally {
    if (button) button.disabled = false;
  }
}

function requireAccount() {
  if (!state.current) throw new Error("Pilih atau aktivasi akun terlebih dahulu.");
  return encodeURIComponent(state.current);
}

function cipherBox(title, cipher) {
  return `
    <div class="box">
      <h3>${esc(title)}</h3>
      <div class="cipher">${esc(cipher.preview)}</div>
      <div class="raw">${cipher.base64_chars.toLocaleString("id-ID")} karakter Base64 / ${cipher.binary_bytes.toLocaleString("id-ID")} byte biner</div>
    </div>`;
}

function valueBox(title, money, extra = "") {
  const negative = money.raw < -0.005 ? " negative" : "";
  return `
    <div class="box">
      <h3>${esc(title)}</h3>
      <div class="value${negative}">${rupiah.format(money.display)}</div>
      <div class="raw">dekripsi mentah: ${esc(money.raw)}</div>
      ${extra}
    </div>`;
}

function exchangeBlock(exchange) {
  return `
    <details>
      <summary>JSON permintaan dan respons (Base64 dipotong)</summary>
      <pre class="json">${esc(JSON.stringify(exchange, null, 2))}</pre>
    </details>`;
}

function renderBalance(target, result, title = "Saldo") {
  $(target).innerHTML = `
    <div class="pair">
      ${cipherBox(`Ciphertext ${title.toLowerCase()} (server)`, result.ciphertext)}
      ${valueBox(`${title} hasil dekripsi`, result.balance)}
    </div>
    ${exchangeBlock(result.exchange)}`;
  updateAlerts(result);
}

function renderTopup(result) {
  $("#result-topup").innerHTML = `
    <div class="pair">
      ${cipherBox("Ciphertext nominal (dikirim)", result.amount_ciphertext)}
      ${valueBox("Nominal top up", { raw: result.amount, display: result.amount })}
    </div>
    <div class="pair">
      ${cipherBox("Ciphertext saldo baru (server)", result.ciphertext)}
      ${valueBox("Saldo baru hasil dekripsi", result.balance)}
    </div>
    ${exchangeBlock(result.exchange)}`;
  updateAlerts(result);
}

function renderTransact(result) {
  const diff = Math.abs(result.bill.raw - result.expected_bill);
  const extra = `<div class="raw">acuan klien: ${rupiah.format(result.expected_bill)} (selisih ${diff.toExponential(3)})</div>`;
  $("#result-transact").innerHTML = `
    <p class="muted small">ID transaksi: <span class="cipher">${esc(result.transaction_id)}</span></p>
    <div class="pair">
      ${cipherBox("Ciphertext tagihan (server)", result.bill_ciphertext)}
      ${valueBox("Tagihan hasil dekripsi", result.bill, extra)}
    </div>
    <div class="pair">
      ${cipherBox("Ciphertext saldo baru (server)", result.ciphertext)}
      ${valueBox("Saldo baru hasil dekripsi", result.balance)}
    </div>
    ${exchangeBlock(result.exchange)}`;
  updateAlerts(result);
}

function recoveredCell(item) {
  const tag = item.ok ? "" : ' <span class="tag bad">tidak pulih</span>';
  return `${esc(item.label ?? "-")}${tag}<div class="raw">${esc(item.raw.toFixed(6))}</div>`;
}

function renderHistory(result) {
  if (!result.transactions.length) {
    $("#result-history").innerHTML = '<p class="muted">Belum ada transaksi.</p>';
    return;
  }
  const rows = result.transactions.map((tx) => `
    <tr>
      <td><span class="cipher">${esc(tx.transaction_id)}</span><div class="raw">${esc(tx.created_at)}</div></td>
      <td>${recoveredCell(tx.metadata.product)}</td>
      <td>${recoveredCell(tx.metadata.quantity)}</td>
      <td>${recoveredCell(tx.metadata.discount)}</td>
      <td><strong>${rupiah.format(tx.bill.display)}</strong><div class="raw">${esc(tx.bill.raw)}</div></td>
      <td>
        <div class="raw">metadata</div><div class="cipher">${esc(tx.metadata_ciphertext.preview)}</div>
        <div class="raw">tagihan</div><div class="cipher">${esc(tx.bill_ciphertext.preview)}</div>
      </td>
      <td>${tx.metadata_consistent ? '<span class="tag good">cocok</span>' : '<span class="tag bad">berbeda</span>'}</td>
    </tr>`).join("");
  $("#result-history").innerHTML = `
    <table>
      <thead><tr>
        <th>ID transaksi</th><th>Produk</th><th>Kuantitas</th><th>Diskon</th><th>Tagihan</th>
        <th>Ciphertext metadata / tagihan</th><th>Metadata vs ID terbuka</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table>
    ${exchangeBlock(result.exchange)}`;
}

function renderAccounts() {
  const select = $("#account-select");
  select.innerHTML = state.accounts.length
    ? state.accounts.map((a) => `<option value="${esc(a.user_id)}">${esc(a.user_id)} (${esc(a.profile)})</option>`).join("")
    : '<option value="">Belum ada akun lokal</option>';
  if (state.current) select.value = state.current;
  const account = state.accounts.find((a) => a.user_id === state.current);
  $("#account-meta").textContent = account
    ? `Profil ${account.profile}, kunci dibuat ${new Date(account.created_at).toLocaleString("id-ID")}`
    : "Belum ada akun lokal.";

  const base = account ? `/api/accounts/${encodeURIComponent(account.user_id)}` : null;
  const zip = $("#export-zip");
  zip.classList.toggle("hidden", !account);
  if (base) zip.href = `${base}/export`;
  $("#export-files").innerHTML = base
    ? ["params.bin", "secret.key", "public.key", "relin.key", "account.json"]
        .map((f) => `<a href="${base}/files/${f}">${f}</a>`).join("")
    : "";
}

async function loadAccounts(selectId) {
  state.accounts = (await api("/api/accounts")).accounts;
  state.current = selectId || state.current || state.accounts[0]?.user_id || null;
  renderAccounts();
}

function resetResults() {
  ["#result-balance", "#result-topup", "#result-transact", "#result-history"].forEach((id) => { $(id).innerHTML = ""; });
  $("#alert-negative").classList.add("hidden");
  $("#alert-range").classList.add("hidden");
}

function renderCatalog() {
  const { profiles, products, discount_codes: discounts } = state.info;
  $("#profile-select").innerHTML = profiles
    .map((p) => `<option value="${esc(p.name)}">${esc(p.name)} (N=${p.poly_modulus_degree}, 2^${p.scale_bits})</option>`).join("");
  $("#product-select").innerHTML = products
    .map((p) => `<option value="${esc(p.product_id)}">${esc(p.name)} - ${rupiah.format(p.unit_price)}</option>`).join("");
  $("#discount-select").innerHTML = '<option value="">Tanpa diskon</option>' + discounts
    .map((d) => `<option value="${esc(d.code_id)}">${esc(d.code_id)} - ${esc(d.description)}</option>`).join("");
  updateProfileDesc();
  updateEstimate();
}

function updateProfileDesc() {
  const p = state.info.profiles.find((x) => x.name === $("#profile-select").value);
  $("#profile-desc").textContent = p
    ? `Rantai modulus [${p.coeff_mod_bit_sizes.join(", ")}], ${p.slot_count} slot, batas aman |nilai| < ${p.max_magnitude.toLocaleString("id-ID")}`
    : "";
}

function updateEstimate() {
  const form = $("#form-transact");
  const product = state.info.products.find((p) => p.product_id === form.product_id.value);
  const discount = state.info.discount_codes.find((d) => d.code_id === form.discount_code_id.value);
  const qty = Number(form.quantity.value) || 0;
  if (!product) return;
  const bill = product.unit_price * qty * (1 - (discount?.percent || 0)) - (discount?.fixed_amount || 0);
  $("#bill-estimate").textContent = `Estimasi tagihan acuan (dihitung di klien): ${rupiah.format(bill)}`;
}

async function refreshInfo() {
  state.info = await api("/api/info");
  const status = $("#server-status");
  status.classList.toggle("online", state.info.server.reachable);
  status.classList.toggle("offline", !state.info.server.reachable);
  $("#server-label").textContent = state.info.server.reachable
    ? `Server ${state.info.server_url} (${state.info.server.library})`
    : `Server ${state.info.server_url} tidak terjangkau`;
}

function bindTabs() {
  document.querySelectorAll("#tabs button").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("hidden", p.dataset.panel !== btn.dataset.tab));
    });
  });
}

function bindForms() {
  $("#account-select").addEventListener("change", (e) => {
    state.current = e.target.value || null;
    resetResults();
    renderAccounts();
  });
  $("#profile-select").addEventListener("change", updateProfileDesc);
  ["change", "input"].forEach((ev) => $("#form-transact").addEventListener(ev, updateEstimate));

  $("#form-create").addEventListener("submit", (e) => {
    e.preventDefault();
    const form = e.target;
    run(form.querySelector("button"), async () => {
      const result = await postJson("/api/accounts", { user_id: form.user_id.value.trim(), profile: form.profile.value });
      form.reset();
      updateProfileDesc();
      await loadAccounts(result.user_id);
      renderBalance("#result-balance", result, "Saldo awal");
      $('#tabs button[data-tab="balance"]').click();
    });
  });

  $("#form-import").addEventListener("submit", (e) => {
    e.preventDefault();
    const form = e.target;
    run(form.querySelector("button"), async () => {
      const data = new FormData();
      if (form.user_id.value.trim()) data.append("user_id", form.user_id.value.trim());
      ["bundle", "params", "secret", "public", "relin"].forEach((name) => {
        if (form[name].files[0]) data.append(name, form[name].files[0]);
      });
      const result = await api("/api/accounts/import", { method: "POST", body: data });
      form.reset();
      await loadAccounts(result.user_id);
      renderBalance("#result-balance", { ...result, exchange: { note: "Kunci terverifikasi dan saldo server berhasil didekripsi." } });
      $('#tabs button[data-tab="balance"]').click();
    });
  });

  $("#btn-balance").addEventListener("click", (e) => run(e.target, async () => {
    renderBalance("#result-balance", await api(`/api/accounts/${requireAccount()}/balance`));
  }));

  $("#form-topup").addEventListener("submit", (e) => {
    e.preventDefault();
    const form = e.target;
    run(form.querySelector("button"), async () => {
      renderTopup(await postJson(`/api/accounts/${requireAccount()}/topup`, { amount: form.amount.value }));
    });
  });

  $("#form-transact").addEventListener("submit", (e) => {
    e.preventDefault();
    const form = e.target;
    run(form.querySelector("button"), async () => {
      renderTransact(await postJson(`/api/accounts/${requireAccount()}/transact`, {
        product_id: form.product_id.value,
        quantity: form.quantity.value,
        discount_code_id: form.discount_code_id.value || null,
      }));
    });
  });

  $("#btn-history").addEventListener("click", (e) => run(e.target, async () => {
    renderHistory(await api(`/api/accounts/${requireAccount()}/history`));
  }));
}

async function init() {
  bindTabs();
  bindForms();
  await run(null, async () => {
    await refreshInfo();
    renderCatalog();
    await loadAccounts();
  });
}

init();

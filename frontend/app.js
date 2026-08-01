const engines = {
  ocr: { label: "PP-OCRv6 medium", health: "/api/ocr/health", endpoint: "/api/ocr/ocr" },
  ocr_small: { label: "PP-OCRv6 small GPU", health: "/api/ocr-small/health", endpoint: "/api/ocr-small/ocr" },
  ocr_small_cpu: { label: "PP-OCRv6 small CPU", health: "/api/ocr-small-cpu/health", endpoint: "/api/ocr-small-cpu/ocr" }
};

const state = { file: null, base64: null, results: {}, active: null, models: {} };
const $ = (id) => document.getElementById(id);

function formatBytes(bytes) {
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes, index = 0;
  while (value >= 1024 && index < units.length - 1) { value /= 1024; index++; }
  return `${value.toFixed(index ? 1 : 0)} ${units[index]}`;
}

async function checkServices() {
  const container = $("service-status");
  container.innerHTML = "";
  await Promise.all(Object.entries(engines).map(async ([key, engine]) => {
    const item = document.createElement("span");
    item.className = "status";
    item.textContent = `${engine.label} · 检查中`;
    container.appendChild(item);
    try {
      const response = await fetch(engine.health, { signal: AbortSignal.timeout(5000) });
      if (!response.ok) throw new Error(String(response.status));
      item.classList.add("ok");
      item.textContent = `${engine.label} · 在线`;
    } catch {
      item.classList.add("bad");
      item.textContent = `${engine.label} · 离线`;
    }
  }));
}

async function refreshModelStates() {
  const list = $("model-manager-list");
  try {
    const response = await fetch("/api/manage/models", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.models = (await response.json()).models || {};
    list.innerHTML = "";
    Object.entries(engines).forEach(([key, engine]) => {
      const model = state.models[key] || {};
      const row = document.createElement("div");
      row.className = "model-row";
      const label = model.ready ? "已加载" : model.loading ? "加载中" : model.running ? "启动中" : "已卸载";
      const stateClass = model.ready ? "ready" : model.running ? "loading" : "";
      row.innerHTML = `<div class="model-name"><strong>${escapeHtml(engine.label)}</strong><span class="model-state ${stateClass}">${label}</span></div>`;
      const button = document.createElement("button");
      button.className = `model-action ${model.running ? "unload" : "load"}`;
      button.textContent = model.running ? "卸载" : "加载";
      if (model.loading) button.textContent = "加载中…";
      button.disabled = Boolean(model.loading);
      button.onclick = model.loading ? null : () => changeModelState(key, model.running ? "unload" : "load", button);
      row.appendChild(button);
      list.appendChild(row);
    });
  } catch (error) {
    list.innerHTML = `<span class="model-state score-low">管理服务不可用：${escapeHtml(error.message)}</span>`;
  }
}

function getControlToken() {
  let token = sessionStorage.getItem("paddleocr-control-token");
  if (!token) {
    token = prompt("请输入模型管理密码：") || "";
    if (token) sessionStorage.setItem("paddleocr-control-token", token);
  }
  return token;
}

async function changeModelState(key, action, button) {
  const verb = action === "load" ? "加载" : "卸载";
  if (action === "unload" && !confirm(`确定卸载 ${engines[key].label}？正在执行的识别会中断。`)) return;
  const token = getControlToken();
  if (!token) return;
  button.disabled = true;
  button.textContent = `${verb}中…`;
  try {
    const response = await fetch(`/api/manage/models/${key}/${action}`, {
      method: "POST",
      headers: { "X-Control-Token": token }
    });
    const payload = await response.json();
    if (!response.ok) {
      if (response.status === 401) sessionStorage.removeItem("paddleocr-control-token");
      throw new Error(payload.error || `HTTP ${response.status}`);
    }
    if (action === "unload") {
      const checkbox = document.querySelector(`input[name="engine"][value="${key}"]`);
      if (checkbox) checkbox.checked = false;
    } else {
      await waitForModelReady(key, button);
    }
  } catch (error) {
    alert(`${verb}失败：${error.message}`);
  } finally {
    await refreshModelStates();
    await checkServices();
  }
}

async function waitForModelReady(key, button) {
  const deadline = Date.now() + 8 * 60 * 1000;
  while (Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, 2000));
    await refreshModelStates();
    const model = state.models[key] || {};
    if (model.ready) return;
    if (model.error) throw new Error(model.error);
    button.textContent = model.running ? "初始化中…" : "启动中…";
  }
  throw new Error("模型启动超时，请查看容器日志");
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

async function selectFile(file) {
  if (!file) return;
  if (file.size > 100 * 1024 * 1024) return alert("文件不能超过 100MB");
  state.file = file;
  state.base64 = await fileToBase64(file);
  $("file-meta").textContent = `${file.name} · ${formatBytes(file.size)}`;
  $("run-button").disabled = false;
  const url = URL.createObjectURL(file);
  $("preview-stage").innerHTML = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf")
    ? `<iframe src="${url}" title="PDF preview"></iframe>`
    : `<img src="${url}" alt="票据预览">`;
}

function requestBody(key) {
  const isPdf = state.file.type === "application/pdf" || state.file.name.toLowerCase().endsWith(".pdf");
  const body = {
    file: state.base64,
    fileType: isPdf ? 0 : 1,
    visualize: $("visualize").checked
  };
  // PP-OCR initializes its document-orientation component.
  body.useDocOrientationClassify = $("orientation").checked;
  // Chinese invoices can receive a low-confidence page-sized `table` box.
  // 0.54 filters that box while retaining the two genuine table regions in
  // our invoice regression sample.
  if (key === "structure") body.layoutThreshold = 0.54;
  // Seal recognition is optional, so do not send the switch.
  if (!key.startsWith("ocr")) body.returnMarkdownImages = false;
  return body;
}

async function runEngine(key) {
  const started = performance.now();
  try {
    const response = await fetch(engines[key].endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(requestBody(key))
    });
    const data = await response.json();
    if (!response.ok || (data.errorCode && data.errorCode !== 0)) throw new Error(data.errorMsg || `HTTP ${response.status}`);
    return { ok: true, elapsed: performance.now() - started, data };
  } catch (error) {
    return { ok: false, elapsed: performance.now() - started, error: String(error.message || error) };
  }
}

async function runAll() {
  await refreshModelStates();
  const selected = [...document.querySelectorAll('input[name="engine"]:checked')].map(node => node.value);
  if (!selected.length) return alert("请至少选择一条识别路径");
  const unavailable = selected.filter(key => !state.models[key]?.ready);
  if (unavailable.length) return alert(`请先加载模型：${unavailable.map(key => engines[key].label).join("、")}`);
  $("run-button").disabled = true;
  $("run-button").textContent = "识别中…";
  $("run-summary").textContent = `${selected.length} 个模型正在运行`;
  state.results = {};
  renderTabs();

  const entries = await Promise.all(selected.map(async key => [key, await runEngine(key)]));
  state.results = Object.fromEntries(entries);
  state.active = selected[0];
  renderTabs();
  renderResult();
  const total = Math.max(...entries.map(([, result]) => result.elapsed));
  $("run-summary").textContent = `完成 · ${(total / 1000).toFixed(1)} 秒`;
  $("run-button").disabled = false;
  $("run-button").textContent = "再次对比识别";
  checkServices();
}

function renderTabs() {
  const tabs = $("result-tabs");
  tabs.innerHTML = "";
  Object.keys(state.results).forEach(key => {
    const button = document.createElement("button");
    const result = state.results[key];
    button.className = key === state.active ? "active" : "";
    button.textContent = `${engines[key].label} · ${result.ok ? (result.elapsed / 1000).toFixed(1) + "s" : "失败"}`;
    button.onclick = () => { state.active = key; renderTabs(); renderResult(); };
    tabs.appendChild(button);
  });
}

function renderResult() {
  const panel = $("result-panel");
  const result = state.results[state.active];
  if (!result) { panel.innerHTML = '<p class="muted">暂无结果</p>'; return; }
  if (!result.ok) {
    panel.innerHTML = `<div class="result-head"><strong>${engines[state.active].label}</strong><span>失败</span></div><div class="error-card"></div>`;
    panel.querySelector(".error-card").textContent = result.error;
    return;
  }

  const content = state.active.startsWith("ocr")
    ? `${renderInvoiceSummary(result.data, "PP-OCRv6 + 坐标规则")}${renderOcrList(result.data)}`
    : state.active === "structure"
      ? renderStructureResult(result.data)
      : renderDocumentMarkdown(result.data);
  panel.innerHTML = `<div class="result-head"><strong>${engines[state.active].label}</strong><span>${(result.elapsed / 1000).toFixed(2)} 秒</span></div>${content}${renderRawDetails(result.data)}`;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;"
  })[character]);
}

function inlineMarkdown(value) {
  return escapeHtml(value)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}

function splitTableRow(line) {
  return line.trim().replace(/^\||\|$/g, "").split("|").map(cell => cell.trim());
}

function renderMarkdown(markdown) {
  const lines = String(markdown || "").replace(/\r/g, "").split("\n");
  const output = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    const next = lines[index + 1] || "";
    if (!line.trim()) { index++; continue; }
    if (/^\s*\|.+\|\s*$/.test(line) && /^\s*\|?\s*:?-{3,}/.test(next)) {
      const headers = splitTableRow(line);
      index += 2;
      const rows = [];
      while (index < lines.length && /^\s*\|.+\|\s*$/.test(lines[index])) rows.push(splitTableRow(lines[index++]));
      output.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${headers.map(cell => `<th>${inlineMarkdown(cell)}</th>`).join("")}</tr></thead><tbody>${rows.map(row => `<tr>${row.map(cell => `<td>${inlineMarkdown(cell)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) { const level = Math.min(heading[1].length + 1, 6); output.push(`<h${level}>${inlineMarkdown(heading[2])}</h${level}>`); index++; continue; }
    if (/^\s*[-*+]\s+/.test(line)) {
      const items = [];
      while (index < lines.length && /^\s*[-*+]\s+/.test(lines[index])) items.push(lines[index++].replace(/^\s*[-*+]\s+/, ""));
      output.push(`<ul>${items.map(item => `<li>${inlineMarkdown(item)}</li>`).join("")}</ul>`);
      continue;
    }
    output.push(`<p>${inlineMarkdown(line)}</p>`);
    index++;
  }
  return output.join("");
}

function renderDocumentMarkdown(payload, transform = value => value) {
  const pages = payload?.result?.layoutParsingResults || [];
  const documents = pages.map((page, index) => ({ index: index + 1, text: transform(page?.markdown?.text || "") })).filter(page => page.text.trim());
  if (!documents.length) return '<div class="empty-state">模型没有返回可显示的 Markdown。</div>';
  return `<section class="document-view">${documents.map(page => `<div class="page-block"><div class="page-label">第 ${page.index} 页</div><div class="markdown-body">${renderMarkdown(page.text)}</div></div>`).join("")}</section>`;
}

function normalizeStructureMarkdown(markdown) {
  const documentNode = new DOMParser().parseFromString(String(markdown || ""), "text/html");
  documentNode.querySelectorAll("table").forEach(table => {
    const rows = [...table.querySelectorAll("tr")].map(row =>
      [...row.querySelectorAll(":scope > th, :scope > td")].map(cell =>
        cell.textContent.trim().replace(/\|/g, "\\|")
      )
    ).filter(row => row.length);
    if (!rows.length) return table.remove();
    const width = Math.max(...rows.map(row => row.length));
    const normalized = rows.map(row => [...row, ...Array(Math.max(0, width - row.length)).fill("")]);
    const tableMarkdown = [
      `| ${normalized[0].join(" | ")} |`,
      `| ${Array(width).fill("---").join(" | ")} |`,
      ...normalized.slice(1).map(row => `| ${row.join(" | ")} |`)
    ].join("\n");
    table.replaceWith(documentNode.createTextNode(`\n${tableMarkdown}\n`));
  });
  documentNode.querySelectorAll("img").forEach(image => image.remove());
  return documentNode.body.textContent.replace(/\n{3,}/g, "\n\n").trim();
}

function structureOcrPayload(payload) {
  const pages = payload?.result?.layoutParsingResults || [];
  return {
    result: {
      ocrResults: pages.map(page => ({
        prunedResult: page?.prunedResult?.overall_ocr_res || {}
      }))
    }
  };
}

function extractInvoiceFields(payload) {
  const page = payload?.result?.layoutParsingResults?.[0]?.prunedResult
    || payload?.result?.ocrResults?.[0]?.prunedResult
    || {};
  const ocr = page.overall_ocr_res || {};
  const ocrData = Object.keys(ocr).length ? ocr : page;
  const entries = (ocrData.rec_texts || []).map((text, index) => {
    const box = (ocrData.rec_boxes || [])[index] || [];
    return { text: String(text).trim(), box, x: (Number(box[0]) + Number(box[2])) / 2, y: (Number(box[1]) + Number(box[3])) / 2 };
  });
  const width = Number(page.width) || Math.max(1, ...entries.map(item => Number(item.box?.[2]) || 0));
  const valueAfter = (pattern) => {
    const match = entries.map(item => item.text).join("\n").match(pattern);
    return match?.[1]?.trim() || "";
  };
  const named = entries.filter(item => /^名称[：:]/.test(item.text));
  const taxIds = entries.filter(item => /纳税人识别号[：:]/.test(item.text));
  const noteLabel = entries.find(item => item.text === "备注");
  const issuerEntry = entries.find(item => /开票人[：:]/.test(item.text));
  const lowercaseTotalEntry = entries.find(item => /[（(]小写[）)]/.test(item.text));
  const noteTop = Number(lowercaseTotalEntry?.box?.[3]) - 8;
  const noteBottom = Number(issuerEntry?.box?.[1]) || Number(page.height) || Infinity;
  const noteEntries = noteLabel && Number.isFinite(noteTop)
    ? entries.filter(item => item !== noteLabel
      && Number(item.box?.[1]) >= noteTop
      && Number(item.box?.[3]) < noteBottom)
    : [];
  const noteLines = noteEntries
    .sort((a, b) => a.y - b.y || a.x - b.x)
    .reduce((lines, item) => {
      const line = lines[lines.length - 1];
      if (!line || Math.abs(item.y - line.y) > 14) lines.push({ y: item.y, entries: [item] });
      else line.entries.push(item);
      return lines;
    }, [])
    .map(line => line.entries.sort((a, b) => a.x - b.x).map(item => item.text).join(" "));
  const standaloneNote = entries.find(item => item.y > (Number(page.height) || 1) * .7 && /^\d{8,}$/.test(item.text));
  const headerY = entries.find(item => item.text === "项目名称")?.y;
  const totalY = entries.find(item => item.text === "合")?.y;
  const detailHeaders = new Set(["项目名称", "规格型号", "单位", "数量", "单价", "金额", "税率/征收率", "税额", "金额税率/征收率"]);
  const detail = Number.isFinite(headerY) && Number.isFinite(totalY)
    ? entries.filter(item => item.y > headerY + 8 && item.y < totalY - 20 && !detailHeaders.has(item.text))
    : [];
  const headerCenter = (label, fallback) => entries.find(item => item.text === label)?.x || width * fallback;
  const centers = [
    headerCenter("项目名称", .10), headerCenter("规格型号", .28), headerCenter("单位", .39),
    headerCenter("数量", .52), headerCenter("单价", .64), headerCenter("金额", .75),
    headerCenter("税率/征收率", .84), headerCenter("税额", .97)
  ];
  const boundaries = centers.slice(0, -1).map((center, index) => (center + centers[index + 1]) / 2);
  const columnIndex = x => boundaries.findIndex(boundary => x < boundary) < 0 ? centers.length - 1 : boundaries.findIndex(boundary => x < boundary);
  const anchorYs = detail
    .filter(item => columnIndex(item.x) >= 5 && /^[-¥￥]?[\d,.]+%?$/.test(item.text))
    .map(item => item.y)
    .sort((a, b) => a - b)
    .reduce((groups, y) => {
      const group = groups[groups.length - 1];
      if (!group || Math.abs(y - group.reduce((a, b) => a + b, 0) / group.length) > 20) groups.push([y]);
      else group.push(y);
      return groups;
    }, [])
    .map(group => group.reduce((a, b) => a + b, 0) / group.length);
  const items = anchorYs.map(anchorY => {
    const cells = Array.from({ length: centers.length }, () => []);
    detail.filter(item => Math.abs(item.y - anchorY) <= 22).forEach(item => cells[columnIndex(item.x)].push(item));
    const values = cells.map(cell => cell.sort((a, b) => a.y - b.y || a.x - b.x).map(item => item.text).join(" "));
    return { name: values[0], specification: values[1], unit: values[2], quantity: values[3], unitPrice: values[4], amount: values[5], taxRate: values[6], taxAmount: values[7] };
  }).filter(item => item.name || item.amount || item.taxAmount);
  return {
    type: entries.find(item => /发票/.test(item.text))?.text || "",
    number: valueAfter(/发票号码[：:]\s*([^\n]+)/),
    date: valueAfter(/开票日期[：:]\s*([^\n]+)/),
    buyerName: (named.find(item => item.x < width / 2)?.text || "").replace(/^名称[：:]\s*/, ""),
    buyerTaxId: (taxIds.find(item => item.x < width / 2)?.text || "").replace(/^.*纳税人识别号[：:]\s*/, ""),
    sellerName: (named.find(item => item.x >= width / 2)?.text || "").replace(/^名称[：:]\s*/, ""),
    sellerTaxId: (taxIds.find(item => item.x >= width / 2)?.text || "").replace(/^.*纳税人识别号[：:]\s*/, ""),
    items,
    total: valueAfter(/[（(]小写[）)]\s*[¥￥]?\s*([^\n]+)/),
    totalUppercase: entries.find(item => /[圆元].*[角分]/.test(item.text))?.text || "",
    note: noteLines.join("\n") || standaloneNote?.text || "",
    issuer: valueAfter(/开票人[：:]\s*([^\n]+)/)
  };
}

function renderInvoiceSummary(payload, engineLabel = "PP-StructureV3 + 坐标解析") {
  const data = extractInvoiceFields(payload);
  const field = (label, value) => `<div class="invoice-field"><span>${label}</span><strong>${escapeHtml(value || "未识别")}</strong></div>`;
  const itemRows = (data.items || []).map(item => `<tr><td>${escapeHtml(item.name)}</td><td>${escapeHtml(item.specification)}</td><td>${escapeHtml(item.unit)}</td><td>${escapeHtml(item.quantity)}</td><td>${escapeHtml(item.unitPrice)}</td><td>${escapeHtml(item.amount)}</td><td>${escapeHtml(item.taxRate)}</td><td>${escapeHtml(item.taxAmount)}</td></tr>`).join("");
  return `<section class="invoice-summary">
    <div class="invoice-summary-head"><div><span class="eyebrow">自动字段抽取</span><h3>${escapeHtml(data.type || "发票摘要")}</h3></div><span class="extract-badge">${escapeHtml(engineLabel)}</span></div>
    <div class="invoice-grid">${field("发票号码", data.number)}${field("开票日期", data.date)}${field("购买方", data.buyerName)}${field("购买方税号", data.buyerTaxId)}${field("销售方", data.sellerName)}${field("销售方税号", data.sellerTaxId)}</div>
    <div class="invoice-items"><table class="ocr-table"><thead><tr><th>项目名称</th><th>规格型号</th><th>单位</th><th>数量</th><th>单价</th><th>金额</th><th>税率</th><th>税额</th></tr></thead><tbody>${itemRows || '<tr><td colspan="8" class="empty-state">未提取到商品明细</td></tr>'}</tbody></table></div>
    <div class="invoice-grid compact">${field("价税合计（小写）", data.total)}${field("价税合计（大写）", data.totalUppercase)}${field("备注", data.note)}${field("开票人", data.issuer)}</div>
  </section>`;
}

function renderStructureResult(payload) {
  return `${renderInvoiceSummary(payload)}${renderDocumentMarkdown(payload, normalizeStructureMarkdown)}
    <details class="raw-details structure-ocr" open>
      <summary>文字补全 · PP-StructureV3 全页 OCR</summary>
      ${renderOcrList(structureOcrPayload(payload))}
    </details>`;
}

function renderOcrList(payload) {
  const pages = payload?.result?.ocrResults || [];
  const sections = pages.map((page, pageIndex) => {
    const pruned = page?.prunedResult || {};
    const texts = pruned.rec_texts || [];
    const scores = pruned.rec_scores || [];
    const boxes = pruned.rec_boxes || pruned.rec_polys || [];
    const rows = texts.map((text, index) => {
      const confidence = Number(scores[index]);
      const scoreText = Number.isFinite(confidence) ? `${(confidence * 100).toFixed(1)}%` : "—";
      const scoreClass = confidence >= .9 ? "score-high" : confidence >= .7 ? "score-mid" : "score-low";
      const position = Array.isArray(boxes[index]) ? boxes[index].flat(Infinity).map(value => Math.round(Number(value))).join(", ") : "—";
      return `<tr><td class="row-number">${index + 1}</td><td class="ocr-text">${escapeHtml(text)}</td><td><span class="score ${scoreClass}">${scoreText}</span></td><td class="position">${escapeHtml(position)}</td></tr>`;
    }).join("");
    return `<div class="page-block"><div class="page-label">第 ${pageIndex + 1} 页 · ${texts.length} 条文字</div><div class="ocr-table-wrap"><table class="ocr-table"><thead><tr><th>#</th><th>识别文字</th><th>置信度</th><th>位置坐标</th></tr></thead><tbody>${rows || '<tr><td colspan="4" class="empty-state">未识别到文字</td></tr>'}</tbody></table></div></div>`;
  }).join("");
  return `<section class="ocr-list">${sections || '<div class="empty-state">模型没有返回文字结果。</div>'}</section>`;
}

function renderRawDetails(payload) {
  return `<details class="raw-details"><summary>开发者数据 · 原始 JSON</summary><pre>${escapeHtml(JSON.stringify(payload, null, 2))}</pre></details>`;
}

function clearAll() {
  state.results = {}; state.active = null;
  renderTabs(); renderResult();
  $("run-summary").textContent = "";
}

const dropZone = $("drop-zone");
$("file-input").addEventListener("change", event => selectFile(event.target.files[0]));
["dragenter", "dragover"].forEach(type => dropZone.addEventListener(type, event => { event.preventDefault(); dropZone.classList.add("dragging"); }));
["dragleave", "drop"].forEach(type => dropZone.addEventListener(type, event => { event.preventDefault(); dropZone.classList.remove("dragging"); }));
dropZone.addEventListener("drop", event => selectFile(event.dataTransfer.files[0]));
$("run-button").addEventListener("click", runAll);
$("clear-button").addEventListener("click", clearAll);
$("copy-button").addEventListener("click", async () => {
  const result = state.results[state.active];
  if (result) await navigator.clipboard.writeText(JSON.stringify(result.ok ? result.data : { error: result.error }, null, 2));
});
$("refresh-models").addEventListener("click", refreshModelStates);
checkServices();
refreshModelStates();
setInterval(checkServices, 30000);
setInterval(refreshModelStates, 15000);

"use strict";

const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="agent-token"]').content;
let catalog = {}, conversation = null, activeJob = null, selectedExample = null, polling = null, submitting = false;
const turns = new Map();
const modeNames = {fill: "代码补全", generate: "程序生成", repair: "代码修复"};

async function api(path, body) {
  const response = await fetch(path, {method: body === undefined ? "GET" : "POST", headers: {"X-Agent-Token": token, ...(body === undefined ? {} : {"Content-Type": "application/json"})}, body: body === undefined ? undefined : JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败，请重试。");
  return data;
}

function node(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
}

function notice(message = "") { $("notice").textContent = message; $("notice").hidden = !message; }
function toast(message) {
  $("toast").textContent = message; $("toast").hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { $("toast").hidden = true; }, 1800);
}

function scrollBottom(force = false) {
  const scroll = $("chat-scroll");
  if (force || scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 190) scroll.scrollTop = scroll.scrollHeight;
}

function resizeInput() { $("message").style.height = "auto"; $("message").style.height = Math.min($("message").scrollHeight, 230) + "px"; updateControls(); }
function updateControls() {
  const running = Boolean(activeJob);
  $("send").hidden = running; $("stop").hidden = !running;
  $("send").disabled = submitting || !$("message").value.trim();
  $("model").disabled = running || submitting; $("mode").disabled = running || submitting; $("new-chat").disabled = running || submitting;
  document.querySelectorAll("#history button").forEach(button => { button.disabled = running; });
  $("working-label").textContent = running ? "正在处理" : "";
}

function historyList(items) {
  $("history").replaceChildren();
  if (!items.length) $("history").append(node("p", "no-history", "你的对话会保留在本机"));
  for (const item of items) {
    const button = node("button", item.id === conversation ? "active" : "", item.title || "Java 对话");
    button.title = item.title; button.onclick = () => openConversation(item.id); button.disabled = Boolean(activeJob);
    $("history").append(button);
  }
}

async function refreshState() {
  const state = await api("/api/state");
  catalog = state.examples; historyList(state.conversations);
  $("version").textContent = "v" + state.version;
  for (const model of state.models) {
    const option = [...$("model").options].find(item => item.value === model.id);
    option.disabled = !model.available; option.textContent = model.label + (model.available ? "" : " · 未准备");
  }
  if (!state.models.some(item => item.id === $("model").value && item.available)) {
    const available = state.models.find(item => item.available);
    if (available) $("model").value = available.id;
  }
  if (!state.jdk_available) notice("没有找到 JDK，请先在 config.json 中配置 javac 和 java 的路径。");
  else if (!state.models.some(item => item.available)) notice("本地模型尚未准备。请先按 README 下载 GGUF，再刷新页面。");
  return state;
}

async function copyCode(value, button) {
  try {
    await navigator.clipboard.writeText(value);
    const old = button.textContent; button.textContent = "已复制 ✓";
    setTimeout(() => { button.textContent = old; }, 1600);
  } catch (_) { toast("浏览器未允许剪贴板，请选中代码复制。"); }
}

function codeBlock(filename, value) {
  const block = node("div", "code-block"), header = node("div", "code-header");
  header.append(node("span", "", filename));
  const copy = node("button", "copy-button", "复制代码"); copy.setAttribute("aria-label", "复制 " + filename);
  copy.onclick = () => copyCode(value, copy); header.append(copy);
  const pre = node("pre"), code = node("code", "", value.trimEnd()); pre.append(code); block.append(header, pre);
  return block;
}

function createTurn(job) {
  if (turns.has(job.id)) return turns.get(job.id);
  $("welcome").hidden = true;
  const container = node("article", "turn");
  const user = node("div", "user-message"), bubble = node("div", "user-bubble", job.message || "");
  user.append(bubble);
  const assistant = node("div", "assistant"), icon = node("img", "assistant-icon"); icon.src = "/icon.svg"; icon.alt = "";
  const content = node("div", "assistant-content"), name = node("div", "assistant-name", "机房 Agent");
  const status = node("div", "task-status running", "正在准备本地模型…"), stream = node("pre", "stream"), result = node("div");
  content.append(name, status, stream, result); assistant.append(icon, content); container.append(user, assistant); $("messages").append(container);
  const turn = {container, status, stream, result, events: [], text: "", cursor: 0, finalized: false}; turns.set(job.id, turn);
  return turn;
}

function finishTurn(turn, job) {
  if (turn.finalized) return;
  turn.finalized = true; turn.stream.hidden = true;
  const result = job.result || {}, success = ["passed", "compiled_only"].includes(job.status);
  const statusText = {passed: "编译与运行通过", compiled_only: "编译通过 · 未运行测试", failed: "未通过验证", error: "任务未完成", cancelled: "已停止生成", interrupted: "任务已中断"};
  turn.status.className = "task-status " + (success ? "finished" : "failed");
  turn.status.textContent = statusText[job.status] || "任务结束";
  const files = result.files || {};
  if (Object.keys(files).length) {
    turn.result.append(node("p", "response-copy", success ? "完整代码如下，可以直接复制。你也可以继续发消息修改。" : "这是最后一轮代码，仍需处理下方的验证问题。"));
    for (const [name, code] of Object.entries(files)) turn.result.append(codeBlock(name, code));
  } else if (turn.text.trim() && job.status !== "cancelled") {
    turn.result.append(codeBlock("模型输出", turn.text));
  }
  if (!success && (job.error || result.diagnostics)) turn.result.append(node("div", "error-message", job.error || result.diagnostics));
  const meta = [modeNames[job.mode], job.model === "primary" ? "Qwen 3B" : "Qwen 1.5B"];
  if (result.seconds != null) meta.push(result.seconds.toFixed(1) + " 秒");
  if (result.repairs_used) meta.push("自动修复 " + result.repairs_used + " 次");
  turn.result.append(node("div", "meta-row", meta.filter(Boolean).join(" · ")));
  const details = node("details", "validation"), summary = node("summary", "", "验证过程"), body = node("div", "validation-body");
  let lastStatus = "";
  for (const event of turn.events.filter(value => value.kind === "status")) {
    if (event.text !== lastStatus) body.append(node("p", "", event.text)); lastStatus = event.text;
  }
  const validation = result.validation;
  if (validation) {
    if (validation.diagnostics) body.append(node("pre", "", validation.diagnostics));
    for (const [name, run] of Object.entries(validation.runs || {})) {
      body.append(node("p", "", name + " · 退出码 " + run.returncode));
      if (run.stdout || run.stderr) body.append(node("pre", "", (run.stdout || "") + (run.stderr || "")));
    }
    if (validation.tests_skipped) body.append(node("p", "", "仅做编译检查：" + validation.skip_reason));
  }
  details.append(summary, body); turn.result.append(details);
}

function applyJob(job) {
  const turn = createTurn(job);
  for (const event of job.events || []) {
    turn.events.push(event);
    if (event.kind === "status") {
      turn.status.textContent = event.text;
      if (event.text === "首次生成" || event.text.startsWith("自动修复 ")) turn.text = "";
    } else if (event.kind === "token") turn.text += event.text;
  }
  turn.cursor = job.cursor || turn.cursor;
  if (job.status === "running") {
    turn.stream.textContent = turn.text;
    turn.stream.scrollTop = turn.stream.scrollHeight;
  } else finishTurn(turn, job);
  return turn;
}

async function pollJob(id) {
  clearTimeout(polling);
  try {
    const turn = turns.get(id), job = await api("/api/jobs/" + id + "?after=" + (turn?.cursor || 0));
    const scroll = $("chat-scroll"), following = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 190;
    applyJob(job); scrollBottom(following);
    if (job.status === "running") polling = setTimeout(() => pollJob(id), 650);
    else {
      activeJob = null; updateControls(); await refreshState();
      if (job.status === "passed" || job.status === "compiled_only") toast("代码已准备好");
    }
  } catch (error) {
    notice("连接暂时中断，正在重试。" + error.message);
    polling = setTimeout(() => pollJob(id), 2500);
  }
}

async function openConversation(id) {
  if (activeJob && conversation && id !== conversation) return;
  try {
    notice(); clearTimeout(polling); conversation = id; turns.clear(); $("messages").replaceChildren(); $("sidebar").classList.remove("open");
    const data = await api("/api/conversations/" + id);
    if (!data.jobs.length) { newChat(); return; }
    $("chat-title").textContent = data.jobs[0].title;
    for (const job of data.jobs) { applyJob(job); if (job.status === "running") activeJob = job.id; }
    sessionStorage.setItem("java-conversation", id); scrollBottom(true); await refreshState(); updateControls();
    if (activeJob) pollJob(activeJob);
  } catch (error) { notice(error.message); }
}

function newChat() {
  if (activeJob) return;
  conversation = selectedExample = null; turns.clear(); $("messages").replaceChildren(); $("welcome").hidden = false;
  $("message").value = ""; $("example-note").hidden = true; $("chat-title").textContent = "新的对话";
  $("sidebar").classList.remove("open"); sessionStorage.removeItem("java-conversation"); notice(); resizeInput();
  refreshState().catch(error => notice(error.message)); $("message").focus();
}

async function send() {
  const message = $("message").value.trim(); if (!message || activeJob || submitting) return;
  submitting = true; updateControls(); notice();
  try {
    const job = await api("/api/chat", {message, model: $("model").value, mode: $("mode").value, conversation_id: conversation, example: selectedExample});
    conversation = job.conversation_id; activeJob = job.id; sessionStorage.setItem("java-conversation", conversation);
    $("chat-title").textContent = job.title; createTurn({...job, message});
    $("message").value = ""; selectedExample = null; $("example-note").hidden = true;
    resizeInput(); scrollBottom(true); await refreshState(); updateControls(); pollJob(job.id);
  } catch (error) { notice(error.message); }
  finally { submitting = false; updateControls(); }
}

$("message").addEventListener("input", () => {
  if (selectedExample && $("message").value !== catalog[selectedExample]?.message) { selectedExample = null; $("example-note").hidden = true; }
  resizeInput();
});
$("message").addEventListener("keydown", event => { if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) { event.preventDefault(); send(); } });
$("send").onclick = send;
$("stop").onclick = async () => {
  if (!activeJob) return;
  $("stop").disabled = true;
  try { await api("/api/jobs/" + activeJob + "/cancel", {}); } catch (error) { notice(error.message); }
  finally { $("stop").disabled = false; }
};
$("new-chat").onclick = newChat;
$("menu").onclick = () => $("sidebar").classList.toggle("open");
$("help").onclick = () => $("help-dialog").showModal();
$("close-help").onclick = $("help-done").onclick = () => $("help-dialog").close();
$("clear-example").onclick = () => { selectedExample = null; $("example-note").hidden = true; };
document.querySelectorAll("[data-example]").forEach(button => { button.onclick = () => {
  if (activeJob) return;
  const key = button.dataset.example; if (!catalog[key]) return;
  selectedExample = key; $("message").value = catalog[key].message; $("example-note").hidden = false;
  $("mode").value = "auto"; resizeInput(); $("message").focus();
}; });
document.addEventListener("keydown", event => { if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "n" && !activeJob) { event.preventDefault(); newChat(); } });

(async () => {
  try {
    const state = await refreshState();
    if (state.active_job) { const job = await api("/api/jobs/" + state.active_job); activeJob = job.id; await openConversation(job.conversation_id); }
    else {
      const saved = sessionStorage.getItem("java-conversation");
      if (saved && state.conversations.some(item => item.id === saved)) await openConversation(saved);
    }
    updateControls();
  } catch (error) { notice("无法连接本地服务。" + error.message); }
})();

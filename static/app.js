// Genie web page. All server text is added with textContent, so it can never run as HTML.
const $ = (id) => document.getElementById(id);
const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const rupees = (n) => "₹" + n.toLocaleString("en-IN");
const words = (s) => s.toLowerCase().replaceAll("_", " ");
let conversationId = null, busy = false, signingUp = false, orderStream = null, profile = null;

function el(tag, className = "", text = "", ...children) {
  const node = document.createElement(tag);
  node.className = className;
  if (text) node.textContent = text;
  node.append(...children);
  return node;
}

async function api(path, method = "GET", body) {
  const res = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error?.message || "Something went wrong. Please try again.");
  return data;
}

// ---- Login and profile ----
for (const id of ["signup-profile", "profile-fields"]) $(id).append($("profile-template").content.cloneNode(true));

function readProfile(form) {
  const f = new FormData(form);
  return { city: f.get("city"), address: f.get("address"), diet: f.get("diet"), budget: Number(f.get("budget")), allergens: f.getAll("allergens") };
}

function setMode(signup) {
  signingUp = signup;
  document.querySelectorAll(".signup-only").forEach((n) => {
    n.hidden = !signup;
    n.querySelectorAll("input, select").forEach((i) => (i.disabled = !signup));
  });
  $("auth-form").elements.name.required = signup;
  $("auth-title").textContent = $("auth-submit").textContent = signup ? "Create account" : "Log in";
  $("auth-switch").textContent = signup ? "Have an account? Log in" : "New here? Create an account";
  $("auth-error").textContent = "";
}
$("auth-switch").onclick = () => setMode(!signingUp);
$("auth-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const login = { email: f.get("email"), password: f.get("password") };
  try {
    if (signingUp) await api("/api/auth/signup", "POST", { ...login, name: f.get("name"), ...readProfile(e.target) });
    else await api("/api/auth/login", "POST", login);
    await start();
  } catch (err) { $("auth-error").textContent = err.message; }
};
$("logout").onclick = async () => { await api("/api/auth/logout", "POST"); location.reload(); };

$("open-profile").onclick = () => {
  const form = $("profile-form").elements;
  for (const key of ["city", "address", "diet", "budget"]) form[key].value = profile[key];
  form.allergens.forEach((box) => (box.checked = profile.allergens.includes(box.value)));
  $("profile-error").textContent = "";
  $("profile-dialog").showModal();
};
$("profile-form").onsubmit = async (e) => {
  e.preventDefault();
  try {
    showProfile(await api("/api/profile", "PUT", readProfile(e.target)));
    $("profile-dialog").close();
    refreshCart();
  } catch (err) { $("profile-error").textContent = err.message; }
};
function showProfile(p) {
  profile = p;
  $("who").textContent = `${p.name}, ${p.city}, ${p.diet}${p.allergens.length ? ", no " + p.allergens.map(words).join(", ") : ""}`;
}
document.querySelectorAll("dialog .close").forEach((b) => (b.onclick = () => b.closest("dialog").close()));

$("open-connect").onclick = async () => {
  const { token } = await api("/api/mcp-token", "POST");
  $("connect-config").textContent = JSON.stringify({ mcpServers: { twiggy: { command: "npx",
    args: ["-y", "mcp-remote", location.origin + "/mcp", "--header", "Authorization:${AUTH}"], env: { AUTH: "Bearer " + token } } } }, null, 2);
  $("connect-dialog").showModal();
};
$("copy-config").onclick = async () => {
  await navigator.clipboard.writeText($("connect-config").textContent);
  $("copy-config").textContent = "Copied";
  setTimeout(() => ($("copy-config").textContent = "Copy"), 1500);
};

// ---- Cart and orders ----
function cartRows(cart) {
  const rows = cart.items.map((i) => el("div", "row", "", el("span", "", `${i.quantity} × ${i.name}`), el("span", "", rupees(i.line_total))));
  return [...rows, el("div", "row total", "", el("span", "", "Total"), el("span", "", rupees(cart.total)))];
}

async function refreshCart() {
  const cart = await api("/api/cart");
  if (!cart.items.length) return $("cart").replaceChildren(el("p", "muted", "Empty. Ask Genie for something to eat."));
  const change = async (item, quantity) => {
    try { await api("/api/cart/items", "POST", { dish_id: item.dish_id, quantity, mode: "set" }); }
    catch (err) { addMessage("failed", err.message); }
    refreshCart();
  };
  const rows = cart.items.map((i) => {
    const minus = el("button", "", "−"), plus = el("button", "", "+");
    minus.ariaLabel = `One less ${i.name}`; plus.ariaLabel = `One more ${i.name}`;
    minus.onclick = () => change(i, i.quantity - 1); plus.onclick = () => change(i, i.quantity + 1);
    return el("div", "row", "", el("span", "", i.name), el("span", "qty", "", minus, el("span", "", String(i.quantity)), plus, el("span", "", rupees(i.line_total))));
  });
  $("cart").replaceChildren(el("p", "muted", `${cart.restaurant_name}, about ${cart.eta_minutes} min`), ...rows,
    el("div", "row total", "", el("span", "", "Total"), el("span", "", rupees(cart.total))));
}

async function refreshOrders() {
  const orders = await api("/api/orders");
  if (!orders.length) return $("orders").replaceChildren(el("p", "muted", "No orders yet."));
  $("orders").replaceChildren(...orders.slice(0, 5).map((o) => {
    const box = el("div", "order", "", el("div", "row", "", el("strong", "", o.restaurant_name), el("span", "", rupees(o.total))),
      el("p", "muted", o.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")));
    if (o.status !== "CANCELLED") box.append(el("div", "steps", "", ...STEPS.map((_, n) => el("i", n <= STEPS.indexOf(o.status) ? "done" : ""))));
    const line = el("div", "row", "", el("span", "muted", words(o.status)));
    if (o.can_cancel) {
      const cancel = el("button", "link", "Cancel order");
      cancel.onclick = async () => {
        try { await api(`/api/orders/${o.order_id}/cancel`, "POST"); } catch (err) { addMessage("failed", err.message); }
        refreshOrders();
      };
      line.append(cancel);
    }
    box.append(line);
    return box;
  }));
}

function watchOrders() {
  orderStream?.close();
  orderStream = new EventSource("/api/events");
  orderStream.onmessage = (e) => {
    const { order } = JSON.parse(e.data);
    addMessage("status", `Your order from ${order.restaurant_name} is ${words(order.status)}.`);
    refreshCart(); // the order may have come from another assistant
    refreshOrders();
  };
}

// ---- Chat ----
function append(node) {
  $("messages").append(node);
  $("messages").scrollTop = $("messages").scrollHeight;
  return node;
}
const addMessage = (kind, text) => append(el("div", `msg ${kind}`, text));

function suggest(list) {
  $("suggestions").replaceChildren(...list.map((text) => {
    const b = el("button", "", text);
    b.onclick = () => send(text);
    return b;
  }));
}

function welcome() {
  conversationId = null;
  $("messages").replaceChildren();
  addMessage("genie", `Hi ${profile.name}! What are you in the mood for? I will show you the cart before ordering anything.`);
  const hour = new Date().getHours();
  const now = hour < 11 ? "Suggest a breakfast" : hour < 16 ? "Suggest a quick lunch" : hour < 19 ? "Suggest an evening snack" : "Suggest a dinner";
  suggest([now, "Something spicy under ₹300 in 45 minutes", "Kuch meetha chahiye, 200 ke andar", "My usual, please"]);
}
$("new-chat").onclick = () => { if (!busy) welcome(); };

async function send(text, byVoice = false) {
  text = text.trim();
  if (!text || busy) return;
  busy = true; $("send").disabled = true; $("chat-input").value = ""; suggest([]);
  player.pause();
  addMessage("user", text);
  let bubble = null, spoken = "", previewed = false;
  const waiting = append(el("p", "muted", "Genie is thinking…"));
  const traces = {};
  const handle = (ev) => {
    if (ev.type === "start") conversationId = ev.conversation_id;
    else waiting.remove();
    if (ev.type === "text") {
      bubble ??= addMessage("genie", "");
      bubble.textContent += ev.text; spoken += ev.text;
      $("messages").scrollTop = $("messages").scrollHeight;
    } else if (ev.type === "retract") {
      bubble?.remove(); // the server caught a wrong claim and is correcting it
      bubble = null; spoken = "";
    } else if (ev.type === "tool_call") {
      bubble = null; spoken = ""; // read aloud only what comes after the last tool call
      traces[ev.id] = append(el("details", "tool", "", el("summary", "", `${ev.name} …`), el("pre", "", JSON.stringify(ev.args, null, 2))));
    } else if (ev.type === "tool_result") {
      const box = traces[ev.id];
      box.querySelector("summary").textContent = ev.ok ? `${ev.name}: done` : `${ev.name}: ${ev.result.error?.message || "failed"}`;
      box.classList.toggle("bad", !ev.ok);
      box.append(el("pre", "", JSON.stringify(ev.result, null, 2)));
      if (ev.name === "preview_order" && ev.ok) {
        const p = ev.result;
        previewed = true;
        append(el("section", "card preview", "", el("h2", "", `Order preview: ${p.cart.restaurant_name}`), ...cartRows(p.cart),
          el("p", "muted", `About ${p.cart.eta_minutes} min to ${p.delivery_address}`),
          el("ul", "guard", "", el("strong", "", "Genie Guard checked"), ...p.checks.map((c) => el("li", "", `${c.name}: ${c.detail}`)))));
      }
      if (ev.result.error?.code === "SECOND_CONFIRMATION_NEEDED") previewed = true;
      refreshCart();
      if (ev.name === "place_order" || ev.name === "cancel_order") refreshOrders();
    } else if (ev.type === "error") addMessage("failed", ev.message);
  };
  try {
    const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, conversation_id: conversationId, spoken: byVoice }) });
    if (!res.ok) throw new Error((await res.json()).error?.message);
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let buffer = ""; ;) {
      const { value, done } = await reader.read();
      if (done) break;
      const parts = (buffer + value).split("\n\n");
      buffer = parts.pop();
      parts.forEach((p) => p.startsWith("data: ") && handle(JSON.parse(p.slice(6))));
    }
  } catch (err) { addMessage("failed", err.message || "Connection lost. Please try again."); }
  waiting.remove();
  if (previewed) suggest(["Yes, place the order", "Make it two", "Something less spicy instead"]);
  if ((byVoice || $("speak").checked) && spoken) speak(spoken);
  busy = false; $("send").disabled = false; $("chat-input").focus();
}
$("chat-form").onsubmit = (e) => { e.preventDefault(); send($("chat-input").value); };

// ---- Voice: record, transcribe on the server, chat, then play the reply ----
const player = new Audio();
const HINT = $("mic-hint").textContent;
let voiceLanguage = "en-IN", recorder = null;

let speech = null; // the reply being spoken, so that it can be cut off
function stopSpeaking() { speech?.abort(); player.pause(); }

async function speak(text) {
  stopSpeaking();
  if (recorder) return; // the user is already talking again
  const { signal } = speech = new AbortController();
  try {
    const res = await fetch("/api/voice/speak", { method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, language: voiceLanguage }) });
    if (!res.ok) throw new Error();
    URL.revokeObjectURL(player.src);
    if (window.MediaSource?.isTypeSupported("audio/mpeg")) await playStream(res.body);
    else { player.src = URL.createObjectURL(await res.blob()); await player.play(); }
  } catch { if (!signal.aborted) $("mic-hint").textContent = "Could not play the voice reply."; }
}

// Plays the audio while it is still arriving.
async function playStream(body) {
  const source = new MediaSource(), once = (target, name) => new Promise((done) => target.addEventListener(name, done, { once: true }));
  const opened = once(source, "sourceopen");
  player.src = URL.createObjectURL(source);
  await opened;
  const buffer = source.addSourceBuffer("audio/mpeg"), reader = body.getReader();
  let started = null;
  for (let part = await reader.read(); !part.done; part = await reader.read()) {
    const added = once(buffer, "updateend");
    buffer.appendBuffer(part.value);
    await added;
    started ??= player.play();
    started.catch(() => {}); // reported by the await below
  }
  source.endOfStream();
  await started;
}

// Stops after 4 quiet seconds, but only once speech was heard. Sarvam accepts at most 30 seconds per recording.
const QUIET_MS = 4000, MAX_MS = 28000;
function stopWhenQuiet(stream) {
  const context = new AudioContext(), analyser = context.createAnalyser(), started = Date.now();
  const samples = new Float32Array(analyser.fftSize);
  let heardAt = 0;
  context.createMediaStreamSource(stream).connect(analyser);
  const timer = setInterval(() => {
    analyser.getFloatTimeDomainData(samples);
    const volume = Math.sqrt(samples.reduce((sum, x) => sum + x * x, 0) / samples.length);
    if (volume > 0.01) heardAt = Date.now();
    if ((heardAt && Date.now() - heardAt > QUIET_MS) || Date.now() - started > MAX_MS) recorder?.stop();
  }, 100);
  return () => { clearInterval(timer); context.close(); };
}

$("mic").hidden = !(navigator.mediaDevices && window.MediaRecorder);
$("mic").onclick = async () => {
  if (recorder) return recorder.stop();
  if (busy) return;
  stopSpeaking();
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
  catch { return addMessage("failed", "Allow microphone access to speak your order."); }
  const chunks = [], cleanUp = stopWhenQuiet(stream);
  recorder = new MediaRecorder(stream);
  recorder.ondataavailable = (e) => chunks.push(e.data);
  recorder.onstop = async () => {
    const audio = new Blob(chunks, { type: recorder.mimeType });
    cleanUp(); stream.getTracks().forEach((track) => track.stop());
    recorder = null;
    $("mic").classList.remove("on"); $("mic").disabled = true;
    $("mic-hint").textContent = "Understanding…";
    try {
      const res = await fetch("/api/voice/transcribe", { method: "POST", headers: { "Content-Type": audio.type }, body: audio });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error?.message);
      voiceLanguage = data.language;
      if (data.text) send(data.text, true);
      else addMessage("failed", "I did not hear anything. Please try again.");
    } catch (err) { addMessage("failed", err.message || "Voice is not available right now. Please type instead."); }
    $("mic").disabled = false; $("mic-hint").textContent = HINT;
  };
  recorder.start();
  $("mic").classList.add("on");
  $("mic-hint").textContent = "Listening… tap the mic again when you are done";
};

async function start() {
  showProfile(await api("/api/profile"));
  $("auth").hidden = true; $("app").hidden = false;
  welcome(); refreshCart(); refreshOrders(); watchOrders();
}
setMode(false);
start().catch(() => { $("auth").hidden = false; });

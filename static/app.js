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
  $("auth-form").elements.password.autocomplete = signup ? "new-password" : "current-password";
  $("try-demo").hidden = signup;
  $("auth-error").textContent = "";
}
$("auth-switch").onclick = () => setMode(!signingUp);
$("auth-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const login = { email: f.get("email"), password: f.get("password") };
  $("auth-submit").disabled = $("try-demo").disabled = true;
  $("auth-submit").textContent = "One moment…";
  try {
    if (signingUp) await api("/api/auth/signup", "POST", { ...login, name: f.get("name"), ...readProfile(e.target) });
    else await api("/api/auth/login", "POST", login);
    await start();
  } catch (err) { $("auth-error").textContent = err.message; }
  $("auth-submit").disabled = $("try-demo").disabled = false;
  $("auth-submit").textContent = $("auth-title").textContent;
};
$("try-demo").onclick = () => { // the shared account from the README
  const form = $("auth-form");
  form.elements.email.value = "demo@twiggy.example"; form.elements.password.value = "twiggy-demo";
  form.requestSubmit();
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
  $("who").replaceChildren(...[p.name, p.city, p.diet, ...p.allergens.map((a) => "no " + words(a))].map((text) => el("span", "", text)));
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
const TOOLS = { search_restaurants: ["Searching restaurants", "Searched restaurants"], get_menu: ["Reading the menu", "Read the menu"],
  add_to_cart: ["Updating your cart", "Updated your cart"], view_cart: ["Checking your cart", "Checked your cart"],
  preview_order: ["Checking the order", "Checked the order"], place_order: ["Placing the order", "Placed the order"],
  track_order: ["Tracking the order", "Tracked the order"], cancel_order: ["Cancelling the order", "Cancelled the order"] };
function toolLine(box, name, text) { box.querySelector("summary").replaceChildren(text, el("code", "", name)); }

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
  $("messages").scrollTop = $("messages").scrollHeight; // the buttons make the list shorter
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
  busy = true; $("send").disabled = $("mic").disabled = true; $("chat-input").value = ""; suggest([]);
  stopSpeaking();
  if (byVoice) setStage("thinking", "Genie is thinking…");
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
      traces[ev.id] = append(el("details", "tool", "", el("summary"), el("pre", "", JSON.stringify(ev.args, null, 2))));
      toolLine(traces[ev.id], ev.name, TOOLS[ev.name][0] + "…");
      if (byVoice) setStage("thinking", TOOLS[ev.name][0] + "…");
    } else if (ev.type === "tool_result") {
      const box = traces[ev.id];
      toolLine(box, ev.name, ev.ok ? TOOLS[ev.name][1] : ev.result.error?.message || "Failed");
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
  else if (byVoice) setStage(null);
  busy = false; $("send").disabled = $("mic").disabled = false; $("chat-input").focus();
}
$("chat-form").onsubmit = (e) => { e.preventDefault(); send($("chat-input").value); };

// ---- Voice: record, transcribe on the server, chat, then play the reply ----
const player = new Audio();
const HINT = $("mic-hint").textContent;
let voiceLanguage = "en-IN", recorder = null, stage = null;

// Shows which step the voice order is at. null hides the panel.
const STAGES = ["listening", "understanding", "thinking", "speaking"];
function setStage(next, text = "", note = "") {
  stage = next;
  $("voice").hidden = !next;
  $("voice").dataset.stage = next;
  [...$("stages").children].forEach((li, n) => (li.className = n < STAGES.indexOf(next) ? "done" : n === STAGES.indexOf(next) ? "now" : ""));
  $("voice-text").textContent = text; $("voice-note").textContent = note;
  $("voice-cancel").hidden = next !== "listening";
  $("voice-main").hidden = next !== "listening" && next !== "speaking";
  $("voice-main").textContent = next === "speaking" ? "Stop" : "Send now";
  $("messages").scrollTop = $("messages").scrollHeight;
}
$("voice-main").onclick = () => (stage === "speaking" ? stopSpeaking() : recorder?.stop());
$("voice-cancel").onclick = () => { if (recorder) { recorder.cancelled = true; recorder.stop(); } };
player.onplaying = () => { if (stage === "speaking") setStage("speaking", "Genie is speaking", "Tap the mic to reply"); };
player.onended = () => { if (stage === "speaking") setStage(null); };

let speech = null; // the reply being spoken, so that it can be cut off
function stopSpeaking() { speech?.abort(); player.pause(); if (stage === "speaking") setStage(null); }

async function speak(text) {
  stopSpeaking();
  if (recorder) return; // the user is already talking again
  const { signal } = speech = new AbortController();
  setStage("speaking", "Preparing the voice…");
  try {
    const res = await fetch("/api/voice/speak", { method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, language: voiceLanguage }) });
    if (!res.ok) throw new Error();
    URL.revokeObjectURL(player.src);
    if (window.MediaSource?.isTypeSupported("audio/mpeg")) await playStream(res.body);
    else { player.src = URL.createObjectURL(await res.blob()); await player.play(); }
  } catch {
    if (signal.aborted) return;
    setStage(null);
    $("mic-hint").textContent = "Could not play the voice reply.";
  }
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
    const quiet = heardAt ? Date.now() - heardAt : 0;
    $("voice").style.setProperty("--level", Math.min(1, volume * 9));
    $("voice-note").textContent = quiet > 1000 ? `Sending in ${Math.max(1, Math.ceil((QUIET_MS - quiet) / 1000))}…` : heardAt ? "I can hear you" : "Speak now";
    if ((heardAt && Date.now() - heardAt > QUIET_MS) || Date.now() - started > MAX_MS) recorder?.stop();
  }, 100);
  return () => { clearInterval(timer); context.close(); };
}

$("mic").hidden = !(navigator.mediaDevices && window.MediaRecorder);
$("mic").onclick = async () => {
  if (recorder) return recorder.stop();
  if (busy) return;
  stopSpeaking();
  setStage("listening", "Starting the mic…");
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
  catch { setStage(null); return addMessage("failed", "Allow microphone access to speak your order."); }
  const chunks = [], cleanUp = stopWhenQuiet(stream);
  recorder = new MediaRecorder(stream);
  recorder.ondataavailable = (e) => chunks.push(e.data);
  recorder.onstop = async () => {
    const audio = new Blob(chunks, { type: recorder.mimeType }), { cancelled } = recorder;
    cleanUp(); stream.getTracks().forEach((track) => track.stop());
    recorder = null;
    $("mic").classList.remove("on");
    if (cancelled) return setStage(null);
    $("mic").disabled = true;
    setStage("understanding", "Understanding what you said…");
    let text = "", problem = "I did not hear anything. Please try again.";
    try {
      const res = await fetch("/api/voice/transcribe", { method: "POST", headers: { "Content-Type": audio.type }, body: audio });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error?.message);
      voiceLanguage = data.language; text = data.text;
    } catch (err) { problem = err.message || "Voice is not available right now. Please type instead."; }
    $("mic").disabled = false; $("mic-hint").textContent = HINT;
    if (text && !busy) return send(text, true);
    setStage(null);
    if (!text) addMessage("failed", problem);
  };
  recorder.start();
  $("mic").classList.add("on");
  setStage("listening", "Listening");
};

async function start() {
  showProfile(await api("/api/profile"));
  $("auth").hidden = true; $("app").hidden = false;
  welcome(); refreshCart(); refreshOrders(); watchOrders();
}
setMode(false);
start().catch(() => { $("auth").hidden = false; });

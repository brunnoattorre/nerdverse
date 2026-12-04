// Newsletter review: the Friday job drafts newsletters/{YYYY-MM-DD}; here the admin reads it as
// subscribers will, adds a note, sends a test, and approves it. The send job (every 15 minutes)
// mails whatever is approved. Access control lives in firestore.rules; this file is only UI.
import { initializeApp } from "https://www.gstatic.com/firebasejs/10.12.2/firebase-app.js";
import { getAuth, GoogleAuthProvider, onAuthStateChanged, signInWithPopup, signInWithRedirect, signOut }
  from "https://www.gstatic.com/firebasejs/10.12.2/firebase-auth.js";
import { getFirestore, collection, doc, query, where, orderBy, limit, getDoc, getDocs, updateDoc,
  getCountFromServer, serverTimestamp }
  from "https://www.gstatic.com/firebasejs/10.12.2/firebase-firestore.js";

const CFG = window.NV;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const app = initializeApp(CFG.firebase);
const auth = getAuth(app);
const db = getFirestore(app);

// Must match fill() in newsletter.py.
const NOTE_START = "<!--NOTE_START-->", NOTE_END = "<!--NOTE_END-->", NOTE_TEXT = "%%NOTE_TEXT%%", UNSUB = "%%UNSUB%%";
function fill(html, note) {
  const n = note.trim();
  if (n) html = html.replace(NOTE_TEXT, esc(n).replace(/\n/g, "<br>"));
  else {
    const a = html.indexOf(NOTE_START), b = html.indexOf(NOTE_END);
    if (a >= 0 && b > a) html = html.slice(0, a) + html.slice(b + NOTE_END.length);
  }
  return html.split(UNSUB).join("#").split("%%ADDRESS%%").join("");
}

const LABEL = { draft: "Draft", test: "Test on its way", approved: "Approved, sending soon", sending: "Sending",
  sent: "Sent", discarded: "Discarded" };
let user = null, issues = [], current = null, armed = false, poll = null, subscribers = null;
const isAdmin = () => !!user && user.emailVerified && CFG.admins.includes(user.email);
function say(text, bad) { $("msg").textContent = text; $("msg").classList.toggle("bad", !!bad); }

async function signIn() {
  const p = new GoogleAuthProvider();
  try { await signInWithPopup(auth, p); }
  catch (e) { if (e.code === "auth/popup-blocked") await signInWithRedirect(auth, p); }
}

async function loadList(keep) {
  const snap = await getDocs(query(collection(db, "newsletters"), orderBy("createdAt", "desc"), limit(12)));
  issues = snap.docs.map((d) => ({ id: d.id, ...d.data() }));
  $("issues").innerHTML = issues.length ? issues.map((x) => `<li><button type="button" data-id="${esc(x.id)}"
      aria-pressed="${x.id === (keep || current?.id)}"><strong>${esc(x.id)}</strong>
      <span class="st st-${esc(x.status)}">${esc(LABEL[x.status] || x.status)}</span></button></li>`).join("")
    : `<li class="empty">No issues yet. The first one is drafted on Friday after the daily build.</li>`;
  const pick = issues.find((x) => x.id === keep) || issues.find((x) => x.status !== "discarded") || issues[0];
  if (pick) show(pick.id);
}

async function show(id) {
  const snap = await getDoc(doc(db, "newsletters", id));
  if (!snap.exists()) return;
  current = { id, ...snap.data() };
  armed = false;
  document.querySelectorAll("#issues button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.id === id)));
  $("editor").hidden = false;
  $("e-id").textContent = id;
  $("e-status").textContent = LABEL[current.status] || current.status;
  $("e-status").className = `st st-${current.status}`;
  $("e-subject").value = current.subject || "";
  $("e-note").value = current.note || "";
  const frozen = ["sending", "sent"].includes(current.status);
  ["e-subject", "e-note", "save", "test", "approve", "discard"].forEach((k) => { $(k).disabled = frozen; });
  $("approve").textContent = subscribers != null ? `Approve and send to ${subscribers}` : "Approve and send";
  $("approve").classList.remove("armed");
  const facts = [`${current.videos ?? 0} videos`, `${(current.events || []).length} upcoming releases`,
    `${current.leaders ?? 0} ideas in the race`];
  if (current.testSentAt) facts.push(`test sent ${current.testSentAt.toDate().toLocaleString()}`);
  if (current.status === "sent") facts.push(`sent to ${current.sentCount} on ${current.sentAt?.toDate().toLocaleString()}`);
  $("e-facts").textContent = facts.join(" · ");
  const warn = [];
  if (current.lastError) warn.push(current.lastError);
  $("e-warn").hidden = !warn.length;
  $("e-warn").innerHTML = warn.map((w) => `<p>${esc(w)}</p>`).join("");
  $("e-events").innerHTML = (current.events || []).map((r) =>
    `<li><strong>${esc(r.date)}</strong> <a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.title)}</a> <span>${esc(r.kind || "")}</span></li>`).join("");
  render();
  clearInterval(poll);
  if (["test", "approved", "sending"].includes(current.status)) poll = setInterval(() => show(id), 20000);
  say("");
}

function render() {
  if (!current) return;
  $("preview").srcdoc = fill(current.html || "", $("e-note").value);
}

async function save(status, okText) {
  const subject = $("e-subject").value.trim(), note = $("e-note").value;
  if (subject.length < 5) return say("The subject needs at least 5 characters.", true);
  const data = { subject, note, reviewedAt: serverTimestamp() };
  if (status) data.status = status;
  try {
    await updateDoc(doc(db, "newsletters", current.id), data);
    say(okText);
    await loadList(current.id);
  } catch (e) { console.error(e); say("Couldn't save. Are you signed in as the admin?", true); }
}

async function approve() {
  // Two clicks, no browser dialog: the first arms the button, the second sends.
  if (!armed) {
    armed = true;
    $("approve").classList.add("armed");
    $("approve").textContent = `Click again to send to ${subscribers ?? "every"} subscriber${subscribers === 1 ? "" : "s"}`;
    setTimeout(() => { if (armed && current) show(current.id); }, 6000);
    return;
  }
  await save("approved", "Approved. It goes out on the next send run, within about 15 minutes.");
}

async function countSubscribers() {
  try {
    const n = await getCountFromServer(query(collection(db, "subscribers"), where("subscribed", "==", true)));
    subscribers = n.data().count;
    $("subs").textContent = `${subscribers} subscribed`;
  } catch (e) { console.error(e); }
}

$("issues").addEventListener("click", (e) => { const b = e.target.closest("button[data-id]"); if (b) show(b.dataset.id); });
$("e-note").addEventListener("input", render);
$("save").addEventListener("click", () => save(null, "Saved."));
$("test").addEventListener("click", () => save("test", `Test requested. It lands in ${CFG.admins[0]} within about 15 minutes.`));
$("approve").addEventListener("click", approve);
$("discard").addEventListener("click", () => save("discarded", "Discarded. Nothing will be sent."));
document.querySelectorAll("[data-width]").forEach((b) => b.addEventListener("click", () => {
  $("preview").style.width = b.dataset.width;
  document.querySelectorAll("[data-width]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
}));

onAuthStateChanged(auth, async (u) => {
  user = u;
  $("auth").innerHTML = u ? `<span>Signed in as ${esc(u.email)}</span> <button class="linkbtn" id="signout" type="button">Sign out</button>`
    : `<button class="btn" id="signin" type="button">Sign in with Google</button>`;
  if (u) $("signout").onclick = () => signOut(auth); else $("signin").onclick = signIn;
  $("desk").hidden = !isAdmin();
  $("denied").hidden = !u || isAdmin();
  if (isAdmin()) { await countSubscribers(); loadList().catch((e) => { console.error(e); say("Couldn't load the issues.", true); }); }
});

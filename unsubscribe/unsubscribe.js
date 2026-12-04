// One-click unsubscribe from the newsletter link: ?u={uid}&t={token}. No sign-in; the rules
// accept the change only when the token matches the one the newsletter job stored for that reader.
import { initializeApp } from "https://www.gstatic.com/firebasejs/10.12.2/firebase-app.js";
import { getFirestore, doc, updateDoc, serverTimestamp }
  from "https://www.gstatic.com/firebasejs/10.12.2/firebase-firestore.js";

const $ = (id) => document.getElementById(id);
const p = new URLSearchParams(location.search);
const u = p.get("u"), t = p.get("t");

function done(head, text) { $("u-head").textContent = head; $("u-text").textContent = text; }

if (p.get("test")) {
  done("This is a test email", "Unsubscribe links in the real newsletter take readers off the list from here.");
} else if (!u || !t) {
  done("This link is incomplete", "Use the unsubscribe link at the bottom of any NerdVerse email, or write to nerdsciencepartnerships@gmail.com.");
} else {
  const db = getFirestore(initializeApp(window.NV.firebase));
  updateDoc(doc(db, "subscribers", u), { subscribed: false, unsubProof: t, updatedAt: serverTimestamp() })
    .then(() => done("You're unsubscribed", "You won't get any more NerdVerse emails. Changed your mind? Tick the email box on the ideas board next time you suggest a fight."))
    .catch((e) => { console.error(e); done("That didn't work", "This link may be out of date. Write to nerdsciencepartnerships@gmail.com and we'll take you off the list."); });
}

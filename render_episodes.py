#!/usr/bin/env python3
"""Render the episode pages from episodes/<channel>/<videoId>.json (written by episodes.py).

  /<channel>/                 the archive: every episode, a search box, every name that has fought
  /<channel>/<slug>/          one episode: the embedded video, every fight and why it went that way,
                              the sources it was checked against, three Amazon picks

Also returns the page list so build.py can put every URL in sitemap.xml.

    python3 render_episodes.py
"""
import html
import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import build

HERE = Path(__file__).parent
DATA = HERE / "episodes"
SITE = build.SITE
SLUGS = {"science": "nerdscience", "history": "nerdhistory", "nature": "nerdnature"}
# The channel's question, with the newest episode's thumbnail set inside it where the name goes.
QUESTION = {"science": ("Could", "survive?"), "history": ("Could", "hold?"),
            "nature": ("Could", "survive?")}
LEDES = {
    "science": "Every NerdScience episode, fight by fight: who won, and the canon that decided it, "
               "checked against the films, comics and games.",
    "history": "Every NerdHistory episode, battle by battle: who held, who broke, and the real "
               "history and weapons that decided it.",
    "nature": "Every NerdNature episode, fight by fight: who won, and the real anatomy and biology "
              "that decided it.",
}
FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">'
         '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         '<link href="https://fonts.googleapis.com/css2?family=Bangers&family=Barlow:wght@500;700;800'
         '&display=swap" rel="stylesheet">')
REVEAL_JS = """<script>
document.documentElement.classList.remove('no-js');
(function(){var els=document.querySelectorAll('.rise');
if(!('IntersectionObserver' in window)){els.forEach(function(e){e.classList.add('in')});return}
var io=new IntersectionObserver(function(es){es.forEach(function(en){if(en.isIntersecting){
var kids=en.target.parentElement.querySelectorAll('.rise');var i=Array.prototype.indexOf.call(kids,en.target);
setTimeout(function(){en.target.classList.add('in')},Math.min(Math.max(0,i),4)*75);io.unobserve(en.target)}})},{rootMargin:'0px 0px -8% 0px'});
els.forEach(function(e){io.observe(e)})})();
</script>"""

e = html.escape
# Changes with the stylesheet, so browsers never keep an old copy after a deploy.
CSS_VER = __import__("hashlib").md5((HERE / "assets" / "episodes.css").read_bytes()).hexdigest()[:8]


def thumb(vid, size="hqdefault"):
    return f"https://i.ytimg.com/vi/{vid}/{size}.jpg"


def load():
    eps = defaultdict(list)
    for key, slug in SLUGS.items():
        for p in sorted((DATA / slug).glob("*.json")):
            d = json.loads(p.read_text())
            d["url"] = f"{SITE}{slug}/{d['slug']}/"
            d["path"] = f"/{slug}/{d['slug']}/"
            eps[key].append(d)
        eps[key].sort(key=lambda d: d["published"], reverse=True)
    return eps


def nav(current=None):
    links = "".join(
        f'<li><a href="/{SLUGS[c["key"]]}/"{" aria-current=page" if c["key"] == current else ""}>{c["name"]}</a></li>'
        for c in build.CHANNELS)
    return (f'<nav class="nav" aria-label="Main"><div class="wrap"><a class="brand" href="/">NerdVerse</a>'
            f'<ul>{links}<li><a href="/ideas/">Ideas</a></li><li><a href="{build.STORE}">Store</a></li></ul>'
            f'</div></nav>')


def foot():
    chans = "".join(f'<li><a href="https://www.youtube.com/@{c["handle"]}">{c["name"]} on YouTube</a></li>'
                    for c in build.CHANNELS)
    return f'''<footer class="foot"><div class="wrap">
<div class="foot-top"><div><h2>Pick the next fight</h2><a class="btn" href="/ideas/">Submit and vote</a></div>
<ul>{chans}<li><a href="{build.STORE}">Store</a></li><li><a href="/privacy/">Privacy</a></li></ul></div>
<div class="legal"><span>NerdVerse is independent and not affiliated with Marvel, DC, Paramount, Disney, Toho or any other rights holder. As an Amazon Associate we earn from qualifying purchases.</span>
<span>&copy; {datetime.now():%Y} NerdScience</span></div>
<div class="name" aria-hidden="true">NERDVERSE</div></div></footer>'''


def head(title, desc, url, image, jsonld, extra=""):
    return f'''<!doctype html>
<html lang="en" class="no-js">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{build.site_tags()}<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="{extra or 'website'}">
<meta property="og:site_name" content="NerdScience">
<meta property="og:url" content="{url}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:image" content="{image}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{e(title)}">
<meta name="twitter:description" content="{e(desc)}">
<meta name="twitter:image" content="{image}">
<script type="application/ld+json">{json.dumps(jsonld, ensure_ascii=False)}</script>
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png">
<meta name="theme-color" content="#141414">
{FONTS}
<link rel="stylesheet" href="/assets/episodes.css?v={CSS_VER}">
</head>'''


def clean_title(t):
    """'Chapter 2: The Sewer Hunt' -> 'The Sewer Hunt': the order is the page's, not a label."""
    return re.sub(r"^\s*(chapter|part|round|act)\s*\w+\s*[:.\-–—]\s*|^\s*cold open\s*[:.\-–—]\s*", "",
                  t, flags=re.I) or t


# Amazon only allows product images that come from its Product Advertising API (the old
# SiteStripe image widget now answers 503). Until the account has API access, a pick has no
# "image" and its card shows the product type as a printed label instead.


def _fresh_images():
    """Amazon product photos fetched in the last 24 hours (Amazon's caching limit)."""
    f = DATA / "product_images.json"
    if not f.exists():
        return {}
    now = datetime.utcnow()
    return {a: v["url"] for a, v in json.loads(f.read_text()).items()
            if (now - datetime.strptime(v["fetched"], "%Y-%m-%dT%H:%M:%SZ")).total_seconds() < 86400}


IMAGES = _fresh_images()


def pick_visual(p):
    p = dict(p, image=p.get("image") or IMAGES.get(p.get("asin")))
    if p.get("image"):
        return (f'<span class="pick-img"><img src="{e(p["image"])}" width="250" height="250" '
                f'alt="{e(p["name"])}" loading="lazy"></span>')
    return f'<span class="pick-img label" aria-hidden="true">{e((p.get("kind") or "pick").upper())}</span>'


def pick_card(p, i):
    side = "left" if i % 2 == 0 else "right"
    return f'''<aside class="pick {side}"><div class="wrap"><a class="pick-card rise" href="{e(p["url"])}" rel="sponsored nofollow noopener" target="_blank">
{pick_visual(p)}
<span class="pick-text"><strong>{e(p["name"])}</strong><span class="pick-why">{e(p.get("why", ""))}</span>
<span class="go">See it on Amazon</span><span class="paid">Paid link: we earn from qualifying purchases.</span></span></a></div></aside>'''


def short_date(iso):
    return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%b %-d, %Y")


def org_ref():
    return {"@id": f"{SITE}#org"}


def video_ld(d):
    return {"@type": "VideoObject", "name": d["video_title"], "description": d.get("dek") or d["video_title"],
            "thumbnailUrl": [thumb(d["video_id"], "maxresdefault"), thumb(d["video_id"])],
            "uploadDate": d["published"], "duration": d["duration"],
            "embedUrl": f"https://www.youtube.com/embed/{d['video_id']}",
            "contentUrl": f"https://www.youtube.com/watch?v={d['video_id']}", "publisher": org_ref()}


# ── Episode page ──────────────────────────────────────────────────────────────

def episode_page(d, ch, siblings):
    key = ch["key"]
    title = d.get("headline") or d["video_title"]
    fights = []
    for f in d.get("fights", []):
        tier = (f.get("tier") or "").strip().upper()[:2]
        tier_html = f'<div class="tier" aria-label="Survival tier {e(tier)}">{e(tier)}</div>' if tier else ""
        paras = "".join(f'<p class="rise">{e(p)}</p>' for p in f.get("why", []))
        fights.append(f'''<section class="fight"><div class="wrap fight-grid">
<div><h2 class="rise">{e(clean_title(f.get("title", "")))}</h2>
<div class="score rise">{tier_html}<p class="who">{e(f.get("winner", ""))}<span>{e(f.get("matchup", ""))}</span></p></div></div>
<div class="why">{paras}</div></div></section>''')

    # The three Amazon picks are spread through the page: after the first fight, in the middle,
    # and after the last, alternating sides, so each sits next to the part of the story it fits.
    picks = [pick_card(p, i) for i, p in enumerate(d.get("products", [])[:3])]
    n = len(fights)
    slots = sorted({0, n // 2, max(n - 1, 0)}) if n else []
    woven = []
    for i, block in enumerate(fights):
        woven.append(block)
        if picks and i in slots:
            woven.append(picks.pop(0))
    woven.extend(picks)  # fewer fights than picks: the rest follow the last one

    srcs = "".join(f'<li><a href="{e(s["url"])}" rel="noopener" target="_blank">{e(s.get("title") or s["url"])}</a>'
                   f'<span>{e(s.get("supports", ""))}</span></li>' for s in d.get("sources", []))
    fc = d.get("fact_check", {})
    checked = f'''<section class="checked" id="sources"><div class="wrap checked-grid">
<div><h2 class="rise">How we checked it</h2>
<p class="stat rise">Every canon and real-world claim on this page was searched and read at the source before it went up. These are the pages we read.</p></div>
<ul class="sources rise">{srcs}</ul></div></section>'''

    more = "".join(f'<a class="card" href="{s["path"]}"><img src="{thumb(s["video_id"])}" width="480" height="360" alt="{e(s["video_title"])}" loading="lazy"><span>{e(s.get("headline") or s["video_title"])}</span></a>'
                   for s in siblings[:4])
    more_html = (f'<section class="more"><div class="wrap"><h2 class="rise">More from {ch["name"]}</h2>'
                 f'<div class="more-grid">{more}</div></div></section>') if more else ""

    archive = f"{SITE}{SLUGS[key]}/"
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BlogPosting", "headline": title, "description": d.get("meta_description", ""),
         "url": d["url"], "datePublished": d["published"], "dateModified": d.get("generated", d["published"]),
         "image": thumb(d["video_id"], "maxresdefault"), "author": org_ref(), "publisher": org_ref(),
         "about": [{"@type": "Thing", "name": n} for n in d.get("entities", [])[:12]],
         "keywords": ", ".join(d.get("search_terms", [])), "video": video_ld(d),
         "isPartOf": {"@type": "CollectionPage", "url": archive}},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "NerdVerse", "item": SITE},
            {"@type": "ListItem", "position": 2, "name": f"{ch['name']} episodes", "item": archive},
            {"@type": "ListItem", "position": 3, "name": title, "item": d["url"]}]}]}

    body = f'''<body class="{key}">
{nav(key)}
<main>
<header class="ep-hero"><div class="wrap">
<h1>{e(title)}</h1>
<p class="dek">{e(d.get("dek", ""))}</p>
<div class="screen"><iframe src="https://www.youtube-nocookie.com/embed/{d["video_id"]}?rel=0" title="{e(d["video_title"])}" loading="lazy" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe></div>
<div class="after"><p class="answer">{e(d.get("verdict", ""))}</p>
<a class="btn" href="/{SLUGS[key]}/">Every {ch["name"]} fight</a></div>
</div></header>
{"".join(woven)}
<section class="bottom-line"><div class="wrap"><h2 class="rise">What it comes down to</h2><blockquote class="rise">{e(d.get("takeaway", ""))}</blockquote></div></section>
{checked}
{more_html}
</main>
{foot()}
{REVEAL_JS}
</body></html>'''
    return head(f"{title} | {ch['name']}", d.get("meta_description", d.get("dek", "")), d["url"],
                thumb(d["video_id"], "maxresdefault"), ld, "article") + body


# ── Archive page ──────────────────────────────────────────────────────────────

def ep_card(d, size):
    hay = " ".join([d["video_title"], d.get("headline", ""), d.get("verdict", "")] + d.get("entities", [])).lower()
    img = thumb(d["video_id"], "sddefault")
    return f'''<a class="ep {size}{' rise' if size != 'lead' else ''}" href="{d["path"]}" data-q="{e(hay)}">
<span class="ep-pic"><img src="{img}" width="640" height="480" alt="{e(d["video_title"])}"{' loading="lazy"' if size != "lead" else ""}></span>
<span class="ep-body"><span class="ep-title">{e(d.get("headline") or d["video_title"])}</span>
<span class="ep-verdict">{e(d.get("verdict", ""))}</span>
<span class="ep-date">{short_date(d["published"])}</span></span></a>'''


def archive_page(ch, eps):
    key, slug = ch["key"], SLUGS[ch["key"]]
    url = f"{SITE}{slug}/"
    lead = ep_card(eps[0], "lead") if eps else ""
    grid = "".join(ep_card(d, "small") for d in eps[1:])
    ld = {"@context": "https://schema.org", "@type": "CollectionPage", "name": f"{ch['name']} episodes",
          "url": url, "description": LEDES[key], "isPartOf": {"@id": f"{SITE}#site"}, "publisher": org_ref(),
          "mainEntity": {"@type": "ItemList", "itemListElement": [
              {"@type": "ListItem", "position": i + 1, "url": d["url"], "name": d.get("headline") or d["video_title"]}
              for i, d in enumerate(eps)]}}

    body = f'''<body class="{key}">
{nav(key)}
<main>
<header class="arc-hero"><div class="wrap arc-grid">
<div><h1>Every {ch["name"]} fight, explained</h1>
<p class="lede">{e(LEDES[key])}</p>
<form class="finder" role="search" action="" onsubmit="return false">
<label for="q">Find a fight</label>
<input id="q" name="q" type="search" placeholder="Batman, Spartans, T. rex…" autocomplete="off">
</form>
<p class="count" id="count" aria-live="polite">{len(eps)} episodes</p>
<a class="btn" href="#episodes">Browse every episode</a></div>
<div class="lead-slot"><p class="lead-label">Newest verdict</p>{lead}</div>
</div></header>
<section class="eps" id="episodes" aria-labelledby="h-eps"><div class="wrap">
<h2 id="h-eps" class="rise">All {ch["name"]} episodes</h2>
<div class="ep-grid" id="grid">{grid}</div>
<p class="empty" id="empty" hidden>No episode matches that yet. <a href="/ideas/">Suggest it as the next fight.</a></p>
</div></section>
<section class="how"><div class="wrap how-grid">
<img class="how-logo rise" src="/assets/logo-{key}.jpg" width="400" height="400" alt="{ch["name"]} logo">
<div><h2 class="rise">How a verdict is made</h2>
<p class="rise">{e(ch["about"])}</p>
<p class="rise">Each page is written from the episode itself, then every canon and real-world claim on it is searched and read at the source before it goes up. The winners are the video's; the page shows why.</p>
<a class="btn rise" href="https://www.youtube.com/@{ch["handle"]}?sub_confirmation=1">Subscribe on YouTube</a></div>
</div></section>
</main>
{foot()}
<script>
(function(){{var q=document.getElementById('q'),cards=[].slice.call(document.querySelectorAll('[data-q]')),
c=document.getElementById('count'),empty=document.getElementById('empty');
function run(){{var t=q.value.trim().toLowerCase(),n=0;cards.forEach(function(r){{var ok=!t||r.dataset.q.indexOf(t)>-1;r.hidden=!ok;if(ok)n++}});
c.textContent=t?(n+' of '+cards.length+' episodes match'):(cards.length+' episodes');empty.hidden=n>0;
if(t)history.replaceState(null,'','?q='+encodeURIComponent(q.value.trim()));else history.replaceState(null,'',location.pathname)}}
q.addEventListener('input',run);var p=new URLSearchParams(location.search).get('q');if(p){{q.value=p;run()}}}})();
</script>
{REVEAL_JS}
</body></html>'''
    title = f"{ch['name']} Episodes: Every Fight and Why the Winner Won"
    return head(title, LEDES[key][:155], url, f"{SITE}assets/og.jpg?v=2", ld) + body


def privacy_page():
    """The privacy policy AdSense review asks for: what the analytics, ads, sign-in and Amazon links do."""
    url = f"{SITE}privacy/"
    ld = {"@context": "https://schema.org", "@type": "WebPage", "name": "Privacy policy", "url": url,
          "isPartOf": {"@id": f"{SITE}#site"}, "publisher": org_ref()}
    body = f'''<body class="nerdscience">
{nav()}
<main>
<header class="arc-hero"><div class="wrap"><h1>Privacy policy</h1>
<p class="lede">What this site collects, why, and how to turn it off. Last updated {datetime.now():%-d %B %Y}.</p></div></header>
<section class="wrap" style="max-width:46rem;padding-block:48px 72px;font-size:1.1rem;line-height:1.65">
<h2>Analytics</h2>
<p>We use Google Analytics to count visits and see which pages people read. It sets cookies and collects information such as the pages you view, how you arrived, your device and browser, and your approximate location. We use it only in aggregate to improve the site.</p>
<h2>Advertising</h2>
<p>We show ads from Google AdSense. Google and its partners use cookies to serve ads based on your visits to this and other websites. You can turn off personalized ads at <a href="https://adssettings.google.com">Google Ads Settings</a>, or opt out of some third-party vendors' cookies at <a href="https://www.aboutads.info/choices/">aboutads.info</a>. Learn <a href="https://policies.google.com/technologies/partner-sites">how Google uses information from sites that use its services</a>.</p>
<h2>Your consent</h2>
<p>Visitors in the European Economic Area, the United Kingdom and Switzerland are asked for consent before analytics and advertising cookies are used, and can change that choice at any time from the privacy link in the consent message.</p>
<h2>Ideas board</h2>
<p>To suggest or vote for an idea you sign in with Google through Firebase. We store your display name, your submissions and your votes so the board can show them. We never see your password.</p>
<h2 id="email">Email updates</h2>
<p>When you submit an idea, we keep the email address of your Google account so we can tell you if your idea is picked and let you know when new NerdScience, NerdHistory and NerdNature videos come out. The box for this is ticked by default; untick it before you submit, or any time afterwards on the ideas board, and we stop. People who submitted ideas before December 2026 were added to these updates and can opt out the same way.</p>
<p>Our emails come from <a href="mailto:nerdsciencepartnerships@gmail.com">nerdsciencepartnerships@gmail.com</a>. Every email we send has an unsubscribe link. We use your address only for these updates, never show it on the site, and never sell it. We may use an email service to send the messages, which handles your address only on our behalf. To have your address deleted, unsubscribe from any email or write to us at the address below.</p>
<h2>Amazon links</h2>
<p>Episode pages link to products on Amazon. As an Amazon Associate we earn from qualifying purchases; Amazon may set its own cookies when you follow a link.</p>
<h2>Contact</h2>
<p>Questions about this policy, or requests to see or delete your data, can be sent to <a href="mailto:nerdsciencepartnerships@gmail.com">nerdsciencepartnerships@gmail.com</a> or through the <a href="https://www.youtube.com/@NerdScienceOfficial/about">NerdScience YouTube channel</a>.</p>
</section>
</main>
{foot()}
</body></html>'''
    return head("Privacy policy | NerdVerse", "How NerdVerse uses analytics and advertising cookies, and how to opt out.",
                url, f"{SITE}assets/og.jpg?v=2", ld) + body


def _private(page):
    """Admin and unsubscribe pages: kept out of search and given the ideas board's Firebase config."""
    cfg = json.dumps({"firebase": build.FIREBASE, "admins": build.ADMINS}).replace("</", "<\\/")
    return page.replace("</title>", '</title>\n<meta name="robots" content="noindex, nofollow">', 1).replace(
        "</head>", f"<script>window.NV = {cfg};</script>\n</head>", 1)


NEWSLETTER_CSS = """<style>
.desk{max-width:84rem;padding-block:36px 72px}
.desk-top{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;margin-bottom:24px;font-weight:700}
.desk-grid{display:grid;grid-template-columns:minmax(220px,280px) 1fr;gap:28px;align-items:start}
@media (max-width:860px){.desk-grid{grid-template-columns:1fr}}
#issues{list-style:none;padding:0;margin:0;display:grid;gap:10px}
#issues button{width:100%;text-align:left;background:var(--paper);border:3px solid var(--ink);padding:12px 14px;font:700 1rem var(--text);cursor:pointer;display:flex;justify-content:space-between;gap:8px;align-items:center}
#issues button[aria-pressed=true]{background:var(--yellow);box-shadow:5px 5px 0 var(--ink)} /* taste-skill-ignore: comic print offset, site style */
.st{font:400 .95rem/1 var(--display);letter-spacing:.04em;padding:.35em .5em .25em;color:var(--paper);background:var(--ink);white-space:nowrap}
.st-draft{background:var(--blue)}.st-test,.st-approved,.st-sending{background:var(--red)}.st-sent{background:var(--green)}.st-discarded{background:#777}
.ed{background:var(--paper);border:3px solid var(--ink);padding:22px;box-shadow:8px 8px 0 var(--ink)} /* taste-skill-ignore: comic print offset, site style */
.ed h2{font-size:2.2rem;display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.ed label{display:block;font-weight:800;margin:16px 0 6px}
.ed input,.ed textarea{width:100%;font:500 1rem/1.4 var(--text);padding:10px 12px;border:3px solid var(--ink);background:#fff;color:var(--ink)}
.ed textarea{min-height:90px;resize:vertical}
.facts{font-weight:700;font-size:.95rem}
.warn{background:var(--yellow);border:3px solid var(--ink);padding:10px 14px;margin-top:14px;font-weight:700}
.warn p+p{margin-top:6px}
.actions{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin:18px 0 6px}
.actions .btn{font-size:1.2rem}
.btn.armed{background:var(--red);color:var(--paper)}
.btn.ghost{background:var(--paper)}
.linkbtn{background:none;border:0;font:800 1rem var(--text);text-decoration:underline;cursor:pointer;color:inherit;padding:0}
#msg{font-weight:800;min-height:1.4em}.bad{color:var(--red)}
.widths{display:flex;gap:8px;margin:18px 0 10px}
.widths button{border:3px solid var(--ink);background:var(--paper);font:400 1.05rem/1 var(--display);letter-spacing:.04em;padding:.45em .8em .35em;cursor:pointer}
.widths button[aria-pressed=true]{background:var(--ink);color:var(--yellow)}
.frame{background:var(--ink);padding:18px;border:3px solid var(--ink);overflow-x:auto}
#preview{display:block;margin:0 auto;width:640px;max-width:100%;height:1400px;border:0;background:#141414}
#e-events{margin:8px 0 0;padding-left:1.1em;font-size:.95rem}
#e-events span{font-weight:800;color:var(--red)}
</style>"""


def newsletter_admin_page():
    url = f"{SITE}admin/newsletter/"
    body = f'''<body class="nerdscience">
{nav()}
<main>
<header class="arc-hero"><div class="wrap"><h1>Newsletter desk</h1>
<p class="lede">Every Friday the daily build drafts the week's issue. Read it here, add a note, send yourself a test, then approve it.</p></div></header>
<section class="wrap desk">
<div class="desk-top"><div id="auth"></div><span id="subs"></span></div>
<p id="denied" hidden>This page is for the NerdVerse admin.</p>
<div id="desk" class="desk-grid" hidden>
  <aside><h2 style="font-size:2rem;margin-bottom:12px">Issues</h2><ul id="issues"></ul></aside>
  <div id="editor" class="ed" hidden>
    <h2><span id="e-id"></span><span id="e-status" class="st"></span></h2>
    <p class="facts" id="e-facts"></p>
    <div class="warn" id="e-warn" hidden></div>
    <label for="e-subject">Subject line</label>
    <input id="e-subject" maxlength="150">
    <label for="e-note">Your note (optional, shows in a yellow box above the videos)</label>
    <textarea id="e-note" maxlength="1500" placeholder="A line or two from you this week."></textarea>
    <div class="actions">
      <button class="btn ghost" id="save" type="button">Save</button>
      <button class="btn ghost" id="test" type="button">Send me a test</button>
      <button class="btn" id="approve" type="button">Approve and send</button>
      <button class="linkbtn" id="discard" type="button">Discard</button>
    </div>
    <p id="msg" role="status"></p>
    <details><summary style="font-weight:800;cursor:pointer;margin-top:8px">Upcoming releases in this issue (check the dates)</summary><ul id="e-events"></ul></details>
    <div class="widths" role="group" aria-label="Preview width">
      <button type="button" data-width="640px" aria-pressed="true">Desktop</button>
      <button type="button" data-width="375px" aria-pressed="false">Phone</button>
    </div>
    <div class="frame"><iframe id="preview" title="Newsletter preview"></iframe></div>
  </div>
</div>
</section>
</main>
{foot()}
<script type="module" src="/admin/newsletter/newsletter.js"></script>
</body></html>'''
    ld = {"@context": "https://schema.org", "@type": "WebPage", "name": "Newsletter desk", "url": url}
    return _private(head("Newsletter desk | NerdVerse", "Review the weekly NerdVerse newsletter.", url,
                         f"{SITE}assets/og.jpg?v=2", ld)).replace("</head>", NEWSLETTER_CSS + "\n</head>", 1) + body


def unsubscribe_page():
    url = f"{SITE}unsubscribe/"
    body = f'''<body class="nerdscience">
{nav()}
<main>
<header class="arc-hero"><div class="wrap"><h1 id="u-head">Unsubscribing…</h1>
<p class="lede" id="u-text">One moment.</p>
<p style="margin-top:28px"><a class="btn" href="/">Back to NerdVerse</a></p></div></header>
</main>
{foot()}
<script type="module" src="/unsubscribe/unsubscribe.js"></script>
</body></html>'''
    ld = {"@context": "https://schema.org", "@type": "WebPage", "name": "Unsubscribe", "url": url}
    return _private(head("Unsubscribe | NerdVerse", "Stop NerdVerse emails.", url, f"{SITE}assets/og.jpg?v=2", ld)) + body


def render():
    eps = load()
    (HERE / "admin" / "newsletter").mkdir(parents=True, exist_ok=True)
    (HERE / "admin" / "newsletter" / "index.html").write_text(newsletter_admin_page())
    (HERE / "unsubscribe").mkdir(exist_ok=True)
    (HERE / "unsubscribe" / "index.html").write_text(unsubscribe_page())
    (HERE / "privacy").mkdir(exist_ok=True)
    (HERE / "privacy" / "index.html").write_text(privacy_page())
    pages = []
    for ch in build.CHANNELS:
        key, slug = ch["key"], SLUGS[ch["key"]]
        lst = eps[key]
        out = HERE / slug
        out.mkdir(exist_ok=True)
        (out / "index.html").write_text(archive_page(ch, lst))
        pages.append((f"{SITE}{slug}/", max(d.get("generated", d["published"]) for d in lst)[:10] if lst else None))
        live = {d["slug"] for d in lst}
        for d in lst:
            sib = [s for s in lst if s is not d]
            (out / d["slug"]).mkdir(exist_ok=True)
            (out / d["slug"] / "index.html").write_text(episode_page(d, ch, sib))
            pages.append((d["url"], d.get("generated", d["published"])[:10]))
        for old in out.iterdir():  # a page whose JSON was removed
            if old.is_dir() and old.name not in live:
                for f in old.iterdir():
                    f.unlink()
                old.rmdir()
    print(f"rendered {sum(len(v) for v in eps.values())} episode pages and {len(build.CHANNELS)} archives")
    return pages


if __name__ == "__main__":
    render()

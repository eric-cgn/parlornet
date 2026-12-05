"""Builds the docs site (http://docs.parlornet.org/) from the repository: tools/build_docs.py runs build().

The site serves every ParlorNet server alike. Its pages, from the site's root:

    index.html              Clients: the summary grid, each game's native clients, Your own program, and the
                            browsers and telnet programs once, under Any Game (Generic) Clients
                            (adapters/clients.py), with a finder
    protocols.html          the protocols reference: an entry per key (docsite/protocols.py)
    browsers.html           what a browser needs and each browser's setup
    telnet.html             the same for telnet programs
    clients/<id>.html       one client's own page: its ratings and facts from adapters/clients.py and its prose from
                            docs/clients/<id>.md (docsite/clientpages.py), with its screenshots in img/
    setup/<id>.html         the old address of a period client's setup, pointing to its page
    eclipse-68k-fix.html    ParlorNet's patcher for Reversi The Eclipse 1.2 (docsite/eclipse.py)
    parlornet-rulebook.html ParlorNet's rulebook for GameMaster (docsite/rulebook.py)
    gamemaster-rulebooks.html  ParlorNet's game rulebooks for GameMaster and their installer
                            (docsite/gamerulebooks.py)
    download/, img/         the downloads of the patcher and the rulebooks' installer, and their READMEs (from
                            the releases pinned in docsite/downloads.json, docsite/downloads.py), the
                            patcher's screenshot, the site's emblem and its external-link icon
    running.html            running a server of your own: the README's "Run your own parlor" section and
                            deploy/README.md (docsite/running.py)
    docs.html               the docs in groups, with a finder
    docs/<name>.html        every Markdown file under docs/, rendered by adapters/mdhtml.py
    img/                    besides the files above, every picture a page shows: the client pages'
                            screenshots and the docs' diagrams (docs/diagrams/, drawn by tools/diagrams.py)
    404.html, CNAME, .nojekyll   for GitHub Pages

Only docs/ is read for docs pages (docs/clients/ becomes the client pages instead). Outside it, only the two
files running.html is made from are read: nothing else from deploy/ or anywhere else is published. A link in a
doc to another doc becomes a link to its page; to a client's Markdown, a link to the client's page; to a picture
in static/img/, the picture on the site; to any other file of the repository, a link to it at the project's
home on GitHub; to http://docs.parlornet.org/..., a link within the site. Every page is built in the web site's
frame (adapters/webstyle.py), HTML 3.2 as on the game server, under the site's own name, ParlorNet Docs, with
its own navigation and footer, and links relative to the page, so the site works from any address or a folder.
Its pages are in a light blue palette (webstyle.DOCS_BLUE), so a reader can tell them from the green game server's
pages when moving between the two. The navigation bar starts with a link back to the main site, HOME_URL, with the
external-link icon after it, in the site's own blue.

The finders: on index.html and docs.html, a script writes a box (and, on the Clients page, platform and
processor menus) that hides the rows that do not match. A browser without the script, or without the DOM
it needs, shows no box and the full list; no content depends on it. The Clients page also reads ?plat=,
?arch= and ?q= from its address, so the summary grid's links and the game server's old /frontends.htm
filters land on a narrowed list; without the script they land on the full one.
"""
import json
import os
import posixpath
import re
import shutil

from parlord import DOCS_URL, PROJECT_URL
from adapters import clients as C
from adapters import webstyle as S
from adapters.mdhtml import to_html
from adapters.webstyle import a, esc, h1, h2, p, ul
from . import clientpages, eclipse, gamerulebooks, protocols, rulebook, running

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(ROOT, "docs")
OUT = os.path.join(ROOT, "build", "docs-site")
CNAME = "docs.parlornet.org"
HOME_URL = "http://parlornet.org/"      # the main site, first in the navigation bar: plain HTTP for old browsers
NAME = "ParlorNet Docs"                 # the site's name, in the masthead and every page's title
PALETTE = S.DOCS_BLUE
HOME = C.FRONTENDS_PAGE                 # the site's home page, the Clients page: the one page with no breadcrumb
MARKER = ".parlornet-docs"          # in a folder this tool wrote, so it may empty it before writing again
GITHUB_BLOB = PROJECT_URL + "/blob/main/"
GITHUB_TREE = PROJECT_URL + "/tree/main/"

NAV = [(HOME_URL, "ParlorNet"), ("/index.html", "Clients"), ("/protocols.html", "Protocols"), ("/browsers.html", "Browsers"),
       ("/telnet.html", "Telnet programs"), ("/docs.html", "Docs"), (running.PAGE, running.TITLE),
       (PROJECT_URL, "Source")]
FOOT = ("ParlorNet Docs covers every ParlorNet server. | %s | ParlorNet is free software."
        % a(PROJECT_URL, "Source code"))

# The docs index (docs.html): (heading, [(path, title, what it does)]), in reading order. Each line reads as a
# sentence, the title first ("Clients lists ..."). Any doc not listed here is listed after these by its file
# name, by folder, so a new doc is never left out.
DOC_GROUPS = [
    ("For players", [
        ("/index.html", "Clients", "lists the programs that play each game on each kind of computer, and how to "
         "set each one up."),
        ("/browsers.html", "Browsers", "says what a browser needs and how to set each one up."),
        ("/telnet.html", "Telnet programs", "says what a telnet program needs and how to set each one up."),
        ("/protocols.html", "Protocols", "lists every protocol a ParlorNet server can speak, by its key."),
        ("/docs/protocols.html", "Supported protocols", "explains how to connect, sign up and sign in with each "
         "protocol, and gives its history."),
        ("/docs/accounts.html", "Accounts", "covers the sign-in methods, signing up and what a server can ask."),
        ("/docs/modern-client.html", "ParlorNet Play", "lets you play in a current browser on a computer, phone "
         "or tablet."),
        ("/docs/play-notifications.html", "Play notifications", "explains how to turn ParlorNet Play's "
         "notifications on and off in each browser, and what they say."),
        ("/docs/apple2.html", "ParlorNet for the Apple IIe", "is the player's guide to the program for the Apple "
         "IIe and IIgs."),
        ("/docs/serial.html", "Serial connections", "explains how to reach a parlor over a serial line with a "
         "WiFi modem, a Unix login, ATZ, tcpser or a bridge, and which cable to use."),
        ("/docs/chat-commands.html", "Chat commands", "lists the commands you can type in the chat-style "
         "consoles."),
        ("/docs/clients.html", "Program sources and licenses", "says where each program comes from and under "
         "what license, and why some programs are left out."),
        ("/eclipse-68k-fix.html", "Eclipse 68k Fix", "lets Reversi The Eclipse 1.2 connect from a 68k Mac."),
        ("/parlornet-rulebook.html", "ParlorNet rulebook", "lets GameMaster on a Mac play a parlor's games."),
        ("/gamemaster-rulebooks.html", "Game rulebooks", "add ParlorNet's games to GameMaster, with an "
         "installer."),
    ]),
    ("For people writing a client", [
        ("/docs/pnp.html", "Protocol guide", "explains PARLORNET/1 step by step, from signing in to tables and "
         "every game, with sample sessions."),
        ("/docs/protocol.html", "Native protocol", "is the reference for PARLORNET/1."),
        ("/docs/transports.html", "Transports", "covers serial lines, modems and bridges."),
        ("/docs/bandwidth.html", "Bandwidth", "shows what a game costs on a slow line."),
        ("/docs/design.html", "Frontend design", "says how a frontend should look and work, with the principles, "
         "the program flow from connecting to signing out, and the words every frontend shares."),
        ("/docs/design/trust.html", "Trust", "sets the rules that clients and server extensions follow, so that "
         "the server decides."),
    ]),
    ("For operators and developers", [
        (running.PAGE, running.TITLE, "shows how to run a parlor of your own, from the quick start to installing "
         "on a Docker host, ParlorNet Play over HTTPS and the admin menus."),
        (PROJECT_URL, "Source code", "is the project's home on GitHub."),
        ("/docs/adapters.html", "Server extensions", "explains how the server extensions are built."),
        ("/docs/architecture.html", "Architecture", "describes the core, the games and the server extensions."),
        ("/docs/games-howto.html", "Adding a game", "explains how to write a game's plugin and its web and "
         "telnet module."),
        ("/docs/plugins.html", "Game plugins", "describes the plugin interface."),
        ("/docs/alerts.html", "Admin alerts", "explains the mail an operator gets when something needs a look, the "
         "daily summary and the settings for both."),
        ("/docs/analytics.html", "Analytics", "explains the event stream, the providers an operator can add, the "
         "events reported, the intake for an operator's own tools and what it records."),
        ("/docs/security-design.html", "Security design", "covers identity, sign-in, sessions and the extension "
         "channel."),
        ("/docs/auth-federation.html", "Auth and deployment", "covers the kinds of deployment and how players sign in."),
        ("/docs/site.html", "Web sites", "describes the game server's pages, this docs site and their page "
         "frame."),
        ("/docs/backlog.html", "Backlog", "records ideas for later."),
    ]),
]
FOLDERS = [("types", "Game type specs"), ("design", "Design notes"), ("", "Other docs")]
SKIP_IN_INDEX = {"/docs/frontends.html"}        # the old frontends guide: a short page that links on


def games():
    """[(name, type)] of every game in build order (adapters/web.py's list and the game modules)."""
    from adapters.web import game_rows
    return [(r["name"], r["type"]) for r in game_rows()]


def doc_files():
    """{site path: Markdown file} of every doc under docs/: /docs/types/reversi-1.html -> its path."""
    out = {}
    for root, _, files in os.walk(DOCS_DIR):
        if os.path.relpath(root, DOCS_DIR).replace(os.sep, "/").split("/")[0] == "clients":
            continue                    # the client pages (docsite/clientpages.py)
        for f in files:
            if f.endswith(".md"):
                full = os.path.join(root, f)
                rel = os.path.relpath(full, DOCS_DIR)[:-3].replace(os.sep, "/")
                out["/docs/%s.html" % rel] = full
    return dict(sorted(out.items()))


def menu_of(path, current=None):
    """The menu a page sits under: the navigation bar's entry it is part of (current), or for a page the bar
    does not name, the docs index when that lists it (DOC_GROUPS). None for a page under no menu."""
    if current:
        return current
    listed = {href for _, items in DOC_GROUPS for href, _, _ in items}
    return "/docs.html" if path in listed else None


def breadcrumb(path, title, current=None):
    """The steps of the breadcrumb line above a page's title (webstyle.crumbs_html): its menu's entry in the
    navigation bar, then the page itself ("Clients > GameMaster"). A page of the bar shows its own name alone,
    and the home page (HOME) has none. The main site, first in the bar, is never part of it."""
    if path == HOME:
        return None
    menu = menu_of(path, current)
    return ([(menu, dict(NAV)[menu])] if menu and menu != path else []) + [(None, title)]


def frame(title, body, path, current=None, head_extra="", refresh=None):
    """A page of the site at path, its title after the site's name ("ParlorNet Docs: Clients"), with its
    breadcrumb line under the navigation bar. current: the navigation bar's entry it is part of (menu_of)."""
    menu = menu_of(path, current)
    return S.frame("%s: %s" % (NAME, title), body, nav=S.nav_html(NAV, menu, (HOME_URL,)), foot=FOOT,
                   head_extra=head_extra, refresh=refresh, name=NAME, crumbs=breadcrumb(path, title, menu))


# ---- the finders ------------------------------------------------------------------------------------

FINDER_JS = r"""<script language="JavaScript"><!--
var pnRuns = %(runs)s, pnRows = [], pnGroups = [], pnCount = null;
function pnText(e) { return (e.textContent || e.innerText || "").toLowerCase(); }
function pnPick(s) { return s ? s.options[s.selectedIndex].value : ""; }
function pnFind() {
  var f = document.forms["pnfind"], words = f.q.value.toLowerCase().split(/\s+/), plat = pnPick(f.plat),
      arch = pnPick(f.arch), shown = 0, i, j, k;
  for (i = 0; i < pnRows.length; i++) {
    var r = pnRows[i], ok = true, t = pnText(r.el);
    for (j = 0; j < words.length; j++) if (words[j] && t.indexOf(words[j]) < 0) ok = false;
    if (ok && (plat || arch)) {
      ok = false;
      for (k = 0; k < r.runs.length; k++) {
        var pa = r.runs[k].split(":");
        if ((!plat || pa[0] == plat) && (!arch || pa[1] == arch)) ok = true;
      }
    }
    r.el.style.display = ok ? "" : "none";
    r.on = ok;
    if (ok) shown++;
  }
  for (i = 0; i < pnGroups.length; i++) {
    var g = pnGroups[i], any = false;
    for (j = 0; j < g.rows.length; j++) if (g.rows[j].on) any = true;
    g.el.style.display = any ? "" : "none";
    g.note.style.display = any ? "none" : "";
  }
  pnCount.nodeValue = " Showing " + shown + " of " + pnRows.length + ".";
}
function pnReset() {
  var f = document.forms["pnfind"];
  f.q.value = "";
  if (f.plat) { f.plat.selectedIndex = 0; f.arch.selectedIndex = 0; }
  pnFind();
}
function pnGroup(el, row, none) {
  for (var i = 0; i < pnGroups.length; i++) if (pnGroups[i].el == el) { pnGroups[i].rows.push(row); return; }
  var note = document.createElement("p"), face = document.createElement("font");
  face.setAttribute("face", %(face)s);
  face.setAttribute("size", "2");
  face.appendChild(document.createTextNode(none));
  note.appendChild(face);
  note.style.display = "none";
  el.parentNode.insertBefore(note, el);
  pnGroups.push({el: el, rows: [row], note: note});
}
function pnInit() {
  var f = document.forms["pnfind"], i, j;
  if (!f) return;
  if (pnRuns) {
    var trs = document.getElementsByTagName("tr");
    for (i = 0; i < trs.length; i++) {
      var links = trs[i].getElementsByTagName("a");
      for (j = 0; j < links.length; j++) {
        var h = links[j].getAttribute("href");
        if (pnRuns[h] && pnText(links[j]) == "setup") {
          var row = {el: trs[i], runs: pnRuns[h], on: true}, t = trs[i];
          while (t && t.tagName != "TABLE") t = t.parentNode;
          pnRows.push(row);
          if (t) pnGroup(t, row, /^(browsers|telnet)\.html/.test(h) ? %(none_here)s : %(no_native_here)s);
          break;
        }
      }
    }
  } else {
    var lis = document.getElementsByTagName("li");
    for (i = 0; i < lis.length; i++) {
      var row = {el: lis[i], runs: [], on: true};
      pnRows.push(row);
      pnGroup(lis[i].parentNode, row, "Nothing here matches.");
    }
  }
  pnCount = document.createTextNode("");
  f.getElementsByTagName("font")[0].appendChild(pnCount);
  var q = location.search.substring(1).split("&");
  for (i = 0; i < q.length; i++) {
    var kv = q[i].split("="), v = decodeURIComponent((kv[1] || "").replace(/\+/g, " ")), s = f[kv[0]];
    if (kv[0] == "q") f.q.value = v;
    else if ((kv[0] == "plat" || kv[0] == "arch") && s)
      for (j = 0; j < s.options.length; j++) if (s.options[j].value == v) s.selectedIndex = j;
  }
  pnFind();
  if (location.hash) location.hash = location.hash;
}
if (document.getElementsByTagName && document.createTextNode && document.forms) {
  document.write(%(form)s);
  window.onload = pnInit;
}
//--></script>
"""


def finder(clients):
    """The finder's script. clients: the Clients page's (text, platform and processor, over the client rows);
    otherwise the docs index's (text, over the list items)."""
    def select(name, title, options):
        return '<select name="%s"%s onchange="pnFind()">%s</select>' % (name, S.ident("pn-" + name, title), "".join(
            '<option value="%s">%s' % (v, esc(label)) for v, label in [("", "Any")] + options))
    menus = (" %s: %s %s: %s" % (S.label("pn-plat", "Platform"), select("plat", "Show only this platform", C.PLATFORMS),
                                 S.label("pn-arch", "Processor"), select("arch", "Show only this processor", C.ARCHS))
             if clients else "")
    form = ('<form name="pnfind" action="#" onsubmit="pnFind(); return false;"><p><font face="%s" size="2">'
            '%s: <input name="q" size="16"%s onkeyup="pnFind()">%s <input type="button" value="Show all" '
            'onclick="pnReset()"></font></p></form>'
            % (S.TEXT_FACE, S.label("pn-q", "Find"), S.ident("pn-q", "Words to look for"), menus))
    runs = ({c.href().lstrip("/"): ["%s:%s" % (pl, ar) for pl, archs in c.runs for ar in archs] for c in C.ALL}
            if clients else None)
    return FINDER_JS % {"runs": json.dumps(runs, sort_keys=True),
                        "form": json.dumps(form).replace("</", "<\\/"),     # no end tag inside the script
                        "none_here": json.dumps(C.NONE_HERE), "no_native_here": json.dumps(C.NO_NATIVE_HERE),
                        "face": json.dumps(S.TEXT_FACE)}


# ---- pages ------------------------------------------------------------------------------------------

def doc_title(md, rel):
    return next((l[2:].strip() for l in md.split("\n") if l.startswith("# ")), rel)


def link_fixer(md_dir):
    """The link fix for a doc in md_dir (a folder of the repository: docs, docs/types): another doc -> its
    page; a link into the docs site -> within the site; any other file of the repository -> GitHub."""
    def fix(u):
        if u.startswith(DOCS_URL):
            rest = u[len(DOCS_URL):]
            return "/" + (rest if rest and not rest.startswith(("#", "?")) else "index.html" + rest)
        if re.match(r"^[a-z]+:", u) or u.startswith("#"):
            return u
        path, sep, frag = u.partition("#")
        target = posixpath.normpath(posixpath.join(md_dir, path))
        full = os.path.join(ROOT, *target.split("/"))
        m = re.match(r"^docs/clients/([a-z0-9-]+)\.md$", target)
        if m and m.group(1) in C.BY_ID:
            return C.BY_ID[m.group(1)].href() + sep + frag
        if target.startswith("docs/clients/") and os.path.exists(full):
            return (GITHUB_TREE if os.path.isdir(full) else GITHUB_BLOB) + target + sep + frag
        if target.startswith("static/img/") and os.path.isfile(full):
            return "/img/" + target.rsplit("/", 1)[1]
        if target.startswith("docs/") and target.endswith(".md") and os.path.isfile(full):
            return "/" + target[:-3] + ".html" + sep + frag
        if os.path.isdir(full):
            return GITHUB_TREE + target
        return GITHUB_BLOB + target + sep + frag
    return fix


def doc_page(path, md_file):
    with open(md_file, encoding="utf-8") as f:
        md = f.read().encode("ascii", "replace").decode("ascii")
    rel = path[len("/docs/"):-len(".html")]
    fix = link_fixer(posixpath.dirname("docs/" + rel))
    body = to_html(md, fix, clientpages.figure)
    body += p(a(GITHUB_BLOB + "docs/" + rel + ".md", "This doc on GitHub"), 2)
    return frame(doc_title(md, rel), body, path, "/docs.html")


def docs_index(docs):
    """docs.html: the docs in groups with a line on each, then every other doc by folder and file name."""
    listed, out = set(), []
    for title, items in DOC_GROUPS:
        lines = []
        for href, name, what in items:
            if href.startswith("/docs/") and href.split("#")[0] not in docs:
                continue
            listed.add(href)
            lines.append("%s %s" % (a(href, "<b>%s</b>" % esc(name)), esc(what)))
        out.append(h2(None, esc(title)) + ul(lines))
    rest = {}
    for path in docs:
        if path not in listed and path not in SKIP_IN_INDEX:
            rest.setdefault(path[len("/docs/"):-len(".html")].rpartition("/")[0], []).append(path)
    order = [f for f, _ in FOLDERS]
    for folder in sorted(rest, key=lambda f: order.index(f) if f in order else len(order)):
        out.append(h2(folder or None, esc(dict(FOLDERS).get(folder, folder))) +
                   ul(a(x, esc(x[len("/docs/"):-len(".html")].rpartition("/")[2])) for x in rest[folder]))
    body = (h1("Docs") +
            p("These docs explain how ParlorNet works, how to play on a ParlorNet server, how to write a client "
              "of your own and how to run a server. They are written in Markdown and kept in the docs folder of "
              "the source.") +
            finder(False) + "".join(out))
    return frame("Docs", body, "/docs.html", "/docs.html")


def pages():
    """{site path: page HTML, links still from the site's root}, in the site's palette."""
    with S.using(PALETTE):
        return _pages()


def _pages():
    gs = games()
    docs = doc_files()
    out = {
        "/index.html": frame("Clients", C.frontends_body(gs, finder(True)), "/index.html", "/index.html"),
        "/protocols.html": frame("Protocols", protocols.protocols_body(gs), "/protocols.html", "/protocols.html"),
        "/browsers.html": frame("Browsers", C.browsers_body(), "/browsers.html", "/browsers.html"),
        "/telnet.html": frame("Telnet programs", C.telnet_body(), "/telnet.html", "/telnet.html"),
        "/eclipse-68k-fix.html": frame("Eclipse 68k Fix", eclipse.eclipse_fix_body(), "/eclipse-68k-fix.html"),
        rulebook.PAGE: frame("ParlorNet rulebook for GameMaster", rulebook.body(), rulebook.PAGE),
        gamerulebooks.PAGE: frame("ParlorNet game rulebooks for GameMaster", gamerulebooks.body(),
                                  gamerulebooks.PAGE),
        "/docs.html": docs_index(docs),
        running.PAGE: frame(running.TITLE, running.body(link_fixer), running.PAGE, running.PAGE),
        "/404.html": frame("Not found", h1("Not found") + p(
            "There is no page at this address. Try the %s, %s, %s or %s page."
            % (a("/index.html", "Clients"), a("/protocols.html", "Protocols"), a("/docs.html", "Docs"),
               a(running.PAGE, running.TITLE))), "/404.html"),
    }
    fix = link_fixer(clientpages.PAGES_REL)
    for c in C.EVERY:
        out[c.href()] = frame(c.name, clientpages.client_body(c, fix), c.href(), "/index.html")
    for path, c in C.OLD_SETUP_PAGES.items():
        out[path] = frame(c.name, clientpages.moved_body(c), path, "/index.html",
                          refresh=(0, relative(path.lstrip("/"), c.href())))
    for path, md_file in docs.items():
        out[path] = doc_page(path, md_file)
    return out


LINK_RE = re.compile(r'(\b(?:href|src)=")(/(?!/)[^"]*)(")')


def relative(page, target):
    """A link from the site's root (/docs/pnp.html#x) as seen from page (docs/types/reversi-1.html)."""
    m = re.match(r"([^?#]*)(.*)\Z", target, re.S)
    path, rest = m.group(1), m.group(2)
    if path in ("", "/"):
        path = "/index.html"
    rel = posixpath.relpath(path.lstrip("/"), posixpath.dirname(page) or ".")
    return rel + rest


def relativize(page, html):
    return LINK_RE.sub(lambda m: m.group(1) + relative(page, m.group(2)) + m.group(3), html)


def files():
    """{site path: bytes}: every file of the site, pages with their links made relative (404.html keeps them
    from the root: GitHub Pages shows it at any address)."""
    out, shown = {}, set()
    for path, html in pages().items():
        name = path.lstrip("/")
        out[name] = (html if name == "404.html" else relativize(name, html)).encode("ascii")
        shown.update(re.findall(r'<img src="/(img/[^"]+)"', html))
    from adapters.web import make_gif
    out[S.EMBLEM.lstrip("/")] = S.emblem_gif(make_gif, PALETTE)
    out[S.EXTERNAL.lstrip("/")] = S.external_gif(PALETTE)
    out.update(eclipse.files())
    out.update(rulebook.files())
    out.update(gamerulebooks.files())
    out.update(clientpages.files())
    for name in shown - set(out):       # the docs' diagrams and any other picture from static/img/
        out[name] = clientpages.read_file("static/" + name)
    out["CNAME"] = (CNAME + "\n").encode("ascii")
    out[".nojekyll"] = b""
    out[MARKER] = b"Written by tools/build_docs.py; the folder is emptied before each build.\n"
    return out


def build(out_dir=OUT):
    """Write the site into out_dir (made if need be). A folder this tool wrote before is emptied first; any
    other folder must be empty. Returns {site path: bytes}."""
    if os.path.isdir(out_dir) and os.listdir(out_dir):
        if not os.path.exists(os.path.join(out_dir, MARKER)):
            raise SystemExit("%s is not empty and was not written by this tool; give an empty folder" % out_dir)
        for name in os.listdir(out_dir):
            full = os.path.join(out_dir, name)
            shutil.rmtree(full) if os.path.isdir(full) and not os.path.islink(full) else os.unlink(full)
    site = files()
    for name, data in site.items():
        full = os.path.join(out_dir, *name.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
    return site

"""HTML for the web console — server-rendered, no framework, no assets to fetch.

Every page is one self-contained string: the CSS is inline and there is no JavaScript bundle, no
CDN and no build step. That is a deliberate constraint rather than minimalism for its own sake —
the console runs inside the worker container on a network that may not reach the internet, and a
page that silently loses its stylesheet on a locked-down host is worse than a plain one.

Escaping is not optional here: every value on these pages comes from the store, which is now
written to by a web form. :func:`escape` is applied to each interpolation, and
the few places that emit JSON for the page do it through :func:`json_script`, which closes the
one hole ``json.dumps`` leaves in an HTML context.

The palette follows the status vocabulary the rest of dbabrain already uses — the severity emoji in
``dbabrain/telegram/severity.py`` and the report colours — so "red means failing" carries over from
the Telegram alerts without anyone learning a second convention.
"""

from __future__ import annotations

import html
import json
from typing import Any

from dbabrain.lib import field_names


def escape(value: Any) -> str:
    """HTML-escape anything on its way into a page — including into an attribute.

    ``quote=True`` is not the default and is the half that matters here: without it a value
    containing a double quote breaks out of ``value="..."`` and can add its own attributes. Every
    interpolation below goes through this, whether it lands in text or in an attribute, because
    remembering which is which per call site is exactly the decision that eventually gets wrong.
    """
    return html.escape(str(value if value is not None else ""), quote=True)


_STYLE = """
:root {
  --bg: #0f1115; --panel: #171a21; --panel-2: #1e222b; --line: #2a2f3a;
  --text: #e6e8ee; --muted: #9aa3b2; --accent: #4f8cff;
  --ok: #3fb950; --warn: #d29922; --bad: #f85149; --idle: #6e7681;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
       font: 14px/1.5 "Segoe UI", system-ui, -apple-system, sans-serif; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
header.top { display: flex; align-items: center; justify-content: space-between; gap: 16px;
             padding: 14px 24px; background: var(--panel); border-bottom: 1px solid var(--line); }
header.top h1 { font-size: 16px; margin: 0; letter-spacing: .3px; }
header.top .who { color: var(--muted); font-size: 13px; }
header.top form { display: inline; }
main { padding: 24px; max-width: 1500px; margin: 0 auto; }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 10px;
        padding: 16px 18px; }
.card h2 { margin: 0 0 2px; font-size: 15px; display: flex; align-items: center; gap: 8px; }
.card p.summary { color: var(--muted); margin: 6px 0 12px; font-size: 13px; }

/* The console proper: a fixed app list on the left, one app's detail on the right. */
.shell { display: flex; align-items: stretch; min-height: calc(100vh - 57px); }
nav.apps { width: 260px; flex: 0 0 260px; background: var(--panel);
           border-right: 1px solid var(--line); padding: 10px 0 24px; overflow-y: auto; }
nav.apps .group { color: var(--muted); font-size: 11px; letter-spacing: .6px;
                  text-transform: uppercase; padding: 14px 18px 6px; }
nav.apps a { display: flex; align-items: center; gap: 9px; padding: 7px 18px; color: var(--text);
             font-size: 13px; border-left: 2px solid transparent; }
nav.apps a:hover { background: var(--panel-2); text-decoration: none; }
nav.apps a.active { background: var(--panel-2); border-left-color: var(--accent);
                    color: var(--accent); font-weight: 600; }
nav.apps a .ord { color: var(--idle); font-variant-numeric: tabular-nums; font-size: 11px;
                  min-width: 16px; }
nav.apps a .name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
nav.apps a .count { color: var(--idle); font-size: 11px; }
section.detail { flex: 1; padding: 22px 28px 40px; min-width: 0; }
section.detail > h2 { margin: 0 0 4px; font-size: 18px; }
section.detail > p.lede { color: var(--muted); margin: 0 0 4px; font-size: 13.5px; max-width: 70ch; }
section.detail > p.meta { color: var(--idle); margin: 0 0 20px; font-size: 12px; }
.tiles { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 22px; }
.tile { background: var(--panel); border: 1px solid var(--line); border-radius: 9px;
        padding: 12px 16px; min-width: 120px; }
.tile .n { font-size: 22px; font-weight: 600; font-variant-numeric: tabular-nums; }
.tile .l { color: var(--muted); font-size: 12px; margin-top: 2px; }
.tile.bad .n { color: var(--bad); } .tile.warn .n { color: var(--warn); }
.tile.ok .n { color: var(--ok); }
h3.block { font-size: 13px; color: var(--muted); font-weight: 500; margin: 24px 0 10px;
           text-transform: uppercase; letter-spacing: .5px; }
.cmd { background: var(--panel-2); border: 1px solid var(--line); border-radius: 8px;
       padding: 10px 12px; margin-bottom: 8px; }
.cmd .name { font-weight: 600; font-size: 13px; }
.cmd .meta { color: var(--muted); font-size: 12px; margin-top: 3px;
             display: flex; flex-wrap: wrap; gap: 4px 12px; }
.cmd code { font-size: 11px; color: var(--muted); word-break: break-all; }
.dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; }
.dot.ok { background: var(--ok); } .dot.bad { background: var(--bad); }
.dot.warn { background: var(--warn); } .dot.idle { background: var(--idle); }
.tag { font-size: 11px; padding: 1px 7px; border-radius: 999px; border: 1px solid var(--line);
       color: var(--muted); }
.tag.ok { color: var(--ok); border-color: #23502c; }
.tag.bad { color: var(--bad); border-color: #5c2325; }
.tag.warn { color: var(--warn); border-color: #57430f; }
.tag.off { color: var(--idle); }
.cfg { margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--line); font-size: 12px; }
.cfg a { display: inline-block; margin: 2px 10px 2px 0; }
.cfg .count { color: var(--muted); }
.none { color: var(--idle); font-size: 12px; font-style: italic; }
footer { color: var(--muted); font-size: 12px; padding: 8px 24px 28px; text-align: center; }
button, input[type=submit] { font: inherit; cursor: pointer; border-radius: 6px;
       border: 1px solid var(--line); background: var(--panel-2); color: var(--text);
       padding: 7px 14px; }
button.primary { background: var(--accent); border-color: var(--accent); color: #fff;
       width: 100%; padding: 10px; font-weight: 600; }
button:hover { border-color: var(--accent); }
.login-wrap { min-height: 100vh; display: flex; align-items: center; justify-content: center;
              padding: 24px; }
.login { width: 100%; max-width: 360px; background: var(--panel); border: 1px solid var(--line);
         border-radius: 12px; padding: 28px; }
.login h1 { margin: 0 0 4px; font-size: 19px; }
.login p.sub { color: var(--muted); margin: 0 0 22px; font-size: 13px; }
.login label { display: block; font-size: 12px; color: var(--muted); margin: 14px 0 5px; }
.login input { width: 100%; padding: 9px 11px; border-radius: 6px; border: 1px solid var(--line);
               background: var(--bg); color: var(--text); font: inherit; }
.login input:focus { outline: none; border-color: var(--accent); }
.login .actions { margin-top: 22px; }
.alert { border-radius: 6px; padding: 9px 12px; font-size: 13px; margin-bottom: 4px; }
.alert.bad { background: #2a1416; border: 1px solid #5c2325; color: #ffb4ae; }
.alert.info { background: #14212a; border: 1px solid #234a5c; color: #9fd3ea; }
.alert.ok { background: #12210f; border: 1px solid #23502c; color: #a7e0ad; }
.crumbs { color: var(--muted); font-size: 12px; margin-bottom: 14px; }
.wide { max-width: 1100px; margin: 0 auto; }
table.records { width: 100%; border-collapse: collapse; font-size: 13px; }
table.records th { text-align: left; color: var(--muted); font-weight: 500; font-size: 12px;
       border-bottom: 1px solid var(--line); padding: 7px 10px; }
table.records td { border-bottom: 1px solid var(--line); padding: 7px 10px; vertical-align: top; }
table.records tr.retired td { opacity: .55; }
table.records td.key { font-family: ui-monospace, Consolas, monospace; }
table.records td.actions { text-align: right; white-space: nowrap; }
.section-title { display: flex; align-items: baseline; justify-content: space-between;
       margin: 22px 0 8px; }
.section-title h3 { margin: 0; font-size: 14px; }
.section-title .keys { color: var(--muted); font-size: 12px; }
textarea.json { width: 100%; min-height: 420px; padding: 12px; border-radius: 8px;
       border: 1px solid var(--line); background: var(--bg); color: var(--text);
       font-family: ui-monospace, Consolas, monospace; font-size: 12.5px; line-height: 1.55;
       resize: vertical; }
textarea.json:focus { outline: none; border-color: var(--accent); }
.row-actions { display: flex; gap: 10px; align-items: center; margin-top: 14px; flex-wrap: wrap; }
.row-actions .spacer { flex: 1; }
button.danger { color: var(--bad); border-color: #5c2325; }
button.danger:hover { background: #2a1416; border-color: var(--bad); }
button.small { padding: 4px 10px; font-size: 12px; }
.history { margin-top: 26px; font-size: 12.5px; }
.history h3 { font-size: 14px; margin: 0 0 8px; }
.history .entry { border-left: 2px solid var(--line); padding: 4px 0 4px 12px; margin-bottom: 6px;
       color: var(--muted); }
.history .entry b { color: var(--text); font-weight: 600; }
.hint { color: var(--muted); font-size: 12px; margin: 6px 0 0; }
form.inline { display: inline; }
table.fields { width: 100%; border-collapse: collapse; font-size: 13px; }
table.fields th { text-align: left; color: var(--muted); font-weight: 500; font-size: 12px;
       border-bottom: 1px solid var(--line); padding: 6px 10px; }
table.fields td { border-bottom: 1px solid var(--line); padding: 5px 10px; vertical-align: top; }
table.fields td.name { width: 30%; color: var(--text); font-size: 12.5px; white-space: nowrap; }
table.fields td.name .k { color: var(--muted); font-size: 11px; margin-left: 6px; }
table.fields td.val { width: 70%; }
table.fields tr.section td { background: var(--panel-2); border-top: 1px solid var(--line);
       padding-top: 9px; padding-bottom: 9px; }
table.fields tr.section .label { font-weight: 600; font-size: 12.5px; }
table.fields tr.section .hint { color: var(--muted); font-size: 11.5px; margin-left: 10px; }
table.fields input[type=text], table.fields input[type=number], table.fields textarea {
       width: 100%; padding: 5px 8px; border-radius: 5px; border: 1px solid var(--line);
       background: var(--bg); color: var(--text); font: inherit; font-size: 12.5px; }
table.fields textarea { font-family: ui-monospace, Consolas, monospace; font-size: 12px;
       resize: vertical; }
table.fields input:focus, table.fields textarea:focus { outline: none; border-color: var(--accent); }
table.fields input[readonly], table.fields textarea[readonly] { color: var(--muted); }
table.fields .indent { display: inline-block; }
table.fields .null-hint { color: var(--idle); font-size: 11px; margin-left: 8px; }
label.check { display: inline-flex; align-items: center; gap: 7px; cursor: pointer;
       font-size: 12.5px; color: var(--muted); }
label.check input { width: 15px; height: 15px; accent-color: var(--accent); }
details.raw { margin-top: 20px; border: 1px solid var(--line); border-radius: 8px;
       padding: 10px 14px; background: var(--panel); }
details.raw summary { cursor: pointer; color: var(--muted); font-size: 12.5px; }
details.raw[open] summary { margin-bottom: 10px; }
details.raw p.hint { margin-top: 0; }
.logbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.logbar select { font: inherit; font-size: 12.5px; padding: 5px 9px; border-radius: 6px;
       border: 1px solid var(--line); background: var(--bg); color: var(--text); max-width: 340px; }
.logbar .note { color: var(--muted); font-size: 12px; }
#logscroll { max-height: 62vh; overflow-y: auto; border: 1px solid var(--line);
       border-radius: 8px; background: var(--panel); }
table.logrows { width: 100%; border-collapse: collapse;
       font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
table.logrows td { padding: 3px 10px; border-bottom: 1px solid #20242d; vertical-align: top;
       white-space: pre-wrap; word-break: break-word; }
table.logrows td.t { white-space: nowrap; color: var(--muted); width: 1%; }
table.logrows td.lv { white-space: nowrap; width: 1%; font-weight: 600; }
table.logrows td.fn { white-space: nowrap; width: 1%; color: var(--muted); }
table.logrows tr.LOGGING td.lv { color: var(--idle); }
table.logrows tr.WARNING td.lv { color: var(--warn); }
table.logrows tr.ERROR td.lv, table.logrows tr.CRITICAL td.lv { color: var(--bad); }
table.logrows tr.raw td { color: var(--muted); }
#logmore { padding: 10px; text-align: center; color: var(--muted); font-size: 12px; }
/* Users (Administration) */
.sub { color: var(--muted); font-size: 11.5px; }
.lvlnum { color: var(--idle); font-size: 11px; font-variant-numeric: tabular-nums; }
td.num { font-variant-numeric: tabular-nums; text-align: right; }
table.users tr.manage-row td { border-top: none; padding-top: 0; }
details.manage summary { cursor: pointer; color: var(--accent); font-size: 12px; }
details.manage form.act { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center;
       margin: 8px 0; padding: 8px 10px; border: 1px solid var(--line); border-radius: 8px;
       background: var(--panel-2); font-size: 12.5px; }
details.manage form.act b { min-width: 74px; }
details.manage input, details.manage select, form.newuser input, form.newuser select {
       font: inherit; font-size: 12.5px; padding: 5px 8px; border-radius: 6px;
       border: 1px solid var(--line); background: var(--bg); color: var(--text); }
details.manage input.lvl { width: 72px; }
details.manage input.confirm { width: 150px; }
form.newuser .grid { display: grid; grid-template-columns: repeat(4, minmax(150px, 1fr)); gap: 10px 14px;
       margin-bottom: 10px; }
form.newuser label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
form.newuser label.check { flex-direction: row; align-items: center; }
button:disabled { opacity: .45; cursor: not-allowed; }
.ai-filter { display: flex; gap: 10px; align-items: center; margin: 4px 0 10px; font-size: 13px; }
.ai-filter select { padding: 4px 6px; }
table.records td.q { max-width: 520px; }
pre.ai { white-space: pre-wrap; word-break: break-word; margin: 6px 0; padding: 8px 10px; font-size: 12px;
         background: #f8fafc; border: 1px solid var(--line, #e5e7eb); border-radius: 6px; max-height: 420px;
         overflow: auto; }
.ai-msg { margin-bottom: 10px; }
.ai-msg .role { font-size: 12px; color: var(--muted); }
"""

#: The sign-in and password pages: Tabler's sign-in layout - the product mark above a centred card
#: on a light page - in the report pages' palette (lib.page_style), so the first thing a person sees
#: looks like the pages they came to read (the operator, 2026-10-02).
_AUTH_STYLE = """
:root { --bg:#f5f6f8; --surface:#ffffff; --ink:#1b2430; --muted:#64748b; --line:#e5e9ef;
        --brand:#0f2540; --brand-2:#1d3b5e; --link:#1d4ed8; --crit:#dc2626; --ok:#15803d; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink);
       font: 14px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
.auth { min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 24px; }
.auth-box { width: 100%; max-width: 400px; }
.brand { display: flex; align-items: center; justify-content: center; gap: 10px; margin-bottom: 22px;
         font-weight: 700; font-size: 18px; color: var(--brand); letter-spacing: -.01em; }
.brand .mark { display: inline-flex; align-items: center; justify-content: center; width: 34px;
               height: 34px; border-radius: 9px; color: #fff; font-size: 13px; letter-spacing: .04em;
               background: linear-gradient(135deg, var(--brand), var(--brand-2)); }
.auth-card { background: var(--surface); border: 1px solid var(--line); border-radius: 12px;
             padding: 28px 28px 24px; box-shadow: 0 1px 2px rgba(16,24,40,.05); }
.auth-card h2 { margin: 0 0 4px; font-size: 19px; text-align: center; }
.auth-card p.sub { margin: 0 0 18px; color: var(--muted); font-size: 13px; text-align: center; }
.auth-card label { display: block; font-size: 13px; font-weight: 600; margin: 14px 0 6px; }
.auth-card input { width: 100%; padding: 9px 11px; border-radius: 7px; border: 1px solid var(--line);
                   background: #fff; color: var(--ink); font: inherit; }
.auth-card input:focus { outline: none; border-color: var(--link); box-shadow: 0 0 0 3px rgba(29,78,216,.12); }
.pw { position: relative; display: block; }
.pw input { padding-right: 64px; }
.pw button { position: absolute; right: 6px; top: 50%; transform: translateY(-50%); border: none;
             background: none; color: var(--link); font: inherit; font-size: 12px; cursor: pointer; padding: 4px 6px; }
button.primary { width: 100%; margin-top: 22px; padding: 10px; border-radius: 7px; border: none;
                 background: var(--brand); color: #fff; font: inherit; font-weight: 600; cursor: pointer; }
button.primary:hover { background: var(--brand-2); }
.alert { border-radius: 7px; padding: 9px 12px; font-size: 13px; margin-bottom: 4px; }
.alert.bad { background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; }
.alert.info { background: #eff6ff; border: 1px solid #c7dbfd; color: #1e3a8a; }
.alert code { font-size: 12px; }
.foot { text-align: center; color: var(--muted); font-size: 12px; margin-top: 18px; }
"""

_SHOW_PASSWORD = ("var i=this.previousElementSibling;i.type=i.type==='password'?'text':'password';"
                  "this.textContent=i.type==='password'?'Show':'Hide';")


def _auth_document(title: str, body: str) -> str:
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{_AUTH_STYLE}</style></head>"
        f"<body>{body}</body></html>"
    )


def _password_input(name: str, *, autocomplete: str, autofocus: bool = False) -> str:
    """A password field with Tabler's show/hide toggle beside it."""
    focus = " autofocus" if autofocus else ""
    return (f'<span class="pw"><input id="{escape(name)}" name="{escape(name)}" type="password" '
            f'autocomplete="{escape(autocomplete)}" required{focus}>'
            f'<button type="button" onclick="{_SHOW_PASSWORD}">Show</button></span>')


def _document(title: str, body: str) -> str:
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title><style>{_STYLE}</style></head>"
        f"<body>{body}</body></html>"
    )


def json_script(payload: Any) -> str:
    """Embed JSON in a page without letting it close the script element.

    ``json.dumps`` escapes nothing an HTML parser cares about, so a config value containing
    ``</script>`` ends the block and everything after it is parsed as markup. Escaping the three
    sequences that can start a tag is the whole fix, and it keeps the text valid JSON.
    """
    from dbabrain.lib.html_json import json_for_html

    return json_for_html(payload, default=str)


# --------------------------------------------------------------------------- #
# Login
# --------------------------------------------------------------------------- #
def login_page(*, prefix: str, csrf: str, next_url: str = "", has_users: bool = True,
               error: str = "", username: str = "", first_run: bool = False) -> str:
    """The login form. ``has_users=False`` explains a store with no accounts yet; ``csrf`` is the token its post carries.

    Without that branch a fresh deployment answers every attempt with "wrong username or
    password", which reads as a broken login rather than an empty one.
    """
    banner = ""
    if error:
        banner = f'<div class="alert bad">{escape(error)}</div>'
    elif first_run:
        banner = ('<div class="alert info">First sign-in: <code>admin</code> / <code>admin</code>. '
                  'You will be asked to choose a new password before anything else.</div>')
    elif not has_users:
        banner = ('<div class="alert info">No accounts exist yet. Create the first one on the '
                  'worker with<br><code>python -m dbabrain.webhost.cli user-add --username '
                  '&lt;name&gt; --level 100 --password-stdin</code></div>')
    body = f"""
<div class="auth"><div class="auth-box">
  <div class="brand"><span class="mark">DB</span>DBA Brain</div>
  <form class="auth-card login" method="post" action="{escape(prefix)}/login">
    <h2>Sign in to the console</h2>
    <p class="sub">DBA operations for the monitored estate.</p>
    {banner}
    <label for="username">Username</label>
    <input id="username" name="username" autocomplete="username" autofocus
           value="{escape(username)}" required>
    <label for="password">Password</label>
    {_password_input("password", autocomplete="current-password")}
    <input type="hidden" name="csrf" value="{escape(csrf)}">
    <input type="hidden" name="next" value="{escape(next_url)}">
    <button class="primary" type="submit">Sign in</button>
  </form>
  <p class="foot">No account? An administrator adds one under Administration &rarr; Users.</p>
</div></div>
"""
    return _auth_document("Sign in — dbabrain", body)


def password_page(*, prefix: str, session: dict[str, Any], forced: bool = False,
                  error: str = "") -> str:
    """Change one's own password; ``forced`` for the first sign-in of the bootstrap admin."""
    banner = f'<div class="alert bad">{escape(error)}</div>' if error else ""
    if forced and not error:
        banner = ('<div class="alert info">Choose a new password before using the console. '
                  'At least 8 characters.</div>')
    body = f"""
<div class="auth"><div class="auth-box">
  <div class="brand"><span class="mark">DB</span>DBA Brain</div>
  <form class="auth-card login" method="post" action="{escape(prefix)}/password">
    <h2>Change password</h2>
    <p class="sub">{escape(session.get("username"))}</p>
    {banner}
    <input type="hidden" name="csrf" value="{escape(session.get("csrf_token", ""))}">
    <label for="current_password">Current password</label>
    {_password_input("current_password", autocomplete="current-password", autofocus=True)}
    <label for="new_password">New password</label>
    {_password_input("new_password", autocomplete="new-password")}
    <label for="new_password_again">New password, again</label>
    {_password_input("new_password_again", autocomplete="new-password")}
    <button class="primary" type="submit">Change password</button>
  </form>
  <p class="foot">At least 8 characters. Changing it signs you out everywhere else.</p>
</div></div>
"""
    return _auth_document("Change password — dbabrain", body)


# --------------------------------------------------------------------------- #
# Dashboard
# --------------------------------------------------------------------------- #
def _top_bar(prefix: str, session: dict[str, Any], *, back: str = "") -> str:
    """The header every signed-in page carries: who, until when, and the way out.

    ``back`` is only for the pages *below* an app in the tree — a config file, a record — where the
    sidebar says which app you are in but not which file. Everywhere else the sidebar is the
    navigation and a back link would be a second, competing one.
    """
    who = escape(session.get("display_name") or session.get("username"))
    home = (f'<a href="{escape(back)}">&larr; back</a> &middot; ' if back else "")
    return f"""
<header class="top">
  <h1><a href="{escape(prefix)}/" style="color:inherit">dbabrain console</a></h1>
  <div class="who">
    {home}{who} &middot; level {escape(session.get('user_level'))}
    &middot; session until {escape(str(session.get('expires_at'))[:10])}
    <form method="post" action="{escape(prefix)}/logout">
      <input type="hidden" name="csrf" value="{escape(session.get('csrf_token') or '')}">
      <button type="submit">Sign out</button>
    </form>
  </div>
</header>"""


#: The published pages, as they appear in the console sidebar. Stable file names only — the
#: per-server pages (`index-usage_<slug>.html`) are reached from the inventory and from their own
#: list, and listing one estate's servers in shipped code is what
#: `check-identifiers` refuses.
REPORT_PAGES = (
    ("Fleet inventory", "database-inventory.html"),
    ("Server metrics", "server-metrics.html"),
    ("SLA", "sla.html"),
    ("Backups", "backup.html"),
    ("Restores", "restore.html"),
    ("Index usage", "index-usage.html"),
)


def _shell(*, prefix: str, session: dict[str, Any], nav: list[dict[str, Any]],
           active: str, detail: str, title: str,
           report_links: list[tuple[str, str]] | tuple = ()) -> str:
    """The console layout: the app list on the left, one thing at a time on the right.

    It was a grid of fourteen cards. Fourteen cards is a wall — everything competing, nothing
    readable, and the app you wanted somewhere in the middle. A fixed list is how an operator
    actually navigates: the same fourteen names in the same order in the same place on every page,
    so the eye learns where "Telegram App" is and stops reading.

    The order is the docs' order (`ord`), which is also the order the estate is usually explained
    in — store, logging, scheduler, then the apps that do work.
    """
    body = f"""
{_top_bar(prefix, session)}
<div class="shell">
  {_sidebar(prefix, nav, active, report_links, can_admin=bool(session.get("can_admin")),
            assistant=assistant_label(session))}
  <section class="detail">{detail}</section>
</div>
"""
    return _document(title, body)


#: What the assistant's page is: said beside its name, and alone on a node that states none.
AI_PAGE_KIND = "AI assistant"


def assistant_label(session: dict[str, Any]) -> str:
    """The assistant's page and link, by name (0.38.0, 1.326).

    The name is ``data/ai_assist.json`` ``assistant_name``, which the app reads into the session on
    each request (``WebApp.assistant_name``) - the field the Telegram job answers under, so the
    console and the chat call it the same thing. A node that states none has not configured its
    assistant: the page then says only what it is. No name is written in this module.
    """
    name = str(session.get("assistant_name") or "").strip()
    return f"{name} · {AI_PAGE_KIND}" if name else AI_PAGE_KIND


def _sidebar(prefix: str, nav: list[dict[str, Any]], active: str,
             report_links: list[tuple[str, str]] | tuple = (), *, can_admin: bool = False,
             assistant: str = AI_PAGE_KIND) -> str:
    """The fourteen apps, top to bottom, with a dot for how each is doing.

    The dot carries the whole estate at a glance, which is the one thing the card grid was good
    at: without it the list would make you click fourteen times to learn nothing is broken.

    Below them, the published pages. The console and the reports have always been two mounts on
    one listener with nothing joining them: a user signed into the console could not reach the
    inventory, the SLA page or a server's metrics without being told the URL by someone. The links
    are root-relative, so they follow whatever host is serving - the failure that made
    `report_base_url` point at a retired worker for two days cannot repeat here.
    """
    items = []
    for item in nav:
        cls = " active" if item["app_code"] == active else ""
        dot = f'<span class="dot {item.get("dot", "idle")}"></span>'
        count = (f'<span class="count">{escape(item["commands"])}</span>'
                 if item.get("commands") else "")
        items.append(
            f'<a class="item{cls}" href="{escape(prefix)}/app/{escape(item["app_code"])}">'
            f'{dot}<span class="ord">{int(item.get("ord") or 0):02d}</span>'
            f'<span class="name">{escape(item["display_name"])}</span>{count}</a>')
    overview = " active" if not active else ""
    reports = ""
    if report_links:
        links = "".join(
            f'<a class="item" href="{escape(href)}">'
            f'<span class="dot idle"></span><span class="ord"></span>'
            f'<span class="name">{escape(label)}</span></a>'
            for label, href in report_links)
        reports = f'<div class="group">Reports</div>{links}'
    # Shown to an admin only: the page refuses everyone else anyway, and a link that answers
    # "not allowed" is one more thing to read past.
    admin = ""
    if can_admin:
        users_active = " active" if active == ADMIN_USERS else ""
        ai_active = " active" if active == ADMIN_AI else ""
        admin = (f'<div class="group">Administration</div>'
                 f'<a class="item{users_active}" href="{escape(prefix)}/users">'
                 f'<span class="dot idle"></span><span class="ord"></span>'
                 f'<span class="name">Users</span></a>'
                 f'<a class="item{ai_active}" href="{escape(prefix)}/ai">'
                 f'<span class="dot idle"></span><span class="ord"></span>'
                 f'<span class="name">{escape(assistant)}</span></a>')
    return f"""
<nav class="apps">
  <a class="item{overview}" href="{escape(prefix)}/"><span class="dot idle"></span>
     <span class="ord"></span><span class="name">Overview</span></a>
  <div class="group">Apps</div>
  {"".join(items)}
  {reports}
  {admin}
</nav>"""


#: The sidebar key of the Users page - not an app code, so no app can ever be marked active by it.
ADMIN_USERS = "__users__"
#: The sidebar key of the AI assistant page, for the same reason.
ADMIN_AI = "__ai__"


def _utc_text(value: Any) -> str:
    """A stored UTC stamp, readable: ``2026-10-02 14:58 UTC``, or an em dash for none."""
    text = str(value or "").strip()
    return f"{escape(text[:16].replace('T', ' '))} UTC" if text else "—"


def users_page(*, prefix: str, session: dict[str, Any], blocks: list[dict[str, Any]],
               report_links: list[tuple[str, str]] | tuple = (), users: list[dict[str, Any]],
               attempts: list[dict[str, Any]], roles: list[tuple[str, int]], now: Any,
               notice: str = "", error: str = "") -> str:
    """Accounts: who can sign in, as what, since when - and the forms that change it.

    Grafana's *Users* page is the model (the operator, 2026-10-02): a list with each user's role
    and state, a form for a new user, and per user the four things an administrator does - change
    the role, reset the password, sign them out everywhere, disable. Every form asks for the
    actor's own password again; the server holds the rules (see ``WebApp._route_users``).
    """
    from dbabrain.lib.web_auth import role_name

    csrf = escape(session.get("csrf_token") or "")
    actor_level = int(session.get("user_level") or 0)
    now_text = str(now.strftime("%Y-%m-%dT%H:%M:%SZ")) if hasattr(now, "strftime") else ""
    role_options = "".join(
        f'<option value="{escape(name)}"{" disabled" if at > actor_level else ""}>'
        f'{escape(name)} (level {at})</option>' for name, at in roles)
    confirm = ('<input type="password" name="confirm_password" placeholder="your password" '
               'autocomplete="current-password" required class="confirm">')
    banner = ""
    if error:
        banner = f'<div class="alert bad">{escape(error)}</div>'
    elif notice:
        banner = f'<div class="alert ok">{escape(notice)}</div>'

    rows = []
    for user in users:
        name = str(user.get("username") or "")
        level = int(user.get("user_level") or 0)
        locked = str(user.get("locked_until") or "")
        state = []
        if locked and locked > now_text:
            state.append(f'<span class="tag bad">locked until {_utc_text(locked)}</span>')
        if int(user.get("must_change_password") or 0):
            state.append('<span class="tag warn">must change password</span>')
        if not state:
            state.append('<span class="tag ok">active</span>')
        mine = name == session.get("username")
        above = level > actor_level
        manage = ""
        if not above:
            manage = f"""
  <details class="manage"><summary>Manage</summary>
    <form method="post" action="{escape(prefix)}/users/{escape(name)}/level" class="act">
      <input type="hidden" name="csrf" value="{csrf}">
      <b>Role</b> <select name="role">{role_options}</select>
      or level <input type="number" name="level" min="1" max="100" class="lvl" placeholder="{level}">
      {confirm} <button type="submit" class="small"{" disabled" if mine else ""}>Change role</button>
    </form>
    <form method="post" action="{escape(prefix)}/users/{escape(name)}/password" class="act">
      <input type="hidden" name="csrf" value="{csrf}">
      <b>Password</b> <input type="password" name="password" placeholder="new password" autocomplete="new-password" required>
      <input type="password" name="password_again" placeholder="again" autocomplete="new-password" required>
      <label class="check"><input type="checkbox" name="must_change" value="1" checked> must change at next sign-in</label>
      {confirm} <button type="submit" class="small"{" disabled" if mine else ""}>Reset password</button>
    </form>
    <form method="post" action="{escape(prefix)}/users/{escape(name)}/signout" class="act">
      <input type="hidden" name="csrf" value="{csrf}">
      <b>Sessions</b> {confirm} <button type="submit" class="small">Sign out everywhere</button>
    </form>
    <form method="post" action="{escape(prefix)}/users/{escape(name)}/disable" class="act">
      <input type="hidden" name="csrf" value="{csrf}">
      <b>Disable</b> <input type="text" name="note" placeholder="why (kept with the account)">
      {confirm} <button type="submit" class="small danger"{" disabled" if mine else ""}>Disable account</button>
    </form>
    {'<p class="hint">Your own role and account are changed from another admin&#39;s account; your password on the Change password page.</p>' if mine else ""}
  </details>"""
        rows.append(f"""
<tr>
  <td class="key"><b>{escape(name)}</b>{f'<div class="sub">{escape(user.get("display_name"))}</div>' if user.get("display_name") else ""}</td>
  <td><span class="tag">{escape(role_name(level, roles))}</span> <span class="lvlnum">{level}</span></td>
  <td>{" ".join(state)}</td>
  <td>{_utc_text(user.get("last_login_at"))}</td>
  <td class="num">{int(user.get("failed_login_count") or 0)}</td>
  <td class="num">{int(user.get("sessions") or 0)}</td>
  <td>{_utc_text(user.get("created_at"))}<div class="sub">{escape(user.get("created_by") or "")}</div></td>
</tr>
<tr class="manage-row"><td colspan="7">{manage or '<span class="hint">Above your level - only an account at that level can change it.</span>'}</td></tr>""")

    signed_in, failed = '<span class="tag ok">signed in</span>', '<span class="tag bad">failed</span>'
    attempt_rows = "".join(
        f"<tr><td>{_utc_text(a.get('attempted_at'))}</td><td class='key'>{escape(a.get('username_tried'))}</td>"
        f"<td>{signed_in if int(a.get('succeeded') or 0) else failed}</td>"
        f"<td>{escape(a.get('reason') or '')}</td><td class='key'>{escape(a.get('client_ip') or '')}</td></tr>"
        for a in attempts) or '<tr><td colspan="5" class="none">No sign-in attempts recorded.</td></tr>'
    admins = sum(1 for u in users if int(u.get("user_level") or 0) >= next((at for n, at in roles if n == "Admin"), 90))
    locked_n = sum(1 for u in users if str(u.get("locked_until") or "") > now_text)
    must_n = sum(1 for u in users if int(u.get("must_change_password") or 0))
    ladder = " · ".join(f"<b>{escape(n)}</b> from level {at}" for n, at in roles)
    detail = f"""
<h2>Users</h2>
<p class="lede">Who can sign in to this console and to the report pages, and as what. A role is a
name for a level on the one 1-100 scale the console and the Telegram bot share: {ladder}.
Every change asks for your password again.</p>
{banner}
<div class="tiles">
  <div class="tile"><div class="n">{len(users)}</div><div class="l">active users</div></div>
  <div class="tile"><div class="n">{admins}</div><div class="l">admins</div></div>
  <div class="tile{" bad" if locked_n else ""}"><div class="n">{locked_n}</div><div class="l">locked</div></div>
  <div class="tile{" warn" if must_n else ""}"><div class="n">{must_n}</div><div class="l">must change password</div></div>
</div>
<h3 class="block">New user</h3>
<form method="post" action="{escape(prefix)}/users" class="card newuser">
  <input type="hidden" name="csrf" value="{csrf}">
  <div class="grid">
    <label>Username<input name="username" required autocomplete="off"></label>
    <label>Display name<input name="display_name" autocomplete="off"></label>
    <label>Role<select name="role">{role_options}</select></label>
    <label>or exact level<input type="number" name="level" min="1" max="100" placeholder="1-100"></label>
    <label>Initial password<input type="password" name="password" required autocomplete="new-password"></label>
    <label>Again<input type="password" name="password_again" required autocomplete="new-password"></label>
    <label>Note<input name="note" autocomplete="off"></label>
    <label>Your password<input type="password" name="confirm_password" required autocomplete="current-password"></label>
  </div>
  <label class="check"><input type="checkbox" name="must_change" value="1" checked> must change the password at first sign-in</label>
  <div class="row-actions"><button type="submit">Create user</button>
    <span class="hint">You cannot create an account above your own level ({actor_level}).</span></div>
</form>
<h3 class="block">Accounts</h3>
<div class="card"><table class="records users">
  <thead><tr><th>User</th><th>Role</th><th>State</th><th>Last sign-in</th><th>Failed</th><th>Sessions</th><th>Created</th></tr></thead>
  <tbody>{"".join(rows) or '<tr><td colspan="7" class="none">No active accounts.</td></tr>'}</tbody>
</table></div>
<h3 class="block">Recent sign-in attempts</h3>
<div class="card"><table class="records">
  <thead><tr><th>When</th><th>Username tried</th><th>Result</th><th>Reason</th><th>From</th></tr></thead>
  <tbody>{attempt_rows}</tbody>
</table></div>
<p class="hint">Disabled accounts are kept, with their history; their name can be issued again.
The same operations exist on the command line: <code>python -m dbabrain.webhost.cli user-list</code>.</p>
"""
    return _shell(prefix=prefix, session=session, nav=nav_items(blocks), active=ADMIN_USERS,
                  detail=detail, title="Users — dbabrain", report_links=report_links)


#: The most of one message, tool input or tool output a transcript page prints; the rest is a CLI away.
_AI_TEXT_LIMIT = 20000


def _money(value: Any) -> str:
    return f"${float(value or 0):.4f}"


def _ai_status(status: str) -> str:
    cls = {"done": "ok", "running": "warn", "blocked": "warn", "error": "bad", "stopped": "warn"}.get(status, "")
    return f'<span class="tag {cls}">{escape(status)}</span>'


def _ai_text(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    cut = ""
    if len(text) > _AI_TEXT_LIMIT:
        cut = f"\n… {len(text) - _AI_TEXT_LIMIT:,} more characters (telegram.cli ai-show prints them all)"
        text = text[:_AI_TEXT_LIMIT]
    return f'<pre class="ai">{escape(text)}{escape(cut)}</pre>'


def _ai_block(block: Any) -> str:
    """One content block of a message, as the model sent or received it."""
    if not isinstance(block, dict):
        return _ai_text(block)
    kind = str(block.get("type") or "")
    if kind == "text":
        return _ai_text(block.get("text") or "")
    if kind in ("thinking", "redacted_thinking"):
        thought = str(block.get("thinking") or "")
        return (f'<details class="raw"><summary>{escape(kind)} ({len(thought):,} characters)</summary>'
                f'{_ai_text(thought) if thought else ""}</details>')
    if kind == "tool_use":
        return (f'<div class="sub">tool call <b>{escape(block.get("name"))}</b> '
                f'<code>{escape(block.get("id"))}</code></div>{_ai_text(block.get("input") or {})}')
    if kind == "tool_result":
        flag = ' <span class="tag bad">error</span>' if block.get("is_error") else ""
        return (f'<div class="sub">tool result <code>{escape(block.get("tool_use_id"))}</code>{flag}</div>'
                f'{_ai_text(block.get("content") or "")}')
    return _ai_text(block)


def ai_page(*, prefix: str, session: dict[str, Any], blocks: list[dict[str, Any]],
            report_links: list[tuple[str, str]] | tuple = (), usage: dict[str, Any] | None,
            requests: list[dict[str, Any]], days: int, by: str, page: int, has_more: bool,
            feedback: list[dict[str, Any]] | tuple = ()) -> str:
    """The AI assistant: what it cost, and every question it was asked (0.35.0, 1.266).

    And what readers left in the report pages' corner box (2.1, 1.569): feedback, a page's bug, a question for a
    person - newest first, with who left it. A question asked there is a request like any other, by
    ``web:<username>``.

    petweb's admin page is the model (0.34.0 D-AI8): usage by day, user or model over a window,
    then the questions newest first - refusals included, since a refusal is the row an operator
    most often comes looking for - each opening its whole transcript.
    """
    label = assistant_label(session)
    name = str(session.get("assistant_name") or "").strip()
    who = f"{escape(name)}, the Telegram AI assistant," if name else "the Telegram AI assistant"
    head = (f'<h2>{escape(label)}</h2><p class="lede">What {who} was asked, what it '
            'answered and what it cost, from the store (<code>ai_requests</code> and the four tables '
            'beside it). Read-only.</p>')
    if usage is None:
        detail = (head + '<div class="alert info">The assistant\'s tables are not open here - this '
                  'console was started without the store they live in. Nothing is wrong with the '
                  'assistant because of it; <code>python -m dbabrain.telegram.cli ai-usage</code> reads '
                  'the same rows.</div>')
        return _shell(prefix=prefix, session=session, nav=nav_items(blocks), active=ADMIN_AI,
                      detail=detail, title=f"{label} — dbabrain", report_links=report_links)
    rows = usage.get("rows") or []
    questions = sum(int(row.get("questions") or 0) for row in rows)
    refused = sum(int(row.get("refused") or 0) for row in rows)
    errors = sum(int(row.get("errors") or 0) for row in rows)
    bucket_label = {"day": "Day (UTC)", "user": "User", "model": "Model"}[by]
    usage_rows = "".join(
        f"<tr><td class='key'>{escape(row.get('bucket') or '—')}</td>"
        f"<td class='num'>{int(row.get('questions') or 0)}</td><td class='num'>{int(row.get('refused') or 0)}</td>"
        f"<td class='num'>{int(row.get('errors') or 0)}</td><td class='num'>{int(row.get('tokens') or 0):,}</td>"
        f"<td class='num'>{int(row.get('cache_read') or 0):,}</td><td class='num'>{int(row.get('tool_calls') or 0)}</td>"
        f"<td class='num'>{_money(row.get('cost_usd'))}</td></tr>"
        for row in rows) or f'<tr><td colspan="8" class="none">No questions in the last {days} day(s).</td></tr>'
    options = "".join(f'<option value="{key}"{" selected" if key == by else ""}>{label}</option>'
                      for key, label in (("day", "by day"), ("user", "by user"), ("model", "by model")))
    request_rows = []
    for item in requests:
        rid = int(item.get("ai_request_id") or 0)
        question = str(item.get("question") or "")
        short = question if len(question) <= 160 else question[:160] + "…"
        why = f'<div class="sub">{escape(item.get("reason"))}</div>' if item.get("reason") else ""
        request_rows.append(
            f"<tr><td class='num'><a href='{escape(prefix)}/ai/{rid}'>{rid}</a></td>"
            f"<td>{_utc_text(item.get('started_at'))}</td>"
            f"<td>{escape(item.get('user_name') or item.get('user_id'))}</td>"
            f"<td>{escape(item.get('kind'))}</td><td>{_ai_status(str(item.get('status') or ''))}{why}</td>"
            f"<td class='q'>{escape(short)}</td><td>{escape(item.get('model') or '')}</td>"
            f"<td class='num'>{int(item.get('tool_calls') or 0)}</td>"
            f"<td class='num'>{int(item.get('total_tokens') or 0):,}</td>"
            f"<td class='num'>{_money(item.get('cost_usd'))}</td></tr>")
    feedback_rows = "".join(
        f"<tr><td class='num'>{int(item.get('web_feedback_id') or 0)}</td><td>{_utc_text(item.get('created_at'))}</td>"
        f"<td>{escape(item.get('web_user_name') or item.get('web_username') or '')}"
        f"<div class='sub'>level {escape(item.get('web_user_level'))}</div></td>"
        f"<td>{escape(item.get('kind'))}</td><td class='q'>{escape(item.get('message'))}</td>"
        f"<td>{escape(item.get('page') or '')}</td><td>{escape(item.get('email') or '')}</td>"
        f"<td>{escape(item.get('state') or '')}</td></tr>"
        for item in feedback) or '<tr><td colspan="8" class="none">Nothing left in the report pages\' box.</td></tr>'
    pager = []
    if page > 1:
        pager.append(f'<a href="{escape(prefix)}/ai?days={days}&amp;by={by}&amp;page={page - 1}">&larr; newer</a>')
    if has_more:
        pager.append(f'<a href="{escape(prefix)}/ai?days={days}&amp;by={by}&amp;page={page + 1}">older &rarr;</a>')
    detail = f"""
{head}
<div class="tiles">
  <div class="tile"><div class="n">{questions}</div><div class="l">questions, last {days} day(s)</div></div>
  <div class="tile{" warn" if refused else ""}"><div class="n">{refused}</div><div class="l">refused</div></div>
  <div class="tile{" bad" if errors else ""}"><div class="n">{errors}</div><div class="l">errors</div></div>
  <div class="tile"><div class="n">{int(usage.get("total_tokens") or 0):,}</div><div class="l">tokens</div></div>
  <div class="tile"><div class="n">{_money(usage.get("total_cost_usd"))}</div><div class="l">cost (USD)</div></div>
</div>
<h3 class="block">Usage</h3>
<form method="get" action="{escape(prefix)}/ai" class="ai-filter">
  last <input type="number" name="days" min="1" max="366" value="{days}" style="width:70px"> day(s)
  <select name="by">{options}</select> <button type="submit" class="small">Show</button>
  <span class="hint">{_utc_text(usage.get("since"))} to {_utc_text(usage.get("until"))}</span>
</form>
<div class="card"><table class="records">
  <thead><tr><th>{bucket_label}</th><th>Questions</th><th>Refused</th><th>Errors</th><th>Tokens</th>
  <th>Cache read</th><th>Tool calls</th><th>Cost</th></tr></thead>
  <tbody>{usage_rows}</tbody>
</table></div>
<h3 class="block">Requests, newest first</h3>
<div class="card"><table class="records">
  <thead><tr><th>#</th><th>When</th><th>Who</th><th>Kind</th><th>Status</th><th>Question</th><th>Model</th>
  <th>Tools</th><th>Tokens</th><th>Cost</th></tr></thead>
  <tbody>{"".join(request_rows) or '<tr><td colspan="10" class="none">No requests recorded.</td></tr>'}</tbody>
</table></div>
<p class="hint">{" &middot; ".join(pager)}</p>
<p class="hint">The same figures on the command line: <code>python -m dbabrain.telegram.cli ai-usage --days {days} --by {by}</code>.</p>
<h3 class="block">Left in the report pages' box, newest first</h3>
<div class="card"><table class="records">
  <thead><tr><th>#</th><th>When</th><th>Who</th><th>Kind</th><th>Message</th><th>Page</th><th>Email</th><th>State</th></tr></thead>
  <tbody>{feedback_rows}</tbody>
</table></div>
"""
    return _shell(prefix=prefix, session=session, nav=nav_items(blocks), active=ADMIN_AI,
                  detail=detail, title=f"{label} — dbabrain", report_links=report_links)


def ai_request_page(*, prefix: str, session: dict[str, Any], blocks: list[dict[str, Any]],
                    report_links: list[tuple[str, str]] | tuple = (), transcript: dict[str, Any]) -> str:
    """One question in full: the row, the messages as the model took them, every API call, every tool run."""
    request = transcript.get("request") or {}
    rid = int(request.get("ai_request_id") or 0)
    facts = [("Asked", _utc_text(request.get("started_at"))), ("Finished", _utc_text(request.get("finished_at"))),
             ("By", escape(f"{request.get('user_name') or ''} ({request.get('user_id') or ''})")),
             ("Chat", f"<code>{escape(request.get('chat_id'))}</code>"),
             ("Status", _ai_status(str(request.get("status") or ""))),
             ("Reason", escape(request.get("reason") or "—")),
             ("Model", escape(f"{request.get('model') or ''} · effort {request.get('effort') or '—'} · "
                              f"tools {request.get('tools_mode') or '—'}")),
             ("Turns · tool calls", f"{int(request.get('turns') or 0)} · {int(request.get('tool_calls') or 0)}"),
             ("Tokens", f"{int(request.get('input_tokens') or 0):,} in · {int(request.get('output_tokens') or 0):,} out"
                        f" · {int(request.get('cache_read_tokens') or 0):,} cache read"
                        f" · {int(request.get('cache_write_tokens') or 0):,} cache write"),
             ("Cost", _money(request.get("cost_usd"))), ("Stop reason", escape(request.get("stop_reason") or "—")),
             ("Conversation", escape(request.get("ai_conversation_id") or "—")),
             ("Node", escape(f"{request.get('node_host') or ''} {request.get('app_version') or ''}".strip() or "—"))]
    fact_rows = "".join(f"<tr><th>{label}</th><td>{value}</td></tr>" for label, value in facts)
    messages = []
    for message in transcript.get("messages") or []:
        content = message.get("content")
        parts = content if isinstance(content, list) else [{"type": "text", "text": str(content or "")}]
        messages.append(f'<div class="ai-msg"><div class="role">#{int(message.get("seq") or 0)} '
                        f'<b>{escape(message.get("role"))}</b> &middot; {_utc_text(message.get("created_at"))}</div>'
                        f'{"".join(_ai_block(part) for part in parts)}</div>')
    calls = "".join(
        f"<tr><td class='num'>{int(call.get('turn_no') or 0)}</td><td>{escape(call.get('model_served') or call.get('model_requested'))}</td>"
        f"<td><code>{escape(call.get('anthropic_request_id') or '')}</code></td><td>{escape(call.get('stop_reason') or '')}</td>"
        f"<td class='num'>{int(call.get('input_tokens') or 0):,}</td><td class='num'>{int(call.get('output_tokens') or 0):,}</td>"
        f"<td class='num'>{int(call.get('cache_read_tokens') or 0):,}</td><td class='num'>{_money(call.get('cost_usd'))}</td>"
        f"<td class='num'>{int(call.get('duration_ms') or 0):,} ms</td><td>{escape(call.get('error_text') or '')}</td></tr>"
        for call in transcript.get("api_calls") or []) or '<tr><td colspan="10" class="none">No call to the model.</td></tr>'
    tools = []
    for run in transcript.get("tool_runs") or []:
        try:
            tool_input = json.loads(run.get("input_json") or "{}")
        except ValueError:
            tool_input = run.get("input_json")
        flag = ' <span class="tag bad">error</span>' if int(run.get("is_error") or 0) else ""
        tools.append(f"""<details class="raw"><summary><b>{escape(run.get("tool_name"))}</b>{flag} &middot;
  {int(run.get("duration_ms") or 0):,} ms &middot; {int(run.get("output_chars") or 0):,} characters, {int(run.get("sent_chars") or 0):,} sent
  {f"&middot; {int(run['row_count'])} row(s)" if run.get("row_count") is not None else ""}</summary>
  <div class="sub">input</div>{_ai_text(tool_input)}<div class="sub">output (redacted, as kept)</div>{_ai_text(run.get("output_text") or "")}
</details>""")
    detail = f"""
<p class="crumbs"><a href="{escape(prefix)}/ai">&larr; {escape(assistant_label(session))}</a></p>
<h2>AI request {rid}</h2>
<div class="card"><table class="fields">{fact_rows}</table></div>
<h3 class="block">Question</h3>{_ai_text(request.get("question") or "")}
<h3 class="block">Answer sent</h3>{_ai_text(request.get("answer_text") or "") if request.get("answer_text") else '<p class="none">No answer was sent.</p>'}
<h3 class="block">Messages, as the model took them</h3>
{"".join(messages) or '<p class="none">No message was kept for this request.</p>'}
<h3 class="block">Calls to the model</h3>
<div class="card"><table class="records">
  <thead><tr><th>Turn</th><th>Model</th><th>Request id</th><th>Stop</th><th>In</th><th>Out</th><th>Cache read</th>
  <th>Cost</th><th>Took</th><th>Error</th></tr></thead>
  <tbody>{calls}</tbody>
</table></div>
<h3 class="block">Tool runs</h3>
{"".join(tools) or '<p class="none">No tool was run.</p>'}
<p class="hint">The same record on the command line: <code>python -m dbabrain.telegram.cli ai-show --id {rid}</code>.</p>
"""
    return _shell(prefix=prefix, session=session, nav=nav_items(blocks), active=ADMIN_AI,
                  detail=detail, title=f"AI request {rid} — dbabrain", report_links=report_links)


def nav_items(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The sidebar rows: name, order, how many commands, and the worst state among them."""
    rows = []
    for block in blocks:
        commands = [item for item in block.get("commands") or [] if not item.get("missing")]
        rows.append({
            "app_code": block["app_code"],
            "ord": field_names.read(block, "webhost_app", "sort_order", 0) or 0,
            "display_name": block.get("display_name") or block["app_code"],
            "commands": len(commands),
            "dot": _worst_dot(commands),
        })
    return rows


def _worst_dot(commands: list[dict[str, Any]]) -> str:
    """Worst-first, because a sidebar that averaged its apps would hide the broken one."""
    worst = "idle"
    for item in commands:
        dot, _tag = _status_marks(item, item.get("status") or {})
        if dot == "bad":
            return "bad"
        if dot == "warn":
            worst = "warn"
        elif dot == "ok" and worst == "idle":
            worst = "ok"
    return worst


def overview_page(*, prefix: str, session: dict[str, Any], blocks: list[dict[str, Any]],
                  report_links: list[tuple[str, str]] | tuple = (),
                  can_edit: bool, can_run: bool, generated_at: str, notice: str = "",
                  scheduler: dict[str, Any] | None = None) -> str:
    """What the console opens on: how the estate is doing, and only what needs attention.

    Deliberately not "every app's detail at once" — that was the card grid, and it made the two
    apps that were failing indistinguishable from the twelve that were fine.
    """
    commands = [item for block in blocks for item in block.get("commands") or []
                if not item.get("missing")]
    failing = [item for item in commands if (item.get("status") or {}).get("failing")]
    overdue = [item for item in commands if (item.get("status") or {}).get("overdue")
               and not (item.get("status") or {}).get("failing")]
    queued = [item for item in commands if item.get("queued")]
    healthy = len(commands) - len(failing) - len(overdue)

    banner = f'<div class="alert ok" style="margin-bottom:16px">{escape(notice)}</div>' if notice else ""
    tiles = "".join([
        f'<div class="tile"><div class="n">{len(blocks)}</div><div class="l">apps</div></div>',
        f'<div class="tile ok"><div class="n">{healthy}</div><div class="l">healthy</div></div>',
        f'<div class="tile bad"><div class="n">{len(failing)}</div><div class="l">failing</div></div>',
        f'<div class="tile warn"><div class="n">{len(overdue)}</div><div class="l">overdue</div></div>',
        f'<div class="tile"><div class="n">{len(queued)}</div><div class="l">queued</div></div>',
    ])

    csrf = str(session.get("csrf_token") or "")
    attention = failing + overdue + queued
    if attention:
        rows = "\n".join(_command_row(item, prefix=prefix, can_run=can_run, csrf=csrf)
                         for item in attention)
        needs = f'<h3 class="block">Needs attention</h3>{rows}'
    else:
        needs = ('<h3 class="block">Needs attention</h3>'
                 '<div class="none">Nothing is failing, overdue or queued.</div>')

    # An empty dashboard is not the same as a healthy one, and it used to render identically:
    # five zeroed tiles and "nothing is failing". The console draws *blocks*, which come from
    # `webhost_config.json` **through the store**, so a tool root whose config has never been
    # synced shows nothing however many app commands are configured and active. That is what a
    # fresh install looked like until 2026-08-24 — and it looks like a working console with no
    # work in it, which is the worst thing it could look like.
    if not blocks:
        empty = (
            '<div class="alert warn" style="margin-bottom:16px">'
            '<b>No apps to show yet.</b> The console reads its layout and schedules from the '
            'config store, not from <code>data/*.json</code> directly, and nothing has been '
            'loaded into it. Run:'
            '<pre style="margin:8px 0 0">dbabrain db sync-config &#39;{&quot;actor&quot;:&quot;you&quot;}&#39;</pre>'
            'then reload. If that reports a missing <code>data/config_catalog.json</code>, this '
            'tool root predates <code>dbabrain init</code> writing one; copy '
            '<code>data/config_catalog.example.json</code> over it.'
            '</div>')
    else:
        empty = ""

    # Each node serves its own console (2.7.0.20). On the node that stands by, the schedule below is run
    # by the other node - said first, or a page full of healthy commands reads as "this machine runs them".
    # "Run now" still works from here: the request goes into the shared store and the lease holder answers.
    if scheduler is None:
        who_schedules = ""
    elif scheduler.get("schedules_here"):
        who_schedules = (f'<div class="alert ok" style="margin-bottom:16px"><b>Scheduler.</b> '
                         f'{escape(scheduler.get("text"))}.</div>')
    else:
        who_schedules = (f'<div class="alert warn" style="margin-bottom:16px"><b>Scheduler.</b> '
                         f'{escape(scheduler.get("text"))}. The commands on this page are started by the node '
                         'that holds the scheduler lease; a run asked for here is answered by that node.</div>')

    detail = f"""
{banner}
{empty}
{who_schedules}
<h2>Overview</h2>
<p class="lede">Every dbabrain app on this node. Pick one on the left for its schedule, its run
   history and the config it owns.</p>
<p class="meta">{escape(generated_at)} &middot; {'editing enabled' if can_edit else 'read only'}
   &middot; {'may run apps' if can_run else 'may not run apps'}</p>
<div class="tiles">{tiles}</div>
{needs}
"""
    return _shell(prefix=prefix, session=session, nav=nav_items(blocks), report_links=report_links, active="",
                  detail=detail, title="dbabrain console")


def app_page(*, prefix: str, session: dict[str, Any], blocks: list[dict[str, Any]],
             report_links: list[tuple[str, str]] | tuple = (),
             block: dict[str, Any], can_edit: bool, can_run: bool, notice: str = "",
             logs: dict[str, Any] | None = None,
             config_inline: dict[str, Any] | None = None) -> str:
    """One app: what it runs, how that has been going, and the config it owns.

    ``logs`` is only passed for the logging engine, whose subject *is* the running logs — see
    ``WebApp._logs_panel``.
    """
    csrf = str(session.get("csrf_token") or "")
    commands = block.get("commands") or []
    if commands:
        command_html = "\n".join(
            _command_row(item, prefix=prefix, can_run=can_run, csrf=csrf) for item in commands)
    else:
        command_html = ('<div class="none">No scheduled command &mdash; this component is used by '
                        'the other apps rather than run on its own.</div>')

    config = block.get("config") or []
    if config_inline is not None:
        # One file: shown, not linked. See WebApp._inline_config.
        config_html = _config_sections(config_inline, prefix=prefix, can_edit=can_edit,
                                       with_hint=True)
    elif config:
        rows = "\n".join(
            f'<tr><td class="key"><a href="{escape(prefix)}/config/{escape(item["source_file"])}">'
            f'{escape(item["source_file"])}</a></td>'
            f'<td>{escape(item["display_name"] or "")}</td>'
            f'<td>{escape(item["records"])} record(s)</td></tr>'
            for item in config)
        config_html = ('<table class="records">'
                       '<tr><th>file</th><th>what it holds</th><th></th></tr>'
                       f'{rows}</table>')
    else:
        config_html = '<div class="none">This app owns no config file of its own.</div>'

    doc = block.get("doc") or ""
    doc_html = f'<p class="meta">Reference: <code>{escape(doc)}</code></p>' if doc else ""
    banner = f'<div class="alert ok" style="margin-bottom:16px">{escape(notice)}</div>' if notice else ""

    detail = f"""
{banner}
<h2>{escape(block.get('display_name'))}</h2>
<p class="lede">{escape(block.get('summary'))}</p>
{doc_html}
{_logs_panel(prefix, logs) if logs is not None else ""}
<h3 class="block">Scheduled commands</h3>
{command_html}
<h3 class="block">{escape(_config_heading(config_inline))}</h3>
{config_html}
"""
    return _shell(prefix=prefix, session=session, nav=nav_items(blocks), report_links=report_links,
                  active=str(block["app_code"]), detail=detail,
                  title=f"{block.get('display_name')} — dbabrain")


def _command_row(item: dict[str, Any], *, prefix: str, can_run: bool, csrf: str) -> str:
    if item.get("missing"):
        return (f'<div class="cmd"><div class="name">{escape(item["app_command_id"])}</div>'
                '<div class="meta"><span class="tag bad">not in app_commands.json</span></div></div>')

    status = item.get("status") or {}
    dot, tag = _status_marks(item, status)
    meta = [f"<span>{escape(item.get('schedule_text'))}</span>"]
    if item.get("timeout"):
        meta.append(f"<span>timeout {escape(item['timeout'])}s</span>")
    if item.get("node_role"):
        meta.append(f"<span>{escape(item['node_role'])}</span>")
    if status:
        meta.append(f"<span>last run {escape(status.get('last_run') or 'never')}</span>")
        meta.append(f"<span>{escape(status.get('runs', 0))} runs / "
                    f"{escape(status.get('failed', 0))} failed (24h)</span>")
    error = str(status.get("last_error") or "").strip()
    error_html = (f'<div class="meta"><span class="tag bad">{escape(error[:160])}</span></div>'
                  if error else "")
    return f"""
<div class="cmd">
  <div class="name"><span class="dot {dot}"></span>{escape(item.get('display_name'))} {tag}
    {_run_control(item, prefix=prefix, can_run=can_run, csrf=csrf)}</div>
  <div class="meta">{''.join(meta)}</div>
  <div class="meta"><code>{escape(item.get('command_text'))}</code></div>
  {error_html}
</div>"""


def _run_control(item: dict[str, Any], *, prefix: str, can_run: bool, csrf: str) -> str:
    """The Run button, or what is already queued.

    A queued request replaces the button rather than sitting beside it: offering "Run now" for
    something already waiting invites the double-click the queue then has to refuse, and the
    honest state is "it is about to run", not "you may ask again".
    """
    queued = item.get("queued")
    if queued:
        return (f'<span class="tag warn" title="requested by {escape(queued.get("requested_by"))} '
                f'at {escape(queued.get("requested_at"))}">{escape(queued.get("status"))}</span>')
    if not can_run or not item.get("active", True):
        return ""
    action = f'{escape(prefix)}/apps/{escape(item["app_command_id"])}/run'
    origin = (f'<input type="hidden" name="from" value="app/{escape(item["app_code"])}">'
              if item.get("app_code") else "")
    return (f'<form class="inline" method="post" action="{action}" style="float:right">'
            f'<input type="hidden" name="csrf" value="{escape(csrf)}">{origin}'
            '<button class="small" type="submit">Run now</button></form>')


def _status_marks(item: dict[str, Any], status: dict[str, Any]) -> tuple[str, str]:
    """The dot and the tag for one command.

    Inactive wins over every run state: a command switched off in config is not "failing", and
    colouring it red is how a deliberate change starts looking like an incident.
    """
    if not item.get("active", True):
        return "idle", '<span class="tag off">disabled</span>'
    if not status:
        return "idle", '<span class="tag off">no run history</span>'
    if status.get("failing"):
        return "bad", '<span class="tag bad">failing</span>'
    if status.get("overdue"):
        return "warn", '<span class="tag warn">overdue</span>'
    return "ok", '<span class="tag ok">healthy</span>'


# --------------------------------------------------------------------------- #
# The running log
# --------------------------------------------------------------------------- #
def _logs_panel(prefix: str, logs: dict[str, Any]) -> str:
    """The live log, newest line first, a hundred at a time.

    Newest first is the only order that makes sense for a log you are watching: the line you want
    is the one just written. The hundred is what fits on a screen; older lines arrive as the
    operator scrolls, so opening the page costs one page of a file that may be hundreds of
    megabytes.
    """
    if logs.get("error"):
        return f'<h3 class="block">Running log</h3><div class="none">{escape(logs["error"])}</div>'

    options = "".join(
        f'<option value="{escape(item["name"])}"'
        f'{" selected" if item["name"] == logs["selected"] else ""}>'
        f'{escape(item["name"])} &middot; {_size_text(item["size"])}</option>'
        for item in logs["files"])
    rows = "".join(_log_row(line) for line in logs["lines"])
    more = ("Scroll for older lines" if logs.get("next_before") is not None
            else "That is the whole file.")

    return f"""
<h3 class="block">Running log</h3>
<div class="logbar">
  <select id="logfile">{options}</select>
  <span class="note">newest first &middot; 100 lines at a time, more as you scroll</span>
</div>
<div id="logscroll" data-prefix="{escape(prefix)}"
     data-file="{escape(logs["selected"])}"
     data-before="{escape(logs.get("next_before") if logs.get("next_before") is not None else "")}">
  <table class="logrows"><tbody id="logbody">{rows}</tbody></table>
  <div id="logmore">{escape(more)}</div>
</div>
{_LOG_SCRIPT}"""


def _log_row(line: dict[str, Any]) -> str:
    if not line.get("structured"):
        # A raw stdout line — a traceback, a driver's warning. Kept whole across the row rather
        # than forced into columns it does not have, because the line that does not fit the format
        # is usually the reason somebody opened the log.
        return f'<tr class="raw"><td colspan="4">{escape(line["text"])}</td></tr>'
    return (f'<tr class="{escape(line["level"])}">'
            f'<td class="t">{escape(line["timestamp"])}</td>'
            f'<td class="lv">{escape(line["level"])}</td>'
            f'<td class="fn">{escape(line["function"])}</td>'
            f'<td>{escape(line["message"])}</td></tr>')


def _size_text(size: Any) -> str:
    try:
        value = float(size)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""


#: The console's only JavaScript, and it is inline for the same reason the CSS is: this page is
#: served from inside the worker container, on a network that may not reach the internet, so there
#: is no bundle, no CDN and no build step. It does two things — swap the file, and fetch the next
#: hundred lines when the reader nears the bottom — and it degrades to "the newest hundred lines,
#: server-rendered" if scripting is off, which is still the useful part.
_LOG_SCRIPT = """
<script>
(function () {
  var box = document.getElementById("logscroll");
  var body = document.getElementById("logbody");
  var more = document.getElementById("logmore");
  var picker = document.getElementById("logfile");
  if (!box || !body) { return; }

  picker.addEventListener("change", function () {
    var url = new URL(window.location.href);
    url.searchParams.set("file", picker.value);
    window.location.href = url.toString();
  });

  var loading = false;
  function render(line) {
    var row = document.createElement("tr");
    if (!line.structured) {
      row.className = "raw";
      var whole = document.createElement("td");
      whole.colSpan = 4;
      whole.textContent = line.text;
      row.appendChild(whole);
      return row;
    }
    row.className = line.level;
    [["t", line.timestamp], ["lv", line.level], ["fn", line.function], ["", line.message]]
      .forEach(function (pair) {
        var cell = document.createElement("td");
        if (pair[0]) { cell.className = pair[0]; }
        // textContent, never innerHTML: a log line is whatever a database or a driver wrote,
        // and this page has just been handed it.
        cell.textContent = pair[1];
        row.appendChild(cell);
      });
    return row;
  }

  function loadMore() {
    var before = box.dataset.before;
    if (loading || !before) { return; }
    loading = true;
    more.textContent = "Loading older lines...";
    var url = box.dataset.prefix + "/api/logs?file=" + encodeURIComponent(box.dataset.file) +
              "&before=" + encodeURIComponent(before);
    fetch(url, { credentials: "same-origin" })
      .then(function (response) { return response.json(); })
      .then(function (page) {
        (page.lines || []).forEach(function (line) { body.appendChild(render(line)); });
        box.dataset.before = page.next_before === null ? "" : page.next_before;
        more.textContent = box.dataset.before ? "Scroll for older lines"
                                              : "That is the whole file.";
        loading = false;
        // One more round if the new rows did not fill the box, or the reader is stuck at a
        // bottom that never moves.
        if (box.dataset.before && box.scrollHeight <= box.clientHeight) { loadMore(); }
      })
      .catch(function () {
        more.textContent = "Could not load older lines.";
        loading = false;
      });
  }

  box.addEventListener("scroll", function () {
    if (box.scrollTop + box.clientHeight >= box.scrollHeight - 120) { loadMore(); }
  });
  if (box.scrollHeight <= box.clientHeight) { loadMore(); }
})();
</script>"""


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
def error_page(title: str, detail: str, *, prefix: str, back: str = "") -> str:
    """A refusal the operator can act on: what was wrong, and the way back to where they were."""
    target = back or f"{prefix}/"
    body = f"""
<div class="login-wrap"><div class="login">
  <h1>{escape(title)}</h1>
  <div class="alert bad">{escape(detail)}</div>
  <div class="actions"><a href="{escape(target)}">Back</a></div>
</div></div>
"""
    return _document(f"{title} — dbabrain", body)

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
def _config_heading(config_inline: dict[str, Any] | None) -> str:
    """What the config block on an app page is called.

    Named after the file when there is only one, because "Config" above a single file's records is
    a heading that says less than the thing under it.
    """
    if config_inline is None:
        return "Config"
    return config_inline.get("display_name") or config_inline.get("source_file") or "Config"


def _config_sections(view: dict[str, Any], *, prefix: str, can_edit: bool,
                     with_hint: bool = False) -> str:
    """A config file's records, grouped by collection, with the file settings last.

    The one renderer for a file's records: the file's own page uses it, and so does an app page
    that opens its only file inline. Two renderers would eventually show the same file two ways.

    ``with_hint`` adds the "this writes the file too" line and the retired toggle — which the
    file's own page already carries in its header, and an app page does not.
    """
    from dbabrain.db.config_store import DOCUMENT_COLLECTION

    groups = view["groups"]
    order = sorted(groups, key=lambda name: (name == DOCUMENT_COLLECTION, name))
    sections = "\n".join(
        _config_section(name, groups[name], prefix=prefix, source_file=view["source_file"],
                        can_edit=can_edit, is_document=(name == DOCUMENT_COLLECTION))
        for name in order)
    if not with_hint:
        return sections
    toggle = ('<a href="?">hide retired</a>' if view.get("showing_retired")
              else '<a href="?retired=1">show retired</a>')
    return (f'<p class="hint">Editing a record here writes the store <i>and</i> rewrites '
            f'<code>data/{escape(view["source_file"])}</code>, which is what the apps read. '
            f'Retiring one keeps its row and its history. &middot; {toggle}</p>') + sections


def config_file_page(*, prefix: str, session: dict[str, Any], blocks: list[dict[str, Any]],
                     report_links: list[tuple[str, str]] | tuple = (),
                     source_file: str, display_name: str, description: str, app_code: str,
                     groups: dict[str, list[dict[str, Any]]], document_collection: str,
                     can_edit: bool, showing_retired: bool) -> str:
    """One config file: its records, grouped by collection, with the document settings last."""
    sections = _config_sections(
        {"groups": groups, "source_file": source_file, "showing_retired": showing_retired},
        prefix=prefix, can_edit=can_edit)
    toggle = ('<a href="?">hide retired</a>' if showing_retired
              else '<a href="?retired=1">show retired</a>')
    detail = f"""
<div class="crumbs">
  <a href="{escape(prefix)}/app/{escape(app_code)}">{escape(app_code)}</a> &rsaquo;
  <code>{escape(source_file)}</code> &middot; {toggle}
</div>
<h2>{escape(display_name)}</h2>
<p class="lede">{escape(description)}</p>
<p class="hint">Saving here writes the store <i>and</i> rewrites <code>data/{escape(source_file)}</code>,
   which is what the apps read. Retiring a record keeps its row and its history — the key becomes
   free to use again.</p>
{sections}
"""
    return _shell(prefix=prefix, session=session, nav=nav_items(blocks), report_links=report_links, active=app_code,
                  detail=detail, title=f"{display_name} — dbabrain")


def _config_section(collection: str, records: list[dict[str, Any]], *, prefix: str,
                    source_file: str, can_edit: bool, is_document: bool) -> str:
    base = f"{escape(prefix)}/config/{escape(source_file)}/{escape(collection)}"
    if is_document:
        return f"""
<div class="section-title">
  <h3>File settings</h3>
  <span class="keys">everything in the file that is not a keyed record</span>
</div>
<div class="card">
  <a href="{base}/__document__">Open the file settings</a>
</div>"""

    add = (f'<a href="{base}/new"><button class="small" type="button">Add a record</button></a>'
           if can_edit else "")
    rows = "\n".join(_config_row(item, base=base, can_edit=can_edit) for item in records)
    return f"""
<div class="section-title">
  <h3>{escape(collection)} <span class="keys">&middot; {len(records)} record(s)</span></h3>
  {add}
</div>
<table class="records">
  <tr><th>key</th><th>name</th><th>rev</th><th>changed</th><th>by</th><th></th></tr>
  {rows}
</table>"""


def _config_row(item: dict[str, Any], *, base: str, can_edit: bool) -> str:
    retired = not item["is_active"]
    key = escape(item["item_key"])
    link = f'<a href="{base}/{key}">{key}</a>' if not retired else key
    tag = ' <span class="tag off">retired</span>' if retired else ""
    return f"""
<tr class="{'retired' if retired else ''}">
  <td class="key">{link}{tag}</td>
  <td>{escape(item['label'])}</td>
  <td>{escape(item['revision'])}</td>
  <td>{escape(item['updated_at'])}</td>
  <td>{escape(item['updated_by'])}</td>
  <td class="actions">{'' if retired or not can_edit else f'<a href="{base}/{key}">edit</a>'}</td>
</tr>"""


_CONFIRM_PASSWORD = '''<input type="password" name="confirm_password" autocomplete="current-password"
         placeholder="your password - needed when a command, script, host login or permission changes"
         style="width:100%;margin:6px 0">'''


def config_record_page(*, prefix: str, session: dict[str, Any], blocks: list[dict[str, Any]],
                       report_links: list[tuple[str, str]] | tuple = (),
                       source_file: str, collection: str, item_key: str | None, payload: Any,
                       history: list[dict[str, Any]], key_fields: list[str],
                       is_document: bool, can_edit: bool, app_code: str = "") -> str:
    """One record, as a grid of named fields.

    It used to be the record's JSON in one textarea. That was honest and unreadable: a metric
    definition is ninety lines of braces, and finding ``repeat_interval`` in it was worse than
    opening the file.

    The grid is generated **from the record itself** (:mod:`dbabrain.lib.record_form`), not from a
    hand-written list of known fields — those records have no fixed shape, and a form built from a
    list silently drops everything it was not told about. Every leaf gets a row carrying the JSON
    type it came from, so a number stays a number and ``null`` stays null.

    The JSON box survives underneath, collapsed. It is the only way to **add or remove** a key,
    which a grid over an existing record cannot offer, and it is the escape hatch for a shape the
    grid renders awkwardly. Whichever one is submitted is what gets saved.
    """
    from dbabrain.lib.config_exec_fields import retiring_needs_admin
    from dbabrain.lib.record_form import flatten

    csrf = escape(str(session.get("csrf_token") or ""))
    back = f"{escape(prefix)}/config/{escape(source_file)}"
    action = f"{back}/{escape(collection)}" + (f"/{escape(item_key)}" if item_key else "/new")
    title = escape(item_key) if item_key else "new record"
    keys = (f'<span class="keys">keyed by {escape(", ".join(key_fields))}</span>'
            if key_fields else "")

    layout = flatten(payload if isinstance(payload, dict) else {})
    grid = "\n".join(_field_row(row, can_edit=can_edit, key_fields=key_fields)
                     for row in layout.rows)
    raw = escape(json.dumps(payload, ensure_ascii=False, indent=2))

    delete = ""
    if can_edit and item_key and not is_document:
        delete = f"""
<form class="inline" method="post" action="{action}/delete"
      onsubmit="return confirm('Retire {escape(item_key)}? The row and its history are kept, and the key becomes free to reuse.');">
  <input type="hidden" name="csrf" value="{csrf}">
  {_CONFIRM_PASSWORD if retiring_needs_admin(source_file) else ''}
  <button class="danger" type="submit">Retire this record</button>
</form>"""

    controls = f"""
<input type="password" name="confirm_password" autocomplete="current-password"
         placeholder="your password - needed when a command, script, host login or permission changes"
         style="width:100%;margin:6px 0">
<div class="row-actions">
  <button class="primary" type="submit" style="width:auto">Save</button>
  <a href="{back}"><button type="button">Cancel</button></a>
</div>""" if can_edit else '<p class="hint">You have read-only access to config.</p>'

    detail = f"""
  <div class="crumbs">
    <a href="{back}"><code>{escape(source_file)}</code></a> &rsaquo;
    {escape(collection)} &rsaquo; <code>{title}</code> {keys}
  </div>
  <form method="post" action="{action}">
    <input type="hidden" name="csrf" value="{csrf}">
    <table class="fields">
      <tr><th>field</th><th>value</th></tr>
      {grid}
    </table>
    {controls}
  </form>
  {delete}

  <details class="raw">
    <summary>Edit as JSON &mdash; the only way to add or remove a key</summary>
    <p class="hint">The grid above edits the fields this record already has. To add a new one, or
       remove one, edit the JSON here and save it instead.</p>
    <form method="post" action="{action}">
      <input type="hidden" name="csrf" value="{csrf}">
      <textarea class="json" name="payload" spellcheck="false" style="min-height:280px"
                {'readonly' if not can_edit else ''}>{raw}</textarea>
      {_CONFIRM_PASSWORD if can_edit else ''}
      {'<div class="row-actions"><button type="submit">Save this JSON</button></div>' if can_edit else ''}
    </form>
  </details>

  {_history_block(history)}
"""
    return _shell(prefix=prefix, session=session, nav=nav_items(blocks), report_links=report_links, active=app_code,
                  detail=detail, title=f"{item_key or 'new'} — dbabrain")


def _field_row(row: Any, *, can_edit: bool, key_fields: list[str]) -> str:
    """One row of the grid: a section heading, or a named field with a typed input."""
    from dbabrain.lib.record_form import (
        KIND_BOOL,
        KIND_FLOAT,
        KIND_INT,
        KIND_JSON,
        KIND_NULL,
        Section,
    )

    indent = f'<span class="indent" style="width:{row.depth * 16}px"></span>'
    if isinstance(row, Section):
        hint = "empty" if row.empty else ""
        # An empty object has no fields under it to carry it through the round trip, so the
        # section posts a marker of its own.
        marker = (f'<input type="hidden" name="{escape(row.name)}" value="">'
                  if row.empty else "")
        return (f'<tr class="section"><td colspan="2">{indent}'
                f'<span class="label">{escape(row.label)}</span>'
                f'<span class="hint">{escape(hint)}</span>{marker}</td></tr>')

    name = escape(row.name)
    disabled = " readonly" if not can_edit else ""
    is_key = row.label in (key_fields or []) and row.depth == 0
    note = '<span class="k">key</span>' if is_key else f'<span class="k">{escape(_kind_label(row.kind))}</span>'

    if row.kind == KIND_BOOL:
        # The hidden field posts the "off" answer; the checkbox adds "on" when ticked, and the
        # parser reads the LAST value. Without it an unticked box submits nothing at all and the
        # field would read as unchanged rather than as false.
        checked = " checked" if row.value else ""
        control = (f'<input type="hidden" name="{name}" value="false">'
                   f'<label class="check"><input type="checkbox" name="{name}" value="true"'
                   f'{checked}{" disabled" if not can_edit else ""}>'
                   f'{"true" if row.value else "false"}</label>')
    elif row.is_list:
        rows_needed = max(2, min(12, len(row.value or []) + 1))
        control = (f'<textarea name="{name}" rows="{rows_needed}" spellcheck="false"'
                   f'{disabled}>{escape(row.text)}</textarea>'
                   '<span class="null-hint">one per line</span>')
    elif row.kind == KIND_JSON:
        control = (f'<textarea name="{name}" rows="6" spellcheck="false"{disabled}>'
                   f'{escape(row.text)}</textarea>')
    elif row.kind in (KIND_INT, KIND_FLOAT):
        step = ' step="any"' if row.kind == KIND_FLOAT else ""
        control = (f'<input type="number" name="{name}" value="{escape(row.text)}"'
                   f'{step}{disabled}>')
    elif row.kind == KIND_NULL:
        control = (f'<input type="text" name="{name}" value=""{disabled}>'
                   '<span class="null-hint">null &mdash; leave empty to keep it null</span>')
    else:
        control = f'<input type="text" name="{name}" value="{escape(row.text)}"{disabled}>'

    return (f'<tr><td class="name">{indent}{escape(row.label)}{note}</td>'
            f'<td class="val">{control}</td></tr>')


def _kind_label(kind: str) -> str:
    """What the type column says. The internal kind names are for the parser, not the reader."""
    from dbabrain.lib.record_form import KIND_LIST_PREFIX

    if kind.startswith(KIND_LIST_PREFIX):
        return "list"
    return {"str": "text", "int": "number", "float": "number", "bool": "yes/no",
            "null": "empty", "json": "json"}.get(kind, kind)


def _history_block(history: list[dict[str, Any]]) -> str:
    if not history:
        return ""
    entries = "".join(
        f'<div class="entry"><b>rev {escape(item["revision"])} &middot; {escape(item["change_type"])}</b>'
        f' by {escape(item["changed_by"] or "?")} at {escape(item["changed_at"])}'
        + (f' &middot; {escape(item["note"])}' if item["note"] else "")
        + (' &middot; <span class="tag off">row retired</span>' if not item["is_active"] else "")
        + "</div>"
        for item in history[:25])
    return f'<div class="history"><h3>History</h3>{entries}</div>'

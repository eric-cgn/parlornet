# Cookies and sessions

This page lists everything that the web pages, the web extension and ParlorNet Play set or keep in a player's browser, and every session the server keeps. It also says how each one was checked against good practice and what was changed. It is a list of facts for the operator who writes a terms and privacy page (docs/accounts.md, What this server records).

The review covered the web extension (`adapters/web.py`), the Play extension (`adapters/playserver.py`, `adapters/wsbridge.py`, `adapters/playpush.py`), the accounts component (`parlord/accounts.py`) and the files of ParlorNet Play 0.5.2 (`web/pn_web.js`, `web/sw.js`, `web/index.html` and `core/auth.c` in eric-cgn/parlornet-opengl). The docs site is static and sets nothing. Telnet, the public port and the other clients keep nothing in a browser.

## What the browser keeps

| Item | Set by | What it holds | Attributes | How long it lasts | Why |
|---|---|---|---|---|---|
| cookie `pn` | web extension, after a sign-in | the session id: 22 characters, 128 random bits | `Path=/`, `HttpOnly`, `SameSite=Lax`, `Secure` when the page came over https, no `Domain`, no `Max-Age` | until the browser closes, and never past the server's limits: 24 hours in all, 2 hours without a request | It tells the server which session a request belongs to. Scripts do not need it, so it is `HttpOnly`. |
| cookie `pnkey` | web extension, when Stay signed in was checked at sign-in | the player's name, a dot and a sign-in key: 22 characters, 128 random bits | `Path=/`, `Max-Age=7776000` (90 days), `HttpOnly`, `SameSite=Lax`, `Secure` when the page came over https, no `Domain` | 90 days. Each visit that signs in with it sets it again, so it ends 90 days after the last use, as the key does on the server | A visit with no session signs in with it and asks nothing. Sign-out and a refused key clear it. |
| cookie `pnplay` | Play extension, when the page trades a one-time handle at `POST /play/session` | the session id, as for `pn` | `Path=/play/`, `HttpOnly`, `SameSite=Strict`, `Secure` when `play.public_url` is https (or a trusted proxy says https), no `Domain`, no `Max-Age` | until the browser closes, and never past the same 24 hours and 2 hours | A reload resumes the session. The page's own script never sees the id. |
| cookie `pnplaykey` | Play extension, when Stay signed in was checked | name, a dot and a key, as for `pnkey` | `Path=/play/`, `Max-Age=7776000`, `HttpOnly`, `SameSite=Strict`, `Secure` as for `pnplay` | 90 days, set again each time a session starts while the cookie is there | A reload with no session signs in with it. Sign-out clears it. |
| `localStorage` of Play, `pn-stay`, `pn-sound`, `pn-autoturn`, `pn-motion`, `pn-detail`, `pn-slowmsg`, `pn-rtsort` | the page (`web/pn_web.js`, `core/settings.c`, `core/auth.c`) | `on`, `off`, `low`, `high`, `extreme`, `less`, `more`, `color` or `number`: the player's choices for the Stay signed in box, sound, turn-taking, motion, detail, a warning about slow connections and the order of the Rummy Tile rack | none, kept by the origin | until the player clears site data | Settings that a player wants back at the next visit. None is sensitive. |
| `localStorage` of Play, `pn-motd` | the page (`core/app.c`) | 8 characters of a hash of the message of the day | none | until the player clears site data | So that the message is shown again only when it changes. |
| `localStorage` of Play, `pn-rtlayout:<table number>` | the page (`core/g_rummytile.c`, `core/table.c`) | where the player put the sets of a Rummy Tile table, as numbers and tile codes | none | until the player clears site data. Nothing deletes it. | So that a reload keeps the layout. |
| service worker `sw.js` of Play | the page, only when the player turns notifications on | no data. It shows a notification and opens the table when it is pressed. It has no `fetch` handler and no cache. | scope `/play/` | until the player removes the site's data. Turning notifications off or signing out removes the subscription and leaves the worker registered, with nothing to receive. | It receives push messages while Play is closed. |
| push subscription of Play | the browser, when the player turns notifications on | the push service's address and the browser's two public keys. The server keeps the same three values (docs/play-notifications.md). | held by the browser's push manager | until the player turns notifications off, signs out of Play or the push service says it is gone | It is how the server tells a player that it is their turn. |
| `s=` in a link | web extension, for a browser that returns no cookie | the session id | in the address of each page | for the life of the session: 24 hours at most, 2 hours without a request | A browser from the 1990s that cannot return a cookie still keeps its session. It is decided on the first page after sign-in. |
| `h=` in an address | web extension, in the redirect after a sign-in | a one-time handle, 12 random bytes | in the address once | 60 seconds, and one use | It carries the session to a browser that drops cookies, without putting the session id in the redirect. |
| `x=` in a link or a hidden form field | web extension | 16 hex characters: an HMAC-SHA256 of the session id under a key of the web extension | in each link or form that changes something | as long as the session | It stops another site from making a request for the player. |
| `lid` in a form | web extension | a random id, 16 bytes, of a sign-in or sign-up dialog that waits for its next answer | a hidden form field | 5 minutes without an answer | It joins the steps of a dialog, such as the password and the mailed code. It is no credential. |

Play uses no IndexedDB, no `sessionStorage` and no cache of the Cache API. The web pages use no `localStorage` and no script that reads a cookie. The plain site's only script is the table page's optional refresh. A key is never in `localStorage` on the web: the page keeps it in an `HttpOnly` cookie and never holds it (`core/auth.c` writes a key to storage only for a platform that has no session, and the web build has one).

## What the server keeps

| Item | What it holds | How long it lasts | What ends it |
|---|---|---|---|
| session | the SHA-256 of the session id, the player, the server extension it belongs to and its times. The id is 22 characters, 128 random bits, from `secrets.token_urlsafe(16)`. It is never stored. | 24 hours from sign-in at most (`session.max_secs`, default 86400) and 2 hours without a request (`session.idle_secs`, default 7200, checked when it resumes) | Sign out, Sign out everywhere, a password change (the other sessions), a recovery, the operator's suspend, reset or delete, a change of the server's sign-in method, a rotated or removed extension key and the sweep when a limit passes |
| sign-in key | the SHA-256 of the key, the player, the server extension, a label such as "Firefox on Linux" and its times. The key is 22 characters, 128 random bits. It is never stored. | 90 days without use (`keys.idle_secs`). Each sign-in with it starts them again. | Sign out on that computer, Sign out everywhere, Forget on the profile page, a password change, a recovery, the operator's reset, deleting the account and 90 days without use. At most 20 keys a player. |
| trusted address | the player's name and the client address (an IPv6 address as its /48) | 30 days | the sweep, and deleting the account. It is only used by the limits on wrong answers (Wrong answers, in docs/accounts.md). |

A session works only for the server extension that made it. A session id cannot be used on the public port. A `SESSION` with a wrong id locks nothing, and a connection gets three tries. The web stops resuming for a client address after 10 failures in 10 minutes. A key that is refused counts as a wrong password.

## Checked against good practice

| Practice | Result |
|---|---|
| `Secure` on every cookie that came over https | The two Play cookies have it when the public address is https. The key cookie had it. The session cookie `pn` did not, and now has it when the page came over https. The web extension knows the scheme from a trusted proxy's `X-Forwarded-Proto`, so a server behind a proxy needs `web.proxies` for it. The site also answers over plain http for old browsers, where a `Secure` cookie could not be set. |
| `HttpOnly` where the page's script does not need the cookie | All four cookies have it. The pages never read a cookie. |
| `SameSite` | `Lax` on the web's two cookies, so a link from another site still opens the lobby signed in. `Strict` on Play's two, because Play is only opened from its own address. |
| No more lifetime than needed | The session cookies end with the browser, and the server ends a session within 24 hours. The key cookies had 400 days, and the core forgets a key after 90 days without use. They now last 90 days and start again with each use, so a player who is on every week no longer drops out after 400 days. |
| Nothing sensitive in `localStorage` | Only settings, the 8 characters of a hash and the layout of a Rummy Tile table. No id, key, password or name. |
| The id's randomness and its storage | 128 random bits from `secrets`. The database holds only SHA-256 of an id and of a key, which is enough for values with this much randomness. A session is found by the SHA-256 of its id, and a key is compared in constant time. |
| CSRF protection of every request that changes something | Every signed-in action carries `x=`. One did not: `/seq.htm` with `w=1` makes the player watch a table. It needs `x=` now, while reading the table's newest number with no `w=1` still needs none. The sign-in, sign-up and report forms are the requests with no session to bind a token to. The web extension now refuses a POST whose `Origin` header names another site, which stops a form on another site from signing a player in to another account. A browser that sends no `Origin` is let through. The `Origin` must name the `Host` that the web extension receives, a name in `web.hosts` or the host of `web.public_url`, so a proxy that rewrites `Host` needs one of the two settings (deploy/README.md). |
| The session id leaves the site | The `s=` fallback puts the id in links, and a link to another site would send it in the `Referer` header. Every response now has `Referrer-Policy: same-origin`, and every page `X-Frame-Options: DENY`. Play's pages already had `Referrer-Policy: no-referrer` and a Content-Security-Policy that forbids framing. |
| Play's requests that change something | `POST /play/session` and `POST /play/push` check the `Origin` header against the public address. The WebSocket does the same. The cookies are `SameSite=Strict`. |
| Signing out | It ends the session on the server and forgets the key. Play also turns off the push subscription first, then clears both cookies. |

## What changed

- The session cookie `pn` has `Secure` when the page came over https (`adapters/web.py`, `set_cookie`).
- The key cookies `pnkey` and `pnplaykey` last 90 days and start again with each sign-in with the key (`KEY_COOKIE_SECS` in `adapters/web.py` and `adapters/playserver.py`). Both had 400 days.
- `/seq.htm?w=1` needs `x=` (`Web.authed` in `adapters/web.py`).
- The web extension refuses a POST from another site (`origin_ok` in `adapters/web.py`).
- Every response of the web extension has `Referrer-Policy: same-origin`, and every page `X-Frame-Options: DENY`.
- docs/accounts.md named a cookie `pnmotd` that does not exist. Play keeps the message of the day's hash in `localStorage` as `pn-motd`.
- `tests/test_cookies.py` checks each of these.

## Found in Play and not changed here

These are in the repository eric-cgn/parlornet-opengl, at the tag v0.5.2 that the server pins. None puts a credential at risk.

- `core/table.c` lines 116 to 125 and `core/g_rummytile.c` lines 290 to 305 keep a `pn-rtlayout:<table number>` entry for every Rummy Tile table the player has sat at, and nothing deletes it. On a shared computer it leaves the numbers of the tables a player was at, and the entries pile up. Play could delete them at sign-out and when it learns that the table has ended.
- `web/pn_web.js` lines 384 to 386 (`pf_session_forget`) ignore a failed `POST /play/session`. When it fails, the cookies stay after the page says "Signed out". The server has already ended the session and forgotten the key, so the cookies are dead, but the page could try again.
- `core/auth.c` lines 158 to 161 and 285 keep a sign-in key in `localStorage` when the platform has no session. The web build has one (`web/pn_web.js` line 169, the flag `0x08`), so it does not happen in a browser. The code would store the key in the clear if that flag were ever left out, and a comment that says so would protect it.

## What was not checked

The review did not test Play in a browser. It read the files of the release the server pins. It did not look at a reverse proxy in front of a server, which decides the `Secure` flag on the web pages through `web.proxies` and keeps its own logs. The server logs no session id or key. A proxy's access log holds every address that a browser asked for, and with the `s=` fallback that is the session id.

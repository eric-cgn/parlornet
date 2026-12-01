# ParlorNet Play: the modern client

ParlorNet Play is the game server's client for today's browsers, phones and tablets, at `/play/`. The program is [eric-cgn/parlornet-opengl](https://github.com/eric-cgn/parlornet-opengl): one C core that draws everything with OpenGL, compiled to WebAssembly for browsers. This repository serves a pinned release of it through a server extension of its own, the Play extension (`adapters/playserver.py`), on port 6513, normally behind a reverse proxy that serves it over HTTPS (Serving it over HTTPS, below). It plays at the same tables as every other way in: the HTML 3.2 pages, telnet and the period game programs. The operator turns it on or off like any other extension, and it runs with or without the web extension. While it runs, the welcome page links to it and the web site's `/play` sends browsers to it.

Five games have boards in Play: Backgammon, Reversi, Grid Words, Cannon Fire and Rummy Tile Classic. The parlor's other games are marked Coming soon there. Their tables are listed, and their buttons explain that the game is played on the classic pages, by telnet or with its own programs.

parlornet-opengl's README describes the program, and its docs/parity.md compares it, part by part, with the JavaScript Play it replaced.

## Using it

- **The message of the day.** The parlor's message of the day (`GET motd`, the same text every way in shows) opens in a window when it has changed since this browser last closed it. The speech-bubble button at the top right shows it again at any time.
- **Signing in.** Sign in or make a new account on the first page. The server asks its questions one at a time (a password, an email address, the password the server emailed, a new password of your own, a yes or no), exactly as on every other way in, and the page shows each one. The name and the password are typed into a real form of the browser's, laid over the page, so a password manager can fill it and offer to save it. After signing in, the browser keeps Play's own session cookie, so a reload, or a phone waking up, carries on without signing in again. With Stay signed in checked, Play also keeps a sign-in key in a cookie of its own, so the browser signs in again without the password after its session ends (docs/accounts.md, Staying signed in). The classic pages are another site (plain HTTP on port 6500) and keep their own session, so signing in on one does not sign you in on the other. Sign out ends Play's session and forgets the key. Settings has Change the password, which asks the server's questions (`PASSWORD`) in the same kind of form.
- **The lobby** lists the tables (yours first, then those you can join, with the bot's open tables after those where a person waits, then those you can watch), your invitations and who is online, the latest turns and the leaderboard's first five, and has a form to start a table with the game, its rules and players where it has a choice, the time per turn, private or public, and Play the bot. The bot sits down a few seconds after it is invited. Under a table's players, a smaller line says what each one plays with, where the server says it, such as "ann with GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh Plus" (`LIST clients`).
- **A table.** The board takes the screen. The players, with their scores, what each plays with and the clock of the player to move, are beside it on a wide screen and over it on a narrow one, and the game's actions, such as Roll, Done or Fire, are beside it or under it. The layout that leaves the board the most room is used, so it follows a phone as it turns. A line over the board says whose move it is. The table talk is in a window that opens from the chat button, which counts the messages that came while it was closed. The back button goes to the lobby, the table's menu has Stand up or Stop watching, full screen and the classic page, and Resign is small and asks first. While the table waits for players, a card over the board invites a player or the bot. Leaving the page never resigns: the seat waits and the turn clock runs.
- **Who sat down with what.** When a player sits down, the table talk says what they play with on the same line, such as "ann sits down with GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh Plus" (the `CLIENT` event that follows `JOIN`). A player who comes back to a game from another program gets a line of their own, such as "ann now plays with ParlorNet Play in Firefox 132 on macOS". Where the program named nothing, the line says only that the player sat down. At a private table only its creator and the players seated there see what the others play with.
- **With what each turn was played.** The table talk lists the moves as they come. Under a move's line, a smaller line says which program and machine the player used, such as "with ParlorNet for the Apple IIe 1.1 on an Apple IIe (enhanced)". Play reads the table's `TURN` events (`EVENTS` with `kinds=TURN`) when the table opens and after new events arrive, at most every three seconds, and puts each turn's line under the first move line of that turn, the one that names its player when there is one. At a private table the programs and machines go only to the players seated there.
- **Profiles.** A player's name opens their profile wherever Play shows it. The profile opens in a window over the page, so a table stays open beneath it. It shows the machine the player prefers, if they named one, their score, the games they played to the end at public tables (with the games' names from the server's list), the programs and the machines they played their turns with at public tables, each with its count, and their latest public turns. On your own profile a field sets your preferred machine, up to 40 characters, which the server cleans before keeping (`PROFILE SET PREF`). Saving it empty clears it. The address `#/player/NAME` opens a profile over the lobby.
- **Privacy options.** `PROFILE` reads the player's two privacy options as `PROFILE invites.known on|off` and `PROFILE stats.hidden on|off` lines, and `PROFILE SET invites.known on|off` and `PROFILE SET stats.hidden on|off` change them. A settings screen can show each as a checkbox with the labels "Accept invitations only from players I have shared a table with" and "Never show my statistics to other players", and each note under it can say what the web's profile settings page says. Both options are off until the player turns them on (docs/accounts.md, Privacy options). While the server mails invitations (`invites.mail`), `PROFILE` also lists `mail.invites`, which is on until the player turns it off, and `PROFILE SET mail.invites on|off` changes it. Play can show it as a third checkbox, "Email me when someone invites me to a table", with the note "The email goes to the address on your account, and only while you are not online. It names the player and the game, and it holds nothing they typed." Play shows the checkbox only when `PROFILE` lists the option, because a server that does not mail invitations leaves it out and answers `ERROR BADKEY` to a `PROFILE SET` for it. A profile from a player who hides their statistics has only `PROFILE NAME`, `PROFILE PREF` and `PROFILE HIDDEN`, and the leaderboard and the activity leave that player out.
- **Activity** is the pulse button at the top right. It lists the latest 30 turns at public tables, newest first, each as a sentence such as "eric played FRAULEIN for 65 in Grid Words with BobGrid 2.3 on a Sun SPARCstation", with how long ago and a link to the table. The words follow the classic pages and telnet: "the" goes before a few period products (the Outland Gateway, the ParlorNet bot), a system such as macOS or Windows takes no article, and any other machine takes "a" or "an". The page asks for the turns (`FEED 30`) when it opens and every 45 seconds while it is visible. A server whose core does not keep turns answers with an error, and the page then says so in place of the list.
- **The leaderboard** (`#/scores`) lists up to 50 players with their rank, points, wins, draws, losses and resignations, in every game or in the one chosen (`TOP`). It says that any score is easy to get on a public server, since the leaderboard is meant for conferences, festivals and LAN parties. On a server whose operator turned the leaderboard off, it says so.
- **Full screen** is the button at the top right at a table, or F on the board. In a browser that can't put the page in full screen, such as Safari on an iPhone, the page already fills the window. The board is drawn at the screen's own resolution at every size, from a phone to 4K and ultrawide screens.
- **Settings** has sounds on or off and less motion (also taken from the system's reduced-motion setting), kept in this browser; notifications; the side of the Backgammon home board; the Grid Words colors and the Rummy Tile colors. The home board's side (`PREFS` key `bghome`, `right` or `left`) and the colors are kept with the account, and so is the choice of notifications, which are turned on in each browser.
- **Notifications.** Where the parlor offers them, Play can send a notification when it's your turn, when a game you are in ends and when someone sits down at your waiting table, with Play closed. [play-notifications.md](play-notifications.md) says how to turn them on in each browser, what they say and how they work. Play shows the same instructions in a window from Settings.

## The games

Each game is played on its board with the pointer or the keys, and its actions are buttons by the board. Enter and the space bar never end a turn, pass, resign or do anything else final while the turn is unfinished. They take only the obvious next safe step, such as rolling at the start of a turn or finishing once nothing is left to play, or the step the arrow keys picked during this turn. After a move the keys go back to the board. Each game's board is described in parlornet-opengl's docs/parity.md.

**Grid Words** draws each table's own ruleset, from the board, the center, the premium squares and the letters' values its views carry (`BRD`, `CTR`, `PRM`, `TIL`), so a ruleset an operator installs is drawn as it is.

## Grid Words colors

The default palette and the presets are described, with the reasons for them, in [design/gridwords-colours.md](design/gridwords-colours.md). In Settings choose a preset (Slate, Daylight, High contrast, Grayscale) or set a color for each of the board, the four kinds of premium square, the tiles and the letters; the preview shows them. The choice is kept with your account (`PREFS` key `gwcolors`, in the namespace Play shares with the classic pages), so their Grid Words colors page shows and changes the same choice. Telnet keeps its own (the `colours` command on a Grid Words table). Play reads the presets from `/play/palette.json`.

## Rummy Tile colors

The tiles are ParlorNet's own design, described with the palette and the reasons for it in [design/rummytile-colours.md](design/rummytile-colours.md): flat tiles with the number drawn in its color, and a star on the joker. Color tells the tiles' families apart, so the Color-blind safe and High contrast presets are there for players who need them. In Settings choose a preset (Slate, Color-blind safe, High contrast) or set a color for each of the table, the tiles, the joker's star and the four colors; the preview shows four tiles and a joker. The choice is kept with your account (`PREFS` key `rtcolors`). Play reads the presets from `/play/rummytile-colours.json`.

## Accessibility

- Everything is reachable with the keyboard, with a visible focus ring, and Tab moves through the screen's buttons and fields.
- A hidden copy of the screen's buttons and fields, kept up to date, lets a screen reader reach and press each one.
- The board has a label that says the game's state and the legal moves; moves made by anyone are announced, and so is your turn.
- Each game can be played from the keyboard.
- Color is not the only sign: Grid Words premium squares carry their names and word squares a frame, and the player to move is named in words.

## How it is served

`adapters/play.json` pins a release of eric-cgn/parlornet-opengl: its tag and each file's SHA-256. The files are `index.html`, `play.js` and `play.wasm` (the program), `play.css`, the service worker `sw.js`, `manifest.webmanifest` and the icons. `tools/fetch_play.py` fetches them from the release and checks each one, and the Dockerfile runs it while it builds the image, into `/app/play`. Running the parlor from its source, run `python3 tools/fetch_play.py` once, which puts them in `build/play`. The Play extension serves that folder (`--files`, `PARLOR_PLAY_FILES`) at `/play/` as it is, except that `index.html` gets the classic pages' full address (the web site's address, `web.public_url`, when that is set, and otherwise the Host's name and the port the web extension declared), or none while the web extension is off, and the push key while notifications are on. It also serves `/play/palette.json` and `/play/rummytile-colours.json` (the Grid Words and Rummy Tile presets, from `adapters/palette.py` and `adapters/rtpalette.py`). Nothing third-party is used or loaded, whether libraries, fonts or anything from another site, and the pages' Content-Security-Policy tells the browser so, allowing the program's WebAssembly to be compiled (`'wasm-unsafe-eval'`) and nothing else beyond this site's own files and its WebSocket. A new release of Play reaches the parlor when its tag and SHA-256s are recorded in `adapters/play.json`.

**The link to the plain web pages.** The first thing the keyboard reaches in Play, and the first thing a screen reader hears, is a link to the plain web pages, the web extension's site. The page for browsers without WebGL has it too. `index.html` carries the link as `href="/welcome.htm"`, and the Play extension changes it to the full address of the web site, as it does for the meta tag `pn-classic`. That is the same address in every place: `web.public_url` (`PARLOR_WEB_URL`) plus the page, such as `https://games.example.org/welcome.htm`, with no port, in the meta tag, in the link and in the paragraph for browsers without JavaScript. The Play extension reads the setting the web extension reads, so one value serves both. Only when no web address is set does it fall back to `http://`, the host and the port the web extension declared. The terms tag follows the same rule. With the web address set, no address in the page or in any file the extension sends names a port: the page's meta tags and links, the `Location` of its redirects and the notification links, which are relative to the page's own address.

**The site's terms and privacy page.** While the site has a terms and privacy page, the Play extension adds a second meta tag to `index.html`, right after `pn-classic`: `<meta name="pn-terms" content="http://games.example.org:6500/terms.htm">`. Its content is the page's full address, taken from the core's `SERVICES` (the `TERMS` line, docs/protocol.md, Terms page), which gives it in the web site's address (`web.public_url`, or the server's name and the web extension's port). The extension asks for it every 30 seconds, with the web extension's port. When the extension has `--web-url` (`PARLOR_WEB_URL`), the tag's content is that address plus `terms.htm`, whatever address the core's line gave, so no port is in it. A server without a terms page has no such tag, and a client then shows no link. A client that wants the address on its own can send `SERVICES` itself, before it signs in, and read the `TERMS` line. Play links the page from its sign-in screen and from Settings.

**The agreement question at sign-up.** While the site has a terms page or `signup.min_age` is 13, 16 or 18, the core asks each new player one text question after the other sign-up steps (docs/accounts.md, The agreement step). The Play extension's WebSocket bridge carries it as it carries every other step. After `REGISTER name` and the password steps, the reply is up to four `INFO` lines of at most 38 characters and `ASK^Iagree^IType yes to agree`, a plain text question with no `yn` flag. The page answers with `ANSWER^Iagree^Iyes`, and the reply is the usual `HANDLE` and `OK -`. Only the word `yes` agrees, so a Yes button must send `yes` and not `y`. The answer `ANSWER^Iagree^Ino` ends the sign-up with `ERROR CANCELLED`, and the bridge keeps the connection open. Play's step screen shows the `INFO` lines and a text box, so a sign-up completes with no change to the page. The explanation comes with each asking, so a second try shows it again. Play sends neither `PAGE` nor `caps=`, so it is not offered the answer `show`, and its explanation lines carry the terms page's address. A client that wants a checkbox on its form instead sends `SERVICES` before it signs in and reads the `AGREE` line. It checks that the line is there, shows a box with the words of its own, and answers `yes` when the box is checked. It never answers `yes` for the player. Without an `AGREE` line the server asks nothing, and the sign-up goes as before.

**Transport.** The page opens a WebSocket to `/play/ws` and speaks PARLORNET/1 over it, one line per text message. The server side is the Play extension, which relays each line to the core on its extension channel; every rule, the sign-in included, stays in the core. docs/protocol.md (WebSocket) has the details. On a page loaded over HTTPS the client uses `wss://` instead of `ws://`.

**Serving it over HTTPS.** The Play extension speaks plain HTTP. A reverse proxy on the host terminates TLS, with a certificate from Let's Encrypt for example, and passes `/play/` to port 6513 with the WebSocket upgrade headers; deploy/README.md has an example. Two settings tell the extension about it. `play.public_url` (`PARLOR_PLAY_URL`) is the address players open, such as `https://parlornet.org/play/`: the WebSocket then accepts that origin only, the cookie is marked `Secure`, the port declared to the core is that URL's, and the web extension's `/play` answers with a 301 to it. `play.proxies` (`PARLOR_PLAY_PROXIES`) lists the proxies' addresses: from those, and only those, the extension takes the browser's address from `X-Forwarded-For` (for the core's per-address limits) and its scheme from `X-Forwarded-Proto`. The extension never sends HSTS, which would reach the classic pages' port on the same name and turn modern browsers away from them.

**What Play says it is.** On every new WebSocket, reconnections included, Play tells the core which browser and system it runs in, right after the greeting and before signing in: `IDENTIFY PROGRAM ParlorNet Play in Firefox 132` and `IDENTIFY MACHINE macOS`, for example (docs/protocol.md, Clients and machines). The browser is Firefox, Safari, Chrome, Edge, Opera, Samsung Internet, Vivaldi, Brave or Chromium with its major version, and the system is macOS, Windows, iPhone, iPad, Android, Linux or ChromeOS. The page works these out from `navigator.userAgentData` where the browser offers it and otherwise from the User-Agent string; an iPad that presents itself as a Mac is told apart by its touch screen. A browser it does not recognize is sent as plain `ParlorNet Play`, and an unknown system is not sent at all. Each text is at most 40 characters. The claim only labels the turns played on that connection, and Play does not wait for the answer, so a core without `IDENTIFY` changes nothing.

**Polling.** At a table the client asks for new events (`EVENTS`) every second while the page is visible, and the reply carries the board when something happened; the lobby asks every four seconds. A move's reply carries its events at once.

## What the client sends and reads

This section lists what the client program (`core/pn_proto.c` and the page's script in eric-cgn/parlornet-opengl) must send and read over the WebSocket. [protocol.md](protocol.md) is the full description, and the section WebSocket there has the framing.

**Lines.**

- A line is its fields joined by TAB (0x09), sent as one text message of at most 127 printable ASCII characters. A TAB never appears inside a field. The client cuts every line it receives at TAB and takes a field as it is, so a name, a label or a chat text with spaces is one field.
- A request line is at most 127 characters, TABs included. A longer one is `ERROR TOOLONG` and the core closes the connection, so a client checks the length before it sends. A long `kinds=` list of `EVENTS` is the line that goes over. A client asks for `kinds=*` or for fewer kinds, and `BoardReader` in adapters/common.py raises before sending a line that is too long.
- A text that a person typed has each TAB turned into four spaces before it goes into a request, since a TAB inside a field would be another field. The input fields of the page do this.
- A reply is any number of data lines and then one line whose first field is `OK`, `ERROR`, `ASK` or `MORE`. The sign-in labels, such as `Password from the email`, have real spaces and no underscores. The client does not turn an underscore into a space anywhere.
- The greeting is `PARLORNET/1`, then the server's name and `AUTH=`, `SIGNUP=`, `LABEL=` and `CHAT=` fields. A client with older assumptions about spaces reads none of them.

**Signing in.**

| The client sends | The reply |
|---|---|
| `IDENTIFY PROGRAM text` and `IDENTIFY MACHINE text`, before signing in | `OK` |
| `SIGNIN name [caps=letters] [password=text]` | `ASK field label [flags]` lines, or `OK -` after a `HANDLE` line, or `ERROR` with a code such as `NOPLAYER` or `WRONG` |
| `REGISTER name [caps=letters]` | the same, with `NAMEINUSE`, `RESERVED` and `NAMERULE` |
| `ANSWER field value` | the next `ASK`, or `OK -` after a `HANDLE` line, or an `ERROR` |
| `SESSION` alone | `OK name` when the cookie's session or the key cookie signs in, else `ERROR NOSESSION` or `ERROR NOKEY` |
| `SIGNOUT [all]` | `OK n` |

- `caps=` is the step kinds the client can show, one letter each: `t` text, `s` secret, `y` yn, `i` info, `m` more. The page shows every kind.
- The old names `HELO`, `USER`, `REG`, `AUT`, `SES`, `OUT` and `CLI` are gone. A password is 8 to 28 characters.
- The line that carries the one-time handle is `HANDLE`, then the handle (the old name was `HND`). It comes before the `OK -` of a sign-in, of a sign-up and of `KEY NEW`. The client trades the handle for a cookie with `POST /play/session`, and the cookie never reaches the script.
- The agreement question comes as `INFO` lines and `ASK agree label`. The client answers `ANSWER agree yes`.

**Reading a table.** There is no `VUE`, `SIN`, `WAT` or `TRN`, and no `V` line. The client keeps its own number `n`, the number of the last event it has, and asks for the events after it.

- `EVENTS table n [kinds=list] [flags=letters] [wait=secs]`. The reply is `EVENT table seq kind fields` lines, some followed by a body, and `OK seq`. The client asks again with `n = seq`.
- The first read of a table uses `n = 0` and `kinds=RULES,BOARD,CHAT`, with `flags=M` for the legal moves and `C` for what each player plays with. `EVENT table seq RULES count` is followed by `count` lines of static data, and `EVENT table seq BOARD count` is followed by `count` lines of the board. Only the newest board of a reply has its lines. A `BOARD` with no count is a marker, and the client leaves its board as it is.
- An event line of `-` as its kind is a placeholder: `EVENT table 4 -` or `EVENT table 4..9 -`. The numbers of a reply cover `n + 1` to `seq` without a gap, and a gap or a body with fewer lines than it names means a line was lost. The client then asks again with the same `n`.
- To wait for the next change, the client sends `EVENTS table n kinds=BOARD,CHAT wait=20` and keeps no timer of its own. It may send `STOP` to end a wait, and `OK` answers it.
- The board's lines are the game's own lines (each type/ver spec in docs/types has them), then `BOT`, `CLK seat secs_left turn_secs`, `S text`, `M token ...` (one line for each legal move, with the flag `M`), `CLIENT seat text` (with the flag `C`) and `INTEGRITY false text`. Each line is a list of fields.
- A game's events (`PUT`, `SOW`, `FIRE` and the others) arrive as `EVENT table seq kind fields` lines. The event that says the turn passed is `NEXT seat`. `TURN seat name stamp count` is the record of a turn that was played, and its body has `MOVE`, `PROG` and `MACH` lines.
- `CHAT seat text` is one event with the text as one field. The notes are gone, and so is `NOTE`.

**Playing.**

| The client sends | The reply |
|---|---|
| `NEW type rules [name=value ...]` | `OK table` |
| `JOIN table [seat]`, `LEAVE table`, `WATCH table` | `OK` |
| `INVITE table name`, `UNINVITE table name` | `OK` |
| `MOVE table [@n/kinds/flags] token ...` | `OK [more or done] [seq]`, with the events after `n` before it when there is a read word |
| `UNDO table [@read]`, `END table [@read]`, `RESIGN table [@read]` | as `MOVE` |
| `CHECK table token ...` | `OK info`, or `ERROR ILLEGAL reason` |
| `CHAT table text` | `OK` |
| `COMMAND [table] [YES] /line` | `INFO` lines, then `OK`, or a `DIALOG kind [table]` first |
| `REPORT table [name] [text]`, `REPORTTEXT text` | `OK` |
| `IGNORE ADD name`, `IGNORE DELETE name`, `IGNORE LIST` | `OK name`, `OK`, or `IGNORE name` lines then `OK n` |

- Each token of a move is its own field, so `MOVE 12 d3` and `MOVE 12 PLAY 8 8 H QUIZ` are lines of three and six fields. A read word such as `@21/BOARD,PUT,CHAT/M` is one field that starts with `@` and comes right after the table. With it the reply to a move carries the new board, so the client does not ask for it again.
- An `ERROR ILLEGAL reason` has the reason as its third field.

**Lists and the lobby.**

| The client sends | The reply |
|---|---|
| `LIST [open or playing] [mine] [clients] [game=type] [table=id] [tag=n] [wait=secs] [rows=n] [fields=list]` | `TABLE id type/ver rules filled/seats status names [turn=secs] ...` lines, `TAG n`, then `OK` or `MORE n`. `OK =` means nothing changed since the client's tag. |
| `INVITATIONS`, `WHO`, `GAMES`, `RULES type rules`, `TOP [n] [game=]`, `FEED [n [name]]`, `TIME` | `INVITATION`, `PLAYER`, `GAME`, `RULE`, `RANK`, `EVENT ... TURN` and `TIME` lines, each then `OK` |
| `GET motd`, `GET terms` | `TEXT text` lines, then `OK` |
| `SERVICES` | `SERVICE key port name [description]` lines. The keys `DOCS`, `TERMS` and `AGREE` have the port 0 and carry the docs address, the terms page address and the agreement question. |
| `PROFILE [name]`, `PROFILE SET key value` | `PROFILE field value` lines, then `OK` |
| `PREFS GET key`, `PREFS LIST`, `PREFS SET key value`, `PREFS DELETE key` | `PREF key value` lines, then `OK` |
| `KEY NEW [label]`, `KEY LIST`, `KEY DELETE [n or all]` | `OK key`, `KEY` lines then `OK count`, or `OK count` |
| `ACTIVITY`, `CHATMODE` | `OK`, and `CHATMODE MODE mode` with `CHATMODE n text` lines then `OK n` |

- `FEED` turns name a table and no game.
- `ERROR code text` has the code as its second field and the text as its third.
- The requests `SOURCE`, `SERVICE`, `TABLEDATA`, `NOTICES`, `INTEGRITY`, `ANALYTICS` and `SESSION` with a session id are `ERROR NOTFRONTEND` over the WebSocket.

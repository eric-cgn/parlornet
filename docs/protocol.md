# ParlorNet client protocol

Any machine that can open a byte stream and parse a line can play. The protocol carries typed game state and moves. It has no generic board and no lowest-common-denominator display. Clients are written against game types (below). Terminals reach games through the telnet server extension, which knows each type and renders it for a character screen. That extension is not part of the protocol (adapters.md).

[pnp.md](pnp.md) is a guide for people writing their own frontend, with sample sessions recorded from a real server for the protocol and for every game.

The server is the only authority. It rolls every die, deals every tile, keeps every hidden thing and accepts or refuses every move. A client may check a move locally for convenience but never decides. What clients and server extensions must and must not do is in [design/trust.md](design/trust.md).

## Framing

- Messages are 7-bit ASCII, one per line. On the public port every line, both ways, ends with the line ending the client chose when it connected: CR LF, CR, LF CR or LF (Connecting, below). On the extension channel lines end with CR LF.
- A line is at most 127 characters, TABs included. The line ending does not count. A buffer of 128 bytes therefore holds a line and its terminating zero, and a one-byte length or index covers it. Servers never send a longer line. A longer line from a client is `ERROR TOOLONG`, and the connection is closed. A TAB counts as one character.
- The longest requests fit the line, and only the longest possible `SERVICE` does not. A `SIGNIN` with a name of 12 characters, `caps=tsyim`, a `key=` of 22 characters and a `password=` of 28 characters is 95 characters. An `EVENTS` line with a table and an event number of 6 digits each, `flags=` with 8 characters and `wait=30` is 44 characters long without the `kinds=` list, so a list of up to 77 characters fits. The list of twelve kinds that a board reader asks for, `JOIN,CLIENT,START,STEP,JUMP,UNDO,NEXT,DRAW,REJECT,CHAT,UNINVITE,END`, makes a line of 116 characters. `PREFS SET` with a key of 12 and a value of 56 characters is 79 characters, and `TABLEDATA SET` with a table of 6 digits, a key of 8 and a value of 56 characters is 86. `SERVICE` with a key of 12 characters, a port of 5 digits, a name of 48 and a description of 56 is 132 characters and does not fit. Every service the extensions declare fits, with the longest line at 113 characters, so an extension sends the description in the same request. One that does not fit sends `SERVICE key port name` and then the description in a request of its own (Services, below).
- A line is fields separated by TAB (below). The first field of a line a client sends is a request. The first field of a line the server sends is a message type, such as `OK`, `ERROR` or `TABLE`.
- Names and ids are `[A-Za-z0-9_-]`, at most 12 characters. Session ids and sign-in keys are 22 characters of `[A-Za-z0-9_-]`.
- Request names are case-insensitive, and clients send them in upper case.
- There is no TLS, compression or binary data. TLS and tunnels are a transport matter.

### Writing a line

Every line in both directions, on both listeners and on the WebSocket, is fields separated by one TAB (byte 0x09). The code blocks of this page show a TAB as `^I`, because the docs site is ASCII only. The `^I` stands for the one byte 0x09, and it is not typed as two characters. Everywhere else on this page, in tables and in running text, the fields of a line are written with a space between them. Each such space is a TAB on the wire.

1. **The only separator is a TAB.** A client can cut any line on TAB and know the cut is right. There is no quoting and no escape. This holds for requests, replies, event lines, the lines of a `BOARD` body, the game's own event texts, and the words of a move.
2. **A field may hold spaces, commas and `=`.** It never holds a TAB. A chat line, a report reason, a name with spaces and a password are each one field. An `INFO` or `TEXT` line is one field of text, kept as sent, with the leading spaces an ASCII layout needs.
3. **An empty field means not given.** A client leaves an optional field in the middle empty to skip it, so its two TABs stand next to each other. A trailing empty field is the same as no field.
4. **Some structures stay inside one field.** These are a comma list (the seats of a table, `caps=`, `kinds=`, `fields=`), `name=value`, a range `a..b` in an `EVENT` line, `type/ver` and an id. A client may treat such a field as one string and look inside it only when it wants to.
5. **A request has the fields its message type needs.** Too few or too many is `ERROR SYNTAX`. A reply may carry more fields than a client knows, and the client ignores the extra ones.
6. **A request holds only printable ASCII (0x20 to 0x7E) and TAB.** Any other byte is `ERROR SYNTAX`. A stray TAB in a field is an extra field.
7. **External text has each TAB turned into four spaces when it is first taken in.** External text is any text that did not start as a protocol field. That includes the operator's site files, a line a person typed, text read from an old program's own protocol and text from a plugin. The server does the conversion for what it reads, and a client does it for what a person types into it. The field's own cleaning follows. No sender is meant to put a TAB in text, so this rule only keeps a stray TAB from breaking a line.
8. **The options of a request are fields of the form `name=value`.** They follow the fields that are not options. The field is split at the first `=` only, so a value may hold more `=` signs and spaces. The name is lower-case letters and digits. A list in a value is separated by commas with no spaces. An option the request does not know is `ERROR BADOPT`, which names the option and never repeats its value. An option given twice is `ERROR SYNTAX`. `NEW` takes any option name of letters and digits, at most six options, with a name and a value of at most 12 characters each.
9. **`MOVE`, `UNDO`, `END` and `RESIGN` take their options in one field that starts with `@`,** the read word `@n/kinds/flags` (Events, below). The words of a move come after it, each as a field, and a game's token could look like `name=value`.
10. **A line is at most 127 characters.**

| Option | Taken by | Value |
|---|---|---|
| `caps` | `SIGNIN`, `REGISTER` | up to five letters, one for each kind of sign-in step the client can show: `t` text, `s` secret, `y` yes or no, `i` info, `m` more |
| `key` | `SIGNIN` | a sign-in key, 1 to 22 of `[A-Za-z0-9_-]` |
| `password` | `SIGNIN` | a password, 1 to 28 printable characters |
| `tag` | `LIST`, `INVITATIONS`, `WHO` | a number from 0 to 65535 |
| `wait` | `LIST`, `INVITATIONS`, `WHO`, `EVENTS` | seconds, from 1 to 30 |
| `rows` | `LIST`, `INVITATIONS`, `WHO` | a number from 1 to `lists.max` (20 by default) |
| `fields` | `LIST` | the column names of a `TABLE` line, separated by commas |
| `game`, `player`, `table` | `LIST` | a game type, a player's name, a table's number |
| `prefix`, `count` | `WHO` | the start of a name, and `1` |
| `game` | `TOP` | a game type |
| `kinds`, `flags` | `EVENTS` | a list of event kinds, and the flag letters |
| `kind`, `gateway`, `caller`, `dialed`, `modulation`, `rate`, `up` | `SOURCE` | text, or a number for `up` |

## Connecting (public port)

On the public port (6501) the client speaks first. Its first line is the protocol's name and version, `PARLORNET/1`, and the byte or two after the `1` set the connection's line ending:

| After `PARLORNET/1` the client sends | Line ending |
|---|---|
| CR, then LF within 250 ms | CR LF |
| CR, and no LF within 250 ms | CR |
| LF, then CR within 250 ms | LF CR |
| LF, and no CR within 250 ms | LF |

- The opening is matched in any case (`parlornet/1` works too).
- Up to 10 bytes of anything may come before `PARLORNET/1` and are ignored. That covers a stray Return, line noise, or what a modem or a shell leaves behind.
- The server sends nothing until the opening comes. Then it sends the greeting, and from then on it ends every line it sends with the connection's ending.
- The client has 20 seconds from connecting to send the opening.
- If the opening does not come, the server sends one error line, ending CR LF since no ending is set, and closes the connection. A different version (`PARLORNET/2`) is `ERROR VERSION wrong version`. Anything else is `ERROR PROTOCOL wrong protocol`. That covers more than 10 bytes before `PARLORNET/1`, bytes that cannot become it (an HTTP request or telnet negotiation, say), a byte after the `1` that is not CR or LF, and no opening within the 20 seconds. Each line goes on with `; see ` and the address of this page on the operator's docs site (`site.docs_url`) when it is set and the line still fits 127 characters, for example `ERROR^IPROTOCOL^Iwrong protocol; see http://docs.parlornet.org/docs/protocol.html`.
- A client should send a two-byte ending in one write, so the second byte is not late.
- After that, each line the client sends must end with exactly that ending. A CR or LF that is not part of the connection's ending ends a line that is refused with `ERROR NEWLINE lines end with E here` (`E` is `CR LF`, `CR`, `LF CR` or `LF`) and not carried out. The connection stays open. An empty line with the right ending is ignored.
- No other bytes are treated specially. Telnet negotiation (IAC) is not understood on this port. The telnet extension has its own port, 6502.
- A server that is full sends `ERROR BUSY server is full` (ending CR LF) at once on connecting and closes the connection.
- The extension channel does not use these rules. There the server sends the greeting as soon as the TLS handshake is done, and lines end with CR LF.
- A dial-in gateway may put a PROXY header before the opening (Dial-in gateways, below). A call that comes through the dial-in extension on 6521 starts the same way, within that extension's window of 15 seconds.

## Dial-in gateways (PROXY)

A dial-in gateway answers calls from modems and carries each call as a TCP connection to the dial-in extension, on port 6521 (adapters.md, Dial-in extension). Dial-in access supports both telnet and the machine-specific ParlorNet clients, such as the Commodore 64 and the Apple IIe. The operator lists the gateways' addresses or networks in the setting `dialin.gateways` (`PARLOR_DIALIN_GATEWAYS`), separated by commas, the same way the web's proxies are listed in `web.proxies`. Without the setting, no connection comes from a gateway. The operator lists the gateways only. The dial-in extension's own address is not listed.

A gateway may send a header of the PROXY protocol, version 2, before anything else on the connection. This is the binary header that the HAProxy project describes in its `proxy-protocol.txt`. It has a 12-byte signature, a byte with the version and the command, a byte with the address family, a 16-bit length, the addresses and then TLVs. The server reads these TLVs and passes over any others:

| Type | What it holds |
|---|---|
| `0xE0` | the caller ID, as text |
| `0xE1` | the number the caller dialed |
| `0xE2` | the modulation, such as `V.34` |
| `0xE3` | the rate |
| `0xE4` | the seconds the call had already been up when the gateway connected, as a 32-bit big-endian number |
| `0xE5` | the token of a dial-in check (below), as text, which only the dial-in extension sends |

The client's opening comes after the header as usual. With the PROXY command, the connection carries a call and is in the dial-in class (Time allowance, below). When the header names a source address, the per-address limits count that address. Otherwise they count the gateway's. With the LOCAL command the connection is the gateway's own, a health check for example, and it is in the default class. The server keeps the text TLVs with the connection in memory only. It never stores or logs them.

The public port takes a PROXY header from two kinds of address.

- **A listed gateway.** The header is taken as it is.
- **Any other address, with a valid token.** The dial-in extension passes a native call to the public port with a PROXY header of its own, which names the caller's address as its source. It puts the token of a check it made (below) into the `0xE5` TLV. The token works once, within 60 seconds, and only for the address that the check named. A header without a valid token from an address that is not listed is a protocol error. So a program that merely runs on a listed address cannot claim the dial-in class.

A header that is cut short, has more than 512 bytes after its first 16, or is not well formed is a protocol error as well. Either way the server sends `ERROR PROTOCOL wrong protocol`, as for any other bad opening, and closes the connection. A listed gateway may also connect without a header, and then the connection is in the default class.

A header sent to the public port counts toward the 20 seconds the client has for its opening, and only ParlorNet clients work there.

### The window on the dial-in port

On the dial-in port the program that called decides where the call goes, since the gateway knows nothing of ParlorNet.

- The window is 15 seconds, counted from when the gateway connects. During it the server sends nothing and echoes nothing.
- The PROXY header comes first, at once. A header from an address that is not listed, or one that is not well formed, is refused as soon as it has come, with the line above.
- The first CR or LF after the header decides. When the line before it is `PARLORNET/1`, with at most 10 bytes of anything before it, the call goes to the native protocol at once. From then on it follows the rules of Connecting, above, and nothing the client sent is lost.
- Any other line goes to telnet at once, and so does an empty one. A caller who presses Enter sees the title page right away.
- When no CR or LF comes within the window, the call goes to telnet when the window ends. Bytes before the first CR or LF do not end the window early, since the modems may still be settling.
- Once the call has gone one way, it never switches back. When it goes to telnet, the bytes of the line that decided are dropped, and every byte after that line reaches telnet.
- Telnet on the dial-in port sends plain text at 80 columns and no telnet commands, and it echoes what the caller types. It opens with the title page, then the message of the day and the login. It has the dial-in class's limits, and it shows the notices and the reason for `ERROR LIMIT` on the screen before it hangs up.

A ParlorNet client should send its opening the moment the modems connect. A client that waits for something from the server first will not get it, and the call goes to telnet.

### `SOURCE`: the dial-in extension and the core

The dial-in extension tells the core what each call is with `SOURCE` on the extension channel, before sign-in. `SOURCE addr` is also the way any server extension says which client address a connection serves. The core takes the dial-in forms from the extension whose key is named `dialin` and from no other, and any other connection gets `ERROR NOTFRONTEND`. The core checks every gateway address against `dialin.gateways` itself.

```
C> SOURCE^I203.0.113.50^Ikind=dialin^Igateway=198.51.100.7^Iup=12
S< OK
C> SOURCE^I203.0.113.50^Icaller=5550100^Idialed=5550199
S< OK
```

- `SOURCE addr` says that the connection serves a client at `addr`, for the per-address limits on sign-up and mail (docs/accounts.md). Any server extension may send it. On the public port it is `ERROR NOTFRONTEND`, since the connection's own address is used there.
- `SOURCE addr kind=dialin gateway=G up=secs` says that the connection carries a call from the gateway at `G` (the address that the call's connection to the extension came from), up for `secs` seconds. The core checks `G` against `dialin.gateways`, and a gateway that is not listed is `ERROR GATEWAY`. Without `gateway=`, `G` is `addr`. The connection is then in the dial-in class with its time allowance, and the core charges those seconds to the pool. `addr` is the address that the per-address limits count. That is the caller's address when the header names one, else the gateway's. A telnet call uses this form. On a connection that carries a call already it is `ERROR STATE`.
- `SOURCE addr kind=dialin gateway=G` with no `up=` is a check only. It answers `OK token` when `G` is a listed gateway, and `ERROR GATEWAY` when it is not. The extension asks it as soon as a PROXY header has come. For a call that goes native, the extension writes the token into the `0xE5` TLV of the header it sends to the public port (above).
- `SOURCE addr caller=... dialed=... modulation=... rate=...` gives the call's details after `kind=dialin` was sent. The options may also stand in the first line when it fits. The core keeps them in memory only, as it keeps the header's. A value is one field and may hold spaces. It is cut to 64 printable characters. Without `kind=dialin` first, this form is `ERROR STATE`.
- `kind` has no value but `dialin` (`ERROR SYNTAX` otherwise). A `SOURCE` after sign-in has begun is `ERROR STATE`.

On the extension channel the time allowance's notices come in front of the reply to the next `TIME`, not in front of any reply, so that a server extension can tell them from the lines of other replies. The dial-in extension asks `TIME` every 2 seconds. `ERROR LIMIT` comes as on the public port, by itself, and the connection closes.

## Greeting

After the client's opening (public port), or straight after the TLS handshake (extension channel), the server sends one line: `PARLORNET/1 name AUTH=signin SIGNUP=signup CHAT=mode [LABEL=label]`. The fields are separated by TAB like any other line.

- `name` is the server's short name.
- `signin` is the sign-in method, `none` or `password`. parlornet.org sends `AUTH=password SIGNUP=email`.
- `signup` is the sign-up method, `none`, `password` or `email`.
- `mode` is what players may say, `open`, `preset` or `off` (Chat modes, below).
- `label`, when the operator set one, is the printable name of the credential. A long label is shortened or left out so the line fits 127 characters. `CHAT=` comes before it and is left out only when even it does not fit. A client that needs the mode then asks `CHATMODE`.

A client checks the first field and the version before anything else, and signs in as the server asks (Signing in, below, and docs/accounts.md).

## Two listeners

- **The public port** (6501) speaks plain text, for any client. The client sends `PARLORNET/1` first, whose line ending sets the connection's (Connecting, above). Sign-in is with the method's credential only, and the sign-in lasts as long as the connection. `SESSION` is refused (`ERROR NOTFRONTEND`).
- **The extension channel** (6590, loopback in the container) is the same protocol inside TLS 1.3 with a pre-shared key per server extension (docs/security-design.md). Only enrolled server extensions (web, telnet, IOS and the others) connect. After sign-in the reply carries a session id, which `SESSION` resumes on another connection of the same server extension.

## WebSocket (the modern client)

A browser cannot open a TCP connection, so the Play extension (adapters/playserver.py) carries PARLORNET/1 over a WebSocket (RFC 6455) at `/play/ws` on its own port (6513), for ParlorNet Play (docs/modern-client.md) and any other program that can only speak WebSocket. It is usually reached through a reverse proxy that terminates TLS, as `wss://` the parlor's name `/play/ws`. Behind each WebSocket is one connection of the Play extension to the core's extension channel. The extension relays lines and keeps no rules of its own (adapters/wsbridge.py).

- **Handshake.** `GET /play/ws HTTP/1.1` with `Upgrade: websocket`, `Connection: Upgrade`, `Sec-WebSocket-Version: 13` and a 16-byte `Sec-WebSocket-Key`. The `Origin` header must be this site, or the answer is 403. With the setting `play.public_url`, that URL's origin (such as `https://parlornet.org`) is the one that counts. Without it, the origin is `http://` or `https://` with the same host and port as `Host`. So a page of another site cannot open it, even with the visitor's cookie. Another version is 426, a malformed handshake 400. A client may offer the subprotocol `parlornet1`, and gets it back.
- **Framing.** Each text message from the client is one request line, without a line ending, in printable ASCII with TAB between the fields, at most 127 characters. Each line the server sends is one text message. A longer line is answered `ERROR TOOLONG lines are 127 characters at most` and the WebSocket is closed (1009). The client's frames must be masked (else 1002). Binary frames close it (1003), and so does text that is not printable ASCII (1007) or a frame of more than 255 bytes (1009). A frame length of 126 is followed by two length bytes, as RFC 6455 says, so a line of 127 characters goes in one frame. Fragmented text messages are taken, up to 255 bytes in all, and pings are answered.
- **Greeting.** The server speaks first, with the core's greeting line. There is no opening to send first, since that is the public port's rule.
- **What differs from the extension channel.** The Play extension sends `SOURCE` with the browser's address before anything else, for the per-address limits. That is the peer's address or, from a proxy listed in the setting `play.proxies`, the last address in `X-Forwarded-For` that is not a listed proxy. The extension channel's own requests are refused with `ERROR NOTFRONTEND`. They are `SOURCE`, `SERVICE`, `TABLEDATA`, `NOTICES`, `INTEGRITY`, `ANALYTICS`, and `SESSION` with a session id.
- **Handles and cookies.** A sign-in's reply is `OK -`, as on the public port, and never the session id. Before it comes a data line `HANDLE handle`, a one-time handle (60 seconds) that the page trades for the Play extension's own session cookie, `pnplay` (`Path=/play/`, `HttpOnly`, `SameSite=Strict`, and `Secure` when the public URL is https), by `POST /play/session` with `h=handle`. A POST whose `Origin` is another site is refused. `SESSION` alone resumes the session in that cookie, if the handshake carried one, and answers `OK name` or `ERROR NOSESSION`. Staying signed in (below) works the same way. The reply to `KEY NEW` is `OK -`, with a `HANDLE handle` line before it that `POST /play/session` trades for a second cookie, `pnplaykey`, with the same attributes and a long life, so the key never reaches the page either. When `SESSION` alone finds no session to resume and the handshake carried that cookie, the extension signs in with its key itself and answers `OK name`, with a `HANDLE` line for the new session first, or `ERROR NOKEY` when the key was refused. `POST /play/session` with `out=1` clears both cookies. The web extension's cookie (`pn`) is neither read nor set. `PREFS` uses the namespace Play shares with the 1997 pages (`web`, in Data kept per extension and player, below).
- **Limits and timeouts.** At most 20 WebSockets may be still signing in (4 from one address, IPv6 by its /48, and a fifth closes that address's least active one) and 50 signed in. Past those, the answer is `ERROR BUSY server is full` and a close. A WebSocket that has not signed in after 10 minutes is closed (`ERROR IDLE sign in first`). The server pings every 30 seconds and closes a client silent for 75. The client may send at most 20 frames a second (a burst of 60). The core's own rate limit and idle time (15 minutes without a request) apply as on any connection.
- **Over HTTPS.** A page loaded over HTTPS must use `wss://`. The web extension speaks plain HTTP. A TLS terminator in front of it must pass the upgrade through, and send the `Origin` and `Host` it received.

```
C> (handshake)
S< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
C> SIGNIN^Iann^Ipassword=Correct Horse 42
S< HANDLE^IWq1aT0x7f3VbQ0x5hY2LmA
S< OK^I-
C> LIST
S< TABLE^I4^Ireversi/1^Istandard^I1/2^Iopen^Iann,-^Iturn=86400
S< TAG^I1
S< OK
```

## Client requests

A reply is any number of data lines (`GAME`, `TABLE`, `EVENT` and so on) ending with exactly one line whose first field is `OK`, `ERROR`, `ASK` or `MORE`. A client reads until it sees one of them. `ERROR code text` carries a code and one field of text. The text may start with `wait=N`, the seconds to wait before trying again, for example after a wrong password. `ASK field label [flags]` is the end of a reply during sign-in. `MORE` ends a part of a reply that has more parts (Paged replies, below).

The tables below name each request, its fields (an optional field is in brackets) and its reply. The reply column gives the final line, the data lines before it and the codes of the `ERROR` lines the request can answer, by code only. For example `STATE` stands for `ERROR STATE text`. Every request can also answer `SYNTAX` for a field it cannot read, `BADOPT` for an option it does not know, `RATE` and `NOHELO` (not signed in). Before signing in a connection may send only `SIGNIN`, `REGISTER`, `ANSWER`, `SESSION`, `SOURCE`, `BYE`, `STOP`, `MORE`, `PAGE`, `GET`, `GAMES`, `RULES`, `SERVICES`, `TIME`, `TOP`, `IDENTIFY` and `CHATMODE`. A server extension may also send `SERVICE`, `NOTICES`, `ANALYTICS` and, after `SOURCE`, `REPORT` and `REPORTTEXT`. Every other request before signing in is `NOHELO`.

### Session

| Request | Fields | Reply |
|---|---|---|
| `SIGNIN` | name `[caps=letters]` `[key=key]` `[password=text]` | Signs in (Signing in, below). `OK -` on the public port and `OK sid` on the extension channel, or `ASK` lines to answer with `ANSWER`. `NOPLAYER`, `WRONG`, `LOCKED`, `BUSY`, `NOKEY`, `SUSPENDED`, `STATE`, `CANNOT`, `NEWPASS`, `AGREE`. |
| `REGISTER` | name `[caps=letters]` | Signs up. The same replies, with `NAMEINUSE`, `RESERVED`, `NAMERULE`, `REFUSED`, `CANCELLED`, `PAUSED`, `NOMAIL`. `key=` and `password=` are `BADOPT`. |
| `ANSWER` | field `[value]` | Answers an `ASK`. `OK`, a further `ASK` or an `ERROR` as for `SIGNIN`. The value is one field as typed, and at most 64 characters of it are used. `STATE` when nothing was asked. |
| `SESSION` | sid | Extension channel only. Resumes a session this server extension was issued. `OK name`. `NOSESSION`, `NOTFRONTEND`, `RATE` (three failures on this connection), `STATE`. |
| `SOURCE` | address `[kind=]` `[gateway=]` `[caller=]` `[dialed=]` `[modulation=]` `[rate=]` `[up=]` | Extension channel only, before sign-in. `OK`, or `OK token` for the check (Dial-in gateways, above). `NOTFRONTEND`, `GATEWAY`, `STATE`. |
| `IDENTIFY` | `[PROGRAM or MACHINE [text]]` | Says what program and machine the client is (Clients and machines, below). `OK`. `IDENTIFY` alone lists what the connection said, as `IDENTIFY PROGRAM text` and `IDENTIFY MACHINE text` lines, then `OK`. |
| `SIGNOUT` | `[all]` | Ends this session, or with `all` every session of the player, live connections included. `OK n`, the number ended. A connection whose session was ended elsewhere gets `SIGNEDOUT` once. |
| `PASSWORD` | none | Sign-in `password` only. The server asks for the current password, a new one and the new one again with `ASK`, then answers `OK`. The player's other sessions end. |
| `KEY` | `NEW [label]`, `LIST` or `DELETE [n or all]` | Sign-in keys (Staying signed in, below). `OK key`, `KEY` lines then `OK count`, or `OK count`. `STATE`, `LIMIT`, `NOAUTH`, `NOKEY`. |
| `BYE` | none | `OK`, and the connection closes. |
| `STOP` | none | Cancels a wait or a long reply that is outstanding (Cancelling, below). `OK`. It is valid at any time and never an error. |
| `PAGE` | bytes | Public port only. Sets the size of the parts of a reply. `OK`. `NOTPUBLIC` on the extension channel. |
| `MORE` | none | Asks for the next part of a cut reply. `STATE` when none waits. |

### Reads

| Request | Fields | Reply |
|---|---|---|
| `GET` | name | A named text, `motd` or `terms`, as `TEXT text` lines of at most 73 characters of text (`TEXT` alone for a blank line), then `OK`. Just `OK` when the server has no such text. `SYNTAX` for any other name. |
| `GAMES` | none | `GAME type/ver rules name min max flags` for each game and ruleset, then `OK`. |
| `RULES` | type rules | `RULE` and the fields of each static data line, then `OK`. `NOGAME`, `NORULES`. |
| `SERVICES` | none | `SERVICE key port name [description]` lines, then `OK`. |
| `TIME` | none | `TIME secs now left=rem call=rem month=rem`, then `OK`. |
| `TOP` | `[n]` `[game=type]` | `RANK rank name points wins draws losses resigns` lines, then `OK count`. `NOGAME`, `NOSCORES`. |
| `LIST` | `[open or playing]` `[mine]` `[clients]` `[all]` `[game=]` `[player=]` `[table=]` `[tag=]` `[wait=]` `[rows=]` `[fields=]` | `TABLE` lines, `TAG n`, then `OK` or `MORE n`. `OK =` for no change. `NOTFRONTEND` for `all` on the public port. |
| `INVITATIONS` | `[tag=]` `[wait=]` `[rows=]` | `INVITATION table type/ver rules from status [seat=n]` lines, `TAG n`, then `OK` or `MORE n`. |
| `WHO` | `[prefix=]` `[count=1]` `[tag=]` `[wait=]` `[rows=]` | `PLAYER name idle=secs [bot]` lines, `TAG n`, then `OK` or `MORE n`. With `count=1`, only `OK n`. |
| `EVENTS` | table n `[kinds=]` `[flags=]` `[wait=secs]` | `EVENT` lines and their bodies, then `OK seq`. `NOTABLE`, `NOTAT`, `RANGE`, `PRIVATE`. |
| `PROFILE` | `[name]` | `PROFILE field value` lines, then `OK`. `NOPLAYER`. |
| `PREFS` | `GET key` or `LIST` | `PREF key value` lines, then `OK`. |
| `FEED` | `[n [name]]` | `EVENT` lines of kind `TURN` with their bodies, newest first, then `OK count`. |

### Play

| Request | Fields | Reply |
|---|---|---|
| `NEW` | type rules `[name=value ...]` | Creates a table. `OK table`. `NOGAME`, `NORULES`, `FULL`, `LIMIT`, `BADOPT`. The creator is not seated by it. |
| `JOIN` | table `[seat]` | Sits down. `OK seat`. `NOTABLE`, `CLOSED`, `STATE`, `PRIVATE`, `TAKEN`, `LIMIT`, `BADOPT`. |
| `LEAVE` | table | Stands up from an open table, or stops watching. `OK`. |
| `WATCH` | table | Watches a table. `OK`. `NOTABLE`, `PRIVATE`, `FULL`. |
| `INVITE` | table name `[seat]` | Invites a player. `OK` or `OK offline`. `NOTSEATED`, `CLOSED`, `NOPLAYER`, `STATE`, `TAKEN`, `LIMIT`. |
| `UNINVITE` | table name | Withdraws an invitation, or declines one. `OK`. `NOTSEATED`, `NOINVITE`. |
| `MOVE` | table `[@read]` token ... | Plays a move or one step of a turn. `OK`, `OK more` or `OK done`. With a read word, the events after `n` come first and the final line ends with `seq`. `NOTSEATED`, `NOGAME`, `STATE`, `ILLEGAL`, `RANGE`. |
| `CHECK` | table token ... | Checks a move without playing it. `OK [info]`. `NOTSEATED`, `NOGAME`, `STATE`, `ILLEGAL`. |
| `UNDO` | table `[@read]` | Undoes the last step of a staged turn. As `MOVE`, and `NOSTAGE` for a game without staged turns. |
| `END` | table `[@read]` | Commits a staged turn. As `UNDO`. |
| `RESIGN` | table `[@read]` | Resigns. `OK`, or with a read word the events then `OK seq`. `NOTSEATED`, `NOGAME`, `STATE`. |
| `CHAT` | table text | Says something at a table. `OK`. `NOTAT`, `MUTED`, `CHATOFF`, `PRESET`. |
| `CHAT` | `-` text | Asks whether a line is allowed in a chat that an extension carries itself. `OK text` with the text to show, or the `ERROR` that says why not. Nothing is said or kept. |
| `CHATMODE` | none | `CHATMODE MODE mode`, in preset mode `CHATMODE n text` for each phrase, then `OK n`. |
| `COMMAND` | `[table]` `[YES]` /line | Runs a slash command line (Commands, below). `INFO` lines, then `OK`, or a `DIALOG` first. `NOTABLE`, `NOTAT`. |
| `ACTIVITY` | none | Tells the server the player did something. `OK`. |
| `REPORT` | table `[name]` `[text]` `[illegal]` | Reports a player or a problem (Reports and ignoring, below). `OK`. `LIMIT`, `NOTAT`, `NOTABLE`, `NOPLAYER`. |
| `REPORTTEXT` | text | One more line of the reason for the next `REPORT`. `OK`. `LIMIT`. |
| `IGNORE` | `ADD name`, `DELETE name` or `LIST` | `OK name`, `OK`, or `IGNORE name` lines then `OK n`. `NOPLAYER`, `SELF`, `STATE`, `LIMIT`, `NOIGNORE`. |
| `PROFILE` | `SET key value` | Changes one of the player's own fields (Profiles and Privacy options, below). `OK`. `BADKEY`, `BADVALUE`, `REFUSED`. |
| `PREFS` | `SET key value` or `DELETE key` | Keeps or forgets a little data (below). `OK`. `BADKEY`, `BADVALUE`, `LIMIT`. |

### Extension channel only

These requests are `ERROR NOTFRONTEND` on the public port and on the WebSocket. `SOURCE` and `SESSION` are in the table of the session requests above.

| Request | Fields | Reply |
|---|---|---|
| `SERVICE` | key port name `[description]` | Declares a service on a port (Services, below). `OK`. `SYNTAX`, `NOPROTO`, `LIMIT`. |
| `NOTICES` | `[n [secs]]` | `NOTICES FORGET` lines for the Play extension (Deleted accounts, below), `NOTICE` lines, then `OK seq` (Notices, below). |
| `TABLEDATA` | `LIST table`, `SET table key value` or `DELETE table key` | `TABLEDATA key value` lines then `OK`, or `OK` (Data kept with a table, below). `NOTABLE`, `PRIVATE`, `BADKEY`, `BADVALUE`, `LIMIT`. |
| `INTEGRITY` | table `false` text | Marks a table `integrity=false`. `OK`. `NOTABLE`, `NOTSEATED`, `STATE`, `BADVALUE`. |
| `ANALYTICS` | `bytes`, `GET [most]` or `STAT bytes` | Analytics events (below). `OK accepted refused`, or `ANALYTICS json` lines then `OK count dropped`, or `OK since want`. |

## Signing in

A client signs in with one request, `SIGNIN name`, and `REGISTER name` signs up. Neither asks whether a name exists. `SIGNIN` of a name with no account is `ERROR NOPLAYER` and nothing is made. A client that does not know whether a name is taken sends `SIGNIN` first and sends `REGISTER` after `NOPLAYER`. The server may answer with `INFO` lines and an `ASK`, which the client answers with `ANSWER field value`, or with `OK`.

```
C> SIGNIN^Iann
S< ERROR^INOPLAYER^Ino account named ann here
C> REGISTER^Iann
S< INFO^INew account ann: choose a password.
S< INFO^IA password needs at least 8 characters (at most 28) and at least three of
S< INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
S< ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
C> ANSWER^Ipassword^ICorrect Horse 42
S< ASK^Iconfirm^IType it again^Isecret^Icred^Inew
C> ANSWER^Iconfirm^ICorrect Horse 42
S< OK^I-
```

**The options of `SIGNIN`.**

- `caps=` is the step kinds the client can show, as letters: `t` text, `s` secret, `y` yes or no, `i` info and `m` more. A client that never sends it can show the first four. A step that needs a kind the client lacks is refused with `ERROR CANNOT`, and the agreement question, which needs `t` and `i`, with `ERROR AGREE`. The letter `m` says that the client reads a long text a part at a time. It makes the agreement question offer the answer `show` to a server extension, which cannot send `PAGE` (The agreement step, below). `REGISTER` takes `caps=` too.
- `key=` carries a sign-in key (Staying signed in, below). The reply is `OK` when the key is taken and `ERROR NOKEY` when it is refused. Nothing is asked. After a refusal the client sends `SIGNIN name` again and the sign-in goes on with `ASK` and `ANSWER`. `ANSWER key` is `ERROR SYNTAX`.
- `password=` answers the credential question up front. The reply is `OK` when it signs in. When it is refused, the reply is the `ERROR` that a wrong answer gives (`WRONG`, `LOCKED` and the others), and the client may go on with `ASK` and `ANSWER`. It may hold spaces and `=` signs, and it may stand anywhere among the options.
- With both, the server tries the key first and uses the password only when the key is refused.
- Under sign-in `none` a key or a password has nothing to answer, and the server ignores both.
- A key or a password is never logged, never stored and never echoed.

`REGISTER` takes `caps=` only. With `key=` or `password=` it is `ERROR BADOPT`.

**What a sign-in answers.** On a successful sign-in the final line is `OK -` on the public port. On the extension channel it is `OK sid`, the session id. That is a handle for the server extension, never a credential, and never shown to the player.

**Rules and limits.**

- Wrong answers lock the name (`ERROR LOCKED wait=N text`). A name that is not signed in already is refused at once with `ERROR BUSY wait=60 the server is full (200 players), try again later` when as many players are signed in as the server allows (`players.online_max`, 200, bots not counted).
- `SIGNIN` of a name with no account counts against the client address as a sign-up does (20 in 10 minutes, then `ERROR BUSY wait=N text`).
- `REGISTER` follows the sign-up method's steps for a new name. Under sign-up `email` it goes straight to the address. A name that has an account is `ERROR NAMEINUSE`. A reserved word is `ERROR RESERVED`. That covers `new`, `guest`, `parlornet`, `unknown` (the word that stands for the name of a deleted account), the server's name and staff titles such as `admin` (docs/accounts.md). A new name must have at least one letter and have `-` and `_` only between letters or digits (`ERROR NAMERULE`). The bot's names (`bot`, `bot1` to `bot3`, docs/bot.md) are `ERROR RESERVED` for every connection but the bot's own.
- Under sign-up `email` the address step makes a pending account and mails it a temporary password, and the dialog goes on with a question for it (docs/accounts.md). While as many pending accounts as the server allows are waiting, a new sign-up is refused at once with `ERROR BUSY wait=N text`. A pending account holds its name, so a sign-up for it is `ERROR NAMEINUSE` (docs/accounts.md, Sign-up limits).
- A password has 8 to 28 printable characters, with spaces allowed inside and not at either end (docs/accounts.md).
- `ASK field label [flags]` has the flags `secret` (do not echo), `yn` (a yes or no question, answered `y` or `n`), `cred` (it asks for the account's credential, or a password being chosen at sign-up) and `new` (a new password is being chosen). The label is one field and keeps its spaces. A sign-up may end with the agreement question (below). After a right temporary password the server asks for a new password (`new`, not `cred`) before signing in. A client that said with `caps=` that it cannot show that step gets `ERROR NEWPASS Sign in on the web or by telnet first to choose your password.`
- Before an `ASK`, the reply may carry `INFO text` lines to show to the player.

## Commands (`COMMAND`)

Every frontend has a command line, where a player types a command after a slash, such as `/who` or `/invite bot`, or a move, such as `/d3`. `COMMAND` runs that line on the server. Every frontend then has the same commands with the same words, and a small machine such as the Apple IIe or the Commodore 64 needs no code of its own for each command ([design.md](design.md), What the server provides). The commands are the shared ones of [chat-commands.md](chat-commands.md), with the same names, arguments and words. The core and the chat consoles of the server extensions run them from one implementation (parlord/commands.py).

**The request.** `COMMAND [table] /line` sends `line` as the player typed it, from its slash on. `table` is the table it was typed at, where the player sits or watches. A table where the player does neither is `ERROR NOTAT`. Without a table the command runs as in the lobby. The request is one line like any other, at most 127 characters. A frontend's command line of up to 100 characters fits with any table number and the confirmed form. A line without a slash is `ERROR SYNTAX`.

**The reply.** The reply is `INFO text` lines, then `OK`. Each `INFO` line is a line to show as it is, in plain sentences written for the player. A line is at most 73 characters of text, and longer text is wrapped at spaces. A frontend with a narrower screen wraps the lines again at spaces. An empty line is `INFO` alone. A command with nothing to say answers `OK` alone, such as a typed move that was played or a line said with `/say`. What a command changes at a table reaches the client as events, which the client reads with `EVENTS` from its own number, exactly as when the client sends the requests itself. A command that is refused says why in a sentence like any other, such as "You can't play a1. That square flips nothing." `ERROR` is only for a request the server can't take. Those are `SYNTAX`, `NOTABLE`, `NOTAT`, `RATE` and `NOHELO`.

**Confirmations.** Resigning, passing, ending a Rummy Tile turn that won't count and signing out ask first, in a dialog ([design.md](design.md), Dialogs). The reply to such a command is `DIALOG kind [table]`, then the dialog's words as `INFO` lines, then `OK`, and nothing has been done yet. The client opens its confirmation dialog with those words and the buttons Yes and No, starting on No. Yes sends the confirmed form, `COMMAND [table] YES /kind`, with the table and the kind from the `DIALOG` line. No and Esc send nothing. The kinds are `resign`, `pass`, `end` and `quit`. The command line can't send the confirmed form, because what it sends starts with the slash, and a `yes` typed after a command confirms nothing. So a word typed out of habit never ends a game.

| `DIALOG` line | The dialog's words | Yes sends |
|---|---|---|
| `DIALOG resign 12` | "Resign this game? ann wins. Leaving the table never resigns." At a table of more than two players, "ann wins." is "The others play on." | `COMMAND 12 YES /resign` |
| `DIALOG pass 12` | "Pass your turn? You play nothing this turn." | `COMMAND 12 YES /pass` |
| `DIALOG end 12` | "End your turn? The table doesn't count yet, so your tiles go back and you take a tile." | `COMMAND 12 YES /end` |
| `DIALOG quit` | "Sign out? Your games go on without you." | `COMMAND YES /quit` |

A confirmed `/quit` ends the player's session on this connection, as `SIGNOUT` does, and the client goes back to signing in.

**Offers stay in their dialogs.** No command answers an offer. A double, a draw offer, an offer to resign and an invitation are each answered in their own dialog, which sends the request itself. The game's answer goes with `MOVE` (Backgammon's `take` and `drop`, for example), and an invitation with `JOIN` or `UNINVITE`. `/accept` and `/decline` answer "An invitation or an offer is answered in its own dialog, not from the command line.", and the game refuses a typed `/take`, `/drop` or `/reject` at a table the same way. Making an offer is a command like any other, such as `/double` or `/draw`.

**The commands.** These are `/list`, `/resign [table]`, `/invite NAME [game]`, `/uninvite NAME`, `/open [game]`, `/join TABLE` or `/join NAME`, `/close`, `/who [NAME]`, `/tables NAME`, `/top`, `/score [NAME]`, `/privacy [invites known|anyone | stats hidden|shown | mail on|off]` (`mail` only while the server mails invitations), `/say TEXT`, `/phrases`, `/report [NAME] [TEXT]`, `/ignore NAME`, `/unignore NAME`, `/ignored`, `/motd`, `/terms`, `/time`, `/quit` (also `/bye`) and `/help`. [chat-commands.md](chat-commands.md) says what each does. The table the line was typed at changes a few of them.

- At the open table where the player waits, `/invite NAME` invites NAME there, and `/invite bot` invites the bot, which sits down in a few seconds. `/uninvite NAME` withdraws an invitation, and `/close` closes the table.
- `/open` and `/invite` make a table of the game named, as in `/open reversi` or `/invite ann checkers`, or else of the game at the table the line was typed at. In the lobby a game must be named, by its type or by its name without spaces.
- `/say TEXT` says a line at the table, as `CHAT` does, and keeps 56 characters. `/report` runs `REPORT` (with `REPORTTEXT` for a long text), and `/ignore`, `/unignore` and `/ignored` run `IGNORE`. At a table, `/report` reports that table. In the lobby it reports the table the player was at most recently. `/resign` resigns the game.
- `/resume` and `/signin` answer "Not available here.", because a frontend shows its games and signs in on its own screens. `/leave`, `/tutorial` and the help pages also belong to the frontend, which never sends them ([design.md](design.md), Commands the client handles itself). `/help` lists the commands.

**Typed moves.** At a table where the player sits, a line that is no command belongs to the game. The game's plugin reads the words ([plugins.md](plugins.md), `typed`), and the server plays them as the player's own `MOVE`, `UNDO` or `END`. The forms are the ones in [design.md](design.md), Each game's actions: `/d3` in Reversi, `/h8` in Five in a Row, `/a1-b1` in Dots and Boxes, `/3` in Mancala, `/fire 45 60` and `/drive left 5` in Cannon Fire, `/13-9`, `/roll`, `/double`, `/undo` and `/end` in Backgammon, `/11-15`, `/15x22` and `/draw` in Checkers, `/h8 across QUIZ`, `/pass`, `/exchange TILES` and `/check h8 across QUIZ` in Grid Words, `/a1 across`, `/random`, `/ready` and `/e5` in Naval Combat, and `/R7-3`, `/end` and `/check` in Rummy Tile. A refused move says why, as in "You can't play a1. That square flips nothing." Before the game starts or once it is over, a typed line says so.

**Limits.** Each request a command sends counts against the connection's rate limit (Rate limits, below), as if the client had sent it, so a command that does a lot, such as `/list` with many games, costs more than one request. Past the limit the reply is `ERROR RATE slow down`. `COMMAND` counts as the player's activity (`WHO`).

```
C> COMMAND^I/open reversi
S< INFO^IYour table 1 is open: anyone can join it. /close closes it.
S< OK
C> COMMAND^I1^I/invite bot
S< INFO^IYou invited the bot to table 1. It will sit down in a few seconds.
S< OK
C> COMMAND^I1^I/resign
S< DIALOG^Iresign^I1
S< INFO^IResign this game? bot wins. Leaving the table never resigns.
S< OK
C> COMMAND^I1^IYES^I/resign
S< INFO^IYou resigned table 1.
S< OK
```

## Paged replies (`PAGE`, `MORE`)

A client with little memory may ask for long replies in parts, so that it never has to hold more than one part at a time. Lines are already at most 127 characters, and a part limits a whole reply the same way. Paging by bytes is a matter of the public port. The extension channel refuses `PAGE`, because the server extensions read whole replies. Play, telnet, the web and GameMaster never send it, so their replies come whole. A list reply is cut by rows on either listener (Lists, tags and waiting, below), and the same `MORE` continues it.

- **Asking for parts.** `PAGE bytes` sets the most bytes the server sends in one part of any reply on this connection. Each line counts with its line ending, so a CR LF line of 127 characters is 129 bytes. Any number from 1 to 65535 is valid, and `PAGE 0` turns paging off. Paging is off until the client sends `PAGE`. The setting lasts until the connection closes or the client sends `PAGE` again, and signing in or out leaves it alone. Any other number is `ERROR SYNTAX`.
- **Parts.** A reply that fits in one part, its final line included, comes whole, exactly as without `PAGE`. When a reply would be longer, the server sends as many whole lines as fit, then a line `MORE`, and waits. The `MORE` line counts toward the part too. A line is never split, and a part holds at least one whole line, so a client that names a very small part still makes progress. A part may end after any line, including inside the body of a `BOARD`.
- **Lists.** A list reply that has more rows than one part ends the part with `MORE n`, where `n` is the number of rows left. A part that `PAGE` cut has just `MORE`, since the server does not count what is left.
- **The next part.** The client sends the request `MORE` for the next part. Each part follows the same rule, and the last part ends with the reply's own final line. That is `OK` or `ERROR`, or `ASK` during sign-in. `MORE` with no reply waiting is `ERROR STATE no reply is waiting for MORE`. A client reads a part until a line whose first field is `OK`, `ERROR`, `ASK` or `MORE`, since no data line starts with any of them.
- **Dropping the rest.** Any other request while a reply waits, `STOP` included, drops the rest of that reply, and the new request is answered as usual. `PAGE` is a request like any other here. A line the server refuses without running it, with `ERROR RATE` or `ERROR NEWLINE`, leaves the rest waiting. `MORE` counts against the rate limit like any other request.
- **Events.** The client keeps its own number for a table, so a reply that was cut or dropped loses nothing. A client that stopped in the middle of an event's body has not read that event, and it asks again with the same number.
- **Requests that change something.** The request took effect when the server ran it, whatever the client reads of the reply. A client that has sent `MOVE` or `JOIN` and gets only the first part can read on with `MORE` to get the final line, or send its next request, which drops the rest. Either way it reads what happened with `EVENTS` from its own number. It never sends the request again. A sign-in or sign-up step ends with the `ASK` line that holds the question, so a client that sends another request instead of `MORE` drops the question. It reads on with `MORE` until it has the `ASK`.
- **The server's own lines.** The time allowance's notices go in front of the next reply, or in front of the next part when the client sends `MORE`, and they count toward that part (Time allowance, below). `ERROR IDLE` and `ERROR LIMIT` close the connection when they are due, also while a reply waits for `MORE`, and the rest of the reply goes with the connection. Waiting for `MORE` is idle time like any other.
- **Replies that may be cut.** Every reply may come in parts. The long ones are `LIST`, above all with `clients`, `EVENTS`, `GAMES`, `GET`, `WHO`, `FEED`, `TOP`, `PROFILE`, `KEY LIST`, a move's reply with a read word, and `COMMAND` with a command that only shows something, such as `/help` or `/list`.

```
C> PAGE^I512
S< OK
C> GAMES
S< GAME^Ibackgammon/1^Istandard^IBackgammon^I2^I2^Istaged
   (eight more GAME lines)
S< GAME^Imancala/1^Ikalah^IMancala^I2^I2^I
S< MORE
C> MORE
S< GAME^Imancala/1^Ioware^IMancala^I2^I2^I
   (four more GAME lines)
S< GAME^Irummytile/1^Istandard^IRummy Tile Classic^I2^I4^Istaged,nomoves,drop
S< OK
```

## Lists, tags and waiting (`LIST`, `INVITATIONS`, `WHO`)

A client on a slow line can ask for a list in small parts, ask for only the columns it shows, and ask whether a list changed. `STOP` and the rule that any further line ends a wait (Cancelling, below) keep such a client able to answer its player.

**`LIST`.** `LIST` lists the tables that are open or playing. Finished tables are not listed. Public tables are listed for everyone, private ones only for their creator and the players seated or invited there.

- The words narrow the list. `open` or `playing` limits it to one status. `mine` lists the player's own tables, which are the ones where the player sits, was invited, or is the creator. The word `clients` adds, after each `TABLE` line, a `CLIENT seat text` line for each seated player who said what they play with (Clients and machines, below), where the asker may see it. The word `all` lists every table in one part, with no `MORE`, for an extension's own bookkeeping, and it is `ERROR NOTFRONTEND` on the public port. Each word may stand once, in any order. Anything else is `ERROR SYNTAX`.
- The options narrow it as well. `game=reversi` or `game=reversi/1` lists one game. `player=name` lists the tables where that player sits (a private one only if the asker sits there too). `table=id` lists that one table.
- The asker's own tables come first, all of them, by number. Then come the others, open ones newest first, then games being played newest first.
- The first part holds the asker's own tables and `lists.max` others (20 by default). With `rows=n` it holds `n` rows instead. Each later part holds `lists.max` rows, or `n` with `rows=n`. Each part but the last ends with `MORE n`, where `n` is the number of rows left, and the client asks for the next part with `MORE`. The line `TAG n` follows the rows of the first part.
- The `TABLE` line is `TABLE id type/ver rules filled/seats status names turn=secs`, then `vis=private` for a private table, `bot=seat,...` for the seats that bots hold (docs/bot.md) and `integrity=false` for a table where the server has given out something it normally keeps (Tables marked integrity=false, below). `names` lists every seat in order, with `-` for an empty one, and `turn` is the table's time for each turn.
- `fields=` chooses the columns of the `TABLE` line, in the order the client wants them: `id`, `game`, `rules`, `fill`, `status`, `names`, `turn`, `vis`, `bot` and `integrity`. A keyed column (`turn`, `vis`, `bot`, `integrity`) is written with its key and is left out when it does not apply. A name the server does not know is `ERROR SYNTAX`.

**`INVITATIONS`.** `INVITATION table type/ver rules from status [seat=n]` for each invitation of the player, where `from` is who invited the player and `seat` the seat held. It takes `tag`, `wait` and `rows`, and has no `fields`.

**`WHO`.** `WHO` lists the players who are online now, as `PLAYER name idle=secs [bot] [hidden]`. The players with the most recent activity come first, with the name breaking a tie. At most `players.online_max` (200) and the bots are listed. A player is online when they are signed in and have been active in the last `presence.idle` seconds (default 1800). Signed in means a live connection on any frontend, or a web session that has not ended. `idle` is the number of seconds since the player's last activity. `bot` marks the bot, which is online while it is connected and always shows `idle=0`. Activity means requests that do something, such as `NEW`, `JOIN`, `MOVE`, `CHAT` and `ACTIVITY`. Requests that only look, such as `LIST`, `EVENTS` and `WHO`, never count (docs/accounts.md, Who is online). A player who chose `appear.offline` (Privacy options, below) is left out for every other player and is not counted in `count=1`. Their own `WHO` lists them, and their row ends in the word `hidden`. A client that builds one list for several players from one connection's `WHO` skips the rows that end in `hidden`.

- `prefix=an` lists the players whose names start with `an`, in any case.
- `count=1` answers only `OK n`, the number of players who match, with no lines and no tag.
- `rows=n`, `tag=` and `wait=` work as for `LIST`.

**A tag for each list query.** `LIST`, `INVITATIONS` and `WHO` take `tag=n`, a number from 0 to 65535. Every list reply carries a line `TAG n` just before its final line (after the rows of the first part, when the reply is cut), so a client that sends no tag gets the list and a number to send next time. A request with a tag is answered with `OK =` when the list is the one the client holds, and with the list and a new `TAG` otherwise. The client treats the number as opaque. It sends back the last one it was given and compares nothing.

```
C> LIST^Iopen
S< TABLE^I4^Ireversi/1^Istandard^I1/2^Iopen^Iann,-^Iturn=86400
S< TABLE^I9^Imancala/1^Ikalah^I1/2^Iopen^Idee,-^Iturn=3600
S< TAG^I1
S< OK
C> LIST^Iopen^Itag=1
S< OK^I=
C> LIST^Iopen^Itag=1
S< TABLE^I4^Ireversi/1^Istandard^I1/2^Iopen^Iann,-^Iturn=86400
S< TABLE^I9^Imancala/1^Ikalah^I1/2^Iopen^Idee,-^Iturn=3600
S< TABLE^I12^Icheckers/1^Iamerican^I1/2^Iopen^Ieve,-^Iturn=86400
S< TAG^I2
S< OK
```

- The server keeps one record for each distinct list query that a session made. The key is the query without its `tag`, `wait` and `rows` options. A session keeps 8 records. A ninth query drops the oldest, and that query starts again as a new one. On the extension channel the records belong to the session, so a web page that opens a connection for each request still finds them.
- A reply is `OK =` only when the record exists, the new list has the same hash as the stored one and the client's tag equals the stored counter. Otherwise the counter goes up by one (it has 16 bits and wraps) and the reply is the list with the new `TAG`. A query that is new, or was dropped, or came after a restart, always gets the list and `TAG 1`.
- The hash is of the filtered reply, so a client that asks for `LIST open game=reversi` hears about Reversi tables only. The hash leaves out what changes with the clock, which is `idle=` in `WHO`.

**Waiting for a change.** `wait=secs` on a tagged request, from 1 to 30, holds the request until its list changes, or until the time is up, or until the client sends another line. In the last two cases the server answers `OK =`, and the client sends the same request again at once. The client keeps no timer. `wait` without a tag is `ERROR SYNTAX`. The server looks at a waiting request again every two seconds.

```
C> LIST^Iopen^Itag=2^Iwait=25
   (25 seconds pass, nothing changes)
S< OK^I=
```

**Rows and fields.** A client with a small screen asks for the rows and columns it shows.

```
C> LIST^Iopen^Irows=3^Ifields=id,game,fill,names
S< TABLE^I4^Ireversi/1^I1/2^Iann,-
S< TABLE^I7^Igridwords/1^I2/4^Ibob,cy,-,-
S< TABLE^I9^Imancala/1^I1/2^Idee,-
S< TAG^I1
S< MORE^I5
```

### Cancelling (`STOP`)

Only a wait and a long reply are cancelled. A request that changes something finishes first.

- While a request that waits is outstanding, any further request line from the client ends the wait early, and the wait answers as if its time had run out. That is `OK seq` for `EVENTS`, `OK =` for a tagged list and `OK seq` for `NOTICES`. Then the new request is answered, in order. The client gets one reply for each request, as always.
- `STOP` is the request for a client that has no next request to send, such as one that leaves a wait because the player pressed a key. Its only reply is `OK`. `STOP` is valid at any time, and with nothing outstanding it is `OK` too.
- A reply that is being sent cannot be taken back. The server finishes the line it has started, and a part that it has begun to write goes out whole. A client therefore sizes `PAGE` to its line, at most about 10 seconds of data in a part.

```
C> EVENTS^I5^I21^Ikinds=BOARD,CHAT^Iwait=30
   (the player presses Esc after 6 seconds)
C> STOP
S< OK^I21
S< OK
```

**Rules for clients.**

- No lobby refresh starts before the last one has finished. A client whose refresh takes longer than the interval starts the next one at once and never lets refreshes pile up.
- A client stays interactive during any request. The player can press a key, and the client can cancel the request.
- With `wait`, the client never counts time itself. It sends the same request again when the server says `OK =`.
- A client sends the tag it was given, and no other number. A client that asks a query for the first time, or after it signed in again, sends no tag.

## Data kept per extension and player (`PREFS`)

Each server extension may keep a little data with a player, such as the telnet extension's movement keys, so a setting follows the player to their next sign-in. The data is kept in namespaces:

- On the extension channel, the namespace is the server extension's key name, the name its TLS 1.3 handshake proved (parlord/frontends.py), never a word of the request. Telnet's data is telnet's, and the web cannot read or change it, nor can any other extension. The one exception is the two web frontends. Play (`play`) keeps its data in the 1997 pages' namespace (`web`), so a player's choices follow them between the two.
- On the public port, the namespace is `native` (stored as `:native`, which no key name can be), one set for the player shared by every client program on that port. Such programs should give their keys a short prefix of their own.
- A request always acts on the player signed in on that connection, in the connection's namespace. There is no way to name another player or another namespace. A server extension reaches a player's data only on a connection signed in as that player, one it signed in or one that resumed (`SESSION`) a session it was issued.
- `PREFS GET key` answers `PREF key value` when the key is set, then `OK`. `PREFS SET key value` keeps a value, and `PREFS DELETE key` removes a key. Both answer `OK` either way. `PREFS LIST` lists every key as `PREF key value` lines, then `OK`.
- A key is 1 to 12 of `[A-Za-z0-9_-]`, in any case (kept in lower case). A value is one field of 1 to 56 printable ASCII characters, and spaces are allowed inside. At most 16 keys and 1024 bytes of keys and values per namespace and player. Past that is `ERROR LIMIT`. The other codes are `BADKEY`, `BADVALUE` and `SYNTAX`.
- The limits are `Limits.pref_*` in parlord/core.py. The longest request, `PREFS SET key value` with a key of 12 and a value of 56 characters, is 79 characters and fits the line.
- It is never for secrets. No password, code, session id or anything else private goes in it. It is kept in the clear, the operator can see how much each extension keeps (counts and bytes, not values), and under sign-in `none` anyone can sign in as anyone.
- Deleting an account deletes its data in every namespace. A server extension that is removed leaves its data until the account is deleted. Enrolled again under the same name, it sees it again.

## Privacy options (`PROFILE`)

A player has three options that make their account more private. Each is off until the player turns it on, and with all off nothing changes. A fourth option, `mail.invites`, is about mail and not about privacy, and it is on until the player turns it off. They are the player's own. `PROFILE` lists the options of the player signed in on the connection, among the other lines of the profile, and `PROFILE SET option on|off` changes one. There is no way to name another player. Every client uses the same requests, on the public port and on the extension channel alike.

| Option | On | What it does |
|---|---|---|
| `invites.known` | `PROFILE SET invites.known on` | An invitation to the player from someone they have never shared a table with is declined for them. The inviter sees a normal decline a few seconds later and the player sees nothing. |
| `stats.hidden` | `PROFILE SET stats.hidden on` | The player's statistics are not shown to other players. They are not on the leaderboard, on their profile or in the activity feed. |
| `appear.offline` | `PROFILE SET appear.offline on` | Other players see the player as offline while they are signed in. They are not in `WHO` for anyone else, not in the notices that the extensions work out from `WHO`, and an `INVITE` to them is answered `OK offline`. The player can still do everything, and the players at a table they sit at still see them there. The server's own counts (the admin screens, the analytics sample, the player limit) include them. docs/accounts.md, Appearing offline, has the details. |
| `mail.invites` | `PROFILE SET mail.invites off` | Only while the server mails invitations (the setting `invites.mail`, off by default). Until the player turns it off, the server emails them when someone invites them to a table and they are not online. The option is on for every account that never chose, and `PROFILE` does not list it while the server does not mail invitations. docs/accounts.md, Invitation mail, has the rules and caps. |

A player's own `PROFILE` lists one line for each option the server has, `PROFILE option on` or `PROFILE option off`, in this order. An option the server does not have is `ERROR BADKEY`, and any value but `on` or `off` is `ERROR BADVALUE`. `PROFILE SET` counts as activity.

```
C> PROFILE
S< PROFILE^INAME^Iann
S< PROFILE^Iinvites.known^Ioff
S< PROFILE^Istats.hidden^Ioff
S< PROFILE^Iappear.offline^Ioff
S< PROFILE^ISCORE^I0^I0^I0^I0^I0^I-
S< OK
C> PROFILE^ISET^Istats.hidden^Ion
S< OK
```

**`invites.known`.** Two players have shared a table when both were seated at the same table at any time, now or before, at a public or a private table, with the other a player or a bot. The server records it when a player sits down (`JOIN`), for each player already seated there. Each account keeps up to 200 players it has met (`Limits.met_max`), with the time they last shared a table, and forgets the one met longest ago past that. Deleting an account deletes its record and removes its name from the others'.

One place, `Server.invite_refusal`, says whether an invitation is turned down for the invited player. It gives the reason `ignored` when the invited player ignores the inviter (`IGNORE`) and `known` for this option. An invitation that is turned down is kept as any other, but `INVITATIONS` and `LIST` leave it out, `JOIN` does not use it, and a few seconds after it comes, while the invited player is online, the core ends it with `UNINVITE seat name declined`. The inviter sees an invitation and a decline like any other. Sitting at an open table, `JOIN` and watching are not limited by the option.

**`stats.hidden`.** `TOP` leaves the player out, `PROFILE name` gives only `NAME`, `PREFERRED` and `HIDDEN` to everyone but the player, and `FEED` leaves out their turns (Turn records, Profiles and Scores, below). The player's own `PROFILE` and `FEED n name` show everything, so they can see what they hide. The server goes on counting, so turning the option off shows it all again.

What stays visible to those who play there, because it is part of playing, is the player's seat at a table (`LIST`, `EVENTS`), their moves and the game's own scores in the boards, the table's chat, and the table's turn records, with the program and machine each turn was played with. A table that a player may see, which at a public table is every signed-in player, shows these. The players online (`WHO`) list names and idle times only, so they never carry scores.

```
C> COMMAND^I/privacy
S< INFO^IInvitations: anyone can invite you.
S< INFO^IStatistics: other players can see your score, counts and rank.
S< INFO^IType /privacy to see them, /privacy invites known or anyone, or /privacy
S< INFO^Istats hidden or shown.
S< OK
```

## Staying signed in (`KEY`)

Any client that can keep a little data of its own, such as the 8-bit program on its disk or a browser in a cookie, may offer the player **Stay signed in**. It is one feature of the server, and every client uses it the same way on both listeners. A client that cannot keep anything does not offer it. The telnet extension doesn't offer it, because a telnet program has nowhere to keep a key.

- **The key.** With the setting on, the client sends `KEY NEW [label]` right after the player signs in with the password, on the same connection, and keeps the key from `OK key` instead of the password. A key is 128 random bits, written as 22 characters. The server keeps only its SHA-256, with its label, the day it was made and the day it was last used. The label names the computer in the player's list. It is up to 32 printable ASCII characters, and the server cleans it. Without one, the server uses what the connection said with `IDENTIFY MACHINE`, then `IDENTIFY PROGRAM`.
- **Signing in with it.** The client sends `SIGNIN name key=key`. Nothing else is asked. A key works only where it was given. A key given on the public port works there, and one given to the web works only through the web.
- **A refused key.** `ERROR NOKEY` means the key is not taken. It was forgotten, it expired, or the password changed. The client forgets its copy and asks for the password, starting again with `SIGNIN name`. A refused key counts as a wrong answer toward the name's lockout and the per-address and server budgets, exactly as a wrong password does. The third wrong answer in a row carries `wait=60`. A right key signs in while the name is locked, as a temporary password does, and clears the count.
- **Signing out.** `SIGNOUT` forgets the key the session signed in with or was given, whatever the client's setting, and the client forgets its copy. `SIGNOUT all` forgets every key of the player. A client that stays signed in leaves without `SIGNOUT` (with `BYE`, or by closing the connection) when the player leaves without signing out.
- **The player's list.** `KEY LIST` lists the keys as `KEY n made used here label`, by number, where `made` and `used` are days (`YYYY-MM-DD`, UTC) and `here` marks the key this session signed in with or was given (`-` for the others), then `OK count`. `KEY DELETE n` or `KEY DELETE all` forgets keys, and `KEY DELETE` alone forgets this session's key and stays signed in, for a player who turns the setting off. A session that signed in with a forgotten key ends. The reply is `OK count`, or `ERROR NOKEY` when there is no such key.
- **Expiry and what forgets them.** A key unused for 90 days expires (the setting `keys.idle_secs`, in seconds). A password change, a new password after a temporary one and the operator's reset forget every key. Deleting the account deletes them.
- **Limits.** At most 20 keys a player (`ERROR LIMIT`). `KEY NEW` is `ERROR STATE` when it does not come right after a sign-in with the password, and `ERROR NOAUTH` under sign-in `none` or for a bot.

```
C> SIGNIN^Ibo^Ipassword=swordfish 1997
S< OK^I-
C> KEY^INEW^IApple IIe
S< OK^IKd8sV0q2LmZx7yTq4wR1nA
C> BYE                                  (the player leaves; another day the computer connects again)
S< OK
C> SIGNIN^Ibo^Ikey=Kd8sV0q2LmZx7yTq4wR1nA
S< OK^I-
C> SIGNOUT                              (signing out forgets the key)
S< OK^I1
C> SIGNIN^Ibo^Ikey=Kd8sV0q2LmZx7yTq4wR1nA
S< ERROR^INOKEY^IThis computer was signed out. Sign in again
C> SIGNIN^Ibo^Ipassword=swordfish 1997  (the password, as before)
```

docs/pnp.md (Staying signed in) has a sample session recorded from a real server. docs/security-design.md has the reasons and the threats.

## Notices (`NOTICES`)

A server extension that tells players about their games while they are away, such as ParlorNet Play with its push notifications ([play-notifications.md](play-notifications.md)), learns of them from the core with `NOTICES`. It is the notification layer's way in (architecture.md). The core only says what happened and to whom, and the extension decides how to tell them.

- **Kinds.** `turn` means it is now the player's turn at a table (from a `NEXT` event). `who` is the player who had the turn before, or `-`. `end` means a game the player is seated at ended (from `END`). `who` is the player the result names (the winner, or the one who resigned or ran out of time) when that is not the player, else another player at the table. `join` means someone sat down at an open table where the player is seated (from `JOIN`). `who` is the one who sat down. Bots get no notices, and a bot sitting down gives none.
- **Who gets them.** A player gets a kind from an extension only if they listed it under the `PREFS` key `notify` in that extension's namespace (the extension sets it for them when they turn notices on). The value is the kinds, comma-separated (`turn,end,join`), then a space and a token of 1 to 8 of `[A-Za-z0-9_-]` that the extension chose. Each notice line carries the token as it is when the notice is read, or `-` if there is none, so the extension can tell a later account of the same name from the one that asked. Deleting an account deletes the key, and its notices stop.
- **Reading them.** `NOTICES` gives the current number as `OK seq`. Then `NOTICES n secs` waits up to `secs` (at most 30) for notices after `n`, or until the extension sends another line, and returns them with the number to ask from next (`OK seq`). The numbers count from 1 since the core started. An `n` past the latest (the core restarted) is read from 0. The core keeps the latest 1000 notices in memory only, so notices made while no extension was asking, or before a restart, are not kept for later.
- **Lines.** `NOTICE seq kind table name token who type/ver`, such as `NOTICE 41 turn 12 ann Xq3_k9Lm bob reversi/1`. A `join` notice is followed by `NOTICEDETAIL CLIENT text` when the player who sat down said what they play with, in the words of the `CLIENT` event (Clients and machines, below). The notice goes to a player seated at the table, who may see it. An extension that does not know `NOTICEDETAIL` ignores it. Every line fits the 127-character line, and one that would not is left out.
- **Deleted accounts.** The Play extension also gets a line `NOTICES FORGET name` for each account deleted since it last asked (Deleted accounts, below). The lines come before the `NOTICE` lines, and no other extension gets them.

## Deleted accounts (what server extensions are told)

Deleting an account removes everything the core keeps for it, and the core replaces the name with `unknown` in saved text (docs/accounts.md, Names in saved text). A server extension that keeps a player's name on its own disk cannot see any of that, so the core tells it. There is one rule for every such extension. The extension hears of a deletion in the reply to the request it already uses to follow the core, in a line that is that request's word, `FORGET` and the name. The extension then deletes what it keeps under the name.

- The core holds the names in memory, at most 100 for each extension, and says each name once, at the extension's next ask. A name waits while the extension is not running. A restart of the core drops the names it still holds.
- A request that waits (`NOTICES n secs`) ends at once when a name arrives.
- **The analytics extension** hears `ANALYTICS FORGET name` in the reply to `ANALYTICS GET` (Analytics, below). It replaces the name with `unknown` as the actor of the events it keeps.
- **The Play extension** hears `NOTICES FORGET name` in the reply to `NOTICES n secs`. It deletes every push subscription kept under the name (docs/play-notifications.md).
- No other server extension keeps a player's name on disk. The web, telnet, IOS, FIBS, Outland, ICDS, NSP, Networdz, NetLuff, Awale, batnav, DOoM, GameMaster, RSCARDS, Worthy Opponent, dial-in and admin extensions and the bot keep what they remember of a player in memory, for the length of a session or a connection, or in the core with `PREFS` (Data kept per extension and player, below), which goes with the account. An extension that starts to keep a player's name on disk must be told in the same way. It goes into `NOTICE_FORGET` in `parlord/core.py`, or its own request's reply gets a `FORGET` line, and this section names it.

## Clients and machines (`IDENTIFY`)

Part of the fun of playing on old machines is letting others know what you are using. A client says which program it is and which machine it runs on, and the server records both with every turn the player makes on that connection. A table's history, the activity feed and the player's profile can then say "eric played FRAULEIN for 65 with BobGrid 2.3 on a Sun SPARCstation".

- `IDENTIFY PROGRAM text` gives the client program and its version, such as `IDENTIFY PROGRAM ParlorNet for the Apple IIe 1.1` or `IDENTIFY PROGRAM GameMaster 1.0.0 + ParlorNet 0.4`. `IDENTIFY MACHINE text` gives the machine, such as `IDENTIFY MACHINE Apple IIe (enhanced)` or `IDENTIFY MACHINE Macintosh SE/30`. The answer is `OK`.
- The server cleans each text before keeping it. Anything that is not printable ASCII becomes a space, runs of spaces become one, the ends are trimmed, and only the first 40 characters are kept. `IDENTIFY PROGRAM` or `IDENTIFY MACHINE` with nothing after it forgets that one. `IDENTIFY` alone lists what the connection has said, as `IDENTIFY PROGRAM text` and `IDENTIFY MACHINE text` lines (only those that are set), then `OK`.
- It is optional. A client that never sends `IDENTIFY` plays as before, and its turns are recorded without a program or a machine.
- It may be sent before or after signing in, and as often as the client likes. Each turn records what was said last. It lasts as long as the connection and does not follow the player to another one.
- On the extension channel, the server extension sends it for the player it serves, because it knows the real client. The NetSprocket extension says `NetBoxes 1.1` on a `Macintosh`, the telnet extension the terminal type the player's program named, the web pages the browser, and so on (docs/adapters.md). Over the WebSocket, ParlorNet Play's page says which browser and system it runs on.
- It is the client's own claim and nothing more. The server shows it, but never believes it about anything else. It does not decide who the player is, what they may do or how a game is played (docs/design/trust.md). Anyone can say they are anything.
- The table hears it when the player sits down, and again when they play on with another program (below).

```
C> IDENTIFY^IPROGRAM^IParlorNet for the Apple IIe 1.1
S< OK
C> IDENTIFY^IMACHINE^IApple IIe (enhanced)
S< OK
C> IDENTIFY
S< IDENTIFY^IPROGRAM^IParlorNet for the Apple IIe 1.1
S< IDENTIFY^IMACHINE^IApple IIe (enhanced)
S< OK
```

### Who plays with what at a table (`CLIENT`)

When a player sits down, the table is told what they play with. Right after `JOIN seat name` comes the event `CLIENT seat text`, where `text` is the program and the machine their connection named, in words without the player's name. A frontend shows it after the name: "ann sat down with GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh Plus".

- The words are `with PROG on a MACH`, `with PROG` or `on a MACH`, with `an` before a vowel, no article before a system's name (`on macOS`) and `the` before a few programs' names (`with the Outland Gateway`). Each event is at most 60 characters of text and fits the 127-character `EVENT` line. The program is kept whole, and the machine is cut at a word, or left out when not even its first word fits.
- A connection that named neither sends no `CLIENT`. Where nothing is known, nothing is said. The bot says nothing either.
- When a seated player moves or chats from a connection that names another program or machine than the seat's, such as after coming back to a running game from another client, the table hears `CLIENT seat text` again, just before that move or line. A connection that named nothing changes nothing.
- The flag `C` of `EVENTS` adds a `CLIENT seat text` line to the body of a `BOARD` for each seated player whose program or machine is known, so a player who opens the table later sees what each opponent uses. `LIST clients` gives the same lines after each table's `TABLE` line, for lobby lists.
- A frontend reads `CLIENT` as belonging to the seat it names, and one that does not know the event ignores it, as any event kind it does not know.

Who sees it follows the rule for the turns' programs and machines. At a public table, everyone sees it. At a private table, only its creator and the players seated there see it. Anyone else who may watch the table, such as an invited player, gets each `CLIENT` event as `CLIENT seat`, with no text, and no `CLIENT` lines from the flag `C` or from `LIST clients`. A frontend shows nothing for a `CLIENT` with no text.

```
S< EVENT^I12^I5^IJOIN^I1^Iann
S< EVENT^I12^I6^ICLIENT^I1^Iwith GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh Plus
S< EVENT^I12^I7^ISTART
```

## Turn records (`TURN`, `FEED`)

The server keeps a record of each turn. It holds the table, the player, when it was played, the turn in a few words and the program and machine the player's connection named with `IDENTIFY`. A turn is recorded when it is over, which is a move of a game without staged turns, or the `END` of a staged one. The steps in between belong to it. A move that makes no event, such as placing a ship before a Naval Combat game begins, is not recorded, since there is nothing public to say about it.

The record is an event of the table, of the kind `TURN`. It comes after the move's own events and before the `BOARD` that follows them. The event line names the seat, the player, the time in UTC and the number of body lines that follow, and the body has up to three lines:

```
EVENT^I5^I24^ITURN^I1^Ibob^I2026-11-30T14:21:05Z^I3
MOVE^Isowed pit 5
PROG^IParlorNet 2.0 C64
MACH^ICommodore 64
```

- `MOVE text` is the turn in a few words, without the player's name, such as `played FRAULEIN for 65`, `rolled 6-3, moved 13/7 8/5*` or `fired at b4: a hit`. The game's plugin says it, from the turn's public events only (docs/plugins.md), so it never gives away what is hidden. A game that says nothing has no `MOVE` line. It is at most 60 characters.
- `PROG text` is the client program the player's connection named, when it named one.
- `MACH text` is the machine, when it named one.
- A client reads the body lines as belonging to the `TURN` line before them, and ignores a word it does not know. Every line fits the 127-character line.

`EVENTS table 0 kinds=TURN` reads a table's turns. `FEED [n [name]]` reads the latest `n` turns at every public table, newest first (10 if `n` is left out, at most 30). `FEED n name` lists only that player's, for a profile. Its reply is the same `EVENT` lines of kind `TURN` with their bodies, one for each turn, then `OK count`, the number of turns listed. Because the lines come from many tables and newest first, their numbers do not run in order.

Who sees what:

- At a public table, everyone who is signed in sees every turn, with its program and machine.
- At a private table, only the players seated at it see the `PROG` and `MACH` lines. An invited player or a watcher sees who played and what, but not with what.
- A private table's turns are never in `FEED`, and never counted on a profile.
- The turns of a player who chose `stats.hidden` are not in `FEED` either, for anyone but that player. The server leaves out the whole turn, since the turn in words may carry points. `EVENTS` on a table still lists them, because a table's record of its moves belongs to the table (Privacy options, above).
- The turn records are kept longer than the other events. When a table goes, its other events go with it (Storage, below), and the records stay, so a finished table's history can still be read. `EVENTS table 0 kinds=TURN` on a table that is gone answers from the kept records alone, by everyone for a public table and by the players who played there for a private one (`ERROR PRIVATE` for anyone else). It holds the `TURN` events, a range for each gap, and `OK seq` with the number of the newest turn kept. It holds no other kind. `ERROR NOTABLE` comes when no records are kept. The server keeps the latest 5000 turn records. Deleting an account deletes its turns.

```
C> FEED^I2
S< EVENT^I12^I87^ITURN^I1^Igus^I2026-11-30T14:30:51Z^I1
S< MOVE^Iplayed g5
S< EVENT^I5^I24^ITURN^I1^Ibob^I2026-11-30T14:04:30Z^I1
S< MOVE^Isowed pit 5
S< OK^I2
```

## Profiles (`PROFILE`)

Each player has a profile. It holds what they chose to say about themselves, which is the machine they like best, their score, and what the server has counted from their play at public tables. It holds nothing else. It has no address, no email and nothing from a private table but the points its games gave to the score.

- `PROFILE name` reads a player's profile, and `PROFILE` alone your own. A name with no account is `ERROR NOPLAYER`. The lines are `PROFILE field value`:
  - `PROFILE NAME name` is the name as the account has it.
  - `PROFILE PREFERRED text` is the preferred machine, when the player gave one. A suspended account has no `PREFERRED` line, and every other line of its profile is as usual.
  - In your own profile, `PROFILE option on` or `PROFILE option off` for each privacy option (Privacy options, above).
  - `PROFILE SCORE points wins draws losses resigns rank` (Scores, below). `rank` is `-` before the player's first scored game. There is no `SCORE` line for a bot or when the operator turned the leaderboard off.
  - `PROFILE GAME type/ver n` for each game they played to its end at a public table.
  - `PROFILE PROGRAM n text` for each client program they played turns with there.
  - `PROFILE MACHINE n text` for each machine. Each kind is listed with the most first, and at most 8 of a kind.
- `PROFILE SET machine text` sets your own preferred machine, up to 40 printable ASCII characters, cleaned as `IDENTIFY` cleans its text. A text of only spaces clears it. The cleaned text goes through the server's input check, and one that the check does not accept is `ERROR REFUSED` (docs/accounts.md, Judging input with your own code). `OK`.
- A player who chose `stats.hidden` has a profile of `PROFILE NAME name`, `PROFILE PREFERRED text` when they gave one, and `PROFILE HIDDEN`, which says that they do not show their statistics. There is no `SCORE`, `GAME`, `PROGRAM` or `MACHINE` line. The player's own `PROFILE` has `PROFILE HIDDEN` too, then every other line as usual, with the rank the player would have on the leaderboard.
- Every signed-in player may read every profile, apart from what a player hid. Deleting the account deletes the profile and its counts.

```
C> PROFILE^ISET^Imachine^IMacintosh SE/30
S< OK
C> PROFILE^Ieric
S< PROFILE^INAME^Ieric
S< PROFILE^IPREFERRED^IMacintosh SE/30
S< PROFILE^ISCORE^I43^I9^I2^I3^I1^I4
S< PROFILE^IGAME^Igridwords/1^I12
S< PROFILE^IGAME^Ireversi/1^I3
S< PROFILE^IPROGRAM^I140^IBobGrid 2.3
S< PROFILE^IPROGRAM^I22^INetscape Navigator 3.0
S< PROFILE^IMACHINE^I162^IMacintosh
S< OK
```

## Scores and the leaderboard (`TOP`, `PROFILE SCORE`)

Every player account has a score. When a game ends at a public table, each player seated at it gets points for how it went, and games against the bot count like any other. The bot's own accounts are not scored and never appear on the leaderboard.

A game at a private table (`vis=private`) gives no points to anyone and changes no total, rank or board. The server still records the result for the players, who can see it in the data the operator mails them on request (Data requests in docs/accounts.md). The only exception is a private table where a bot sits, which counts like any other game against the bot.

The points, by default:

| Result | Points | Counted as |
|---|---|---|
| A win | 4 | wins |
| A draw, for each player sharing it | 2 | draws |
| A loss: the game was played to its end and someone else won | 1 | losses |
| Resigning (`RESIGN`), running out of time, or leaving a game of three or more (`GONE`) | 0 | resigns |

How each ending scores:

- `END win seat ...`: that seat wins, and every other player still playing loses.
- `END draw ...`: the players who share the draw get a draw, and every other player still playing loses. In a game of two that is both players. In a game of three or more it is a tie for first. That is the players still playing with the top score in the result (`draw 4-4-1` shares it between the first two), or the seats the game's plugin names (in Cannon Fire, the last tanks, which destroyed each other).
- `END resign seat` and `END timeout seat`: that seat gets a resignation, and every other player still playing scores a win, as when the opponent of a two-player game resigns.
- A seat that left a game flagged `drop` earlier (`GONE seat resign`, `GONE seat timeout`) counts as resigned when the game ends.
- `END abandoned` (the operator ended the table) scores nothing.

A game is scored once, when it ends, and the points it gave stay as they were when the operator changes the point values. There is no protection against cheating. Anyone can play against themselves under a second name or against the bot, so any score is easy to get on a public server. The leaderboard is meant for conferences, festivals and LAN parties.

- `TOP [n] [game=type]` lists the leaderboard as `RANK rank name points wins draws losses resigns` for the first `n` players (10 if left out, at most 50), then `OK count`, the number of players with a score. The most points come first. Games at private tables are not counted. Players with as many points share a rank and are listed by the most wins, then the fewest games. `resigns` counts resignations, timeouts and seats left. With `game=type` (`game=reversi` or `game=reversi/1`), the board counts the points earned in that game type alone. Bots are never listed, and a player appears once they have a scored game. Every line fits the 127-character line. `TOP` is allowed before signing in, so a page or a screen can show the board without an account. `ERROR NOGAME` comes for a type this server does not host, and `ERROR NOSCORES` when the operator turned the leaderboard off.
- `PROFILE name` carries the player's score as `PROFILE SCORE points wins draws losses resigns rank`, with `-` for the rank of a player with no scored game.
- The operator can reset every score at once, at the start of a festival for example (docs/accounts.md, Admin panel). The totals start again from nothing, and so does each game type's board. The games themselves stay recorded, with their tables, events and turns, and the points each gave.
- The operator can change the points (`scores.win`, `scores.draw`, `scores.loss`, `scores.resign`) and turn the leaderboard off (`scores.show`). With it off, games are still scored, `TOP` answers `ERROR NOSCORES`, and profiles have no `SCORE` line, so frontends show no leaderboard and no scores.
- A player who chose `stats.hidden` is left out of `TOP`, so the ranks of the others close up and the count in `OK count` is the number of players shown. Their score is still kept, and `PROFILE` shows it to them alone.
- Deleting an account deletes its score.

```
C> TOP^I3
S< RANK^I1^Iann^I22^I5^I1^I0^I0
S< RANK^I2^Ibob^I13^I3^I0^I1^I1
S< RANK^I2^Ieric^I13^I2^I2^I1^I0
S< OK^I7
C> TOP^I2^Igame=reversi
S< RANK^I1^Ieric^I9^I2^I0^I1^I0
S< RANK^I2^Iann^I8^I2^I0^I0^I0
S< OK^I4
```

## Data kept with a table (`TABLEDATA`)

A table may carry a little data that server extensions need, such as which client family a table was made for. An extension may keep `client NAME` with every table it makes, so it knows them again after a restart.

- Only the core and server extensions set it. `TABLEDATA` is for the extension channel only. It is also refused over the WebSocket, so a player's own program never sets or reads it.
- `TABLEDATA LIST table` answers `TABLEDATA key value` lines by key, then `OK`. `TABLEDATA SET table key value` keeps a value, and `TABLEDATA DELETE table key` forgets a key. Both answer `OK`, also when the key was not set.
- A key is 1 to 8 of `[a-z0-9_-]`, in any case (kept in lower case). A value is one field of 1 to 56 printable ASCII characters. At most 16 keys a table, besides the core's own.
- The bot keeps `bot open` with each of its open tables, the tables it keeps for players to join, and takes it off when a player sits down (docs/bot.md, Open tables).
- The core keeps one key itself, `integrity`, which holds the mark of a table marked integrity=false (below). It is longer than any key `TABLEDATA SET` and `TABLEDATA DELETE` take, so no extension sets or forgets it there. The table's options and its game state stay the authority on how a game is played. This data only helps extensions along.
- A request acts on a table the signed-in player may see. It is never for secrets, since it is kept in the clear.

## Tables marked integrity=false (`INTEGRITY`)

The server is the authority at every table. It deals, keeps every secret and decides every move. A table is marked `integrity=false` when the server gives out something it normally keeps, such as the other players' racks or the bag. The mark is a plain statement of that, for the players. The server still deals, judges every move and ends the game, and the game goes on as at any other table.

- The mark is one way. Once set it stays for the rest of the game. The first reason given is the one kept.
- Only a server extension sets it, with `INTEGRITY table false text`, when its program receives what the server normally keeps. The text says what, in 1 to 49 printable ASCII characters. Only the table's creator or a player seated there may set it, while its game is open or running. `OK` comes also when the table is marked already. The other answers are `NOTABLE`, `SYNTAX`, `BADVALUE`, `NOTSEATED`, `STATE` (the game is over) and `NOTFRONTEND` (the public port and the WebSocket). The Networdz extension is the only one that sends it.
- The Networdz extension sets it when a Networdz player sits down, because Networdz's protocol sends the bag and every rack to each player's program: `INTEGRITY 12 false a Networdz program receives the bag and all racks`. The extension then reads every rack and the bag with the flag `O` of `EVENTS`, which the core honors only on the extension channel, only for a seated player and only at a marked table. The Networdz program shows its player only their own rack.
- `LIST` shows `integrity=false` on the table's line. The table gets the event `INTEGRITY false text` when the mark is set, and the core makes a `BOARD` after it while a game runs, so that readers get a body with the line `INTEGRITY false text`. Every `BOARD` body of a marked table has that line. The web table page, the telnet screens and ParlorNet Play show the event as "Integrity: text." in the table's log.
- Nothing else changes. Nobody is refused because of the mark, and no client shows another player's rack because of it.

## Services (`SERVICE`, `SERVICES`)

Each server extension tells the core which protocol it serves, so the core can say what the server speaks now and a server's web pages list it without a table of their own (docs/design/protocol-declarations.md).

- A service has a key. That is an upper-case letter, then up to 11 more of upper-case letters, digits, `/` and `-`. The keys in use are `HTTP` (the web extension), `HTTPS` (ParlorNet Play), `PARLORNET/1` (the core itself), `TELNET`, `IOS`, `FIBS`, `OUTLAND`, `DOOM`, `NETSPROCKET` (NetBoxes), `NETLUFF` (NetLuff), `GAMEMASTER`, `AWALE` (Awale), `NETWORDZ` (Networdz), `BATNAV` (the batnav clients), `ICDS` (xcheckers), `WORTHY` (Worthy Opponent) and `RSCARDS` (GEnie's RSCARDS front ends). The docs site's protocols reference has an entry for each, at `protocols.html#KEY`, where any character of the key but letters, digits and `-` is written `-` (`PARLORNET/1`: `#PARLORNET-1`). The keys `DOCS`, `TERMS` and `AGREE` are reserved for the lines below, and `SERVICE` with one of them is `ERROR SYNTAX`.
- `SERVICE key port name [description]` declares one. `port` is the port players connect to (1 to 65535, and where a container's port is published under another number, the published one). `name` is 1 to 48 printable ASCII characters, and `description` is a one-line description of 1 to 56. Declaring a key again replaces its port and name and keeps its description. One connection may declare up to 4 keys (`ERROR LIMIT`).
- A name and a description of full length with a key of 12 characters and a port of 5 digits do not fit one request line (132 characters). An extension that cannot fit both declares with `SERVICE key port name`, and then sets the description in a request of its own, `SERVICE key`, an empty port, an empty name and the description. An empty port and name keep what was declared. That request is `ERROR NOPROTO` when the key was not declared on this connection first.
- A declaration lasts as long as the connection that made it. When the connection closes, the service leaves the list. A server extension keeps one connection open for it, and sends its declaration again every 5 minutes, which also keeps the connection from going idle (adapters/declare.py). If the core goes away it connects again and declares again.
- `SERVICES` lists the reserved keys first, then each service by port. Every line is `SERVICE key port name`, with the description as a fifth field only when the whole line fits 127 characters. The reserved lines have the port 0:
  - `SERVICE DOCS 0 address` is the documentation site (the setting `site.docs_url`). It is left out when the operator cleared it.
  - `SERVICE TERMS 0 address` is the address of the site's terms and privacy page. It is there only while the core has the page (Terms page, below).
  - `SERVICE AGREE 0 age,terms` is there only while sign-up asks the agreement question (The agreement step, below). The age is 13, 16 or 18 and is left out when the server asks none, and the word `terms` is there while the site has a terms page. A client that shows its own box before it sends `REGISTER` reads it, before signing in.
  - The core's own `PARLORNET/1` on the public port is always listed. Every other service is listed while the server extension that declared it is connected. The same key and port declared on two connections is listed once.
- `SERVICES` is allowed before signing in, on both listeners.
- A server extension that does not declare is not listed, and nothing else changes for it.

```
C> SERVICES
S< SERVICE^IDOCS^I0^Ihttp://docs.parlornet.org/
S< SERVICE^ITERMS^I0^Ihttp://games.example.org:6500/terms.htm
S< SERVICE^IAGREE^I0^I13,terms
S< SERVICE^IHTTP^I6500^IHTTP and HTML 3.2^IHTML 3.2 pages for any browser with tables and forms
S< SERVICE^IPARLORNET/1^I6501^IParlorNet protocol (PARLORNET/1)
S< SERVICE^IIOS^I6503^IInternet Othello Server (IOS)
S< OK
```

### Analytics (`ANALYTICS`)

Anything on the server can report analytics events (docs/analytics.md). A server extension reports its events to the core in small batches, a few seconds apart, with `ANALYTICS`. The core keeps them in a short queue in memory, and the analytics extension takes them from it. `ANALYTICS` is for the extension channel only. On the public port it is `ERROR NOTFRONTEND`.

- `ANALYTICS bytes` is a batch. The `bytes` that follow the request line are events, one JSON object per line. The extension sends at most 200 events and 65536 bytes (`ERROR TOOLONG`, and the core closes the connection). The reply is `OK accepted refused`, the number of events queued and the number refused for being malformed. A body that does not come within 10 seconds closes the connection with `ERROR SYNTAX`.
- An event is `{"name": "web.page", "time": 1764400000.5, "actor": null, "addr": "203.0.113.7", "props": {"path": "/", "status": 200}}`. Only `name` is required. The core checks every event as the intake does (docs/analytics.md, The events). That is a name of lower case words joined by dots, an IP address or none, a player's name or none, and at most 8 properties of text, numbers and true or false. It keeps no more than 5000 events for the analytics extension. When it is full, it drops the new events and counts them, and the request still answers `OK`. With analytics turned off (`analytics.enabled`), the core reads the body, drops the events and answers `OK 0 0`.
- `ANALYTICS GET [most]` is for the analytics extension only (its key's name is `analytics`, and another extension gets `ERROR NOTFRONTEND`). It takes up to `most` queued events, 100 by default and 200 at most. Each is a line `ANALYTICS json`. The line `ANALYTICS CLEAR` means the operator asked for the built-in database to be cleared. The line `ANALYTICS FORGET name` means an admin deleted the account `name`, and the extension replaces the name by `unknown` as the actor of the events it keeps (docs/accounts.md, Names in saved text). It is sent once for each deletion, after the events and the clear line. Then comes `OK count dropped`, where `dropped` is the number of events the core has dropped since the last `ANALYTICS GET`.
- `ANALYTICS STAT bytes` is for the analytics extension only. The bytes that follow are its status as one JSON object, up to 16384 bytes. It holds the providers with their counts of events handled, dropped and failed, the skipped custom files, the intake's counts and, every few minutes, a digest of the built-in database for the daily summary. The reply is `OK since want`. `since` is the start of the period the next daily summary covers, in whole seconds since 1970, which the digest is built for. `want` is 1 when the summary is due within 15 minutes or is late, and then the extension builds and sends the digest. It does not build one the rest of the day. The admin menus' Analytics screen and the summary's traffic section read the last status.

### Terms page

A site can have a terms of use and privacy statement of its own, `pages/terms.htm` in the site directory (deploy/README.md, A site of your own). The web extension serves it at `/terms.htm`, and the core reads the same file itself. The flag `--terms FILE` of `parlord` names it, and `deploy/start.py` passes it when the file exists.

- `GET terms` answers the page as plain text in `TEXT` lines. The first line is the title, then each heading, each paragraph wrapped, each list item with a dash and each link as its text and its address in parentheses. The text has no line limit, so a long one comes in parts when the client asked for them (Paged replies, above). Without a page, `GET terms` answers just `OK`.
- While the core has the page, `SERVICES` has a line `SERVICE TERMS 0 address`. The address is `terms.htm` under the web site's address (the `{web}` placeholder, which is `web.public_url`, else `http://` and the server's name and the `HTTP` port that `SERVICES` lists). The line is left out when the core has no page, when the web site has no address, or when the line would not fit 127 characters.
- A client reads the line to link the page, for example from its sign-in screen. ParlorNet Play does through its page (docs/modern-client.md, How it is built), and telnet's sign-up names the address.
- The core reports a missing page to the admin menus (the Server and Status screens show a notice) with `Server.terms_page_missing()`.
- The core hashes the page's text itself, 12 hexadecimal digits of its SHA-256, and keeps the hash with each account that agrees to the page (The agreement step, below).
- A deployment where the core has no copy of the file, for example one that keeps the site files only with the web extension, has no terms page as far as the core is concerned. The sign-up agreement then asks no terms question, `GET terms` has no text and the answer `show` has nothing to show.

### The agreement step

During sign-up, after the other questions and before the account is made, the server asks one text question when the site has a terms page or the setting `signup.min_age` is 13, 16 or 18 (docs/accounts.md, The agreement step). The only answer that agrees is the word `yes`. The reply is `INFO` lines of at most 38 characters each, which fit a 40-column screen, then `ASK agree label` with no `yn` flag, for example:

```
S< INFO^IYou must be 13 or older and agree
S< INFO^Ito the terms and privacy statement.
S< INFO^IYou can read them at:
S< INFO^Ihttps://games.example.org/terms.htm
S< ASK^Iagree^IType yes to agree to the terms
```

- The answer `ANSWER agree yes` makes the account, in any case and with spaces around it. `y` does not. `ANSWER agree no`, `ANSWER agree n` and `ANSWER agree` with nothing after it end the sign-up with `ERROR CANCELLED` and make nothing. Any other answer is asked again, with its `INFO` lines in front, and after three such answers the sign-up ends with `ERROR AGREE`.
- A client that said with `caps=` that it cannot show text or lines of info gets `ERROR AGREE To create an account, sign up on the web or by telnet first.` instead of the question, as `ERROR NEWPASS` works for a new password.
- The answer `show` (or `view`) is offered to a connection that reads a long text a part at a time. That is one that sent `PAGE` with a size (the public port), or one that sent `caps=` with `m` (a server extension). The label for it is `Type yes to agree to the terms or show`. The reply to `ANSWER agree show` is the terms page's text as `TEXT` lines, then the explanation `INFO` lines, then the same `ASK agree` line. A connection that sent `PAGE` gets it in parts, ending with the `ASK` line on the last part. A long text never comes as `INFO` lines. `show` does not count as a wrong answer, up to five a question. From a connection that is not offered it, or past five, `show` gets the question again with its explanation lines, which have the page's address, and the sixth and later count as wrong answers.
- The wording is fixed. It comes from one table in the core, and the operator picks only the age.

## Chat modes (`CHATMODE`, `CHAT -`)

The setting `chat.mode` (docs/accounts.md) says what players may say. The greeting names it as `CHAT=open`, `CHAT=preset` or `CHAT=off`. A client that does not know the field ignores it. The mode can change while a connection is open, so a client that cares asks `CHATMODE`.

- `open` is the default. Any line of printable ASCII is chat, cut to 56 characters.
- `preset` lets through only the phrases of a numbered list, from 1. A line that is only a number N says phrase N, and a line that matches a phrase in any case says that phrase. The event carries the phrase as it is written in the list, so a client shows it as it shows any chat line. Any other line is `ERROR PRESET Chat here uses set phrases. Type /phrases to see them.` The list has the 20 phrases that come with ParlorNet, or up to 40 phrases of at most 56 characters from the operator's `phrases.txt`.
- `off` refuses every line with `ERROR CHATOFF Chat is turned off on this server.`

The mode holds for `CHAT` and for every channel a server extension carries itself, which asks `CHAT - text` first. A bare number is therefore chat in every chat box and a phrase in preset mode, and a client that also types moves must play a line that is a move before it says one. `ERROR MUTED` is checked in every mode but off. A player whose chat the operator turned off (muting, in docs/accounts.md) gets `ERROR MUTED Your chat is turned off.`, and nobody sees the line. The bot's own lines are not held to the mode. `REPORT` takes free text in every mode.

A table keeps no list of notes. A line that a player wants the table to see is a chat event, and it stays with the table's events (Events, below). A player who ignores the speaker gets a placeholder for it (Reports and ignoring, below).

`CHATMODE` answers `CHATMODE MODE mode`, then in preset mode `CHATMODE n text` for each phrase, then `OK n` with the number of phrases, which is 0 in the other modes. It is allowed before signing in.

```
C> CHATMODE
S< CHATMODE^IMODE^Ipreset
S< CHATMODE^I1^IHello!
S< CHATMODE^I2^IGood luck!
   (and so on to the 20th phrase)
S< CHATMODE^I20^IYou're welcome.
S< OK^I20
C> CHAT^I5^I3
S< OK                      (the table sees: EVENT 5 41 CHAT 0 Have fun!)
C> CHAT^I5^Ihello there
S< ERROR^IPRESET^IChat here uses set phrases. Type /phrases to see them.
```

## Reports and ignoring (`REPORT`, `IGNORE`)

**Reports.** `REPORT table [name] [text] [illegal]` tells the operator about a player or a problem. The reply is `OK`, and nothing else happens in public. The report is no event, shows in no board, activity list or turn record, and no one at the table, the reported player included, is told. The only other effects are a row in the operator's reports list (docs/accounts.md, Handling reports) and a mail to the operator (docs/alerts.md).

- `table` is a table where the player sits or watches (`ERROR NOTAT` otherwise, `ERROR NOTABLE` for one that is not there), or `-` for the table the player sat at or watched most recently, which is none for a player who has been at no table. The server keeps the last 30 chat lines of that table as evidence, with who said each and when.
- The name and the text are optional. The name is the second field of the request, and the reason is the third. A name that is no account is `ERROR NOPLAYER`. A player's own name reports no one. A request with only a reason leaves the name empty. The `/report` command reads the first word of what the player typed, in any case and with a comma or colon after it if the player likes. When a player of that name exists, `/report` sends it as the name and the rest as the reason. Otherwise it sends the whole text as the reason.
- The fourth field is the word `illegal`, or empty, or left out. With `illegal` the reporter says that the report may be about something illegal. The server stores that mark with the report and shows it to the operator (docs/accounts.md, Handling reports). Nobody else sees it. Any other word is `ERROR SYNTAX`. A client that cannot send it leaves the field out, and the report is stored without the mark. To send it with no name and no text, leave those two fields empty: the fields of the request are `REPORT`, `-`, an empty field, an empty field and `illegal`.
- A request is at most 127 characters, so a long reason is sent first as `REPORTTEXT text` lines, up to ten, each at most 116 characters. The next `REPORT` on the connection adds them after its own text and forgets them. The reason is kept to 600 characters.
- A player may send 10 reports an hour. The eleventh is `ERROR LIMIT you sent 10 reports in the last hour; try again later`.
- A server extension may send `REPORT - [name] [text]` before a person signs in, after `SOURCE`, for a report form. The report then keeps the person's address and no table, and is limited to five an hour for an address and 100 a day in all (`ERROR LIMIT`). On the public port, `REPORT` before signing in is `ERROR NOHELO`.
- A report copies the table's stored states and events into records of its own, once for each table. A second report of the same table adds only what was made since the first one's copy, and both share the copy. The operator can read them for as long as the report is kept, which is `reports.keep_days` (90 days by default). A report older than that is deleted with the copies that no other report needs.

**Ignoring.** `IGNORE ADD name` puts a player on the list of the signed-in player and answers `OK name`, with the name as the account has it. `IGNORE DELETE name` takes one off. `IGNORE LIST` gives the list, one `IGNORE name` line each, in name order, then `OK n`. The list is kept with the account and is gone with it.

- `IGNORE ADD` refuses with `ERROR NOPLAYER` (no such player), `ERROR SELF`, `ERROR STATE` (already on the list) and `ERROR LIMIT` when the list holds `ignore.max` names (200 by default, set in the admin menus or the settings file). `IGNORE DELETE` of a name that is not on the list is `ERROR NOIGNORE`. A refusal at the limit also tells the operator, by mail and with no other penalty.
- A chat line from a player on the list is a placeholder in the events this player reads (Events, below). It holds the same number as any event, so numbers never skip. Everyone else gets the same lines as before. A waiting `EVENTS` does not wake for the placeholder.
- An invitation from a player on the list is left out of `INVITATIONS`, and a few seconds after it comes, while the invited player is online, it ends with `UNINVITE seat name declined`, as a decline by the invited player does. The player who invited sees an invitation and a decline like any other. While the invited player is away, it waits and expires as an invitation does.
- The player who is ignored is told nothing, and nothing in any reply shows who ignores whom.

## Events

The events of a table are numbered from 1. Every event has the next number, and no number is skipped. A client reads them with `EVENTS table n`, where `n` is the number of the last event the client has (0 for none), and keeps its own `n`. The server keeps no cursor for a connection. A client that asks again with the same `n` gets the same events again, so a lost or dropped reply costs nothing.

A reply is `EVENT` lines, with a body after some of them, and one final line. These are the lines:

| Line | What it is |
|---|---|
| `EVENT table seq kind fields` | an event the reader gets |
| `EVENT table seq BOARD count` | the newest board, followed by `count` body lines |
| `EVENT table seq RULES count` | the table's static data, followed by `count` body lines |
| `EVENT table seq BOARD` | a board with no body, a marker |
| `EVENT table seq TURN seat name stamp count` | a turn record, followed by `count` body lines |
| `EVENT table seq -` | an event the reader does not get |
| `EVENT table first..last -` | a run of such events |
| `OK seq` | the final line |

- The lines of a reply cover every number from `n + 1` to the table's newest number, once each, in order. Events that the reader does not get arrive as placeholders. A run of them is one range, such as `EVENT 12 3..9 -`. A client that sees a break in the numbers, or a body with fewer lines than the event announced, knows that a line was lost and asks again with the same `n`.
- A body is the number of lines the event line names, one after the other. Body lines are not `EVENT` lines, and none starts with `OK`, `ERROR`, `ASK`, `MORE` or `EVENT`. A client that does not want a body reads the number and skips that many lines.
- `OK seq` gives the number of the table's newest event when the reply was made, whatever kinds the client asked for. A client asks next with `n = seq`. When nothing happened, `seq` is `n` and the reply is just `OK n`.
- A placeholder stands for one of these. The reply does not say which. The event is a chat line from a player the reader ignores. The event is a kind the reader did not ask for. The event is a `BOARD` that changed nothing the reader would see. The event is older than the 500 events the server holds (`Limits.event_keep`) or older than the window the reader asked for.

### Reading events (`EVENTS`)

`EVENTS table n [kinds=list] [flags=letters] [wait=secs]` reads the events of a table where the player sits or watches (`WATCH`).

- `n` is required. A number greater than the table's newest event is `ERROR RANGE n is after the last event`. A player who neither sits nor watches at the table gets `ERROR NOTAT`. A table that is not there gets `ERROR NOTABLE`, unless turn records of it are kept (Turn records, above).
- **Kinds.** `kinds=` is a list of event kinds separated by commas, such as `BOARD,CHAT` or `BOARD,PUT,CHAT`. A kind is the first field of the event. Leaving it out, or `*`, means every kind. `-` means no kind, so the whole reply is one range, and `EVENTS table 0 kinds=-` is the cheap way to learn a table's newest number. A kind the server does not know matches nothing and is no error.
- **Flags.** `flags=` is letters. `M` adds the legal moves to the body of the `BOARD` for the player to move. `C` adds a `CLIENT seat text` line for each seated player whose program or machine is known and may be shown to the reader (Clients and machines, above). `O` adds every rack and the bag at a table marked `integrity=false`, on the extension channel only, for a seated player. `L` followed by a number gives the most events the client wants individually (Which body is sent, below). Examples are `flags=M`, `flags=MC` and `flags=ML20`.
- **`wait=secs`**, from 1 to 30, holds the request until an event comes that the reader gets as more than a placeholder, or until the time is up, or until the client sends another line (Cancelling, above). A wait that ends with nothing to show answers `OK seq` with no lines. When events came that were all placeholders, such as ignored chat, the reply is the range and `OK seq`.
- A table that is gone answers from the kept turn records (Turn records, above).

```
C> EVENTS^I1^I0^Ikinds=RULES,BOARD^Iflags=M
S< EVENT^I1^I1^IRULES^I1
S< BRD^I6
S< EVENT^I1^I2..5^I-
S< EVENT^I1^I6^IBOARD^I11
S< RU^Ikalah^I4
S< B^I4^I4^I4^I4^I4^I4^I0^I4^I4^I4^I4^I4^I4^I0
S< W^I0
S< CLK^I0^I86399^I86400
S< S^IYour move
S< M^I1
S< M^I2
S< M^I3
S< M^I4
S< M^I5
S< M^I6
S< OK^I6
```

### Moves and the read word

`MOVE table [@read] token ...` plays a move, `UNDO table [@read]` and `END table [@read]` take back and commit a staged turn, and `RESIGN table [@read]` resigns. `CHECK table token ...` checks a move and takes no read word.

- Without a read word, the reply is `OK`, `OK more` (the turn continues), `OK done` (the turn is complete, send `END`) or an `ERROR`. A refused move is `ERROR ILLEGAL reason`, with no events, and the client's `n` does not move.
- With a read word, the reply carries the events after `n` as `EVENTS` does, then the final line `OK [more|done] seq`. The read word is one field that starts with `@`, with its parts separated by slashes: `@n`, `@n/kinds` or `@n/kinds/flags`. There is no `flags=`, and `*` is the list of every kind. Examples are `@21`, `@21/BOARD,CHAT` and `@21/*/ML20`.

```
C> MOVE^I5^I@21/BOARD,SOW,CHAT/M^I5
S< EVENT^I5^I22^ISOW^I1^I5^I5^I5^I5^I1^I5^I5^I0^I2^I5^I0^I6^I6^I0^I6^I2
S< EVENT^I5^I23..24^I-
S< EVENT^I5^I25^IBOARD^I6
   (the six body lines)
S< OK^I25
```

- A move token that starts with `!` is reserved. The core sends `!undo` and `!end` to the plugin for `UNDO` and `END`, and any other such token is `ERROR SYNTAX`.
- If a reply is lost, the client's `n` is still the old one. It asks `EVENTS` from that `n` and reads the move as events. It does not send the move again.

### The body of a `BOARD`

A `BOARD` event carries the whole board as the reader sees it. The body is these lines, in this order:

| Lines | Where they come from |
|---|---|
| The game's own lines | the plugin's `view` for the reader's seat |
| `BOT seat ...` | the seats held by bots, when there are any |
| `CLK seat secs_left turn_secs` | whose turn it is and the time left, while the game runs |
| `S text` | the plugin's status text, or `Game over: ...` when the server ended the game |
| `M token ...` | the legal moves, one line each, with the flag `M`, while the game runs |
| `CLIENT seat text` | what the seated players play with, with the flag `C` |
| `INTEGRITY false text` | when the table is marked `integrity=false` |

- The reader's seat is the seat of the player, or a watcher's. A reader sees its own rack and nothing hidden from other seats. Hidden information is removed per reader by the server.
- The game's own lines carry the state itself, with a short tag in the first field of each line (`R` for a rack, and so on). Each type/ver spec defines them. Large or sparse structures are lists of coordinates and values, not character grids. A dense one-dimensional series, such as terrain, is one field with one character per entry. A line `T seat points` for scores is common to several types.
- No `BOARD` exists before the game starts. A client that has read every event of a table that is still waiting for players has no board and knows the game has not begun. `START` is the event after which the first `BOARD` comes.
- A `BOARD` comes after the events of every move, every step of a staged turn (undo included), every `END` or `GONE`, and every change that the server makes to a running game. When a game ends, the `END` event is followed by a `BOARD` whose lines say that the game is over, also when the server ended the game (a resignation, a clock that ran out, the operator).
- `CLK` is worked out when the reply is made, from the table's deadline. A client counts down from the number it was given. The clock starts over only with a `NEXT` event, and a `BOARD` always follows it.

### Which body is sent

1. **Only the newest `BOARD` of a reply carries its body.** This is the newest `BOARD` that the reader gets as more than a placeholder.
2. **A client that holds it gets no body again.** When the newest such `BOARD` has a number that is not greater than `n`, it is not in the reply at all.
3. **A client that asks for more than before starts from an earlier number.** A client that first read with the kinds `CHAT` and now wants the board, or that adds `M`, starts again from `n = 0` or from the number before the board it wants. `n = 0` always works.
4. **Earlier `BOARD` events are bare markers, or they are not there.** A run of `BOARD` events with no other event that the client asked for between them is one event at its end, and the earlier ones fall into a range. A `BOARD` that is followed, before the next `BOARD`, by an event of another asked kind is a bare marker. This lets a client that asks for `BOARD,PUT,CHAT` see the board's place among the deltas it animates.
5. **Quiet seats.** Whenever the core makes a `BOARD`, it compares what each seat and a watcher would see (the game's lines, the status, the bot seats, the integrity mark and the seat to move) with the last time. A seat that sees the same gets a placeholder for this `BOARD`. This is the case of Naval Combat, where a player who places ships makes moves with no event and no change in the opponent's lines. A reader that asks for the flag `O` at a table marked `integrity=false` gets every `BOARD`.
6. **A window.** The flag `L` gives the most events the client wants individually. The window applies after the `BOARD` runs are merged. The server takes the latest `L` events that remain, and sends everything before the first of them as one range. The first `RULES` and the newest `BOARD` that are in the reply are always among the events sent, whatever `L` says. Without `L` the window is as many events as the server holds.

### Event kinds

| Kind | Made by | What it says |
|---|---|---|
| `RULES` | the core | The table's first event, made when the table is made. Its body is the ruleset's static data lines, such as `BRD 8 8` (the lines themselves, without the word `RULE` that the reply to the request `RULES` adds). A client that has the static data leaves `RULES` out of its kinds. |
| `JOIN seat name` | the core | A player sat down. |
| `CLIENT seat [text]` | the core | What the seat's player plays with (Clients and machines, above). |
| `LEAVE seat` | the core | A player stood up from an open table. |
| `START` | the core | The game began. The first `BOARD` comes after the events the plugin's `new` returns. |
| `NEXT seat` | the plugin | The turn passed to a seat. The clock starts over. |
| `TURN seat name stamp lines` | the core | The record of a turn that was played (Turn records, above). |
| `END result` | the plugin or the core | The game ended. A `BOARD` follows. `END abandoned` means the operator ended the table. |
| `GONE seat resign` or `GONE seat timeout` | the plugin | One seat left a game flagged `drop` and the others play on. |
| `CHAT seat text` | the core | A player said something. `seat` is `-` for a watcher. The line is cut at delivery so that the whole `EVENT` line fits 127 characters. |
| `INVITE seat name` | the core | A player was invited. `seat` is the seat held for the player, or `-` when no seat is held. |
| `UNINVITE seat name why` | the core | An invitation ended. `why` is `declined`, `withdrawn` (a seated player withdrew it, or the operator deleted the account), `expired` (the hour ran out), `started` (the game began without the player) or `left` (the player who made the invitation stood up). |
| `INTEGRITY false text` | the core | The table is marked `integrity=false`. |
| `BOARD` | the core | The whole board as the reader sees it. |
| the type's kinds | the plugin | The deltas of a move, such as `PUT`, `SOW` and `FIRE`. A client that follows the `BOARD` lines may leave them out of its kinds, and one that animates asks for them. |

No plugin may use `RULES`, `BOARD` or `TURN` as the kind of an event, and a kind is made of letters and digits.

## Turn timer

Every table has a time per turn, set by its creator (`turn=` on `NEW`). When it is a player's turn the clock starts. If it runs out, the game ends with `END timeout seat` and that player loses. In a game flagged `drop` (Rummy Tile Classic, Dots and Boxes, Cannon Fire) with more than two seats still playing, a resignation or a timeout takes only that seat out of the game (`GONE seat resign`, `GONE seat timeout`) and the others play on. Once two seats are left, the next one ends the game as above. Disconnecting does nothing. A player who goes away keeps their seat and their clock keeps running. Only resigning (`RESIGN`) or running out of time loses a game without finishing it.

The option `turn=` of `NEW` (like `5m`, `1h`, `1d`) sets the time each player has per turn, from 1 minute to `games.turn_max_days` (5 days), and the default is 1 day. `vis=public` or `vis=private` says who may sit down, and `players=n` sets the number of seats, from the game's minimum to its maximum. The core handles these three, and passes any other option to the game.

## Invitations and private tables

A table is public or private, chosen by its creator (`vis=` on `NEW`). Anyone may sit at a public table. A private table's seats are only for its creator, players already seated and players invited there, and only they see it in `LIST` or may watch it.

Any player seated at an open table, public or private, can invite another player by name (`INVITE`), optionally holding a seat for them. Nobody else can sit in a held seat. The invitation shows in the invited player's `INVITATIONS` and as an `INVITE` event at the table. Inviting the same player again replaces the invitation and starts its hour again. A player who chose `invites.known` and has never shared a table with the inviter never gets the invitation (Privacy options, above).

An invitation stays pending until something ends it. If the player sits down with `JOIN`, they get the held seat and the table shows a `JOIN` event. Every other ending shows an `UNINVITE` event with a reason:

- The player declines with `UNINVITE table theirname`. The reason is `declined`.
- A player seated at the table withdraws it with `UNINVITE`. The reason is `withdrawn`.
- An hour passes without the player accepting it. The reason is `expired`.
- The player who made the invitation stands up from the open table. The reason is `left`.
- The game starts without the player. The reason is `started`.

`INVITE` answers `OK`, or `OK offline` when the player is not online now. The invitation is still kept for them. When the invited player chose `invites.known` and has never shared a table with the inviter, the inviter gets the same reply, and the table shows `INVITE` and then, a few seconds later, `UNINVITE` with the reason `declined`, as for a decline by the player. The invitation is not in the player's `INVITATIONS`, and the player sees nothing of it.

If the whole table goes away, its invitations disappear without an event. That happens when the last player stands up, when the operator ends the table, or when it stays open with nothing happening for `games.open_hours` (24 hours by default).

The inviter is seated at the table, so they see these events through `EVENTS`. The invited player sees invitations come and go in `INVITATIONS`. Each frontend shows invitations in its own protocol's form and maps its own accept and decline commands to `JOIN` and `UNINVITE`, as docs/design/invites.md describes. The server keeps invitations, visibility and held seats in its database. The server can mail a player who is not online about an invitation (docs/accounts.md, Invitation mail).

## Storage

The server keeps players, sign-in keys (as hashes), tables, game state, events, invitations, each table's data, the data kept with `PREFS`, the privacy options and the players each player has met, the turns played, the players' profiles and their scores in SQLite (`--db`). It writes them as they change, so a restart loses nothing. Each event a player's move made is stored with the player and the program and machine their connection named (`IDENTIFY`). The database starts empty. Nothing reads a database of an earlier format, except that a database made before the `scored` table had its `ranked` flag gets the column when it is opened, and the scores are counted again from the games recorded since the last reset, without the games of private tables. A game counts as private there when its table is still held or its turns are still kept and show the table was private. A game whose table and turns are gone stays counted.

- **Stored states.** For every board update the core stores the game's whole state as the plugin's `apply` returned it, with every rack, the bag and the seed. It stores them uncompressed, in a table of its own, and none of it stays in memory beyond the one state a table holds. A reader is never sent a stored state. The core renders each reader's lines from the newest state when the reader asks. Only the core and the operator can read a stored state. A whole game takes from about 6 KB to about 300 KB, the most for Rummy Tile Classic.
- **Events held.** The core holds the latest 500 events of a table in memory (`Limits.event_keep`) and reads them back after a restart. A client whose `n` is older than the oldest event held gets a range for the gap.
- **Retention.** A table with a finished game stays for 24 hours (`Limits.done_keep_secs`). An open table with nothing happening goes after `games.open_hours` (24 hours by default). When a table goes, its events, stored states, invitations and data go with it.
- **Turn records.** They stay after the table is gone. The server keeps the latest 5000 (`Limits.turns_keep`), and the profile counts are kept apart (Turn records, above).
- **Reports.** The copy that a report makes of a table is kept for `reports.keep_days` (Reports and ignoring, above).

## Staged turns (compound moves)

For types flagged `staged`, a turn is a series of steps. `MOVE` applies one step tentatively (`OK more` while the turn is incomplete, `OK done` when it is complete), `UNDO` takes back the last step, and `END` commits the turn. Validation happens as steps are made and again at `END`. A one-step game commits on its first `MOVE`. Every step, undo included, makes a `BOARD`, so the reader's body always matches the events it read.

## Game identity: type and rules

- **type/ver** is the mechanics contract. It is the typed lines of a board, the event kinds and the move-token grammar. A frontend, or a server extension that draws games (such as telnet), is written against a type/ver. Example: `backgammon/1`.
- **rules** is a ruleset within that type, for example `mancala/1` with `kalah` or `oware`. Rules change what is legal, not the shape of a board or a move, so a frontend or server extension for a type works on any server's ruleset for it. The server enforces rules, and the client does not need to know them.
- A ruleset may also change the static data, as each `gridwords/1` ruleset has its own letter values, tiles and bonus squares. The static data is the body of the table's first event, `RULES`. `RULES type rules` gives it without a table, as `RULE` lines. Each line is `RULE` and the fields of one static data line, such as `RULE^IBRD^I8^I8`, while the body of the event holds the line itself, `BRD^I8^I8`. A game with no static data answers `OK` alone. `ERROR NOGAME` is for a game this server does not host, and `ERROR NORULES` for a ruleset it does not offer. `RULES` is allowed before signing in. The core makes the static data once, when the table is made, from the plugin's `geometry` request when its info says it has one (Grid Words), and otherwise from the geometry lines of the view of a new game of that ruleset (docs/plugins.md). A client that draws from the static data shows every ruleset. A period program that draws a board or scores with values of its own can play only the rulesets that match it, so its server extension names the rules ids it plays and shows and makes only tables of those. On a server without one of them, that program can't play the game.
- **options** (`NEW ... name=value`) are table tweaks the ruleset allows (a clock, a variant flag).
- A change to the board lines, event kinds or move grammar is a new type/ver, not a new ruleset.
- Servers host whatever games they like and list them in `GAMES`. The line is `GAME type/ver rules name min max flags`. The flags are `staged` (turns made of steps, needs `UNDO` and `END`), `nomoves` (no legal-move list, so use `CHECK`) and `drop` (in a game of three or more, one player can leave and the others play on, see Turn timer). The flags field is empty for a game with none. `GAMES` is allowed before signing in.

## Type specs

Every type/ver has a spec (docs/types/) that defines its board lines, event kinds, move tokens, staged-turn pattern, worst-case board and typical event size, and its options. Every game also has a text rendering in the telnet extension, so it works on a character screen.

## Time allowance (`TIME`, `ERROR LIMIT`)

Every connection on the public port is in a class. A connection that a dial-in gateway carries for a call is in the dial-in class, `dialin` (Dial-in gateways, above). So is the connection of the extension channel that serves a call the dial-in extension takes to telnet. Every other connection is in the default class, `default`. Each class can have three limits, and each limit is a setting in whole minutes (accounts.md, Admin panel), where 0 means no limit:

- `CLASS.call_mins` limits one connection. For a call it counts from when the call came up, so the seconds the gateway gave in `0xE4` count too.
- `CLASS.user_month_mins` limits one player in a calendar month, in UTC. It counts only the time the player is signed in on connections of the class.
- `CLASS.pool_month_mins` limits the whole parlor in a calendar month. It counts every connection of the class from when it connects, signed in or not.

The dial-in class has 75, 60 and 150 minutes by default. The default class has no limits unless the operator sets some. Connections of server extensions on the extension channel have no time allowance, except one that carries a call (`SOURCE`, above).

`TIME` gives the time line, for clients with no clock of their own: `TIME secs now left=rem call=rem month=rem`, then `OK`, such as `TIME 754 2026-11-24T21:05:33Z left=2400 call=3780 month=2400`.

- `secs` is whole seconds signed in, and it is 0 until the connection signs in. On the public port it counts from this connection's sign-in. On the extension channel it counts from the start of the session, the sign-in on that server extension, so every connection that resumes the session with `SESSION` (the web opens one for each page) gives the same count. It may pass 65535 (about 18 hours).
- `now` is the server's time in UTC, as `YYYY-MM-DDTHH:MM:SSZ`.
- Each `rem` is whole seconds, or `unl` for no limit. `left` is the connection's time allowance, the smallest of its limits, and the one a clock shows. `call` is the time the call has left, and `month` is the time the signed-in player has left this month. The pool has no field of its own. When the pool is the shortest, `left` is below both. Before signing in, only the call and the pool apply, and `month` is `unl`. Signing out ends the charge to the player, and the call goes on.
- `TIME` writes nothing to the database and is not activity, so it leaves `WHO`'s `idle=` alone. A client without a clock can poll it, for example with its regular lobby poll, and count the seconds between polls itself. It is allowed before signing in, on both listeners.

At 5 minutes left, and again at 1 minute, the server tells the player. It puts an `INFO` line in front of its next reply on that connection, whatever the request was, such as `INFO This call ends in 5 minutes.` A client shows it as it shows any other `INFO` line. When the time runs out, the server sends `ERROR LIMIT` with the limit that ran out and closes the connection, without waiting for a request:

```
ERROR^ILIMIT^Iclosing: this call has had its 75 minutes
ERROR^ILIMIT^Iclosing: you have used your 60 dial-in minutes this month
ERROR^ILIMIT^Iclosing: the parlor has used its 150 dial-in minutes this month
```

A player whose month is used up can still sign in. The reply to the sign-in carries `INFO You have used your 60 dial-in minutes this month.` and `INFO This call closes in 20 seconds.` Twenty seconds later the server sends `ERROR LIMIT` and closes the connection. When the pool is used up, a new connection of the class gets the greeting, then `ERROR LIMIT` at once, and is closed.

## Rate limits

The server limits requests, sign-ups and sign-in attempts itself, per connection and per client address, and locks a name after repeated wrong passwords. security-design.md (Lockouts and rate limits) gives the numbers. A request over the limit is `ERROR RATE slow down` and is not run.

## Error codes

An `ERROR` line is `ERROR code text`. The text is for the player and may change, so a client decides by the code. The codes are listed here by what they mean.

**Lines and connections.**

| Code | Meaning |
|---|---|
| `SYNTAX` | The request has too few or too many fields, a value it cannot read, an option given twice, or bytes it may not hold. |
| `BADOPT` | The option is not one the request takes, or a `NEW` option is not valid. The text names the option and never its value. |
| `UNKNOWN` | No such request. |
| `TOOLONG` | A line of more than 127 characters. The connection is closed. |
| `NEWLINE` | A line ended with a CR or LF that is not the connection's ending. It is not run. |
| `PROTOCOL`, `VERSION` | The opening was not `PARLORNET/1`, or was another version. The connection is closed. |
| `BUSY` | The server is full, or a limit on sign-ups or mail was reached. The text may start with `wait=N`. |
| `RATE` | Too many requests too fast. The request is not run. |
| `IDLE` | The connection was silent for too long. It is closed. |
| `LIMIT` | A limit of the table, of the player's account or of the time allowance was reached. The text says which. |
| `INTERNAL`, `PLUGIN` | The server or a game plugin failed on the request. |

**Signing in.**

| Code | Meaning |
|---|---|
| `NOHELO` | The connection is not signed in. |
| `SIGNEDOUT` | The session of the connection was ended elsewhere. |
| `NOPLAYER` | No account has that name. |
| `NAMEINUSE`, `RESERVED`, `NAMERULE` | The name is taken, is a reserved word, or does not follow the rule for names. |
| `REFUSED` | The server's input check did not accept the text, such as a name that holds a word on the operator's list, or a machine line for `PROFILE SET machine` that the operator's own check refused. The text is always `The system did not accept that input.` and never says why (docs/accounts.md, Blocked words). |
| `WRONG`, `LOCKED` | A wrong answer, and a name that is locked after too many. `LOCKED` has `wait=N`. |
| `NOKEY` | A sign-in key was refused, or a key to delete does not exist. |
| `NOAUTH` | The server signs in without a password, so the request has nothing to do. |
| `NOSESSION` | The session id is unknown, expired or ended. |
| `SUSPENDED` | The name is suspended. |
| `CANNOT`, `NEWPASS`, `AGREE` | The client said with `caps=` that it cannot show the next step. `AGREE` also ends a sign-up after three answers that were not `yes`, `no` or `show` (The agreement step, below). |
| `CANCELLED`, `PAUSED`, `NOMAIL` | The sign-up was declined, is paused, or its mail could not be sent. |
| `NOTFRONTEND` | The request is only for server extensions, or for one of them. |
| `NOTPUBLIC` | The request is only for the public port. |
| `GATEWAY` | The address is not a dial-in gateway. |

**Games and tables.**

| Code | Meaning |
|---|---|
| `NOGAME` | The server does not host the game, or the game at the table is not running. |
| `NORULES` | The game has no such ruleset. |
| `NOSTAGE` | The game has no staged turns. |
| `NOTABLE` | No such table. |
| `NOTAT` | The player neither sits nor watches at the table. |
| `NOTSEATED` | The request is for a seated player. |
| `STATE` | The request does not fit the state of the table, the sign-in or the connection. |
| `CLOSED`, `TAKEN`, `PRIVATE`, `FULL` | The table is not open, the seat is taken or held, the table is private, or a limit on tables or watchers was reached. |
| `ILLEGAL` | The game refuses the move. The text says why. |
| `RANGE` | The number is after the table's newest event. |
| `NOINVITE`, `NOIGNORE`, `SELF` | No such invitation, the player is not on the ignore list, or the request names the player themselves. |
| `MUTED`, `CHATOFF`, `PRESET` | Chat is refused (Chat modes, above). |
| `NOPROTO` | The service was not declared on this connection. |
| `BADKEY`, `BADVALUE` | A key or value that the data request does not take. |
| `NOSCORES` | The operator turned the leaderboard off. |

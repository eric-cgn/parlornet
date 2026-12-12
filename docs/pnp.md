# ParlorNet Protocol (PARLORNET/1): a guide for frontend writers

This guide is for people writing their own frontend for ParlorNet. A frontend is a program that connects to a parlor (a ParlorNet server) and lets a player sign in, find a table and play. The guide covers the native protocol, PARLORNET/1, in two parts.

- **Part 1, the server protocol.** It covers what every frontend needs whatever the game: connecting, signing in, the lobby, tables, events, moves, the turn clock, chat, commands and errors.
- **Part 2, the games.** It has one chapter for each of the ten games this server hosts. Each chapter says what the board lines mean, how to write a move, which events the game makes, what is hidden from whom, and shows a short game.

[protocol.md](protocol.md) is the protocol's reference, [accounts.md](accounts.md) describes the sign-in dialog, and each game's type spec in [types/](types/) is the full contract for that game. This guide teaches the protocol with examples. Where it leaves something out, those documents have it.

## Part 1: the server protocol

### The sample sessions

Every sample session in this guide was recorded from a real server. `tools/pnp_examples.py` starts a local server with a fixed random seed, plays each session over the protocol and writes the transcript into this document. `tests/test_pnp_doc.py` plays every sample again against a fresh server and fails if any line from the server differs. The server in the samples is called `parlornet` and keeps nothing between sessions. So every sample starts on an empty server, and its first table is table 1.

A transcript line starts with a connection letter and a direction.

| Start | Meaning |
|---|---|
| `A>` | A line the frontend on connection A sends to the server. The line ending is not shown. A connection to the public port starts with `A> PARLORNET/1`. |
| `A<` | A line the server sends to connection A. The first one is the server's greeting. |
| `#` | A note on the session. It is not part of the session. |

Several letters in one sample are several connections, usually two players at one table. A frontend may send a request before the reply to the one before it has come, such as a wait and the `STOP` that ends it. The sample then shows the client lines in a row, and the server's lines for them come after both.

**TABs.** The fields of every line are separated by one TAB character, in both directions. This guide is plain ASCII, so a sample writes each TAB as the two characters `^I`. The line `MOVE^I1^Id3` is the three fields `MOVE`, `1` and `d3`, with a TAB between them. The `^I` is only for reading. The wire has the one byte 0x09. Everywhere else in this guide, in tables and in running text, the fields of a line are written with a space between them, and each such space is a TAB on the wire. A field may hold spaces, such as a chat line or a password. A TAB never appears inside a field, so a program cuts any line at its TABs and nothing else.

A sample line is at most 127 characters long, and each `^I` counts as one character.

Values that differ from run to run are written as placeholders in angle brackets. A placeholder stands for one word. The placeholders are `<secs>` (the seconds left on a turn clock), `<sid>` (a session id), `<key>` (a sign-in key), `<mailed>` (the temporary password from the latest mail), `<n>` (a wait in seconds), `<when>` (the time a turn was played), `<date>` (a day) and `<port>` (a port number). The protocol itself never uses `<` or `>`.

The passwords in the samples (`swordfish 1997` and the like) and the addresses at `example.org` are made up for this guide.

### Connecting

A frontend opens a TCP connection to the server's public port, **6501**. There is no TLS and no binary framing. The protocol is lines of 7-bit ASCII text.

**The frontend speaks first.** The first thing it sends is the line `PARLORNET/1`, the protocol's name and version. The ending of that line is the line ending it will use for the whole connection. The server sends nothing until it comes. Then the server answers with the greeting, and from then on it ends every line it sends with that same ending. Any of the four common endings works.

| After `PARLORNET/1` the frontend sends | The connection's line ending |
|---|---|
| CR, then LF | CR LF |
| CR alone | CR |
| LF, then CR | LF CR |
| LF alone | LF |

These are the rules for that first line.

- It must come within **20 seconds** of connecting.
- The server reads it in any case, so `parlornet/1` is the same.
- Up to **10 bytes** of anything before it are ignored, such as a stray Return or what a modem leaves on the line.
- After the CR or LF that follows the `1`, the server waits **250 milliseconds** for the other one. If it comes, the ending is the pair (CR LF or LF CR). If not, the ending is the single byte. Send a two-byte ending in one write, so both bytes arrive together.
- If the first line is not right, the server sends one error line, ending CR LF because no ending has been chosen, and closes the connection. Another version, such as `PARLORNET/2`, gets `ERROR VERSION wrong version`. Anything else gets `ERROR PROTOCOL wrong protocol`. That covers more than 10 bytes before `PARLORNET/1`, something that cannot become it (an HTTP request or a telnet negotiation), a byte after the `1` that is not CR or LF, and nothing in time. When the operator has set the address of a docs site, the line goes on with where the protocol is described, if it fits the line limit. An example is `ERROR PROTOCOL wrong protocol; see http://docs.parlornet.org/docs/protocol.html`.

After that, every line the frontend sends must end with exactly that ending. A line that ends any other way is refused with `ERROR NEWLINE lines end with CR LF here` (it names the connection's ending) and not carried out. A bare LF on a CR LF connection is one example. The connection stays open.

**A note for classic Mac C.** MPW and CodeWarrior swap the two escapes. In them `'\n'` is CR (13) and `'\r'` is LF (10). So `"\r\n"` in such a program sends LF CR, not CR LF. The server accepts that and answers in LF CR, so read its lines with the ending you chose. `"\n"` alone gives CR, the classic Mac ending.

These are the other rules for lines.

- A line is at most **127 characters**, and the line ending does not count. A TAB counts as one character. The server never sends a longer line, so a frontend can read into a 128-byte buffer, which holds a line and its terminating zero. A frontend that sends a longer line gets `ERROR TOOLONG` and the connection is closed.
- A request holds printable ASCII (0x20 to 0x7E) and TABs, and nothing else. Any other byte is `ERROR SYNTAX`.
- Fields are separated by a TAB and by nothing else. There is no quoting and no escape. A field may hold spaces, commas and `=`.
- Request names are words in upper case. The server takes them in any case and sends them in upper case.
- A field that is empty means "not given". An empty field at the end of a line is the same as no field, so a program leaves it off. An empty field in the middle keeps the place of an optional field that is skipped.
- An option is a field of the form `name=value`, split at the first `=`. The name is lower-case letters and digits. A request lists the options it takes. An option it does not know is `ERROR BADOPT`, and an option given twice is `ERROR SYNTAX`.
- Text that did not start as a protocol field has each TAB turned into four spaces when the server takes it in. That covers anything a person typed, the operator's site files and the text of a game. The server does this so that no TAB can break a line. A client does the same for what a person types into it.
- Names of players are 1 to 12 characters of `A`-`Z`, `a`-`z`, `0`-`9`, `_` and `-`. Table ids are numbers.

The **greeting** is one line.

    PARLORNET/1 name AUTH=signin SIGNUP=signup CHAT=mode [LABEL=label]

- `PARLORNET/1` is the protocol and its version. A frontend checks it before anything else.
- `name` is the server's short name. In the samples it is `parlornet`.
- `AUTH=` is the sign-in method, `none` or `password` (see Signing in).
- `SIGNUP=` is the sign-up method, which says how a new name gets an account. It is `none`, `password` (the player chooses one) or `email` (the server mails a temporary password).
- `CHAT=` is what players may say. It is `open` (any line), `preset` (only the phrases of the server's list, which `CHATMODE` returns) or `off`. A client that does not know the field ignores it, and a server without it is `open`.
- `LABEL=` appears only when the operator named the credential. A frontend shows it in place of its own word for the credential. An example is `LABEL=Club password`.

A server that is full sends `ERROR BUSY the parlor is full` (ending CR LF) as soon as the connection opens, without waiting for the first line, and closes it.

The samples in this guide use CR LF. Every public-port connection in them starts with `PARLORNET/1`, and the greeting is the reply to it.

### Requests and replies

After the greeting the frontend speaks again, and the server only answers. It sends nothing a frontend did not ask for, and there are no keepalives. Each request is one line. Each reply is any number of data lines followed by exactly one final line. The final line is one of these.

- `OK [fields]` means the request is done. Some requests put a value after `OK`, such as a table id, a seat or a number of events. `OK =` means a list has not changed (see The lobby).
- `ERROR code [text]` means the request is refused. The `code` is one upper-case word for programs. The text is for the player. The text may start with `wait=N`, the seconds to wait before trying again.
- `ASK field label [flags]` comes only while signing in, signing up or changing a password. The server wants a value.
- `MORE [n]` comes only when a reply is cut short. It says that more of the reply waits (see Paged replies).

A frontend sends a line, then reads lines until one has `OK`, `ERROR`, `ASK` or `MORE` as its first field. Data lines before it start with a word that says what they are, such as `GAME`, `TABLE`, `EVENT` or `INFO`. No data line starts with one of the four final words.

Before signing in a frontend may send `SIGNIN`, `REGISTER`, `ANSWER`, `GET`, `GAMES`, `RULES`, `SERVICES`, `TIME`, `TOP`, `CHATMODE`, `IDENTIFY`, `PAGE`, `MORE`, `STOP` and `BYE`. On the extension channel it may also send `SESSION` and `SOURCE`. Anything else is refused with `ERROR NOHELO`. This sample connects, reads the message of the day and the list of games, and signs in on a server with sign-in `none`.

```pnp greeting
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# Allowed before signing in: GET, GAMES and a few more.
A> GET^Imotd
A< TEXT^IWelcome to this parlor.
A< TEXT^IFinished tables are kept for a day.
A< OK
A> GAMES
A< GAME^Ibackgammon/1^Istandard^IBackgammon^I2^I2^Istaged
A< GAME^Icannonfire/1^Iclassic^ICannon Fire^I2^I8^Inomoves,drop
A< GAME^Icheckers/1^Iamerican^ICheckers^I2^I2^Istaged
A< GAME^Idotsandboxes/1^Istandard^IDots and Boxes^I2^I4^Idrop
A< GAME^Idotsandboxes/1^Imajority^IDots and Boxes^I2^I4^Idrop
A< GAME^Ifiveinarow/1^Ifreestyle^IFive in a Row^I2^I2^Inomoves
A< GAME^Ifiveinarow/1^Istandard^IFive in a Row^I2^I2^Inomoves
A< GAME^Igridwords/1^Istandard^IGrid Words^I2^I4^Inomoves
A< GAME^Imancala/1^Ikalah^IMancala^I2^I2
A< GAME^Imancala/1^Ioware^IMancala^I2^I2
A< GAME^Inavalcombat/1^Iclassic^INaval Combat^I2^I2
A< GAME^Inavalcombat/1^Ibatnav^INaval Combat^I2^I2
A< GAME^Inavalcombat/1^Isalvo^INaval Combat^I2^I2
A< GAME^Ireversi/1^Istandard^IReversi^I2^I2
A< GAME^Irummytile/1^Istandard^IRummy Tile Classic^I2^I4^Istaged,nomoves,drop
A< OK
# Anything else needs a sign-in first.
A> LIST
A< ERROR^INOHELO^Isign in first
# Sign-in none: the name alone. A name with no account is refused.
A> SIGNIN^Iann
A< ERROR^INOPLAYER^Ino account named ann here
# Sign-up none: a free name is made and signed in.
A> REGISTER^Iann
A< OK^I-
A> SIGNIN^Iann
A< ERROR^ISTATE^Iyou are already signed in
A> LIST
A< TAG^I1
A< OK
```

`BYE` ends the connection. The server answers `OK` and then closes it. A connection that sends nothing for 15 minutes gets `ERROR IDLE closing` and is closed. A connection has 5 minutes to sign in, counted from connecting or from signing out, whatever it sends in that time. After that it gets `ERROR IDLE closing: sign in within 5 minutes of connecting` and is closed. Once signed in, a connection may stay in the lobby or at a table as long as it keeps talking to the server. Closing the connection, or losing it, does not leave a table or resign a game.

### Paged replies

Most replies are a few lines, but some are long. The list of games, a list of tables and the board of a game with its legal moves can each run to a few kilobytes. A frontend with little memory can ask for long replies in parts, so it never holds more than one part at a time. On the public port, `PAGE bytes` sets the most bytes in one part. Each line counts with its line ending. Any number from 1 to 65535 is valid. A part always holds at least one whole line, so a very small number still makes progress. Paging is off until a frontend asks for it, and `PAGE 0` turns it off again.

A reply that fits in one part comes whole, as it always does. A longer one comes as a part of whole lines that ends with the line `MORE`. The `MORE` line counts toward the size of the part. The frontend sends the request `MORE` for the next part, and the last part ends with the reply's own final line. So with paging on, a frontend reads a part until a line that starts with `OK`, `ERROR`, `ASK` or `MORE`. Any other request drops the rest of the reply, and the server answers that request as usual. `MORE` with nothing waiting is `ERROR STATE`.

A cut can fall after any line, including inside the lines that follow an `EVENT` line. A frontend that stops reading in the middle of such a body has not read that event. It keeps its own number from before the event, and it asks again later (see Reading a table). The reply to a request that changes something is cut like any other. The request took effect when the server ran it. The frontend reads on with `MORE`, or sends its next request, and it never sends the first request again.

A list reply can also end with `MORE n` when the request named a number of rows, and `n` says how many rows are left (see The lobby). It is the same mechanism. [protocol.md](protocol.md) has the full rules.

```pnp paging
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
# Parts of at most 512 bytes, each line counted with its CR LF.
A> PAGE^I512
A< OK
# The list of games is longer than a part: whole lines, then MORE.
A> GAMES
A< GAME^Ibackgammon/1^Istandard^IBackgammon^I2^I2^Istaged
A< GAME^Icannonfire/1^Iclassic^ICannon Fire^I2^I8^Inomoves,drop
A< GAME^Icheckers/1^Iamerican^ICheckers^I2^I2^Istaged
A< GAME^Idotsandboxes/1^Istandard^IDots and Boxes^I2^I4^Idrop
A< GAME^Idotsandboxes/1^Imajority^IDots and Boxes^I2^I4^Idrop
A< GAME^Ifiveinarow/1^Ifreestyle^IFive in a Row^I2^I2^Inomoves
A< GAME^Ifiveinarow/1^Istandard^IFive in a Row^I2^I2^Inomoves
A< GAME^Igridwords/1^Istandard^IGrid Words^I2^I4^Inomoves
A< GAME^Imancala/1^Ikalah^IMancala^I2^I2
A< GAME^Imancala/1^Ioware^IMancala^I2^I2
A< MORE
# MORE brings the next part. The last part ends with the reply's own final line.
A> MORE
A< GAME^Inavalcombat/1^Iclassic^INaval Combat^I2^I2
A< GAME^Inavalcombat/1^Ibatnav^INaval Combat^I2^I2
A< GAME^Inavalcombat/1^Isalvo^INaval Combat^I2^I2
A< GAME^Ireversi/1^Istandard^IReversi^I2^I2
A< GAME^Irummytile/1^Istandard^IRummy Tile Classic^I2^I4^Istaged,nomoves,drop
A< OK
A> GAMES
A< GAME^Ibackgammon/1^Istandard^IBackgammon^I2^I2^Istaged
A< GAME^Icannonfire/1^Iclassic^ICannon Fire^I2^I8^Inomoves,drop
A< GAME^Icheckers/1^Iamerican^ICheckers^I2^I2^Istaged
A< GAME^Idotsandboxes/1^Istandard^IDots and Boxes^I2^I4^Idrop
A< GAME^Idotsandboxes/1^Imajority^IDots and Boxes^I2^I4^Idrop
A< GAME^Ifiveinarow/1^Ifreestyle^IFive in a Row^I2^I2^Inomoves
A< GAME^Ifiveinarow/1^Istandard^IFive in a Row^I2^I2^Inomoves
A< GAME^Igridwords/1^Istandard^IGrid Words^I2^I4^Inomoves
A< GAME^Imancala/1^Ikalah^IMancala^I2^I2
A< GAME^Imancala/1^Ioware^IMancala^I2^I2
A< MORE
# Any other request drops the rest of the list and is answered as usual.
A> LIST
A< TAG^I1
A< OK
# Nothing is waiting for MORE now.
A> MORE
A< ERROR^ISTATE^Ino reply is waiting for MORE
# Any size from 1 is valid. A part always holds at least one line.
A> PAGE^I1
A< OK
A> GET^Imotd
A< TEXT^IWelcome to this parlor.
A< MORE
A> MORE
A< TEXT^IFinished tables are kept for a day.
A< MORE
A> MORE
A< OK
# The largest size is 65535.
A> PAGE^I70000
A< ERROR^ISYNTAX^IPAGE 0, or PAGE bytes from 1 to 65535
# PAGE 0 turns paging off.
A> PAGE^I0
A< OK
```

`STOP` ends a wait or a long reply that is outstanding. Reading a table shows a wait ended by `STOP`.

### Signing in

Two requests start it, both before signing in.

- `SIGNIN name [caps=kinds] [key=key] [password=text]` signs in only. If the name has an account, the server checks the credential of its sign-in method. If not, the reply is `ERROR NOPLAYER` and nothing is made.
- `REGISTER name [caps=kinds]` signs up only. It runs the sign-up method's steps for a name that has no account. A taken name is `ERROR NAMEINUSE`. The words `new` and `guest`, which some frontends take at their login prompt, are `ERROR RESERVED` for everyone. So are the bot's names, `bot` and `bot1` to `bot3`, for `SIGNIN` too (see The bot, below).

Under sign-in `none` a name needs no credential, but a new name still has to be made. A program signs in with `SIGNIN name`. If the reply is `ERROR NOPLAYER`, it sends `REGISTER name`, which makes the account and signs it in. The first sample above shows both.

Each request can start a dialog that the server drives one step at a time. These are the kinds of step.

| Line | Meaning | What a frontend does |
|---|---|---|
| `INFO text` | A line to show the player, at most 73 characters. `INFO` alone is a blank line. These come before an `ASK`. | Show it. |
| `ASK field label` | The server wants a value. `label` is what to show. It is one field and may hold spaces. | Show the label, read a line, send `ANSWER field value`. |
| `ASK ... secret` | The same, but the value must not be echoed, such as a password. | Read without echo. |
| `ASK ... yn` | A yes or no question. | Send `ANSWER field y` or `ANSWER field n`. |
| `ASK agree label` | The agreement question at sign-up. It is a plain text question. | Send `ANSWER agree yes`. Only the word `yes` agrees (docs/protocol.md, The agreement step). |
| `ASK ... cred` | It asks for the account's credential, or for a password being chosen at sign-up. | A frontend that took a password at its own login screen may answer this question with it, and no other. |
| `ASK ... new` | A new password is being chosen. | Never answer it with a password kept from a login screen unless it is also flagged `cred`, which happens at a sign-up. A password manager may offer to make one. |
| `OK -` | Signed in. | Go to the lobby. |
| `ERROR code text` | Refused. | Show the text. A `wait=N` at its start is for programs. |

**The agreement question.** When the site has a terms page, or the operator has set a minimum age, a sign-up asks one more question after the others and before it makes the account. The question is a few `INFO` lines of at most 38 characters, so they fit a 40-column screen, and then `ASK agree label` with no flags. The label is `Type yes to agree to the terms`. The server sends the words, and a frontend shows them as they come. Only `ANSWER agree yes` agrees, in any case. `ANSWER agree no`, `ANSWER agree n` and an empty answer end the sign-up with `ERROR CANCELLED`, and nothing is made. Any other answer is asked again, and the third such answer ends the sign-up with `ERROR AGREE`. A connection that reads long texts a part at a time, which means it sent `PAGE` with a size or `caps=` with `m`, gets the label `Type yes to agree to the terms or show` when the server holds the terms page's text. `ANSWER agree show` then answers with the terms page as `TEXT` lines, and the question comes again. A frontend that declared with `caps=` that it cannot show text or `INFO` lines gets `ERROR AGREE` in place of the question.

The flags come in that order after the label: `secret`, `yn`, `cred`, `new`. `ANSWER field value` answers the last `ASK`. It carries the field word as the server sent it, and then the value as one field. A password may hold spaces, but not at either end. It has 8 to 28 printable ASCII characters.

A frontend that shows every `INFO` line and every label, and sends back what the player types, can sign up and sign in under every method without knowing which one is in use. The operator chooses one sign-in method and one sign-up method. The pairs that work are `none` and `none`, `password` and `password`, and `password` and `email`.

**What the frontend can show.** A frontend that cannot show some kinds of step says which kinds it can show with the option `caps=` on `SIGNIN` or `REGISTER`. The value is letters, one for each kind. `t` is an ordinary text question, `s` is a secret one, `y` is a yes or no question, `i` is `INFO` lines and `m` is a long text read a page at a time. Without `caps=` the first four are assumed. The letter `m` is never assumed. When the next step needs a kind the frontend did not name, the server refuses it with `ERROR CANNOT` instead of sending it, as at the end of the first sample below. `INFO` lines that only help, such as "Forgot it? Answer reset ...", go to a frontend without `i` anyway, and it may skip them. Only lines that the player needs before the question make `i` necessary.

**Sign-in `none`** asks nothing. `SIGNIN name` answers `OK -` for a name that has an account, and `REGISTER name` makes one. Anyone may use any name. It is for a LAN or a club night.

**Sign-in `password`, sign-up `password`.** A new name chooses a password and types it again. A password has 8 to 28 printable ASCII characters, and spaces are allowed inside. It uses at least three of four kinds of character: lowercase letters, capital letters, digits and symbols. A known name is asked for its password. `PASSWORD` changes the password. The server asks for the current one, a new one and the new one again, and the player's other sessions end. A wrong password is refused with `ERROR WRONG`. The third in a row locks the name for a minute with `ERROR LOCKED` (see Lockouts below).

```pnp signup-password
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# A free name under sign-up password: choose a password.
A> REGISTER^Ibo
A< INFO^INew account bo: choose a password.
A< INFO^IA password needs at least 8 characters (at most 28) and at least three of
A< INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
A< ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
# Too short: the question comes again, with the reason.
A> ANSWER^Ipassword^Ishort
A< INFO^IThat password is too short. A password needs at least 8 characters (at
A< INFO^Imost 28) and at least three of these four kinds: lowercase letters,
A< INFO^Icapital letters, digits and symbols.
A< ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
A> ANSWER^Ipassword^Iswordfish 1997
A< ASK^Iconfirm^IType it again^Isecret^Icred^Inew
# The two do not match: start the choice again.
A> ANSWER^Iconfirm^Iswordfish 1996
A< INFO^IThe two did not match. A password needs at least 8 characters (at most
A< INFO^I28) and at least three of these four kinds: lowercase letters, capital
A< INFO^Iletters, digits and symbols.
A< ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
A> ANSWER^Ipassword^Iswordfish 1997
A< ASK^Iconfirm^IType it again^Isecret^Icred^Inew
A> ANSWER^Iconfirm^Iswordfish 1997
A< OK^I-
# Change the password: the current one, a new one, the new one again.
A> PASSWORD
A< ASK^Icurrent^ICurrent password^Isecret
A> ANSWER^Icurrent^Iswordfish 1997
A< INFO^IA password needs at least 8 characters (at most 28) and at least three of
A< INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
A< ASK^Ipassword^INew password^Isecret^Inew
A> ANSWER^Ipassword^Itwo swordfish 1998
A< ASK^Iconfirm^IType it again^Isecret^Inew
A> ANSWER^Iconfirm^Itwo swordfish 1998
A< OK
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# Signing in on another connection.
B> SIGNIN^Ibo
B< ASK^Ipassword^IPassword^Isecret^Icred
B> ANSWER^Ipassword^Itwo swordfish 1998
B< OK^I-
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# Wrong passwords: two are only refused, the third locks the name for a minute.
C> SIGNIN^Ibo
C< ASK^Ipassword^IPassword^Isecret^Icred
C> ANSWER^Ipassword^Iswordfish 1997
C< ERROR^IWRONG^IWrong password. Try again.
C> SIGNIN^Ibo
C< ASK^Ipassword^IPassword^Isecret^Icred
C> ANSWER^Ipassword^Iswordfish 1997
C< ERROR^IWRONG^IWrong password. Try again.
C> SIGNIN^Ibo
C< ASK^Ipassword^IPassword^Isecret^Icred
C> ANSWER^Ipassword^Iswordfish 1997
C< ERROR^ILOCKED^Iwait=60 Wrong password. Try again in 60 seconds.
# While it is locked (no address on file), nothing is checked.
C> SIGNIN^Ibo
C< ERROR^ILOCKED^Iwait=<n> Too many wrong answers for bo. Try again in <n> seconds.
# Sign out; the connection can sign in again.
A> SIGNOUT
A< OK^I1
D> PARLORNET/1
D< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# A client that cannot hide what is typed says so with caps=.
D> REGISTER^Icy^Icaps=ti
D< ERROR^ICANNOT^Ithis client cannot show the next step. Use the web or telnet.
```

A question that is asked again, after a password that was too short or two that did not match, has no `cred` flag. A password the frontend took at its own login screen answers only the first credential question, never a repeated one.

**Sign in and sign up apart.** `SIGNIN` never makes an account and `REGISTER` never signs in, so a mistyped name at a sign-in cannot become a new account. The server never tells whether an email address is in use.

```pnp signin-signup
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# Sign in only: a name with no account is refused; nothing is made.
A> SIGNIN^Ibo
A< ERROR^INOPLAYER^Ino account named bo here
# Sign up only: the sign-up method's steps for a new name.
A> REGISTER^Ibo
A< INFO^INew account bo: choose a password.
A< INFO^IA password needs at least 8 characters (at most 28) and at least three of
A< INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
A< ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
A> ANSWER^Ipassword^Iswordfish 1997
A< ASK^Iconfirm^IType it again^Isecret^Icred^Inew
A> ANSWER^Iconfirm^Iswordfish 1997
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# A taken name is refused; REGISTER never signs in.
B> REGISTER^Ibo
B< ERROR^INAMEINUSE^Ithe name bo is taken. Choose another.
# Signing in.
B> SIGNIN^Ibo
B< ASK^Ipassword^IPassword^Isecret^Icred
B> ANSWER^Ipassword^Iswordfish 1997
B< OK^I-
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# Words some frontends take at their login prompt are reserved.
C> REGISTER^Iguest
C< ERROR^IRESERVED^Iguest is a reserved word here. Choose another name.
```

**Signing in with one request.** A frontend that already holds the credential sends it with `SIGNIN`, and the server asks nothing.

- `key=` carries a sign-in key (see Staying signed in). The reply is `OK -` when the server takes the key and `ERROR NOKEY` when it refuses it.
- `password=` answers the password question up front. The reply is `OK -` when it signs in. When the password is wrong, the reply is `ERROR WRONG` or `ERROR LOCKED`, as it is after an `ANSWER`. The sign-in is over then. A frontend that wants to try again sends a new `SIGNIN`.
- With both, the server tries the key first and uses the password only when the key is refused.
- Under sign-in `none` the server ignores both.
- `REGISTER` takes `caps=` only. Any other option is `ERROR BADOPT`.

The server never logs, stores or repeats a key or a password. A refused option is answered without its value.

```pnp signin-one-request
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# bo makes an account.
A> REGISTER^Ibo
A< INFO^INew account bo: choose a password.
A< INFO^IA password needs at least 8 characters (at most 28) and at least three of
A< INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
A< ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
A> ANSWER^Ipassword^Iswordfish 1997
A< ASK^Iconfirm^IType it again^Isecret^Icred^Inew
A> ANSWER^Iconfirm^Iswordfish 1997
A< OK^I-
# A key for the program to keep in place of the password.
A> KEY^INEW^IApple IIe
A< OK^I<key>
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# A saved key signs in with one request: nothing is asked.
B> SIGNIN^Ibo^Ikey=<key>
B< OK^I-
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# So does the password, for a program that took it at its own login screen.
C> SIGNIN^Ibo^Ipassword=swordfish 1997
C< OK^I-
D> PARLORNET/1
D< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# With both, the password is tried when the key is refused.
D> SIGNIN^Ibo^Ikey=nosuchkey^Ipassword=swordfish 1997
D< OK^I-
E> PARLORNET/1
E< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# A wrong password is refused as at the question. The sign-in is over, and it starts again with a new SIGNIN.
E> SIGNIN^Ibo^Ipassword=two swordfish 1998
E< ERROR^IWRONG^IWrong password. Try again.
E> SIGNIN^Ibo
E< ASK^Ipassword^IPassword^Isecret^Icred
E> ANSWER^Ipassword^Iswordfish 1997
E< OK^I-
F> PARLORNET/1
F< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# A key the server does not take is refused. Nothing is asked, and the refusal counts as a wrong answer.
F> SIGNIN^Ibo^Ikey=nosuchkey
F< ERROR^INOKEY^IThis computer was signed out. Sign in again
G> PARLORNET/1
G< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# An option the request does not know is refused. The refusal never repeats a value.
G> SIGNIN^Ibo^Icolour=red
G< ERROR^IBADOPT^Ithe option colour is not known here
```

**Sign-in `password`, sign-up `email`.** This is how parlornet.org signs players up. The player gives an email address. The server then makes a pending account and mails it a temporary password of three groups of four letters and digits, such as `abcd-efgh-jkmn`. The password works for 24 hours, and case, spaces and dashes do not matter when it is typed. The dialog goes on with a question for that password, so a player can type it at once or sign in with it later. The first sign-in with it confirms the account and asks straight away for a password of the player's own, typed twice. Only then is the player signed in. A pending account that nobody signs into within 24 hours is deleted, and its name is free again.

```pnp signup-email-password
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=email^ICHAT=open
# A free name under sign-up email: give an address.
A> REGISTER^Iuna
A< INFO^INew account: una.
A< INFO^IWe email you a password to sign in with. Then you choose your own.
A< ASK^Iemail^IEmail address
A> ANSWER^Iemail^Iuna@example.org
A< INFO^IWe emailed a password for una to una@example.org.
A< INFO^IIt works for 24 hours. Type it here, or sign in with it later.
A< INFO^IThe email may take a while.
A< INFO^IYou can ask again after 7 days.
A< ASK^Ipassword^IPassword from the email^Isecret
# The temporary password from the mail. It confirms the account, and a password of the player's own comes next.
A> ANSWER^Ipassword^I<mailed>
A< INFO^IThat was a temporary password. Choose a password of your own now.
A< INFO^IA password needs at least 8 characters (at most 28) and at least three of
A< INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
A< ASK^Ipassword^INew password^Isecret^Inew
# Not the temporary one again.
A> ANSWER^Ipassword^I<mailed>
A< INFO^IChoose a password of your own, not the one we emailed. A password needs
A< INFO^Iat least 8 characters (at most 28) and at least three of these four
A< INFO^Ikinds: lowercase letters, capital letters, digits and symbols.
A< ASK^Ipassword^INew password^Isecret^Inew
A> ANSWER^Ipassword^Iswordfish 1997
A< ASK^Iconfirm^IType it again^Isecret^Inew
A> ANSWER^Iconfirm^Iswordfish 1997
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=email^ICHAT=open
# Signing in another time.
B> SIGNIN^Iuna
B< INFO^IForgot your password? Answer reset and we email you a new one.
B< ASK^Ipassword^IPassword^Isecret^Icred
# A forgotten password: a temporary one goes to the address on file.
B> ANSWER^Ipassword^Ireset
B< INFO^IWe emailed a new password to the address on file.
B< INFO^IIt works for 24 hours. Your old password works until you use it.
B< INFO^IType the new one here, or sign in with it later.
B< ASK^Ipassword^IPassword^Isecret
B> ANSWER^Ipassword^I<mailed>
B< INFO^IThat was a temporary password. Choose a password of your own now.
B< INFO^IA password needs at least 8 characters (at most 28) and at least three of
B< INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
B< ASK^Ipassword^INew password^Isecret^Inew
B> ANSWER^Ipassword^Itwo swordfish 1998
B< ASK^Iconfirm^IType it again^Isecret^Inew
B> ANSWER^Iconfirm^Itwo swordfish 1998
B< OK^I-
```

An address that already has a name on the server gets a notice by mail instead of a password. The dialog goes on exactly as for a free address, so the answer never tells whether an address is in use.

A frontend that cannot ask a further question after its login screen cannot choose the new password. That is a frontend that sent `caps=` without `t` and `i`. Its sign-in with a temporary password is refused with `ERROR NEWPASS`, and the text says to sign in on the web or by telnet first. The temporary password still confirms the account, and it keeps working there until its time is up.

**Sign-up limits.** An address gets one sign-up email, the password or that notice, and then none for a while. The wait is 7 days by default. A sign-up that gives the address again in that time gets the same lines as one whose mail went, but no mail goes and nothing signs in to that account. At most a set number of pending accounts may wait at once, 60 by default. While they are all taken, a new sign-up is refused before anything is asked, and one that waited at its address question is refused there.

    ERROR BUSY wait=1740 Too many sign-ups in progress. Try again in 29 minutes.

A pending account holds its name, so another sign-up for that name is `ERROR NAMEINUSE` until the account is confirmed or deleted.

**Forgotten passwords.** When the server asks for the password of an account that has an address on file, an `INFO` line says so. Answering `reset` (`ANSWER password reset`) mails a new temporary password to that address, as in the sample above. It works like the sign-up's. It is good for 24 hours, and signing in with it asks for a new password. The old password keeps working until the temporary one is used. It is the same dialog, so a frontend needs nothing special for it. An account without an address is recovered by the operator, whose reset gives a temporary password to pass on and stops the old one.

### Lockouts

Every wrong password counts against the name. The first two are only refused with `ERROR WRONG Wrong password. Try again.`. After the third the name is locked for 1 minute, and after the fifth for 15 minutes. The wait keeps growing to at most 4 hours. The refusal says how long, both for programs and for people.

    ERROR LOCKED wait=60 Wrong password. Try again in 60 seconds.

While a name is locked, `SIGNIN name` is refused at once with `ERROR LOCKED wait=N ...`. There is one exception. If the account has an address on file or a temporary password, the question is still asked, with a note that sign-in waits. Until the wait is over only `reset` and a temporary password are checked. Besides each name's own count, wrong answers from an address the player has not signed in from lately count against that address and against the whole server. They are refused with `ERROR LOCKED` or `ERROR BUSY` and a `wait=`. Sign-ups started from one address are limited too (`ERROR BUSY wait=600 ...`). A frontend never needs to count anything itself. It shows the text, and a program waits `wait=N` seconds before trying again.

### Sessions

A successful sign-in makes a **session**.

- **On the public port** the session lasts as long as the connection. The final line is `OK -`, there is no id, and a frontend that reconnects signs in again.
- **On the extension channel** the final line is `OK sid`, where `sid` is a session id of 22 characters. The channel is port 6590. It is reachable only by server extensions such as the web site and the telnet server, over TLS 1.3 with a key the operator enrolled for each. Another connection of the same server extension can take the session up with `SESSION sid`, which answers `OK name`. This is how the web site keeps a player signed in across page loads. A session id is never shown to a player. It is a handle for the server extension and not a credential.

`SOURCE address` comes only on the extension channel, before `SIGNIN`. It gives the address of the player the connection serves, so the per-address limits apply to the player and not to the server extension. `SIGNOUT` ends the current session (`OK 1`). `SIGNOUT all` ends every session of the player, live connections included (`OK n`, the number ended). A connection whose session was ended elsewhere gets `ERROR SIGNEDOUT` once, and is then signed out. A session also ends by default after 2 hours unused when resuming, or 24 hours in all. It ends too when the password changes or the operator suspends, resets or deletes the account.

```pnp sessions
# X, Y and Z are server extension connections (the extension channel, TLS 1.3 with a key);
# the server greets them at once. A is a connection to the public port, which starts with PARLORNET/1.
X< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# A server extension names the client it serves.
X> SOURCE^I192.0.2.7
X< OK
# The session id comes back on the OK line.
X> REGISTER^Iann
X< OK^I<sid>
Y< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# Another connection of the same server extension resumes it.
Y> SESSION^I<sid>
Y< OK^Iann
Y> LIST
Y< TAG^I1
Y< OK
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# The public port has no sessions to resume.
A> SESSION^I<sid>
A< ERROR^INOTFRONTEND^ISESSION is only for server extensions
# Ending the session signs out every connection that holds it.
Y> SIGNOUT
Y< OK^I1
X> LIST
X< ERROR^ISIGNEDOUT^Iyour session has ended. Sign in again.
Z< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
Z> SESSION^I<sid>
Z< ERROR^INOSESSION^Ithere is no such session. Sign in again.
```

A frontend on the public port can ignore `SESSION` and `SOURCE`, but it may meet `ERROR SIGNEDOUT`. That happens after `SIGNOUT all` from another place, or a password change.

### Staying signed in

A player can choose **Stay signed in** in a frontend that can keep a little data of its own, such as the 8-bit program on its disk or a browser in a cookie. It is a feature of the server, and every frontend uses the same requests for it. A frontend that cannot keep anything does not offer it. Telnet is one of those, because a telnet program has nowhere to keep a key.

- **Getting a key.** With the setting on, the frontend sends `KEY NEW [label]` right after the player signs in with the password, on the same connection. The reply is `OK key`, a sign-in key of 22 characters like a session id. The frontend keeps the key in place of the password and never shows it. The label is up to 32 characters, such as `Apple IIe`. Without one, the server uses the machine the frontend named with `IDENTIFY MACHINE`, then the program it named with `IDENTIFY PROGRAM`.
- **Signing in with it.** Next time the frontend sends `SIGNIN name key=key`. That signs in as the password would, and the player is asked nothing.
- **When the key is refused.** `ERROR NOKEY` means the server does not take that key any more. It was forgotten, it expired or the password changed. The frontend then forgets the key and asks for the password with a new `SIGNIN name`. A refused key counts as one wrong answer toward the name's lockout (see Lockouts), so a frontend should not try it twice.
- **Signing out** with `SIGNOUT` always forgets the key that session signed in with or was given, whatever the setting, and the frontend forgets its copy. `SIGNOUT all` forgets every key of the player. A frontend that stays signed in closes its connection without `SIGNOUT`, with `BYE` or by hanging up, when the player leaves without signing out.
- **The player's list.** `KEY LIST` lists the player's keys, one `KEY n made used here label` line each, and then `OK count`. Both `made` and `used` are days. `here` marks the key this session signed in with, and `-` marks the others. `KEY DELETE n` forgets one key and `KEY DELETE all` forgets every key. `KEY DELETE` alone forgets the key of this session without signing out, which is what a frontend sends when the player turns the setting off. A session that signed in with a key that is forgotten ends.
- **Expiry and the rest.** A key unused for 90 days expires (the setting `keys.idle_secs`). A password change, a recovery by mail and the operator's reset forget every key. A key works only where it was given, which is the public port or the server extension that asked for it. A player can hold at most 20 keys (`ERROR LIMIT`). Under sign-in `none` there is nothing to keep (`ERROR NOAUTH`).

```pnp stay-signed-in
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# bo makes an account on his Apple IIe, with Stay signed in on.
A> REGISTER^Ibo
A< INFO^INew account bo: choose a password.
A< INFO^IA password needs at least 8 characters (at most 28) and at least three of
A< INFO^Ithese four kinds: lowercase letters, capital letters, digits and symbols.
A< ASK^Ipassword^IChoose a password^Isecret^Icred^Inew
A> ANSWER^Ipassword^Iswordfish 1997
A< ASK^Iconfirm^IType it again^Isecret^Icred^Inew
A> ANSWER^Iconfirm^Iswordfish 1997
A< OK^I-
# The program names the machine; the key is labeled with it.
A> IDENTIFY^IMACHINE^IApple IIe
A< OK
# Right after the password, the key for this computer. The program keeps it, never the password.
A> KEY^INEW
A< OK^I<key>
# The computers where bo stays signed in.
A> KEY^ILIST
A< KEY^I1^I<date>^I<date>^Ihere^IApple IIe
A< OK^I1
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# Another day: the key signs in with one request, and nothing is asked.
B> SIGNIN^Ibo^Ikey=<key>
B< OK^I-
# Signing out forgets the key, on the server and in the program.
B> SIGNOUT
B< OK^I1
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=password^ISIGNUP=password^ICHAT=open
# A key the server no longer has is refused, and counts as a wrong answer.
C> SIGNIN^Ibo^Ikey=<key>
C< ERROR^INOKEY^IThis computer was signed out. Sign in again
# The program forgets it and asks for the password.
C> SIGNIN^Ibo
C< ASK^Ipassword^IPassword^Isecret^Icred
C> ANSWER^Ipassword^Iswordfish 1997
C< OK^I-
# Stay signed in is still on, so this sign-in gets a new key. A label may come with the request.
C> KEY^INEW^IApple IIe
C< OK^I<key>
C> KEY^ILIST
C< KEY^I2^I<date>^I<date>^Ihere^IApple IIe
C< OK^I1
# Forget every key: no computer stays signed in as bo.
C> KEY^IDELETE^Iall
C< OK^I1
C> KEY^ILIST
C< OK^I0
```

### The lobby

`GET motd` returns the operator's message of the day as `TEXT text` lines, at most 73 characters of text each, and then `OK`. A blank line is `TEXT` alone. `GET terms` returns the terms page the same way. A server with no such text answers `OK` alone.

`TIME` is for frontends on machines with no clock. It answers one line and then `OK`.

    TIME secs now left=rem call=rem month=rem

`secs` is how long the player has been signed in, in whole seconds. `now` is the server's time in UTC, such as `TIME 754 2026-11-24T21:05:33Z left=unl call=unl month=unl`. On the public port `secs` counts from this connection's sign-in. On the extension channel it counts from the sign-in that started the session, whichever connection asks. Before signing in it is 0. Each `rem` is whole seconds, or `unl` for no limit. `left` is the time this connection has left, which is the smallest of its limits. `call` is the time the call has left, and `month` is the time the player has left this month. A call through a dial-in gateway has these limits (protocol.md, Time allowance). `TIME` is allowed before signing in and is not activity, so a frontend can send it with its regular lobby poll and count the seconds between polls itself.

A frontend that shows the time signed in shows the time left after it, as "12m onl 63m rem", or "12m onl unl rem" when there is no limit (design.md, Time). On a connection with a limit, a reply may start with an `INFO` line that belongs to no request. That is the server's notice at 5 minutes and at 1 minute left, such as `INFO This call ends in 5 minutes.`, and the frontend shows it. When the time runs out, `ERROR LIMIT` comes without a request and the server closes the connection.

`GAMES` lists the games this server hosts, one line for each ruleset.

    GAME type/ver rules name minplayers maxplayers [flags]

`name` is the display name, such as `Five in a Row`. The flags are a comma-separated list. `staged` means a turn is several steps, ended with `END`. `nomoves` means the server gives no list of legal moves, so use `CHECK`. `drop` means that in a game of three or more, one seat can leave and the others play on. The first sample in this guide shows the full list.

`RULES type rules` gives a ruleset's static data without a table, as `RULE` lines. They are the lines that the first event of a table of that ruleset has as its body (see Reading a table). A game that has no static data answers `OK` alone.

`SERVICES` lists what the server offers, as `SERVICE key port name [description]` lines. The keys `DOCS`, `TERMS` and `AGREE` are reserved and have the port 0. The first is the address of the documentation, the second the address of the terms page, and the third the agreement question that a sign-up asks. The other lines name a protocol the server speaks, with its port.

```pnp rules-services
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# A ruleset's static data without a table: the lines that the first event of a table has.
A> RULES^Ireversi^Istandard
A< RULE^IBRD^I8^I8
A< OK
A> RULES^Imancala^Ioware
A< RULE^IBRD^I6
A< OK
A> RULES^Ireversi^Ifancy
A< ERROR^INORULES^Iunknown ruleset
# The services this server offers. The key DOCS has the port 0.
A> SERVICES
A< SERVICE^IDOCS^I0^Ihttp://docs.parlornet.org/
A< SERVICE^IPARLORNET/1^I<port>^IParlorNet protocol (PARLORNET/1)^IParlorNet's own protocol, for programs written for it
A< OK
# The server's clock for a client with none.
A> TIME
A< TIME^I<secs>^I<when>^Ileft=unl^Icall=unl^Imonth=unl
A< OK
```

`LIST` lists the tables that are open (waiting for players) or playing. Finished tables are not listed.

    TABLE id type/ver rules filled/seats status names turn=secs [vis=private] [bot=seat,...]

`status` is `open` or `playing`. `names` lists every seat in order and has `-` for an empty one. `turn` is the time per turn in seconds. `vis=private` marks a private table. `bot=` lists the seats held by bots (see The bot, below), when there are any. A table marked `integrity=false` has `integrity=false` at the end (see Part 2, Grid Words). Public tables are listed for everyone. Private ones are listed only for their creator and for players seated or invited there.

The list comes in a fixed order. First come the player's own tables, where they sit or that they created, and the tables they are invited to, all of them, by number. Then come the other tables. The open ones come first, newest first, and then the games being played, newest first. Of those others the server lists at most 20, which is the operator's setting `lists.max`. When it leaves some out, the reply ends with `MORE n` in place of `OK`, where `n` is the number of tables left. The request `MORE` brings the next part.

Words and options after `LIST` narrow it. Each may be given once, in any order.

| Word or option | Lists only |
|---|---|
| `open` or `playing` | tables waiting for players, or games being played |
| `mine` | the player's own tables and invitations |
| `game=type` | one game, such as `game=reversi` (any version) or `game=reversi/1` |
| `player=name` | tables where that player sits. A private one only if the asker sits there too |
| `table=id` | that one table, if the asker may see it |
| `clients` | the same tables, with a `CLIENT seat text` line after each table's `TABLE` line for every seat whose program is known (see Saying what you are) |

So `LIST open game=backgammon` lists the Backgammon tables to join, and `LIST player=amy` lists what Amy is playing and where she waits. A word or option the server does not know is `ERROR BADOPT` or `ERROR SYNTAX`. A program that looks for one table by number asks `LIST table=12` rather than reading the whole list, which may leave it out.

**Tags, waiting, rows and fields.** `LIST`, `INVITATIONS` and `WHO` help a client on a slow line to ask for no more than it needs.

- `tag=n` goes with a number that the client was given. Every list reply has a line `TAG n` just before its final line. The client keeps the number and sends it with its next request for the same list. When nothing the client asked about has changed, the whole answer is `OK =`. Otherwise the list comes again with a new `TAG`. The client treats the number as opaque. It sends back the last one it was given and compares nothing. A client that sends no tag, or one that the server does not recognize, gets the list.
- `wait=secs` (1 to 30) holds a tagged request until the list changes or the time is up. When the time is up, the answer is `OK =`, and the client sends the same request again at once. `wait` without a tag is `ERROR SYNTAX`.
- `rows=n` asks for at most `n` rows in the first part. When rows are left, the reply ends with `MORE n` in place of `OK`, and the request `MORE` brings the next rows.
- `fields=` chooses the columns of a `TABLE` line. It is a list of names separated by commas, in the order the client wants them. The names are `id`, `game`, `rules`, `fill`, `status`, `names`, `turn`, `vis`, `bot` and `integrity`.

Any other request ends a request that waits, and so does `STOP`. The sample shows a tag, a wait and rows.

```pnp lists
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iamy
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibo
B< OK^I-
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
C> REGISTER^Icy
C< OK^I-
A> NEW^Ireversi^Istandard
A< OK^I1
B> NEW^Imancala^Ikalah
B< OK^I2
C> NEW^Igridwords^Istandard^Iplayers=4
C< OK^I3
# Every list ends with a TAG line: the number to send next time.
C> LIST^Iopen
C< TABLE^I3^Igridwords/1^Istandard^I0/4^Iopen^I-,-,-,-^Iturn=86400
C< TABLE^I2^Imancala/1^Ikalah^I0/2^Iopen^I-,-^Iturn=86400
C< TABLE^I1^Ireversi/1^Istandard^I0/2^Iopen^I-,-^Iturn=86400
C< TAG^I1
C< OK
# Nothing has changed since: the whole answer is OK =.
C> LIST^Iopen^Itag=1
C< OK^I=
A> NEW^Icheckers^Iamerican
A< OK^I4
# A table has opened, so the list comes again with a new tag.
C> LIST^Iopen^Itag=1
C< TABLE^I3^Igridwords/1^Istandard^I0/4^Iopen^I-,-,-,-^Iturn=86400
C< TABLE^I4^Icheckers/1^Iamerican^I0/2^Iopen^I-,-^Iturn=86400
C< TABLE^I2^Imancala/1^Ikalah^I0/2^Iopen^I-,-^Iturn=86400
C< TABLE^I1^Ireversi/1^Istandard^I0/2^Iopen^I-,-^Iturn=86400
C< TAG^I2
C< OK
# With wait, the server holds the request until the list changes.
C> LIST^Iopen^Itag=2^Iwait=20
B> NEW^Ifiveinarow^Istandard
B< OK^I5
C< TABLE^I3^Igridwords/1^Istandard^I0/4^Iopen^I-,-,-,-^Iturn=86400
C< TABLE^I5^Ifiveinarow/1^Istandard^I0/2^Iopen^I-,-^Iturn=86400
C< TABLE^I4^Icheckers/1^Iamerican^I0/2^Iopen^I-,-^Iturn=86400
C< TABLE^I2^Imancala/1^Ikalah^I0/2^Iopen^I-,-^Iturn=86400
C< TABLE^I1^Ireversi/1^Istandard^I0/2^Iopen^I-,-^Iturn=86400
C< TAG^I3
C< OK
# A small screen asks for two rows and three columns. MORE says how many rows are left.
C> LIST^Iopen^Irows=2^Ifields=id,game,fill
C< TABLE^I3^Igridwords/1^I0/4
C< TABLE^I5^Ifiveinarow/1^I0/2
C< TAG^I1
C< MORE^I3
# MORE brings the next rows.
C> MORE
C< TABLE^I4^Icheckers/1^I0/2
C< TABLE^I2^Imancala/1^I0/2
C< MORE^I1
# How many players are online.
C> WHO^Icount=1
C< OK^I3
# The players whose names start with b.
C> WHO^Iprefix=b
C< PLAYER^Ibo^Iidle=<secs>
C< TAG^I1
C< OK
C> INVITATIONS^Itag=1
C< TAG^I1
C< OK
```

`INVITATIONS` lists the player's invitations to open tables. It takes `tag`, `wait` and `rows`.

    INVITATION table type/ver rules from status [seat=n]

`from` is who invited them and `seat`, if present, is the seat held for them.

`WHO` lists the players online now.

    PLAYER name idle=secs [bot] [hidden]

The player with the most recent activity comes first, and the name breaks a tie. `WHO prefix=an` lists the players whose names start with `an`. `WHO count=1` answers only `OK n`, the number of players. `WHO` takes `rows`, `tag` and `wait` too, and its tag ignores the idle seconds.

A player is online when they are signed in and have done something in the last half hour. The operator can change that time with the setting `presence.idle`. Signed in means a connection open on any frontend, or a web session that has not ended. `idle` is the number of seconds since the player last did something. `bot` marks the bot, which is online for as long as it runs.

A player who turned on the profile option `appear.offline` is left out of `WHO` for every other player, and they are not counted in `WHO count=1`. That player's own `WHO` still lists them, and their row ends in the word `hidden`, so a program can show them that others do not see them. A program that builds a list for several players from one connection's `WHO` should skip the rows that end in `hidden`. An `INVITE` to a player who appears offline is answered `OK offline`, as for a player who is signed out, and the invitation waits for them as it does for any offline player. The player can still do everything else, and the players at a table they sit at still see them there.

```pnp appear-offline
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iamy
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibo
B< OK^I-
# Both are online.
B> WHO
B< PLAYER^Iamy^Iidle=<secs>
B< PLAYER^Ibo^Iidle=<secs>
B< TAG^I1
B< OK
# amy chooses to appear offline.
A> PROFILE^ISET^Iappear.offline^Ion
A< OK
# bo no longer sees amy.
B> WHO
B< PLAYER^Ibo^Iidle=<secs>
B< TAG^I2
B< OK
# amy sees herself, and her own row ends in hidden.
A> WHO
A< PLAYER^Iamy^Iidle=<secs>^Ihidden
A< PLAYER^Ibo^Iidle=<secs>
A< TAG^I1
A< OK
# The counts leave her out too.
B> WHO^Icount=1
B< OK^I1
B> NEW^Ireversi^Istandard^Ivis=private
B< OK^I1
B> JOIN^I1
B< OK^I0
# An invitation to her gets the answer for a player who is offline.
B> INVITE^I1^Iamy
B< OK^Ioffline
# She still gets it, and she can play on.
A> INVITATIONS
A< INVITATION^I1^Ireversi/1^Istandard^Ibo^Iopen
A< TAG^I1
A< OK
# She is shown as online again.
A> PROFILE^ISET^Iappear.offline^Ioff
A< OK
B> WHO
B< PLAYER^Iamy^Iidle=<secs>
B< PLAYER^Ibo^Iidle=<secs>
B< TAG^I3
B< OK
```

Signing in counts as doing something, and so do the requests that act. They are `NEW`, `JOIN`, `LEAVE`, `INVITE`, `UNINVITE`, `RESIGN`, `MOVE`, `CHECK`, `UNDO`, `END`, `CHAT`, `COMMAND`, `PASSWORD`, `PREFS SET`, `PREFS DELETE` and `PROFILE SET`. Requests that only look never count. These include `LIST`, `INVITATIONS`, `WHO`, `EVENTS`, `WATCH` and `TIME`. That way a frontend that polls does not keep its player online forever. Some frontends have commands of their own that need no request, such as a chat they carry themselves. When the player uses one, the frontend sends `ACTIVITY`, and the server answers `OK`.

### Tables

`NEW type rules [name=value ...]` makes a table and answers `OK id`. The type may be written without its version, so `NEW reversi standard` is `reversi/1`. Making a table does not seat its creator. The creator sits down with `JOIN` like anyone else. Up to six options follow. Each is `name=value` with a name of letters and digits and a value of at most 12 characters. Three are the server's, for every game.

| Option | Meaning |
|---|---|
| `players=n` | The number of seats, from the game's minimum to its maximum (see `GAMES`). The default is the minimum. |
| `turn=t` | The time each player has per turn. It is seconds, or a number with `s`, `m`, `h` or `d`, such as `90`, `5m`, `1h` or `2d`. The range is 1 minute to 5 days (the operator's setting `games.turn_max_days`). The default is the operator's, normally 1 day. |
| `vis=public` or `vis=private` | Who may sit down: anyone, or only the creator and players invited. The default is `public`. |

The other options are the game's (see Part 2), such as `size=6` for Reversi. The server checks them by asking the game before it makes the table, so a bad one is refused at once with `ERROR BADOPT` and the game's reason. The server holds at most 400 tables, finished ones included (`ERROR FULL`, the operator's setting `games.tables_max`). A table nobody has joined goes after 24 hours with nothing happening at it (`games.open_hours`).

A player has two limits on sitting down. `JOIN` checks them, and so does `NEW`, whose creator sits down next. Taking up an invitation checks them too. Over either limit, the reply is `ERROR LIMIT` with a reason the player can act on.

- **Games being played.** A player may play at most 20 at once (`games.active_max`). A player seated at that many tables whose games are running cannot sit down anywhere (`ERROR LIMIT you are playing 20 games, the most allowed here; finish one first`) until one ends. Finished and resigned games do not count, and neither does a seat the player has left while the others play on.
- **Tables waited at.** A player may wait at most at 2 open tables of one game type, such as `reversi/1` (`games.waiting_per_type`). A third is refused (`ERROR LIMIT you are already waiting at 2 Reversi tables; start or leave one`). Other games are counted on their own. Sitting down in the seat that starts the game is not waiting, so it is not refused for this. With a long game name the text is shorter, to fit the line.

A game that starts is never refused or ended for these limits. When tables a player waits at fill up, their games start. So a player can be playing more than the limit, by at most the tables they were waiting at. Bots are exempt from both limits. The operator sets the three numbers in the admin menus (Games) or the settings file.

`JOIN table [seat]` sits down, in the first free seat or the one asked for, and answers `OK seat`. Seats are numbered from 0, and seat 0 moves first in every game. When the last seat fills, the game starts. The events `START` and the game's first events, usually `NEXT 0`, follow the last `JOIN`.

`LEAVE table` stands up from an open table, which makes the event `LEAVE seat`, or stops watching. At a running game it does nothing to the game. The player keeps the seat and can come back at any time. Only `RESIGN` gives up a running game.

`WATCH table` watches a table. The reply is `OK`, and a table has at most 20 watchers (`ERROR FULL`). A watcher can read the table with `EVENTS` and can use `CHAT` at it. A watcher sees what every watcher sees. Part 2 says what that is for each game.

**Invitations and private tables.** A player seated at an open table can invite another player by name, and hold a free seat for them with `INVITE table name [seat]`. Nobody else can sit in a held seat. The invited player sees the invitation with `INVITATIONS`, and sees the table in `LIST` and with `WATCH` even if it is private. `JOIN` puts them in the held seat and uses the invitation up. `UNINVITE table name` withdraws an invitation, which any player seated there may do, or declines one's own. An invitation also ends after an hour, unless `INVITE` renews it. It ends too when the player who made it stands up, and when the game starts. Each ending is an `UNINVITE seat name why` event, where `why` is `declined`, `withdrawn`, `expired`, `left` or `started`. A player who is not online can still be invited. The invitation waits for them, and `INVITE` answers `OK offline` instead of `OK`. A private table can be joined only by its creator and players invited there (`ERROR PRIVATE` for anyone else).

```pnp tables
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iamy
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibo
B< OK^I-
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
C> REGISTER^Icy
C< OK^I-
D> PARLORNET/1
D< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# dan signs up and out again: he has an account but is not online.
D> REGISTER^Idan
D< OK^I-
D> SIGNOUT
D< OK^I1
# Who is online: the seconds since each one's last activity.
A> WHO
A< PLAYER^Iamy^Iidle=<secs>
A< PLAYER^Ibo^Iidle=<secs>
A< PLAYER^Icy^Iidle=<secs>
A< TAG^I1
A< OK
# A private table: a game option (size), the time per turn, the visibility.
A> NEW^Ireversi^Istandard^Isize=6^Iturn=1h^Ivis=private
A< OK^I1
# Making a table does not seat its creator.
A> JOIN^I1
A< OK^I0
# Invite bo and hold seat 1 for him.
A> INVITE^I1^Ibo^I1
A< OK
# Invite cy, with no seat held.
A> INVITE^I1^Icy
A< OK
B> INVITATIONS
B< INVITATION^I1^Ireversi/1^Istandard^Iamy^Iopen^Iseat=1
B< TAG^I1
B< OK
B> LIST
B< TABLE^I1^Ireversi/1^Istandard^I1/2^Iopen^Iamy,-^Iturn=3600^Ivis=private
B< TAG^I1
B< OK
# An invitation with no seat held has no seat field.
C> INVITATIONS
C< INVITATION^I1^Ireversi/1^Istandard^Iamy^Iopen
C< TAG^I1
C< OK
# The only free seat is held for bo.
C> JOIN^I1
C< ERROR^ITAKEN^Ithe free seats are held for invited players
# An invited player may watch.
C> WATCH^I1
C< OK
# cy declines the invitation.
C> UNINVITE^I1^Icy
C< OK
# The private table is gone from cy's list.
C> LIST
C< TAG^I1
C< OK
# With cy's invitation gone there is room for another. An invitation to a player who is not online stays open for them.
A> INVITE^I1^Idan
A< OK^Ioffline
# bo sits in the seat held for him; the game starts.
B> JOIN^I1
B< OK^I1
# kinds=- asks for no event, only for the newest number.
A> EVENTS^I1^I0^Ikinds=-
A< EVENT^I1^I1..11^I-
A< OK^I11
# Every event of the table from the start, for the kinds that name who is here.
A> EVENTS^I1^I0^Ikinds=JOIN,INVITE,UNINVITE,START,NEXT
A< EVENT^I1^I1^I-
A< EVENT^I1^I2^IJOIN^I0^Iamy
A< EVENT^I1^I3^IINVITE^I1^Ibo
A< EVENT^I1^I4^IINVITE^I-^Icy
A< EVENT^I1^I5^IUNINVITE^I-^Icy^Ideclined
A< EVENT^I1^I6^IINVITE^I-^Idan
A< EVENT^I1^I7^IJOIN^I1^Ibo
A< EVENT^I1^I8^IUNINVITE^I-^Idan^Istarted
A< EVENT^I1^I9^ISTART
A< EVENT^I1^I10^INEXT^I0
A< EVENT^I1^I11^I-
A< OK^I11
B> CHAT^I1^Igood luck
B< OK
# Then only what came after.
A> EVENTS^I1^I11^Ikinds=CHAT
A< EVENT^I1^I12^ICHAT^I1^Igood luck
A< OK^I12
# Leaving a running game does not resign it: amy keeps her seat.
A> LEAVE^I1
A< OK
A> LIST
A< TABLE^I1^Ireversi/1^Istandard^I2/2^Iplaying^Iamy,bo^Iturn=3600^Ivis=private
A< TAG^I1
A< OK
```

**The bot.** A server may run the bot ([bot.md](bot.md)), a player for every game that anyone can invite, so a player alone on the server can still play. Invite it like anyone else with `INVITE table bot`, and it sits down within a few seconds. For more seats, invite `bot1`, `bot2` and `bot3` as well, each name being one seat. It never sits down uninvited. It plays to the end of the game, says one line when it sits down and "Good game!" at the end, and leaves an open table when the people there have stood up. The server flags bots. `LIST` adds `bot=` with their seats to the table's `TABLE` line, as in `TABLE 7 reversi/1 standard 2/2 playing amy,bot turn=3600 bot=1`. The board of a running game has a line `BOT seat ...`. The bot names are reserved, so nobody can sign up or sign in as one (`ERROR RESERVED`). On a server that does not run the bot, `INVITE table bot` is `ERROR NOPLAYER`, or the invitation is never answered.

### Reading a table

Every change at a table is an event. Every event has the next number, starting at 1 for each table, and no number is ever skipped. A frontend reads a table with one request.

    EVENTS table n [kinds=list] [flags=letters] [wait=secs]

`n` is the number of the last event the frontend has, or 0 for none. The reply holds the events after `n`, up to the newest one, and ends with `OK seq`, where `seq` is the number of the table's newest event. The frontend keeps `seq` as its own `n` and sends it next time. The server keeps nothing about what a connection has read. A frontend that asks again with the same `n` gets the same events again, so a reply that is lost or cut short costs nothing.

An `n` that is greater than the table's newest number is `ERROR RANGE`. A table is read by the players seated there and by its watchers. Anyone else gets `ERROR NOTAT`.

**The lines of a reply.** A reply is event lines, and after some of them a body, and then one final line.

| Line | Meaning |
|---|---|
| `EVENT table seq kind [fields]` | One event. The kind and its fields are the event's text. |
| `EVENT table seq BOARD count` | A board event, followed by `count` body lines. |
| `EVENT table seq BOARD` | A board event with no body. It only marks where a board came. |
| `EVENT table seq RULES count` | The table's first event, followed by `count` lines of static data. |
| `EVENT table seq TURN seat name stamp count` | The record of a turn that was played, followed by `count` lines. |
| `EVENT table seq -` | An event the reader does not get. It is a placeholder. |
| `EVENT table first..last -` | A run of events the reader does not get. It is a range. |
| `OK seq` | The final line. |

The first number of the first line is `n + 1`. Each line starts one after the last number of the line before it. The last number of the last line is `seq`. So the lines cover every number from `n + 1` to `seq` once, and a frontend that sees a break knows that a line was lost. A body is the number of lines the event line names, one after the other. A body line never starts with `OK`, `ERROR`, `ASK`, `MORE` or `EVENT`, and a frontend that does not want a body reads the number and skips that many lines. A body with fewer lines than announced means a line was lost, and the frontend asks again with the same `n`.

**Placeholders.** An event the reader may not see is not left out. It arrives as a placeholder, and a run of them as one range. A placeholder stands for an event of a kind the reader did not ask for, for chat from a player the reader ignores (see Chat), for a board that changed nothing the reader would see, and for an event the server no longer holds. The reply does not say which of these it was. A table holds its last 500 events.

**Kinds.** The option `kinds=` is a list of event kinds separated by commas, such as `kinds=BOARD,CHAT`. A kind is the first field of an event. Leaving the option out, or writing `*`, means every kind. `kinds=-` means no kind. The whole reply is then one range, and `EVENTS table 0 kinds=-` is the cheap way to learn the table's newest number. A kind the server does not know matches nothing and is not an error, so a frontend can list the kinds of a newer version of a game.

**Flags.** The option `flags=` is letters. `M` adds the legal moves to the body of a board, for the player whose turn it is. `C` adds a line `CLIENT seat text` for each seated player whose program or machine is known and may be shown to the reader (see Saying what you are). `O` is for the extension channel only and adds every rack and the bag at a table marked `integrity=false`. `L` followed by a number is the most events the frontend wants one by one. The server then sends the latest events that match the kinds, and everything older falls into one range. The first `RULES` and the newest `BOARD` are always among the events sent. Without `L` the window is as many events as the table holds.

**The board.** A game's whole picture arrives in the event `BOARD`. The core makes one after every move and every other change of the game's state. A `BOARD` with a body carries the board as the reader sees it, in these lines, in this order.

- The game's own lines for the reader's seat. Part 2 describes them for each game. A reader sees its own rack and nothing that is hidden from its seat. A watcher has no seat.
- `BOT seat ...` when bots hold seats.
- `CLK seat secs_left turn_secs` while the game runs. It says whose clock is running and what is left. A frontend counts down from the number it was given.
- `S text`, the status in words for the player, such as `Your move`, `Waiting for the other player` or `Game over: win 0 6-10`.
- `M token ...`, one line for each legal move, with the flag `M`, only for the player whose turn it is and only when the game provides a list.
- `CLIENT seat text` for each seated player, with the flag `C`.
- `INTEGRITY false text` at a table marked `integrity=false` (see Part 2, Grid Words).

No `BOARD` exists before the game starts. A frontend that has read every event of a table that still waits for players has no board and knows the game has not begun. The event `START` comes before the first one. When a game ends, the `END` event is followed by a `BOARD` whose lines say the game is over.

**Which board has a body.** Only the newest `BOARD` that the reader gets in a reply carries its lines. Earlier ones are not sent in full.

- A run of `BOARD` events with no other event the reader asked for between them is only its last one, and the earlier ones fall into the range.
- A `BOARD` that another asked event follows before the next `BOARD` is a bare marker. This lets a frontend that asks for `BOARD,PUT,CHAT` see the board's place among the moves it animates.
- A frontend that already holds the newest board gets no body again. When the newest board has a number that is not greater than `n`, it is not in the reply at all.
- A frontend that wants more than it asked for before asks from an earlier number. One that first read with the kinds `CHAT` and now wants the board starts again from `n = 0`. The number 0 always works.

**The first event.** The event `RULES` is the table's first event. Its body is the ruleset's static data, such as a board's size and its special squares. They are the same lines that `RULES type rules` gives as `RULE` lines. The data never changes, so a frontend asks for it once and keeps it, and it leaves `RULES` out of its kinds from then on.

The sample session below shows a frontend entering a game, playing, reading with a limit and asking again from the same `n`. The game is Mancala. The `EVENT` lines of a move name the sowing, and the placeholders stand for the events the frontend did not list.

```pnp events
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
A> NEW^Imancala^Ikalah
A< OK^I1
A> JOIN^I1
A< OK^I0
B> JOIN^I1
B< OK^I1
# ann enters the game. She asks for the table's static data, the board and her legal moves. Her n was 0.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD^Iflags=M
A< EVENT^I1^I1^IRULES^I1
A< BRD^I6
A< EVENT^I1^I2..5^I-
A< EVENT^I1^I6^IBOARD^I11
A< RU^Ikalah^I4
A< B^I4^I4^I4^I4^I4^I4^I0^I4^I4^I4^I4^I4^I4^I0
A< W^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< M^I1
A< M^I2
A< M^I3
A< M^I4
A< M^I5
A< M^I6
A< OK^I6
# ann plays pit 3. The read word @6 says she holds the events up to 6. The last seed falls in her store, so she moves again.
A> MOVE^I1^I@6/SOW,BOARD/M^I3
A< EVENT^I1^I7^ISOW^I0^I3^I4^I4^I4^I0^I5^I5^I5^I1^I4^I4^I4^I4^I4^I4^I0
A< EVENT^I1^I8..10^I-
A< EVENT^I1^I11^IBOARD^I11
A< RU^Ikalah^I4
A< B^I4^I4^I0^I5^I5^I5^I1^I4^I4^I4^I4^I4^I4^I0
A< LM^I0^I3
A< W^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< M^I1
A< M^I2
A< M^I4
A< M^I5
A< M^I6
A< OK^I11
B> CHAT^I1^Inice
B< OK
# Her next move brings bob's chat line.
A> MOVE^I1^I@11/SOW,BOARD,CHAT/M^I6
A< EVENT^I1^I12^ICHAT^I1^Inice
A< EVENT^I1^I13^ISOW^I0^I6^I5^I4^I4^I0^I5^I5^I0^I2^I5^I5^I5^I5^I4^I4^I0
A< EVENT^I1^I14..15^I-
A< EVENT^I1^I16^IBOARD^I6
A< RU^Ikalah^I4
A< B^I4^I4^I0^I5^I5^I0^I2^I5^I5^I5^I5^I4^I4^I0
A< LM^I0^I6
A< W^I1
A< CLK^I1^I<secs>^I86400
A< S^IWaiting for the other player
A< OK^I16
# bob joins in late. He asks for the board and the chat, and for at most three events one by one (flag L3).
B> EVENTS^I1^I0^Ikinds=BOARD,CHAT^Iflags=ML3
B< EVENT^I1^I1..10^I-
B< EVENT^I1^I11^IBOARD
B< EVENT^I1^I12^ICHAT^I1^Inice
B< EVENT^I1^I13..15^I-
B< EVENT^I1^I16^IBOARD^I12
B< RU^Ikalah^I4
B< B^I4^I4^I0^I5^I5^I0^I2^I5^I5^I5^I5^I4^I4^I0
B< LM^I0^I6
B< W^I1
B< CLK^I1^I<secs>^I86400
B< S^IYour move
B< M^I1
B< M^I2
B< M^I3
B< M^I4
B< M^I5
B< M^I6
B< OK^I16
# It is bob's turn, so ann's move is refused. The reply holds the error and no events.
A> MOVE^I1^I@16/SOW,BOARD,CHAT/M^I1
A< ERROR^IILLEGAL^Inot your turn
# bob plays pit 2.
B> MOVE^I1^I@16/SOW,BOARD,CHAT/M^I2
B< EVENT^I1^I17^ISOW^I1^I2^I5^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
B< EVENT^I1^I18..20^I-
B< EVENT^I1^I21^IBOARD^I11
B< RU^Ikalah^I4
B< B^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
B< LM^I1^I2
B< W^I1
B< CLK^I1^I<secs>^I86400
B< S^IYour move
B< M^I1
B< M^I3
B< M^I4
B< M^I5
B< M^I6
B< OK^I21
# bob asks again from the same n. A reply that was lost costs nothing: the same events come again.
B> EVENTS^I1^I16^Ikinds=SOW,CHAT
B< EVENT^I1^I17^ISOW^I1^I2^I5^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
B< EVENT^I1^I18..21^I-
B< OK^I21
B> EVENTS^I1^I16^Ikinds=SOW,CHAT
B< EVENT^I1^I17^ISOW^I1^I2^I5^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
B< EVENT^I1^I18..21^I-
B< OK^I21
```

**Waiting.** With `wait=secs` (1 to 30) the request waits until an event comes that the reader gets as more than a placeholder, or until the time is up. When the time is up with nothing to show, the reply is `OK seq` with no lines. A frontend that can hold a connection open sends the request again at once, with the same `n`, and so sees the other player's move as soon as it is made. Chat from a player the reader ignores does not end a wait. If only such events came before the wait ended, the reply is a range and `OK seq`. A frontend that has no use for a wait sends `STOP` or any other request, and the wait ends as if its time had run out.

The next sample shows one wait that a move ends, and one that `STOP` ends. In the second, the player ignores `ann`, so her chat line is only a placeholder and the wait goes on.

```pnp events-follow
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
C> REGISTER^Icy
C< OK^I-
A> NEW^Imancala^Ikalah
A< OK^I1
A> JOIN^I1
A< OK^I0
B> JOIN^I1
B< OK^I1
C> WATCH^I1
C< OK
# Each program learns the newest number first.
A> EVENTS^I1^I0^Ikinds=-
A< EVENT^I1^I1..6^I-
A< OK^I6
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..6^I-
B< OK^I6
C> EVENTS^I1^I0^Ikinds=-
C< EVENT^I1^I1..6^I-
C< OK^I6
# bob is waiting for ann's move. Nothing has happened since event 6.
B> EVENTS^I1^I6^Ikinds=BOARD,SOW,CHAT^Iflags=M^Iwait=20
# ann plays. She wants no events back: kinds=-.
A> MOVE^I1^I@6/-^I3
A< EVENT^I1^I7..11^I-
A< OK^I11
B< EVENT^I1^I7^ISOW^I0^I3^I4^I4^I4^I0^I5^I5^I5^I1^I4^I4^I4^I4^I4^I4^I0
B< EVENT^I1^I8..10^I-
B< EVENT^I1^I11^IBOARD^I6
B< RU^Ikalah^I4
B< B^I4^I4^I0^I5^I5^I5^I1^I4^I4^I4^I4^I4^I4^I0
B< LM^I0^I3
B< W^I0
B< CLK^I0^I<secs>^I86400
B< S^IWaiting for the other player
B< OK^I11
# cy ignores ann.
C> IGNORE^IADD^Iann
C< OK^Iann
# cy is waiting for chat.
C> EVENTS^I1^I6^Ikinds=CHAT^Iwait=30
A> CHAT^I1^Ihello cy
A< OK
# ann's line is ignored, so cy keeps waiting. cy stops it.
C> STOP
C< EVENT^I1^I7..12^I-
C< OK^I12
C< OK
```

**Turn records.** After a turn is played, the core adds one `TURN` event, before the `BOARD` that follows. It says who played, when, the turn in a few words, and with what program and machine, in up to three body lines.

    EVENT table seq TURN seat name stamp count
    MOVE text
    PROG text
    MACH text

A line is left out when there is nothing to say. The server keeps these records for much longer than the other events, so `EVENTS table 0 kinds=TURN` lists a table's turns even after the table is gone. The Saying what you are section shows it.

### Moves

`MOVE table [@read] token ...` plays a move. In a game flagged `staged` it plays one step of a turn. The tokens are the game's (see Part 2). Each token is a field. Several tokens on one line are one move.

The read word is a field that starts with `@`. It is optional. Its parts are separated by slashes: `@n`, `@n/kinds` or `@n/kinds/flags`. The kinds and the flags are those of `EVENTS`, written without their names, and `*` stands for every kind. So `@21/BOARD,SOW,CHAT/M` means "I hold events up to 21. Send me the board, the sowing and the chat, and my legal moves." A read word is its own field so that it cannot be taken for a token. Some games have tokens that look like numbers or options.

With a read word, the reply carries the events after `n`, just as `EVENTS` does, and ends with the final line.

- `OK seq`: the move is played. `seq` is the table's newest number, which the frontend keeps as its `n`.
- `OK more seq`: a staged turn goes on. Send the next step.
- `OK done seq`: a staged turn is complete. Send `END` to commit it, or `UNDO` to take a step back.
- `ERROR ILLEGAL reason`: refused, with the game's reason, such as `not your turn` or `that point is taken`. Nothing changed, and the reply has no events.

Without a read word, the reply is the plain `OK`, `OK more` or `OK done`, and a frontend reads the events with `EVENTS` from its own `n`. A frontend that sent a move and lost the reply asks for the events from its own `n`. The first event it has not seen tells it whether the move was played. It never sends the move again.

`CHECK table token ...` asks whether a move is legal without playing it. The reply is `OK [info]` or `ERROR ILLEGAL reason`. Every game answers it. What `info` says is the game's, such as the points of a word, the boxes a line would close or whether a stone wins. For `nomoves` games it is how a frontend checks a move before sending it.

**Staged turns.** In the games flagged `staged`, which are Backgammon, Checkers and Rummy Tile Classic, a turn is several `MOVE` steps. Each is applied at once but tentatively. `UNDO table [@read]` takes back the last step, and `END table [@read]` commits the turn. The game checks the steps as they come and again at `END`. In a game without staged turns, `UNDO` and `END` are refused with `ERROR NOSTAGE`. Tokens that start with `!` are the server's own. `!undo` and `!end`, each alone on a `MOVE` or `CHECK`, act as `UNDO` and `END`. Any other such token is refused with `ERROR SYNTAX`.

`RESIGN table [@read]` resigns, and takes the read word too.

### Events

The events every game shares:

| Event | Meaning |
|---|---|
| `RULES` | The table's first event. Its body is the static data. |
| `JOIN seat name` | A player sat down. |
| `CLIENT seat [text]` | What the seat's player plays with, in words. It comes right after their `JOIN`, and again when they play on from another program. It has no text where the reader may not see it, such as at a private table. |
| `LEAVE seat` | A player stood up from an open table. |
| `START` | The last seat filled and the game began. |
| `NEXT seat` | It is that seat's move, and its clock starts. |
| `TURN seat name stamp count` | The record of a turn that was played. |
| `BOARD` | The board changed. |
| `INVITE seat name`, `UNINVITE seat name why` | Someone was invited, or an invitation ended. `seat` is the seat held for the player, or `-` if none is held. `why` is `declined`, `withdrawn`, `expired`, `left` or `started`. |
| `CHAT seat text` | Chat. `seat` is `-` for a watcher. |
| `GONE seat resign` or `GONE seat timeout` | In a `drop` game with more than two seats still playing, that seat left the game. The others play on. |
| `END result` | The game is over. `result` is the game's own, such as `win 0 6-10` or `draw agreed`. It can also be `resign seat`, `timeout seat` or `abandoned`, which means the operator ended the table. |
| `INTEGRITY false text` | The table is marked `integrity=false` (see Part 2, Grid Words). |

Each game adds its own kinds (see Part 2). A frontend that follows the boards may leave them out of its kinds. One that animates a move asks for them. A frontend shows an event kind it does not know as nothing.

### The turn clock, resigning and leaving

Every table has a time per turn (`turn=` on `NEW`). The clock of the seat to move starts at each `NEXT` event. The line `CLK seat secs_left turn_secs` in a board says whose clock is running and what is left, so a frontend can show a countdown without asking again. When a clock runs out, the player loses with `END timeout seat`. Disconnecting does nothing to the clock. A player who goes away keeps their seat, and their clock keeps running.

`RESIGN table` resigns and makes `END resign seat`. In a game flagged `drop` (Cannon Fire, Dots and Boxes and Rummy Tile Classic) with more than two seats still playing, resigning or running out of time takes only that seat out. The event is `GONE seat resign` or `GONE seat timeout`, and the others play on. A seat that has gone can no longer move or resign there (`ERROR STATE`). Once two seats are left, the next resignation or timeout ends the game for everyone as above. The Dots and Boxes sample in Part 2 shows both.

### Chat

`CHAT table text` sends a line of chat to a table where the player is seated or watching. The server keeps printable ASCII only and at most 56 characters. It adds the event `CHAT seat text`, with `-` for a watcher's seat. The reply is `OK` alone, and the sender sees their own line with the next events, like everyone else. What a player may say depends on the server's chat mode, the field `CHAT=` of the greeting. In `preset` mode only the phrases of the server's list are chat, and `CHATMODE` returns the list. In `off` mode every line is `ERROR CHATOFF`. A muted player gets `ERROR MUTED`.

`REPORT table [name] [text] [illegal]` tells the operator about a player or a problem. The reply is `OK`, and nobody at the table is told, the reported player included. The report is no event. `table` is a table where the player sits or watches. A `-` there means the table the player was at most recently, which may be none. `name` is the player reported and may be empty. `text` is the reason and may be empty. A frontend with its own report screen sends the two in their own fields. The `/report` command of the server's shared command line (Commands) takes the name from the first word of what the player types. The last field is the word `illegal` when the player says the report may be about something illegal, and the server shows the operator such reports first. Any other word there is `ERROR SYNTAX`, and a frontend that cannot send it leaves the field out. A request holds at most 127 characters, so a longer reason goes first in up to 10 `REPORTTEXT text` requests. The next `REPORT` on the connection adds those lines after its own text, and the server keeps 600 characters of the reason. The server keeps the last 30 chat lines of the table as evidence. A player may send 10 reports an hour, and the eleventh is `ERROR LIMIT`. A name that is no player is `ERROR NOPLAYER`, and a table where the player neither sits nor watches is `ERROR NOTAT`.

`IGNORE ADD name` stops a player's chat lines from reaching the one who sent the request. They arrive as placeholders in the events, and the numbers stay as they are. A waiting `EVENTS` does not end for them. The ignored player is told nothing, and their invitations are declined after a few seconds. `IGNORE ADD` answers `OK name`, with the name as the account has it. `IGNORE DELETE name` takes a name off the list, and `IGNORE LIST` shows the list as `IGNORE name` lines and then `OK n`. The event samples above show an ignored speaker.

### Commands

A frontend's command line, where the player types `/who`, `/invite bot` or a move such as `/d3`, needs no code of its own for each command. `COMMAND [table] [YES] /line` sends the line as it was typed, with the table it was typed at, and the server runs it. The table is left empty (two TABs in a row) or left out when the player is not at a table. The reply is `INFO text` lines to show as they are, plain sentences of at most 73 characters, and then `OK`. A command that has nothing to say, such as a typed move that was played or a line said with `/say`, answers `OK` alone. What it did at the table comes as events, which the frontend reads from its own `n`. A refusal is a sentence like any other, so a frontend shows every reply the same way. `ERROR` comes only for a request the server cannot take, such as a line without its slash or a table that is not there.

A command that ends a turn, a game or the session asks first. The reply is then `DIALOG kind [table]` and the dialog's words as `INFO` lines. Show them in your confirmation dialog, with Yes and No and No highlighted. Yes sends `COMMAND table YES /kind`, and No sends nothing. The kinds are `resign`, `pass`, `end` and `quit`. Nothing a player types can confirm, because the command line always sends its slash first. No command answers an offer either. Your dialogs for a double, a draw offer or an invitation send `MOVE`, `JOIN` or `UNINVITE` themselves.

The commands are those of [chat-commands.md](chat-commands.md), and [protocol.md](protocol.md) (Commands) lists what they do at a table. A command line of up to 100 characters fits the 127-character line with any table number.

### Keeping a little data

A frontend may keep a little data for the signed-in player on the server, such as a display choice, so it is there the next time they sign in from any machine. `PREFS SET key value` keeps a value. `PREFS GET key` reads it as `PREF key value` and then `OK`, or `OK` alone if it is not set. `PREFS DELETE key` removes it, and `PREFS LIST` lists them all. A key is 1 to 12 of `A`-`Z`, `a`-`z`, `0`-`9`, `_` and `-`, in any case, and the server keeps it in lower case. A value is 1 to 56 printable ASCII characters, and spaces are allowed inside. A player has at most 16 keys and 1024 bytes of keys and values. Every frontend on the public port shares the player's one set, so choose keys your program will not share by accident, such as a short prefix of its own. It is never for secrets. Keep no password, code or anything private in it. Deleting the account deletes it.

```pnp prefs
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
# Keep a value for ann: a key, then the value.
A> PREFS^ISET^Iboard^Idark
A< OK
A> PREFS^ISET^Ihello^IGood game, all
A< OK
A> PREFS^IGET^Iboard
A< PREF^Iboard^Idark
A< OK
# A key that is not set: OK alone.
A> PREFS^IGET^Isound
A< OK
A> PREFS^ILIST
A< PREF^Iboard^Idark
A< PREF^Ihello^IGood game, all
A< OK
A> PREFS^IDELETE^Ihello
A< OK
# Keys are letters, digits, - and _.
A> PREFS^ISET^Ia.b^Ix
A< ERROR^IBADKEY^Ia key is 1 to 12 of A-Z a-z 0-9 _ -
# Values are at most 56 characters.
A> PREFS^ISET^Inote^Ixxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
A< ERROR^IBADVALUE^Ia value is 1 to 56 printable ASCII characters
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# Each player has their own.
B> REGISTER^Ibob
B< OK^I-
B> PREFS^ILIST
B< OK
```

### Saying what you are, turns and profiles

Tell the server what your program is and what it runs on, so that the turns your player makes show it. `IDENTIFY PROGRAM text` names the program with its version, and `IDENTIFY MACHINE text` names the machine. Each text is up to 40 printable ASCII characters. Send them right after the greeting, before signing in, or at any time after. Each answers `OK`, and `IDENTIFY` alone shows what the server keeps for the connection. It is optional, and the server uses it only as a label. A frontend for the Apple IIe might send `IDENTIFY PROGRAM ParlorNet for the Apple IIe 1.1` and `IDENTIFY MACHINE Apple IIe (enhanced)`. Keep the version in the program's name, so players can see who runs which release.

The server records each turn with what its player's connection said. A table's turns are `EVENTS table 0 kinds=TURN`, as the Turn records section above says. The `TURN` event says who played, when, and the turn in the game's own words on a `MOVE` line, with `PROG` and `MACH` lines when the program named them. The stamp is the time in UTC. A frontend that has already shown the earlier turns asks from its own `n`. `FEED [n [name]]` gives the latest `n` turns at all public tables, newest first, for an activity list or a stream overlay, and `FEED n name` gives one player's. Its lines are `EVENT table seq TURN ...` lines with their bodies, so a frontend reads a turn the same way in both replies. Because they come from many tables, newest first, their numbers do not run in order. At a private table the programs and machines go only to its seated players, and its turns are never in `FEED`.

The table is told too. When a player whose connection said what it is sits down, the `JOIN` is followed by the event `CLIENT seat text`. The `text` says what they play with in words, ready to follow the name, such as `with ParlorNet for the Apple IIe 1.1 on an Apple IIe`. Show it with the join, as in "ann sat down with ParlorNet for the Apple IIe 1.1 on an Apple IIe", cut to your screen's width. A connection that said nothing gets no `CLIENT`, and nothing should be shown for it. When a seated player moves or chats from a connection that names another program, `CLIENT` comes again before that move or line. The flag `C` of `EVENTS` gives the same lines for the players seated now, and `LIST clients` puts them after each table's `TABLE` line. At a private table only its creator and seated players get the text. Anyone else watching gets `CLIENT seat` alone.

`PROFILE [name]` reads a player's profile as `PROFILE field value` lines. They are `NAME`, the preferred machine (`PREFERRED`) when they gave one, their score (`SCORE`, below), and what they played at public tables, as `GAME type/ver n`, `PROGRAM n text` and `MACHINE n text`. `PROFILE SET machine text` sets your own preferred machine, and `PROFILE SET machine` with an empty text clears it. The server's input check judges the text first. When it does not accept it, the answer is `ERROR REFUSED The system did not accept that input.` A suspended player's profile has no `PREFERRED` line. A deleted account has no profile, and `PROFILE` for its name is `ERROR NOPLAYER`. Tables, events and chat that the server kept show the name of a deleted player as `unknown`.

A player can turn on three profile options. They are `invites.known`, `stats.hidden` and `appear.offline`, and your own profile lists them as `PROFILE option on` or `off` lines. `PROFILE SET invites.known on` (or `off`), `PROFILE SET stats.hidden on` and `PROFILE SET appear.offline on` change them. A player who chose `appear.offline` is left out of `WHO` for other players (Tables, above) and is offline to an `INVITE`. The option is kept with the account, so it stays on after the player signs out. A player who chose `stats.hidden` has only `NAME`, `PREFERRED` and `HIDDEN` for everyone else, is not on the leaderboard, and has no turns in `FEED`. A player who chose `invites.known` never sees an invitation from someone they have not shared a table with. That inviter sees the usual `OK`, then the event `INVITE` at the table and, a few seconds later, `UNINVITE ... declined`, as for any decline. While the server mails invitations, the list also has `mail.invites`, which is on until the player turns it off. docs/protocol.md, Privacy options, has the details.

```pnp clients
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# Before signing in (or after): the program and its version, then the machine.
A> IDENTIFY^IPROGRAM^IParlorNet for the Apple IIe 1.1
A< OK
A> IDENTIFY^IMACHINE^IApple IIe (enhanced)
A< OK
A> IDENTIFY
A< IDENTIFY^IPROGRAM^IParlorNet for the Apple IIe 1.1
A< IDENTIFY^IMACHINE^IApple IIe (enhanced)
A< OK
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# bob's program says nothing about itself.
B> REGISTER^Ibob
B< OK^I-
A> NEW^Ireversi^Istandard^Isize=4
A< OK^I1
A> JOIN^I1
A< OK^I0
# bob watches: the table was told what ann plays with, right after her JOIN.
B> WATCH^I1
B< OK
B> EVENTS^I1^I0^Ikinds=JOIN,CLIENT
B< EVENT^I1^I1^I-
B< EVENT^I1^I2^IJOIN^I0^Iann
B< EVENT^I1^I3^ICLIENT^I0^Iwith ParlorNet for the Apple IIe 1.1 on an Apple IIe
B< OK^I3
# The same lines after each table's TABLE line, for a lobby list.
B> LIST^Iclients
B< TABLE^I1^Ireversi/1^Istandard^I1/2^Iopen^Iann,-^Iturn=86400
B< CLIENT^I0^Iwith ParlorNet for the Apple IIe 1.1 on an Apple IIe
B< TAG^I1
B< OK
# bob's connection named nothing: no CLIENT follows his JOIN.
B> JOIN^I1
B< OK^I1
# ann learns the newest number. Both players read from it.
A> EVENTS^I1^I0^Ikinds=-
A< EVENT^I1^I1..7^I-
A< OK^I7
B> EVENTS^I1^I3^Ikinds=-
B< EVENT^I1^I4..7^I-
B< OK^I7
# The board with C: what each seated player plays with.
B> EVENTS^I1^I0^Ikinds=BOARD^Iflags=C
B< EVENT^I1^I1..6^I-
B< EVENT^I1^I7^IBOARD^I9
B< R^I1^I....
B< R^I2^I.10.
B< R^I3^I.01.
B< R^I4^I....
B< C^I2^I2
B< W^I0
B< CLK^I0^I<secs>^I86400
B< S^IWaiting for the other player
B< CLIENT^I0^Iwith ParlorNet for the Apple IIe 1.1 on an Apple IIe
B< OK^I7
A> MOVE^I1^I@7/PUT^Id3
A< EVENT^I1^I8^IPUT^I0^Id3^IFLP^Ic3
A< EVENT^I1^I9..11^I-
A< OK^I11
B> MOVE^I1^I@7/PUT^Ic3
B< ERROR^IILLEGAL^Ithat square flips nothing
# The table's turns: who, when, the turn in words, and with what.
B> EVENTS^I1^I0^Ikinds=TURN
B< EVENT^I1^I1..9^I-
B< EVENT^I1^I10^ITURN^I0^Iann^I<when>^I3
B< MOVE^Iplayed d3, turning 1
B< PROG^IParlorNet for the Apple IIe 1.1
B< MACH^IApple IIe (enhanced)
B< EVENT^I1^I11^I-
B< OK^I11
# Only the turns after event 10.
A> EVENTS^I1^I10^Ikinds=TURN
A< EVENT^I1^I11^I-
A< OK^I11
# The latest turns at public tables, newest first.
B> FEED^I5
B< EVENT^I1^I10^ITURN^I0^Iann^I<when>^I3
B< MOVE^Iplayed d3, turning 1
B< PROG^IParlorNet for the Apple IIe 1.1
B< MACH^IApple IIe (enhanced)
B< OK^I1
# ann names the machine she likes best.
A> PROFILE^ISET^Imachine^IMacintosh SE/30
A< OK
# Anyone signed in reads her profile.
B> PROFILE^Iann
B< PROFILE^INAME^Iann
B< PROFILE^IPREFERRED^IMacintosh SE/30
B< PROFILE^ISCORE^I0^I0^I0^I0^I0^I-
B< PROFILE^IPROGRAM^I1^IParlorNet for the Apple IIe 1.1
B< PROFILE^IMACHINE^I1^IApple IIe (enhanced)
B< OK
B> PROFILE^Inobody
B< ERROR^INOPLAYER^Ithere is no player by that name
```

### Scores and the leaderboard

Every finished game gives each player seated at it points. By default a win is 4, a draw is 2 each, a loss is 1, and resigning or running out of time is 0, which gives the other player the win. In a game of three or more, the winner gets 4, every other player who played to the end gets 1, and anyone who resigned, ran out of time or left gets 0. A tie for first is a draw for those tied and a loss for the rest. Games against the bot count, and the bot itself is never on the leaderboard. Nothing stops a player from collecting points against themselves or the bot, so any score is easy to get on a public server. The leaderboard is meant for conferences, festivals and LAN parties, and a frontend that shows it should say so.

`TOP [n] [game=type]` lists the leaderboard as `RANK rank name points wins draws losses resigns` for each of the first `n` players. The default is 10, and the most is 50. The player with the most points comes first, and players with as many points share a rank. The reply ends with `OK count`, the number of players with a score. `game=reversi` counts only that game's points. `TOP` works before signing in. `PROFILE name` carries the player's score as `PROFILE SCORE points wins draws losses resigns rank`, with `-` for the rank before their first scored game. The operator can change the points, reset every score, or turn the leaderboard off. Then `TOP` answers `ERROR NOSCORES` and profiles carry no `SCORE` line.

```pnp scores
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
A> NEW^Ireversi^Istandard
A< OK^I1
A> JOIN^I1
A< OK^I0
B> JOIN^I1
B< OK^I1
# bob resigns: ann scores a win (4 points), bob a resignation (0).
B> RESIGN^I1
B< OK
A> NEW^Icheckers^Iamerican
A< OK^I2
A> JOIN^I2
A< OK^I0
B> JOIN^I2
B< OK^I1
# A draw by agreement: 2 points each.
A> MOVE^I2^Idraw
A< OK
B> MOVE^I2^Iaccept
B< OK
# The leaderboard: rank, name, points, wins, draws, losses, resigns.
B> TOP
B< RANK^I1^Iann^I6^I1^I1^I0^I0
B< RANK^I2^Ibob^I2^I0^I1^I0^I1
B< OK^I2
# One game's points only.
B> TOP^I1^Igame=reversi
B< RANK^I1^Iann^I4^I1^I0^I0^I0
B< OK^I2
# A profile carries the score and the rank.
A> PROFILE^Ibob
A< PROFILE^INAME^Ibob
A< PROFILE^ISCORE^I2^I0^I1^I0^I1^I2
A< PROFILE^IGAME^Icheckers/1^I1
A< PROFILE^IGAME^Ireversi/1^I1
A< OK
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# No sign-in is needed to read the leaderboard.
C> TOP^I1
C< RANK^I1^Iann^I6^I1^I1^I0^I0
C< OK^I2
```

### A complete session

Two players, ann and bob, each on their own connection, play the start of a game of Reversi on a server with sign-in `none`.

```pnp sample
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# ann signs up and in (this server's sign-in is none).
A> REGISTER^Iann
A< OK^I-
# What this server hosts.
A> GAMES
A< GAME^Ibackgammon/1^Istandard^IBackgammon^I2^I2^Istaged
A< GAME^Icannonfire/1^Iclassic^ICannon Fire^I2^I8^Inomoves,drop
A< GAME^Icheckers/1^Iamerican^ICheckers^I2^I2^Istaged
A< GAME^Idotsandboxes/1^Istandard^IDots and Boxes^I2^I4^Idrop
A< GAME^Idotsandboxes/1^Imajority^IDots and Boxes^I2^I4^Idrop
A< GAME^Ifiveinarow/1^Ifreestyle^IFive in a Row^I2^I2^Inomoves
A< GAME^Ifiveinarow/1^Istandard^IFive in a Row^I2^I2^Inomoves
A< GAME^Igridwords/1^Istandard^IGrid Words^I2^I4^Inomoves
A< GAME^Imancala/1^Ikalah^IMancala^I2^I2
A< GAME^Imancala/1^Ioware^IMancala^I2^I2
A< GAME^Inavalcombat/1^Iclassic^INaval Combat^I2^I2
A< GAME^Inavalcombat/1^Ibatnav^INaval Combat^I2^I2
A< GAME^Inavalcombat/1^Isalvo^INaval Combat^I2^I2
A< GAME^Ireversi/1^Istandard^IReversi^I2^I2
A< GAME^Irummytile/1^Istandard^IRummy Tile Classic^I2^I4^Istaged,nomoves,drop
A< OK
# A Reversi table with an hour per turn.
A> NEW^Ireversi^Istandard^Iturn=1h
A< OK^I1
A> JOIN^I1
A< OK^I0
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# bob, on another connection, finds the table and sits down.
B> REGISTER^Ibob
B< OK^I-
B> LIST
B< TABLE^I1^Ireversi/1^Istandard^I1/2^Iopen^Iann,-^Iturn=3600
B< TAG^I1
B< OK
B> JOIN^I1
B< OK^I1
# ann reads the table: the static data, the board as she sees it, and her legal moves.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD^Iflags=M
A< EVENT^I1^I1^IRULES^I1
A< BRD^I8^I8
A< EVENT^I1^I2..5^I-
A< EVENT^I1^I6^IBOARD^I16
A< R^I1^I........
A< R^I2^I........
A< R^I3^I........
A< R^I4^I...10...
A< R^I5^I...01...
A< R^I6^I........
A< R^I7^I........
A< R^I8^I........
A< C^I2^I2
A< W^I0
A< CLK^I0^I<secs>^I3600
A< S^IYour move
A< M^Id3
A< M^Ic4
A< M^If5
A< M^Ie6
A< OK^I6
# Check a move without playing it.
A> CHECK^I1^Ic4
A< OK^Iflips 1
# Play it. The reply carries the events since her n, so she has the new n at once.
A> MOVE^I1^I@6/PUT,NEXT^Ic4
A< EVENT^I1^I7^IPUT^I0^Ic4^IFLP^Id4
A< EVENT^I1^I8^INEXT^I1
A< EVENT^I1^I9..10^I-
A< OK^I10
# Not ann's turn now.
A> MOVE^I1^I@10/PUT,NEXT^If5
A< ERROR^IILLEGAL^Inot your turn
# bob asks what happened since he last looked. He had not looked yet, so his n is 0.
B> EVENTS^I1^I0^Ikinds=PUT,NEXT,CHAT
B< EVENT^I1^I1..4^I-
B< EVENT^I1^I5^INEXT^I0
B< EVENT^I1^I6^I-
B< EVENT^I1^I7^IPUT^I0^Ic4^IFLP^Id4
B< EVENT^I1^I8^INEXT^I1
B< EVENT^I1^I9..10^I-
B< OK^I10
B> MOVE^I1^I@10/PUT,NEXT,CHAT^Ic3
B< EVENT^I1^I11^IPUT^I1^Ic3^IFLP^Id4
B< EVENT^I1^I12^INEXT^I0
B< EVENT^I1^I13..14^I-
B< OK^I14
A> EVENTS^I1^I10^Ikinds=PUT,NEXT,CHAT
A< EVENT^I1^I11^IPUT^I1^Ic3^IFLP^Id4
A< EVENT^I1^I12^INEXT^I0
A< EVENT^I1^I13..14^I-
A< OK^I14
A> CHAT^I1^Iwell played
A< OK
# bob resigns: the game ends.
B> RESIGN^I1^I@14/PUT,NEXT,CHAT,END
B< EVENT^I1^I15^ICHAT^I0^Iwell played
B< EVENT^I1^I16^IEND^Iresign^I1
B< EVENT^I1^I17^I-
B< OK^I17
# ann reads the end, and the board that follows it.
A> EVENTS^I1^I14^Ikinds=END,BOARD
A< EVENT^I1^I15^I-
A< EVENT^I1^I16^IEND^Iresign^I1
A< EVENT^I1^I17^IBOARD^I11
A< R^I1^I........
A< R^I2^I........
A< R^I3^I..1.....
A< R^I4^I..010...
A< R^I5^I...01...
A< R^I6^I........
A< R^I7^I........
A< R^I8^I........
A< C^I3^I3
A< W^I-1
A< S^IGame over: bob resigned
A< OK^I17
A> BYE
A< OK
```

What happens, step by step:

1. ann connects, sends `PARLORNET/1` (ending CR LF) and reads the greeting. It names the protocol `PARLORNET/1` and sign-in `none`. `REGISTER ann` makes her account and signs her in at once. `GAMES` lists the games.
2. `NEW reversi standard turn=1h` makes table 1 with an hour per turn, and `JOIN 1` seats ann in seat 0.
3. bob signs up on his own connection. He finds the table with `LIST`, which shows one of two seats filled as `ann,-`, and sits down. The table is full, so the game starts.
4. ann reads the table from the start. She asks for the static data, the board and her legal moves. The `RULES` body has the board's size, `BRD 8 8`. The board has the eight rows (`.` is empty, and `0` and `1` are the seats' discs), the disc counts `C`, whose turn `W 0`, her clock, the status and her four legal moves. Events 2 to 5, which she did not ask for, are one range.
5. `CHECK 1 c4` asks about c4 without playing it. It would flip one disc. `MOVE 1 @6/PUT,NEXT c4` plays it. The read word says she holds events up to 6, and the reply carries the new events and `OK 10`, so ann's `n` is now 10.
6. ann tries to move again and is refused. It is bob's turn.
7. bob reads the table from event 0 for the moves, the turn changes and chat. He had not looked yet. He sees ann's move as event 7, and `OK 10` gives him his `n`. He answers c3 with the read word `@10`, and ann reads his move with her own `n` of 10.
8. ann chats. bob resigns, and his reply carries ann's chat line and the end. ann reads the end and the final board, and `BYE` closes her connection.

### Errors

An `ERROR` line is `ERROR code text`. A frontend acts on the code and shows the text. These are all the codes the server sends.

| Code | Meaning |
|---|---|
| `AGREE` | The agreement question at sign-up cannot be answered. Either the frontend declared with `caps=` that it cannot show a text step or lines of information (sign up on the web or by telnet first), or it did not answer yes, show or no after three tries. |
| `BADKEY` | `PREFS` with a key that is not 1 to 12 of letters, digits, `_` and `-`, or `PROFILE SET` with a field that is not known. |
| `BADOPT` | An option the request does not know, or an option on `NEW` that the server or the game refuses. The text says why and never repeats the value. |
| `BADVALUE` | `PREFS SET` with a value that is not 1 to 56 printable ASCII characters, or `PROFILE SET` with a value that is not `on` or `off`. |
| `BUSY` | A limit was reached. Too many sign-ups, wrong answers, password checks or mails came from an address or on the server (with `wait=`), or as many players are signed in as the server allows (`ERROR BUSY wait=60 the parlor is full (200 players). Try again later.`, at `SIGNIN` or `REGISTER`), or there are too many connections (`ERROR BUSY the parlor is full`, before the greeting, and the connection is closed). |
| `CANCELLED` | The player answered `no`, `n` or nothing to the agreement question. |
| `CANNOT` | The next sign-in step is of a kind the frontend did not declare with `caps=`. |
| `CHATOFF` | The server's chat mode is `off`. |
| `CLOSED` | `JOIN` or `INVITE` at a table that is no longer open. |
| `FULL` | The server has too many tables, or a table too many watchers. |
| `GATEWAY` | A `SOURCE` that names a dial-in gateway that is not listed. |
| `IDLE` | Nothing was sent for 15 minutes. The connection is closed. |
| `ILLEGAL` | A move or check the game refuses. The text is the game's reason. |
| `INTERNAL` | Something went wrong on the server. The request was not done. |
| `LIMIT` | `NEW` or `JOIN` by a player playing as many games as the server allows, or waiting at as many open tables of that game (see Tables), a table has twice as many invitations out as free seats, `PREFS SET` would pass 16 keys or 1024 bytes, `IGNORE ADD` would pass the list's size, `REPORT` after 10 in an hour, `REPORTTEXT` after 10 lines are waiting, or `KEY NEW` for a player with 20 sign-in keys. Sent unasked, it means the connection's time ran out (protocol.md, Time allowance), and the connection is closed. |
| `LOCKED` | The name is locked after wrong answers, or the address has used up its wrong answers (with `wait=`). |
| `MUTED` | The operator turned this player's chat off. |
| `NAMEINUSE` | `REGISTER` for a name that has an account, or the name was taken by someone else while this sign-up ran. A pending account holds its name. |
| `NAMERULE` | `REGISTER` with a name outside the rule for new names. It has at least one letter, so it cannot read as a table number, and `-` and `_` go only between letters or digits. Names from before the rule still sign in. |
| `NEWLINE` | A line that does not end with the connection's line ending. It was not carried out. |
| `NEWPASS` | A temporary password was right, but the frontend cannot ask for the new password. Sign in on the web or by telnet first. |
| `NOAUTH` | `PASSWORD` or `KEY NEW` on a server whose sign-in has no password. |
| `NOGAME` | `NEW`, `RULES` or `TOP` for a game this parlor does not host, or `RESIGN`, `MOVE` or `CHECK` at a table whose game is not running. |
| `NOHELO` | The request needs a sign-in first. |
| `NOIGNORE` | `IGNORE DELETE` for a name that is not on the list. |
| `NOINVITE` | `UNINVITE` for an invitation that does not exist. |
| `NOKEY` | `SIGNIN` with a sign-in key the server does not take, because it was forgotten, it expired or the password changed. Forget it and ask for the password. The text carries `wait=` when the name is locked. `KEY DELETE` for a key that is not there is `NOKEY` too. |
| `NOMAIL` | The mail could not be sent, or the address cannot receive mail. |
| `NOPLAYER` | `SIGNIN`, `INVITE`, `IGNORE ADD`, `REPORT` or `PROFILE` for a name with no account. A deleted account has none. |
| `NOPROTO` | A server extension asked for something before it declared its service. |
| `NORULES` | `NEW` or `RULES` with a ruleset the game does not have, or one the operator turned off. |
| `NOSCORES` | `TOP` on a server whose operator turned the leaderboard off. |
| `NOSESSION` | `SESSION` with an unknown, expired or ended session. |
| `NOSTAGE` | `UNDO` or `END` in a game without staged turns. |
| `NOTABLE` | No table with that id. |
| `NOTAT` | `EVENTS`, `CHAT` or `REPORT` at a table where the player is neither seated nor watching. |
| `NOTFRONTEND` | `SESSION`, `SOURCE`, `SERVICE`, `NOTICES`, `TABLEDATA`, `INTEGRITY` or `ANALYTICS` on the public port. They are for the extension channel. |
| `NOTPUBLIC` | `PAGE` on the extension channel. It is for the public port. |
| `NOTSEATED` | `MOVE`, `CHECK`, `RESIGN`, `INVITE` or `UNINVITE` by a player not seated at the table. `UNINVITE` of one's own invitation is the exception. |
| `PAUSED` | The operator paused email sign-up, or new sign-ups by mail are held. |
| `PLUGIN` | The game failed to answer. Try again. |
| `PRESET` | The server's chat mode is `preset` and the line is not one of its phrases. |
| `PRIVATE` | `JOIN` or `WATCH` at a private table without an invitation, or `EVENTS` or `FEED` for the turns of a table the player may not see. |
| `PROTOCOL` | The connection did not start with `PARLORNET/1` within 20 seconds, or it started with a PROXY header from an address that is not a dial-in gateway. The connection is closed. |
| `RANGE` | `EVENTS` with an `n` greater than the table's newest event. |
| `RATE` | Too many requests too fast, so the request was not done, or three failed `SESSION` on one connection. |
| `REFUSED` | `REGISTER` with a name, or `PROFILE SET machine` with a text, that the server's input check does not accept, such as a name that holds a word on the operator's blocked list. The text is always `The system did not accept that input.` and never says why (docs/accounts.md, Blocked words). |
| `RESERVED` | `REGISTER` with a reserved word. These are `new` and `guest`, and a name that would pass for the server or its staff, such as `parlornet`, the server's own name, `admin`, `administrator`, `sysop`, `system`, `server`, `operator`, `moderator`, `staff`, `root` and `unknown`. `SIGNIN` or `REGISTER` with a bot's name (`bot`, `bot1` to `bot3`) is `RESERVED` too. |
| `SELF` | `IGNORE ADD` with the player's own name. |
| `SIGNEDOUT` | This connection's session was ended elsewhere. Sign in again. |
| `STATE` | Not now. The player is already signed in or already seated, an `ANSWER` answers nothing asked, a seat has left the game, `MORE` has nothing waiting, or `KEY NEW` comes anywhere but right after a sign-in with the password. |
| `SUSPENDED` | The operator suspended this name. |
| `SYNTAX` | The request is malformed, or has too few or too many fields, or has bytes that a request may not hold. The text shows the right form. |
| `TAKEN` | The seat is taken or held for an invited player. |
| `TOOLONG` | A line over 127 characters. The connection is closed. |
| `UNKNOWN` | No such request. |
| `VERSION` | The connection started with another version of the protocol, such as `PARLORNET/2`. The connection is closed. |
| `WRONG` | A wrong password or code, refused without a wait. It is one of a name's first two wrong answers in a row, and the third is `LOCKED`. |

Some of them, from one session:

```pnp errors
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
# A name the server does not have.
A> FROB
A< ERROR^IUNKNOWN^Ithere is no such request
# Most requests need a sign-in first.
A> EVENTS^I1^I0
A< ERROR^INOHELO^Isign in first
A> REGISTER^Iann
A< OK^I-
# No such table.
A> EVENTS^I9^I0
A< ERROR^INOTABLE^Ithere is no such table
A> NEW^Ichess^Istandard
A< ERROR^INOGAME^Ithis parlor does not host that game
A> NEW^Ireversi^Ifancy
A< ERROR^INORULES^Iunknown ruleset
# An option the game refuses: its reason.
A> NEW^Ireversi^Istandard^Isize=7
A< ERROR^IBADOPT^Isize must be even, 4 to 10
A> NEW^Ireversi^Istandard^Iturn=10s
A< ERROR^IBADOPT^Iturn is a time per turn, 1m to 5d (like 5m, 1h, 1d)
# Too few fields.
A> NEW^Ireversi
A< ERROR^ISYNTAX^Itoo few fields
# An option twice.
A> NEW^Ireversi^Istandard^Isize=6^Isize=8
A< ERROR^ISYNTAX^Ithe option size comes twice
# An option the request does not know.
A> LIST^Icolour=red^Iopen
A< ERROR^IBADOPT^Ithe option colour is not known here
# A value out of its range.
A> LIST^Irows=0
A< ERROR^ISYNTAX^Irows is 1 to 20
A> NEW^Ireversi^Istandard
A< OK^I1
# ann has made a table but is not at it.
A> EVENTS^I1^I0
A< ERROR^INOTAT^Isit or watch first
A> MOVE^I1^Id3
A< ERROR^INOTSEATED^Iyou are not playing at this table
A> JOIN^I1
A< OK^I0
# A number after the table's newest event.
A> EVENTS^I1^I99
A< ERROR^IRANGE^In is after the last event
# n is a number.
A> EVENTS^I1^Ix
A< ERROR^ISYNTAX^IEVENTS table n
A> EVENTS^I1^I0^Ikinds=a b
A< ERROR^ISYNTAX^Ikinds is kinds, flags is M, C, O, Ln; wait is 1 to 30
# Only one player is seated: the game has not started.
A> MOVE^I1^Id3
A< ERROR^INOGAME^Ithe game is not running
A> RESIGN^I1
A< ERROR^INOGAME^Ithe game is not running
A> UNDO^I1
A< ERROR^INOSTAGE^Ithis game has no staged turns
A> CHAT^I1
A< ERROR^ISYNTAX^Itoo few fields
A> JOIN^I1
A< ERROR^ISTATE^Iyou are already seated
A> INVITE^I1^Inobody
A< ERROR^INOPLAYER^Ithere is no player by that name
A> PASSWORD
A< ERROR^INOAUTH^Ithis parlor's sign-in has no password to change
```

### Limits

- **Requests**: 10 a second on one connection, with bursts of up to 30. Over that, the answer is `ERROR RATE slow down` and the request is not done.
- **Connections**: 120 on the public port (`ERROR BUSY the parlor is full` when full).
- **Players**: 200 signed in at once, bots not counted (`players.online_max`). Past that, signing in is `ERROR BUSY wait=60 the parlor is full (200 players). Try again later.`, though a player already signed in may sign in again elsewhere. `WHO` lists as many, and the bots.
- **Lines**: 127 characters, without the line ending, both ways. A TAB counts as one character.
- **Tables**: 400 on the server. Per player, 20 games being played and 2 open tables of each game waited at, and a time per turn of at most 5 days. `LIST` lists at most 20 tables besides the player's own, and the operator can change all of these. A table has 20 watchers, and invitations out at a table go up to twice its free seats. A table nobody joined is removed after 24 hours with nothing happening at it, and a finished table after a day.
- **Events**: a table holds its last 500 events. The turn records are kept longer.
- **Chat**: 56 characters a line.
- **Clients and profiles**: 40 characters for `IDENTIFY` text and `PROFILE SET machine`. `FEED` lists at most 30 turns.
- **Reports and ignoring**: 10 reports an hour for a player, up to 10 `REPORTTEXT` lines waiting, and 600 characters of reason. An ignore list holds 200 names.
- **Passwords**: 8 to 28 characters.
- **Waits**: `wait=` is 1 to 30 seconds.

### Versions and what to ignore

The greeting names the protocol version, `PARLORNET/1`. A frontend checks it and stops if it does not know the version. A version that changes the meaning of a line has another number. Each game has its own version too (`reversi/1` in `GAME` and `NEW`). A change to a game's board lines, events or move tokens makes a new type version. A new ruleset of the same type changes only what is legal, not the lines.

Within a version, the server may add things a frontend must step over.

- **Unknown board lines.** Skip a board line whose first field you do not know. Backgammon's board has `N`, `DR`, `CA` and other lines that a client can skip this way.
- **Unknown events.** Show nothing for an event kind you do not know. A `BOARD` has the picture.
- **Extra fields on a known line.** Ignore fields at the end of a line, such as a new flag on `GAME` or a new field on `TABLE`.
- **Unknown greeting fields.** Ignore `KEY=value` fields you do not know.
- **Unknown `ASK` flags.** Ignore them, show the label and send the answer.

## Part 2: the games

Each chapter gives the game's identity (as `GAMES` lists it), its options, its static data, its board lines and events, its move tokens and what `CHECK` says, what is hidden from whom, and the sizes on the wire. A short game from a real server follows. The type spec linked at the top of each chapter is the full contract.

All ten games share these points.

- Seats are numbered from 0, and seat 0 moves first.
- Colors are not part of any game's contract. A frontend shows the seats as it likes (black and white, X and O), and never by color alone.
- Squares and points named by a column letter and a row number count rows from the top. So `a1` is the top-left corner.
- The **static data** is the body of the table's first event, `RULES`. A frontend asks for it once and keeps it. The same lines come from `RULES type rules` as `RULE` lines.
- The **board lines** are the lines of a `BOARD` body that the game makes. The core adds `BOT`, `CLK`, `S` and, with the flag `M`, the `M` lines. Part 1 (Reading a table) lists them.
- `W` says whose move it is, and has `-1` or `-` once the game is over.
- Unless a chapter says otherwise, a board shows everything to everyone, and the move list (the `M` lines) is sent only on the player's own turn.
- A move's tokens are fields. In a game with a list of legal moves, each `M` line holds the fields of one move, so a frontend can send them back as they are.
- The events of a move are the game's own kinds. A frontend that follows the board leaves them out of its kinds. The samples ask for them to show what they say. Where a game makes a move with no event, the board still changes.

### Reversi

Spec: [types/reversi-1.md](types/reversi-1.md).

| | |
|---|---|
| Type | `reversi/1`, ruleset `standard` |
| Players | 2 |
| Flags | none |
| Options | `size=n`: the board is n by n, even, 4 to 10. The default is 8. |

**Static data** (the `RULES` body): `BRD w h`.

**Board lines**:

| Line | Meaning |
|---|---|
| `R y cells` | Row y (1 at the top). It has one character per column: `.` is empty, and `0` or `1` is the seat whose disc it is. |
| `C n0 n1` | Discs per seat. |
| `W seat` | Whose move. It is `-1` when the game is over. |

**Moves**: one square, a column letter and a row number, as in `MOVE 1 d3`. The move list (`M`) holds every square that flips something. There is no pass token. When a player has no legal square, the server passes for them.

**Events**: `PUT seat sq FLP sq ...` (the disc placed and every disc it flipped), `PASS seat` (the seat could not move), `NEXT seat`, and `END win seat n0-n1` or `END draw n0-n1` (the disc counts).

**CHECK**: `OK flips n`, the discs the move would flip.

**Hidden**: nothing.

**Sizes**: a full 8 by 8 board is about 110 bytes, and an event's text is 10 to 40 bytes.

**Example**: a whole game on a 4 by 4 board. Each player's move reply also carries the other player's last move, which that player had not read yet.

```pnp reversi
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
# A 4 by 4 board, for a short game.
A> NEW^Ireversi^Istandard^Isize=4
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# ann reads the table: the static data, the board and her legal moves.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD^Iflags=M
A< EVENT^I1^I1^IRULES^I1
A< BRD^I4^I4
A< EVENT^I1^I2..5^I-
A< EVENT^I1^I6^IBOARD^I12
A< R^I1^I....
A< R^I2^I.10.
A< R^I3^I.01.
A< R^I4^I....
A< C^I2^I2
A< W^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< M^Ib1
A< M^Ia2
A< M^Id3
A< M^Ic4
A< OK^I6
# bob only learns the newest number.
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..6^I-
B< OK^I6
A> MOVE^I1^I@6/PUT,PASS,NEXT,END^Ib1
A< EVENT^I1^I7^IPUT^I0^Ib1^IFLP^Ib2
A< EVENT^I1^I8^INEXT^I1
A< EVENT^I1^I9..10^I-
A< OK^I10
B> MOVE^I1^I@6/PUT,PASS,NEXT,END^Ia1
B< EVENT^I1^I7^IPUT^I0^Ib1^IFLP^Ib2
B< EVENT^I1^I8^INEXT^I1
B< EVENT^I1^I9..10^I-
B< EVENT^I1^I11^IPUT^I1^Ia1^IFLP^Ib2
B< EVENT^I1^I12^INEXT^I0
B< EVENT^I1^I13..14^I-
B< OK^I14
A> MOVE^I1^I@10/PUT,PASS,NEXT,END^Ia2
A< EVENT^I1^I11^IPUT^I1^Ia1^IFLP^Ib2
A< EVENT^I1^I12^INEXT^I0
A< EVENT^I1^I13..14^I-
A< EVENT^I1^I15^IPUT^I0^Ia2^IFLP^Ib2
A< EVENT^I1^I16^INEXT^I1
A< EVENT^I1^I17..18^I-
A< OK^I18
B> MOVE^I1^I@14/PUT,PASS,NEXT,END^Ic1
B< EVENT^I1^I15^IPUT^I0^Ia2^IFLP^Ib2
B< EVENT^I1^I16^INEXT^I1
B< EVENT^I1^I17..18^I-
B< EVENT^I1^I19^IPUT^I1^Ic1^IFLP^Ib1^Ic2
B< EVENT^I1^I20^INEXT^I0
B< EVENT^I1^I21..22^I-
B< OK^I22
A> MOVE^I1^I@18/PUT,PASS,NEXT,END^Id1
A< EVENT^I1^I19^IPUT^I1^Ic1^IFLP^Ib1^Ic2
A< EVENT^I1^I20^INEXT^I0
A< EVENT^I1^I21..22^I-
A< EVENT^I1^I23^IPUT^I0^Id1^IFLP^Ic2
A< EVENT^I1^I24^INEXT^I1
A< EVENT^I1^I25..26^I-
A< OK^I26
B> MOVE^I1^I@22/PUT,PASS,NEXT,END^Ia3
B< EVENT^I1^I23^IPUT^I0^Id1^IFLP^Ic2
B< EVENT^I1^I24^INEXT^I1
B< EVENT^I1^I25..26^I-
B< EVENT^I1^I27^IPUT^I1^Ia3^IFLP^Ia2^Ib2^Ib3
B< EVENT^I1^I28^INEXT^I0
B< EVENT^I1^I29..30^I-
B< OK^I30
A> MOVE^I1^I@26/PUT,PASS,NEXT,END^Ia4
A< EVENT^I1^I27^IPUT^I1^Ia3^IFLP^Ia2^Ib2^Ib3
A< EVENT^I1^I28^INEXT^I0
A< EVENT^I1^I29..30^I-
A< EVENT^I1^I31^IPUT^I0^Ia4^IFLP^Ib3
A< EVENT^I1^I32^INEXT^I1
A< EVENT^I1^I33..34^I-
A< OK^I34
B> MOVE^I1^I@30/PUT,PASS,NEXT,END^Id2
B< EVENT^I1^I31^IPUT^I0^Ia4^IFLP^Ib3
B< EVENT^I1^I32^INEXT^I1
B< EVENT^I1^I33..34^I-
B< EVENT^I1^I35^IPUT^I1^Id2^IFLP^Ic2
B< EVENT^I1^I36^INEXT^I0
B< EVENT^I1^I37..38^I-
B< OK^I38
A> MOVE^I1^I@34/PUT,PASS,NEXT,END^Id3
A< EVENT^I1^I35^IPUT^I1^Id2^IFLP^Ic2
A< EVENT^I1^I36^INEXT^I0
A< EVENT^I1^I37..38^I-
A< EVENT^I1^I39^IPUT^I0^Id3^IFLP^Id2^Ic3
A< EVENT^I1^I40^INEXT^I1
A< EVENT^I1^I41..42^I-
A< OK^I42
B> MOVE^I1^I@38/PUT,PASS,NEXT,END^Ib4
B< EVENT^I1^I39^IPUT^I0^Id3^IFLP^Id2^Ic3
B< EVENT^I1^I40^INEXT^I1
B< EVENT^I1^I41..42^I-
B< EVENT^I1^I43^IPUT^I1^Ib4^IFLP^Ib3
B< EVENT^I1^I44^INEXT^I0
B< EVENT^I1^I45..46^I-
B< OK^I46
A> MOVE^I1^I@42/PUT,PASS,NEXT,END^Ic4
A< EVENT^I1^I43^IPUT^I1^Ib4^IFLP^Ib3
A< EVENT^I1^I44^INEXT^I0
A< EVENT^I1^I45..46^I-
A< EVENT^I1^I47^IPUT^I0^Ic4^IFLP^Ib4
A< EVENT^I1^I48^INEXT^I1
A< EVENT^I1^I49..50^I-
A< OK^I50
B> MOVE^I1^I@46/PUT,PASS,NEXT,END^Id4
B< EVENT^I1^I47^IPUT^I0^Ic4^IFLP^Ib4
B< EVENT^I1^I48^INEXT^I1
B< EVENT^I1^I49..50^I-
B< EVENT^I1^I51^IPUT^I1^Id4^IFLP^Ic3
B< EVENT^I1^I52^IEND^Iwin^I1^I6-10
B< EVENT^I1^I53..54^I-
B< OK^I54
# The other player reads the end, and the board that follows it.
A> EVENTS^I1^I50^Ikinds=PUT,END,BOARD
A< EVENT^I1^I51^IPUT^I1^Id4^IFLP^Ic3
A< EVENT^I1^I52^IEND^Iwin^I1^I6-10
A< EVENT^I1^I53^I-
A< EVENT^I1^I54^IBOARD^I7
A< R^I1^I1110
A< R^I2^I1110
A< R^I3^I1110
A< R^I4^I0001
A< C^I6^I10
A< W^I-1
A< S^IGame over: win 1 6-10
A< OK^I54
```

### Backgammon

Spec: [types/backgammon-1.md](types/backgammon-1.md).

| | |
|---|---|
| Type | `backgammon/1`, ruleset `standard` |
| Players | 2 |
| Flags | `staged` |
| Options | `cube=0` or `1` (the doubling cube, default 1). `match=n` (a match to n points, 1 to 99, default 0, a single game). |

The server rolls every die from the table's seed. The points are numbered 1 to 24 for both players. Seat 0 moves from 24 down to 1 and bears off below 1. Seat 1 moves from 1 up to 24 and bears off above 24. A frontend may turn the board round for display, and the numbers never change.

**Static data**: `BRD 24`.

**Board lines**:

| Line | Meaning |
|---|---|
| `P 1 c1 ... c12`, `P 13 c13 ... c24` | Checkers on each point. A positive number is seat 0, a negative one is seat 1, and 0 is empty. |
| `B n0 n1`, `O n0 n1` | Checkers on the bar, and borne off, per seat. |
| `D d ...` | The dice still to play this turn. `D` alone comes before the roll. |
| `C value owner` | The cube: its value and its owner, with `-` while it is centered. |
| `W seat` | Whose move. It is `-` when the game is over. |
| `Q phase` | `roll` (send `roll` or `double`), `move`, `take` (answer a double), `resign` (answer a resignation) or `over`. |
| `N n`, `DR d d` | The steps this roll requires, and the dice rolled this turn. |
| `CA a0 a1` | 1 if that seat may double at the start of its turn. |
| `L n`, `T seat points`, `G n [crawford]` | In a match: its length, the score and the game number. |
| `RS seat points kind` | A resignation offer waiting for an answer. |

**Moves**: a turn is staged, with one checker step for each `MOVE`. A step is `from-to`, where `from` is a point or `bar` and `to` is a point or `off`, such as `13-9`, `bar-22` or `6-off`. After the last step the play needs, `MOVE` answers `OK done`. Then send `END`, or `UNDO` to take a step back. With the cube on, a turn starts with `roll` or `double`, and a double is answered `take` or `drop`. On either player's turn, `resign-single`, `resign-gammon` or `resign-backgammon` offers to resign at that level, and the other player answers `accept` or `reject`. The move list holds every legal single step, with the rules on using as many dice as possible and the larger die already applied. A player with no legal step is passed.

**Events**: `OPEN d0 d1` (the opening roll, one die per seat, where the higher starts and plays both), `ROLL seat d d`, `STEPS seat n` (the steps this roll requires), `STEP seat from to [HIT]`, `UNDO seat from to`, `PASS seat`, `DBL seat value`, `TAKE seat value`, `DROP seat`, `OFFER seat points kind`, `ACCEPT seat`, `REJECT seat`, `NEXT seat` and `END win seat points single|gammon|backgammon`. In a match, a won game gives `WON seat points kind`, `SCORE s0 s1` and `GAME n [crawford]` before the next game's `OPEN`.

**CHECK**: `OK` with a word for an accepted step or answer, such as `ok`, `roll` or `take`.

**Hidden**: nothing. The dice of the next roll are not known to anyone until rolled.

**Sizes**: a full board is about 200 bytes, and a turn of two steps is under 60 bytes of events.

**Example**: the opening roll, one turn each (with a step taken back and played again), and a resignation offer accepted. The cube is off, so each turn starts with the server's roll.

```pnp backgammon
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
# No doubling cube: each turn starts with a roll.
A> NEW^Ibackgammon^Istandard^Icube=0
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# The opening roll: one die each. The higher die starts and plays both.
A> EVENTS^I1^I0^Ikinds=RULES,OPEN,ROLL,BOARD^Iflags=M
A< EVENT^I1^I1^IRULES^I1
A< BRD^I24
A< EVENT^I1^I2..4^I-
A< EVENT^I1^I5^IOPEN^I3^I2
A< EVENT^I1^I6^I-
A< EVENT^I1^I7^IROLL^I0^I3^I2
A< EVENT^I1^I8^I-
A< EVENT^I1^I9^IBOARD^I21
A< P^I1^I-2^I0^I0^I0^I0^I5^I0^I3^I0^I0^I0^I-5
A< P^I13^I5^I0^I0^I0^I-3^I0^I-5^I0^I0^I0^I0^I2
A< B^I0^I0
A< O^I0^I0
A< D^I3^I2
A< C^I1^I-
A< W^I0
A< Q^Imove
A< N^I2
A< DR^I3^I2
A< CA^I0^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< M^I13-10
A< M^I13-11
A< M^I24-21
A< M^I24-22
A< M^I6-3
A< M^I6-4
A< M^I8-5
A< M^I8-6
A< OK^I9
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..9^I-
B< OK^I9
A> MOVE^I1^I@9/STEP,UNDO,NEXT^I8-6
A< EVENT^I1^I10^ISTEP^I0^I8^I6
A< EVENT^I1^I11^I-
A< OK^Imore^I11
# Take the step back, and play it again.
A> UNDO^I1^I@11/STEP,UNDO,NEXT
A< EVENT^I1^I12^IUNDO^I0^I8^I6
A< EVENT^I1^I13^I-
A< OK^Imore^I13
A> MOVE^I1^I@13/STEP,UNDO,NEXT^I8-6
A< EVENT^I1^I14^ISTEP^I0^I8^I6
A< EVENT^I1^I15^I-
A< OK^Imore^I15
A> MOVE^I1^I@15/STEP,UNDO,NEXT^I8-5
A< EVENT^I1^I16^ISTEP^I0^I8^I5
A< EVENT^I1^I17^I-
A< OK^Idone^I17
A> END^I1^I@17/STEP,NEXT,ROLL
A< EVENT^I1^I18^INEXT^I1
A< EVENT^I1^I19^IROLL^I1^I2^I4
A< EVENT^I1^I20..22^I-
A< OK^I22
B> MOVE^I1^I@9/STEP,UNDO,NEXT^I19-23
B< EVENT^I1^I10^ISTEP^I0^I8^I6
B< EVENT^I1^I11^I-
B< EVENT^I1^I12^IUNDO^I0^I8^I6
B< EVENT^I1^I13^I-
B< EVENT^I1^I14^ISTEP^I0^I8^I6
B< EVENT^I1^I15^I-
B< EVENT^I1^I16^ISTEP^I0^I8^I5
B< EVENT^I1^I17^I-
B< EVENT^I1^I18^INEXT^I1
B< EVENT^I1^I19..22^I-
B< EVENT^I1^I23^ISTEP^I1^I19^I23
B< EVENT^I1^I24^I-
B< OK^Imore^I24
B> MOVE^I1^I@24/STEP,UNDO,NEXT^I19-21
B< EVENT^I1^I25^ISTEP^I1^I19^I21
B< EVENT^I1^I26^I-
B< OK^Idone^I26
B> END^I1^I@26/STEP,NEXT,ROLL
B< EVENT^I1^I27^INEXT^I0
B< EVENT^I1^I28^IROLL^I0^I2^I5
B< EVENT^I1^I29..31^I-
B< OK^I31
A> EVENTS^I1^I22^Ikinds=BOARD
A< EVENT^I1^I23..30^I-
A< EVENT^I1^I31^IBOARD^I13
A< P^I1^I-2^I0^I0^I0^I1^I6^I0^I1^I0^I0^I0^I-5
A< P^I13^I5^I0^I0^I0^I-3^I0^I-3^I0^I-1^I0^I-1^I2
A< B^I0^I0
A< O^I0^I0
A< D^I2^I5
A< C^I1^I-
A< W^I0
A< Q^Imove
A< N^I2
A< DR^I2^I5
A< CA^I0^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< OK^I31
# Offer to resign a single game.
A> MOVE^I1^I@31/OFFER,ACCEPT,END^Iresign-single
A< EVENT^I1^I32^IOFFER^I0^I1^Isingle
A< EVENT^I1^I33..35^I-
A< OK^I35
B> MOVE^I1^I@31/OFFER,ACCEPT,END^Iaccept
B< EVENT^I1^I32^IOFFER^I0^I1^Isingle
B< EVENT^I1^I33..35^I-
B< EVENT^I1^I36^IACCEPT^I1
B< EVENT^I1^I37^IEND^Iwin^I1^I1^Isingle
B< EVENT^I1^I38..39^I-
B< OK^I39
```

### Grid Words

Spec: [types/gridwords-1.md](types/gridwords-1.md).

| | |
|---|---|
| Type | `gridwords/1`, ruleset `standard` and any the operator adds |
| Players | 2 to 4 (`players=n`) |
| Flags | `nomoves` |
| Options | none |

A crossword-building tile game on a 15 by 15 board. Every word a play makes must be in the server's word list. This server's is ENABLE 1.0, `plugins/gridwords/words.txt`. Squares are `x y`, 1 to 15, across from the left and down from the top. The center is `8 8` (`h8` on a frontend's screen).

**Static data**: `BRD 15 15`, `CTR 8 8` (the square the first word covers), `PRM kind x y x y ...` (the premium squares by kind, which are `TW`, `DW`, `TL` and `DL`) and `TIL letter points count` (the tile set, where `_` is the blank). It is about 680 bytes, once. Each ruleset has its own bonus squares and tiles, so draw the board and the points from these lines rather than from values of your own.

**Board lines**:

| Line | Meaning |
|---|---|
| `X x y c ...` | Tiles on the board, as triples, up to 9 a line. Upper case is a tile, and lower case is a blank standing for that letter. |
| `R letters` | Your rack. `_` is a blank, and `R -` is empty. |
| `K seat n` | Tiles on each seat's rack. |
| `BAG n` | Tiles left in the bag. |
| `T seat points` | Scores. |
| `W seat` | Whose move. It is `-1` when the game is over. |
| `LAST seat x y dir word points` | The last word played. `dir` is `H` (across) or `V` (down). |
| `RK seat letters` | Only for a server extension, with the flag `O` at a table marked integrity=false. Every seat's rack (`RK seat -` when it is empty). |
| `BO letters` | Only for a server extension, as `RK`. The bag in draw order, with the next tile first, up to 60 letters a line (`BO -` when it is empty). |

**Moves**: `PLAY x y H|V letters` writes the whole main word from its first square, across (`H`) or down (`V`), including letters already on the board. A `_` before a letter plays a blank as that letter, as in `PLAY 8 8 H HEL_LO`. `EXCH letters` exchanges tiles while the bag holds at least 7. `PASS` passes. Under `standard`, two full rounds of passes and exchanges end the game. A ruleset the operator adds may set another number of turns.

**Events**: `PLAY seat x y H|V word points`, `X x y c ...` (the new tiles), `DRAW seat n` (how many, never which), `EXCH seat n`, `PASS seat` and `NEXT seat`. At the end come `ADJ seat ±n letters` (each rack's tiles taken off its score) and `END win seat s0/s1/...` or `END draw s0/s1/...`.

**CHECK**: `CHECK table PLAY ...` tries a word and answers `OK points word word ...` with every word the play makes, or the reason it is refused (`ERROR ILLEGAL not in the word list: ...`). It works when it is not your turn too, so a player can plan while waiting. `CHECK` of `EXCH` or `PASS` answers `OK 0` when allowed.

**Hidden**: each rack. `R` is only in a seated player's own board. The others see the count (`K`), and `DRAW` never names a tile. Watchers see no rack. `RK` and `BO` go only to a server extension whose program receives the bag and every rack at a table marked integrity=false (below). A player's own program never gets them.

**Tables marked integrity=false**: a table where the server gives out something it normally keeps, which today is a table with a Networdz player (protocols.md, Networdz). It carries `integrity=false` in `LIST`, the line `INTEGRITY false text` in its board and an `INTEGRITY false text` event (protocol.md, Tables marked integrity=false). Nothing else changes. The moves, the turns and the end are as at any table, and each player's board still shows only their own rack. Show the event as a line in the table's log ("Integrity: text."), so the player knows.

**Sizes**: the static data is about 680 bytes once, a mid-game board is about 600 bytes, and a play is four events of 6 to 40 bytes.

**Example**: a word from each player, then an exchange and passes end the game. The racks' points come off the scores. The static data comes first, and it is long.

```pnp gridwords
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
A> NEW^Igridwords^Istandard
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# The RULES body is the static geometry. A program keeps it.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD
A< EVENT^I1^I1^IRULES^I37
A< BRD^I15^I15
A< CTR^I8^I8
A< PRM^ITW^I1^I1^I8^I1^I15^I1^I1^I8^I15^I8^I1^I15^I8^I15^I15^I15
A< PRM^IDW^I2^I2^I14^I2^I3^I3^I13^I3^I4^I4^I12^I4^I8^I8^I4^I12^I12^I12^I3^I13
A< PRM^IDW^I13^I13^I2^I14^I14^I14
A< PRM^ITL^I6^I2^I10^I2^I8^I4^I5^I5^I11^I5^I2^I6^I14^I6^I4^I8^I12^I8^I2^I10
A< PRM^ITL^I14^I10^I5^I11^I11^I11^I8^I12^I6^I14^I10^I14
A< PRM^IDL^I4^I1^I12^I1^I7^I3^I9^I3^I1^I4^I15^I4^I6^I6^I10^I6^I3^I7^I7^I7
A< PRM^IDL^I9^I7^I13^I7^I3^I9^I7^I9^I9^I9^I13^I9^I6^I10^I10^I10^I1^I12^I15^I12
A< PRM^IDL^I7^I13^I9^I13^I4^I15^I12^I15
A< TIL^IA^I1^I9
A< TIL^IB^I3^I2
A< TIL^IC^I2^I3
A< TIL^ID^I2^I4
A< TIL^IE^I1^I11
A< TIL^IF^I4^I2
A< TIL^IG^I3^I3
A< TIL^IH^I3^I3
A< TIL^II^I1^I8
A< TIL^IJ^I8^I1
A< TIL^IK^I5^I1
A< TIL^IL^I1^I4
A< TIL^IM^I3^I2
A< TIL^IN^I1^I6
A< TIL^IO^I1^I8
A< TIL^IP^I3^I2
A< TIL^IQ^I10^I1
A< TIL^IR^I1^I6
A< TIL^IS^I1^I4
A< TIL^IT^I1^I7
A< TIL^IU^I2^I3
A< TIL^IV^I5^I2
A< TIL^IW^I4^I2
A< TIL^IX^I7^I1
A< TIL^IY^I3^I2
A< TIL^IZ^I10^I1
A< TIL^I_^I0^I2
A< EVENT^I1^I2..5^I-
A< EVENT^I1^I6^IBOARD^I9
A< R^IRTHIOVT
A< K^I0^I7
A< K^I1^I7
A< BAG^I86
A< T^I0^I0
A< T^I1^I0
A< W^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< OK^I6
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..6^I-
B< OK^I6
# Check a play: these letters are not a word.
A> CHECK^I1^IPLAY^I8^I8^IH^IHTORT
A< ERROR^IILLEGAL^Inot in the word list: HTORT
# This one is: the points and the words.
A> CHECK^I1^IPLAY^I8^I8^IH^ITROTH
A< OK^I26 TROTH
A> MOVE^I1^I@6/PLAY,DRAW,EXCH,PASS,NEXT,ADJ,END^IPLAY^I8^I8^IH^ITROTH
A< EVENT^I1^I7^IPLAY^I0^I8^I8^IH^ITROTH^I26
A< EVENT^I1^I8^I-
A< EVENT^I1^I9^IDRAW^I0^I5
A< EVENT^I1^I10^INEXT^I1
A< EVENT^I1^I11..12^I-
A< OK^I12
# bob reads the board as he sees it: his own rack, and the number of tiles on ann's.
B> EVENTS^I1^I6^Ikinds=BOARD
B< EVENT^I1^I7..11^I-
B< EVENT^I1^I12^IBOARD^I11
B< X^I8^I8^IT^I9^I8^IR^I10^I8^IO^I11^I8^IT^I12^I8^IH
B< R^IAROOETN
B< K^I0^I7
B< K^I1^I7
B< BAG^I81
B< T^I0^I26
B< T^I1^I0
B< W^I1
B< LAST^I0^I8^I8^IH^ITROTH^I26
B< CLK^I1^I<secs>^I86400
B< S^IYour move
B< OK^I12
B> CHECK^I1^IPLAY^I8^I6^IV^IANTE
B< OK^I4 ANTE
B> MOVE^I1^I@12/PLAY,DRAW,EXCH,PASS,NEXT,ADJ,END^IPLAY^I8^I6^IV^IANTE
B< EVENT^I1^I13^IPLAY^I1^I8^I6^IV^IANTE^I4
B< EVENT^I1^I14^I-
B< EVENT^I1^I15^IDRAW^I1^I3
B< EVENT^I1^I16^INEXT^I0
B< EVENT^I1^I17..18^I-
B< OK^I18
A> EVENTS^I1^I12^Ikinds=BOARD
A< EVENT^I1^I13..17^I-
A< EVENT^I1^I18^IBOARD^I11
A< X^I8^I6^IA^I8^I7^IN^I8^I8^IT^I9^I8^IR^I10^I8^IO^I11^I8^IT^I12^I8^IH^I8^I9^IE
A< R^IIVXAEEQ
A< K^I0^I7
A< K^I1^I7
A< BAG^I78
A< T^I0^I26
A< T^I1^I4
A< W^I0
A< LAST^I1^I8^I6^IV^IANTE^I4
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< OK^I18
# Two passes or exchanges by each player end the game.
A> MOVE^I1^I@18/PLAY,DRAW,EXCH,PASS,NEXT,ADJ,END^IEXCH^IIV
A< EVENT^I1^I19^IEXCH^I0^I2
A< EVENT^I1^I20^INEXT^I1
A< EVENT^I1^I21..22^I-
A< OK^I22
B> MOVE^I1^I@18/PLAY,DRAW,EXCH,PASS,NEXT,ADJ,END^IPASS
B< EVENT^I1^I19^IEXCH^I0^I2
B< EVENT^I1^I20^INEXT^I1
B< EVENT^I1^I21..22^I-
B< EVENT^I1^I23^IPASS^I1
B< EVENT^I1^I24^INEXT^I0
B< EVENT^I1^I25..26^I-
B< OK^I26
A> MOVE^I1^I@22/PLAY,DRAW,EXCH,PASS,NEXT,ADJ,END^IPASS
A< EVENT^I1^I23^IPASS^I1
A< EVENT^I1^I24^INEXT^I0
A< EVENT^I1^I25..26^I-
A< EVENT^I1^I27^IPASS^I0
A< EVENT^I1^I28^INEXT^I1
A< EVENT^I1^I29..30^I-
A< OK^I30
B> MOVE^I1^I@26/PLAY,DRAW,EXCH,PASS,NEXT,ADJ,END^IPASS
B< EVENT^I1^I27^IPASS^I0
B< EVENT^I1^I28^INEXT^I1
B< EVENT^I1^I29..30^I-
B< EVENT^I1^I31^IPASS^I1
B< EVENT^I1^I32^IADJ^I0^I-25^IXAEEQNW
B< EVENT^I1^I33^IADJ^I1^I-9^IROOTUDE
B< EVENT^I1^I34^IEND^Iwin^I0^I1/-5
B< EVENT^I1^I35..36^I-
B< OK^I36
A> EVENTS^I1^I30^Ikinds=END,BOARD
A< EVENT^I1^I31..33^I-
A< EVENT^I1^I34^IEND^Iwin^I0^I1/-5
A< EVENT^I1^I35^I-
A< EVENT^I1^I36^IBOARD^I10
A< X^I8^I6^IA^I8^I7^IN^I8^I8^IT^I9^I8^IR^I10^I8^IO^I11^I8^IT^I12^I8^IH^I8^I9^IE
A< R^IXAEEQNW
A< K^I0^I7
A< K^I1^I7
A< BAG^I78
A< T^I0^I1
A< T^I1^I-5
A< W^I-1
A< LAST^I1^I8^I6^IV^IANTE^I4
A< S^IGame over: win 0 1/-5
A< OK^I36
```

### Cannon Fire

Spec: [types/cannonfire-1.md](types/cannonfire-1.md).

| | |
|---|---|
| Type | `cannonfire/1`, ruleset `classic` |
| Players | 2 to 8 (`players=n`) |
| Flags | `nomoves`, `drop` |
| Options | `w=n` (the arena's width, 40 to 200, at least 8 columns a player, default 72). `seed=n` (the landscape and wind from this number instead of the table's seed). `wind=0` or `1` (default 1). |

Tanks on a landscape that shells dig into, taking turns to fire. Before its shot a tank may drive a short way, four times a game. All the physics run on the server in whole numbers, so a frontend never simulates anything. The events say where the shell went and what it did. The spec gives every rule and constant, so another program can replay a game exactly.

**Static data**: `ARN w h`, the arena's width and greatest height (63).

**Board lines**:

| Line | Meaning |
|---|---|
| `Z x chars` | The terrain from column x on, one character per column. A height h is the character `chr(48 + h)` (`0` to `o`). Up to 60 a line. |
| `K seat x hp` | A tank: its column and hit points (0 is destroyed). It stands on the terrain of its column. |
| `A seat angle power` | Each seat's last aim. |
| `L seat moves` | The moves each tank has left this game (4 at the start). |
| `N w` | The wind, -9 to 9. A positive number blows towards higher columns. |
| `H x y` | Where the last shell burst. |
| `W seat` | Whose shot. It is `-1` when the game is over. |
| `B budget moved` | The path one move may use, in tenths of a column (the arena's width, a tenth of it in columns), and `1` once the seat on turn has moved this turn. |
| `T seat points` | Scores. |
| `G g0 g1 ...` | Once a seat has left, 1 for each seat that left. |

**Moves**: a turn is an optional move, then a shot. `MOVE L n` or `MOVE R n` (or `MOVE -n`, `MOVE +n`) drives towards lower or higher columns using up to n columns of path, measured along the ground, so a slope takes more path than the flat. The tank goes as far as it can. The arena's edge, another tank or wreck, and a step of more than 4 units stop it. A player may make one move a turn, before the shot, and four a game. The turn stays with the player, so there is no `NEXT` and the turn clock runs on. `FIRE angle power` takes an angle from 0 to 180 (0 is towards higher columns, 90 is straight up) and a power from 0 to 100. It ends the turn. The word `MOVE` is the first token of a driving move, so `MOVE 1 MOVE L 7` is the request `MOVE`, the table 1, and the move `MOVE L 7`.

**Events**: a move gives `MOVE seat from to used left` (the columns, the path used in tenths of a column, and the moves left). A shot gives these in order: `FIRE seat angle power`, then `TRJ x y ...` (up to 18 points of the flight, 6 a line), then `HIT x y r` (the burst and the crater's radius) or `OUT x` (the shell left the arena), then `DMG seat hp` (the tank's hit points after the blast, which takes 20 for a direct hit and less with distance), then `ZCH x chars` (the changed terrain, as in `Z`), `FALL seat x hp` (a tank whose ground dropped, where falls do no damage), `DIE seat`, and `N w` (a new wind). Then comes `NEXT seat` or `END win seat s0-s1-...` / `END draw s0-s1-...`. A frontend that skips `TRJ` just shows the burst.

**CHECK**: for a shot, `OK angle a power p` when the numbers are in range and it is your turn. It does not say where the shell will land. For a move, `OK from x0 to x1 used u of b` says where the tank would end up and the path it would use.

**Hidden**: nothing.

**Sizes**: a full board is about 150 bytes for two players and 270 for eight. A move is about 20 bytes of events, and a shot 100 to 250.

**Example**: the landscape of the spec's recorded game (`seed=2026`). ann moves up a slope, then fires. bob climbs out of the crater and fires back. ann fires again, and the game goes on from there.

```pnp cannonfire
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
# seed=2026: the landscape and wind of the type spec's recorded game.
A> NEW^Icannonfire^Iclassic^Iseed=2026
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# The RULES body has the arena's size. The board has the terrain, the tanks and the wind.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD
A< EVENT^I1^I1^IRULES^I1
A< ARN^I72^I63
A< EVENT^I1^I2..6^I-
A< EVENT^I1^I7^IBOARD^I15
A< Z^I0^IQNOMONKMMKKKKLLKLLKJJHFHGFIIIKLMOLKKKJHFFFFEFCCDCCAA?<877878
A< Z^I60^I666556675566
A< K^I0^I11^I100
A< K^I1^I61^I100
A< A^I0^I45^I50
A< A^I1^I135^I50
A< L^I0^I4
A< L^I1^I4
A< N^I-4
A< W^I0
A< B^I72^I0
A< T^I0^I0
A< T^I1^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour shot
A< OK^I7
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..7^I-
B< OK^I7
# CHECK previews a move: where the tank would end up, and the path it would use of the budget, in tenths of a column (7.2 columns in a 72-column arena).
A> CHECK^I1^IMOVE^IL^I7
A< OK^Ifrom 11 to 7 used 52 of 72
# Up the slope: 4 columns for 5.2 columns of path. No NEXT: ann still has the turn and fires next.
A> MOVE^I1^I@7/MOVE,FIRE,HIT,DMG,FALL,DIE,NEXT,END^IMOVE^IL^I7
A< EVENT^I1^I8^IMOVE^I0^I11^I7^I52^I3
A< EVENT^I1^I9..10^I-
A< OK^I10
# One move a turn.
A> MOVE^I1^I@10/MOVE,FIRE,HIT,DMG,FALL,DIE,NEXT,END^IMOVE^IR^I2
A< ERROR^IILLEGAL^Ione move a turn, and you have moved, so now fire
# CHECK checks the shot's numbers only.
A> CHECK^I1^IFIRE^I73^I98
A< OK^Iangle 73 power 98
# A direct hit takes 20, the most a shot does (less with distance, none from 10 away). The crater drops bob's tank 6; it falls with the ground, unharmed.
A> MOVE^I1^I@10/MOVE,FIRE,HIT,DMG,FALL,DIE,NEXT,END^IFIRE^I73^I98
A< EVENT^I1^I11^IFIRE^I0^I73^I98
A< EVENT^I1^I12..14^I-
A< EVENT^I1^I15^IHIT^I61^I7^I7
A< EVENT^I1^I16^IDMG^I1^I80
A< EVENT^I1^I17^I-
A< EVENT^I1^I18^IFALL^I1^I61^I80
A< EVENT^I1^I19^I-
A< EVENT^I1^I20^INEXT^I1
A< EVENT^I1^I21..22^I-
A< OK^I22
# The other tank sees the events it missed first. Its move climbs out of the crater: 5 columns for 6.2 columns of path.
B> MOVE^I1^I@7/MOVE,FIRE,HIT,DMG,FALL,DIE,NEXT,END^IMOVE^IR^I7
B< EVENT^I1^I8^IMOVE^I0^I11^I7^I52^I3
B< EVENT^I1^I9..10^I-
B< EVENT^I1^I11^IFIRE^I0^I73^I98
B< EVENT^I1^I12..14^I-
B< EVENT^I1^I15^IHIT^I61^I7^I7
B< EVENT^I1^I16^IDMG^I1^I80
B< EVENT^I1^I17^I-
B< EVENT^I1^I18^IFALL^I1^I61^I80
B< EVENT^I1^I19^I-
B< EVENT^I1^I20^INEXT^I1
B< EVENT^I1^I21..22^I-
B< EVENT^I1^I23^IMOVE^I1^I61^I66^I62^I3
B< EVENT^I1^I24..25^I-
B< OK^I25
B> MOVE^I1^I@25/MOVE,FIRE,HIT,DMG,FALL,DIE,NEXT,END^IFIRE^I104^I100
B< EVENT^I1^I26^IFIRE^I1^I104^I100
B< EVENT^I1^I27..29^I-
B< EVENT^I1^I30^IHIT^I7^I30^I7
B< EVENT^I1^I31^IDMG^I0^I80
B< EVENT^I1^I32^I-
B< EVENT^I1^I33^IFALL^I0^I7^I80
B< EVENT^I1^I34^I-
B< EVENT^I1^I35^INEXT^I0
B< EVENT^I1^I36..37^I-
B< OK^I37
# ann fires without moving. She has 3 moves left.
A> MOVE^I1^I@22/MOVE,FIRE,HIT,DMG,FALL,DIE,NEXT,END^IFIRE^I73^I98
A< EVENT^I1^I23^IMOVE^I1^I61^I66^I62^I3
A< EVENT^I1^I24..25^I-
A< EVENT^I1^I26^IFIRE^I1^I104^I100
A< EVENT^I1^I27..29^I-
A< EVENT^I1^I30^IHIT^I7^I30^I7
A< EVENT^I1^I31^IDMG^I0^I80
A< EVENT^I1^I32^I-
A< EVENT^I1^I33^IFALL^I0^I7^I80
A< EVENT^I1^I34^I-
A< EVENT^I1^I35^INEXT^I0
A< EVENT^I1^I36..37^I-
A< EVENT^I1^I38^IFIRE^I0^I73^I98
A< EVENT^I1^I39..41^I-
A< EVENT^I1^I42^IHIT^I66^I4^I7
A< EVENT^I1^I43^IDMG^I1^I60
A< EVENT^I1^I44^I-
A< EVENT^I1^I45^IFALL^I1^I66^I60
A< EVENT^I1^I46^I-
A< EVENT^I1^I47^INEXT^I1
A< EVENT^I1^I48..49^I-
A< OK^I49
# Five direct hits destroy a tank, so a game runs to ten shots or more.
B> EVENTS^I1^I37^Ikinds=BOARD
B< EVENT^I1^I38..48^I-
B< EVENT^I1^I49^IBOARD^I16
B< Z^I0^IPKJIHHHGHHHIJKLKLLKJJHFHGFIIIKLMOLKKKJHFFFFEFCCDCCAA?<743211
B< Z^I60^I100000000000
B< K^I0^I7^I80
B< K^I1^I66^I60
B< A^I0^I73^I98
B< A^I1^I104^I100
B< L^I0^I3
B< L^I1^I3
B< N^I-5
B< H^I66^I4
B< W^I1
B< B^I72^I0
B< T^I0^I40
B< T^I1^I20
B< CLK^I1^I<secs>^I86400
B< S^IYour shot
B< OK^I49
```

### Dots and Boxes

Spec: [types/dotsandboxes-1.md](types/dotsandboxes-1.md).

| | |
|---|---|
| Type | `dotsandboxes/1`, rulesets `standard` and `majority`. The `majority` board is 13 boxes across and 11 down, for two players only, and the game ends as soon as one player holds more than half the boxes. |
| Players | 2 to 4 (`players=n`) |
| Flags | `drop` |
| Options | `size=n` or `size=wxh`: boxes across (and down), 3 to 9 each way. The default is 5. Under `majority` the board is always 13 by 11. |

Dots are a column letter and a row number, with `a1` at the top left. A line joins two neighboring dots. A box is named by its upper left dot.

**Static data**: `BRD w h`, boxes across and down.

**Board lines**:

| Line | Meaning |
|---|---|
| `HL y cells` | The lines across in dot row y: `.` is open, and `-` is drawn. |
| `VL y cells` | The lines down from dot row y: `.` is open, and a vertical bar (ASCII 124) is drawn. |
| `BX y cells` | The boxes in row y: `.` is open, or the seat that closed it. |
| `C n0 n1 ...` | Boxes per seat. |
| `G g0 g1 ...` | Once a seat has left, 1 for each seat that left. |
| `LL line` | The last line drawn. |
| `W seat` | Whose move. It is `-` when the game is over. |

**Moves**: a line as its two dots, `a1-b1` (across) or `c2-c3` (down). The server also takes the dots in either order, without the dash, or as two tokens (`MOVE 1 a1 b1`). A player who closes a box moves again. The move list holds every open line.

**Events**: `LINE seat line [BOX box ...]` (the boxes it closed), `NEXT seat` after every move (also when the same player moves again, so the clock starts afresh), `GONE seat resign|timeout`, and `END win seat n0-n1-...` or `END draw n0-n1-...`.

**CHECK**: `OK boxes n`, the boxes the line would close.

**Hidden**: nothing.

**Sizes**: a full board is about 270 bytes on 5 by 5 and 530 on 9 by 9, plus 9 to 11 bytes for each `M` line. An event's text is 10 to 30 bytes.

**Example**: three players. A box closed earns another move. One player resigns and the other two play on. Then a resignation with two seats left ends the game.

```pnp dotsandboxes
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
C> PARLORNET/1
C< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
C> REGISTER^Icy
C< OK^I-
A> NEW^Idotsandboxes^Istandard^Iplayers=3^Isize=3
A< OK^I1
A> JOIN^I1
A< OK^I0
B> JOIN^I1
B< OK^I1
C> JOIN^I1
C< OK^I2
A> EVENTS^I1^I0^Ikinds=RULES,BOARD
A< EVENT^I1^I1^IRULES^I1
A< BRD^I3^I3
A< EVENT^I1^I2..6^I-
A< EVENT^I1^I7^IBOARD^I14
A< HL^I1^I...
A< HL^I2^I...
A< HL^I3^I...
A< HL^I4^I...
A< VL^I1^I....
A< VL^I2^I....
A< VL^I3^I....
A< BX^I1^I...
A< BX^I2^I...
A< BX^I3^I...
A< C^I0^I0^I0
A< W^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< OK^I7
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..7^I-
B< OK^I7
C> EVENTS^I1^I0^Ikinds=-
C< EVENT^I1^I1..7^I-
C< OK^I7
A> MOVE^I1^I@7/LINE,GONE,END^Ia1-b1
A< EVENT^I1^I8^ILINE^I0^Ia1-b1
A< EVENT^I1^I9..11^I-
A< OK^I11
B> MOVE^I1^I@7/LINE,GONE,END^Ia1-a2
B< EVENT^I1^I8^ILINE^I0^Ia1-b1
B< EVENT^I1^I9..11^I-
B< EVENT^I1^I12^ILINE^I1^Ia1-a2
B< EVENT^I1^I13..15^I-
B< OK^I15
# Either dot first, the dash left out: the event names the line.
C> MOVE^I1^I@7/LINE,GONE,END^Ib2b1
C< EVENT^I1^I8^ILINE^I0^Ia1-b1
C< EVENT^I1^I9..11^I-
C< EVENT^I1^I12^ILINE^I1^Ia1-a2
C< EVENT^I1^I13..15^I-
C< EVENT^I1^I16^ILINE^I2^Ib1-b2
C< EVENT^I1^I17..19^I-
C< OK^I19
# How many boxes would this line close?
A> CHECK^I1^Ia2-b2
A< OK^Iboxes 1
# It closes box a1: ann moves again.
A> MOVE^I1^I@11/LINE,GONE,END^Ia2-b2
A< EVENT^I1^I12^ILINE^I1^Ia1-a2
A< EVENT^I1^I13..15^I-
A< EVENT^I1^I16^ILINE^I2^Ib1-b2
A< EVENT^I1^I17..19^I-
A< EVENT^I1^I20^ILINE^I0^Ia2-b2^IBOX^Ia1
A< EVENT^I1^I21..23^I-
A< OK^I23
A> MOVE^I1^I@23/LINE,GONE,END^Ic3-d3
A< EVENT^I1^I24^ILINE^I0^Ic3-d3
A< EVENT^I1^I25..27^I-
A< OK^I27
B> EVENTS^I1^I15^Ikinds=BOARD
B< EVENT^I1^I16..26^I-
B< EVENT^I1^I27^IBOARD^I15
B< HL^I1^I-..
B< HL^I2^I-..
B< HL^I3^I..-
B< HL^I4^I...
B< VL^I1^I||..
B< VL^I2^I....
B< VL^I3^I....
B< BX^I1^I0..
B< BX^I2^I...
B< BX^I3^I...
B< C^I1^I0^I0
B< LL^Ic3-d3
B< W^I1
B< CLK^I1^I<secs>^I86400
B< S^IYour move
B< OK^I27
# With three playing, cy leaves and the others play on.
C> RESIGN^I1^I@19/LINE,GONE,END
C< EVENT^I1^I20^ILINE^I0^Ia2-b2^IBOX^Ia1
C< EVENT^I1^I21..23^I-
C< EVENT^I1^I24^ILINE^I0^Ic3-d3
C< EVENT^I1^I25..27^I-
C< EVENT^I1^I28^IGONE^I2^Iresign
C< EVENT^I1^I29^I-
C< OK^I29
B> MOVE^I1^I@27/LINE,GONE,END^Ia4-b4
B< EVENT^I1^I28^IGONE^I2^Iresign
B< EVENT^I1^I29^I-
B< EVENT^I1^I30^ILINE^I1^Ia4-b4
B< EVENT^I1^I31..33^I-
B< OK^I33
A> MOVE^I1^I@27/LINE,GONE,END^Ic1-c2
A< EVENT^I1^I28^IGONE^I2^Iresign
A< EVENT^I1^I29^I-
A< EVENT^I1^I30^ILINE^I1^Ia4-b4
A< EVENT^I1^I31..33^I-
A< EVENT^I1^I34^ILINE^I0^Ic1-c2
A< EVENT^I1^I35..37^I-
A< OK^I37
# With two left, a resignation ends the game.
B> RESIGN^I1^I@33/LINE,GONE,END
B< EVENT^I1^I34^ILINE^I0^Ic1-c2
B< EVENT^I1^I35..37^I-
B< EVENT^I1^I38^IEND^Iresign^I1
B< EVENT^I1^I39^I-
B< OK^I39
C> EVENTS^I1^I29^Ikinds=GONE,END,BOARD
C< EVENT^I1^I30..36^I-
C< EVENT^I1^I37^IBOARD
C< EVENT^I1^I38^IEND^Iresign^I1
C< EVENT^I1^I39^IBOARD^I15
C< HL^I1^I-..
C< HL^I2^I-..
C< HL^I3^I..-
C< HL^I4^I-..
C< VL^I1^I|||.
C< VL^I2^I....
C< VL^I3^I....
C< BX^I1^I0..
C< BX^I2^I...
C< BX^I3^I...
C< C^I1^I0^I0
C< G^I0^I0^I1
C< LL^Ic1-c2
C< W^I-1
C< S^IGame over: bob resigned
C< OK^I39
```

### Five in a Row

Spec: [types/fiveinarow-1.md](types/fiveinarow-1.md).

| | |
|---|---|
| Type | `fiveinarow/1`, rulesets `freestyle` (five or more in a line wins) and `standard` (exactly five, and six or more does not win) |
| Players | 2 |
| Flags | `nomoves` |
| Options | `size=n`: the board is n by n points, 9 to 20. The default is 15. |

**Static data**: `BRD w h` and `RUL rules`.

**Board lines**:

| Line | Meaning |
|---|---|
| `P seat pt ...` | One seat's stones in the order played. Several `P` lines for many stones, which a frontend appends. |
| `C n0 n1` | Stones per seat. |
| `L seat pt` | The last stone. |
| `F pt ...` | The winning line, once there is one. |
| `W seat` | Whose move. It is `-1` when the game is over. |

**Moves**: one point, as in `MOVE 1 h8`. Every empty point is legal, so there is no move list.

**Events**: `PUT seat pt`, `NEXT seat`, and `END win seat pt-pt` (the two ends of the winning line) or `END draw n0-n1` (a full board).

**CHECK**: `OK wins` for a winning move, and `OK` for any other legal one.

**Hidden**: nothing.

**Sizes**: about 60 bytes at the start and 200 after 40 stones. An event's text is 10 to 15 bytes.

**Example**: a short game on a 9 by 9 board. Seat 0 makes five down the e column.

```pnp fiveinarow
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
A> NEW^Ifiveinarow^Ifreestyle^Isize=9
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# ann reads the table: the static data, the board and her legal moves.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD^Iflags=
A< EVENT^I1^I1^IRULES^I2
A< BRD^I9^I9
A< RUL^Ifreestyle
A< EVENT^I1^I2..5^I-
A< EVENT^I1^I6^IBOARD^I4
A< C^I0^I0
A< W^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< OK^I6
# bob only learns the newest number.
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..6^I-
B< OK^I6
A> MOVE^I1^I@6/PUT,NEXT,END^Ie5
A< EVENT^I1^I7^IPUT^I0^Ie5
A< EVENT^I1^I8^INEXT^I1
A< EVENT^I1^I9..10^I-
A< OK^I10
B> MOVE^I1^I@6/PUT,NEXT,END^Ia9
B< EVENT^I1^I7^IPUT^I0^Ie5
B< EVENT^I1^I8^INEXT^I1
B< EVENT^I1^I9..10^I-
B< EVENT^I1^I11^IPUT^I1^Ia9
B< EVENT^I1^I12^INEXT^I0
B< EVENT^I1^I13..14^I-
B< OK^I14
A> MOVE^I1^I@10/PUT,NEXT,END^Ie4
A< EVENT^I1^I11^IPUT^I1^Ia9
A< EVENT^I1^I12^INEXT^I0
A< EVENT^I1^I13..14^I-
A< EVENT^I1^I15^IPUT^I0^Ie4
A< EVENT^I1^I16^INEXT^I1
A< EVENT^I1^I17..18^I-
A< OK^I18
B> MOVE^I1^I@14/PUT,NEXT,END^Ib9
B< EVENT^I1^I15^IPUT^I0^Ie4
B< EVENT^I1^I16^INEXT^I1
B< EVENT^I1^I17..18^I-
B< EVENT^I1^I19^IPUT^I1^Ib9
B< EVENT^I1^I20^INEXT^I0
B< EVENT^I1^I21..22^I-
B< OK^I22
A> MOVE^I1^I@18/PUT,NEXT,END^Ie3
A< EVENT^I1^I19^IPUT^I1^Ib9
A< EVENT^I1^I20^INEXT^I0
A< EVENT^I1^I21..22^I-
A< EVENT^I1^I23^IPUT^I0^Ie3
A< EVENT^I1^I24^INEXT^I1
A< EVENT^I1^I25..26^I-
A< OK^I26
B> MOVE^I1^I@22/PUT,NEXT,END^Ic9
B< EVENT^I1^I23^IPUT^I0^Ie3
B< EVENT^I1^I24^INEXT^I1
B< EVENT^I1^I25..26^I-
B< EVENT^I1^I27^IPUT^I1^Ic9
B< EVENT^I1^I28^INEXT^I0
B< EVENT^I1^I29..30^I-
B< OK^I30
A> MOVE^I1^I@26/PUT,NEXT,END^Ie2
A< EVENT^I1^I27^IPUT^I1^Ic9
A< EVENT^I1^I28^INEXT^I0
A< EVENT^I1^I29..30^I-
A< EVENT^I1^I31^IPUT^I0^Ie2
A< EVENT^I1^I32^INEXT^I1
A< EVENT^I1^I33..34^I-
A< OK^I34
B> MOVE^I1^I@30/PUT,NEXT,END^Id9
B< EVENT^I1^I31^IPUT^I0^Ie2
B< EVENT^I1^I32^INEXT^I1
B< EVENT^I1^I33..34^I-
B< EVENT^I1^I35^IPUT^I1^Id9
B< EVENT^I1^I36^INEXT^I0
B< EVENT^I1^I37..38^I-
B< OK^I38
A> EVENTS^I1^I34^Ikinds=BOARD
A< EVENT^I1^I35..37^I-
A< EVENT^I1^I38^IBOARD^I7
A< P^I0^Ie5^Ie4^Ie3^Ie2
A< P^I1^Ia9^Ib9^Ic9^Id9
A< C^I4^I4
A< L^I1^Id9
A< W^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< OK^I38
A> CHECK^I1^If5
A< OK
# CHECK says whether a move wins.
A> CHECK^I1^Ie6
A< OK^Iwins
A> MOVE^I1^I@38/PUT,NEXT,END^Ie6
A< EVENT^I1^I39^IPUT^I0^Ie6
A< EVENT^I1^I40^IEND^Iwin^I0^Ie2-e6
A< EVENT^I1^I41..42^I-
A< OK^I42
B> EVENTS^I1^I38^Ikinds=END,BOARD
B< EVENT^I1^I39^I-
B< EVENT^I1^I40^IEND^Iwin^I0^Ie2-e6
B< EVENT^I1^I41^I-
B< EVENT^I1^I42^IBOARD^I7
B< P^I0^Ie5^Ie4^Ie3^Ie2^Ie6
B< P^I1^Ia9^Ib9^Ic9^Id9
B< C^I5^I4
B< L^I0^Ie6
B< F^Ie2^Ie3^Ie4^Ie5^Ie6
B< W^I-1
B< S^IGame over: win 0 e2-e6
B< OK^I42
```

### Mancala

Spec: [types/mancala-1.md](types/mancala-1.md).

| | |
|---|---|
| Type | `mancala/1`, rulesets `kalah` (store rules) and `oware` (Oware, abapa rules) |
| Players | 2 |
| Flags | none |
| Options | `seeds=n` (kalah only: seeds per pit at the start, 3 to 6, default 4) |

Two rows of six pits and a store for each seat. Seeds are sown counterclockwise from the mover's own pits.

**Static data**: `BRD 6`, the pits per row.

**Board lines**:

| Line | Meaning |
|---|---|
| `RU rules seeds` | The ruleset and the seeds each pit started with. |
| `B c1 ... c14` | The board in sowing order: seat 0's pits 1 to 6, seat 0's store, seat 1's pits 1 to 6, seat 1's store. |
| `LM seat pit` | The last move. |
| `W seat` | Whose move. It is `-1` when the game is over. |

**Moves**: a pit number, 1 to 6, counted along the mover's own row from the mover's left. The move list holds the pits the mover may play.

**Events**: `SOW seat pit n c1 ... c14` (the board after the sowing and any capture, so a frontend replaces its board), `CAP seat n`, `AGAIN seat` (kalah: the last seed fell in the mover's store, who moves again), `GRAND seat` (oware: a capture of the whole row is not made), `SWEEP seat n why` (at the end, seeds left on a row go to their owner's store), `NEXT seat`, and `END win seat s0-s1` or `END draw s0-s1`.

**CHECK**: `OK captures n`, the seeds the move would capture.

**Hidden**: nothing.

**Sizes**: a full board is about 60 bytes. A `SOW` is at most about 55 bytes, and other events are under 20.

**Example**: store rules. A last seed in the store earns another move. Then a capture.

```pnp mancala
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
A> NEW^Imancala^Ikalah
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# ann reads the table: the static data, the board and her legal moves.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD^Iflags=M
A< EVENT^I1^I1^IRULES^I1
A< BRD^I6
A< EVENT^I1^I2..5^I-
A< EVENT^I1^I6^IBOARD^I11
A< RU^Ikalah^I4
A< B^I4^I4^I4^I4^I4^I4^I0^I4^I4^I4^I4^I4^I4^I0
A< W^I0
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< M^I1
A< M^I2
A< M^I3
A< M^I4
A< M^I5
A< M^I6
A< OK^I6
# bob only learns the newest number.
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..6^I-
B< OK^I6
# The last seed lands in ann's store: she moves again.
A> MOVE^I1^I@6/SOW,CAP,AGAIN,NEXT,END^I3
A< EVENT^I1^I7^ISOW^I0^I3^I4^I4^I4^I0^I5^I5^I5^I1^I4^I4^I4^I4^I4^I4^I0
A< EVENT^I1^I8^IAGAIN^I0
A< EVENT^I1^I9^INEXT^I0
A< EVENT^I1^I10..11^I-
A< OK^I11
A> MOVE^I1^I@11/SOW,CAP,AGAIN,NEXT,END^I6
A< EVENT^I1^I12^ISOW^I0^I6^I5^I4^I4^I0^I5^I5^I0^I2^I5^I5^I5^I5^I4^I4^I0
A< EVENT^I1^I13^INEXT^I1
A< EVENT^I1^I14..15^I-
A< OK^I15
B> MOVE^I1^I@6/SOW,CAP,AGAIN,NEXT,END^I6
B< EVENT^I1^I7^ISOW^I0^I3^I4^I4^I4^I0^I5^I5^I5^I1^I4^I4^I4^I4^I4^I4^I0
B< EVENT^I1^I8^IAGAIN^I0
B< EVENT^I1^I9^INEXT^I0
B< EVENT^I1^I10..11^I-
B< EVENT^I1^I12^ISOW^I0^I6^I5^I4^I4^I0^I5^I5^I0^I2^I5^I5^I5^I5^I4^I4^I0
B< EVENT^I1^I13^INEXT^I1
B< EVENT^I1^I14..15^I-
B< EVENT^I1^I16^ISOW^I1^I6^I4^I5^I5^I1^I5^I5^I0^I2^I5^I5^I5^I5^I4^I0^I1
B< EVENT^I1^I17^INEXT^I0
B< EVENT^I1^I18..19^I-
B< OK^I19
# CHECK tells how many seeds a move would capture.
A> CHECK^I1^I1
A< OK^Icaptures 6
A> MOVE^I1^I@15/SOW,CAP,AGAIN,NEXT,END^I1
A< EVENT^I1^I16^ISOW^I1^I6^I4^I5^I5^I1^I5^I5^I0^I2^I5^I5^I5^I5^I4^I0^I1
A< EVENT^I1^I17^INEXT^I0
A< EVENT^I1^I18..19^I-
A< EVENT^I1^I20^ISOW^I0^I1^I5^I0^I6^I2^I6^I6^I0^I8^I0^I5^I5^I5^I4^I0^I1
A< EVENT^I1^I21^ICAP^I0^I6
A< EVENT^I1^I22^INEXT^I1
A< EVENT^I1^I23..24^I-
A< OK^I24
B> EVENTS^I1^I19^Ikinds=BOARD
B< EVENT^I1^I20..23^I-
B< EVENT^I1^I24^IBOARD^I6
B< RU^Ikalah^I4
B< B^I0^I6^I2^I6^I6^I0^I8^I0^I5^I5^I5^I4^I0^I1
B< LM^I0^I1
B< W^I1
B< CLK^I1^I<secs>^I86400
B< S^IYour move
B< OK^I24
B> RESIGN^I1^I@24/END
B< EVENT^I1^I25^IEND^Iresign^I1
B< EVENT^I1^I26^I-
B< OK^I26
```

### Checkers

Spec: [types/checkers-1.md](types/checkers-1.md).

| | |
|---|---|
| Type | `checkers/1`, ruleset `american` |
| Players | 2 |
| Flags | `staged` |
| Options | `limit=n`: the number of moves each with no capture and no man moving before the game is a draw, 10 to 200, or 0 for none. The default is 40. |

Seat 0 is Black and seat 1 is White. The 32 dark squares are numbered as in published checkers games, with 1 to 4 on the top row and 29 to 32 on the bottom. Black's men start on 1 to 12 and move towards 32. White's start on 21 to 32.

**Static data**: `BRD 8`.

**Board lines**:

| Line | Meaning |
|---|---|
| `B cells` | One character per dark square in number order: `.` is empty, `x` and `X` are a Black man and king, and `o` and `O` are a White man and king. |
| `C m0 k0 m1 k1` | Men and kings per seat. |
| `W seat` | Whose move. It is `-` when the game is over. |
| `Q phase` | `move`, `done` (the turn's steps are complete, so send `END` or `UNDO`), `draw` (answer a draw offer) or `over`. |
| `L quiet limit` | Turns in a row with no capture and no man moving, and the limit for a draw. |
| `J sq sq ...` | While a turn is part played, the moving piece's path. |
| `D seat` | A draw offer waiting for an answer. |

**Moves**: a turn is staged, with one step for each token, such as `11-15` (a move) or `15x22` (a jump, and `15-22` is taken too). A chain (`15x22x31`) or several tokens on one `MOVE` plays those steps in order, all or none. A capture is compulsory, and a jump that can go on must. A man reaching the far row is crowned and the turn ends there. `draw` offers a draw, on your turn before a step or on the other player's turn before they step, and the other player answers `accept` or `reject`. When the turn is complete, `MOVE` answers `OK done`. Then send `END`.

**Events**: `STEP seat from to`, `JUMP seat from to sq` (the piece on sq is taken), `CROWN seat sq`, `UNDO seat from to piece [sq captured]`, `DRAW seat`, `ACCEPT seat`, `REJECT seat`, `NEXT seat`, and `END win seat captured`, `END win seat blocked`, `END draw agreed` or `END draw limit`.

**CHECK**: `OK` with a word, such as `ok`, `draw` or `end`, when the steps or answer would be accepted.

**Hidden**: nothing.

**Sizes**: a full board is about 110 bytes, and an event's text is 10 to 25 bytes.

**Example**: a step taken back and played again, a compulsory capture and its answer, and a draw by agreement.

```pnp checkers
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
A> NEW^Icheckers^Iamerican
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# ann reads the table: the static data, the board and her legal moves.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD^Iflags=M
A< EVENT^I1^I1^IRULES^I1
A< BRD^I8
A< EVENT^I1^I2..5^I-
A< EVENT^I1^I6^IBOARD^I14
A< B^Ixxxxxxxxxxxx........oooooooooooo
A< C^I12^I0^I12^I0
A< W^I0
A< Q^Imove
A< L^I0^I80
A< CLK^I0^I<secs>^I86400
A< S^IYour move
A< M^I9-13
A< M^I9-14
A< M^I10-14
A< M^I10-15
A< M^I11-15
A< M^I11-16
A< M^I12-16
A< OK^I6
# bob only learns the newest number.
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..6^I-
B< OK^I6
# One step. The turn is complete, so the reply is OK done.
A> MOVE^I1^I@6/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END/M^I11-15
A< EVENT^I1^I7^ISTEP^I0^I11^I15
A< EVENT^I1^I8^I-
A< OK^Idone^I8
A> UNDO^I1^I@8/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END
A< EVENT^I1^I9^IUNDO^I0^I11^I15^Ix
A< EVENT^I1^I10^I-
A< OK^Imore^I10
A> MOVE^I1^I@10/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END^I11-15
A< EVENT^I1^I11^ISTEP^I0^I11^I15
A< EVENT^I1^I12^I-
A< OK^Idone^I12
A> END^I1^I@12/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END
A< EVENT^I1^I13^INEXT^I1
A< EVENT^I1^I14..15^I-
A< OK^I15
B> MOVE^I1^I@6/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END^I22-18
B< EVENT^I1^I7^ISTEP^I0^I11^I15
B< EVENT^I1^I8^I-
B< EVENT^I1^I9^IUNDO^I0^I11^I15^Ix
B< EVENT^I1^I10^I-
B< EVENT^I1^I11^ISTEP^I0^I11^I15
B< EVENT^I1^I12^I-
B< EVENT^I1^I13^INEXT^I1
B< EVENT^I1^I14..15^I-
B< EVENT^I1^I16^ISTEP^I1^I22^I18
B< EVENT^I1^I17^I-
B< OK^Idone^I17
B> END^I1^I@17/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END
B< EVENT^I1^I18^INEXT^I0
B< EVENT^I1^I19..20^I-
B< OK^I20
# A capture is compulsory.
A> EVENTS^I1^I15^Ikinds=BOARD^Iflags=M
A< EVENT^I1^I16..19^I-
A< EVENT^I1^I20^IBOARD^I8
A< B^Ixxxxxxxxxx.x..x..o..o.oooooooooo
A< C^I12^I0^I12^I0
A< W^I0
A< Q^Imove
A< L^I0^I80
A< CLK^I0^I<secs>^I86400
A< S^IYour move. You must capture.
A< M^I15x22
A< OK^I20
A> MOVE^I1^I@20/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END^I15x22
A< EVENT^I1^I21^IJUMP^I0^I15^I22^I18
A< EVENT^I1^I22^I-
A< OK^Idone^I22
A> END^I1^I@22/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END
A< EVENT^I1^I23^INEXT^I1
A< EVENT^I1^I24..25^I-
A< OK^I25
B> MOVE^I1^I@20/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END^I26x17
B< EVENT^I1^I21^IJUMP^I0^I15^I22^I18
B< EVENT^I1^I22^I-
B< EVENT^I1^I23^INEXT^I1
B< EVENT^I1^I24..25^I-
B< EVENT^I1^I26^IJUMP^I1^I26^I17^I22
B< EVENT^I1^I27^I-
B< OK^Idone^I27
B> END^I1^I@27/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END
B< EVENT^I1^I28^INEXT^I0
B< EVENT^I1^I29..30^I-
B< OK^I30
# Offer a draw.
A> MOVE^I1^I@25/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END^Idraw
A< EVENT^I1^I26^IJUMP^I1^I26^I17^I22
A< EVENT^I1^I27^I-
A< EVENT^I1^I28^INEXT^I0
A< EVENT^I1^I29..30^I-
A< EVENT^I1^I31^IDRAW^I0
A< EVENT^I1^I32^INEXT^I1
A< EVENT^I1^I33..34^I-
A< OK^I34
B> MOVE^I1^I@30/STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END^Iaccept
B< EVENT^I1^I31^IDRAW^I0
B< EVENT^I1^I32^INEXT^I1
B< EVENT^I1^I33..34^I-
B< EVENT^I1^I35^IACCEPT^I1
B< EVENT^I1^I36^IEND^Idraw^Iagreed
B< EVENT^I1^I37..38^I-
B< OK^I38
```

### Naval Combat

Spec: [types/navalcombat-1.md](types/navalcombat-1.md).

| | |
|---|---|
| Type | `navalcombat/1`, rulesets `classic` (ships of 5, 4, 3, 3 and 2 squares, which may touch), `batnav` (ten ships of 4, 3, 3, 2, 2, 2, 1, 1, 1, 1 squares, which may not touch) and `salvo` (the classic fleet, six shots a turn) |
| Players | 2 |
| Flags | none |
| Options | none |

Each player places a fleet on their own 10 by 10 grid. Then the two take turns firing one shot at the other's grid, or six shots a turn under `salvo`. Squares are `a1` to `j10`.

**Static data**: `BRD 10 10` and `FL len ...`, the fleet in placement order.

**Board lines**:

| Line | Meaning |
|---|---|
| `Q phase` | `place`, `shoot` or `over`. |
| `W seat` | Whose move. It is `-` when over. While placing, a seat whose fleet is not ready sees its own seat. |
| `RD r0 r1` | 1 when that seat's fleet is ready. |
| `B seat y cells` | Row y of a seat's waters: `.` is nothing known, `o` is a miss, `x` is a hit, `#` is a square of a sunk ship, and `s`, in your own waters only, is a ship square not hit. Empty rows are not sent. |
| `Y len from-to` | Your own ships. |
| `N len` | While placing, the length of your next ship. |
| `K seat len from-to` | A sunk ship. |
| `L n0 n1` | Ships afloat per seat. |
| `LS seat sq` | The last shot. |
| `SL n` | Under `salvo`, while shooting, the shots left in the salvo of the seat to move. |
| `OF len from-to` | Under `salvo`, once both fleets are ready, the other seat's ships, for seated players only. |

**Moves**: while placing, both players place at once, largest ship first. A placement is `from-to`, the ship's two end squares, such as `a1-e1`, and a one-square ship is `c4-c4`. `random` places the ships not yet placed, `undo` takes back the last, `clear` takes back all of them, and `ready` fixes the fleet. Shooting starts when both fleets are ready. A turn is one square, as in `MOVE 1 e5`, and under `salvo` it is six such moves, each followed by `NEXT` for the same seat. The move list holds every place for the next ship and then the words while placing (for both players at once). On your turn to shoot it holds every square not yet fired at.

**Events**: `READY seat`, `SHOT seat sq miss`, `SHOT seat sq hit`, `SHOT seat sq sunk len from-to`, `NEXT seat`, and `END win seat h0-h1` (the hits each seat landed). Placing ships makes no event of the game's own, but it does change the board for the player who places.

**CHECK**: `OK` when the placement or the shot is allowed. It never tells hit or miss.

**Hidden**: the fleets. A player sees their own ships (`Y`, and `s` in their own rows). Of the other fleet they see only the shots fired at it and the ships once sunk. Watchers see only shots and sunk ships on both grids. No event names a square of a ship that has not been hit. Under `salvo` each seated player's board also carries the other fleet (`OF`) once both are ready, because GameMaster works out the hits on the Mac.

**Sizes**: about 130 bytes while placing, where the placement list adds up to about 140 lines of 9 to 11 bytes. A board is at most about 650 bytes late in a game (850 under `batnav`), and an event's text is 15 to 30 bytes.

**Example**: ann places one ship, after a placement of the wrong length, and lets the server place the rest. Her board shows her own fleet. Both get ready, and ann sinks bob's two-square ship. bob's board then shows his own fleet in full, and of ann's waters only his miss.

```pnp navalcombat
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
A> NEW^Inavalcombat^Iclassic
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# ann reads the table: the static data, the board and her legal moves.
A> EVENTS^I1^I0^Ikinds=RULES^Iflags=M
A< EVENT^I1^I1^IRULES^I2
A< BRD^I10^I10
A< FL^I5^I4^I3^I3^I2
A< EVENT^I1^I2..6^I-
A< OK^I6
# bob only learns the newest number.
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..6^I-
B< OK^I6
# Ships are placed largest first. This one has five squares.
A> MOVE^I1^I@6/READY^Ia1-a4
A< ERROR^IILLEGAL^Ithe next ship is 5 squares long
A> MOVE^I1^I@6/READY^Ia1-e1
A< EVENT^I1^I7^I-
A< OK^I7
# The server places the rest.
A> MOVE^I1^I@7/READY^Irandom
A< EVENT^I1^I8^I-
A< OK^I8
# Placing a ship makes no event of the game's own, only a new board. Her own fleet is in her board.
A> EVENTS^I1^I0^Ikinds=BOARD
A< EVENT^I1^I1..7^I-
A< EVENT^I1^I8^IBOARD^I19
A< Q^Iplace
A< W^I0
A< RD^I0^I0
A< B^I0^I1^Isssss.....
A< B^I0^I2^I......s...
A< B^I0^I3^I......s...
A< B^I0^I4^I....sss...
A< B^I0^I6^I.s........
A< B^I0^I7^I.s........
A< B^I0^I8^I.s....sss.
A< B^I0^I9^I.s........
A< Y^I5^Ia1-e1
A< Y^I4^Ib6-b9
A< Y^I3^Ie4-g4
A< Y^I3^Ig8-i8
A< Y^I2^Ig2-g3
A< L^I5^I5
A< CLK^I0^I<secs>^I86400
A< S^IFleet placed. Ready when you are.
A< OK^I8
A> MOVE^I1^I@8/READY,NEXT^Iready
A< EVENT^I1^I9^IREADY^I0
A< EVENT^I1^I10^INEXT^I1
A< EVENT^I1^I11..12^I-
A< OK^I12
B> MOVE^I1^I@6/READY,NEXT^Irandom
B< EVENT^I1^I7..8^I-
B< EVENT^I1^I9^IREADY^I0
B< EVENT^I1^I10^INEXT^I1
B< EVENT^I1^I11..13^I-
B< OK^I13
B> MOVE^I1^I@13/READY,NEXT^Iready
B< EVENT^I1^I14^IREADY^I1
B< EVENT^I1^I15^INEXT^I0
B< EVENT^I1^I16..17^I-
B< OK^I17
# CHECK never tells hit or miss.
A> CHECK^I1^Ic2
A< OK
A> MOVE^I1^I@12/SHOT,NEXT,END^Ic2
A< EVENT^I1^I13..14^I-
A< EVENT^I1^I15^INEXT^I0
A< EVENT^I1^I16..17^I-
A< EVENT^I1^I18^ISHOT^I0^Ic2^Ihit
A< EVENT^I1^I19^INEXT^I1
A< EVENT^I1^I20..21^I-
A< OK^I21
B> MOVE^I1^I@17/SHOT,NEXT,END^Ij10
B< EVENT^I1^I18^ISHOT^I0^Ic2^Ihit
B< EVENT^I1^I19^INEXT^I1
B< EVENT^I1^I20..21^I-
B< EVENT^I1^I22^ISHOT^I1^Ij10^Imiss
B< EVENT^I1^I23^INEXT^I0
B< EVENT^I1^I24..25^I-
B< OK^I25
A> MOVE^I1^I@21/SHOT,NEXT,END^Ic3
A< EVENT^I1^I22^ISHOT^I1^Ij10^Imiss
A< EVENT^I1^I23^INEXT^I0
A< EVENT^I1^I24..25^I-
A< EVENT^I1^I26^ISHOT^I0^Ic3^Isunk^I2^Ic2-c3
A< EVENT^I1^I27^INEXT^I1
A< EVENT^I1^I28..29^I-
A< OK^I29
# bob's board: his own fleet, and of ann's only the shots.
B> EVENTS^I1^I25^Ikinds=BOARD
B< EVENT^I1^I26..28^I-
B< EVENT^I1^I29^IBOARD^I20
B< Q^Ishoot
B< W^I1
B< RD^I1^I1
B< B^I0^I10^I.........o
B< B^I1^I1^Is.........
B< B^I1^I2^Is.#.......
B< B^I1^I3^Is.#....s.s
B< B^I1^I4^Is......s.s
B< B^I1^I5^I.......s.s
B< B^I1^I6^I..sssss...
B< Y^I5^Ic6-g6
B< Y^I4^Ia1-a4
B< Y^I3^Ij3-j5
B< Y^I3^Ih3-h5
B< Y^I2^Ic2-c3
B< K^I1^I2^Ic2-c3
B< L^I5^I4
B< LS^I0^Ic3
B< CLK^I1^I<secs>^I86400
B< S^IYour shot
B< OK^I29
B> RESIGN^I1^I@29/END
B< EVENT^I1^I30^IEND^Iresign^I1
B< EVENT^I1^I31^I-
B< OK^I31
```

### Rummy Tile Classic

Spec: [types/rummytile-1.md](types/rummytile-1.md).

| | |
|---|---|
| Type | `rummytile/1`, ruleset `standard` |
| Players | 2 to 4 (`players=n`) |
| Flags | `staged`, `nomoves`, `drop` |
| Options | none |

Tile rummy with 106 tiles: 1 to 13 in four colors, two of each, and two jokers. A tile is its color letter and number, such as `R7`, `B12`, `K1` or `Y13`, where `R` is red, `B` is blue, `K` is black and `Y` is yellow. A joker is `J`. A set is a run (three or more of one color in sequence) or a group (three or four of one number in different colors). A player's first meld must be worth 30 points from their own tiles.

**Static data**: `TIL RBKY 13 2 2`: the colors, the highest number, the copies of each tile, and the jokers.

**Board lines**:

| Line | Meaning |
|---|---|
| `P n` | Tiles in the pool. |
| `C n0 n1 ...` | Tiles on each rack. |
| `I f0 f1 ...` | 1 for a seat that has made its first meld. |
| `G g0 g1 ...` | 1 for a seat that has left the game. |
| `W seat` | Whose turn. It is `-` when the game is over. |
| `ST k kind tiles ...` | Set k on the table. `r` is a valid run, `g` a valid group and `x` not valid. A `*` after the kind marks a set made or changed this turn. |
| `H tiles ...` | Your rack, up to 16 tiles a line. |
| `TP n points code` | The turn so far: tiles played, first-meld points (`-` after the first meld) and what `END` would do. The code is `ok`, or `none`, `sets`, `meld` or `joker`, which mean the turn would be undone and a tile drawn. |
| `T seat points` | After the game, the scores. |

**Moves**: a turn is staged. Each `MOVE` is one step that rearranges the table and your rack tentatively. `R7-3` puts a rack tile into set 3. `R7B7K7-n` makes a new set from rack tiles. `3.2-5` moves tile 2 of set 3 to set 5, and `3.R7-5` names the tile. `3.2-r` takes back a tile you played this turn. `3-5` joins set 3 onto set 5. `3/4` splits set 3 before its tile 4. `reset` starts the turn over. `MOVE` answers `OK done` when `END` would count the turn now, and `OK more` otherwise. `END` always ends the turn. If the turn does not count, it is undone and the player draws a tile, or passes when the pool is empty.

**Events**: each step gives a step event (`PUT seat tiles target`, `MOVE seat k tile target`, `BACK seat k tile`, `MERGE seat k d`, `SPLIT seat k p`) followed by the exact change: `DEL k` for each set removed, and `SET k kind tiles ...` for each set changed or added. `RESET seat` and `UNDO seat` take the table back, so read the board again. Ending the turn gives `MELD seat points`, `DONE seat n`, or `UNDONE seat reason` and `DRAW seat pool` or `PASS seat`. Then comes `NEXT seat`. The end is `OUT seat` (a rack emptied) and `END win seat s0 s1 ...` or `END draw s0 s1 ...`. `GONE seat resign|timeout` comes when a seat leaves.

**CHECK**: `CHECK table !end` asks what `END` would do now. It answers `OK ok n tiles [meld points]`, or `ERROR ILLEGAL` and the reason. `CHECK table token ...` checks a step without making it.

**Hidden**: the racks. `H` is only in a seated player's own board. Others see the count (`C`), and no event names a tile from a rack until it is played. `DRAW` gives only the pool's count.

**Sizes**: about 120 bytes at the start, about 1000 for a crowded table and under 2000 at worst. A step is 40 to 120 bytes of events.

**Example**: ann makes her first meld in two steps. The first set alone is under 30 points, so the reply is `OK more`, and with the second it is `OK done`. bob puts down a single tile, which is not a set, checks what `END` would do, takes it back, and ends his turn with nothing played, so he draws a tile.

```pnp rummytile
A> PARLORNET/1
A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
A> REGISTER^Iann
A< OK^I-
B> PARLORNET/1
B< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none^ICHAT=open
B> REGISTER^Ibob
B< OK^I-
A> NEW^Irummytile^Istandard
A< OK^I1
A> JOIN^I1
A< OK^I0
# The second player sits down: the game starts.
B> JOIN^I1
B< OK^I1
# ann reads the table. Her rack is the H line of her board.
A> EVENTS^I1^I0^Ikinds=RULES,BOARD
A< EVENT^I1^I1^IRULES^I1
A< TIL^IRBKY^I13^I2^I2
A< EVENT^I1^I2..6^I-
A< EVENT^I1^I7^IBOARD^I9
A< P^I78
A< C^I14^I14
A< I^I0^I0
A< G^I0^I0
A< W^I0
A< H^IR1^IR4^IR6^IB4^IB5^IB12^IK3^IK11^IY4^IY6^IY8^IY8^IY9^IY10
A< TP^I0^I0^Inone
A< CLK^I0^I<secs>^I86400
A< S^IYour turn: play tiles from your rack, or end the turn to draw a tile
A< OK^I7
B> EVENTS^I1^I0^Ikinds=-
B< EVENT^I1^I1..7^I-
B< OK^I7
A> MOVE^I1^I@7/PUT,SET,MELD,NEXT^IY8Y9Y10-n
A< EVENT^I1^I8^IPUT^I0^IY8Y9Y10^In
A< EVENT^I1^I9^ISET^I1^Ir^IY8^IY9^IY10
A< EVENT^I1^I10^I-
A< OK^Imore^I10
A> MOVE^I1^I@10/PUT,SET,MELD,NEXT^IR4B4Y4-n
A< EVENT^I1^I11^IPUT^I0^IR4B4Y4^In
A< EVENT^I1^I12^ISET^I2^Ig^IR4^IB4^IY4
A< EVENT^I1^I13^I-
A< OK^Idone^I13
# What END would do now.
A> CHECK^I1^I!end
A< OK^Iok 6 tiles meld 39
A> END^I1^I@13/MELD,DONE,NEXT
A< EVENT^I1^I14^IMELD^I0^I39
A< EVENT^I1^I15^IDONE^I0^I6
A< EVENT^I1^I16^INEXT^I1
A< EVENT^I1^I17..18^I-
A< OK^I18
B> EVENTS^I1^I7^Ikinds=BOARD
B< EVENT^I1^I8..17^I-
B< EVENT^I1^I18^IBOARD^I11
B< P^I78
B< C^I8^I14
B< I^I1^I0
B< G^I0^I0
B< W^I1
B< ST^I1^Ir^IY8^IY9^IY10
B< ST^I2^Ig^IR4^IB4^IY4
B< H^IR4^IR9^IR11^IR12^IR13^IB1^IB12^IK1^IK4^IK7^IK12^IY5^IY9^IY12
B< TP^I0^I0^Inone
B< CLK^I1^I<secs>^I86400
B< S^IYour turn: play tiles from your rack, or end the turn to draw a tile
B< OK^I18
# One tile is not a set. Before a first meld the table's sets cannot be touched.
B> MOVE^I1^I@18/PUT,SET,NEXT^IR4-n
B< EVENT^I1^I19^IPUT^I1^IR4^In
B< EVENT^I1^I20^ISET^I3^Ix^IR4
B< EVENT^I1^I21^I-
B< OK^Imore^I21
B> CHECK^I1^I!end
B< ERROR^IILLEGAL^Iset 3 is not valid
B> UNDO^I1^I@21/PUT,SET,UNDO,NEXT
B< EVENT^I1^I22^IUNDO^I1
B< EVENT^I1^I23^I-
B< OK^Imore^I23
# Nothing played: END draws a tile.
B> END^I1^I@23/DRAW,PASS,NEXT
B< EVENT^I1^I24^IDRAW^I1^I77
B< EVENT^I1^I25^INEXT^I0
B< EVENT^I1^I26..27^I-
B< OK^I27
A> RESIGN^I1^I@18/END
A< EVENT^I1^I19..27^I-
A< EVENT^I1^I28^IEND^Iresign^I0
A< EVENT^I1^I29^I-
A< OK^I29
```

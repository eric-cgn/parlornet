# Design note: table events and board updates (proposal, not built)

This is a proposal. Nothing here is in use yet, and [protocol.md](../protocol.md) still describes what the server does today. The opening line stays `PARLORNET/1`. Releases so far are alpha releases, and the protocol may change until a release is announced as stable, so this change does not need a new version number.

The change is one coordinated cutover. The server, the web and Play, every adapter, the bot, the 8-bit programs and the GameMaster rulebooks are prepared together on an integration branch named `protocol`, in each repository that needs one, and they are deployed together when nobody is online. The database is wiped at the cutover, so nothing reads an old format and no code keeps an old name. No one outside the project has downloaded a client, so there is no compatibility concern. Section 7 has the plan.

## Summary

Today a table has two ways to learn what happened. `SIN` and `WAT` bring numbered events, and `VUE` brings the whole board. The server also remembers, for each connection, which events that connection has read. (`SIN`, `WAT` and `VUE` are the names of these requests today. The section Names, below, gives the new name of every request and reply.) A client that loses a reply loses events with it, and a client that asks for the board while a move is being made can see the board and the events out of step.

The proposal changes six things.

1. Every event of a table has the next number, and no number is skipped. An event the reader may not see arrives as a placeholder, `EVENT 12 14 -`, and a run of them as one range, `EVENT 12 3..9 -`. A gap in the numbers then always means a lost line.
2. A board update becomes an event, `BOARD`. It carries the whole board as the reader sees it, in the lines that `VUE` gives today. Only the newest `BOARD` of a reply carries its lines.
3. The client keeps its own place. `EVENTS table n [kinds=...] [flags=...] [wait=secs]` takes the number of the last event the client has and the kinds it wants, with `wait=secs` when the client wants to wait for the next event, and the reply ends with `OK seq`, the number to ask from next. The server keeps no per-connection cursor.
4. `VUE` goes away, and `SIN` and `WAT` become the one request `EVENTS`. A ruleset's static data (the board geometry, values and special squares) becomes the table's first event, `RULES`, and the reply to a move carries the events after the client's number, including the new `BOARD`.
5. A table's turn history becomes events of the kind `TURN`, so the request `TRN` goes away and `EVENTS table 0 kinds=TURN` reads the history. The turn records are kept longer than the other events (section 2.12).
6. The table notes go. What was a note is a chat event (section 2.13).

The server stores one full state for every board update, with every rack and the bag, on disk in a table of its own. It renders each reader's lines at delivery with the plugin's `view`, so the plugin interface does not change. A game's whole state takes between 6 KB and 300 KB on disk, and 400 tables take about 26 MB when the games are mixed and about 120 MB at the worst.

[slow-lines.md](slow-lines.md) is the companion note. It covers the lobby on slow lines, one way to continue a long reply, and cancelling a request that waits.

## Names

This change also gives every request and reply a readable name, and every example in this note uses the new names. The renaming is part of the same break as the table events change, so the protocol breaks once and not twice. The opening line stays `PARLORNET/1`. A request under an old name is `ERROR UNKNOWN`, since the server has only the new names.

The names fall into three groups. A request message type is the first field of a line that the client sends. A reply message type is the first field of a line that the server sends back. An event kind is the first field of the text of an `EVENT` line, after its table and its number. Many of them are nouns, such as `EVENT`, `TABLE`, `PLAYER` and `INFO`, so this note calls them message types and event kinds. (The 8-bit programs keep their list of request names that are safe to send again in a C array named `verbs[]`, and section 6 uses that name for that array.) A name that is the same in both columns of a table does not change.

Longer names make lines longer. `EVENT` has 2 bytes more than `EVT`, `TABLE` has 2 more than `TAB`, `PLAYER` has 3 more than `PLR` and `ERROR` has 2 more than `ERR`. A body line has no such name, so a `BOARD` grows only in its first line. [slow-lines.md](slow-lines.md) counts what this adds to the lobby, and section 6 counts what it costs the 8-bit programs.

**Each message type has one meaning.** A name never stands for two different things, with these exceptions that are on purpose.

- `GET name` is the one request that fetches a named text, such as `GET motd` and `GET terms`. Its reply lines are `TEXT`. `GET` is only for texts.
- `RULES type rules` returns a ruleset's static data as `RULE` lines. The first event of every table is also called `RULES`, and its body holds the same lines. Both are the same data, so one name serves both.
- `SERVICES` is the read side. `SERVICE key port name [description]` is what an extension sends to declare a service, and it is also the line type of the reply to `SERVICES`.
- `SOURCE` carries the real address of a client and what kind of source it is, and for a dial-in call the call's details. There is no separate message type for dial-in calls.
- `SIGNIN` and `REGISTER` take `caps=`, the list of step kinds the client can show. A separate request for it does not exist.
- `STOP` cancels a wait or a long reply that is outstanding. A request that changes something finishes first. Its only reply is `OK`, and it is valid at any time, also when nothing is outstanding. It is never an error.
- `CHAT table text` says something at a table. `CHAT - text`, with no table, asks whether an extension's own chat line is allowed. There is no `CHATCHECK`.
- `PROFILE name` reads a profile. `PROFILE SET key value` changes the player's own fields, which are the preferred machine and the privacy options. There is no `PRIVACY`.
- `FEED` stays as its own request. `EVENTS` reads one table, and `FEED` reads the latest turns at public tables.
- `MORE` is a reply line that says a reply is cut short, and it is also the request that asks for the next part.

### Request message types

Session.

| Today | New | What it does |
|---|---|---|
| `HELO name` | none | Sign in, or sign up when the name is free. `SIGNIN` only signs in and `REGISTER` only signs up. A client that does not know whether a name is taken sends `SIGNIN`, and sends `REGISTER` after `ERROR NOPLAYER`. |
| `USER name` | `SIGNIN name [caps=kinds] [key=key] [password=text]` | Sign in. The options are explained in the section Signing in with one request. |
| `REG name` | `REGISTER name [caps=kinds]` | Sign up. |
| `AUT field value` | `ANSWER field value` | Answer a question that the server asked with `ASK`. `AUT key` is gone, since `SIGNIN` takes `key=`. |
| `SES sid` | `SESSION sid` | Resume a session (extension channel). |
| `CAN kinds` | none | The `caps=` option of `SIGNIN` and `REGISTER` replaces it. |
| `SRC address` | `SOURCE address [kind=...] [gateway=...] [caller=...] [dialed=...] [modulation=...] [rate=...] [up=...]` | Give the real client address and what kind of source it is, for the limits (extension channel). It also replaces `DIA`. The section Dial-in calls explains it. |
| `CLI PROG text`, `CLI MACH text` | `IDENTIFY PROGRAM text`, `IDENTIFY MACHINE text` | Say what program and what machine the client is. |
| `DIA ...` | none | `SOURCE` and the PROXY header on the public port replace it. |
| `OUT [all]` | `SIGNOUT [all]` | End this session, or every session. |
| `PWD` | `PASSWORD` | Change the password. |
| `KEY NEW`, `KEY LST`, `KEY DEL` | `KEY NEW`, `KEY LIST`, `KEY DELETE` | Make, list or delete the sign-in keys that keep a player signed in. |
| `BYE` | `BYE` | Close the connection. |
| none | `STOP` | Cancel a wait or a long reply (slow-lines.md, section 7). A request that changes something finishes first. |

Reads.

| Today | New | What it does |
|---|---|---|
| `MOTD`, `TXT name` | `GET name` | Get a named text, `motd` or `terms`. The reply lines are `TEXT`. |
| `GAM` | `GAMES` | List the games that this server hosts. |
| `GEO type rules` | `RULES type rules` | Get a ruleset's static data, as `RULE` lines. |
| `PRL` | `SERVICES` | List what this server speaks and serves, as `SERVICE` lines. |
| `TIM` | `TIME` | Get the time signed in, the server's time and the time left. |
| `TOP [n] [game=]` | `TOP [n] [game=]` | Get the leaderboard. |
| `LST [words]` | `LIST [words]` | List the tables that are open or playing. |
| `IVL` | `INVITATIONS` | List the player's invitations. |
| `WHO` | `WHO` | List the players who are online. |
| `SIN table n`, `WAT table n secs`, `VUE table`, `TRN table [n]` | `EVENTS table n [kinds=...] [flags=...] [wait=secs]` | Get the events after `n`, and wait for one when `wait` is given. A `BOARD` event carries the board, and `TURN` events carry the turns played. |
| `PFL [name]` | `PROFILE [name]` | Get a player's profile. |
| `PRF GET/SET/DEL/LST` | `PREFS GET/SET/DELETE/LIST` | Keep small data for the player. |
| `FEED [n [name]]` | `FEED [n [name]]` | Get the latest turns at public tables. |

Play.

| Today | New | What it does |
|---|---|---|
| `NEW type rules` | `NEW type rules` | Create a table. |
| `JON table [seat]` | `JOIN table [seat]` | Sit down at a table. |
| `LVE table` | `LEAVE table` | Stand up, or stop watching. |
| `SEE table` | `WATCH table` | Watch a table. |
| `INV table name` | `INVITE table name` | Invite a player. |
| `UNV table name` | `UNINVITE table name` | Withdraw an invitation, or decline one. |
| `MOV table tokens` | `MOVE table tokens` | Play a move, or one step of a turn. |
| `CHK table tokens` | `CHECK table tokens` | Check a move without playing it. |
| `UND table` | `UNDO table` | Undo the last step of a staged turn. |
| `END table` | `END table` | Commit a staged turn. |
| `RES table` | `RESIGN table` | Resign a game. |
| `CHT table text` | `CHAT table text` | Say something at a table. |
| `CHC text` | `CHAT - text` | Ask whether the player may say this in a chat that an extension carries itself. The reply is `OK text`, or the `ERROR` that says why not. Nothing is said or kept. |
| `CHL` | `CHATMODE` | Get the chat mode and the preset phrases. |
| `CMD [table] [YES] /line` | `COMMAND [table] [YES] /line` | Run a slash command line. |
| `ACT` | `ACTIVITY` | Tell the server that the player did something. |
| `RPT table [name] [text]` | `REPORT table [name] [text]` | Report a player or a problem. |
| `RPM text` | `REPORTTEXT text` | Give more reason text for the next `REPORT`. |
| `IGN ADD/DEL/LST` | `IGNORE ADD/DELETE/LIST` | Add to, delete from or list the players that this player ignores. |
| `PFL SET PREF text`, `PRV [SET option on/off]` | `PROFILE SET key value` | Change one of the player's own fields: `machine` (the preferred machine) and the privacy options `invites.known`, `stats.hidden` and `mail.invites`. The privacy options come back as `PROFILE` lines. |
| `PAG bytes` | `PAGE bytes` | Set the page size of replies (public port). |
| `CNT` | `MORE` | Ask for the next part of a cut reply. |

Extension channel only.

| Today | New | What it does |
|---|---|---|
| `PRO key port name`, `PRD key text` | `SERVICE key port name [description]` | Say that this connection serves a service on a port. Today the name and the description take two requests because of the 80-byte line, and section 8 has the question about one line. |
| `NFY [n [secs]]` | `NOTICES [n [secs]]` | Get the notices for players who are away from tables. |
| `TDL`, `TDS`, `TDD table ...` | `TABLEDATA LIST/SET/DELETE table ...` | Keep data with a table. |
| `INT table false text` | `INTEGRITY table false text` | Mark a table as keeping no integrity. |
| `ANL ...` | `ANALYTICS ...` | Send analytics events. |

These names are gone, and nothing replaces them: `TRM` and `NOTE` (the core reads the terms page itself, as the section The terms page says, and the notes become chat events, section 2.13). The reply lines `TRN`, `TRX` and `NOTE` go with them. The header of the PROXY protocol is not a request, and its `LOCAL` and `PROXY` commands do not change.

### Reply message types

| Today | New | What it does |
|---|---|---|
| `OK` | `OK` | It says that the request worked. It is the final line of a reply. |
| `OK =` (new) | `OK =` | It says that nothing changed since the client's tag (slow-lines.md). |
| `ERR code text` | `ERROR code text` | It says that the request failed. It is the final line. |
| `ASK field label` | `ASK field label` | It asks a question. It is the final line during sign-in. |
| `INF text` | `INFO text` | It gives text to show to the player. |
| `CNT`, and `MORE n` of `LST` | `MORE [n]` | It says that the reply is cut short here, and how many items are left when the server knows. |
| `EVT table seq kind` | `EVENT table seq kind` | It gives one event of a table, or a placeholder (`-`). |
| `TAB ...` | `TABLE ...` | It gives one table of a list. |
| `IVT ...` | `INVITATION ...` | It gives one invitation of a list. |
| `PLR name idle=secs` | `PLAYER name idle=secs` | It gives one player who is online. |
| `GAM ...` | `GAME ...` | It gives one game that the server hosts. |
| `TOP ...` | `RANK ...` | It gives one row of the leaderboard. |
| `KEY n ...` | `KEY n ...` | It gives one sign-in key. |
| `PRF key value` | `PREF key value` | It gives one preference. |
| `PFL ...`, `PRV option on/off` | `PROFILE field value` | It gives one field of a profile, and also one privacy option. |
| `CHL MODE`, `CHL n text` | `CHATMODE MODE`, `CHATMODE n text` | It gives the chat mode, and the preset phrases. |
| `TXT text`, `MOTD text` | `TEXT text` | It gives one line of a named text. |
| `GEO` lines | `RULE ...` | It gives one line of a ruleset's static data. |
| `PRO`, `PRD` lines | `SERVICE key port name [description]` | It gives one service. |
| `NFY seq kind ...` | `NOTICE seq kind ...` | It gives one notice. |
| `NFX CLIENT text` | `NOTICEDETAIL CLIENT text` | It gives the detail line after a notice that a player joined. |
| `TDL key value` | `TABLEDATA key value` | It gives one data key of a table. |
| `TIM secs now left=...` | `TIME secs now left=...` | It gives the time line. |
| `DLG line` | `DIALOG line` | It gives a dialog that the client shows. |
| `CLIENT seat text` | `CLIENT seat text` | It says what a seated player plays with. |
| none | `TAG n` | It gives the tag of a list reply (slow-lines.md). |
| `V type/ver seq` | none | This line is gone. The `BOARD` event carries what it said (section 2.4). |

A `BOARD` body also has the lines that the plugin's `view` makes, and the core's own lines `BOT`, `CLK`, `S`, `M` and `CLIENT`. They keep their names. The line `INT false text` takes the name of the event kind, so it is `INTEGRITY false text`.

### Event kinds

| Today | New | What it says |
|---|---|---|
| `JOIN` | `JOIN` | A player sat down. |
| `CLIENT` | `CLIENT` | A seated player's program or machine is known. |
| `LEAVE` | `LEAVE` | A player stood up. |
| `START` | `START` | The game began. |
| `TURN seat` (a plugin's event) | `NEXT seat` | The turn passed to a seat. Section 2.12 says why this name changes. |
| none | `TURN seat name stamp lines` | The record of a turn that was played: who, when, a few words, the program and the machine. It is kept longer than the other events. |
| `END` | `END` | The game ended, with its result. |
| `CHT` | `CHAT` | A player said something. What was a table note is a chat event too. |
| `INVITE` | `INVITE` | A player was invited. |
| `UNINVITE` | `UNINVITE` | An invitation was withdrawn or declined. |
| `GONE` | `GONE` | A player resigned or ran out of time. |
| `INT` | `INTEGRITY` | The table keeps no integrity. |
| `GEO` | `RULES` | It holds the table's static data, and it is the first event of a table. |
| `BOARD` | `BOARD` | It holds the full state of the board as the reader sees it. |
| the type's kinds | the type's kinds, such as `MOVE`, `PUT` and `SOW` | A game's plugin defines these as the deltas of a move. |
| `-` and `a..b -` | `-` and `a..b -` | These stand for events that the reader may not see. |

Section 2.6 says which part of the server makes each kind.

### Two names changed to avoid a clash

- `CLI` is now `IDENTIFY`. The reply message type and the event kind `CLIENT` are a different thing, and `CLI` and `CLIENT` looked alike.
- `PRO` is now `SERVICE`, and the read request `PRL` is `SERVICES`. The old names looked alike, and a reader took one for the other.
- A plugin's event that says the turn passed to a seat was `TURN`, and it is now `NEXT`, because the name `TURN` goes to the record of a turn that was played (section 2.12).

## Writing a line

The rules of this section hold for every line, in both directions, on both listeners and on the WebSocket bridge. They are the one place that says how a line is cut into fields.

**Notation.** The code blocks of examples show a TAB as `^I`. An example line is shown that way and is not typed: the docs site is ASCII only, and a `^I` stands for the one byte 0x09. Everywhere else in this note, in tables and in running text, the fields of a line are written with a space between them, and each such space is a TAB on the wire. A note after several spaces at the end of an example line is not part of the line. The mark `^I` is recommended over `<TAB>` because it is two characters, it is the usual way to write a control character, and an example line stays close to its real length.

1. **The only separator is a TAB.** A line is fields separated by TAB (0x09), and nothing else separates fields. This holds for every line in both directions: requests, replies, event lines, the lines of a `BOARD` body (the plugins' `wire` lines, so `P 3 5` is the three fields `P`, `3` and `5`), the game-specific event texts (the `MOVE` deltas), and the words of a move (`MOVE`, the table, then `h8`, `across` and `QUIZ` are separate fields). A client can cut any line on TAB and know the cut is right, with no quoting, no escape and no other rule. On the wire there is one form, the TAB-separated line. A program in a higher-level language that handles a wire line, such as a modern client, splits and joins on TAB itself, with `line.split("\t")` and `"\t".join(fields)`. No list-of-strings form is specified for clients. The one place that carries a line as a list is the JSON between the core and a plugin (the section The plugin interface, below).
2. **A field may hold spaces, commas and `=`.** It never holds a TAB. So a chat line, a report reason, a name with spaces and a password are each one field. `INFO` and `TEXT` lines are one field of text, kept as sent, with the leading spaces that an ASCII layout needs.
3. **An empty field means "not given".** An optional field in the middle can be skipped by leaving it empty, with its two TABs next to each other, such as `REPORT`, the table, an empty field and then the reason when no name is given, or `COMMAND` with no table and no `YES`. A trailing empty field is the same as no field. Options (below) need no empty fields, because an option that is left out is simply not there.
4. **Some structures stay inside one field, and the field defines them.** A comma list (`names` of a table, `caps=`, `kinds=`, `fields=`), `name=value`, a range `a..b` (in an `EVENT` line), `type/ver` and `id`. The line does not define them, so a client may treat any such field as an opaque string and look inside it only when it wants to.
5. **A line must have the fields its message type needs.** A request with too few or too many fields is `ERROR SYNTAX`. A reply may carry more fields than a client knows, and a client ignores the extra ones. This is what lets `fields=` and later additions grow a line without burdening a small client.
6. **A TAB never appears inside a field, anywhere.** Printable ASCII is 0x20 to 0x7E, so the cleaning that keeps text printable already keeps a TAB out of names, chat and labels. A stray TAB in a field is an extra field, so the request is `ERROR SYNTAX`. For a request, the core also refuses any byte below 0x20 other than the TAB and the line ending, and anything above 0x7E, with `ERROR SYNTAX`. The WebSocket bridge refuses them already.
7. **External text has each TAB turned into four spaces when it is first taken in. This is only a fallback.** Nothing should need it in practice, since no sender is meant to put a TAB in text, and the rule keeps a stray TAB from breaking a line. External text is any text that did not start as a protocol field: the operator's site files (`motd.txt`, `phrases.txt`, `welcome.htm`, the terms page converted to text, the names of rulesets), a line a person typed on any transport (chat, a report reason, the profile text, `CLIENT` and `IDENTIFY` text, the sign-in label), text that an adapter reads from an old program's own protocol (FIBS, IOS, ICDS, DOoM, Outland and the others), and text from a plugin (status lines and names). A literal TAB is never sent inside a field, and in particular never on a `TEXT` line. Whoever takes the text in does the conversion, before any other cleaning: the server for what it reads, and a client for what a person types into it, since a TAB in a field would be read as a separator. The field's own cleaning may then apply. For chat and profile text, the cleaning that collapses runs of spaces turns the four spaces into one.

   Where the text is taken in today, and so where the conversion goes:

   | Text | Where it is taken in today |
   |---|---|
   | the message of the day, the terms page, `welcome.htm` and other site files | `parlord/sitetext.py` (`text_lines`, `values`, `html_to_text`, `split_title`), and `Core.motd_lines` |
   | the phrase list | `parlord/phrases.py`, which reads `phrases.txt` |
   | chat | `Core.chat_check`, which keeps only the characters from 0x20 to 0x7E, so a TAB is deleted today and not made into spaces |
   | `CLIENT` and `IDENTIFY` text, the preferred machine | `clean_claim` in `parlord/core.py`, which turns every other character into a space and then collapses runs, so a TAB becomes one space today |
   | a report reason, the sign-in label, a name for the dialog | `Core.cmd_rpt`, `Core.cmd_rpm` and `parlord/auth.py` |
   | the status line, the names of rulesets and games, the events a plugin returns | the plugin host in `parlord/pluginhost.py`, and `info` and `view` in the core |
   | what an old program says (FIBS, IOS, ICDS, DOoM, Outland and the others) | each adapter's own reader, with `clean` and `claim_text` in `adapters/common.py` |
   | what a person types in a client | each client's input routine (the 8-bit programs' `txt_input`, Play's input fields, the web forms and telnet) |

   A test idea: a message of the day that holds TABs makes `TEXT` lines with four spaces and no TAB, and a table whose chat holds a TAB gives the client a `CHAT` event with four spaces and no TAB. The same test runs over the extension channel and the public port.
8. **The options of a request are fields of the form `name=value`.** The field is split at the first `=` only, so a value may hold more `=` signs and may hold spaces. The name is lower-case letters and digits. A list in a value is separated by commas with no spaces, such as `fields=id,game` and `kinds=BOARD,CHAT`. An option the request does not know is `ERROR BADOPT`, and an option given twice is `ERROR SYNTAX`. `NEW` takes options today with `partition("=")`, and it limits the name and the value to 12 characters. That limit stays with `NEW`. The other requests take the limits in the table below.
9. **The options of `MOVE`, `UNDO`, `END` and `RESIGN` stay in one prefix field, `@n/kinds/flags`** (section 2.2). The move's own tokens come after the table, each as a field, and a game's token could look like `name=value`. A Grid Words `PLAY` or a Mancala pit number would clash with an option, so the read clause is a field that starts with `@`.
10. **A line is at most 78 printable ASCII characters,** which is 80 bytes with the line ending. A TAB counts as one character. A longer line is `ERROR TOOLONG`, and the connection is closed.

| Option | Taken by | Value | Most characters |
|---|---|---|---|
| `caps` | `SIGNIN`, `REGISTER` | a string of letters, one for each step kind the client can show: `t` text, `s` secret, `y` yn, `i` info and `m` more | 5 |
| `key` | `SIGNIN` | a sign-in key | 22 (letters, digits, `-` and `_`) |
| `password` | `SIGNIN` | a password | 28 |
| `tag` | `LIST`, `INVITATIONS`, `WHO` | a number from 0 to 65535 | 5 |
| `wait` | `LIST`, `INVITATIONS`, `WHO`, `EVENTS` | seconds, from 1 to 30 | 2 |
| `rows` | `LIST`, `INVITATIONS`, `WHO` | a number from 1 to `lists.max` | 3 |
| `fields` | `LIST` | a list of column names | 54 (all ten) |
| `kinds` | `EVENTS` | a list of event kinds, `*` or `-` | what fits on the line |
| `flags` | `EVENTS` | letters, and the number after `L` | 8 |
| `kind`, `gateway`, `caller`, `dialed`, `modulation`, `rate`, `up` | `SOURCE` | text or a number | 64 for text, 9 digits for `up` |

**What the code does today.** The core takes both listeners through one function, `dispatch`, so the public port and the extension channel apply the same rules, and they differ only in how a line is read. The WebSocket bridge refuses a line of more than 78 characters. The core's own check lets a text of up to 80 characters through on both listeners (`native.Lines` stops at a line ending after the 80th byte, and the extension channel stops at 82 bytes with its CR LF), while protocol.md says 80 bytes with the ending. Rule 10 uses the documented limit, and tightening the check by 2 characters is a core change. The core cuts a request at any run of whitespace today, a TAB included, so it takes several spaces between words, and it does not check bytes outside printable ASCII. `LIST` and `TOP` already read `name=value` words, split at the first `=`.

**`EVENTS` takes options.** Whether `EVENTS` takes `kinds=` and `flags=` or positional fields in the place of the options is open. The recommendation is the options. A client then has one rule for every optional field, `EVENTS 5 21 kinds=BOARD,CHAT flags=ML4 wait=20` reads the same way as `LIST open rows=3 tag=2`, and with TAB separation an option can be skipped without an empty field. The positional form would put the kinds and the flags in two fields after `n`, and a client that wants only a wait would send two empty fields first. This note uses the options. The read field of `MOVE` stays a prefix field either way, so `EVENTS` and `MOVE` write the same two things in two ways.

**Line length with a password.** The longest `SIGNIN` line with a 12-character name and a 28-character password is the message type (6 characters), a TAB (1), the name (12), a TAB (1), `password=` (9) and the password (28), which is 57 characters. A key adds 1 + 4 + 22 = 27 characters, so a key with the name is 46 characters. A key and a password do not go together in one line, since the server tries the key first and the client sends the password in a second request when the key is refused. The option `caps=` is the problem. With the five kinds spelled as words (`text,secret,yn,info,more`) it is 24 characters, 30 with its name, and `caps=` and `password=` together make 6 + 1 + 12 + 1 + 30 + 1 + 9 + 28 = 88 characters, which is 10 over the limit. Two ways avoid it. One is a shorter encoding, a letter for each kind (`t` text, `s` secret, `y` yn, `i` info and `m` more), so `caps=tsyim` is 10 characters and the longest line is 6 + 1 + 12 + 1 + 10 + 1 + 9 + 28 = 68 characters. The other is to make `more` part of the default capabilities, so that a client with all five kinds sends no `caps=` and the line is 57 characters. The recommendation is the letters, since a client that lacks some kinds still fits, and making `more` a default would offer the agreement answer `show` to a client that cannot read a long text a page at a time. The two can be combined. This note uses the letters, so every `SIGNIN` line fits in 78 characters.

**The longest password is 28 characters.** The account rule, `PASSWORD`, `REGISTER` and the `password=` option all use that limit, and the server enforces it. A password has 8 to 28 printable ASCII characters, with spaces allowed inside and not at either end. The limit is 64 today (`PW_MAX` and the text `PW_RULE` in `parlord/auth.py`). The database starts fresh at the cutover, so no account holds a longer password and nothing has to accept one.

The places that say 64 today are `PW_MAX` and the text `PW_RULE` in `parlord/auth.py`, `docs/accounts.md`, the web sign-up and change forms, and the tests of password lengths. The `ANSWER` value of other questions, such as an address, keeps the cut of the line.

**The labels of `ASK` lines keep their spaces.** Today a label is written with `_` in place of each space (`ASK password Password_from_the_email secret`), because a space ended a word. With TAB separation a label is one field, so the underscore convention goes. Where it is used today: the core's `signed()` writes `label.replace(" ", "_")` for every `ASK` line, and the same for the `name` of a `GAM` line (`Core.cmd_gam`, and `parlord/replies.py` turns it back) and the `LABEL=` of the greeting (`auth.py`). Every `ask()` call in `parlord/auth.py` and the agreement question (`agree_ask`) give labels with spaces. The clients that turn underscores back into spaces are `adapters/common.py` (the `ASK` reader and the greeting's `LABEL=`), `adapters/playpush.py` (game names), `adapters/fibs.py` (a text that came from FIBS) and the 8-bit programs' sign-in code. Removing it means writing the label as a field, not replacing spaces in the core, and deleting the reverse replacement in those four readers. A label with an underscore in it then shows an underscore, as it should. The greeting line (`PARLORNET/1 name AUTH=... LABEL=...`) is a line like any other, so its fields are separated by TAB as well.

**What the core and the clients do about lines today, and what changes.**

| Place | Today | Size |
|---|---|---|
| `parlord/core.py` | `dispatch` cuts every request at any run of spaces (`line.split()`), and handlers that take free text rejoin it (`line.split(None, 2)[2]` in `cmd_aut`, the same in `cmd_cht`, `cmd_rpt`, `cmd_cmd` and others). It would cut at TAB, count the fields against the message type, and read free text as one field. | large |
| `parlord/native.py` | the public port's reader finds the line ending, checks the length and refuses a line ending that is not the connection's. It does not cut fields. It gains the check for bytes below 0x20 and above 0x7E. | small |
| The extension channel reader | `serve_conn` reads CR LF lines with `readline`, so the public port and the extension channel share `dispatch`. `parlord/frontends.py` holds the keys and the TLS setup and cuts no request line. | none |
| `parlord/commands.py`, `parlord/replies.py`, `parlord/bots.py` | cut and build lines with spaces | medium |
| The 8-bit programs | `q_add` joins with a space (`q_cat(" ")`), `words()` cuts at spaces, and every game's parser reads the words of a body line. The chat code rejoins words 5 and on of an event, and `text_line` in `parlor.c` reads a `MOTD` line. They cut at TAB, take a text field whole, and each game's parser is unchanged, since it reads the words `words()` gives. | medium |
| Play (`core/pn_proto.c`, 145 lines, and its test) | it skips words by counting spaces and cuts a reply at spaces | small |
| `bot/` | `bot/play.py` builds `View` by cutting wire lines at spaces, and `bot/service.py` builds requests as strings | medium |
| The telnet and web extensions, and the other adapters | 326 calls of `split()` over 43 files in the core, `bot/` and `adapters/` (the most are in `gamemaster.py` 28, `telnet.py` 22, `common.py` 21, `outland.py` 16, `doom.py` 16, `icds.py` 13), and requests built as formatted strings. A helper in `adapters/common.py` builds a request from fields and cuts a reply into fields, so each adapter changes its calls and not its logic. | large |
| `tools/pnp_examples.py` and `docs/pnp.md` | 40 request lines and the recorded sessions that `tests/test_pnp_doc.py` compares. They write the TAB as `^I`, and the comparison reads it back. | large |
| `tests/` | 68 of the 97 test modules send requests built with spaces. A test helper that takes the fields (`req("MOVE", 5, "d3")`) makes this mechanical. Every test that compares wire text changes. | large |
| `docs/types/*.md` and `docs/plugins.md` | the ten type specs show view and event lines with spaces. They write `^I` or say that the words of a line are TAB separated fields. | medium |
| The ten plugins | the shape of their `wire` and event lines, from strings to arrays (the paragraph The plugin interface) | large, and mechanical |

**What a person can no longer do.** A person cannot type a request by hand in a plain terminal, since a TAB needs Ctrl-V before it in many terminals and a telnet session sends the key as a completion. Tools and test scripts must write real TABs. The text of an example copied from a page may turn TABs into spaces, and the line then does not work. The docs show `^I` for that reason, and a client or tool that wants to be tried by hand uses a small helper that reads `^I` and writes TAB. The telnet extension, which is for people, builds the lines itself and is not affected.

**The plugin interface.** The JSON between the core and a plugin carries each line as a list of strings, and this is the one place that does. Every element is a string, a number is its digits, an empty field is an empty string, no element is a nested list, and no element holds a TAB. The `wire` lines of a `view` and the event lines of an `apply` are arrays of such lists, and a request that the core makes to a plugin is split on TABs into a list. The status text and the turn in words stay single strings, `status` and `say`, and the core puts each in one field. The core applies the external-text rule to each element (each TAB becomes four spaces, then the field's own cleaning) and then joins the elements with TABs when it frames a line, so the framing is valid whatever a plugin does. The reason is that a plugin is the least trusted producer of text, and the core cannot apply the rule to a string that is already joined, since it could not tell a separator from a TAB inside a field. A plugin's lines as lists also remove the question of a space inside a field, which a single string of words cannot answer.

This changes the shape of the JSON. The ten plugins change their `wire` and event lines from strings to arrays, in every `view`, `apply`, `typed` and `geometry` builder, which is large and mechanical, since a builder that joined words with `" ".join` or a format string now returns the words as a list (the ten `plugin.py` files hold 4,930 lines in all). The plugin host (`parlord/pluginhost.py`) and the core code that reads a plugin's reply change to take lists, the core's stored events keep the TAB-joined text, and `docs/plugins.md` (the shape of `wire`, the events, `typed` and `geometry`, and the rule above) and the ten type specs in `docs/types/` change. The tests that call a plugin directly change in the same way: about 20 test modules call plugin operations or compare a plugin's `wire`, of which `tests/test_plugins.py`, `tests/game_checks.py` and the game tests (`test_cannonfire.py` with 14 mentions of `wire`, `test_gridwords.py` 11, `test_dotsandboxes.py` 7, `test_checkers.py` 3 and the others) are the heavy ones. The recorded sessions and every test that compares wire text change as well, and the bot's `View` parser cuts the wire lines it reads at TAB (small). A test runs whole games of all ten plugins and checks that no element holds a TAB and no element is anything but a string. A plugin written by someone else changes in the same way.

## Signing in with one request

`SIGNIN name [caps=kinds] [key=key] [password=text]` can sign a player in with one request, where today a sign-in takes `USER`, a question and `AUT`.

- **`key=`** carries a sign-in key (docs/accounts.md, Staying signed in). The reply is `OK` when the key is taken and `ERROR NOKEY` when it is refused, and nothing is asked. A client with a saved key signs in with one request instead of three messages. Without a key, or after a refusal, the client sends `SIGNIN name` again and the sign-in goes on with `ASK` and `ANSWER`. `ANSWER key ...` no longer exists. Everything else about keys stays: `KEY NEW` after a password sign-in, `KEY LIST`, `KEY DELETE`, the expiry after 90 days, the 20 keys of a player, a refused key counting as a wrong answer toward the lockout, and a key working only where it was given.
- **`password=`** answers the credential question up front, for a client that supports it. The reply is `OK` when it signs in. When it is refused, the reply is `ERROR` with the codes that a wrong password answer has today (a wrong password, a locked name and the others), and the client may go on with `ASK` and `ANSWER`. It is the rule that the web form's password field and the IOS and FIBS adapters follow today (a value supplied with the login answers only the first question that is flagged `cred`), made explicit as an option. It replaces the old rule that a second word on `HELO` is refused under password sign-in. The field is one field, so it may hold spaces and `=` signs, and it may stand anywhere among the options. The longest password is 28 characters, so the option fits the line with the letters of `caps=` (the section Writing a line).
- **Both together.** The server tries the key first, and uses the password only when the key is refused.
- **Under sign-in `none`** a key or a password has nothing to answer. The recommendation is that the server ignores both, as it ignores a second word on `HELO` today and as the extensions drop a supplied value today. The other choice is `ERROR NOAUTH`, which `KEY NEW` already gives. Ignoring is friendlier to a client that always sends what it holds, so this note recommends it. The choice is open (section 8).
- **`REGISTER`** takes `caps=` only. Whether `REGISTER` could take `password=` and `email=` in the same way, so that a sign-up on a method that asks for a password or an address also takes one request, is an open question (section 8). Sign-up methods ask more than one question and may add a confirmation, so the saving is smaller.

**A key or a password is never logged, never stored and never echoed.** Today the core does not log request lines. It logs the first four letters of the request name and the exception type for a request that failed (`print("internal error on %s: ...")`), and `docs/security-design.md` lists `AUT` values, sign-in keys and passwords among what is never logged. With `SIGNIN ... key=` and `password=` in the request line, these code paths need a check, and each gets a test that the secret does not appear in the log, in the reply or in a stored record.

- **The core.** The error log keeps to the name only. The set of requests that may come before sign-in (`SIGNIN_VERBS`) names `SIGNIN`, `REGISTER` and `ANSWER` in place of `HELO`, `USER`, `REG` and `AUT`. The test `NeverLogged` in `tests/test_stay_signed_in.py` runs a key sign-in with `key=`. The core never puts the line into an analytics event, a notice or an `INFO` line. A refused option is answered without echoing the value, so `ERROR BADOPT` names the option and never its value.
- **The adapters that relay lines.** The WebSocket bridge (`adapters/wsbridge.py`) has its own list of sign-in request names, `SIGNIN_VERBS`, and it builds the `AUT key` line from the browser's key cookie. It builds `SIGNIN name key=` instead. The telnet, web, IOS, FIBS and other adapters hold a password and send it with `AUT`. Each has to keep the line out of its own log and error output, and the web extension's error log, which prints the exception type and a line number, must not print the request line. The IOS and FIBS adapters log a typed command as typed, so their `login` and password lines stay out of those logs, as they are today.
- **The PROXY logs and the web's access log.** The web extension writes no access log of its own, and its sign-in form uses `POST`, so the password is not in a URL. A reverse proxy in front of the web extension or of Play may log requests. The operator keeps the form's body out of that log, as before. The PROXY header of a dial-in gateway holds a caller ID and a number dialed and no secret. The dial-in extension logs nothing about a call. A request line sent on the public port reaches no proxy log, since the port speaks the protocol itself.
- **Analytics.** The events of docs/analytics.md carry names and counts and never request lines. The note keeps it that way.

## Dial-in calls

A dial-in gateway answers a call from a modem and connects it to the dial-in extension, on port 6521, with a PROXY header. The header holds the caller ID, the number that was dialed, the modulation, the rate and the seconds that the call had already been up. [protocol.md](../protocol.md#dial-in-gateways-proxy) describes the header and the window on the dial-in port.

Today the extension tells the core what a call is with `DIA`, and hands a native call over with `DIA NATIVE`. Both go away. Two things replace them.

**A call that goes to telnet** stays on the extension channel. The extension sends `SOURCE`.

```
C> SOURCE^I203.0.113.50^Ikind=dialin^Igateway=198.51.100.7^Iup=12
S< OK
C> SOURCE^I203.0.113.50^Icaller=5550100^Idialed=5550199
S< OK
```

- `address` is the address that the per-address limits count: the caller's address when the header names one, else the gateway's.
- `kind=dialin` puts the connection in the dial-in class with its time allowance. Only the extension whose key is named `dialin` may say it, and before sign-in. Any other connection gets `ERROR NOTFRONTEND`.
- `gateway=` is the address that the call's connection to the extension came from. The core checks it against the setting `dialin.gateways`, and a gateway that is not listed is `ERROR GATEWAY`. It can be left out when it is the same as `address`. The agreed list of names gives `SOURCE` one address, and a dial-in call has two (the gateway's, which the core must check, and the caller's, which the limits count), so this note adds one option and lists it as a question in section 8.
- `up=secs` is how long the call had been up. The core charges those seconds to the pool when the connection enters the class, as `DIA addr prior` does.
- `caller=`, `dialed=`, `modulation=` and `rate=` carry the call's details. The core keeps them in memory only, as it keeps the header's. A value is one field and may hold spaces, such as a caller's name. A line is at most 78 characters, so the details go in further `SOURCE` lines that repeat the address. A later line with `kind=dialin` and `up=` is `ERROR STATE`, since the connection carries a call already.
- Whether a `SOURCE` line with `kind=dialin` and no `up=` should be a check only, as `DIA addr` is today, is an open question. The dial-in extension needs a check as soon as a header comes, because a header from an address that is not listed must be refused.

**A call that goes native** connects to the public port, 6501, and sends a PROXY header first, then every byte the caller sent. No message type is involved.

What the core must accept for this:

1. The address that the extension connects from must be among the listed gateways in `dialin.gateways`. The core takes a PROXY header only from a listed address (`serve_public` asks `allowance.trusted` for the connection's address). With the extension in a container, that is the extension's own address as the core sees it.
2. The header must have the `PROXY` command. The connection is then in the dial-in class with its time allowance (`allowance.open` with the seconds of the `0xE4` TLV), the call's text is kept in memory, and the per-address limits count the header's source address.

This needs no change to the core for the native path. `serve_public` already takes a header from a listed address on the public port (protocol.md, Dial-in gateways, says "A gateway may also connect to the public port"). The core has to drop `DIA NATIVE`, the `handoff` field of the session and the call that reads a public-port connection from the extension channel, and that is a removal.

What changes in the extension, and what is lost.

- The core now sees the extension's address and not the gateway's. When the header from the gateway names no source address, the per-address limits would count the extension's address for every call, so the extension writes its own header with the gateway's address as the source. The extension also adds the seconds of the window to `up`, as it does for telnet today. This needs a small writer of PROXY version 2 headers in the extension.
- The check that the header came from a listed gateway moves to the extension, since the core only sees the extension. The extension asks the core with a `SOURCE` line, or it reads the setting itself (open question below).
- `DIA NATIVE` needed the extension's key, so only the enrolled extension could hand a call over. A PROXY header on the public port needs no key, so any program that connects from a listed address can claim the dial-in class and name a source address. The operator therefore lists the dial-in extension's address only, and not an address that other programs share (the loopback address of a host that runs other services is the case to avoid).

## The terms page

`TERMS` and `TRM` are removed. The core reads the terms page itself with the flag `--terms FILE` (`pages/terms.htm` of the site directory), so it knows whether a terms page exists, it can hash the page's text for `agreed_hash`, and it builds the address from the configured web address. `GET terms` returns the text, as `TXT terms` does today.

What the core does today, in `parlord/core.py`: `default_terms` holds the page (from `--terms`, which `deploy/start.py` gives when `pages/terms.htm` exists), and `text_source("terms")` and `terms_info()` use it for the text. It still takes three things from the extension that sent `TRM`: whether the page is served (`self.terms` is the set of such connections), the hash (`TRM hash`, made by `adapters/sitefiles.terms_hash`), and, through `terms_url()`, the address, which is empty while no extension has said so. What changes in the core:

- `terms_info()` and `terms_page_missing()` ask whether the core has the page (`default_terms`), not whether a connection sent `TRM`.
- `terms_url()` builds the address from the configured web address (`web.public_url`) and no longer needs a connection.
- The core hashes the page's text itself. The function `terms_hash` moves from `adapters/sitefiles.py` into `parlord/sitetext.py`, where the core can use it, and the web extension keeps using the same function so the two agree.
- `SERVICES` has no `TRM` line. The terms address and the other lines that `PRL` carries today (`DOC` and `AGR`) have no place in the final list of reply message types, which is an open question in section 8.

What a deployment loses when its core has no copy of the site files. This is a split deployment, where the web extension has the site directory and the core has not. The core then says that no terms page exists. The sign-up agreement does not ask the terms question (only the age question, when the setting asks for one), the core records no hash with an account that agrees, `GET terms` has no text and the typed answer `show` has nothing to show, the admin menus and the daily summary report the page as missing, and no address for the page is offered. A deployment that serves the page from another host therefore gives the core a copy of the file, or it gives up the terms question. `deploy/start.py` in the one-container image passes `--terms` already, so the image loses nothing.

## 1. The problem today

This section uses the names that exist today.

**The server keeps a cursor for each connection.** `Session.cursor` in `parlord/core.py` holds, for each table, the number of the last event the connection was sent. `SIN table` and `WAT table` with no number start from it, and every `MOVE`, `UNDO`, `END` and `RESIGN` reply carries the events after it. The server moves the cursor when it makes a reply, not when the client has read the reply. A reply that is lost on the line, or dropped on purpose, takes its events with it, and the client cannot tell. `VUE` moves the cursor too, to the table's newest event, so a client that asks for the board skips every event it had not yet read. `WATCH` does the same. [Paged replies](../protocol.md#paged-replies-pag-cnt) already say that "the events of a reply count as read when the reply is made."

**The 8-bit client works around the cursor.** Its own comment in `src/core/table.c` says that it keeps `ev_seq`, where `SIN` asks from, "since the server's own mark moves on with `VUE`, which would skip chat", and `v_seq`, the number the last board had. `fetch` asks for `VUE`, and when a newer event came in between, it stops reading the board, reads the events with `SIN`, and asks for the board again, up to the number of times its caller allows. The aim is that the opponent's move, which the bot may make within a second, is shown as a move and not only as a changed board. When the player enters a table, the client guesses how far back to read chat with `ev_seq = v_seq > 16 ? v_seq - 16 : 0`.

**The server keeps 500 events and says nothing about the rest.** `Limits.event_keep` is 500, and `Table.lines_since` returns the events it holds that are newer than `n`. A client whose `n` is older than the oldest event the server holds gets what is left, with no sign that anything is missing.

**Numbers skip for ignored chat.** A player who ignores a speaker gets no `CHAT` line from that speaker, and the numbers of the other lines stay as they were. [Events](../protocol.md#events) tells clients never to count on the numbers following each other. So a client cannot use the numbers to see a lost line, because a skip may be a lost line or an ignored one.

**A reply can break and the client can only guess.** The 8-bit client's `net.c` notices a reply that has no final line and sends `SIN`, `LIST`, `VUE` and the other requests that change nothing again, up to twice. It does not send `MOVE` again, because the move may have been played, so after a broken `MOVE` reply the caller looks at the table again. A line that is lost in the middle of a reply, with the final line intact, is not noticed at all.

**Two requests and flags.** A client that wants the board and what happened sends `VUE` and `SIN`, and the server may add events between the two. `VUE` takes the flags `G`, `T`, `M`, `C` and `O`. The static geometry comes with the first view, and a client that asks for it too early or too late misses it.

**The web extension reads the number with a trick.** `/seq.htm` in `adapters/web.py` sends `SIN table 999999999` to learn the table's newest number from the `OK` line.

## 2. The model

### 2.1 Numbering

Every event of a table has the next number, starting at 1. The core gives a number to every event it adds, including the three new kinds, `RULES`, `BOARD` and `TURN`. It never skips one, so a client that sees a number it was not given knows that the line was lost.

An event that a reader may not see is not left out. It is sent as a placeholder.

```
EVENT^I12^I14^I-      event 14 is not shown to this reader
EVENT^I12^I3..9^I-      events 3 to 9 are not shown to this reader
```

The reasons for a placeholder are these. The reply does not say which one applies.

- The event is a chat line from a player this reader ignores.
- The event is a kind the reader did not ask for.
- The event is a `BOARD` that changed nothing this reader would see (section 2.7).
- The event is older than the events the server holds, or older than the window the reader asked for.

A run of consecutive events that are skipped for any of these reasons is one range placeholder. The lines of a reply cover every number from `n + 1` to `seq` once, in order.

The opening line stays `PARLORNET/1`. `ERROR VERSION` stays as it is.

### 2.2 Requests

| Request | Meaning |
|---|---|
| `EVENTS table n [kinds=list] [flags=letters] [wait=secs]` | The events after number `n`, as the next section says. `n` is the number of the last event this client has, `0` for none. The reply ends with `OK seq`. Without `wait`, the reply comes at once. With `wait=secs` (from 1 to 30, the same option that `LIST` takes in slow-lines.md), the request waits until an event comes that the reader gets as more than a placeholder, or until the time is up. `EVENTS` replaces `SIN`, `WAT`, `VUE` and `TRN`. |
| `MOVE table [@read] token...` | Play a move. With a read word, the reply carries the events after `n` as `EVENTS` does. Without one, the reply is the plain `OK`, `OK more`, `OK done` or `ERROR`. |
| `UNDO table [@read]`, `END table [@read]`, `RESIGN table [@read]` | The same for undoing a step, ending a staged turn and resigning. |

`n` is required. A number greater than the table's newest event is `ERROR RANGE n is after the last event`. Table numbers are never used again, so such a number always comes from a mistake in the client.

**Options.** The fields after `n` follow the rules of the section Writing a line. `kinds=` and `flags=` are options, so each may be left out and they may come in any order.

**Kinds.** The value of `kinds=` is a list of event kinds separated by commas, such as `BOARD,CHAT` or `BOARD,PUT,CHAT`. A kind is the first word of the event, so `PUT` is Reversi's `PUT 0 d3 FLP d4`. Leaving `kinds=` out means every kind. Two special lists exist.

- `*` means every kind, the same as leaving the option out.
- `-` means no kind. The whole reply is one range placeholder, so `EVENTS table 0 kinds=-` is the way to learn the table's newest number cheaply.
- A kind the server does not know matches nothing and is not an error, so a client can list the kinds of a newer type version.

**Flags.** The value of `flags=` is letters. `M` adds the legal moves to the body of the `BOARD` for the player to move, as `VUE`'s `M` does. `C` adds a `CLIENT seat text` line for each seated player whose program or machine is known and may be shown to the reader (Clients and machines, in protocol.md). `O`, on the extension channel only, adds every rack and the bag at a table marked `integrity=false`, as `VUE`'s `O` does. `L` followed by a number gives the most events the client wants individually. The flags `T` and `G` of `VUE` have no use. The status line `S` is always in the body, and the static data is the event `RULES`.

Examples are `flags=M`, `flags=MC` and `flags=ML20`.

**The read word of `MOVE`, `UNDO`, `END` and `RESIGN`.** A move has free words after the table, and some of them, such as Mancala's pit number or Grid Words' `PLAY`, could be taken for a number, a kind or an option. So the read clause of a move is one word that starts with `@`, with its parts separated by slashes: `@n`, `@n/kinds` or `@n/kinds/flags`. The flags have no `flags=`, and `*` is the list of every kind. Examples are `@21`, `@21/BOARD,CHAT` and `@21/*/ML20`. `EVENTS` takes the same kinds and the same flags as options of their own (`kinds=BOARD,CHAT flags=ML20`).

```
MOVE^I5^I@21/BOARD,SOW,CHAT/M^I5
```

**Why the reader does not keep a cursor.** The client keeps `n`. A client that asks again with the same `n` gets the same events again, so a lost or dropped reply costs nothing.

### 2.3 Replies

A reply is event lines, with a body after some of them, and one final line.

```
event line      EVENT table seq kind [text]
board           EVENT table seq BOARD lines          (then `lines` body lines)
rules           EVENT table seq RULES lines          (then `lines` body lines)
bare marker     EVENT table seq BOARD                (no body)
turn record     EVENT table seq TURN seat name stamp lines   (then `lines` body lines)
placeholder     EVENT table seq -
range           EVENT table first..last -
final           OK seq                               (EVENTS)
                OK [more|done] seq                   (MOVE, UNDO, END, RESIGN with a read word)
```

- A body is the number of lines the event line names, one after the other. Body lines are not `EVENT` lines, and none starts with `OK`, `ERROR`, `ASK`, `MORE` or `EVENT`. A client that does not want a body reads the number and skips that many lines.
- A `BOARD` or `RULES` with no number after it has no body. A `TURN` always has its number, which may be 0.
- The first number of the first line is `n + 1`. Each line starts one after the last number of the line before it. The last number of the last line is `seq`. A client that sees a break in this, or a body with fewer lines than it announced, knows that a line was lost and asks again with the same `n`. Nothing is lost by asking again.
- `OK seq` is the number of the table's newest event when the reply was made, whatever the client's kinds. A client asks next with `n = seq`. When nothing happened, `seq` is `n` and the reply is `OK n`.
- An `EVENTS` request with `wait` that waits until its time runs out with nothing to show answers `OK seq` with no lines. If events came that were all placeholders, such as ignored chat, the reply is the range placeholder and `OK seq`.

### 2.4 The body of a `BOARD`

The body is the lines that `VUE` gives after its first line, and in the same order.

| Lines | Source |
|---|---|
| The type's lines | the plugin's `view` for the reader's seat: `wire` |
| `BOT seat...` | the seats held by bots, when there are any |
| `CLK seat secs_left turn_secs` | whose turn it is and the time left, while the game runs |
| `S text` | the plugin's status text, or `Game over: ...` when the server ended the game |
| `M token...` | the legal moves, one line each, with the flag `M`, only for the reader whose turn it is |
| `CLIENT seat text` | what the seated players play with, with the flag `C` |
| `INTEGRITY false text` | when the table is marked `integrity=false` |

- The reader's seat is the seat of the player, or `-1` for a watcher. A reader sees its own rack and nothing hidden from other seats.
- No `BOARD` exists before the game starts. A client that has read every event of a table that is still waiting for players has no board, and knows that the game has not begun. `START` is the event after which the first `BOARD` comes.
- When a game ends, the `END` event is followed by a `BOARD` whose lines say that the game is over. This holds also when the server ended the game (a resignation, a clock that ran out, an operator), in which case the core makes the lines say so, as `cmd_vue` does today.
- `CLK` is worked out when the reply is made, from the table's deadline. A client counts down from the number it was given. The clock starts over only with a `NEXT` event, and a `BOARD` always follows the events of the move that made it.

### 2.5 Which body is sent

1. **Only the newest `BOARD` of a reply carries its body.** This is the newest `BOARD` that the reader gets as more than a placeholder.
2. **A client that holds it gets no body again.** When the newest such `BOARD` has a number that is not greater than `n`, it is not in the reply at all, so there is nothing to carry a body. A client that asks again with the same `n` and the same flags gets the same lines.
3. **A client that asks for more than it asked for before asks from an earlier number.** A client that first read with the kinds `CHAT` and now wants the board, or one that adds `+M`, starts again from `n = 0` or from the number before the board it wants. `n = 0` always works.
4. **Earlier `BOARD` events are bare markers, or they are not there.** A run of `BOARD` events with no event of another kind that the client asked for between them is one body at its end, and the earlier ones fall into the range placeholder. A `BOARD` that is followed, before the next `BOARD`, by an event of another asked kind is a bare marker. This lets a client that asks for `BOARD,PUT,CHAT` see the board's place among the deltas it animates, and keeps a client that asks only for `BOARD` from receiving a marker for every move it missed.
5. **A window.** The flag `L` gives the most events the client wants individually. The server takes the latest `L` events that match the client's kinds and are not placeholders, and sends everything before the first of them as one range placeholder. The first `RULES` and the newest `BOARD` that are in the reply are always among the events sent, whatever `L` says. Without `L` the window is as many events as the server holds, which is 500.

### 2.6 Event kinds

| Kind | Made by | What happens |
|---|---|---|
| `RULES` | the core, at table creation | New. It is the table's first event, with the ruleset's static data as its body. A client that has the static data leaves `RULES` out of its kinds. |
| `BOARD` | the core | New. It follows the events of every move and of every change of the game's state. |
| `TURN seat name stamp lines` | the core | New. The record of a turn that was played. It comes after the move's events and before the `BOARD`, and it is kept longer than the other events (section 2.12). |
| `JOIN seat name` | the core | Unchanged. |
| `CLIENT seat [text]` | the core | Unchanged. The text is left out for a reader who may not see it, as today (the reader still gets the event, which names the seat). |
| `LEAVE seat` | the core | Unchanged. |
| `START` | the core | Unchanged. The first `BOARD` comes after the events the plugin's `new` returns. |
| `NEXT seat` | the plugin | The name changes from `TURN` (section 2.12). |
| `END result` | the plugin, or the core | Unchanged. A `BOARD` follows it. |
| `GONE seat resign\|timeout` | the plugin's `drop` | Unchanged. A `BOARD` follows it. |
| `CHAT seat text` | the core | Unchanged, except that a reader who ignores the speaker gets a placeholder. What was a table note is a chat line (section 2.13). |
| `INVITE seat name`, `UNINVITE seat name why` | the core | Unchanged. |
| `INTEGRITY false text` | the core | Unchanged. The body of a `BOARD` also has the line. |
| Type-defined kinds | the plugin | Unchanged. They are the deltas, such as `PUT`, `SOW`, `PLAY`, `FIRE`. A client that follows the `BOARD` lines may leave them out of its kinds, and one that animates asks for them. |

No plugin may use `RULES`, `BOARD`, `TURN` or a word that is not made of letters and digits as an event kind. No shipped plugin uses them today except `TURN`, which becomes `NEXT`.

### 2.7 Placeholders and who sees what

- **Ignored chat.** The reader gets a placeholder where an ignored speaker's `CHAT` event stands, and a waiting `EVENTS` does not wake for it. The cost is that the reader learns that a line was said at that moment. Section 8 says more.
- **Kinds not asked for.** A client that asks only for `CHAT` gets every other event as a placeholder, and never sees a `BOARD`, because it did not ask for one.
- **A `BOARD` that changed nothing for the reader.** Whenever the core makes a `BOARD`, it renders the base lines (the type's lines, `BOT`, `CLK`, `S` and `INTEGRITY`, with no flags) for every seat and for a watcher, and compares them with the lines it made for the same seat the last time. A seat whose lines are the same gets a placeholder for this `BOARD`, which is stored with the board as the list of quiet seats. The core makes this comparison once, when the board is made. The case it exists for is Naval Combat, where a player who places ships makes moves with no events and no change in the opponent's lines. The opponent would otherwise see a `BOARD` at the moment each ship is placed.
  A reader that asks for `+O` at a table marked `integrity=false` gets every `BOARD`, since the extension's body holds the racks and the fleets of the other seats, which do change.
- **`CLIENT` text** for a reader who may not see it is cut to `CLIENT seat`, as today.
- **Events the server no longer holds** are a range placeholder at the start of the reply, from `n + 1` to the number before the oldest event in memory. This is the gap signal that the 500-event window lacks today.

### 2.8 What `OK seq` means when kinds are filtered

`seq` is always the newest event of the table. The reply accounts for each number up to it, either by a line or by a placeholder. So a client that asked for `CHAT` and got `OK 90` knows it has seen every chat line up to event 90 that it may see, and asks next with `n = 90`. It never asks for the same events twice because its kinds were narrow.

### 2.9 Paged replies

On a public-port connection that asked for pages (`PAGE`), a long reply is cut as [slow-lines.md](slow-lines.md) describes: a part ends with the line `MORE` and the client sends `MORE` for the next one. A body may continue on the next part, since the cut falls between lines. A client that stops reading in the middle of a body has not read that event, so its `n` stays where it was, and it asks again later. The old rule that a reply to a request that changes something fits one page goes away, and so does the least page size, because the server no longer keeps a cursor that a dropped reply could leave behind. The reply to `MOVE`, `UNDO`, `END` and `RESIGN` is cut like any other. A client that has sent a move and gets only the first part of the reply can read on with `MORE`, or send its next request, which drops the rest. Either way the move took effect when the server ran it, and the client reads what happened with `EVENTS` from its own `n`. It never sends the move again.

### 2.10 Storage and retention

The core stores one full state for each board update, the state the plugin's `apply` returned. It holds every rack, the bag and the seed. It is stored on disk in a table of its own, and none of it stays in memory beyond the one state a table holds today.

```
CREATE TABLE boards (
    table_id TEXT NOT NULL, seq INTEGER NOT NULL, state TEXT NOT NULL, quiet TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (table_id, seq)) WITHOUT ROWID;
```

The `tables` row gains a `rules` column for the lines of `RULES`, which the core renders once at creation. The `events` table stores a `BOARD`, a `RULES` and a `TURN` as the bare word, like any event. Rows of `boards` go when the table goes, which is 24 hours after the game ends (`Limits.done_keep_secs`), with the table's events and data. The rows of `turns` stay (section 2.12).

**How large it is.** The sizes below come from whole games played by the bot's smart strategy, 12 games for each game and ruleset. A board update is stored for every step, and a staged turn has several. The row overhead is about 50 bytes a row.

| Game | Board updates | Stored per game, mean (most) | With zlib, mean |
|---|---|---|---|
| Reversi | 61 | 6.8 KB | 4.6 KB |
| Backgammon | 198 | 134 KB (170 KB) | 50 KB |
| Checkers | 411 | 87 KB (175 KB) | 60 KB |
| Five in a Row | 82 | 51 KB (187 KB) | 22 KB |
| Dots and Boxes, 2 seats | 61 | 15 KB | 8.3 KB |
| Dots and Boxes, majority board | 286 | 175 KB (189 KB) | 57 KB |
| Mancala, Kalah and Oware | 44 and 70 | 5.9 KB and 22 KB | 4.5 KB and 11 KB |
| Naval Combat, classic | 103 | 56 KB (63 KB) | 25 KB |
| Grid Words, 2 and 4 seats | 26 | 12 KB (16 KB) | 7 KB |
| Cannon Fire, 2 and 8 seats | 19 and 48 | 9.7 KB and 31 KB | 4.5 KB and 13 KB |
| Rummy Tile Classic, 2 and 4 seats | 189 and 153 | 282 KB (296 KB) and 233 KB (279 KB) | 70 KB and 57 KB |

For 400 tables, the largest the server allows (`games.tables_max`), a mix of the ten games at their mean takes about 26 MB, because the games average about 65 KB each. The worst case is 400 Rummy Tile Classic games at 296 KB, which is about 120 MB. Row overhead adds about 4 MB. Compressing each state with zlib before it is stored takes the totals to about a third. The memory a table takes does not change, because the stored states are not loaded when the server starts. The core reads them for a report, and for a replay if one is added later. A live reader is only ever sent the newest board, which the core renders from the state the table holds.

**Reports.** `REPORT table` copies the table's stored states and events into records of the report's own, as new tables `report_boards` and `report_events`, and `forget_reports` deletes them with the report. The setting `reports.keep_days` sets how long a report is kept, and its default is 90 days. The copy holds every state, so a report of a long Rummy Tile Classic game holds about 300 KB. A player may send 10 reports an hour, so the core copies the states of a table once and lets reports of the same table share the copy. The second report of a table adds only the states and events made since the first one's copy. The game's own rows still go when the table goes.

### 2.11 What goes away

- `VUE` and its flags.
- `Session.cursor`, and the `n` that `SIN` and `WAT` could leave out.
- The paragraph of the `COMMAND` section that says commands leave the connection's cursors where they were. A command that changes a table makes events, and the client reads them from its own `n`.
- The rule that the events of a reply count as read when the reply is made.
- The line that a client "never counts on the numbers being one after another".
- The requests `TRN` and `NOTE`, the lines `TRN`, `TRX` and `NOTE`, and the table notes.

### 2.12 Turn records

A table's turn history is `EVENTS table 0 kinds=TURN`. This needs three things.

**The record is an event.** After a turn is played, the core adds one `TURN` event to the table's events, with the next number, before the `BOARD` that follows. This is the record that `Core.turn_made` writes today: who played (the seat and the name), when, the turn in a few words (`say`, from the plugin when its info says it can), and the program and the machine that the connection said. The form is the event line and a body of up to three lines, as the `TRN` and `TRX` lines are today.

```
EVENT^I5^I24^ITURN^I1^Ibob^I2026-11-30T14:21:05Z^I3
MOVE^Isowed pit 5
PROG^IParlorNet 2.0 C64
MACH^ICommodore 64
```

A `MOVE`, `PROG` or `MACH` line is left out when there is nothing to say, and the program and the machine only go to a reader who may see them (a public table, or a player at a private one), as `claims_visible` decides today. The event line says how many body lines follow, like the `BOARD` event.

**The record outlives the table.** Today the `turns` table of `parlord/store.py` keeps one row for each turn: the table, the number of the event (`seq`), the time, the type, whether the table is public, the seat, the name, the program, the machine and the words. The rows stay after the table is gone, because the profiles (the counts in `playstats`, the programs and machines of a player) and the public feed are built from them, and `Limits.turns_keep` (5000) trims the oldest rows by time. Under the rule that the other states and events go when the game ends, which is 24 hours after the end (`Limits.done_keep_secs`), the `TURN` events must be kept longer, with the same retention as today's turn records. The way: the `events` table stores a `TURN` as a bare marker, as it stores a `BOARD`, and the text of the record stays in `turns`, under the same key, `(table_id, seq)`. The row's `seq` is now the number of the `TURN` event itself, and today it is the number of the newest event when the turn was recorded. When the table goes, its events and states go, and the `turns` rows stay and are trimmed as before. `EVENTS table 0 kinds=TURN` then reads a table that is gone from the `turns` rows alone. The reply holds the kept `TURN` events, a range placeholder for each gap, and `OK seq` with the number of the newest kept turn. A private table's turns go only to the players who played there, as `TRN` does today, and `ERROR PRIVATE` for others.

**What `FEED` becomes.** `FEED [n [name]]` stays a request of its own. It reads the same `turns` rows across all public tables, newest first, and leaves out the turns of a player who chose `stats.hidden`, except in that player's own `FEED`. Its reply lines are `EVENT table seq TURN ...` lines with their bodies, one for each turn, so a client reads a turn the same way in both replies. Because the lines come from many tables and newest first, the numbers do not run in order, and the rule that the lines of a reply cover every number from `n + 1` to `seq` applies to `EVENTS` only.

The stream grows by one event for each turn played, so the 500 events that the server holds for a table (`Limits.event_keep`) cover fewer turns than before. The `BOARD` events add about as many.

**The plugin's event is renamed.** A plugin returns `TURN seat` today, which says that the turn passed to a seat. All ten plugins do it, the notices (`NFY turn`) are made from it, and the clock restarts at it. The name `TURN` now belongs to the record, so the plugin's event is `NEXT seat` here. A plugin keeps returning one event, and only its word changes. This rename was not in the list of names that was agreed, and a different word does as well, so section 8 lists it.

**What this changes in the code.** `Core.turn_made` adds the event and writes the row under the event's number. `Core.cmd_trn` and `Core.turn_lines` are replaced by the `TURN` part of the reply builder. `Core.cmd_feed` keeps its place and makes `EVENT` lines. `Store.table_turns` and `Store.recent_turns` stay. The profile counts in `playstats` do not change. The web player page, the telnet profile and the chat commands that read `TRN` and `FEED` move to `EVENTS` and the new `FEED` lines. `docs/protocol.md` loses the `TRN` row and the `TRX` lines.

### 2.13 What the end of the notes changes

The table notes feature (`NOTE`) goes. There is no separate list of notes for a table. Anything that was a note is a chat event. The core's own note, which it wrote when a table was marked `integrity=false` (`Integrity: text`), is dropped, since the `INTEGRITY` event already says it.

**What this removes or changes.** The list comes from searching the repository for `NOTE`, `/note` and `notes`.

- **The core.** `Core.cmd_note`, `Core.add_note`, `Core.note_line`, the `notes` list on a table and the line that loads it when a table is read back from the store, the limits `Limits.notes`, `note_len`, `note_core_len` and `integrity_why_len` (the last one only for the note's length), the error code `BADNOTE`, and the call to `chat_check` for a note. The call `add_note(t, "", "Integrity: " + why)` in the code that marks a table goes. The code `NOTSEATED` and `LIMIT` stay for other requests.
- **The store.** The `notes` table, `Store.add_note`, `Store.delete_note`, `Store.load_notes`, the `DELETE FROM notes` when a table goes, and the words about notes in the module's first lines. 
- **The commands.** `parlord/commands.py` loses the `/note` command, `note_lines`, the console's handler for it and its line in the command list and the help. Seven chat adapters name `note` in the commands they offer: `awale.py`, `batnav.py`, `icds.py`, `netluff.py`, `networdz.py`, `rscgames.py` and `worthy.py`. `chatcmd.py` imports `note_lines`.
- **The web adapter.** The page `/note.htm`, `notes_html`, the form field `note` on the table page, the read of `NOTE` when the table page is drawn, and the `note` word in `adapters/games/__init__.py`.
- **The telnet adapter.** The typed commands `notes` and `note TEXT`, the `notes()` method and the three notes that the log shows when a table screen opens, the help entry and the line "Every table also takes /say, /invite, /note, ...". The same line is in `telnet_tutorial.py`, with its own `notes()` stub.
- **ParlorNet Play.** The program in `eric-cgn/parlornet-opengl` has no notes. `docs/design.md` and `docs/modern-client.md` describe a table panel with notes, and those sentences go.
- **The 8-bit programs.** The help text of every game in `src/core/help/` says "/say, /note, /time and /resign work at every table". The word `/note` goes from ten files. The programs send no `NOTE` request.
- **The docs.** `docs/protocol.md` (the two `NOTE` rows, the section Notes, the list of long replies, the paragraph on chat modes and the words about `Integrity:`), `docs/pnp.md` (the codes `BADNOTE`, `NOTSEATED` and `PRIVATE` mention it), `docs/design.md`, `docs/chat-commands.md`, `docs/protocols.md`, the client pages `docs/clients/batnav.md`, `netluff.md`, `networdz.md` and `worthy-opponent.md`.
- **The tests.** `tests/test_table_notes.py` goes, apart from the check that marking a table `integrity=false` makes the `INTEGRITY` event, which moves to the integrity tests. `tests/test_chat_modes.py` loses four tests and a `/note` line (notes in each mode, the core's own notes, and the combined `CHT`, `NOTE` and `/say` test). Lines also change in `tests/test_command_request.py` (the `/note` command), `tests/test_paging.py` (the longest `NOTE` reply and `/note` in the list of commands), `tests/test_invite_mail.py` (it uses `NOTE` to say a line), `tests/test_telnet_modes.py` (the help line) and `tests/test_site.py` (the form field).

**How the chat modes behave without it.** The `chat.mode` setting now has one place to hold. In `open` mode any line of printable ASCII is chat, cut to 56 characters, where a note was 48. In `preset` mode only the phrases of the list are chat, as they were for a note's text, and a bare number is a phrase. In `off` mode every `CHAT` line is refused with `ERROR CHATOFF`, and so is anything that was a note, which `/note text` was already. The one thing that changes in `off` mode is that nobody can read the table's old notes any more, since nothing keeps them. A muted player is refused as before. The core's own notes were not held to the mode, and they are gone.

**What a note could do that chat cannot.** A note stayed with the table, 20 at most, until the table went, and anyone who could see the table could read them all at any time. A chat event is one of the 500 events that the server holds, so an old chat line leaves the window after a long game. A note was a line of the table that a player could not ignore, and a chat line from an ignored speaker is a placeholder. Only seated players could add a note, and a watcher can say a chat line. The three differences are the cost of having one feature where there were two, and the note recommends accepting them.

## 3. Worked flows

The flows use a Mancala table, number 5, with ann in seat 0, bob in seat 1, and cy watching. Its first events are these. A `TURN` event is the record of the turn just played, and a `NEXT` event says whose turn is next.

```
 1 RULES
 2 JOIN 0 ann
 3 JOIN 1 bob
 4 START
 5 NEXT 0
 6 BOARD
 7 SOW 0 3 4 4 4 0 5 5 5 1 4 4 4 4 4 4 0
 8 AGAIN 0
 9 NEXT 0
10 TURN 0 ann
11 BOARD
12 CHAT 1 nice
13 SOW 0 6 5 4 4 0 5 5 0 2 5 5 5 5 4 4 0
14 NEXT 1
15 TURN 0 ann
16 BOARD
17 SOW 1 2 5 4 4 0 5 5 0 2 5 0 6 6 5 5 1
18 AGAIN 1
19 NEXT 1
20 TURN 1 bob
21 BOARD
22 SOW 1 5 5 5 5 1 5 5 0 2 5 0 6 6 0 6 2
23 NEXT 0
24 TURN 1 bob
25 BOARD
```

The list shows each event as its kind and its fields with spaces between them, one event on a line, for reading. On the wire the fields are separated by TAB. Each flow says which of these it uses. The lines `C>` are the client's and `S<` are the server's.

### 3.1 Entering a game

Bob opens table 5 when it is at event 21. His program asks for the board, the chat and the legal moves, and wants no more than four events.

```
C> EVENTS^I5^I0^Ikinds=BOARD,CHAT^Iflags=ML4
S< EVENT^I5^I1..10^I-
S< EVENT^I5^I11^IBOARD
S< EVENT^I5^I12^ICHAT^I1^Inice
S< EVENT^I5^I13..20^I-
S< EVENT^I5^I21^IBOARD^I11
S< RU^Ikalah^I4
S< B^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
S< LM^I1^I2
S< W^I1
S< CLK^I1^I86380^I86400
S< S^IYour move
S< M^I1
S< M^I3
S< M^I4
S< M^I5
S< M^I6
S< OK^I21
```

The four events chosen are `BOARD` 11, `CHAT` 12, `BOARD` 16 and `BOARD` 21. Event 16 and event 21 have no event of another asked kind between them, so event 16 falls into the range and event 21 carries the body. Event 11 stays as a marker, because the chat line comes after it. Everything before event 11 is the first range. The static data is not asked for, so event 1 is part of that range. Bob's program has Mancala's static data (`BRD 6`) and knows that it never changes.

A program that does not have the static data asks for it.

```
C> EVENTS^I5^I0^Ikinds=RULES,BOARD
S< EVENT^I5^I1^IRULES^I1
S< BRD^I6
S< EVENT^I5^I2..20^I-
S< EVENT^I5^I21^IBOARD^I6
S< RU^Ikalah^I4
S< B^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
S< LM^I1^I2
S< W^I1
S< CLK^I1^I86380^I86400
S< S^IYour move
S< OK^I21
```

### 3.2 Following along

Ann holds `n = 16`. She asks for the deltas she shows and the board, and bob plays pit 2 and gets another turn.

```
C> EVENTS^I5^I16^Ikinds=BOARD,SOW,CHAT^Iwait=20
S< EVENT^I5^I17^ISOW^I1^I2^I5^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
S< EVENT^I5^I18..20^I-
S< EVENT^I5^I21^IBOARD^I6
S< RU^Ikalah^I4
S< B^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
S< LM^I1^I2
S< W^I1
S< CLK^I1^I86380^I86400
S< S^IWaiting for the other player
S< OK^I21
```

Ann's program draws the sowing from event 17, then replaces its board with the body at event 21. The `AGAIN`, `NEXT` and `TURN` events are in the range because she did not list them.

### 3.3 Waiting with `EVENTS`

Nothing happens for 20 seconds, so the reply is empty. The client asks again at once with the same number.

```
C> EVENTS^I5^I21^Ikinds=BOARD,CHAT^Iwait=20
S< OK^I21
C> EVENTS^I5^I21^Ikinds=BOARD,CHAT^Iwait=20
S< EVENT^I5^I22^ICHAT^I1^Itake your time
S< OK^I22
```

### 3.4 The player's own move

Bob has `n = 21` and plays pit 5. The reply to the move is the events after 21.

```
C> MOVE^I5^I@21/BOARD,SOW,CHAT/M^I5
S< EVENT^I5^I22^ISOW^I1^I5^I5^I5^I5^I1^I5^I5^I0^I2^I5^I0^I6^I6^I0^I6^I2
S< EVENT^I5^I23..24^I-
S< EVENT^I5^I25^IBOARD^I6
S< RU^Ikalah^I4
S< B^I5^I5^I1^I5^I5^I0^I2^I5^I0^I6^I6^I0^I6^I2
S< LM^I1^I5
S< W^I0
S< CLK^I0^I86399^I86400
S< S^IWaiting for the other player
S< OK^I25
```

The `NEXT` and `TURN` events, numbers 23 and 24, are one range because bob did not list them. Bob needs no `VUE`. If bob's move had been refused, the reply would be `ERROR ILLEGAL` with no events.

If the reply is lost, bob's program still holds `n = 21`. It asks `EVENTS 5 21 kinds=BOARD,SOW,CHAT flags=M` and reads event 22, which says that the move was played. It does not send the move again.

### 3.5 Rejoining after a long absence

Ann has been away since event 21. Table 6 is another Kalah table, now at event 152, where the last chat was a line from bob at event 149.

```
C> EVENTS^I6^I21^Ikinds=BOARD,CHAT^Iflags=ML3
S< EVENT^I6^I22..147^I-
S< EVENT^I6^I148^IBOARD
S< EVENT^I6^I149^ICHAT^I1^Iare you there?
S< EVENT^I6^I150..151^I-
S< EVENT^I6^I152^IBOARD^I11
   (the board's 11 lines, with her five legal moves)
S< OK^I152
```

The first range tells her that 126 events came between. Events 22 to 147 hold moves and chat she did not read, and she gets the board as it is now. A client that asked for `BOARD` alone would get one range, `EVENT 6 22..151 -`, then `EVENT 6 152 BOARD 11` and its lines.

### 3.6 A spectator

Cy watches table 5. A watcher is seat `-1`, so the body has no legal moves, and `S` says whose turn it is.

```
C> WATCH^I5
S< OK
C> EVENTS^I5^I0^Ikinds=RULES,BOARD,CHAT
S< EVENT^I5^I1^IRULES^I1
S< BRD^I6
S< EVENT^I5^I2..10^I-
S< EVENT^I5^I11^IBOARD
S< EVENT^I5^I12^ICHAT^I1^Inice
S< EVENT^I5^I13..20^I-
S< EVENT^I5^I21^IBOARD^I6
S< RU^Ikalah^I4
S< B^I4^I4^I0^I5^I5^I0^I2^I5^I0^I6^I6^I5^I5^I1
S< LM^I1^I2
S< W^I1
S< CLK^I1^I86380^I86400
S< S^ISeat 1 to move
S< OK^I21
```

Boards 6 and 11 have no event of another asked kind between them, so board 6 falls into the range. Board 11 is followed by the chat line, so it stays as a marker. Boards 16 and 21 have nothing between them, so only board 21 is left, with its body.

### 3.7 A table with an ignored speaker

Ann ignores cy. The table is at event 25. Cy says "gg" as event 26 and bob says "hi" as event 27.

```
C> EVENTS^I5^I25^Ikinds=BOARD,CHAT^Iwait=20
S< EVENT^I5^I26^I-
S< EVENT^I5^I27^ICHAT^I1^Ihi
S< OK^I27
```

If only cy had spoken, the wait would have lasted 20 seconds, because a placeholder does not wake a waiting `EVENTS`.

```
C> EVENTS^I5^I27^Ikinds=BOARD,CHAT^Iwait=20
S< EVENT^I5^I28^I-
S< OK^I28
```

Event 28 is cy's second line. The reply still accounts for every number, so ann's program does not ask again from 27.

A client that asks only for chat sees the other events as placeholders. After events 22 to 25 it gets one range.

```
C> EVENTS^I5^I21^Ikinds=CHAT
S< EVENT^I5^I22..25^I-
S< OK^I25
```

### 3.8 A private seat's rack

Table 9 is a Grid Words table. These are the bodies of the first `BOARD` for each reader, which is event 6 after the `RULES` event, the `JOIN` events, `START` and `NEXT 0`.

```
C> EVENTS^I9^I0^Ikinds=BOARD      ann, seat 0
S< EVENT^I9^I1..5^I-
S< EVENT^I9^I6^IBOARD^I9
S< R^IPBATLEI
S< K^I0^I7
S< K^I1^I7
S< BAG^I86
S< T^I0^I0
S< T^I1^I0
S< W^I0
S< CLK^I0^I86400^I86400
S< S^IYour move
S< OK^I6
```

Bob's body has `R AEOARKC` and the status `Waiting for another player`. The watcher's body has no `R` line (8 lines) and the status `Seat 0 to move`. Ann plays `PIBAL` and the events say so, and say how many tiles she drew, not which.

```
C> EVENTS^I9^I6^Ikinds=BOARD,PLAY,DRAW      bob, seat 1
S< EVENT^I9^I7^IPLAY^I0^I4^I8^IH^IPIBAL^I30
S< EVENT^I9^I8^I-
S< EVENT^I9^I9^IDRAW^I0^I5
S< EVENT^I9^I10..11^I-
S< EVENT^I9^I12^IBOARD^I11
S< X^I4^I8^IP^I5^I8^II^I6^I8^IB^I7^I8^IA^I8^I8^IL
S< R^IAEOARKC
S< K^I0^I7
S< K^I1^I7
S< BAG^I81
S< T^I0^I30
S< T^I1^I0
S< W^I1
S< LAST^I0^I4^I8^IH^IPIBAL^I30
S< CLK^I1^I86400^I86400
S< S^IYour move
S< OK^I12
```

Ann's own body for the same event has `R TEFANNC`, her new rack. Nothing in an event or in anyone else's body names her new tiles.

### 3.9 A table marked `integrity=false`

A Networdz player sat down at table 9, so the extension marked the table and the core wrote `INTEGRITY false a Networdz program receives the bag and all racks` as an event. The extension reads the whole table with the flag `O`. It gets every `BOARD`, even those that changed nothing in the base lines for its seat.

```
C> EVENTS^I9^I0^Ikinds=BOARD^Iflags=O      extension channel
S< EVENT^I9^I1..6^I-
S< EVENT^I9^I7^IBOARD^I14
S< R^IPBATLEI
S< RK^I0^IPBATLEI
S< RK^I1^IAEOARKC
S< BO^ICNNAFTRNURDESZYVADIYERIHMITRPHIWENOJTNAOCGOHUEFNVO_UOIQOXDGB
S< BO^ILDIMALSSIELEROAEATWETST_EG
S< K^I0^I7
S< K^I1^I7
S< BAG^I86
S< T^I0^I0
S< T^I1^I0
S< W^I0
S< CLK^I0^I86400^I86400
S< S^IYour move
S< INTEGRITY^Ifalse^Ia Networdz program receives the bag and all racks
S< OK^I7
```

The table was marked when the Networdz player sat down, before the game began, so the first board is event 7 here. On the public port, for a watcher, or at a table that is not marked, the flag `O` adds nothing. The body then has the nine lines of the first example in section 3.8, and the `INTEGRITY` line when the table is marked.

### 3.10 A server restart

A restart keeps every event, every stored board and `seq`. A client that held `n = 25` reconnects, signs in, and asks again.

```
C> EVENTS^I5^I25^Ikinds=BOARD,CHAT^Iflags=M
S< OK^I25
```

If the server restarted just after a move was played and before its reply was written, the client's `n` is still the old one, and it reads the move as events.

```
C> EVENTS^I5^I21^Ikinds=BOARD,SOW,CHAT^Iflags=M
S< EVENT^I5^I22^ISOW^I1^I5^I5^I5^I5^I1^I5^I5^I0^I2^I5^I0^I6^I6^I0^I6^I2
S< EVENT^I5^I23..24^I-
S< EVENT^I5^I25^IBOARD^I6
   (the six body lines)
S< OK^I25
```

Today a reply that the connection never received would have moved the server's cursor, and a new connection would have no cursor at all.

### 3.11 A reply with a body longer than `PAGE`

A client on the public port sent `PAGE 512`. The table is a Grid Words table, number 9, late in the game. The board for ann has 20 lines and 742 bytes, so the reply cannot fit one page.

```
C> EVENTS^I9^I0^Ikinds=BOARD
S< EVENT^I9^I1..105^I-
S< EVENT^I9^I106^IBOARD^I20
S< X^I2^I1^IT^I8^I1^II^I12^I1^IO^I13^I1^IV^I14^I1^IU^I15^I1^Im^I2^I2^IH^I6^I2^IO^I7^I2^IC
S< X^I8^I2^IT^I9^I2^IA^I10^I2^IG^I11^I2^IO^I12^I2^IN^I1^I3^IW^I2^I3^II^I3^I3^IN^I4^I3^IC
S< X^I5^I3^IE^I6^I3^IR^I8^I3^IE^I1^I4^IH^I2^I4^IE^I4^I4^IA^I8^I4^IM^I1^I5^II^I2^I5^IF
S< X^I4^I5^IR^I1^I6^IR^I4^I6^IT^I1^I7^IR^I4^I7^IO^I7^I7^IK^I8^I7^IE^I9^I7^IA^I1^I8^IY
S< X^I4^I8^IP^I5^I8^II^I6^I8^IB^I7^I8^IA^I8^I8^IL^I6^I9^IE^I7^I9^IF^I7^I10^IT^I9^I10^IA
S< X^I10^I10^IR^I11^I10^IE^I12^I10^IO^I13^I10^IL^I14^I10^IA^I5^I11^IP^I6^I11^II^I7^I11^IA^I8^I11^IN
S< X^I11^I11^IQ^I4^I12^IV^I5^I12^IA^I6^I12^IN^I7^I12^IN^I8^I12^IE^I9^I12^ID^I11^I12^IU^I8^I13^IR
S< MORE
C> MORE
S< X^I9^I13^IO^I10^I13^IB^I11^I13^II^I12^I13^IN^I13^I13^IG^I1^I14^IO^I2^I14^IX^I4^I14^IS^I5^I14^II
S< X^I6^I14^IZ^I7^I14^IE^I8^I14^ID^I11^I14^ID^I1^I15^IM^I2^I15^IU^I3^I15^IC^I4^I15^IH^I8^I15^IY
S< X^I11^I15^IS^I12^I15^II^I13^I15^IL^I14^I15^ID^I15^I15^IS
S< R^IAGE_TST
S< K^I0^I7
S< K^I1^I7
S< BAG^I0
S< T^I0^I349
S< T^I1^I325
S< W^I1
S< LAST^I0^I9^I10^IH^IAREOLA^I26
S< CLK^I1^I86012^I86400
S< S^IWaiting for another player
S< OK^I106
```

The first page has the two event lines and 7 of the 20 body lines, 475 bytes with the `MORE` line. The body goes on in the second page. A client that sent another request instead of `MORE` would have dropped the rest, and its `n` would still be 0. It asks again, and the server renders the same board again.

The reply to a move is cut in the same way. Ann plays a word, and the first part of her reply ends inside the body.

```
C> MOVE^I9^I@106/BOARD,PLAY^IPLAY^I8^I8^IH^IQUIZ
S< EVENT^I9^I107^IPLAY^I0^I8^I8^IH^IQUIZ^I24
S< EVENT^I9^I108..111^I-
S< EVENT^I9^I112^IBOARD^I20
   (the first 6 body lines)
S< MORE
C> MORE
   (the other 14 body lines)
S< OK^I112
```

Had she sent another request instead of `MORE`, the server would have dropped the rest. The move would still stand, and her `n` would still be 106, so an `EVENTS 9 106 kinds=BOARD,PLAY` would bring the events again.

### 3.12 Reading a table's turns

The turn records are events of the kind `TURN`. Ann reads the turns of table 5 from the start, and then the history of table 7, which ended two days ago and is gone.

```
C> EVENTS^I5^I0^Ikinds=TURN
S< EVENT^I5^I1..9^I-
S< EVENT^I5^I10^ITURN^I0^Iann^I2026-11-30T14:02:11Z^I3
S< MOVE^Isowed pit 3
S< PROG^IParlorNet 2.0 C64
S< MACH^ICommodore 64
S< EVENT^I5^I11..14^I-
S< EVENT^I5^I15^ITURN^I0^Iann^I2026-11-30T14:03:40Z^I1
S< MOVE^Isowed pit 6
S< EVENT^I5^I16..19^I-
S< EVENT^I5^I20^ITURN^I1^Ibob^I2026-11-30T14:03:52Z^I1
S< MOVE^Isowed pit 2
S< EVENT^I5^I21..23^I-
S< EVENT^I5^I24^ITURN^I1^Ibob^I2026-11-30T14:04:30Z^I1
S< MOVE^Isowed pit 5
S< EVENT^I5^I25^I-
S< OK^I25
C> EVENTS^I7^I0^Ikinds=TURN
S< EVENT^I7^I1..11^I-
S< EVENT^I7^I12^ITURN^I0^Idee^I2026-11-28T09:15:02Z^I1
S< MOVE^Iplayed d3
S< EVENT^I7^I13..40^I-
S< EVENT^I7^I41^ITURN^I1^Ieve^I2026-11-28T09:30:19Z^I1
S< MOVE^Iplayed c3
S< OK^I41
```

The first reply is from a live table, so the ranges account for every event. The second reply is from the kept turn records alone, since the table's other events went with it. Each gap is one range, and `OK 41` is the number of the newest turn kept. The `PROG` and `MACH` lines appear only for a reader who may see them.

`FEED` gives the same lines for the latest turns at public tables, newest first.

```
C> FEED^I2
S< EVENT^I12^I87^ITURN^I1^Igus^I2026-11-30T14:30:51Z^I1
S< MOVE^Iplayed g5
S< EVENT^I5^I24^ITURN^I1^Ibob^I2026-11-30T14:04:30Z^I1
S< MOVE^Isowed pit 5
S< OK^I2
```

## 4. What changes in the plugin interface

Probably nothing for `apply` and `view`, and this is what the check of the ten plugins found.

- **`view`** is a pure function of the state, the seat, the rules and the optional `open` flag. The measurement called `view` twice, for every seat, on a sample of the states of whole games of every game and ruleset. The lines were the same each time, and the state was unchanged afterwards. No plugin reads the clock or a random number.
- **`apply`** returns the new state and the events. The core adds the `BOARD` itself. Every event a plugin returns is public today, so none needs a placeholder for a reader. The one event that names tiles is Grid Words' `ADJ`, which comes at the end of a game and names each seat's remaining rack. It is public by then, as the rules of the game give the tiles to the player who goes out.
- **`new`** returns the first state and its events, such as `NEXT 0`. The core adds `START` before them and a `BOARD` after them.
- **`geometry`** is answered only by Grid Words. The core already has a function that gives the static data of any plugin, from `geometry` or from the lines `view` returns in `geometry`. It renders them once when it makes the table, for `RULES`, and stores them with the table. The static data of every game but Grid Words depends on the table's options (the size of a board, the width of the arena), so a client may not use a cached copy for those unless it has seen the same table's `RULES`.
- **`say`** takes the events of a turn. The core keeps `BOARD` and `TURN` out of that list, because they are not events of the game. The `say` text is what the `TURN` record holds as its words.
- **`typed`, `moves`, `result` and `drop`** do not change. A `drop` makes a `BOARD` after its events, as `apply` does.
- **A reserved word.** A plugin's event kinds may not be `RULES`, `BOARD` or `TURN`. A plugin's event that says the turn passed is `NEXT`, not `TURN`. This goes into [plugins.md](../plugins.md).

What the core does to make a `BOARD` after every `apply` and `drop`, and after the events that end a game:

1. Store the plugin's new state with the next event number, as a row of `boards`.
2. For each seat, and for a watcher, render the base lines with `view` and compare them with the last ones. The seats whose lines did not change are the quiet seats, and they are stored with the row.
3. Add the event `BOARD` with the next number.
4. When a reader asks, render the lines for its seat from the newest state, add `BOT`, `CLK`, `S` (with the core's `Game over` override when the server ended the game), and the optional `M`, `CLIENT` and `INTEGRITY` lines, and put the count on the `BOARD` line.
5. Keep the rendered lines for each seat, flags and board number, so a table with 20 watchers renders one body for all of them.

The core keeps the placeholder logic in one function that reads the table's events and returns the lines for one reader: ignored chat, kinds, quiet boards, the window, the range merge and the contiguity. `Table.lines_since` and `Table.shown_after` are replaced by it.

## 5. The games

All ten plugins were measured with whole games to the end, bot against bot with the smart strategy, 12 games for each ruleset and seat count, 8 for the larger rulesets. The sizes are the body of the `BOARD`: the type's lines, a `CLK` line of 19 bytes while the game runs, and the `S` line. The legal-move lines are counted separately. The start is the state after `new`, the middle is the state halfway through the updates, and the end is the final state. The table gives the mean over seats and games. The last column gives the most in any state of any game, and the time to send it at 2400 bit/s, counting 10 bits for each byte, which is 240 bytes a second.

| Game (seats) | Start | Middle | End | Most seen | Time for the most | `M` lines, most |
|---|---|---|---|---|---|---|
| Reversi (2) | 166 | 167 | 153 | 177 | 0.7 s | 108 |
| Backgammon (2) | 166 | 167 | 143 | 194 | 0.8 s | 77 |
| Checkers (2) | 112 | 115 | 129 | 156 | 0.7 s | 206 |
| Five in a Row (2) | 54 | 211 | 366 | 898 | 3.7 s | none |
| Dots and Boxes (2, 4) | 250, 252 | 262, 263 | 246, 253 | 277, 280 | 1.2 s | 540 |
| Dots and Boxes, majority board (2) | 752 | 766 | 748 | 780 | 3.3 s | 2,938 |
| Mancala, Kalah and Oware (2) | 90 | 100 | 85 | 109 | 0.5 s | 30 |
| Naval Combat, classic (2) | 106 | 533 | 606 | 633 | 2.6 s | 1,112 |
| Naval Combat, salvo (2) | 106 | 609 | 666 | 694 | 2.9 s | 1,112 |
| Naval Combat, batnav (2) | 109 | 637 | 794 | 826 | 3.4 s | 1,294 |
| Grid Words (2, 4) | 92, 125 | 510, 568 | 802, 814 | 839, 866 | 3.6 s | none |
| Cannon Fire (2, 8) | 219, 449 | 228, 454 | 213, 433 | 238, 463 | 1.9 s | none |
| Rummy Tile Classic (2, 4) | 162, 163 | 415, 390 | 582, 530 | 660, 609 | 2.8 s | none |

- The largest body of any game in these runs is 898 bytes, Five in a Row on a long game. It takes about 3.7 seconds at 2400 bit/s. The specs give larger worst cases: about 900 bytes for a full 15 by 15 board and 1,580 for a 20 by 20 one in Five in a Row, about 1.9 KB for a full Grid Words board, and under 2,000 bytes for the worst Rummy Tile Classic board. The legal-move lines are separate, and they go only to the player whose turn it is.
- Cannon Fire for eight seats is 460 bytes in these runs, and its spec says about 270. The spec's figure of 20 bytes for each seat is low, and the type spec needs the update when this change lands.
- The `M` lines are the biggest part of a reply only for Dots and Boxes on a fresh board and for Naval Combat while a player places ships.

| Game | `view` is pure | The state holds | Differs by seat | What `apply` says |
|---|---|---|---|---|
| Reversi | yes | the board, the turn | the status line only | `PUT seat sq FLP ...`, `PASS`, `NEXT` |
| Backgammon | yes | the points, the cube, the dice, the seed and the roll count | the status line only | `OPEN`, `ROLL`, `STEPS`, `STEP`, `PASS`, `NEXT`, and the cube's events. The dice are public once rolled. |
| Checkers | yes | the board, the turn, the staged path | the status line only | `STEP`, `JUMP`, `CROWN`, `NEXT` |
| Five in a Row | yes | the board, the history | the status line only | `PUT`, `NEXT` |
| Dots and Boxes | yes | the lines and boxes | the status line only | `LINE`, `NEXT` |
| Mancala | yes | the pits | the status line only | `SOW`, `AGAIN`, `CAP`, `SWEEP`, `NEXT` |
| Naval Combat | yes | both fleets and both shot boards, the seed | the fleet, placed ships and shots at your own grid. Under salvo, each seated player's view also has the other fleet (`OF` lines), because GameMaster works out hits on the Mac. | `READY`, `SHOT ... miss\|hit\|sunk`, `NEXT`. A placement before `READY` makes no event. |
| Grid Words | yes | the board, the bag in order, every rack, the seed | your rack (`R`). With `open`, every rack and the bag. | `PLAY`, `X` (the tiles), `DRAW seat n`, `NEXT`, and `ADJ` with the rest of a rack at the end |
| Cannon Fire | yes | the terrain, the tanks, the wind and the generator's number (`rng`) | the status line only | `FIRE`, `TRJ`, `HIT`, `ZCH`, `DMG`, `FALL`, `DIE`, `N`, `NEXT` |
| Rummy Tile Classic | yes | the pool in order, every rack, the table, the staged turn | your rack (`H`) | `DEAL`, `PUT`, `SET`, `MELD`, `DRAW seat n`, `DONE`, `PASS`, `NEXT`. A staged step is public. |

- Reversi, Checkers, Five in a Row, Dots and Boxes, Mancala and Cannon Fire have no hidden information. Their bodies are the same for every seat, apart from the status line. The state of Backgammon holds the seed and the number of rolls, which would give the next dice, and no view or event names them. The state of Cannon Fire holds `rng`, which gives the next wind, and no view names it.
- No plugin needs a change.
- The `salvo` and `batnav` rulesets of Naval Combat, and the `open` flag of Grid Words, give a seated player more than a view normally holds, on purpose. The salvo rulesets do it for GameMaster's rulebook, and `open` does it for the Networdz program at a table marked `integrity=false`. Both stay as they are.
- A stored state holds what must never reach a reader: the seed, the bag, every rack, every fleet. Only the core and the operator can read the `boards` table and a report's copy.

## 6. What changes where

Sizes are small (a few lines in a few places), medium (a module's request handling) and large (many call sites, or a module whose structure depends on `VUE`).

**The core** (`parlord/`)

| Place | What changes | Size |
|---|---|---|
| `core.py` | `cmd_sin`, `cmd_wat`, `cmd_vue` (removed), `_move`, `unseen`, `cmd_res`, `cmd_see`, `cmd_jon`, `Table`, `Session.cursor`, `Table.lines_since`, the `RULES`, `BOARD` and `TURN` events, quiet seats, `ERROR RANGE`, the report copy. Also every handler named for its request (`cmd_lst` is `cmd_list`, and so on), `SIGNIN` with its three options, `SOURCE` in place of `cmd_src` and `cmd_dia`, `STOP`, the removal of `cmd_note`, `cmd_trn`, `cmd_trm` and the `handoff` of a native call, the terms functions, and the rule that `BADOPT` and `SYNTAX` come from one option reader | large |
| `store.py` | the `boards` table and the `rules` column, the report tables, the `notes` table dropped, the key of a `turns` row, deleting a table's boards | medium |
| `native.py` | the page cut (the part of `MORE` in slow-lines.md) | small |
| `accounts.py`, `auth.py` | the key and the password taken as options of `SIGNIN` (today `AUT key` and the second word of `HELO` reach `PasswordSignIn`), and the check that no secret is logged | medium |
| `agreement.py`, `sitetext.py` | the core's own terms page, hash and address (the section The terms page) | small |
| `replies.py` | the `CLIENT` lines of a body, as they are read today from `VUE C` | small |
| `commands.py` | `VUE` for the clock in `/list` (line 586), `SIN table 0` for the pending invitations (line 1139), the `/note` command | small |
| `bots.py` | a comment about `VUE`, and the names it sends | small |

**The bot**

| Place | What changes | Size |
|---|---|---|
| `bot/play.py` | `View` is built from a `BOARD` body, `view` asks `EVENTS table n kinds=BOARD flags=M`, `wait` is `EVENTS table n kinds=BOARD wait=secs` with its own `n` | medium |
| `bot/service.py` | the `WAT table n 30` that waits for a sit-down gains its own kinds, and the sign-in and other names change | small |
| `bot/games/*.py` | none, except the plugin's event `NEXT` | none |

**The server extensions** (`adapters/`)

| Extension | Uses today | Size |
|---|---|---|
| `telnet.py` | `VUE GMTC`, `VUE` for lists, `SIN n` for the log, the notes | medium |
| `web.py` | `VUE GMT`, `VUE GMTC`, `SIN 0`, `SIN 999999999`, `WATCH`, the notes page | medium |
| `gamemaster.py` | `VUE` in nine places, `VUE G`, `WAT n 20` | large |
| `outland.py` | `VUE M` in many places through `view`, `VUE C`, `VUE GC`, `SIN 0`, `SIN` with a cursor | large |
| `doom.py` | `VUE` with `G` through one `view` helper, `SIN 0`, `SIN` with a cursor | medium |
| `fibs.py`, `ios.py`, `icds.py` | `VUE` through a `view` helper, `SIN 0`, `SIN` with a cursor | medium each |
| `networdz.py` | `VUE O`, `VUE`, `SIN` with a cursor | medium |
| `rscgames.py` | the base class's `VUE` with `VUE_FLAGS`, `SIN` with `seq - 4` at the start, `VUE` in the lobby | medium |
| `netluff.py`, `batnav.py`, `awale.py` | `VUE` with flags, `SIN` with a cursor | small each |
| `nsp_netboxes.py`, `nsphost.py`, `worthy.py` | `VUE`, `SIN` with a cursor | small each |
| `dialin.py` | `SOURCE` in place of `DIA`, a native call as a connection to the public port with a PROXY header that the extension writes, the check of the gateway | medium |
| `declare.py` | `SERVICE` in place of `PRO` and `PRD`, and no `TRM` | small |
| `wsbridge.py` | its lists of request names (`SIGNIN_VERBS`, `EXT_ONLY`), and the sign-in key sent as `key=` | small |
| `common.py`, `games/*.py` | the parsers read `VUE` lines, which are the body lines. They must not expect the `V` line. `common.py` also reads `TRN`, `TRX` and `FEED` lines, which become `EVENT` lines of the kind `TURN`. | small |
| `sitefiles.py` | `terms_hash` moves to the core | small |
| `playserver.py`, `playpush.py` | none, since they relay lines and use `NOTICES` | none |

An extension that still needs a snapshot of the board in the middle of a request replaces `VUE table flags` with `EVENTS table 0 kinds=RULES,BOARD flags=letters`. The reply is one range placeholder and the newest board, so the change in each call site is small, and the work is in the adapters' own loops, which read events and board together today.

**Shipped clients**

| Program | Uses today | Size |
|---|---|---|
| The 8-bit programs (`eric-cgn/parlornet-8bit`): `src/core/table.c`, `net.c` and the files that send the other requests | `VUE`, `SIN` with `ev_seq` and `v_seq`, the retry logic, and every request and reply name | medium. `table.c` gets shorter, since `fetch`, `v_show` and `v_newer` go and the body arrives with the events. `net.c` checks the contiguity, which replaces the check for a missing final line. The new names change the bytes of both files, which the paragraphs after the tables count. |
| The 8-bit test lab (`test/lab/orch.py`, `offers.py`) | `VUE ... TM`, `VUE ... M` | small |
| ParlorNet Play (`eric-cgn/parlornet-opengl`) | none. The core of the program only carries requests and replies, and no table screen exists there yet. | none |
| The GameMaster rulebooks, Eclipse 68k Fix, the Networdz link | none. They reach the core through server extensions. | none |

**Tools, tests and docs**

| Place | Uses | Size |
|---|---|---|
| `tools/pnp_examples.py` and `docs/pnp.md` | 40 request lines for `VUE`, `SIN` and `WAT`, and the recorded sessions of `docs/pnp.md`, which `tests/test_pnp_doc.py` compares | large |
| `docs/protocol.md` | the `VUE`, `SIN`, `WAT`, `MOVE`, `UNDO`, `END` and `RESIGN` rows, Events, Views, Paged replies, the `COMMAND` section, Ignoring, Storage, the `NOTE`, `TRN`, `TRM`, `DIA`, `HELO`, `USER`, `REG`, `AUT` and `CAN` rows, and 22 mentions of the old three in all | large |
| `docs/pnp.md`, `docs/design.md`, `docs/adapters.md`, `docs/bot.md`, `docs/plugins.md`, `docs/modern-client.md`, `docs/games-howto.md`, `docs/security-design.md`, `docs/design/trust.md`, `docs/transports.md`, `docs/design/protocol-declarations.md` | one to three mentions each | small each |
| `docs/types/*.md` | the "full view" size lines, the event lists, `VUE` words in three specs | medium in all |
| `tests/` | 46 modules send `VUE`, `SIN` or `WAT`. The heaviest are `test_gridwords.py` (32), `test_paging.py` (27), `test_join_clients.py` (20), `test_cannonfire.py` (18) and `test_networdz.py` (16). `game_checks.py` has a fake core that answers `VUE` and `SIN`. | large, and mostly mechanical when a test helper gives the body lines of the newest board |

**The names.** Every client, extension, bot, tool, test and document changes the request and reply message types that it sends and reads, because the section Names renames most of them. The change is mechanical, and it goes in with the stage that moves the same place (section 7). The tables above count the places that use `VUE`, `SIN` and `WAT`. The renaming adds the places that use any other name that changes, and `docs/protocol.md` has a row or a line for most of those.

### What the names cost the 8-bit programs

The numbers in this part come from compiling the sources of `eric-cgn/parlornet-8bit` (the `dev` branch at version 2.0.12) with cc65 2.19, in the toolchain image that the project builds with, and reading the link map. The resident program of the C64 ends at `$9405` today, and the overlays begin at `$9420`, so 26 bytes are free. The files that the 8-bit programs read and send are `net.c`, `lobby.c`, `table.c`, `main.c` and `frame.c` for the resident program, and `parlor.c` (sign-in), `newgame.c` and the games for the overlays.

The programs keep the request names that are safe to send again in one packed string, `verbs[]` in `net.c`. When a reply comes back broken, a program sends the first 11 of them again and leaves the others, which change something, to the caller. Each entry has four characters, so the string holds 22 names in 89 bytes. The final names do not fit four characters, since `INVITATIONS` has 11. In the first way below the string holds each name whole, with a space between names, and the code compares whole words. Only the names that the programs send count, which are 19: `PAGE`, `EVENTS`, `LIST`, `GET`, `SERVICES`, `GAMES`, `CHECK` and `INVITATIONS` for the first group, and `MOVE`, `END`, `UNDO`, `RESIGN`, `CHAT`, `NEW`, `JOIN`, `INVITE`, `UNINVITE`, `PREFS` and `COMMAND` for the second. That is 120 bytes, 31 more than today's string.

**First, the names as literals, as the code is written today.**

| Step | Resident bytes | Free after |
|---|---|---|
| Today's code | | 26 |
| The final names in every place (the packed string 31 bytes longer, the name matching 18 bytes longer, other strings 64 bytes longer) | +113 | -87 |
| The `VUE` retry logic goes (the check in `fetch` for events that came before the board, the read of those events, the second request for the board, `v_show` and `v_newer`) | -87 | 0 |
| The guess of how far back to read chat (`ev_seq = v_seq > 16 ? v_seq - 16 : 0`) goes, since the flag `L` replaces it | -24 | 24 |

The net is 2 bytes more than today, which leaves 24 of the 26 free bytes. The count leaves out the rest of the new work in `table.c` and `net.c`, which reads the `BOARD` body in place of the reply to `VUE` and checks the numbers for gaps, and the one comparison in the serial code that tests the first letter of a final line (`C` for `CNT`, which is `M` for `MORE`). An earlier estimate of this note, made without compiling, gave about 31 bytes more and so a shortfall. The compiled figure replaces it.

**Second, one packed table of strings with a constant for each.** Every string of the client code goes through a constant and never stands as a literal in the code. That means the request and reply message types and also the screen text, the labels, the help text that the code holds and the errors. The constant is the string's offset from the start of the table. A table of 255 bytes or less is reached with one-byte constants, and a larger one needs 16-bit constants. A small script run by `tools/build.sh` writes the table and the constants into a header from one list, so the strings and the offsets cannot drift apart. The first measurements are for the protocol names alone, which show what a constant does to the code. The measurement for every string follows them. The protocol names have 40 request sites (22 in the resident files and 18 in the overlays), about 30 reply tags compared with literals in the resident files and about 100 more in the overlays (`parlor.c`, and the games' body lines and event kinds), all as `q_set`, `q_add`, `is` and `strncmp` calls. Their literals take 251 bytes in the resident files, with the 89 bytes of `verbs[]` besides, and 488 bytes in the overlays.

What a constant does to the code, measured:

- Every request site loads one byte in place of the two bytes of an address, and every `is` and `strncmp` site loses its address and its length. In all, the call sites and the matching code of the resident files shrink by 279 bytes. This includes `verbs[]` and `verb()` in `net.c`, which the table replaces: a request's offset says which group of requests it is in, so the code no longer matches the text.
- The literals leave the resident files, which saves 329 bytes with `verbs[]`.
- The helpers that turn an offset into a pointer (`q_setp`, `q_addp`, `is_p`, `starts` and `ps`) cost 179 bytes. A helper written in assembly would cost less, and this is not measured.
- The table itself costs its size.

The table size is the question. With the final names, the strings that the resident files use fill 313 bytes in one table, which is over the 255 that one byte can reach. Two tables, one for the request names and one for the reply tags, are 143 and 180 bytes, so each is reached by one byte. The sign-in and new-game strings are in overlays, and the table has to be resident, so they move into the resident program when they join the table. The games' own body tags and event kinds are 99 strings in the overlays that would add about 300 bytes more. These are the results, all measured, with the retry logic and the chat guess gone for the final names.

| Which strings are in the tables | Names | Table bytes | Resident bytes | Free after |
|---|---|---|---|---|
| The resident files only, one table, one-byte constants | today's | 251 | -178 | 204 |
| The resident files only, one table, two-byte constants | final | 313 | -104 | 130 |
| The resident files only, two tables, one-byte constants | today's | 104 and 155 | -170 | 196 |
| The resident files only, two tables, one-byte constants | final | 143 and 180 | -217 | 243 |
| Also the sign-in and new-game strings, two tables | today's | 188 and 235 | -6 | 32 |
| Also the sign-in and new-game strings, two tables | final | 252 and 271 | -17 | 43 |
| Every string of every file, one table, two-byte constants | today's | 644 | +337 | does not fit |
| Every string of every file, one table, two-byte constants | final | 752 | +334 | does not fit |

The sixth row has a reply table of 271 bytes, which is 16 over what one byte reaches, so it needs those 16 bytes cut or moved. The table of the last two rows is over 255 in every form, and two-byte constants lose the saving at the call sites, since an address and a two-byte offset are the same size. The overlays shrink as well: the sign-in overlay by about 440 bytes and the new-game overlay by about 35 when their strings join the tables, and every game overlay by 20 to 140 bytes when the game's tags are in the table. Only the biggest overlay counts against the memory they share.

For the protocol names alone, one-byte constants work when the tables hold the request names and the reply tags of the resident files. With the final names and two tables of the resident strings, the resident program has 243 bytes free instead of 26. With two-byte constants the same table saves a third as much, since an address and a two-byte offset are the same size at a call site.

**Every string of the client.** The scheme as stated covers every string, and that is a different size. The C64 program holds 740 string literals in its C files, 9,036 bytes, counted from the compiler's output at version 2.0.12: 190 strings and 1,819 bytes in the resident files, and 550 strings and 7,217 bytes in the overlays (the sign-in screen 1,037, the tutorial 1,024, backgammon 798, the setup screen 774, Grid Words 629, Rummy Tile 525, and the rest). One table that holds each string once is 637 strings and 8,270 bytes, since 103 strings repeat across files. That is far over 255, so the constants are 16-bit, and a 16-bit constant takes as many bytes at a call site as the address it replaces, so the call sites save nothing. Each use of a string in a function that takes a pointer gains the call that turns the offset into a pointer, 3 bytes. The help texts are not in the count. They are 12 files of 9,781 bytes that the program reads from the disk a screen at a time, and it never holds them in memory.

The table has to be resident, since every overlay reads it. The estimate for the resident program is the table (8,270 bytes), less the resident strings that leave the files (1,819), plus about 3 bytes for each of about 190 uses and the helper (about 200 bytes), which is about 7,000 bytes more than today, against 26 free. This is an estimate and not a compiled figure, since it needs every call site of the client changed. The estimate does not fit by a wide margin. The overlays shrink by the 7,217 bytes of their strings less 3 bytes for each use, but only the largest overlay counts against the memory they share. A table that lives outside the resident program, such as an overlay of its own that is loaded when a screen needs a string, trades the memory for disk loads, and a table in the RAM under the I/O at `$D000` is a use of memory that the layout below shows to be spoken for.

So the C64 does not fit with this scheme as stated, and the memory layout of the whole C64 program has to be reviewed before any change is chosen. The layout, from `src/c64/c64.h`, `src/c64/parlor.cfg` and the link map of version 2.0.12, so that the review can start:

| Range | What it holds | Bytes |
|---|---|---|
| `$0002-$008F` | zero page, cc65's and the program's | 142 |
| `$0400-$05FF` | the serial line's receive and send rings | 512 |
| `$0600-$07FF` | cc65's C stack | 512 |
| `$0800-$0CFF` | the reply buffer (`REPLY`, 1,024) and `LOWBSS` (256) | 1,280 |
| `$0D00-$332D` | `STARTUP`, `ONCE` and `CODE`, the program that starts it and runs the start screen, the settings and the console | 9,774 |
| `$332E-$37C3` | `RODATA` | 1,174 |
| `$37C4-$38F1` | `DATA` | 302 |
| `$38F2-$45B6` | `BSS`, the zeroed data | 3,269 |
| `$45B7-$8D52` | `PCODE`, the lobby, the table and the net code, which `tools/c64_disk.py` cuts into the file `PN.PARLOR` that is loaded before the first sign-in | 18,332 |
| `$8D53-$9405` | `PRODATA`, their read-only data. The resident program ends here, 26 bytes below `$9420`. | 1,715 |
| `$9420-$BFFF` | one overlay at a time (the sign-in, a game, the setup screen, the start screen, the title screen, the new-game screen, the tutorial, the help) | 11,232 |
| `$C000-$C7FF` | the character set and the same set inverted (`PN.CHARS`) | 2,048 |
| `$C400-$CBE7` | while the bitmap shows: a table's moves and chat or the lobby's lists, then `GRBSS`, over the inverted characters and the text screen | 1,504 |
| `$C800-$CFFF` | the text screen, and the colors of the bitmap's cells | 2,048 |
| `$D000-$DFFF` | the I/O. The RAM under it holds the sprites' shapes. | 4,096 |
| `$E000-$FF3F` | the bitmap, under the KERNAL ROM | 8,000 |
| `$FFFA-$FFFF` | the 6502 vectors | 6 |

The ranges `$C000-$C7FF`, `$C400-$CBE7` and `$C800-$CFFF` overlap, as `c64.h` says: the program uses them at different times. The 8-bit repository's own backlog already notes two ideas for room: making the lobby an overlay of its own, which would free about 6 KB at the cost of a disk load each time a player goes back to the lobby, and using the part of the RAM under the I/O that holds only sprite shapes. The Apple IIe and IIgs programs have their own layouts and are not measured here.

## 7. The plan: preparation, then one cutover

The change goes in as one coordinated cutover and not as a series of changes to `dev`. The standing rule is that no code keeps an old name, an alias or a reminder beside the new one, and nothing reads an old format. The server, the web and Play, every adapter, the bot, the 8-bit programs and the GameMaster rulebooks are prepared together and deployed together, when nobody is online. No one outside the project has downloaded a client, so no compatibility concern exists.

The work happens on an integration branch named `protocol`, in each repository that needs one: this repository, the repository of the 8-bit programs, and the repositories of the GameMaster rulebooks and of Play if a check finds that they read or send a message type (the earlier check found none for either, since the rulebooks reach the core through the `gamemaster` extension and Play has no table screen). The branch is not merged into `dev` until every gate below is met, so the release train cannot ship a half-finished change. A change that is not part of the cutover goes to `dev` as usual, and `protocol` takes it in by a merge.

**Stages of preparation on `protocol`.** Each stage has a gate, and the next stage starts when the gate is met. Stages that touch different places can run side by side after stage 1.

| Stage | Work | Gate |
|---|---|---|
| 1. The core, the plugins and the bot | The new line format (TAB separated fields) and the new name of every message type and event kind in both notes. The event model: the `boards` table, `RULES`, `BOARD`, `TURN` and `NEXT`, the reply builder, kinds, flags, `L`, quiet seats, `ERROR RANGE`, the read word of `MOVE`, the report copy. `SIGNIN` with `caps=`, `key=` and `password=`, `REGISTER`, `SOURCE`, the core's own terms page, the password limit of 28 characters, the end of the notes, and the schema made fresh (below). The ten plugins give their lines as arrays. The bot reads boards through the new form. | The core's tests moved to the new form. Unit tests of numbering, contiguity, merging and the window. A test for every game that the body of every `BOARD`, for every seat and a watcher, equals the lines of `VUE` of the same moment, taken on the last commit before the branch. A test for every game with hidden information (Grid Words, Rummy Tile Classic, Naval Combat) that no reply to another seat or to a watcher holds a string of a rack or a fleet. Tests of the line rules (a stray TAB, too few and too many fields, an empty field, `BADOPT`), of the conversion of external text, and that no log, reply or stored record holds a key or a password. Restart, ignoring, paging and report tests, and a test of the turn records after a table is gone. The bot plays whole games of all ten games through the new form. |
| 2. Docs and recorded sessions | `protocol.md`, `plugins.md`, the type specs, `pnp_examples.py` and `pnp.md`. | `test_pnp_doc`, `test_docs_site`, `test_html32`. |
| 3. Telnet, the web and Play | The two reference renderers read boards through a shared reader class in `adapters/common.py`, and the Play and WebSocket relays take the new names. | The telnet, web and Play tests, moved to the new form. |
| 4. The game-network extensions | `ios`, `fibs`, `icds`, `netluff`, `worthy`, `awale`, `batnav`, `doom`, `rscgames`, `nsp_netboxes`, `nsphost`, then `networdz`, `outland` and `gamemaster`, and `dialin`. They go in groups of one to three, and each group moves its tests with it. | Each extension's own test module, and whole games through each extension. |
| 5. The 8-bit programs | `table.c`, `net.c` and every other file that sends or reads a message type, with their help texts and the test lab. | The lab on the emulators against the server of stage 1. The size of the C64 resident program is within its limit (section 6), or the review of the memory layout that section 6 asks for is done. |
| 6. The whole on one rig | Everything together on `protocol`: the full test suite, the matrices, the lab runs of the 8-bit programs, the real clients through each adapter, and a rehearsal of the cutover on a scratch machine with an empty database. | Every test passes, the rehearsal starts the server from an empty database, and every adapter and program signs in and plays a game. |

**The cutover.** One procedure, run when nobody is online.

1. Check that nobody is online, and announce the time before it.
2. Stop the server and every extension.
3. Wipe the database: accounts, scores, tables, reports, keys, settings entered in the admin menus and everything else. A backup that the operator's own tooling takes before an install may stay as a safety net. It is never a source for a migration, and nothing in the server reads it.
4. Install the new image and publish the new 8-bit programs and the other clients.
5. Start the server. It creates the schema, once, in an empty file. The first sign-in to the admin menus sets the admin password again, as on any new server, and the operator enters the settings again.
6. Check by hand that a sign-in, a table and a move work on the public port and through the web.

The release follows the usual flow in each repository: `protocol` merges into `dev`, and `dev` merges into `main` with a new version, all at the same time, so the one release holds everything.

**What the fresh start deletes.** Because the database is created empty and nothing old is read, this code can go.

- `parlord/store.py`: `MIGRATE_COLUMNS` and `Store.migrate`, the check `old_format` and the function `set_aside` with the message that `Store.__init__` prints (and the attribute it sets), `first_met` and `Store.fill_met`, which fills the `met` table from older data, and every `IF NOT EXISTS` and `ADD COLUMN`. The schema is one set of plain `CREATE TABLE` statements, run once, with the columns that `MIGRATE_COLUMNS` added (`events.who`, `client` and `machine`, `tables.clients`, `sessions.devkey`, `players.agreed_at`, `agreed_hash` and `muted`, `email_log.inviter`) written into them, the `turns` table keyed by the number of the `TURN` event, the `boards` table and the `rules` column. The `notes` table is not in it.
- `parlord/accounts.py`: nothing. It reads what the new schema holds, and it has no code for an older format.
- `parlord/auth.py`: the distinction between `NEW_NAME_RE` and `NAME_RE`, which exists because names from before the rule keep working, so one rule for every name remains, and the `temp` column's absence that `old_format` tests for (the sign-up mailed a password before that column existed).
- `parlord/core.py`: the fallbacks in `load_state` for columns that an older database lacks (`d["vis"] or "public"`, `d["owner"] or ""`, `d.get("clients") or {}` and `d.get("gone")`), the code in the old handlers that this note removes anyway (`Session.cursor`, `DIA NATIVE`, `TRM`, `NOTE`, `TRN`, and the old reply of `END` without a read word), and `PW_MAX` at 64.
- The settings: nothing is renamed, so no setting needs an alias. The settings that were entered in the admin menus are lost with the database, and the operator enters them again. Settings that come from a file or the environment stay.
- The tests of these: `test_an_earlier_format_is_set_aside` in `tests/test_auth.py`, the migration test in `tests/test_stay_signed_in.py`, the `set_aside` checks in `tests/test_agreement.py`, and `tests/test_table_notes.py`.

This also settles three designs. The `turns` table is made as part of the first schema, with each row's `seq` the number of its `TURN` event, and it needs no step for older rows. The `TURN` events live as long as the rows of `turns` (section 2.12) from the first table on. `agreed_hash` is a column of `players` from the start, filled with the hash that the core computes from its own copy of the terms page.

**The version.** The opening line stays `PARLORNET/1`. Releases so far are alpha, and the protocol may change until a release is announced as stable, so this is allowed.

## 8. Open questions and risks

**Open questions.**

- **`RULES` is a request and the first event of a table.** `RULES type rules` returns a ruleset's static data without a table, and the table's first event, `RULES`, holds the same lines. They are the same data under one name. A reader may prefer two names. Recommendation: keep one.
- **The plugin's `TURN seat` event.** The agreed list gives the name `TURN` to the record of a turn. All ten plugins return a `TURN seat` event today, and the notices and the clock use it. One name cannot mean both, so this note calls the plugin's event `NEXT seat`. Recommendation: accept `NEXT`, or choose another word. It touches the ten plugins, `docs/plugins.md`, the bot, the notices and the tests.
- **`SOURCE` has one address and a dial-in call has two.** The core must check the gateway's address against `dialin.gateways`, and the limits count the caller's address. This note adds the option `gateway=`. A related question is whether a `SOURCE` line with `kind=dialin` and no `up=` is a check only, as `DIA addr` is today, and how the dial-in extension checks a gateway for a call that goes native, which the core no longer sees. Recommendation: the check form, asked on a connection of the extension channel before the call is passed on.
- **`SERVICES` has more than `SERVICE` lines today.** `PRL` also gives `DOC` (the docs site), `TRM` (the terms page's address) and `AGR` (the agreement question), and the final list has no reply message type for them. Recommendation: a `SERVICE` line with a reserved key for each, or one more reply type. The terms address is needed by clients that link to the page.
- **A `SERVICE` line does not fit with a description.** A key of 12, a port, a name of 48 and a description of 56 are over 78 characters, which is why `PRO` and `PRD` are two requests. Recommendation: keep the name and the description in one line only when they fit, and otherwise leave the description out, or give the description a request of its own.
- **`HELO` is gone.** A client that does not know whether a name is taken sends `SIGNIN` and then `REGISTER` after `ERROR NOPLAYER`. The 8-bit programs send `HELO` when the server's sign-in is `none`, so they send one more message there.
- **The longest line.** The core lets a text of 80 characters through, and the protocol says 80 bytes with the ending, which is 78 characters of text. Recommendation: tighten the check to 78 on both listeners.
- **A key or a password under sign-in `none`.** Ignore it (recommended) or refuse it with `ERROR NOAUTH`.
- **`REGISTER` with `password=` and `email=`.** They could work like the options of `SIGNIN`, so a sign-up that asks for one or two answers takes one request. Sign-up methods ask a confirmation first and more than one question, so the saving is small, and `REGISTER` takes `caps=` only for now.
- **`EVENTS` with options or with positional fields.** Recommendation: the options (the section Writing a line).

**Risks.**

**Placeholders for an ignored player's chat show that a line exists.** The reader learns that someone said something at that moment, not who or what. The placeholder merges with any neighbors that are also skipped, so a reader whose kinds are narrow sees one range for a whole run of moves and chat, and cannot tell chat from the rest. Recommendation: accept the cost. Without a placeholder, the numbers would skip and a lost line could not be told from an ignored one, which is the problem this change solves. A reader who wants to see no trace at all can ask for kinds that leave `CHAT` out.

**Storage for each game.** The table in section 2.10 shows 6 KB to 300 KB a game, and about 26 MB for 400 tables of a typical mix, 120 MB at the worst. Recommendation: store the states uncompressed first, since a table's rows are written once and read only for reports, and add zlib when the database file's size matters. Staged games dominate: Backgammon has 198 updates a game and 48 turns, Checkers 411 and 204, Rummy Tile Classic 189 and 128.

**A report copies the table.** A report of a long Rummy Tile Classic game holds about 300 KB, and a player may send 10 an hour. Recommendation: copy once for each table, share it between reports, and let a later report add only what is new. The report's retention is `reports.keep_days`, which is 90 days by default.

**The cost of rendering a body for each reader.** Each `view` call took less than 60 microseconds in these games (Reversi 2, Grid Words 31, Rummy Tile Classic 34, Naval Combat 50), measured in the process, and the plugin host adds one JSON line each way. A `BOARD` is rendered for each seat, and a watcher's body is the same for all watchers, so 20 watchers cost one render and a table of four players with 20 watchers costs five. Today each of them sends `VUE` after each event. Recommendation: cache the rendered lines for each seat and flag set until the next board is made, and render the quiet-seat comparison once at creation.

**Leaks through timing and placeholders.** An event that changes only hidden information would let a reader see that something happened. The one case in the ten games is Naval Combat's placement, which makes no event and changes only the placing player's own lines. The quiet-seat rule makes the opponent's `BOARD` a placeholder, and a waiting `EVENTS` does not wake for it. Every other plugin event is public today, and the plugin rules ask that it stay so. Two cases are given out on purpose and are marked: the salvo ruleset's `OF` lines, and `+O` at a table marked `integrity=false`. Recommendation: keep the quiet-seat rule, and add a test that runs every game and checks that for each move the opponent's replies hold no byte that differs only by hidden state.

**A client that asks only for `CHAT`.** It sees chat lines and placeholders, never a board. A console that only shows chat can use it, and it learns the numbers of other events without their contents, which every reader of a public table may know anyway. Recommendation: allow it. A client that later wants the board asks from `n = 0`.

**Undo and staged turns.** `UNDO` and each step of a staged turn go through `apply` and make a board update, so a staged turn makes several. The opponent already sees the steps as events, and a view during a staged turn shows the staged board, so a board after each step is no new disclosure. Recommendation: make a `BOARD` after every step, undo included, because the reader's body must match the events it read, and let a client that does not animate ignore the ones between. The storage cost is the factor in the table above, up to four for Backgammon. A later change may store only the states at the end of turns, if the space matters.

**Turn clocks (`CLK`).** The line is worked out when the reply is made, and the client counts down by itself. The clock restarts only at a `NEXT` event, and a `BOARD` follows it, so the client's count never goes out of step without an event. A table that is loaded after a restart keeps its stored deadline. Recommendation: keep `CLK` in the body, and add a test that the body's `CLK` after a restart is the stored deadline's remainder.

**Chat modes.** In `preset` mode the `CHAT` event holds the phrase's text, and in `off` mode no `CHAT` is made, so placeholders appear only for ignoring. A muted player's line is refused, and no event is made. Recommendation: no change.

**The window and the marker rule.** The window flag `L` and the rule that merges runs of `BOARD` events are additions to the model. Without them, a client that enters a long game with `n = 0` receives a marker for every board of the game, which at 2400 bit/s is about a second for 60 moves, and a client that asks for `BOARD` alone gets markers that mean nothing. Recommendation: keep both.

**Caching the static data.** The static data of Reversi, Five in a Row, Dots and Boxes, Cannon Fire and others depends on the table's options. Only Grid Words has geometry that is the same for every table of a ruleset, and it is also the only large one (676 bytes). Recommendation: a client asks for `RULES` at every table, except a Grid Words client, which may keep the static data by ruleset.

**What `MOVE` returns when the move is refused.** The reply is `ERROR ILLEGAL reason` with no events, and the client's `n` does not move. Recommendation: no change.

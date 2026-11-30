# Design note: table events and board updates (proposal, not built)

This is a proposal. Nothing here is in use yet, and [protocol.md](../protocol.md) still describes what the server does today. The opening line stays `PARLORNET/1`. Releases so far are alpha releases, and the protocol may change until a release is announced as stable, so this change does not need a new version number.

## Summary

Today a table has two ways to learn what happened. `SIN` and `WAT` bring numbered events, and `VUE` brings the whole board. The server also remembers, for each connection, which events that connection has read. (`SIN`, `WAT` and `VUE` are the names of these requests today. The section Names, below, gives the new name of every request and reply.) A client that loses a reply loses events with it, and a client that asks for the board while a move is being made can see the board and the events out of step.

The proposal changes four things.

1. Every event of a table has the next number, and no number is skipped. An event the reader may not see arrives as a placeholder, `EVENT 12 14 -`, and a run of them as one range, `EVENT 12 3..9 -`. A gap in the numbers then always means a lost line.
2. A board update becomes an event, `BOARD`. It carries the whole board as the reader sees it, in the lines that `VUE` gives today. Only the newest `BOARD` of a reply carries its lines.
3. The client keeps its own place. `EVENTS table n [kinds]` takes the number of the last event the client has and the kinds it wants, with `wait=secs` when the client wants to wait for the next event, and the reply ends with `OK seq`, the number to ask from next. The server keeps no per-connection cursor.
4. `VUE` goes away, and `SIN` and `WAT` become the one request `EVENTS`. The static geometry becomes the table's first event, `GEO`, and the reply to a move carries the events after the client's number, including the new `BOARD`.

The server stores one full state for every board update, with every rack and the bag, on disk in a table of its own. It renders each reader's lines at delivery with the plugin's `view`, so the plugin interface does not change. A game's whole state takes between 6 KB and 300 KB on disk, and 400 tables take about 26 MB when the games are mixed and about 120 MB at the worst.

[slow-lines.md](slow-lines.md) is the companion note. It covers the lobby on slow lines, one way to continue a long reply, and cancelling a request that waits.

## Names

This change also gives every request and reply a readable name, and every example in this note uses the new names. The renaming is part of the same break as the table events change, so the protocol breaks once and not twice. The opening line stays `PARLORNET/1`. Section 7 puts the names into the stages of the plan: a request under an old name is in the old form and gets the old reply, until stage 6 removes the old names.

The names fall into three groups. A request message type is the first word of a line that the client sends. A reply message type is the first word of a line that the server sends back. An event kind is the first word of the text of an `EVENT` line. Many of them are nouns, such as `EVENT`, `TABLE`, `PLAYER` and `INFO`, so this note calls them message types. A name that is the same in both columns of a table does not change.

Longer names make lines longer. `EVENT` has 2 bytes more than `EVT`, `TABLE` has 2 more than `TAB`, `PLAYER` has 3 more than `PLR` and `ERROR` has 2 more than `ERR`. A body line has no such name, so a `BOARD` grows only in its first line. [slow-lines.md](slow-lines.md) counts what this adds to the lobby, and section 6 counts what it costs the 8-bit programs.

### Request message types

| Today | New | What it does |
|---|---|---|
| `HELO name` | `HELLO name` | Sign in, or sign up when the name is free. |
| `USER name` | `SIGNIN name` | Sign in only. |
| `REG name` | `REGISTER name` | Sign up only. |
| `AUT field value` | `ANSWER field value` | Answer a question that the server asked with `ASK`. |
| `SES sid` | `SESSION sid` | Resume a session (extension channel). |
| `CAN kinds` | `CAPS kinds` | List the step kinds that this client can show. |
| `SRC address` | `SOURCE address` | Give the real client address, for the limits (extension channel). |
| `CLI PROG/MACH text` | `IDENTIFY PROGRAM/MACHINE text` | Say what program and what machine the client is. |
| `DIA ...` | `DIALIN ...` | Tell the core what a dial-in call is, or hand the call to the native protocol. The part on `DIALIN` below explains it. |
| `OUT [all]` | `SIGNOUT [all]` | End this session, or every session. |
| `PWD` | `PASSWORD` | Change the password. |
| `KEY NEW/LST/DEL` | `KEY NEW/LIST/DELETE` | Make, list or delete the sign-in keys that keep a player signed in. |
| `BYE` | `BYE` | Close the connection. |
| `MOTD` | `MOTD` | Get the message of the day. |
| `TXT name` | `TEXT name` | Get a named text, `motd` or `terms`. |
| `GAM` | `GAMES` | List the games that this server hosts. |
| `GEO type rules` | `GEOMETRY type rules` | Get the static geometry of a ruleset. |
| `PRL` | `PROTOCOLS` | List the protocols that this server speaks. |
| `TIM` | `TIME` | Get the time signed in, the server's time and the time left. |
| `TOP [n] [game=]` | `TOP [n] [game=]` | Get the leaderboard. |
| `LST [words]` | `LIST [words]` | List the tables that are open or playing. |
| `IVL` | `INVITATIONS` | List the player's invitations. |
| `WHO` | `WHO` | List the players who are online. |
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
| `SIN table n` and `WAT table n secs` | `EVENTS table n [kinds] [wait=secs]` | Get the events after `n`, and wait for one when `wait` is given. A `BOARD` event carries the board. `EVENTS` takes the same kinds and flags as the read word of `MOVE` (section 2.2). It replaces `SIN` and `WAT`. |
| `VUE table` | none | This request is gone, and the `BOARD` event replaces it. |
| `CHT table text` | `CHAT table text` | Say something at a table. |
| `CHL` | `CHATMODE` | Get the chat mode and the preset phrases. |
| `CHC text` | `CHATCHECK text` | Ask whether the player may say this (extension channel). |
| `NOTE table [text]` | `NOTE table [text]` | List the notes of a table, or add one. |
| `TRN table [n]` | `TURNS table [n]` | Get the turns played at a table. |
| `FEED [n]` | `FEED [n]` | Get the latest turns at public tables. |
| `PFL [name]` | `PROFILE [name]` | Get a player's profile. |
| `PRF GET/SET/DEL/LST` | `PREFS GET/SET/DELETE/LIST` | Keep small data for the player. |
| `PRV [SET]` | `PRIVACY [SET]` | Get or set the player's privacy options. |
| `IGN ADD/DEL/LST` | `IGNORE ADD/DELETE/LIST` | Add to, delete from or list the players that this player ignores. |
| `RPT table [name] [text]` | `REPORT table [name] [text]` | Report a player or a problem. |
| `RPM text` | `REPORTTEXT text` | Give more reason text for the next `REPORT`. |
| `CMD [table] [YES] /line` | `COMMAND [table] [YES] /line` | Run a slash command line. |
| `ACT` | `ACTIVITY` | Tell the server that the player did something. |
| `PAG bytes` | `PAGE bytes` | Set the page size of replies (public port). |
| `CNT` | `MORE` | Ask for the next part of a cut reply. `CNT` is retired. |
| none | `STP` | Cancel what is outstanding. The name is still open (slow-lines.md, section 11). |
| `NFY [n [secs]]` | `NOTICES [n [secs]]` | Get the notices for players who are away from tables (extension channel). |
| `PRO key port name` | `SERVES key port name` | Say that this connection serves a protocol on a port (extension channel). |
| `PRD key text` | `DESCRIBE key text` | Give a one-line description of a protocol that is served. |
| `TRM [hash]` | `TERMS [hash]` | Say that this connection serves the terms page. |
| `TDL`, `TDS`, `TDD table ...` | `TABLEDATA LIST/SET/DELETE table ...` | Keep data with a table (extension channel). |
| `INT table false text` | `INTEGRITY table false text` | Mark a table as keeping no integrity. |
| `ANL ...` | `ANALYTICS ...` | Send analytics events (extension channel). |

The header of the PROXY protocol is not a request, and its `LOCAL` and `PROXY` commands do not change.

### Reply message types

| Today | New | What it does |
|---|---|---|
| `OK` | `OK` | It says that the request worked. It is the final line of a reply. |
| `ERR code text` | `ERROR code text` | It says that the request failed. It is the final line. |
| `ASK field label` | `ASK field label` | It asks a question. It is the final line during sign-in. |
| `INF text` | `INFO text` | It gives text to show to the player. |
| `CNT`, and `MORE n` of `LST` | `MORE [n]` | It says that the reply is cut short here, and how many items are left when the server knows. |
| `EVT table seq kind` | `EVENT table seq kind` | It gives one event of a table, or a placeholder (`-`). |
| `TAB ...` | `TABLE ...` | It gives one table of a list. |
| `IVT ...` | `INVITATION ...` | It gives one invitation of a list. |
| `PLR name idle=secs` | `PLAYER name idle=secs` | It gives one player who is online. |
| `GAM ...` | `GAME ...` | It gives one game that the server hosts. |
| `TRN ...` | `TURN ...` | It gives one turn that was played. |
| `TOP ...` | `RANK ...` | It gives one row of the leaderboard. |
| `KEY n ...` | `KEY n ...` | It gives one sign-in key. |
| `PRF key value` | `PREF key value` | It gives one preference. |
| `PRV option on/off` | `PRIVACY option on/off` | It gives one privacy option. |
| `CHL MODE`, `CHL n text` | `CHATMODE MODE`, `CHATMODE n text` | It gives the chat mode, and the preset phrases. |
| `NOTE date name text` | `NOTE date name text` | It gives one note of a table. |
| `NFY seq kind ...` | `NOTICE seq kind ...` | It gives one notice. |
| `NFX CLIENT text` | `NOTICEDETAIL CLIENT text` | It gives the detail line after a notice that a player joined. |
| `TDL key value` | `TABLEDATA key value` | It gives one data key of a table. |
| `TXT text` | `TEXT text` | It gives one line of a named text. |
| `MOTD text` | `MOTD text` | It gives one line of the message of the day. |
| `TIM secs now left=...` | `TIME secs now left=...` | It gives the time line. |
| `DLG line` | `DIALOG line` | It gives a dialog that the client shows. |
| `CLIENT seat text` | `CLIENT seat text` | It says what a seated player plays with. |
| `V type/ver seq` | none | This line is gone. The `BOARD` event carries what it said (section 2.4). |
| none | `TAG n` | It gives the tag of a list reply (slow-lines.md). |
| none | `OK =` | It says that nothing changed since the client's tag (slow-lines.md). |

A `BOARD` body also has the lines that the plugin's `view` makes, and the core's own lines `BOT`, `CLK`, `S`, `M` and `CLIENT`. They keep their names. The line `INT false text` takes the name of the event kind, so it is `INTEGRITY false text`.

### Event kinds

| Today | New | What it says |
|---|---|---|
| `JOIN` | `JOIN` | A player sat down. |
| `CLIENT` | `CLIENT` | A seated player's program or machine is known. |
| `LEAVE` | `LEAVE` | A player stood up. |
| `START` | `START` | The game began. |
| `TURN` | `TURN` | The turn passed to a seat. |
| `END` | `END` | The game ended, with its result. |
| `CHT` | `CHAT` | A player said something. |
| `INVITE` | `INVITE` | A player was invited. |
| `UNINVITE` | `UNINVITE` | An invitation was withdrawn or declined. |
| `GONE` | `GONE` | A player resigned or ran out of time. |
| `INT` | `INTEGRITY` | The table keeps no integrity. |
| `GEO` | `GEO` | It holds the static geometry, and it is the first event of a table. |
| `BOARD` | `BOARD` | It holds the full state of the board as the reader sees it. |
| the type's kinds | the type's kinds, such as `MOVE`, `PUT` and `SOW` | A game's plugin defines these as the deltas of a move. |
| `-` and `a..b -` | `-` and `a..b -` | These stand for events that the reader may not see. |

Section 2.6 says which part of the server makes each kind.

### Two names changed to avoid a clash

- `CLI` is now `IDENTIFY`. The reply message type and the event kind `CLIENT` are a different thing, and `CLI` and `CLIENT` looked alike.
- `PRO` is now `SERVES`. It looked like `PRL`, which is now `PROTOCOLS`, and a reader took one for the other.

### `DIALIN`

`DIALIN` (today `DIA`) is not a command for players. Only the dial-in extension sends it, on the extension channel, to the core before `HELLO`. Any other connection gets `ERROR NOTFRONTEND`.

A dial-in gateway answers a call from a modem and connects it to the dial-in extension, on port 6521, with a PROXY header. The header holds the caller ID, the number that was dialed, the modulation, the rate and the seconds that the call had already been up. The extension sends this to the core with `DIALIN`, so that the core knows what the call is. The core then puts the call in the dial-in class, with its time allowance. The forms are these.

- `DIALIN addr` asks whether `addr` is a gateway that the operator listed.
- `DIALIN addr prior` says that this connection carries a call from the gateway at `addr`, which has been up for `prior` seconds.
- `DIALIN caller text`, `DIALIN dialed text`, `DIALIN modulation text` and `DIALIN rate text` give the call's details.
- `DIALIN NATIVE addr` hands the call over to the native protocol. From then on the connection is a public-port connection from `addr`, and the extension passes on every byte that the caller sent.

[protocol.md](../protocol.md#dial-in-gateways-proxy) describes the header and the window on the dial-in port, under the name `DIA`.

## 1. The problem today

**The server keeps a cursor for each connection.** `Session.cursor` in `parlord/core.py` holds, for each table, the number of the last event the connection was sent. `SIN table` and `WAT table` with no number start from it, and every `MOVE`, `UNDO`, `END` and `RESIGN` reply carries the events after it. The server moves the cursor when it makes a reply, not when the client has read the reply. A reply that is lost on the line, or dropped on purpose, takes its events with it, and the client cannot tell. `VUE` moves the cursor too, to the table's newest event, so a client that asks for the board skips every event it had not yet read. `WATCH` does the same. [Paged replies](../protocol.md#paged-replies-pag-cnt) already say that "the events of a reply count as read when the reply is made."

**The 8-bit client works around the cursor.** Its own comment in `src/core/table.c` says that it keeps `ev_seq`, where `SIN` asks from, "since the server's own mark moves on with `VUE`, which would skip chat", and `v_seq`, the number the last board had. `fetch` asks for `VUE`, and when a newer event came in between, it stops reading the board, reads the events with `SIN`, and asks for the board again, up to the number of times its caller allows. The aim is that the opponent's move, which the bot may make within a second, is shown as a move and not only as a changed board. When the player enters a table, the client guesses how far back to read chat with `ev_seq = v_seq > 16 ? v_seq - 16 : 0`.

**The server keeps 500 events and says nothing about the rest.** `Limits.event_keep` is 500, and `Table.lines_since` returns the events it holds that are newer than `n`. A client whose `n` is older than the oldest event the server holds gets what is left, with no sign that anything is missing.

**Numbers skip for ignored chat.** A player who ignores a speaker gets no `CHAT` line from that speaker, and the numbers of the other lines stay as they were. [Events](../protocol.md#events) tells clients never to count on the numbers following each other. So a client cannot use the numbers to see a lost line, because a skip may be a lost line or an ignored one.

**A reply can break and the client can only guess.** The 8-bit client's `net.c` notices a reply that has no final line and sends `SIN`, `LIST`, `VUE` and the other requests that change nothing again, up to twice. It does not send `MOVE` again, because the move may have been played, so after a broken `MOVE` reply the caller looks at the table again. A line that is lost in the middle of a reply, with the final line intact, is not noticed at all.

**Two requests and flags.** A client that wants the board and what happened sends `VUE` and `SIN`, and the server may add events between the two. `VUE` takes the flags `G`, `T`, `M`, `C` and `O`. The static geometry comes with the first view, and a client that asks for it too early or too late misses it.

**The web extension reads the number with a trick.** `/seq.htm` in `adapters/web.py` sends `SIN table 999999999` to learn the table's newest number from the `OK` line.

## 2. The model

### 2.1 Numbering

Every event of a table has the next number, starting at 1. The core gives a number to every event it adds, including the two new kinds, `GEO` and `BOARD`. It never skips one, so a client that sees a number it was not given knows that the line was lost.

An event that a reader may not see is not left out. It is sent as a placeholder.

```
EVENT 12 14 -        event 14 is not shown to this reader
EVENT 12 3..9 -      events 3 to 9 are not shown to this reader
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
| `EVENTS table n [kinds] [+flags] [wait=secs]` | The events after number `n`, as the next section says. `n` is the number of the last event this client has, `0` for none. The reply ends with `OK seq`. Without `wait`, the reply comes at once. With `wait=secs` (from 1 to 30, the same word that `LIST` takes in slow-lines.md), the request waits until an event comes that the reader gets as more than a placeholder, or until the time is up. `EVENTS` replaces `SIN` and `WAT`. |
| `MOVE table [@read] token...` | Play a move. With a read word, the reply carries the events after `n` as `EVENTS` does. Without one, the reply is the plain `OK`, `OK more`, `OK done` or `ERROR`. |
| `UNDO table [@read]`, `END table [@read]`, `RESIGN table [@read]` | The same for undoing a step, ending a staged turn and resigning. |

`n` is required. A number greater than the table's newest event is `ERROR RANGE n is after the last event`. Table numbers are never used again, so such a number always comes from a mistake in the client.

**Kinds.** The word after `n` is a list of event kinds separated by commas, such as `BOARD,CHAT` or `BOARD,PUT,CHAT`. A kind is the first word of the event, so `PUT` is Reversi's `PUT 0 d3 FLP d4`. Three special lists exist.

- `*` means every kind, and leaving the list out means the same.
- `-` means no kind. The whole reply is one range placeholder, so `EVENTS table 0 -` is the way to learn the table's newest number cheaply.
- A kind the server does not know matches nothing and is not an error, so a client can list the kinds of a newer type version.

**Flags.** A word that starts with `+` holds flags. `M` adds the legal moves to the body of the `BOARD` for the player to move, as `VUE`'s `M` does. `C` adds a `CLIENT seat text` line for each seated player whose program or machine is known and may be shown to the reader (Clients and machines, in protocol.md). `O`, on the extension channel only, adds every rack and the bag at a table marked `integrity=false`, as `VUE`'s `O` does. `L` followed by a number gives the most events the client wants individually. The flags `T` and `G` of `VUE` have no use. The status line `S` is always in the body, and the geometry is the event `GEO`.

Examples are `+M`, `+MC` and `+ML20`.

**The read word of `MOVE`, `UNDO`, `END` and `RESIGN`.** A move has free words after the table, and some of them, such as Mancala's pit number or Grid Words' `PLAY`, could be taken for a number or a kind. So the read clause of a move is one word that starts with `@`, with its parts separated by slashes: `@n`, `@n/kinds` or `@n/kinds/flags`. The flags have no plus sign here, and `*` is the list of every kind. Examples are `@21`, `@21/BOARD,CHAT` and `@21/*/ML20`. `EVENTS` takes the same kinds and the same flags, as words of their own (`BOARD,CHAT +ML20`) in place of the slashes.

```
MOVE 5 @18/BOARD,SOW,CHAT/M 5
```

**Why the reader does not keep a cursor.** The client keeps `n`. A client that asks again with the same `n` gets the same events again, so a lost or dropped reply costs nothing.

### 2.3 Replies

A reply is event lines, with a body after some of them, and one final line.

```
event line      EVENT table seq kind [text]
board           EVENT table seq BOARD lines          (then `lines` body lines)
geometry        EVENT table seq GEO lines            (then `lines` body lines)
bare marker     EVENT table seq BOARD                (no body)
placeholder     EVENT table seq -
range           EVENT table first..last -
final           OK seq                               (EVENTS)
                OK [more|done] seq                   (MOVE, UNDO, END, RESIGN with a read word)
```

- A body is the number of lines the event line names, one after the other. Body lines are not `EVENT` lines, and none starts with `OK`, `ERROR`, `ASK`, `MORE` or `EVENT`. A client that does not want a body reads the number and skips that many lines.
- A `BOARD` or `GEO` with no number after it has no body.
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
- `CLK` is worked out when the reply is made, from the table's deadline. A client counts down from the number it was given. The clock starts over only with a `TURN` event, and a `BOARD` always follows the events of the move that made it.

### 2.5 Which body is sent

1. **Only the newest `BOARD` of a reply carries its body.** This is the newest `BOARD` that the reader gets as more than a placeholder.
2. **A client that holds it gets no body again.** When the newest such `BOARD` has a number that is not greater than `n`, it is not in the reply at all, so there is nothing to carry a body. A client that asks again with the same `n` and the same flags gets the same lines.
3. **A client that asks for more than it asked for before asks from an earlier number.** A client that first read with the kinds `CHAT` and now wants the board, or one that adds `+M`, starts again from `n = 0` or from the number before the board it wants. `n = 0` always works.
4. **Earlier `BOARD` events are bare markers, or they are not there.** A run of `BOARD` events with no event of another kind that the client asked for between them is one body at its end, and the earlier ones fall into the range placeholder. A `BOARD` that is followed, before the next `BOARD`, by an event of another asked kind is a bare marker. This lets a client that asks for `BOARD,PUT,CHAT` see the board's place among the deltas it animates, and keeps a client that asks only for `BOARD` from receiving a marker for every move it missed.
5. **A window.** The flag `L` gives the most events the client wants individually. The server takes the latest `L` events that match the client's kinds and are not placeholders, and sends everything before the first of them as one range placeholder. The first `GEO` and the newest `BOARD` that are in the reply are always among the events sent, whatever `L` says. Without `L` the window is as many events as the server holds, which is 500.

### 2.6 Event kinds

| Kind | Made by | What happens |
|---|---|---|
| `GEO` | the core, at table creation | New. It is the table's first event, with the static geometry as its body. A client that has the geometry leaves `GEO` out of its kinds. |
| `BOARD` | the core | New. It follows the events of every move and of every change of the game's state. |
| `JOIN seat name` | the core | Unchanged. |
| `CLIENT seat [text]` | the core | Unchanged. The text is left out for a reader who may not see it, as today (the reader still gets the event, which names the seat). |
| `LEAVE seat` | the core | Unchanged. |
| `START` | the core | Unchanged. The first `BOARD` comes after the events the plugin's `new` returns. |
| `TURN seat` | the plugin | Unchanged. |
| `END result` | the plugin, or the core | Unchanged. A `BOARD` follows it. |
| `GONE seat resign\|timeout` | the plugin's `drop` | Unchanged. A `BOARD` follows it. |
| `CHAT seat text` | the core | Unchanged, except that a reader who ignores the speaker gets a placeholder. |
| `INVITE seat name`, `UNINVITE seat name why` | the core | Unchanged. |
| `INTEGRITY false text` | the core | Unchanged. The body of a `BOARD` also has the line. |
| Type-defined kinds | the plugin | Unchanged. They are the deltas, such as `PUT`, `SOW`, `PLAY`, `FIRE`. A client that follows the `BOARD` lines may leave them out of its kinds, and one that animates asks for them. |

No plugin may use `GEO`, `BOARD` or a word that is not made of letters and digits as an event kind. No shipped plugin does today.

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

The `tables` row gains a `geo` column for the lines of `GEO`, which the core renders once at creation. The `events` table stores a `BOARD` and a `GEO` as the bare word, like any event. Rows of `boards` go when the table goes, which is 24 hours after the game ends (`Limits.done_keep_secs`), with the table's events, notes and data. A table made before this change gets a `GEO` event and a `BOARD` event the first time the server loads it.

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

## 3. Worked flows

The flows use a Mancala table, number 5, with ann in seat 0, bob in seat 1, and cy watching. Its first events are these.

```
 1 GEO
 2 JOIN 0 ann
 3 JOIN 1 bob
 4 START
 5 TURN 0
 6 BOARD
 7 SOW 0 3 4 4 4 0 5 5 5 1 4 4 4 4 4 4 0
 8 AGAIN 0
 9 TURN 0
10 BOARD
11 CHAT 1 nice
12 SOW 0 6 5 4 4 0 5 5 0 2 5 5 5 5 4 4 0
13 TURN 1
14 BOARD
15 SOW 1 2 5 4 4 0 5 5 0 2 5 0 6 6 5 5 1
16 AGAIN 1
17 TURN 1
18 BOARD
19 SOW 1 5 5 5 5 1 5 5 0 2 5 0 6 6 0 6 2
20 TURN 0
21 BOARD
```

Each flow says which of these it uses. The lines `C>` are the client's and `S<` are the server's.

### 3.1 Entering a game

Bob opens table 5 when it is at event 18. His program asks for the board, the chat and the legal moves, and wants no more than four events.

```
C> EVENTS 5 0 BOARD,CHAT +ML4
S< EVENT 5 1..9 -
S< EVENT 5 10 BOARD
S< EVENT 5 11 CHAT 1 nice
S< EVENT 5 12..17 -
S< EVENT 5 18 BOARD 11
S< RU kalah 4
S< B 4 4 0 5 5 0 2 5 0 6 6 5 5 1
S< LM 1 2
S< W 1
S< CLK 1 86380 86400
S< S Your move
S< M 1
S< M 3
S< M 4
S< M 5
S< M 6
S< OK 18
```

The four events chosen are `BOARD` 10, `CHAT` 11, `BOARD` 14 and `BOARD` 18. Event 14 and event 18 have no event of another asked kind between them, so event 14 falls into the range and event 18 carries the body. Event 10 stays as a marker, because the chat line comes after it. Everything before event 10 is the first range. The geometry is not asked for, so event 1 is part of that range. Bob's program has Mancala's geometry (`BRD 6`) and knows that it never changes.

A program that does not have the geometry asks for it.

```
C> EVENTS 5 0 GEO,BOARD
S< EVENT 5 1 GEO 1
S< BRD 6
S< EVENT 5 2..17 -
S< EVENT 5 18 BOARD 6
S< RU kalah 4
S< B 4 4 0 5 5 0 2 5 0 6 6 5 5 1
S< LM 1 2
S< W 1
S< CLK 1 86380 86400
S< S Your move
S< OK 18
```

### 3.2 Following along

Ann holds `n = 14`. She asks for the deltas she shows and the board, and bob plays pit 2 and gets another turn.

```
C> EVENTS 5 14 BOARD,SOW,CHAT wait=20
S< EVENT 5 15 SOW 1 2 5 4 4 0 5 5 0 2 5 0 6 6 5 5 1
S< EVENT 5 16..17 -
S< EVENT 5 18 BOARD 6
S< RU kalah 4
S< B 4 4 0 5 5 0 2 5 0 6 6 5 5 1
S< LM 1 2
S< W 1
S< CLK 1 86380 86400
S< S Waiting for the other player
S< OK 18
```

Ann's program draws the sowing from event 15, then replaces its board with the body at event 18. The `AGAIN` and `TURN` events are in the range because she did not list them.

### 3.3 Waiting with `EVENTS`

Nothing happens for 20 seconds, so the reply is empty. The client asks again at once with the same number.

```
C> EVENTS 5 18 BOARD,CHAT wait=20
S< OK 18
C> EVENTS 5 18 BOARD,CHAT wait=20
S< EVENT 5 19 CHAT 1 take your time
S< OK 19
```

### 3.4 The player's own move

Bob has `n = 18` and plays pit 5. The reply to the move is the events after 18.

```
C> MOVE 5 @18/BOARD,SOW,CHAT/M 5
S< EVENT 5 19 SOW 1 5 5 5 5 1 5 5 0 2 5 0 6 6 0 6 2
S< EVENT 5 20 -
S< EVENT 5 21 BOARD 6
S< RU kalah 4
S< B 5 5 1 5 5 0 2 5 0 6 6 0 6 2
S< LM 1 5
S< W 0
S< CLK 0 86399 86400
S< S Waiting for the other player
S< OK 21
```

The `TURN` event, number 20, is a placeholder because bob did not list `TURN`. Bob needs no `VUE`. If bob's move had been refused, the reply would be `ERROR ILLEGAL` with no events.

If the reply is lost, bob's program still holds `n = 18`. It asks `EVENTS 5 18 BOARD,SOW,CHAT +M` and reads event 19, which says that the move was played. It does not send the move again.

### 3.5 Rejoining after a long absence

Ann has been away since event 21. Table 6 is another Kalah table, now at event 152, where the last chat was a line from bob at event 149.

```
C> EVENTS 6 21 BOARD,CHAT +ML3
S< EVENT 6 22..147 -
S< EVENT 6 148 BOARD
S< EVENT 6 149 CHAT 1 are you there?
S< EVENT 6 150..151 -
S< EVENT 6 152 BOARD 11
   (the board's 11 lines, with her five legal moves)
S< OK 152
```

The first range tells her that 126 events came between. Events 22 to 147 hold moves and chat she did not read, and she gets the board as it is now. A client that asked for `BOARD` alone would get one range, `EVENT 6 22..151 -`, then `EVENT 6 152 BOARD 11` and its lines.

### 3.6 A spectator

Cy watches table 5. A watcher is seat `-1`, so the body has no legal moves, and `S` says whose turn it is.

```
C> WATCH 5
S< OK
C> EVENTS 5 0 GEO,BOARD,CHAT
S< EVENT 5 1 GEO 1
S< BRD 6
S< EVENT 5 2..9 -
S< EVENT 5 10 BOARD
S< EVENT 5 11 CHAT 1 nice
S< EVENT 5 12..17 -
S< EVENT 5 18 BOARD 6
S< RU kalah 4
S< B 4 4 0 5 5 0 2 5 0 6 6 5 5 1
S< LM 1 2
S< W 1
S< CLK 1 86380 86400
S< S Seat 1 to move
S< OK 18
```

Boards 6 and 10 have no event of another asked kind between them, so board 6 falls into the range. Board 10 is followed by the chat line, so it stays as a marker. Boards 14 and 18 have nothing between them, so only board 18 is left, with its body.

### 3.7 A table with an ignored speaker

Ann ignores cy. The table is at event 21. Cy says "gg" as event 22 and bob says "hi" as event 23.

```
C> EVENTS 5 21 BOARD,CHAT wait=20
S< EVENT 5 22 -
S< EVENT 5 23 CHAT 1 hi
S< OK 23
```

If only cy had spoken, the wait would have lasted 20 seconds, because a placeholder does not wake a waiting `EVENTS`.

```
C> EVENTS 5 23 BOARD,CHAT wait=20
S< EVENT 5 24 -
S< OK 24
```

Event 24 is cy's second line. The reply still accounts for every number, so ann's program does not ask again from 23.

A client that asks only for chat sees the other events as placeholders. After events 19 to 21 it gets one range.

```
C> EVENTS 5 18 CHAT
S< EVENT 5 19..21 -
S< OK 21
```

### 3.8 A private seat's rack

Table 9 is a Grid Words table. These are the bodies of the first `BOARD` for each reader, which is event 6 after the `JOIN` events, `START` and `TURN 0`.

```
C> EVENTS 9 0 BOARD                       ann, seat 0
S< EVENT 9 1..5 -
S< EVENT 9 6 BOARD 9
S< R PBATLEI
S< K 0 7
S< K 1 7
S< BAG 86
S< T 0 0
S< T 1 0
S< W 0
S< CLK 0 86400 86400
S< S Your move
S< OK 6
```

Bob's body has `R AEOARKC` and the status `Waiting for another player`. The watcher's body has no `R` line (8 lines) and the status `Seat 0 to move`. Ann plays `PIBAL` and the events say so, and say how many tiles she drew, not which.

```
C> EVENTS 9 6 BOARD,PLAY,DRAW             bob, seat 1
S< EVENT 9 7 PLAY 0 4 8 H PIBAL 30
S< EVENT 9 8 -
S< EVENT 9 9 DRAW 0 5
S< EVENT 9 10 -
S< EVENT 9 11 BOARD 11
S< X 4 8 P 5 8 I 6 8 B 7 8 A 8 8 L
S< R AEOARKC
S< K 0 7
S< K 1 7
S< BAG 81
S< T 0 30
S< T 1 0
S< W 1
S< LAST 0 4 8 H PIBAL 30
S< CLK 1 86400 86400
S< S Your move
S< OK 11
```

Ann's own body for the same event has `R TEFANNC`, her new rack. Nothing in an event or in anyone else's body names her new tiles.

### 3.9 A table marked `integrity=false`

A Networdz player sat down at table 9, so the extension marked the table and the core wrote `INTEGRITY false a Networdz program receives the bag and all racks` as an event. The extension reads the whole table with `+O`. It gets every `BOARD`, even those that changed nothing in the base lines for its seat.

```
C> EVENTS 9 0 BOARD +O                    extension channel
S< EVENT 9 1..6 -
S< EVENT 9 7 BOARD 14
S< R PBATLEI
S< RK 0 PBATLEI
S< RK 1 AEOARKC
S< BO CNNAFTRNURDESZYVADIYERIHMITRPHIWENOJTNAOCGOHUEFNVO_UOIQOXDGB
S< BO LDIMALSSIELEROAEATWETST_EG
S< K 0 7
S< K 1 7
S< BAG 86
S< T 0 0
S< T 1 0
S< W 0
S< CLK 0 86400 86400
S< S Your move
S< INTEGRITY false a Networdz program receives the bag and all racks
S< OK 7
```

The table was marked when the Networdz player sat down, before the game began, so the first board is event 7 here. On the public port, for a watcher, or at a table that is not marked, `+O` adds nothing. The body then has the nine lines of the first example in section 3.8, and the `INTEGRITY` line when the table is marked.

### 3.10 A server restart

A restart keeps every event, every stored board and `seq`. A client that held `n = 21` reconnects, signs in, and asks again.

```
C> EVENTS 5 21 BOARD,CHAT +M
S< OK 21
```

If the server restarted just after a move was played and before its reply was written, the client's `n` is still the old one, and it reads the move as events.

```
C> EVENTS 5 18 BOARD,SOW,CHAT +M
S< EVENT 5 19 SOW 1 5 5 5 5 1 5 5 0 2 5 0 6 6 0 6 2
S< EVENT 5 20 -
S< EVENT 5 21 BOARD 6
   (the six body lines)
S< OK 21
```

Today a reply that the connection never received would have moved the server's cursor, and a new connection would have no cursor at all.

### 3.11 A reply with a body longer than `PAGE`

A client on the public port sent `PAGE 512`. The table is a Grid Words table, number 9, late in the game. The board for ann has 20 lines and 742 bytes, so the reply cannot fit one page.

```
C> EVENTS 9 0 BOARD
S< EVENT 9 1..105 -
S< EVENT 9 106 BOARD 20
S< X 2 1 T 8 1 I 12 1 O 13 1 V 14 1 U 15 1 m 2 2 H 6 2 O 7 2 C
S< X 8 2 T 9 2 A 10 2 G 11 2 O 12 2 N 1 3 W 2 3 I 3 3 N 4 3 C
S< X 5 3 E 6 3 R 8 3 E 1 4 H 2 4 E 4 4 A 8 4 M 1 5 I 2 5 F
S< X 4 5 R 1 6 R 4 6 T 1 7 R 4 7 O 7 7 K 8 7 E 9 7 A 1 8 Y
S< X 4 8 P 5 8 I 6 8 B 7 8 A 8 8 L 6 9 E 7 9 F 7 10 T 9 10 A
S< X 10 10 R 11 10 E 12 10 O 13 10 L 14 10 A 5 11 P 6 11 I 7 11 A 8 11 N
S< X 11 11 Q 4 12 V 5 12 A 6 12 N 7 12 N 8 12 E 9 12 D 11 12 U 8 13 R
S< MORE
C> MORE
S< X 9 13 O 10 13 B 11 13 I 12 13 N 13 13 G 1 14 O 2 14 X 4 14 S 5 14 I
S< X 6 14 Z 7 14 E 8 14 D 11 14 D 1 15 M 2 15 U 3 15 C 4 15 H 8 15 Y
S< X 11 15 S 12 15 I 13 15 L 14 15 D 15 15 S
S< R AGE_TST
S< K 0 7
S< K 1 7
S< BAG 0
S< T 0 349
S< T 1 325
S< W 1
S< LAST 0 9 10 H AREOLA 26
S< CLK 1 86012 86400
S< S Waiting for another player
S< OK 106
```

The first page has the two event lines and 7 of the 20 body lines, 475 bytes with the `MORE` line. The body goes on in the second page. A client that sent another request instead of `MORE` would have dropped the rest, and its `n` would still be 0. It asks again, and the server renders the same board again.

The reply to a move is cut in the same way. Ann plays a word, and the first part of her reply ends inside the body.

```
C> MOVE 9 @106/BOARD,PLAY PLAY 8 8 H QUIZ
S< EVENT 9 107 PLAY 0 8 8 H QUIZ 24
S< EVENT 9 108..110 -
S< EVENT 9 111 BOARD 20
   (the first 6 body lines)
S< MORE
C> MORE
   (the other 14 body lines)
S< OK 111
```

Had she sent another request instead of `MORE`, the server would have dropped the rest. The move would still stand, and her `n` would still be 106, so an `EVENTS 9 106 BOARD,PLAY` would bring the events again.

## 4. What changes in the plugin interface

Probably nothing for `apply` and `view`, and this is what the check of the ten plugins found.

- **`view`** is a pure function of the state, the seat, the rules and the optional `open` flag. The measurement called `view` twice, for every seat, on a sample of the states of whole games of every game and ruleset. The lines were the same each time, and the state was unchanged afterwards. No plugin reads the clock or a random number.
- **`apply`** returns the new state and the events. The core adds the `BOARD` itself. Every event a plugin returns is public today, so none needs a placeholder for a reader. The one event that names tiles is Grid Words' `ADJ`, which comes at the end of a game and names each seat's remaining rack. It is public by then, as the rules of the game give the tiles to the player who goes out.
- **`new`** returns the first state and its events, such as `TURN 0`. The core adds `START` before them and a `BOARD` after them.
- **`geometry`** is answered only by Grid Words. The core already has a function that gives the geometry of any plugin, from `geometry` or from the lines `view` returns in `geometry`. It renders them once when it makes the table, for `GEO`, and stores them with the table. The geometry of every game but Grid Words depends on the table's options (the size of a board, the width of the arena), so a client may not use a cached copy for those unless it has seen the same table's `GEO`.
- **`say`** takes the events of a turn. The core keeps `BOARD` out of that list, because `BOARD` is not an event of the game.
- **`typed`, `moves`, `result` and `drop`** do not change. A `drop` makes a `BOARD` after its events, as `apply` does.
- **A reserved word.** A plugin's event kinds may not be `GEO` or `BOARD`. This goes into [plugins.md](../plugins.md).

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
| Reversi | yes | the board, the turn | the status line only | `PUT seat sq FLP ...`, `PASS`, `TURN` |
| Backgammon | yes | the points, the cube, the dice, the seed and the roll count | the status line only | `OPEN`, `ROLL`, `STEPS`, `STEP`, `PASS`, `TURN`, and the cube's events. The dice are public once rolled. |
| Checkers | yes | the board, the turn, the staged path | the status line only | `STEP`, `JUMP`, `CROWN`, `TURN` |
| Five in a Row | yes | the board, the history | the status line only | `PUT`, `TURN` |
| Dots and Boxes | yes | the lines and boxes | the status line only | `LINE`, `TURN` |
| Mancala | yes | the pits | the status line only | `SOW`, `AGAIN`, `CAP`, `SWEEP`, `TURN` |
| Naval Combat | yes | both fleets and both shot boards, the seed | the fleet, placed ships and shots at your own grid. Under salvo, each seated player's view also has the other fleet (`OF` lines), because GameMaster works out hits on the Mac. | `READY`, `SHOT ... miss\|hit\|sunk`, `TURN`. A placement before `READY` makes no event. |
| Grid Words | yes | the board, the bag in order, every rack, the seed | your rack (`R`). With `open`, every rack and the bag. | `PLAY`, `X` (the tiles), `DRAW seat n`, `TURN`, and `ADJ` with the rest of a rack at the end |
| Cannon Fire | yes | the terrain, the tanks, the wind and the generator's number (`rng`) | the status line only | `FIRE`, `TRJ`, `HIT`, `ZCH`, `DMG`, `FALL`, `DIE`, `N`, `TURN` |
| Rummy Tile Classic | yes | the pool in order, every rack, the table, the staged turn | your rack (`H`) | `DEAL`, `PUT`, `SET`, `MELD`, `DRAW seat n`, `DONE`, `PASS`, `TURN`. A staged step is public. |

- Reversi, Checkers, Five in a Row, Dots and Boxes, Mancala and Cannon Fire have no hidden information. Their bodies are the same for every seat, apart from the status line. The state of Backgammon holds the seed and the number of rolls, which would give the next dice, and no view or event names them. The state of Cannon Fire holds `rng`, which gives the next wind, and no view names it.
- No plugin needs a change.
- The `salvo` and `batnav` rulesets of Naval Combat, and the `open` flag of Grid Words, give a seated player more than a view normally holds, on purpose. The salvo rulesets do it for GameMaster's rulebook, and `open` does it for the Networdz program at a table marked `integrity=false`. Both stay as they are.
- A stored state holds what must never reach a reader: the seed, the bag, every rack, every fleet. Only the core and the operator can read the `boards` table and a report's copy.

## 6. What changes where

Sizes are small (a few lines in a few places), medium (a module's request handling) and large (many call sites, or a module whose structure depends on `VUE`).

**The core** (`parlord/`)

| Place | What changes | Size |
|---|---|---|
| `core.py` | `cmd_sin`, `cmd_wat`, `cmd_vue` (removed), `_move`, `unseen`, `cmd_res`, `cmd_see`, `cmd_jon`, `Table`, `Session.cursor`, `Table.lines_since`, the `BOARD` and `GEO` events, quiet seats, `ERROR RANGE`, the report copy, loading a table made before this | large |
| `store.py` | the `boards` table and the `geo` column, the report tables, deleting a table's boards | medium |
| `native.py` | the page cut (the part of `MORE` in slow-lines.md) | small |
| `replies.py` | the `CLIENT` lines of a body, as they are read today from `VUE C` | small |
| `commands.py` | `VUE` for the clock in `/list` (line 586), `SIN table 0` for the pending invitations (line 1139) | small |
| `bots.py` | a comment about `VUE` | small |

**The bot**

| Place | What changes | Size |
|---|---|---|
| `bot/play.py` | `View` is built from a `BOARD` body, `view` asks `EVENTS table n BOARD +M`, `wait` is `EVENTS table n BOARD wait=secs` with its own `n` | medium |
| `bot/service.py` | the `WAT table n 30` that waits for a sit-down gains its own kinds | small |
| `bot/games/*.py` | none | none |

**The server extensions** (`adapters/`)

| Extension | Uses today | Size |
|---|---|---|
| `telnet.py` | `VUE GMTC`, `VUE` for lists, `SIN n` for the log | medium |
| `web.py` | `VUE GMT`, `VUE GMTC`, `SIN 0`, `SIN 999999999`, `WATCH` | medium |
| `gamemaster.py` | `VUE` in nine places, `VUE G`, `WAT n 20` | large |
| `outland.py` | `VUE M` in many places through `view`, `VUE C`, `VUE GC`, `SIN 0`, `SIN` with a cursor | large |
| `doom.py` | `VUE` with `G` through one `view` helper, `SIN 0`, `SIN` with a cursor | medium |
| `fibs.py`, `ios.py`, `icds.py` | `VUE` through a `view` helper, `SIN 0`, `SIN` with a cursor | medium each |
| `networdz.py` | `VUE O`, `VUE`, `SIN` with a cursor | medium |
| `rscgames.py` | the base class's `VUE` with `VUE_FLAGS`, `SIN` with `seq - 4` at the start, `VUE` in the lobby | medium |
| `netluff.py`, `batnav.py`, `awale.py` | `VUE` with flags, `SIN` with a cursor | small each |
| `nsp_netboxes.py`, `nsphost.py`, `worthy.py` | `VUE`, `SIN` with a cursor | small each |
| `common.py`, `games/*.py` | the parsers read `VUE` lines, which are the body lines. They must not expect the `V` line. | small |
| `playserver.py`, `wsbridge.py`, `playpush.py` | none, since they relay lines and use `NOTICES` | none |

An extension that still needs a snapshot of the board in the middle of a request replaces `VUE table flags` with `EVENTS table 0 GEO,BOARD +flags`. The reply is one range placeholder and the newest board, so the change in each call site is small, and the work is in the adapters' own loops, which read events and board together today.

**Shipped clients**

| Program | Uses today | Size |
|---|---|---|
| The 8-bit programs (`eric-cgn/parlornet-8bit`): `src/core/table.c`, `net.c` | `VUE`, `SIN` with `ev_seq` and `v_seq`, the retry logic | medium. `table.c` gets shorter, since `fetch`, `v_show` and `v_newer` go and the body arrives with the events. `net.c` checks the contiguity, which replaces the check for a missing final line. The new names add bytes to both files, which the paragraphs after the tables count. |
| The 8-bit test lab (`test/lab/orch.py`, `offers.py`) | `VUE ... TM`, `VUE ... M` | small |
| ParlorNet Play (`eric-cgn/parlornet-opengl`) | none. The core of the program only carries requests and replies, and no table screen exists there yet. | none |
| The GameMaster rulebooks, Eclipse 68k Fix, the Networdz link | none. They reach the core through server extensions. | none |

**Tools, tests and docs**

| Place | Uses | Size |
|---|---|---|
| `tools/pnp_examples.py` and `docs/pnp.md` | 40 request lines for `VUE`, `SIN` and `WAT`, and the recorded sessions of `docs/pnp.md`, which `tests/test_pnp_doc.py` compares | large |
| `docs/protocol.md` | the `VUE`, `SIN`, `WAT`, `MOVE`, `UNDO`, `END` and `RESIGN` rows, Events, Views, Paged replies, the `COMMAND` section, Ignoring, Storage, and 22 mentions in all | large |
| `docs/pnp.md`, `docs/design.md`, `docs/adapters.md`, `docs/bot.md`, `docs/plugins.md`, `docs/modern-client.md`, `docs/games-howto.md`, `docs/security-design.md`, `docs/design/trust.md`, `docs/transports.md` | one to three mentions each | small each |
| `docs/types/*.md` | the "full view" size lines, the event lists, `VUE` words in three specs | medium in all |
| `tests/` | 46 modules send `VUE`, `SIN` or `WAT`. The heaviest are `test_gridwords.py` (32), `test_paging.py` (27), `test_join_clients.py` (20), `test_cannonfire.py` (18) and `test_networdz.py` (16). `game_checks.py` has a fake core that answers `VUE` and `SIN`. | large, and mostly mechanical when a test helper gives the body lines of the newest board |

**The names.** Every client, extension, bot, tool, test and document changes the request and reply message types that it sends and reads, because the section Names renames most of them. The change is mechanical, and it goes in at the stage that changes the same place (section 7). The tables above count the places that use `VUE`, `SIN` and `WAT`. The renaming adds the places that use any other name that changes, and `docs/protocol.md` has a row or a line for most of those.

**What the names cost the 8-bit programs.** The 8-bit programs keep the request message types that are safe to send again in one packed string, `verbs[]` in `src/core/net.c`. When a reply comes back broken, a program sends the first 11 of them again and leaves the others, which change something, to the caller. Each entry has four characters, so the string holds 22 names in 89 bytes, and the code that finds a name compares the first three characters and the fourth. The new names do not fit four characters, since `INVITATIONS` has 11 and `PROTOCOLS` has 9. So the string holds each name whole, with a space between names, and the code compares whole words.

With `VUE` gone and `SIN` replaced by `EVENTS`, the first group is `PAGE`, `EVENTS`, `LIST`, `TIME`, `MOTD`, `PROTOCOLS`, `GAMES`, `CHECK`, `INVITATIONS` and `WHO`, which have 55 letters. The second group is `MOVE`, `END`, `UNDO`, `RESIGN`, `CHAT`, `NEW`, `JOIN`, `INVITE`, `UNINVITE`, `PREFS` and `COMMAND`, which have 54. That makes 21 names, 109 letters, 20 spaces and the closing zero byte, so the string has 130 bytes, which is 41 more than before. The code that finds a name takes 44 bytes more. The other names that the resident program sends and reads (`LIST`, `TABLE`, `EVENT`, `MOVE`, `ERROR` and the rest, in `net.c`, `lobby.c`, `table.c`, `main.c` and `frame.c`) take about 55 bytes more. In all, the names add about 140 bytes to the resident C64 program. These sizes come from compiling the resident files with cc65 2.19 and the program's own options, once with today's names and once with the new ones.

The `VUE` retry logic goes away. It is the check in `fetch` for events that came before the board, the read of those events, the second request for the board, and the two variables `v_show` and `v_newer`. Removing it gives back 85 bytes. The guess of how far back to read chat when a table opens (`ev_seq = v_seq > 16 ? v_seq - 16 : 0`) also goes, since the window flag `L` replaces it, and that gives back 24 more. So the names cost about 55 bytes net, or about 31 bytes when the guess goes too. The C64 resident program has 26 bytes free, so it needs about 5 bytes more from somewhere else. These counts leave out the rest of this change in `table.c` and `net.c`, which reads the `BOARD` body in place of the reply to `VUE` and checks the numbers for gaps.

## 7. A staged plan

The opening line does not change, so an old client and a new one meet the same greeting. To keep the server usable for the 8-bit programs that are already on disks, the core answers the old names and forms and the new ones side by side for a while.

The name decides which form a request is in. A request under an old name (the first column of the tables in the section Names, such as `VUE`, `SIN`, `WAT` and `MOV`) is in the old form. It gets the old reply, with no `GEO`, no `BOARD`, no placeholders and the connection's cursor. A request under a new name gets the new reply. So `EVENTS` with no kinds means every kind, and `MOVE`, `UNDO` and `RESIGN` with no read word answer with the plain reply. `END` has the same name in both forms, so a read word makes it new, and without one it gets the old reply. The last stage removes the old names.

| Stage | Work | What tests it |
|---|---|---|
| 1. The core and the bot | The `boards` table, `GEO`, `BOARD`, the reply builder, kinds, flags, `L`, quiet seats, `ERROR RANGE`, the read word of `MOVE`, the report copy, the load of a table made before. The bot reads boards through the new form. | Unit tests of numbering, contiguity, merging and the window. A test for every game that the body of every `BOARD`, for every seat and a watcher, equals the lines of `VUE` of the same moment. A test for every game with hidden information (Grid Words, Rummy Tile Classic, Naval Combat) that no reply to another seat or to a watcher holds a string of a rack or a fleet. Restart tests. Ignoring tests. A paging test with a body longer than the page. A report test. The bot plays whole games of all ten games through the new form. |
| 2. Docs and recorded sessions | `protocol.md`, `plugins.md`, the type specs, `pnp_examples.py` and `pnp.md`. | `test_pnp_doc`, `test_docs_site`, `test_html32`. |
| 3. Telnet and the web | The two reference renderers read boards through a shared reader class in `adapters/common.py`. | The existing telnet and web tests, moved to the new form. |
| 4. The game-network extensions | `ios`, `fibs`, `icds`, `netluff`, `worthy`, `awale`, `batnav`, `doom`, `rscgames`, `nsp_netboxes`, `nsphost`, then `networdz`, `outland` and `gamemaster`. They go in groups of one to three, and each group moves its tests with it. | Each extension's own test module. |
| 5. The 8-bit programs | `table.c` and `net.c`. | The programs' own lab on the emulators, against a server of stage 1. |
| 6. The old names go | `VUE`, `SIN`, `WAT` and the old name of every other request, `Session.cursor`, the old reply of `END` without a read word, and the old paragraphs of the docs. | The whole suite. A test that `VUE` is `ERROR UNKNOWN`. |

**The lobby and slow lines.** [slow-lines.md](slow-lines.md) has its own order. Its reader and `STP` can go in before stage 3, since they do not depend on `BOARD`. Its `MORE` replaces `CNT` and goes in with stage 5, when the 8-bit programs' `net.c` changes. The table's `EVENTS` and `MOVE` replies in this note already cut at event boundaries on a connection that pages, so the change from `CNT` to `MORE` does not change anything else in them.

**The version.** The opening line stays `PARLORNET/1`. The old form disappears at stage 6, and a client from before stage 5 stops working then. Releases so far are alpha, and the protocol may change until a release is announced as stable, so this is allowed. If the 8-bit programs are updated at the same time as the server and nobody needs the old form, stages 1 and 6 can be one change, and the plan loses its middle.

## 8. Open questions and risks

**Placeholders for an ignored player's chat show that a line exists.** The reader learns that someone said something at that moment, not who or what. The placeholder merges with any neighbors that are also skipped, so a reader whose kinds are narrow sees one range for a whole run of moves and chat, and cannot tell chat from the rest. Recommendation: accept the cost. Without a placeholder, the numbers would skip and a lost line could not be told from an ignored one, which is the problem this change solves. A reader who wants to see no trace at all can ask for kinds that leave `CHAT` out.

**Storage for each game.** The table in section 2.10 shows 6 KB to 300 KB a game, and about 26 MB for 400 tables of a typical mix, 120 MB at the worst. Recommendation: store the states uncompressed first, since a table's rows are written once and read only for reports, and add zlib when the database file's size matters. Staged games dominate: Backgammon has 198 updates a game and 48 turns, Checkers 411 and 204, Rummy Tile Classic 189 and 128.

**A report copies the table.** A report of a long Rummy Tile Classic game holds about 300 KB, and a player may send 10 an hour. Recommendation: copy once for each table, share it between reports, and let a later report add only what is new. The report's retention is `reports.keep_days`, which is 90 days by default.

**The cost of rendering a body for each reader.** Each `view` call took less than 60 microseconds in these games (Reversi 2, Grid Words 31, Rummy Tile Classic 34, Naval Combat 50), measured in the process, and the plugin host adds one JSON line each way. A `BOARD` is rendered for each seat, and a watcher's body is the same for all watchers, so 20 watchers cost one render and a table of four players with 20 watchers costs five. Today each of them sends `VUE` after each event. Recommendation: cache the rendered lines for each seat and flag set until the next board is made, and render the quiet-seat comparison once at creation.

**Leaks through timing and placeholders.** An event that changes only hidden information would let a reader see that something happened. The one case in the ten games is Naval Combat's placement, which makes no event and changes only the placing player's own lines. The quiet-seat rule makes the opponent's `BOARD` a placeholder, and a waiting `EVENTS` does not wake for it. Every other plugin event is public today, and the plugin rules ask that it stay so. Two cases are given out on purpose and are marked: the salvo ruleset's `OF` lines, and `+O` at a table marked `integrity=false`. Recommendation: keep the quiet-seat rule, and add a test that runs every game and checks that for each move the opponent's replies hold no byte that differs only by hidden state.

**A client that asks only for `CHAT`.** It sees chat lines and placeholders, never a board. A console that only shows chat can use it, and it learns the numbers of other events without their contents, which every reader of a public table may know anyway. Recommendation: allow it. A client that later wants the board asks from `n = 0`.

**Undo and staged turns.** `UNDO` and each step of a staged turn go through `apply` and make a board update, so a staged turn makes several. The opponent already sees the steps as events, and a view during a staged turn shows the staged board, so a board after each step is no new disclosure. Recommendation: make a `BOARD` after every step, undo included, because the reader's body must match the events it read, and let a client that does not animate ignore the ones between. The storage cost is the factor in the table above, up to four for Backgammon. A later change may store only the states at the end of turns, if the space matters.

**Turn clocks (`CLK`).** The line is worked out when the reply is made, and the client counts down by itself. The clock restarts only at a `TURN` event, and a `BOARD` follows it, so the client's count never goes out of step without an event. A table that is loaded after a restart keeps its stored deadline. Recommendation: keep `CLK` in the body, and add a test that the body's `CLK` after a restart is the stored deadline's remainder.

**Chat modes.** In `preset` mode the `CHAT` event holds the phrase's text, and in `off` mode no `CHAT` is made, so placeholders appear only for ignoring. A muted player's line is refused, and no event is made. Recommendation: no change.

**The window and the marker rule.** The window flag `L` and the rule that merges runs of `BOARD` events are additions to the model. Without them, a client that enters a long game with `n = 0` receives a marker for every board of the game, which at 2400 bit/s is about a second for 60 moves, and a client that asks for `BOARD` alone gets markers that mean nothing. Recommendation: keep both.

**Geometry caching.** The geometry of Reversi, Five in a Row, Dots and Boxes, Cannon Fire and others depends on the table's options. Only Grid Words has geometry that is the same for every table of a ruleset, and it is also the only large one (676 bytes). Recommendation: a client asks for `GEO` at every table, except a Grid Words client, which may keep the geometry by ruleset.

**Moving the old form out.** Stages 1 to 6 keep two request forms for a while. Recommendation: keep to the order in section 7, and remove the old form in one change when the last extension and the 8-bit programs have moved. The alternative is one change for everything, which needs no old form but leaves the 8-bit programs on old disks without a server until they are updated.

**What `MOVE` returns when the move is refused.** The reply is `ERROR ILLEGAL reason` with no events, and the client's `n` does not move. Recommendation: no change.

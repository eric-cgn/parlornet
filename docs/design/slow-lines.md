# Design note: the lobby and long replies on slow lines (proposal, not built)

This is a proposal. Nothing here is in use yet, and [protocol.md](../protocol.md) still describes what the server does today. The opening line stays `PARLORNET/1`. Releases so far are alpha releases, and the protocol may change until a release is announced as stable. This note belongs with [table-events.md](table-events.md), which changes how a table sends events and boards. That note also renames every request and reply and changes the way a line is cut into fields, and this note uses the new names. Its section Names lists them, with the name each one has today. Its section Writing a line gives the rules for the fields of a line, for options such as `tag=`, `wait=`, `rows=` and `fields=` and for their limits, and the code blocks of this note show a TAB as `^I` as that section says.

## Summary

A player on a 2400 bit/s line waits several seconds for each refresh of the lobby, and a player on 300 bit/s waits most of a minute. The lobby has no way to say "nothing changed". A long reply has two ways to continue, `CNT` and `MORE n`, and only one of them works. A request that waits cannot be stopped.

The proposal makes five changes.

1. `LIST`, `INVITATIONS` and `WHO` take `tag=n`. The server keeps one counter for each list query that a client has made, and answers `OK =` when nothing the client asked about has changed.
2. `wait=secs` holds a tagged request until its list changes or the time is up, so the client keeps no timer.
3. `rows=n` and `fields=` let a client with a small screen ask for the rows and columns it shows.
4. A reply that is cut short ends with `MORE` instead of `OK`, and the client asks for the next part with the request `MORE`. `CNT` goes away.
5. Any further request line from the client ends a request that waits or a long reply that is being sent. A request that changes something is never cancelled, and it finishes first. A new request, `STOP`, does nothing else, for a client that has no request to send.

## 1. What the lobby costs today

A `LIST` reply is one `TABLE` line for each table, at most `lists.max` of them besides the player's own (20 by default), and each line is about 55 to 90 bytes. A full page is 1.1 to 1.8 KB. That takes 4.5 to 7.5 seconds to send at 2400 bit/s and 37 to 60 seconds at 300 bit/s. `WHO` is up to 200 lines of about 17 bytes, 3.4 KB, which is about 14 seconds at 2400 bit/s and about 113 seconds at 300. These sizes are the ones of today's names. The new names make the lines longer, since `TABLE` has 2 bytes more than `TAB` and `PLAYER` has 3 more than `PLR`. A full `LIST` reply grows by about 40 bytes, and a full `WHO` reply by about 600.

The 8-bit programs refresh `LIST` and `INVITATIONS` every 30 seconds (`src/core/lobby.c` asks again when 1,800 ticks have passed). On a slow line a refresh may take longer than the time between two of them, and the screen is busy while it runs. The server answers every refresh with the whole list, whether or not anything changed.

## 2. A tag for each list query

### 2.1 The request and the reply

`LIST`, `INVITATIONS` and `WHO` take an optional option `tag=n`, where `n` is a number from 0 to 65535. Every list reply carries a line `TAG n`, just before its final line, so a client that sends no tag gets the list and a number to send next time.

A reply is one of these.

- `OK =` when the list is the one the client holds. This is about 10 bytes.
- The list, a line `TAG n`, and then the final line. The client keeps `n` and sends it with its next request for the same list.

The client treats the number as opaque. It sends back the last one it was given and compares nothing.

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

### 2.2 What the server keeps

The server keeps a record for each distinct list query that a client has made. The key is the text of the query without its `tag` and `wait` options, such as `LIST open game=reversi`, `INVITATIONS` or `WHO an`. A record is either null, which means that the client has made no such query yet, or it holds a counter and the hash of the reply last rendered for that query. A connection has at most 8 records. On the extension channel the records belong to the session, so a web page that opens a new connection for each request still finds them. When a ninth query comes, the server drops the oldest record, and that record is null again.

On every request for a list, with a tag or without one, the server renders the reply for the query, hashes it and looks at the record.

| The record | The hash of the new reply | The client's tag | The reply | The counter |
|---|---|---|---|---|
| null (a new connection, an evicted record, a restart) | | any, or none | the list and `TAG 1` | is made, with the hash |
| exists | equals the stored one | equals the counter | `OK =` | stays |
| exists | any other case: the hash differs, or the tag differs or is missing (a lost reply, a reconnect) | | the list and `TAG` with the new counter | goes up by one, and the new hash is stored |

The counter has 16 bits and wraps plainly, with nothing skipped. Only equality matters, so wrapping is harmless. A client that missed exactly 65,536 changes of one query would take an old list for the current one, and that is not a case worth a longer tag.

- **The tag follows the filter.** Because the hash is of the filtered reply, a client that asks for `LIST open game=reversi` is told about Reversi tables and nothing else. A table of another game that opens and closes does not change its counter.
- **What the hash covers.** It covers the reply without values that change with the clock. `WHO` carries `idle=secs`, which changes every second, so the hash leaves it out. A reply of `OK =` to `WHO` may hold older idle times than the client's screen shows, and a client that wants them sends the request without its tag and gets the list.
- **No other state.** The server keeps these eight records and nothing else for the lobby. A change to the protocol of a table does not touch them.

A server could keep one counter for the whole lobby and make every client's tag follow it. That is simpler, and a busy lobby then changes the counter whatever the client's filter is. A client with a narrow filter would refresh far more often than needed. The per-query record costs a few dozen bytes for each connection and one render when a client asks, so it is the better trade.

### 2.3 Two parts of one list

A list that is cut into parts (section 6) is one query. The `TAG` line comes in the first part, with the counter of the query when the first part was made, and the later parts come from the same reply. If the lobby changed between the parts, the next tagged request hashes a different reply and sends the list again. So a client that stores the tag of the first part is always on the safe side.

## 3. Waiting for a change

`wait=secs` on a tagged request, from 1 to 30, holds the request until the reply would not be `OK =`, or until the time is up. When it is up, the server answers `OK =`, which says "no change", and the client sends the same request again at once. The client keeps no timer. The server's own clock decides when to ask again.

```
C> LIST^Iopen^Itag=2^Iwait=25
   (25 seconds pass, nothing changes)
S< OK^I=
C> LIST^Iopen^Itag=2^Iwait=25
   (a table opens after 8 seconds)
S< TABLE^I4^Ireversi/1^Istandard^I1/2^Iopen^Iann,-^Iturn=86400
S< TABLE^I9^Imancala/1^Ikalah^I1/2^Iopen^Idee,-^Iturn=3600
S< TABLE^I12^Icheckers/1^Iamerican^I1/2^Iopen^Ieve,-^Iturn=86400
S< TABLE^I15^Ireversi/1^Istandard^I1/2^Iopen^Igus,-^Iturn=86400
S< TAG^I3
S< OK
```

`wait` without a tag is `ERROR SYNTAX`. A connection has one request outstanding at a time, so it has at most one wait.

**How the server checks a waiting request.** The server keeps one number that goes up on any change that could appear in a list: a table made, filled, started or ended, an invitation, a player who comes online or goes offline. This number is not part of the protocol, and a client never sees it. It only says that something may have changed. The server looks at the waiting requests when this number has gone up since the request's last check, and at most every two seconds. A check renders the list, hashes it and compares the hash, as for any tagged request.

**What it costs.** One render for each waiting connection at most every two seconds, while the lobby is busy. An idle lobby costs nothing, since the number does not move. In a test with 400 tables, one `LIST` render took 0.1 to 0.2 milliseconds, and `WHO` for 200 players is of the same size. With 200 connections waiting, the worst case is 100 renders a second, which is about 20 to 30 milliseconds of work in each second. The 8-bit programs' refresh today costs the same render for every connection every 30 seconds. Connections that ask the same query as the same player could share one render in a round, and the first version need not do it.

The request `EVENTS` takes the same option, `wait=secs`, and holds the request until an event comes after its own number `n`, not until a tag changes (table-events.md). This note does not change that.

## 4. Rows and fields

A client with a screen of 22 rows does not need 20 rows of 90 bytes.

**`rows=n`** asks for at most `n` rows in the first part, where `n` is from 1 to `lists.max`. When more rows are left, the reply ends with `MORE n` instead of `OK`, where `n` is the number left (section 6). Without `rows`, the first part holds `lists.max` rows, as today.

**`fields=`** chooses the columns of a `TABLE` line. It is a list of names separated by commas, in the order the client wants them.

| Field | The column |
|---|---|
| `id` | the table's number |
| `game` | the type and version, such as `reversi/1` |
| `rules` | the ruleset's name |
| `fill` | the seats filled and the seats in all, such as `1/2` |
| `status` | `open` or `playing` |
| `names` | the player in each seat, `-` for an empty one |
| `turn` | `turn=secs`, the time for each turn |
| `vis` | `vis=private` for a private table, and nothing otherwise |
| `bot` | `bot=seat,...` when a bot holds a seat |
| `integrity` | `integrity=false` for a table marked so, and nothing otherwise |

The line has the field `TABLE` and then the fields in the order asked. A field that is keyed (`turn`, `vis`, `bot`, `integrity`) is written with its key, and is left out when it does not apply. Without `fields`, the line is the one today. A name the server does not know is `ERROR SYNTAX`. Later changes can add fields, and a client that did not ask for them does not get them.

```
C> LIST^Iopen^Irows=3^Ifields=id,game,fill,names
S< TABLE^I4^Ireversi/1^I1/2^Iann,-
S< TABLE^I7^Igridwords/1^I2/4^Ibob,cy,-,-
S< TABLE^I9^Imancala/1^I1/2^Idee,-
S< TAG^I1
S< MORE^I5
```

The three lines are 25 to 41 bytes each, against 55 to 90 for the whole line, and the `rows=3` reply is about 130 bytes. `INVITATIONS` takes `tag`, `wait` and `rows`. It has no `fields`.

## 5. `WHO`

`WHO` lists the players who are online now. Today it lists them by name, up to `players.online_max` (200), which is 3.4 KB. The new form is `WHO [prefix] [rows=n] [count] [tag=n] [wait=secs]`.

- **Order.** The players with the most recent activity come first, as the lines `PLAYER name idle=secs [bot]` give it, with the name breaking a tie. A client with room for ten names shows the ten players who are about.
- **A prefix.** `WHO an` lists the players whose names start with `an`, in any case.
- **`rows=n`**, with the parts of section 6, so the first part is `lists.max` players unless the client asks for fewer.
- **`count`** answers only `OK n`, the number of players who match, with no lines and no tag.
- **`tag` and `wait`** as for `LIST`. The hash leaves out the idle seconds.

## 6. One way to continue a reply

Today a reply to a long request continues in two different ways.

- On the public port, a client that sent `PAGE bytes` gets a long reply in pages. Each page but the last ends with the line `CNT`, and the client asks for the next page with the request `CNT`.
- `LIST` stops at `lists.max` tables and ends with `MORE n`, which says how many were left out. No request gets them.

The proposal makes one mechanism of it. A reply that is cut short ends with `MORE [n]` instead of `OK`. `n` is the number of items still to come when the server knows it, such as the rows of a list, and is left out when it does not, as in a cut of a long text. The client asks for the next part with the request `MORE`. `CNT` goes away.

**How `PAGE`, `rows` and `MORE` work together.**

- A part ends when it has the number of rows the request named, or when the next line would take it past the number of bytes `PAGE` named, whichever comes first. A line is never split, and a part holds at least one whole line, so a client that names a very small page still makes progress.
- `PAGE` sets a byte limit on every reply of a public-port connection. `rows=n` limits the rows of one list reply on either listener. The extension channel does not take `PAGE`, and it takes `rows` and `MORE`.
- A client reads a part until a line that starts with `OK`, `ERROR`, `ASK` or `MORE`. No data line starts with any of them.
- `MORE` gives the next part with the same rules. The last part ends with the reply's own final line.
- `MORE` with nothing waiting is `ERROR STATE no reply is waiting for MORE`. It counts against the rate limit like any request.
- **Any other request** while a reply is cut short drops the rest, as `CNT` does today, and the new request is answered as usual. A line the server refuses without running it, with `ERROR RATE` or `ERROR NEWLINE`, leaves the rest waiting.

```
C> PAGE^I512
S< OK
C> WHO^Irows=10
S< PLAYER^Iann^Iidle=0
   (nine more PLAYER lines)
S< TAG^I1
S< MORE^I31
C> MORE
S< PLAYER^Ikim^Iidle=95
   (nine more PLAYER lines)
S< MORE^I21
C> WHO^Irows=10^Itag=1^Iwait=20
   (any other request drops what was left of the list)
S< OK^I=
```

**Any page size is valid, and a part may end anywhere.** `PAGE bytes` takes any number from 1 to 65535, and `PAGE 0` still turns paging off. The old least of 512 bytes goes, and so does the rule that the reply to a request that changes something always fits in one page. That rule was there because the server's own event cursor moved when it made a reply, so a reply that was dropped lost events for good. The new model has no such cursor. The client keeps `n`, and a reply that is cut short or dropped loses nothing that it cannot ask for again. A `MORE` can therefore appear at any point of any reply, after any line, but not inside one.

What a client does with a cut reply to a request that has already taken effect:

- **A request such as `JOIN` or `MOVE`.** The request took effect when the server ran it, whatever the client reads. The client can read on with `MORE` to get the final line, or send its next request, which drops the rest. Either way it re-reads the events from its own `n` with `EVENTS`, and they tell it what happened. It does not send the request again.
- **A sign-up or sign-in step.** The reply of a step ends with the `ASK` line that holds the question. A client that sends another request instead of `MORE` drops the question. So it reads on with `MORE` until it has the `ASK`.
- **A reply with a body.** A body may continue on the next part. A client that stops in the middle of one has not read that event, and its `n` stays before it (table-events.md).

**Where `CNT` and `MORE` are mentioned today.** This is the list of places that change.

| Where | What |
|---|---|
| `docs/protocol.md` | line 120 (what a reply is), the `CNT` row of the requests table (line 188), the section Paged replies (lines 239 to 266, with its example), the `LIST` row (the `MORE n` line), and the `PAGE` row |
| `docs/pnp.md` | the `CNT` lines of the sample session for `GAMES` (lines 129 to 179) and `MORE n` in the `LIST` section (line 544) |
| `docs/design.md`, `docs/security-design.md`, `docs/accounts.md` | line 482 of the first, lines 212 to 216 of the second, line 399 of the third (`lists.max`) |
| `parlord/native.py` | `CNT`, `page`, and the comments about them |
| `parlord/core.py` | the request list (line 32), `serve_conn` (line 1524, the line that keeps `sess.rest`), the paged reply code (lines 1700 and 2144 to 2160), `cmd_lst` (`MORE n`, line 2259) |
| `parlord/commands.py` | the code that reads `LIST`'s `MORE n` (line 473) |
| `adapters/common.py`, `adapters/web.py` | the reading of `MORE n` for the count of tables left out (lines 699 and 1059) |
| `tools/pnp_examples.py` | the `CNT` terminator and the recorded `GAMES` session |
| `tests/test_paging.py`, `tests/test_agreement_clients.py`, `tests/test_game_limits.py` | 34 and 4 mentions of `CNT`, and `MORE 5` |
| The 8-bit programs | `src/core/net.c` (7), `net.h` (2), `machine.h` (2), `test/README.md` |
| ParlorNet Play | none |

**Where the old minimum and the one-page rule are used today.** These change too.

| Where | What |
|---|---|
| `docs/protocol.md` | the `PAGE` row and the bullet Asking for pages (the number "from 512 to 65535"), the bullets Requests that change something and Events after a move (the one-page rule, and the reply to `MOVE` cut at the page), and the example with `PAGE 512` |
| `docs/pnp.md` | the paragraphs at lines 127 to 139 (a reply that changes something "always fits in one page"), and lines 180 to 182 (`PAGE 300` refused, "a page holds at least 512 bytes") |
| `tools/pnp_examples.py` | the `PAGE 300` example (line 600) and its note |
| `parlord/native.py` | `PAG_MIN` (line 55) and the comment above it (lines 52 to 54) |
| `parlord/core.py` | the check of the number in `cmd_pag`, the cut of the reply to a move in `unseen` (lines 2711 to 2727), and the comment at line 1700 |
| `docs/security-design.md` | lines 212 to 216, which size the memory a waiting reply holds |
| `tests/test_paging.py` | `MIN = native.PAG_MIN` (line 28), the refusal of numbers under 512 (line 195), and the class that checks that every reply that changes something fits one page at the fewest bytes (lines 5 and 514) |
| `tests/test_agreement_clients.py` | the sign-in reply read at `PAGE 512` (lines 175 to 192), which must now read on with `MORE` until the `ASK` |
| The 8-bit programs | `src/core/net.c`, where the comment at the top says that a request that changes something "always fits one page", `net.h` (`PAG_BYTES`), and `machine.h` |
| ParlorNet Play | none |

## 7. Cancelling a request

Any request that waits or sends a long reply has to be cancellable. A client on a slow line cannot be left with a screen that does not answer.

**The rule.** Only a wait and a long reply are cancelled. A request that changes something finishes first, and the further request is answered after it. While a request that waits or sends a long reply is outstanding, any further request line from the client ends it early. A wait answers as if its time had run out, `OK seq` for `EVENTS` and `OK =` for a tagged request. Then the new request is answered, in order. The client gets one reply for each request, as always.

**`STOP`.** A client that has no next request to send, such as one that leaves a wait because the player pressed a key, sends `STOP`. Its only reply is `OK`, and it ends a pending wait in the same way. `STOP` is valid at any time. With nothing outstanding it is `OK` too, and it is never an error. `STOP` is a new message type, and nothing was ever called `STOP` on the wire.

```
C> EVENTS^I5^I21^IBOARD,CHAT^Iwait=30
   (the player presses Esc after 6 seconds)
C> STOP
S< OK^I21
S< OK
```

**A reply that is being sent cannot be taken back.** The server finishes the line it has started, and a page that it has begun to write goes out whole. A request that cancels a long reply drops the rest of the reply, as the rule above says, and the page already on the line still arrives. So a client sizes `PAGE` to the line, at most about 10 seconds of data in a page. At 300 bit/s that is about 300 bytes, and at 2400 bit/s about 2,400. The protocol sets no least size, so a client may choose any.

**What the core must change.** `cmd_wat` in `parlord/core.py` waits inside the request handler, and `serve_conn` reads the next line only after it has written the reply. A line that comes during a wait sits in the connection's buffer and is read when the wait is over. The change has three parts.

1. **A reader.** `serve_conn` splits into a reader and a handler. The reader reads lines (the public port's `native.Lines`, or `readline` on the extension channel), applies the checks that belong to a line, which are the length, `ERROR TOOLONG`, the line ending and the rate limit, and puts the lines on a small queue for the handler. When the queue holds a few lines, the reader stops reading and the transport's own flow control holds the client back.
2. **A signal.** The reader sets an event on the session when a line arrives while the handler is in a wait. A wait is the sleep inside `EVENTS` with `wait` and inside a tagged request with `wait`. The wait ends when the event is set, as when its time runs out.
3. **Order.** The handler takes lines from the queue one at a time. A reply is written before the next request is run, so the replies come in the order of the requests.

Everything else about a connection stays: the idle time, the time allowance, the notices that go in front of a reply, `ERROR RATE`. The idle time counts from the last line read.

**The same rule for every transport.** The rule is made in the core, for the line protocol, so it is the one rule for all the transports that carry that protocol. The public port has it. The WebSocket bridge relays each text message as a line, so a message sent during a wait reaches the core during the wait. The extension channel has it, so every server extension that holds a core connection and sends a line during a wait can end it. Only the ATP bridge needs something more (section 9). The protocols that old programs speak themselves, such as FIBS and IOS, are translated by the server extensions, and those programs need none of this.

## 8. Rules for clients

These belong in the documentation of each client.

- No lobby refresh starts before the last one has finished.
- A client whose refresh takes longer than the interval starts the next one at once. It never lets refreshes pile up.
- A client stays interactive during any request. The player can press a key, and the client can cancel the request.
- With `wait`, the client never counts time itself. It sends the same request again when the server says `OK =`.
- A client sends the tag it was given, and no other number.
- A client that asks a query for the first time, or after it signed in again, sends no tag.

## 9. Cancelling over ATP

The AppleTalk bridge carries the line protocol in ATP transactions. An early study of the AppleTalk Manager found that a requester can cancel its own pending request, by killing the send request and releasing the transaction. ATP has no message that tells the responder to stop. A cancel for the bridge is therefore a new request, and the bridge's job is to turn it into the core's rule.

**The framing.** The first call opens a session. Its payload is just `OPEN`, and the response holds the session id and the greeting. Every later request payload is `<id> <line>`, and every response starts with the id, once for each message. The four ATP user bytes are not used. A request and its reply are self-contained, and requests do not arrive out of order, because a client sends its next request only after the reply or by superseding the one before. The id is still needed. A plain ATP send uses a new socket for each request, and LocalTalk node numbers can change, so the sender's address cannot name the session.

**Retries.** ATP already tells a retry from a new request. A retry has the same transaction number and the same source socket, and ATP's exactly-once service answers it from the saved response. A retry keeps its socket, and only a new request gets a new one. One case is left. A retry can arrive after the responder dropped its saved response, which the Phase 1 release timer does after 30 seconds, and then the request runs a second time. The protocol handles it with a rule and not with a number.

- A client uses an ATP timeout of under about 10 seconds for a request that changes something, so that its retries fall inside the time the response is kept.
- A client uses the long timeouts only for waits, which are safe to run twice.
- If the reply to a move is lost for good, the client asks for the events from its own `n` to see whether the move took effect, as table-events.md says. It does not send the move again.

**Superseding.** A next request always cancels a pending wait or long reply, and never a request that changes something. The client kills its pending ATP request locally and sends the next request, the new line or `STOP`, as a new transaction. The bridge sees a new request on a session that has a wait outstanding. It does three things.

1. It relays the new line to the TCP connection. By the core's rule, this ends the wait early.
2. It keeps the wait's reply, which the core sends first, as the saved response of the old transaction, in case that transaction is repeated. Nobody reads it, since the client killed the request.
3. It returns the new request's reply as the response to the new transaction.

The response of one ATP transaction holds at most 4,624 bytes, which is eight packets of 578. A bridge sets `PAGE` for the connection so that a page fits it, and the client's `MORE` is one transaction for each page.

So the rule that any further request line ends an outstanding wait is what every transport uses. ATP needs nothing on top of it but the framing above. How the old `.ATP` driver behaves when a client kills a request and sends another has not been tried.

## 10. What changes where

Sizes are small (a few lines in a few places), medium (a module's request handling) and large (many call sites, or a module whose structure depends on the old behavior).

| Place | What changes | Size |
|---|---|---|
| `docs/protocol.md` | the `LIST`, `INVITATIONS`, `WHO` and `PAGE` rows, a new `STOP` row and `MORE` row, the Paged replies section, a new section for the tag and the wait, the rules for clients | large |
| `parlord/core.py` | the reader and handler (`serve_conn`), the record of list queries, the dirty number, the checks of waiting requests, `rows` and `fields` in `cmd_lst`, `cmd_who`, `cmd_ivl`, `STOP`, the `MORE` request | large |
| `parlord/native.py` | the page cut and `MORE` in place of `CNT` | small |
| `parlord/commands.py` | the reading of `MORE n` | small |
| `adapters/web.py`, `adapters/common.py` | the count of tables left out | small |
| Every server extension that polls `LIST`, `INVITATIONS` or `WHO` | none required. A request without a tag works as before. Adding `tag` and `wait` is a saving, and the longest lobby polls are the telnet, web and Play lobbies. | small each, optional |
| The AppleTalk bridge | the framing (`OPEN`, `<id> <line>`), the saved reply of a request that was superseded, and the timeouts a client uses | medium |
| `tests/` | new tests for tags, waits, rows, fields, `MORE`, `STOP` and the reader. The paging tests change from `CNT` to `MORE`. | large |
| The 8-bit programs | `lobby.c` uses `tag`, `wait`, `rows` and `fields`, drops its 30-second timer and its tick count, and stays interactive while a wait is out. `net.c` reads `MORE` in place of `CNT`. | medium |
| ParlorNet Play | nothing in its own repository today | none |

## 11. Staging and open questions

**Staging.** The change is one coordinated cutover, and this note follows the plan in section 7 of [table-events.md](table-events.md). The work is prepared on an integration branch named `protocol` and deployed with everything else when nobody is online, and the database starts empty. The names of every message type in this note, `MORE` and `STOP` among them, change with all the others, and the old word `CNT` is gone. Inside the preparation the parts go in this order. The reader and `STOP` come first, because every other part relies on a wait that can end. Then come `MORE` with the paging tests, and the tag, the wait, `rows` and `fields`. Each step is tested by its own tests and by the existing lobby tests.

**Open questions.**

- **How far `MORE` reaches.** Today `LIST` stops at `lists.max` for the others' tables, and `MORE n` only says how many were left out. Recommendation: let `MORE` reach every row the list would have had without the limit, with each part at most `lists.max` rows. The limit then bounds a part and not the list.
- **`WHO` with a prefix and `count`.** A name can start with `count`, so `WHO count` is ambiguous, and a prefix that is positional reads differently from the options. Recommendation: `WHO prefix=an` and `WHO count=1`, so every optional field is an option.
- **The order of `WHO`.** The new order, by activity, differs from today's order by name. Recommendation: use the new order, since a client that wants names sorts them itself, and a short screen shows the players who are about.
- **Sharing a render.** Waiting connections that ask the same query as the same player could share one render in a round. Recommendation: leave it out until the render of a busy lobby shows in the server's load.
- **The ATP driver.** A kill followed by a new send has not been tried on the old driver. The bridge can keep to plain requests and replies until it has been.

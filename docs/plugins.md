# Game plugin interface

A plugin is a program the server talks to over stdin/stdout, one JSON object per line, shared by all tables of its type. Calls are stateless, so a crashed or restarted plugin loses nothing. JSON suits this link because both ends are modern machines. The protocol for 8-bit clients is in protocol.md.

## Processes

Each game is a directory under `plugins/` holding one of:

- **`plugin.py`**, a Python plugin. All of them are served by one process, the plugin host (`parlord/pluginhost.py`). It imports each plugin on its first request as a module of its own (`importlib`, named `parlor_plugin_NAME`, so plugins never share names) and answers through the module's `OPS` table, a dict from op name to a function of the request (the same table the plugin's own main loop uses). Every request to the host carries `"game": NAME`, the plugin's directory name, which the host removes before handing the request on. Otherwise requests and replies are those below. A plugin that raises, or cannot be imported, answers `{"error": ...}` for that call while the host goes on serving the others. A plugin's prints go to stderr, and it reads nothing from stdin, since the requests are the host's. A hosted plugin imports only the standard library, so it cannot import modules of its own beside it.
- **`plugin`**, an executable in any language. It runs in a process of its own, speaking the protocol below with no `"game"` field.

A `plugin.py` runs in a process of its own, `python3 plugin.py`, like an executable, when its `info` has `"process": "own"`, when it has no `OPS` table, or when the host cannot get its `info`. Every shipped plugin is hosted, and each still runs alone with `python3 plugin.py`. Every shipped plugin also answers `say` (below).

The core asks every plugin for its `info` once, at start-up (one start of the host for all the Python plugins, one start of each plugin of its own), and keeps it. Listing the games (`GAMES`) and creating tables need no running process. A process is started on the first call that needs it and stopped once it has had no call for `plugins.idle` seconds (default 600, set in the admin store or the settings file, or with `--plugin-idle` on parlord's command line) while no table of its games is being played. A call that fails, or gets no reply within 5 seconds, kills the process (the host, for a hosted plugin) and is tried once more in a new one.

## Lines

At the JSON interface a line is a list of strings. This holds for the lines of a view (`wire` and `geometry`), for every event (`events`), for the end of a game (`end`) and for a move (`moves`, and the `move` of a request). The first element of an event is its kind.

- Every element is a string. A number is its digits, and an empty field is an empty string. No element is a nested list, and no element holds a TAB.
- The core converts each element as external text (protocol.md, Writing a line). Each TAB in an element becomes four spaces, and in a line of a view every other character that is not printable ASCII becomes a space. Then the core joins the elements with TABs when it frames the line, so the framing is valid whatever a plugin does. A plugin never joins words itself.
- The status text of a view, the `say` text and an error text stay single strings. The core puts each in one field.
- A plugin's `view` returns the typed fields of its type spec, not a rendered board. The type specs (docs/types/) write a line with spaces between its fields.

In this page, an example line such as `["PUT","0","d3","FLP","d4"]` is the list, and the type specs write the same line as `PUT 0 d3 FLP d4`.

## Requests

Server to plugin, each answered by one line. Every request for a table carries `"rules"` (the table's ruleset name from the plugin's `info`), so a plugin with several rulesets knows which one applies. `new` also carries `"players"` (the table's seat count, from the game's minimum to its maximum, chosen with `players=n` on `NEW`).

| Request | Reply |
|---|---|
| `{"op":"info"}` | `{"type","ver","name","rules":[...],"min","max","options":[...],"flags":[...]}`, with `"process":"own"` for a `plugin.py` that needs a process of its own, `"say":true` for a plugin that answers `say`, `"typed":true` for one that answers `typed`, `"geometry":true` for one that answers `geometry`, and `"log":[lines]`, lines for the operator that the core writes to its log as `parlord: plugin NAME: line` when it reads the info (Grid Words says there which ruleset files it read and why it left any out) |
| `{"op":"new","players":n,"options":{},"seed":int}` | `{"state":...,"events":[event, ...]}` or `{"error":"reason"}`. The events are the ones that start the game, such as `["NEXT","0"]`. |
| `{"op":"view","state","seat"}` | `{"wire":[line, ...],"geometry":[line, ...],"status":text,"data":{...}}`. The type's view lines for the seat (`-1` for a watcher) as lists of strings, the lines of its static geometry, and the same state as JSON for modern clients. The request may also have `"open":true`, which the core sends for a server extension at a table marked `integrity=false` (the flag `O` of `EVENTS`, [protocol.md](protocol.md)). A game with racks then gives a seated player every rack and the bag as well (Grid Words' `RK` and `BO` lines). A plugin with nothing hidden ignores it. |
| `{"op":"moves","state","seat"}` | `{"moves":[move, ...]}`, each move a list of tokens. The core calls it only for the flag `M` of `EVENTS`, while the game runs. A game with the flag `nomoves` has no move list, and clients use `CHECK`. |
| `{"op":"apply","state","seat","move":[tokens],"check":bool}` | `{"state","events":[event, ...],"end":[fields]?,"tied":[seats]?,"staged":"more"\|"done"?}` or `{"error":"reason"}`. With `check` nothing is changed and `{"info":text}` is returned. `end` is optional and ends the game. `tied` is optional, with an `end` that is a draw: the seats that share it, for the scores (protocol.md, Scores). Without it the core takes the seats still playing with the top score the result lists, or every seat still playing. Cannon Fire sends it, since its last tanks share a draw whatever their points. `staged` is for a game with the flag `staged`: `"more"` while the turn goes on and `"done"` when it is complete. The core answers the player `OK more` or `OK done` from it. |
| `{"op":"say","rules","seat","events":[event, ...]}` | Optional, for a plugin whose info has `"say":true`. It answers a turn in a few words, `{"say":"played FRAULEIN for 65"}`, in the past tense and without the player's name, at most 60 printable ASCII characters (the core cleans and cuts it). The core asks it once a turn is over, with every event the turn made, from its first step to its end (`BOARD` and `TURN` are not among them), and the seat that played it. The text goes into the turn's `TURN` event and record (`EVENTS`, `FEED`, [protocol.md](protocol.md)), which anyone may read, so it is worked out from those public events only, never from the state. `""` says nothing. Events of other seats in the list (the next player's roll) are not the turn's own. |
| `{"op":"typed","rules","state","seat","words":[...]}` | Optional, for a plugin whose info has `"typed":true`. It says what a move typed on a command line means ([protocol.md](protocol.md), Commands). `words` is the line after its slash, split at spaces, as typed (`/h8 across QUIZ` is `["h8","across","QUIZ"]`), and `seat` is the seated player who typed it, at a running game. The reply is `{}` when the words are no move of this game, `{"move":[tokens]}` to play those tokens as `MOVE` does, `{"step":"undo"}` or `{"step":"end"}` for `UNDO` or `END` in a staged game, `{"say":text}` to answer in words and play nothing (a check), or `{"error":text}` for a refusal. Texts are sentences for the player. A move or a step may add `"ask":"pass"` or `"ask":"end"` when it gives up the turn or ends a turn that won't count, so the core asks first, and `"what"`, a verb phrase for the core's refusal when the move is refused ("You can't roll. ..."). No reply answers an offer. Those words are an error that says the offer is answered in its dialog. It changes nothing, and the core plays the move with `apply` as for any other. |
| `{"op":"geometry","rules","players","options"}` | Optional, for a plugin whose info has `"geometry":true`. It answers `{"geometry":[line, ...]}`, a ruleset's static geometry without a game, the same lines `view` gives for a table of that ruleset, or `{"error"}`. The core asks it for the static data of a table when it makes the table, and for the request `RULES` ([protocol.md](protocol.md)). Grid Words answers it, since each of its rulesets has its own board and tiles. |
| `{"op":"drop","state","seat","why":"resign"\|"timeout"}` | Only for a plugin with the flag `drop`. One seat leaves a running game and the others play on. Answered like `apply`: `{"state","events":[event, ...],"end":[fields]?,"tied":[seats]?}` or `{"error"}`. The events include `["GONE","seat","why"]`, and `end` comes when one seat is left. |

The core does not call an op `result`. A plugin may answer one for its own tests.

The flags in `info` are `staged` (turns of several steps, `UNDO` and `END`), `nomoves` (no move list, so clients use `CHECK`) and `drop` (the plugin answers `drop`). The core calls `drop` when a player resigns (`RESIGN`) or runs out of time while more than two seats are still playing. It records the seat as gone (no more `MOVE` or `RESIGN` from it) and keeps the table running. With two seats left, or when `drop` answers an error, the game ends for everyone as for any other game (`END resign seat`, `END timeout seat`).

## Events

A plugin's `events` are the deltas of a move, as lists of strings, and the first element of each is the event's kind. The core adds each one to the table's events, in order, with the next number. A game's own kinds are such as `PUT`, `SOW` and `FIRE`, and each type spec lists them.

- **Reserved kinds.** A plugin may not use `RULES`, `BOARD` or `TURN` as the kind of an event. The core makes those itself. A kind is made of letters and digits.
- **`NEXT seat`.** The event that says the turn passed to a seat is `["NEXT", seat]`. The core starts the seat's clock at it and makes the notice for the player. The name `TURN` belongs to the record of a turn that was played, which the core makes.
- **The end.** The plugin's `end` is a list of strings, the fields of the result, such as `["win","0","5-2"]` or `["draw","4-4"]`. The core makes the `END` event as `END` and those fields.
- **`say`.** The events of a turn that the core hands to `say` are the plugin's own events and the `END` it made. They never include `BOARD` or `TURN`.
- **What the core adds.** Around the plugin's events the core makes `RULES`, `JOIN`, `CLIENT`, `LEAVE`, `START`, `TURN`, `CHAT`, `INVITE`, `UNINVITE`, `GONE` for a seat that left, `INTEGRITY` and `BOARD` (protocol.md, Events).

Every event a plugin returns is public. A reader who may not see one gets a placeholder for it, so a plugin never makes an event that names something hidden. The one event that names tiles is Grid Words' `ADJ`, which comes at the end of a game and names each seat's remaining rack, public by then.

## How the core makes `RULES`

The first event of a table, `RULES`, holds the ruleset's static data as its body, and the request `RULES type rules` gives the same lines. The core makes them once, when it makes the table.

- When the plugin's info says `"geometry": true`, the core calls the `geometry` op for the ruleset, with the table's seat count and options. Grid Words does this. For the request `RULES`, which has no table, the core gives the game's minimum seat count and no options.
- Otherwise the core takes the geometry lines of the `view` it gets for a new game of that ruleset (the `new` state, seat `-1`).
- A plugin with no static data gives no geometry lines, and the body of `RULES` is empty.

The static data of every game but Grid Words depends on the table's options (the size of a board, the width of the arena), so a client may not use a cached copy for those unless it has read the same table's `RULES`.

## How the core makes a `BOARD`

After every `apply`, every `drop`, the events that end a game and every change of the table that alters what a reader sees (the `INTEGRITY` mark of a running game), the core makes one `BOARD` event:

1. For each seat and for a watcher, it renders the base lines with `view` and compares them, with the status, the bot seats, the integrity mark and the seat to move, with the last ones. The seats whose view is the same are the quiet seats.
2. It adds the event `BOARD` with the next number.
3. It stores the plugin's new state under that number as a row of the stored states (protocol.md, Storage), with the quiet seats. The state holds every rack, the bag and the seed.
4. When a reader asks, the core renders the lines for the reader's seat from the newest state and adds `BOT`, `CLK`, `S` (with the core's own `Game over` text when the server ended the game), and the optional `M`, `CLIENT` and `INTEGRITY` lines. A table with many watchers renders one body for all of them.

A seat that is quiet for a `BOARD` gets a placeholder for it. The case this is for is Naval Combat, where a player who places ships makes moves with no event and no change in the opponent's lines.

The core makes a `BOARD` after every step of a staged turn, undo included.

## Rules

- Calls are pure functions of their arguments. The state is opaque to the server, which stores it and hands it back. In particular `view` is a pure function of the state, the seat, the rules and the `open` flag. The core calls it for every seat and for a watcher at every board update, and it may call it again for the same state.
- All randomness comes from the seed in state, so games replay and tests are reproducible. The core draws each table's seed from the system's secure generator, 63 bits wide. A plugin keeps it in the state and never puts it in a view or an event ([design/trust.md](design/trust.md)).
- A plugin needs no network or filesystem access, so the server can sandbox it.
- The tests of a plugin are in `tests/`, in `test_<game>.py` for every game but Reversi, whose plugin is tested in `tests/test_core.py` and `tests/test_adapters.py`. `tests/test_cannonfire.py` holds a recorded game, the conformance vector of the Cannon Fire type spec.
- The web and telnet renderings of each type are its frontend module in adapters/games/. games-howto.md says what a new game adds.

# Chat commands

Some services give players a chat-style console: a box where they type lines to the server. On these consoles the same commands work the same way, with one meaning and one help text each. Any frontend can also send a command line to the core with the request `COMMAND`, which runs these commands too ([protocol.md](protocol.md), Commands).

## The commands

| Command | What it does |
|---|---|
| `/list` | your games of this kind, with the table, the opponent, whose move it is and the time left, then the open tables where someone waits for a player |
| `/resume [table]` | brings a running game back, the first one when no table is given |
| `/resign [table]` | resigns the game you are playing, or the table given. It asks first: type `/resign` again within 30 seconds to resign, or `/resign TABLE yes` to resign at once |
| `/invite NAME` | invites a player to a game. The bot is a player too: `/invite bot` plays the bot at a table of your own |
| `/uninvite NAME` | withdraws an invitation to the table you are at |
| `/open` | opens a table anyone can join |
| `/join TABLE` or `/join NAME` | sits you down at an open table, given its number from `/list` or the name of the player waiting there. No invitation is needed. If NAME has invited you, it takes that invitation, as `/accept NAME` does. `/join bot` sits you down at the bot's open table of the game (docs/bot.md, Open tables), and where the bot waits at tables of several games, it names them with their numbers |
| `/close` | closes your open table |
| `/accept NAME` | takes NAME's invitation, as `/join NAME` does |
| `/decline NAME` | refuses NAME's invitation |
| `/who [NAME]` | lists the players online, leaving out the players who appear offline (`/privacy appear offline`). With a name, tells about that player: online, idle or not online, the machine they prefer to play on (their profile), and their tables as `/tables NAME` lists them |
| `/tables NAME` | lists the tables where NAME sits: open ones where they wait, with `/join TABLE` when you could sit down there, and the games they are playing, which you can watch elsewhere. It lists at most 20 tables besides your own, then says how many more there are |
| `/top` | shows the first five of the leaderboard with their points, and the note that any score is easy to get on a public server, since the leaderboard is meant for conferences, festivals and LAN parties |
| `/score [NAME]` | shows your score, or NAME's: the points, the wins, draws, losses and resignations, and the rank on the leaderboard |
| `/privacy` | shows your privacy options. `/privacy invites known` accepts invitations only from players you have shared a table with, and `/privacy invites anyone` accepts them from everyone, which is the default. `/privacy stats hidden` stops the server showing your statistics to other players (the leaderboard, your profile and the activity), and `/privacy stats shown` shows them again, which is the default. `/score NAME` for a player who hides theirs says "NAME does not show their score." `/privacy appear offline` makes other players see you as offline while you are signed in, and `/privacy appear online` shows you as online again, which is the default. You can still play and chat, and the players at a table you sit at still see you there. `/who` still lists you, with a note that other players do not see you. The options are explained in [accounts.md](accounts.md), Privacy options and Appearing offline. On a server that emails players about invitations, `/privacy` also shows whether it does, and `/privacy mail off` stops those emails and `/privacy mail on` brings them back (Invitation mail in the same document). Elsewhere the mail option is not listed, and `/privacy mail on` gets the usage line |
| `/say TEXT` | says a line at the table you are at. It is for a command line, since on a chat console every line without a slash is said anyway |
| `/phrases` | lists the phrases the server allows in chat, numbered, when it uses set phrases (Chat modes, below). Where chat is free, it says so, and where chat is off, it says that |
| `/report [NAME] [TEXT]` | tells the operator about a player or a problem, at once. If the first word is a player's name, that player is the one reported and the rest is why. If it is not, the whole text is why, and no player is named. The text may be left out. The server reads the last 30 chat lines of your table itself, with who said each, so you need not copy anything. Away from a table it uses the table you were at last. You may send 10 reports an hour. It answers "Your report was sent." |
| `/ignore NAME` | leaves NAME's chat out of what you see and turns down NAME's invitations for you. You can ignore as many players as you like, up to a limit the operator sets (200 by default). Past it, `/ignore` is refused and says to use `/unignore NAME` to make room |
| `/unignore NAME` | stops ignoring NAME |
| `/ignored` | lists the players you ignore |
| `/motd` | shows the message of the day |
| `/terms` | shows the terms and privacy statement as text, or says that the server has none. A long one comes a screen at a time where the console pages, as telnet does with `-- more --` |
| `/time` | shows how long you have been signed in and the server's time in UTC: "Signed in 12:34. Server time 21:05 UTC." From an hour on, the time signed in has hours too (1:02:05), and the two sentences then take a line each, so each fits a 40-column screen. Before signing in it shows the server's time alone. When the connection has a time limit (protocol.md, Time allowance), it says each limit as a sentence of its own: "This call has 63 minutes left. You have 40 minutes left this month." When the parlor's own time for the month is the shortest, it adds "The parlor's month has 10 minutes left." Each sentence is wrapped to fit 40 columns. |
| `/signin NAME PASSWORD` | signs in, on a console that signs in through chat |
| `/quit` | signs out; `/bye` does the same |
| `/help` | lists the commands this console offers |

## Chat modes

The operator sets what players may say with the setting `chat.mode` (docs/accounts.md, deploy/README.md). It applies to every free-text channel: the chat at a table and the chat boxes that a server extension carries itself, such as Outland's lobby talk, FIBS's `say`, `tell`, `whisper` and `shout`, DOoM's say and page, the tells of IOS and ICDS, and the message windows of the programs on the other extensions. They all ask the core's one check (`chat_check`), so no mode can be left out. `/report` takes free text in every mode.

| Mode | What goes through |
|---|---|
| `open` | any line of up to 56 printable ASCII characters. This is the default, so a closed event or a private server needs no setup |
| `preset` | only the phrases of a numbered list. A line that is only a number N says phrase N, and a line that matches a phrase, in any case, says that phrase. Every other line is refused with a private answer, "Chat here uses set phrases. Type /phrases to see them." The chat event carries the phrase's own text, so every client shows it as it shows any chat line |
| `off` | nothing. A chat line is refused with "Chat is turned off on this server." |

The 20 phrases that come with ParlorNet are, in this order: 1 Hello!, 2 Good luck!, 3 Have fun!, 4 Thanks for the game!, 5 Your turn., 6 Take your time., 7 One moment, please., 8 Are you still there?, 9 I have to go now., 10 Rematch?, 11 Nice move!, 12 Well played!, 13 Good game!, 14 Oops!, 15 Yes., 16 No., 17 Maybe., 18 Sure!, 19 Thank you!, 20 You're welcome. The operator can replace them with a file `phrases.txt` in the site directory (up to 40 phrases of at most 56 characters, one a line).

`/phrases` lists them with their numbers, several to a line so they fit a small window. In preset mode `/say 3` says phrase 3, and so does a chat line that is only `3` in a chat box. A bare number is never a move: moves are typed after a slash (`/d3`), or in plain mode on telnet a line that is a move is played before it is said, and `/say 3` says the phrase there. A program that wants a picker asks with `CHATMODE` ([protocol.md](protocol.md), Chat modes), and the greeting's `CHAT=` field says the mode. The bot's own lines are not held to the mode. A muted player's chat is refused in every mode, and a refused line is never seen by anyone else.

**`/report` and `/ignore` are invisible to the other players.** Nobody at the table sees a report or an ignore, no event, view or list shows it, and the player you report or ignore is never told. The answer is a private line to you alone. A player you ignore still sees their own chat lines and invitations as usual, and an invitation you turn down looks to them exactly like a decline you made yourself. Chat from a player the operator has muted is refused with "Your chat is turned off." and no one sees it. Muting and the operator's side of reports are in [accounts.md](accounts.md).

A line that starts with `/` is a command, and anything else is chat. A command a console does not offer gets the answer "Not available here.", sometimes with a pointer to the client's own way of doing it.

Without invitations, a game takes three steps: one player types `/open`, the other types `/list` to see the open tables with their numbers and who waits at each, then `/join 12` or `/join dan` to sit down.

`/invite NAME` plays NAME. If NAME has invited you already, it takes that invitation, and if NAME waits alone at an open table, it sits you down there. Otherwise it opens a private table and invites NAME to it.

Every console says what each player plays with, where their program said so ([protocol.md](protocol.md), Clients and machines). When someone sits down at your table, the line says it: "ann sits down with GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh Plus." When you sit down with someone, `/join`, `/accept` and `/invite` say it too: "You sat down at table 12 with ann, who plays with GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh Plus." `/list` and `/tables` put it after each waiting player's name, as "dan (with Netscape Navigator 3.0 on a Macintosh) waits for a player", and a player who plays on from another program is told with a short line, "ann now plays with RSCARDS 5.02 on an IBM PC." A console that cannot show a long line cuts it at a word, and leaves the machine out first. Where nothing is known, nothing is said: a player whose program named nothing, and a private table's players for anyone who is neither seated there nor its creator. Where the program shows a join its own way, as Outland's challenge, Awale's acceptance or the match line of ICDS, the parlor adds a line of its own after it, such as "ann plays with GameMaster 1.0.0 on a Macintosh Plus."

## Which consoles have which

| Console | Commands |
|---|---|
| Outland Backgammon, the lobby chat | `/list`, `/resume`, `/open`, `/close`, `/decline`, `/who`, `/tables`, `/top`, `/score`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/motd`, `/time`, `/help` |
| Outland Reversi, public talk | `/list`, `/resume`, `/open`, `/close`, `/decline`, `/who`, `/tables`, `/top`, `/score`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/motd`, `/time`, `/help` |
| NetBoxes, the chat window | `/list`, `/resign`, `/invite`, `/open`, `/join`, `/close`, `/accept`, `/decline`, `/who`, `/tables`, `/top`, `/score`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/time`, `/quit`, `/help`; `/open` and `/invite` take a size (`7x4`), and `/open` 3 or 4 players |
| batnav, the client's Send Message window | `/list`, `/resign`, `/invite`, `/open`, `/join`, `/close`, `/accept`, `/decline`, `/who`, `/tables`, `/top`, `/score`, `/privacy`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/time`, `/signin`, `/quit`, `/help` |
| NetLuff, the program's chat box | `/list`, `/resign`, `/invite`, `/open`, `/join`, `/close`, `/accept`, `/decline`, `/who`, `/tables`, `/top`, `/score`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/time`, `/signin`, `/quit`, `/help` |
| Networdz, the Chat window | `/list`, `/resign`, `/invite`, `/open`, `/close`, `/accept`, `/decline`, `/who`, `/tables`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/time`, `/signin`, `/quit`, `/top`, `/score`, `/help` |
| Worthy Opponent, the Talk window (F6) | `/list`, `/resign`, `/invite`, `/open`, `/join`, `/close`, `/accept`, `/decline`, `/who`, `/tables`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/time`, `/signin`, `/quit`, `/top`, `/score`, `/help`; `/draw` and `/nodraw` for Checkers' draw offers |
| Awale, Write to group (typed with `!`) | `!list`, `!resign`, `!invite`, `!open`, `!join`, `!close`, `!accept`, `!decline`, `!who`, `!tables`, `!top`, `!score`, `!phrases`, `!report`, `!ignore`, `!unignore`, `!ignored`, `!motd`, `!terms`, `!time`, `!signin`, `!quit`, `!help` |
| RSCARDS, the lobby's bottom line | `/list`, `/resume`, `/invite`, `/open`, `/join`, `/close`, `/accept`, `/decline`, `/who`, `/tables`, `/top`, `/score`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/quit`, `/help`; `/invite` and `/open` make a table of the game whose name was clicked |
| RSCARDS, a game's bottom line | `/list`, `/resign`, `/invite`, `/who`, `/tables`, `/top`, `/score`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/help`, `/quit` |
| Telnet, the lobby's command line | the commands of the command request (below), run on the server, and telnet's own `/help`, `/resume`, `/watch`, `/password`, `/machine`, `/activity`, `/keys` and `/tutorial`. `/open` alone asks for the game, its rules, the players, the time per turn and who can sit down (anyone, or the players you invite for a private table), as N does. `/quit` and its words `/q`, `/bye`, `/logout`, `/exit` and `/logoff` ask to sign out. In the plain lobby the slash may be left off |
| Telnet, a table's command line and chat screen | the commands of the command request and a typed move such as `/d3`, run on the server at that table, and telnet's own `/help`, `/leave`, `/redraw`, `/tutorial` and the game's few commands for its screen, such as `/sort`. On the chat screen a line without a slash is said to the table. The `!` key opens the command line with `/report ` typed, and Tab does the same on the chat screen, so the reason follows it |

The chat consoles of the other services do not offer `/privacy`. Their players change the options on the web, in telnet or in Play, and the options still apply to everything those players do, because the core decides them.

Outland's lobby offers no `/terms`, because its list of commands is one notice of at most 200 characters and has no room for another word.

Telnet opens its command line with the `/` key, in the lobby and at every table, and sends each line with `COMMAND`. A table's offers, such as a double or a draw, and the questions that ask first, such as resigning, are dialogs on telnet with the server's words, so they are never answered from the command line.

RSCARDS's consoles have no `/time`: RSCARDS front ends, like GameMaster, run on machines with clocks of their own, and nothing changes for them.

The Outland lobbies leave out `/ignored`, because their commands must fit one 200-character notice. In Outland, invitations are made and answered in the client's own windows: pick a player in the list and click Invite, or answer the invitation's dialog. Inviting a player who waits at an open table sits you down there. `/invite`, `/join` and `/accept` say so, and `/list` names the player waiting at each open table. Outland's `/open` table is for players on the web and by telnet, and someone who sits down there reaches the Outland player as a challenge. A game is resigned in its own window, so the lobbies have no `/resign`.

GameMaster has no console. [ParlorNet's own rulebook](http://docs.parlornet.org/parlornet-rulebook.html), which a Mac needs to play GameMaster on a parlor, has a window instead. Its Opponent menu stands for `/invite bot` (Bot), `/open` (Wait for opponent), `/who` (the players online it lists) and `/invite NAME` (a player, or Other...). Its Your games tab and Resume are `/list` and `/resume`, its All games tab and Join are the open tables of `/list` and `/join`, and Sign out and an invitation's Accept and Decline are `/quit`, `/accept` and `/decline`.

In batnav's clients, the player sends each command as a message (Send Msg, or Enviar Mensaje in the Windows client), and signs in with `/signin NAME PASSWORD` first. A command may also start with a backslash, `\invite bot`, because the ncurses client's message field takes the slash key as a backspace; its player sees the commands written that way. A table's game starts when every fleet at it is ready, so the clients' own Start button only says what the game waits for.

Awale refuses a chat line that begins with `/` ("Illegal character."), so in Awale every command begins with `!` instead, and the parlor's answers show them that way. Awale's own Challenge, Accept and Decline buttons do what `!invite NAME`, `!accept NAME` and `!decline NAME` do, and Cancel game resigns.

## Services with their own commands

These services keep the commands their clients were written for, since the clients send and read them:

- FIBS (MacFIBS, FIBS/W, xfibs and others): `invite NAME`, `join NAME`, `decline`, `who`, `motd`, `bye`. `invite bot` plays the bot.
- DOoM (BobGrid, MUD clients): `invite`, `accept`, `decline`, `who`, as DOoM's help describes them. `invite bot` plays the bot.
- IOS (Reversi The Eclipse): `match NAME`, `accept`, `decline`, `who`.
- ICDS (xcheckers, telnet programs): `match NAME` (`match bot` plays the bot), `accept`, `decline`, `who`, `quit`, as on FICS. Lines that start with `/` take the shared commands as well: `/list`, `/resign`, `/invite`, `/open`, `/join`, `/close`, `/accept`, `/decline`, `/who`, `/top`, `/score`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/time`, `/quit` and `/help`.
- The web: buttons and forms. The web's pages have no typing line at a table, so a report from them goes through the report form at `/report.htm`, which says that `/report` at a table is easier. The footer of every page links to it, unless the operator turned the link off with `web.report_link`. The form has a checkbox, "This may be illegal", which `/report` does not have.

## The command request

`COMMAND [table] /line` runs a command line for any frontend, as the player typed it ([protocol.md](protocol.md), Commands). It offers `/list`, `/resign`, `/invite`, `/uninvite`, `/open`, `/join`, `/close`, `/who`, `/tables`, `/top`, `/score`, `/say`, `/phrases`, `/report`, `/ignore`, `/unignore`, `/ignored`, `/motd`, `/terms`, `/time`, `/quit` and `/help`, and at a table where the player sits, a typed move such as `/d3`. At the open table where the player waits, `/invite NAME` invites NAME there. `/open` and `/invite` take a game after their other words, as in `/open reversi`. `/resign` and `/quit` answer with a dialog to open, and its Yes confirms them. `/accept` and `/decline` answer that an invitation is answered in its own dialog, since no command answers an offer ([design.md](design.md), the principles).

## For server extensions

`parlord/commands.py` holds the set: the parsing, the help lines and the commands that need only the core. The core runs it for `COMMAND`, and `adapters/chatcmd.py` gives it to the consoles, with the lines that tell a console's player what each player plays with. A console gives it a way to show lines, a way to send requests to the core, the player's name and the commands it offers, and handles the commands that depend on its own client itself. The module's docstring describes the interface.

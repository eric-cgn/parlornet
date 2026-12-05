# Protocol declarations

Each server extension tells the core which protocol it serves, and the core lists what is connected. The web site's Protocols page, the welcome page's Other ways in, and any other frontend that wants to say "this server speaks these protocols" read that list instead of keeping a table of their own. The requests are in [protocol.md](../protocol.md#services-service-services).

## What is declared

A protocol is declared by its key, the port players connect to, a name and a one-line description:

| Key | Declared by | Name | Description |
|---|---|---|---|
| `HTTPS` | Play extension | ParlorNet Play | The modern client for today's browsers and phones |
| `HTTP` | web extension | HTTP and HTML 3.2 | HTML 3.2 pages for any browser with tables and forms |
| `PARLORNET/1` | the core itself | ParlorNet protocol (PARLORNET/1) | ParlorNet's own protocol, for programs written for it |
| `TELNET` | telnet extension | Telnet with ANSI escape codes | Full-screen menus and boards for terminal programs |
| `IOS` | IOS extension | Internet Othello Server (IOS) | Reversi for clients of the Internet Othello Server |
| `FIBS` | FIBS extension | First Internet Backgammon Server (FIBS) | Backgammon for vintage FIBS clients |
| `OUTLAND` | Outland extension | Outland | Backgammon and Reversi for the Outland Gateway on Macs |
| `DOOM` | DOoM extension | DOoM crossword-game server | Grid Words for DOoM clients: BobGrid and telnet |
| `AWALE` | Awale extension | IRC, for Awale | Mancala (Oware rules) for Awale 2.x on Macs |
| `NETWORDZ` | Networdz extension | Networdz, for Networdz 2.0 on Windows | Grid Words for Networdz 2.0 on Windows |
| `GAMEMASTER` | GameMaster extension | GameMaster | Nine games for GameMaster on 68k Macs |
| `NETSPROCKET` | NetSprocket extension | NetSprocket, for NetBoxes | Dots and Boxes (NetBoxes) |
| `BATNAV` | batnav extension | Batalla Naval (batnav) | Naval Combat for the batnav clients of 1995-98 |
| `ICDS` | ICDS extension | Internet Checkers and Draughts Server (ICDS) | Checkers for xcheckers and other ICDS clients |
| `NETLUFF` | NetLuff extension | NetLuff, for the Mac's NetLuff 1.4 | Five in a Row for NetLuff 1.4 on Macs |
| `WORTHY` | Worthy Opponent extension | Worthy Opponent, for DOS by modem | Reversi, Checkers, Five in a Row for Worthy Opponent DOS |
| `RSCARDS` | RSCARDS extension | RSCARDS, for GEnie's graphics front ends | Ten games for GEnie's RSCARDS front ends, by modem |

Each extension holds its own triple as `PROTOCOL` in its module; the port comes from its arguments (`--public-port`, else `--port`), so a container port published under another number is declared as the number players use.

The key is the protocol's name across ParlorNet: the docs site's protocols reference has an entry for each key at `protocols.html#KEY`, and the server's Protocols page, the docs site's client tables and setup pages all link there. In the anchor, any character of the key but letters, digits and `-` is written `-` (`PARLORNET/1` is `#PARLORNET-1`), so the fragment is plain for old browsers (`webstyle.protocol_anchor`).

## On the wire

- `SERVICE key port name [description]`, on the extension channel only. A key of up to 12 characters, a port, a name of up to 48 and a description of up to 56 make a line of 132 characters at most, which does not fit the 127-character line. Every service the extensions declare fits, so they send the description with the line. An extension that cannot fit the name and the description in one request declares with `SERVICE key port name` and then sets the description in a request of its own: `SERVICE key`, an empty port, an empty name and the description. An empty port and name keep what was declared.
- `SERVICES` lists them, on either listener and before signing in, as `SERVICE key port name` lines. A description is the fifth field only when the whole line fits 127 characters. The reserved keys come first, each with the port 0. `SERVICE DOCS 0 url` is the docs site's address (`site.docs_url`), so that a frontend that links a key needs nothing else. `SERVICE TERMS 0 url` is the address of the site's terms and privacy page, and `SERVICE AGREE 0 age,terms` says that sign-up asks the agreement question (docs/protocol.md, The agreement step). The core's own `PARLORNET/1` is in the list with its public port.
- The core reads the terms page itself, from the file that `--terms` names, so no extension says that it serves the page. The core builds the page's address from the web site's address, hashes the page's text and records the hash with each account that agrees to the page (docs/protocol.md, Terms page). It reports the page missing to the admin menus when it has no copy.
- The extension channel's requests are only for enrolled extensions (`ERROR NOTFRONTEND` on the public port), so a player cannot add a protocol to the list.

## Lifetime

A declaration belongs to the connection that made it and ends when that connection closes, so an extension that stops, or loses the core, drops off the list at once, and nothing has to expire it. Extensions open core connections per player (the web per request), so a declaration cannot ride on those: each extension keeps one connection of its own for it (`adapters/declare.py`). It sends its declaration again every 5 minutes, which keeps the connection under the core's idle limit (15 minutes) without any change to that limit, and connects again after the core restarts. That connection counts against the extension's share of the extension channel like any other.

Two connections may declare the same key and port (two copies of an extension). It is listed once. The same key on two ports is listed twice. One connection may declare up to 4 keys, and the reserved keys `DOCS`, `TERMS` and `AGREE` cannot be declared.

## Without a declaration

An extension that does not declare works as before and is not listed. Its own pages work without the list. Clients on the public port that never send `SERVICES` see no difference.

## Where it is shown

- The web extension asks `SERVICES` with its other start-up information (every 30 seconds) and again for the Protocols and welcome pages when its copy is more than 5 seconds old. The Protocols page is a table of key (linking to the docs site), port, name and description, in port order; the welcome page has one line each, with the `telnet host port` command for `TELNET`.
- The docs site's protocols reference (`docsite/protocols.py`) is the full list of keys, with the usual ports, the history and the programs for each. It is static; a test checks that every key an extension declares has an entry there, and that the table at the top of [protocols.md](../protocols.md) agrees with it.

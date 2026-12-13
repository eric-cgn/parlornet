# Analytics

A parlor can count what happens on it. The core, the games, the server extensions and the operator's own tools report events, and a stack of providers decides what to do with them. The built-in provider keeps the events for a few days, so the operator can see abuse and read a traffic summary each morning. The operator can add providers of their own that send the events somewhere else.

Analytics is on by default. Nothing in it is needed to play. If it breaks, the games go on.

## The model

**One event stream.** Anything can report an event. An event has a name, a time, an actor (a player's name, or none), a network address (or none) and a few properties. Names are lower case words joined by dots, such as `web.page`. Properties are text, numbers and true or false, at most 24 of them, with names of lower case letters, digits and `_`.

**A stack of providers.** The stack gives every provider every event, in order. What a provider does with an event is its own business. It can record it, ignore it, forward it, batch it or count it. There is no short circuit, no chaining and no result that a provider has to give. The stack promises two things. Each provider gets its chance at each event, and one provider that fails or runs slowly cannot affect the others or the game. Each provider has a queue and a thread of its own. A full queue drops the event for that provider and counts the drop, so nobody waits for a provider.

**Its own extension.** The stack runs in a server extension named `analytics`, with its own key and its own uid (`pn-analytics`, 10064), as the other extensions do. It does not run inside the core. A slow provider, a network outage or a bug in custom code cannot stall a game. The core never loads the operator's custom directory. The one file it may read from there is the input check that `PARLOR_ASSESS_FILE` names, which has nothing to do with providers (docs/accounts.md, Judging input with your own code). Name that file with a leading `_` so that the analytics extension skips it.

**How events reach it.** The core and the other extensions send their events to the core over the extension channel, in small batches every few seconds, with the request `ANALYTICS` (docs/protocol.md, Analytics). The core keeps them in a short queue in memory. The analytics extension takes them from the queue every second. A full queue drops events and counts them, so no caller ever waits. Events from the operator's own tools, such as a web server's log shipper or a deployer, come in over HTTP (below).

## The built-in provider

It ships with ParlorNet and is always on unless the operator turns analytics off. It writes the events to a SQLite database, `analytics.db` in the directory `analytics/` beside the core's database, and keeps them for `analytics.keep_days` days, 7 by default. Once an hour it deletes what is older. It is meant for abuse monitoring, and it is the source of the traffic section of the daily summary (docs/alerts.md).

**It records network addresses.** Abuse monitoring needs them: who connected how often, who failed to sign in, who the limits refused. The address of each connection, sign-in and web request is in the database for `analytics.keep_days` days and then goes. docs/accounts.md, What this server records, lists this with the other things the server keeps. If you write a privacy statement, say so in it. It does not record passwords, keys, session ids, chat text or the text of a message.

When an admin deletes an account, the core tells the extension (`ANALYTICS FORGET`), and the built-in provider replaces the name by `unknown` as the actor of the events it keeps. The providers the operator adds are not told, and what they keep is the operator's business. The admin menus' Analytics screen has a Clear button that deletes every event the built-in provider holds. The setting `analytics.keep_days` changes how long it keeps them.

## Your own providers

A provider is a Python class. The operator mounts a directory, `PARLOR_CUSTOM_DIR`, which is `/custom` in the container, and the analytics extension loads every `*.py` file in it that defines a subclass of `Provider`, once, when it starts. A file whose name starts with `_` or `.` is skipped. A file that fails to load, because of a syntax error, an exception, a class that cannot be built or a load that takes longer than 10 seconds, is logged and skipped, and the others load. The admin menus' Analytics screen lists the files that were skipped.

The directory is mounted read-only. In the installs that run everything in one container (deploy/README.md), it is mounted into that container, and the core still never loads it. With `deploy/install-extensions.sh` the analytics extension has a container of its own, and the directory is mounted there only.

**The interface.** Import the base class from `adapters.providers`:

```python
from adapters.providers import Provider

class MyProvider(Provider):
    name = "mine"                 # what the admin menus call it (default: the class's name)

    def handle(self, event):      # called for every event, in the order they came
        ...

    def tick(self):               # called about once a second, even when no event came
        ...

    def close(self):              # called once when the extension stops
        ...
```

The class is built with no arguments. All three methods run on the provider's own thread, one at a time, so a provider needs no locks of its own. An exception in any of them is counted and logged (at most once a minute for each provider), and the next event comes as usual. A call that takes long makes the provider's queue fill up, and then its events are dropped and counted. Other providers are not touched.

An event has these attributes, and it cannot be changed:

| Attribute | What it is |
|---|---|
| `event.name` | The event's name, such as `signin.fail`. |
| `event.time` | When it happened, in seconds since 1970, as a float. |
| `event.actor` | A player's name, or `None`. |
| `event.addr` | The network address as text, or `None`. An IPv4-mapped IPv6 address is shown as IPv4. |
| `event.props` | A read-only mapping of properties. |
| `event.as_dict()` | A copy as a plain dict, ready for `json.dumps`. |

A provider that wants to keep files may write in the directory named by the environment variable `PARLOR_ANALYTICS_DATA`. The rest of the container is read-only.

**An example.** `deploy/custom-example/example_org.py` appends each event to `example.org.jsonl` as one line of JSON:

```python
import json
import os

from adapters.providers import Provider

SITE = "example.org"
LOG = os.path.join(os.environ.get("PARLOR_ANALYTICS_DATA", "/data/analytics"), SITE + ".jsonl")


class ExampleOrg(Provider):
    name = "example.org"

    def __init__(self):
        self.out = open(LOG, "a", encoding="ascii")

    def handle(self, event):
        line = dict(event.as_dict(), site=SITE)
        self.out.write(json.dumps(line, separators=(",", ":")) + "\n")

    def tick(self):
        self.out.flush()

    def close(self):
        self.out.close()
```

Copy the file into your custom directory. Its lines look like this:

```
{"name":"web.page","time":1764400000.5,"actor":null,"addr":"203.0.113.7","props":{"path":"/","status":200,"crawler":"","ext":"web","port":6500},"site":"example.org"}
```

## The events

These events are reported from the start. Each has a name and a few properties. None holds a password, a key, a session id or chat text.

| Event | Reported by | Properties | What it is |
|---|---|---|---|
| `signin.ok` | core | `method`, `new` | A player signed in. `method` is `none`, `password`, `key` (a sign-in key) or `bot`. `new` is true for a new account. The actor is the player's name. |
| `signin.fail` | core | `method`, `exists`, `why` | A sign-in failed. `exists` says whether the name has an account. `why` is `wrong`, `locked`, `nokey`, `noplayer` or `suspended`. The actor is the name that was tried. The password is never in it. |
| `conn.open` | core, extensions | `ext`, `port` | A connection opened. `ext` is `native` for the core's own port, or the extension's name, and `port` is the port the player connected to. |
| `conn.failed` | core | `ext`, `port`, `reason` | A connection failed its opening, so no session began. `reason` is `protocol` (the first bytes were not the opening, which is `ERROR PROTOCOL`), `version` or `timeout`. |
| `limit.hit` | core, extensions | `limit`, `ext`, `port` | A request was refused by a per-address limit. `limit` is `check` or `unknown` (password checks and unknown names), `signup`, `wrong_answers`, `per_address` (too many connections that had not signed in, from one address) or `full` (an extension had no place left). |
| `web.page` | web | `path`, `status`, `crawler`, `ext`, `port` | A web page or file was served. `path` has no query string, and so no session id. `status` is the HTTP status. `crawler` is the name of a known crawler, or empty. |
| `input.check_failed` | core | `reason`, `count` | The operator's own check of names and machine lines (docs/accounts.md, Judging input with your own code) failed and so refused texts. `reason` is a few words, such as `timeout`, and `count` is how many texts were refused for it since the last event with that reason. There is at most one event an hour for each reason. It has no actor and no address. |
| `report.filed` | core | `game`, `named` | A report was filed with `/report` or the report form. The actor is the reporter's name, or none for a visitor. `named` says whether the report names a player. The reason, the chat kept with it and the name it gives are not in the event. |
| `table.started` | core | `game`, `players`, `vs_bot`, `public` | A table started, because its seats were all taken. `game` is the game's type, such as `reversi`. `players` is the number of seats. `vs_bot` is true when a bot sits at the table, and `public` is false for a private table. |
| `turn.played` | core | `game`, `players`, `bot` | A turn was played. `bot` is true when the mover is a bot, so turns by bots can be told from turns by people. The actor is the mover. A turn of several steps is one event, when it ends. |
| `game.finished` | core | `game`, `players`, `turns`, `outcome`, `minutes`, `vs_bot` | A game ended. `turns` is how many turns it took, counted since the server last started if it ran across a restart. `outcome` is `won`, `draw`, `resigned` (a player resigned or ran out of time) or `abandoned` (a player left, or the operator ended the table). `minutes` is the wall-clock length in whole minutes, and is missing for a game that was running at a restart. `vs_bot` is true when a bot sat at the table. |
| `presence` | core | `players`, `tables`, `ext_NAME` | One sample every 5 minutes of who is here. `players` is the number of players signed in now, bots not counted and players who appear offline counted, and `tables` the number of tables in play. Each `ext_NAME` is the number of players signed in through that way in, such as `ext_web` or `ext_telnet`, with `ext_native` for the public port. A player signed in two ways is counted in each. It has no actor and no address. |
| `signup.refused` | core | `why` | A sign-up was refused. `why` is `age` (the age question was declined or not answered), `terms` (the terms or the terms and age were), `taken` (the name is taken) or `limit` (a limit on sign-ups, pending sign-ups or sign-up mail). It has the address but no name. |
| `call.started` | core | none | A dial-in call came in. |
| `call.ended` | core | `minutes` | A dial-in call ended after this many minutes. The actor is the player who signed in on it. The caller ID is not in any event. |

The crawlers that `web.page` names are Googlebot, Google-Extended, bingbot, DuckDuckBot, YandexBot, Baiduspider, Applebot, GPTBot, ChatGPT-User, OAI-SearchBot, ClaudeBot, Claude-User, anthropic-ai, PerplexityBot, CCBot, Bytespider, Amazonbot and Meta-ExternalAgent. The list is short on purpose. It is not a bot detector. It is in `adapters/web.py`.

Properties never hold a name. The events that have an actor (`signin.ok`, `signin.fail`, `turn.played`, `call.ended`, `report.filed`) keep it in the event's `actor` field, as every event does, and the daily summary uses actors only to count distinct players.

Events from your own tools use names of their own, such as `host.request`. Choose names that do not start with the words above.

## Settings

The settings go in the admin menus (Analytics), in the settings file, or in the environment as `PARLOR_` and the key in capitals with `_` for the dot. A value set in the admin menus wins over the settings file, and the settings file wins over the environment. Empty means the default. A change of `analytics.keep_days`, `analytics.intake` or `analytics.intake_key` takes effect when the container restarts. `analytics.enabled` takes effect for the core at once, and for the extension at the next restart.

| Setting | Default | What it is |
|---|---|---|
| `analytics.enabled` | `on` | `on` or `off`. Off, the core drops every event at once and the container does not start the extension. |
| `analytics.keep_days` | 7 | How many days the built-in provider keeps events, from 1 to 90. |
| `analytics.intake` | empty (off) | The address the intake listens on, as `host:port` in the container, such as `0.0.0.0:6522`. Empty turns it off. |
| `analytics.intake_key` | none | The shared key the intake requires, 16 to 128 printable characters. Put it in the settings file. It is never shown in the admin menus, and the intake stays off without it. |
| `PARLOR_CUSTOM_DIR` | `/custom` | The directory of your own providers, inside the container. It is an environment variable only. |

`setup.sh` and `install.sh` take `PARLOR_ANALYTICS_ENABLED`, `PARLOR_ANALYTICS_KEEP_DAYS`, `PARLOR_ANALYTICS_INTAKE` and `PARLOR_CUSTOM_DIR`, and `PARLOR_CUSTOM_HOST_DIR`, the directory on the host that they mount at `PARLOR_CUSTOM_DIR` (deploy/README.md). They do not pass the intake key, which belongs in the settings file. `install-extensions.sh` takes `PARLOR_ANALYTICS_KEEP_DAYS`, `PARLOR_ANALYTICS_INTAKE`, `PARLOR_ANALYTICS_INTAKE_KEY`, `PARLOR_CUSTOM_DIR` and `PARLOR_CUSTOM_HOST_DIR`.

## Running it

**In the one-container installs** (`setup.sh` and `install.sh`, deploy/README.md) the analytics extension starts with the others and needs no setting. Put your own providers in a directory on the host. `setup.sh` makes `/srv/parlornet-custom` for them, and `PARLOR_CUSTOM_HOST_DIR` in `.env` names another directory. With `install.sh`, `PARLOR_CUSTOM_HOST_DIR` mounts the directory you name. The container mounts it read-only at `PARLOR_CUSTOM_DIR`, which is `/custom` unless you set it. The extension loads the files when it starts, so restart the parlor after a change.

**In a container of its own.** `deploy/install-extensions.sh` runs the analytics extension like any other extension, on the core's host or on another one, and its container is the only one that sees the custom directory. Leave `analytics` out of `PARLOR_ADAPTERS` on the core's host, so that two copies do not take events from the core, enroll its key with `PARLOR_REMOTE_EXTENSIONS=analytics`, copy the key to the host that runs it, and start it:

```sh
sudo PARLOR_CORE=10.0.0.1:6590 PARLOR_CUSTOM_HOST_DIR=/srv/parlornet-custom \
    PARLOR_ANALYTICS_KEEP_DAYS=7 sh deploy/install-extensions.sh parlornet:1 analytics
```

The extension keeps its database in `analytics/` under `PARLOR_DATA` on that host, and the core's host stores no events. The Analytics screen and the summary's traffic section still work, because the extension reports to the core over the channel.

## The intake

Your own tools on your own hosts can report events over HTTP. A web server's log shipper can report each request, and a deployer can report each deploy. Set `analytics.intake` and `analytics.intake_key`, publish the port, and post JSON to it. The installers publish port 6522 on the host's loopback address only. The intake speaks plain HTTP, so put a reverse proxy that handles TLS in front of it when the tools are on other hosts.

```
POST /events HTTP/1.1
Host: analytics.example.org
X-Analytics-Key: the-shared-key-from-analytics.intake_key
Content-Type: application/json
Content-Length: 214

{"events": [
  {"name": "host.request", "time": 1764400000.5, "actor": null, "addr": "203.0.113.7",
   "props": {"path": "/index.html", "status": 200, "bytes": 5120}},
  {"name": "host.deploy", "props": {"version": "1.4.2"}}
]}
```

Only `name` is required in an event. `time` is seconds since 1970 and defaults to the time the post arrived. It must not be before 2000 or more than a day ahead. `actor`, `addr` and `props` default to nothing. The reply is JSON.

| Status | When | Reply |
|---|---|---|
| 200 | The batch was taken. | `{"ok": true, "accepted": 2}` |
| 400 | The request is malformed: the body is not JSON, is not `{"events": [...]}`, holds no events or more than 200, has an event with a bad field, or uses chunked encoding. | `{"ok": false, "error": "events[1]: name is lower case words joined by dots..."}` |
| 401 | The `X-Analytics-Key` header is missing or wrong. | `{"ok": false, "error": "..."}` |
| 404, 405 | The path is not `/events`, or the method is not `POST`. | the same |
| 411, 413, 431 | There is no `Content-Length`, the body is over 256 KB, or the head is too long. | the same |
| 429 | The address posted more than 60 times in a minute, or sent 10 wrong keys in a minute. It waits a minute, and an address that sent wrong keys is turned away even with the right key. | the same, with `Retry-After: 60` |

A batch is taken whole or not at all. One bad event refuses the batch, and the reply names its place. Strings are cut to 100 characters and anything that is not printable ASCII becomes `?`. The events then go to every provider, as any other event does. The Analytics screen shows how many the intake took and refused.

## What the daily summary shows

The summary (docs/alerts.md) has two sections from the analytics, both counts and neither with a name. The extension builds what they need from the built-in provider's database in the last 15 minutes before the summary is due, so they are up to 15 minutes behind it, and nothing is built the rest of the day.

- **Traffic**: the connections opened on each port or extension, the web requests with the share from crawlers and the pages asked for most, the distinct addresses and the busiest few, the connections that failed at the start and the requests the per-address limits refused. It is the one place that shows addresses.
- **Play and players**: for each game the tables started with the share that had a bot at them, the turns by people and by bots, the games finished (abandoned games are counted apart) with their average turns. Then the distinct players active since the last summary and in the last 7 days (as far back as events are kept, so at most `analytics.keep_days`), the new accounts, the sign-ups refused by reason, the peak number of players online with its hour in UTC (from the 5 minute samples), and how the players online were spread over the ways in.

A player is active when the player signed in (a bot does not count) or played a turn.

## Volume

A turn is an event, so a busy server reports a lot. These are measurements on a laptop, with the core, the extension and the built-in provider running as they do in the container.

- **Ten games at once**, each playing two turns a second, is 20 events a second. Every event reached the built-in provider and nothing was dropped. The pipeline drains about 2,600 events a second, more than a hundred times that.
- **A burst of 20,000 events at once**, which is bots playing each other, fills the core's queue. The core holds 5,000 and drops the rest, 15,000 here, and counts the drops. All 5,000 it held reached the provider, and no provider dropped any.
- **The bounds.** The core queues at most 5,000 events for the extension. The extension takes 200 in each request, and each provider has a queue of 5,000, as many as the core holds, so a full core queue always fits. An extension keeps 1,000 events waiting for its next batch. The Analytics screen shows what was dropped, in the core and in each provider. A provider that blocks fills only its own queue.
- **The database.** A row takes about 130 bytes. At one turn a second all week, which is more than ten games need, the 7 days are 600,000 rows and 80 MB. The built-in provider writes about 25,000 rows a second.
- **The summary.** The digest over those 600,000 rows takes about a second. The extension builds it only in the quarter hour before the summary is due, so it runs a few times a day and the provider waits for it a second at most.

Raw events are kept for `analytics.keep_days` days, 7 by default, and nothing is rolled up for longer.

## What the admin menus show

The Analytics screen shows whether analytics is on, the retention, the intake's address, whether the extension reports (it reports every 10 seconds), the loaded providers by name with the events each handled, dropped and failed on, the number of events the core dropped from a full queue and refused as malformed, the files that were skipped, and a Clear button for the built-in database.

## Privacy

- The built-in provider keeps the network address of every connection, sign-in and web request, with the player's name where there is one, for `analytics.keep_days` days. It keeps no passwords, keys, session ids or chat text.
- A sign-in failure keeps the name that was typed, whether an account of that name exists, and why it failed. It never keeps the password.
- A web request keeps its path without the query, its status and whether a known crawler asked.
- Providers you add get the same events. What they do with them, and where they send them, is your responsibility and belongs in your privacy statement.
- Turning analytics off stops all of this. The admin menus' Clear button, or `analytics.keep_days` of 1, shortens what is kept. Deleting the file `analytics/analytics.db` in the data directory also removes it.

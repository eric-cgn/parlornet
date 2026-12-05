# Admin alerts

A parlor can mail its operator when something needs a look, and once a day it can mail a summary of what happened. Every alert is plain text. No alert holds a password, a key or a session. A caller ID or a player's email address may appear in it, because the operator needs it.

Alerts are off until you give them an address. They use the server's mail transport and its From address (docs/accounts.md, Email), so the parlor needs the same SMTP settings that sign-up by email needs. With the log transport, which is the default, each alert is written to the server's log as one line with its subject, and nobody gets the mail.

## Settings

The settings go in the admin menus (Alerts), in the settings file, or in the environment as `PARLOR_` and the key in capitals with `_` for the dot, such as `PARLOR_ALERTS_TO`. A value set in the admin menus wins over the settings file, and the settings file wins over the environment. Empty means the default.

| Setting | Default | What it is |
|---|---|---|
| `alerts.to` | none | One address or up to five, separated by commas, such as `ops@example.org`. Without it, no alerts go out. |
| `alerts.now` | the list under Events | The events that are mailed at once. `none` means no event is mailed at once. |
| `alerts.daily` | the list under Events | The events that wait for the daily summary. `none` means the summary lists no event, and it still has its counts. |
| `alerts.daily_hour` | 8 | The hour of the day, from 0 to 23 in UTC, when the daily summary goes out. |
| `alerts.max_per_day` | 24 | The most alert mails in any 24 hours, from 1 to 200. The summary is one of them. |
| `alerts.max_reports_per_day` | 50 | The most report mails (the event `abuse.report`) in any 24 hours, from 1 to 1000. It is counted apart from `alerts.max_per_day`. |

An event is named in one of the two lists. An event in both lists is mailed at once. An event in neither list is not reported. Moving an event from one list to the other takes effect at once, with no restart.

## Events

Each event has a name, which is what `alerts.now` and `alerts.daily` list.

| Event | Starts in | What happened |
|---|---|---|
| `signup.confirmed` | daily | A new player signed up. This is the player's first sign-in with the mailed password, or a sign-up that needs no mail. |
| `signup.limit` | now | A sign-up was refused or held back by a limit: `signup.max_pending`, the mail caps in `email.limit.*`, the address cooldown, or the number of sign-ups one address may start. |
| `signin.wrong` | now | One client address used up its wrong passwords for the day, or the addresses the server does not trust did, or wrong admin passwords locked the admin sign-in. |
| `signin.locked` | now | A player's name was locked for 15 minutes or more by wrong passwords. |
| `mail.blocked` | now | An address went on the blocked list, because the mail server refused it or because the blocked file (`email.blocked_file`) named it. |
| `call.started` | daily | A dial-in call came in, with its caller ID if the gateway sent one, its modulation and its rate. |
| `call.ended` | daily | A dial-in call ended. The alert gives the minutes it lasted, the player who signed in on it, and which limit closed it, if one did. |
| `call.pool` | now | The monthly pool of dial-in minutes reached 50%, 80% or 100%. Each mark is told once a month. |
| `call.refused` | now | A call was refused or closed because the pool, or the player's own month, was used up. |
| `extension.restarted` | now | A server extension that declares a protocol came back after its connection to the core was gone. |
| `plugin.failed` | now | A game plugin, or the plugin host that runs the games, failed a call and was started again. |
| `server.started` | daily | The server started. |
| `mail.failed` | daily | A mail could not be sent. |
| `abuse.report` | now | A player sent a report, with `/report` or the report form. Each report is mailed at once as a mail of its own, with no hold of an hour, and has its own cap (below). |
| `input.check_failed` | now | The operator's own check of names and machine lines (docs/accounts.md, Judging input with your own code) failed, so it refused texts. The alert gives the reason, such as `timeout`, and how many texts were refused since the last alert for that reason. It is a problem like any other, so it is mailed once an hour for each reason. |
| `ignore.limit` | now | A player tried to ignore more players than `ignore.max` allows. It is a problem like any other, so it is mailed once an hour for each account. Nothing happens to the player. |

The event `call.started` is told when the call makes its first request, so that the caller ID and the modulation are known by then. A call that never makes a request is told when it ends.

## When an alert is mailed

**Problems come at once, once an hour.** A problem is an event together with what it is about, such as `signin.wrong` for one address, or `plugin.failed` for one plugin process. The first time it comes, it is mailed by the server's next sweep, which runs every 10 seconds. When the same problem comes again within the hour, it is not mailed again. It goes into the next alert mail, which lists it under "These came again since the last alert", or into the daily summary, whichever goes out first. Problems that come together go out in one mail, with the first one in the subject.

**Everything else waits.** An event that is in `alerts.daily` and not in `alerts.now` is kept and listed in the next daily summary, with its time. An event mailed at once is listed in the summary as well.

**The daily cap.** Alert mail has its own count in the server's mail log, apart from the mail that sign-up needs, so alerts never use up the budget for sign-up mail. Mail at once stops one short of `alerts.max_per_day`, so the daily summary always has a place. What the cap holds back is listed in the summary under "Alerts held back". A test alert counts too. Invitation mail (docs/accounts.md, Invitation mail) is not an alert. It has a kind and caps of its own, so it never uses up this cap, and a failure to send one is told as the event `mail.failed`.

**Reports.** `abuse.report` works differently from the rest. Each report goes out in a mail of its own at the next sweep, so within 10 seconds, and the hour of hold that other problems have does not apply. Report mail has its own count in the mail log and its own cap, `alerts.max_reports_per_day`, so a flood of reports never uses up the other alerts' cap and the other alerts never use up the reports'. A report the cap holds back is kept in the reports table and in the admin menus, and the summary lists it under "Alerts held back". The mail's subject starts with `[ParlorNet report]`, so a mail filter can pick the reports out and send them to a phone, and then says who reported whom and where. A report that its sender marked as something that may be illegal has "(may be illegal)" at the end of the subject and one sentence in the text that says so. The mail names the admin menus' Reports screen, where the operator can mute or suspend the player, dismiss the report or delete it (docs/accounts.md, Handling reports). A report mail never goes to the reported player or to anyone at the table.

**A restart.** The day's counts and the hour already used for each problem are saved to the database every five minutes and with each summary. A restart loses at most a few minutes of counts. A server that was down at the summary hour sends the summary when it is back.

## The daily summary

The summary goes out at `alerts.daily_hour` UTC and covers the time since the last one. Its subject is `ParlorNet: daily summary, ` and the date. It is a list of sections, and a section with nothing to say is left out:

- Players and sign-ins: the new players and how many players signed in, and the accounts events of the day.
- Refused input: how many texts the input check refused, by kind, such as `name` for a name on the blocked-words list (docs/accounts.md, Blocked words) and `machine` for a machine line that the input check refused. It never has the text. It is left out when nothing was refused.
- Games: each game's tables started and games finished.
- Dial-in calls: the calls and their minutes, the pool used so far this month, and the call events of the day.
- Reports and ignoring: the reports of the day and the players who hit the ignore limit.
- Open reports: how many reports nobody has acted on or dismissed yet, and how long ago the oldest came in. It is left out when there are none.
- Traffic: from the analytics extension's built-in provider (docs/analytics.md): the connections opened on each port or extension, the web requests with the share that came from known crawlers and the pages asked for most, how many distinct addresses were seen and the busiest few, the connections that failed at the start, and the requests the per-address limits refused. It is left out while analytics is off, while the analytics extension is not reporting and when there is nothing to report. It is up to 15 minutes behind.
- Play and players: from the analytics (docs/analytics.md), counts only, with no name or address: for each game the tables started and the share that had a bot at them, the turns by people and by bots, the games finished and their average turns; then the distinct players active since the last summary and in the last 7 days, the new accounts, the sign-ups refused by reason, the peak players online with its hour, and how the players online were spread over the ways in. It is left out in the same cases as Traffic.
- Problems: the events of the day that went wrong, and how many alert mails went out at once.
- Alerts held back: the alerts that did not go out at once, because they came again within the hour or because the daily cap was reached.
- Setup: a note that the server has no terms or privacy page, and where to add one. It is there only while the page is missing.

The counts in the Players and sign-ins, Games and Dial-in calls sections are there whatever the two lists say. The lists decide which events are listed.

**A day with nothing to report** still gets a short mail, whose subject ends with `, a quiet day`. The mail tells the operator that the server is up and nobody came. The server sends nothing when `alerts.to` is empty.

Each section is one small function in `parlord/alerts.py`. The function gets the day's record and gives the lines of its section. `SECTIONS` lists them in order, so a new kind of count is one more function and one more entry, and the rest of the summary stays as it is.

## Samples

An alert at once:

```
Subject: ParlorNet: dial-in pool at 80% (240 of 300 minutes)

This alert comes from the ParlorNet server games.example.org at 14:02 UTC on 29 November 2026.

The dial-in pool has used 80% of its minutes this month (240 of 300 minutes).
At 100%, every new call is refused until the month ends.

You get these alerts because your address is in the setting alerts.to. The Alerts screen of the admin menus says which alerts come at once and which wait for the daily summary.
```

Two problems together:

```
Subject: ParlorNet: too many wrong passwords from 203.0.113.5, and 1 more alert

This alert comes from the ParlorNet server games.example.org at 14:03 UTC on 29 November 2026.

The address 203.0.113.5 made 12 wrong password tries in a day, which is its limit. Its sign-ins wait.

The player ann is locked for 15 minutes after 5 wrong passwords from 203.0.113.5.

You get these alerts because your address is in the setting alerts.to. The Alerts screen of the admin menus says which alerts come at once and which wait for the daily summary.
```

The daily summary:

```
Subject: ParlorNet: daily summary, 30 November 2026

Here is the daily summary of the ParlorNet server games.example.org for the 24 hours to 08:00 UTC on 30 November 2026.

Players and sign-ins

2 new players signed up: ann and bea.
3 players signed in.
At 14:03 UTC, a new player, ann, signed up with ann@example.org.
At 14:03 UTC, a new player, bea, signed up with bea@example.org.

Games

Checkers had 1 table started and 1 game finished.
Reversi had 3 tables started and 2 games finished.

Dial-in calls

2 calls came in, for 24 minutes in all.
The dial-in pool has used 240 of its 300 minutes this month.
At 14:03 UTC, a call from 5551234 (V.34, 28800 bps) came in.
At 14:03 UTC, a call from 5551234 (V.34, 28800 bps) ended after 14 minutes with ann signed in.

Problems

At 14:03 UTC, a sign-up mail to dee@example.org could not be sent: the relay is down.
1 alert mail went out at once.

You get these alerts because your address is in the setting alerts.to. The Alerts screen of the admin menus says which alerts come at once and which wait for the daily summary.
```

A report mail (one marked as possibly illegal has a line "The reporter marked this report as something that may be illegal." after the reason):

```
Subject: [ParlorNet report] from ann about bob at table 12 (Reversi)

This report comes from the ParlorNet server games.example.org at 14:02 UTC on 29 November 2026.

ann reported bob at table 12 (Reversi) at 14:02 UTC on 29 November 2026.
Reason: he keeps swearing at me

The last 3 chat lines at that table, oldest first and in UTC:
  11-29 14:01:05 bob: you play badly
  11-29 14:01:21 ann: please stop
  11-29 14:01:40 bob: make me

To act on it, sign in to the admin menus and choose Reports, then report 17. There you can mute or suspend bob, dismiss the report or delete it.

The reported player was not told, and nobody at the table saw the report.
You get these mails because your address is in the setting alerts.to. Each report is mailed at once, with a daily cap of its own, alerts.max_reports_per_day.
```

## In the admin menus

The Alerts screen shows the addresses, how many events are in each list, the summary hour, how many alert mails went out in the last 24 hours, and the report cap with how many report mails went out in that time. It sets each of them. The two event lists are checklists, with a line about each event. The last item, Test alert, sends a test alert to the addresses now. It says why when nothing could be sent, such as when no address is set or the daily cap is reached.

The admin socket has two requests for it, `alerts` and `test_alert` (parlord/admin.py).

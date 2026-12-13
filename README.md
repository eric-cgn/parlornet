# ParlorNet

ParlorNet is a server for turn-based games such as Reversi, Backgammon and Checkers. It speaks the protocols of old game servers, so you can play on it with the original game programs. These programs were first released about 25 to 50 years ago for the computers of their day. On a classic Mac, for example, you can play with Reversi The Eclipse, MacFIBS or GameMaster. For a few computers, ParlorNet has its own client program that plays the complete set of games and works with any ParlorNet server. ParlorNet for the Apple IIe, IIgs and Commodore 64 is one. On classic Macs, ParlorNet's rulebooks for GameMaster add the games that GameMaster lacks. If your computer has no such program, you can play in a web browser or a telnet program. ParlorNet Play lets you play in the browser of a current computer or phone.

To find a program for your computer, open the Clients page at http://docs.parlornet.org/. It lists the programs that play each game on each kind of computer. Each program has its own page that tells you where to get it, how to set it up and how to sign in.

Anyone can run a ParlorNet server for a club, a festival, a group of friends or the open internet. A ParlorNet server is called a parlor, and one parlor plays every game. The [Run your own parlor](#run-your-own-parlor) section below installs one in three steps, and [deploy/README.md](deploy/README.md) has the details and the other ways to install it. The docs site has both on one page, [Run a server](http://docs.parlornet.org/running.html).

ParlorNet is free software under the MIT license. Its source is at https://github.com/eric-cgn/parlornet. If you want to contribute, read [CONTRIBUTING.md](CONTRIBUTING.md) first. It also has notes on trademarks and on the terms of other programs.

## Games

A parlor plays ten games: Reversi, Backgammon, Grid Words, Cannon Fire, Dots and Boxes, Five in a Row, Mancala, Checkers, Naval Combat and Rummy Tile Classic. Each one is ParlorNet's own implementation of public rules, under a generic or original name. The games were built in this order, and menus and the lobby list them the same way. Every parlor's web site lists them in the Games section of its welcome page, `/welcome.htm#games`.

## How ParlorNet is built

A parlor is a set of separate programs in one Docker container. Its daemon is `parlord`, and its protocol announces itself with the banner `PARLORNET/1`. [docs/architecture.md](docs/architecture.md) describes how the parts fit together, and [docs/auth-federation.md](docs/auth-federation.md) describes the kinds of deployment and how players sign in.

- **The core** is a Python server that keeps the accounts, the lobby and the tables, and handles turns. It knows no game rules.
- **Each game is a plugin** that runs outside the core's process. The Python plugins share one plugin host, and a plugin in another language runs in a process of its own. Each one starts when a game needs it and stops when it is idle. [docs/plugins.md](docs/plugins.md) describes the interface. [docs/games-howto.md](docs/games-howto.md) explains how to add a game with its plugin, type spec, web and telnet module and tests. The type specs are in [docs/types/](docs/types/).
- **The protocol**, PARLORNET/1, is line-based ASCII and suits clients that poll. [docs/protocol.md](docs/protocol.md) is the reference. If you want to write a client of your own, [docs/pnp.md](docs/pnp.md) is the guide, with sample sessions for every game.
- **Server extensions** are separate programs that run beside the core. Each one speaks a single protocol to the players' programs and passes their moves on to the core. There is one each for the web site, ParlorNet Play, telnet, IOS, FIBS, Outland, DOoM, GameMaster, NetSprocket, batnav, Awale, Networdz, NetLuff, ICDS, Worthy Opponent and RSCARDS. They are in the `adapters/` package. ParlorNet Play, the browser client, is a program of its own, [eric-cgn/parlornet-opengl](https://github.com/eric-cgn/parlornet-opengl), and the Play extension serves a pinned release of it. Each extension tells the core which protocol it speaks, and the core lists them with `SERVICES`. [docs/adapters.md](docs/adapters.md) describes the extensions, and [docs/protocols.md](docs/protocols.md) describes each protocol and its port.
- **The players' programs** run on the players' own computers. [docs/frontends.md](docs/frontends.md) and the docs site's Clients page describe them.
- **The bot** can play every game, and anyone can invite it to a table. It is a client of the core, in `bot/`, and [docs/bot.md](docs/bot.md) describes it.
- **ParlorNet's classic Mac software** is built and released in its own repositories. [eric-cgn/parlornet-gamemaster](https://github.com/eric-cgn/parlornet-gamemaster) has ParlorNet's rulebooks for GameMaster and their installer. [eric-cgn/parlornet-eclipse-fix](https://github.com/eric-cgn/parlornet-eclipse-fix) has Eclipse 68k Fix, the patcher for Reversi The Eclipse on 68k Macs. The docs site serves their release files over plain HTTP, and `docsite/downloads.json` pins each file by its SHA-256.
- **The docs site** is built with `python3 tools/build_docs.py`, which writes it to `build/docs-site`. On every push to `main`, `.github/workflows/docs.yml` builds it and publishes it to GitHub Pages at http://docs.parlornet.org/. [docs/site.md](docs/site.md) describes it.

![A parlor: the players' programs, the reverse proxy for ParlorNet Play, and the processes in the container](static/img/diagram-parlor.gif)

## Run your own parlor

A parlor runs in one Docker container. You need a Linux host with Docker Engine, its compose plugin and systemd. The install script puts a Docker Compose project in `/opt/parlornet` and a systemd unit that starts it at boot. The container runs each release's image from GitHub's container registry, `ghcr.io/eric-cgn/parlornet:<version>`, with a memory limit and a read-only root file system. It keeps the admin menus and ParlorNet Play on the host's loopback address. [deploy/README.md](deploy/README.md) describes what the script installs and the other ways to install a parlor.

Installing takes three steps. First, get the source on the host. Its `main` branch always holds the latest release.

```sh
git clone https://github.com/eric-cgn/parlornet
```

Second, run the install script as root. It asks for the server's name, how players sign in and sign up, and the addresses of the web site and ParlorNet Play if an HTTPS proxy serves them. Then it starts the parlor.

```sh
sudo sh parlornet/deploy/setup.sh
```

Third, get the one-time setup password from the log and open the admin menus with it.

```sh
sudo docker logs parlornet
telnet 127.0.0.1 6510
```

The admin menus ask for the setup password and then for a permanent admin password. After that you can set the server's name, the welcome message, the sign-in method, email, the games, the server extensions, the accounts and the tables. Until you set an admin password, every start prints a new setup password in the log. From another machine, open an SSH tunnel with `ssh -L 6510:127.0.0.1:6510 you@host` and then run the same telnet command. Port 6510 is the admin port. It always asks for the admin password, and it is published only on the host's loopback address.

### Setting up your site

After the install, give the server its own words and pages. Each item is a file in the site directory, `/srv/parlornet-site` with `setup.sh`, and none is required. [A site of your own](deploy/README.md#a-site-of-your-own) has the formats.

- `motd.txt` is the message of the day. Without it, players see the image's message until you save one in the admin menus.
- `welcome.htm` is the insert after the message of the day on the welcome page. Without it, the page shows only the message.
- `pages/NAME.htm` is an extra page at `/NAME.htm`. Without such files, the site has no extra pages.
- `pages/terms.htm` is your terms of use and privacy statement. ParlorNet ships no text for it. Without it, the admin menus show a notice, and the footer and the sign-up form carry no link to it. With it, each new player must answer yes to agree to it before the account is made. [What this server records](docs/accounts.md#what-this-server-records) lists the facts to start from.
- `signup.min_age` is not a file but a setting, 13, 16 or 18. It adds an age to the question that new players answer at sign-up. At 0, the default, no age is asked. Without a terms page and without an age, sign-up asks nothing. [The agreement step](docs/accounts.md#the-agreement-step) has the wording.
- `rules/GAME/ID.json` is an extra ruleset for a game. Without such files, players get only the standard rules.
- The placeholders, such as `{name}` and `{port:TELNET}`, put the server's name and ports into these files. Without them, you type those in yourself.

### Updating

To move to a newer release, run its install script the same way. It keeps `/opt/parlornet/.env`, the settings file and the data, and it replaces the other files and restarts the parlor.

```sh
cd parlornet && git pull && sudo sh deploy/setup.sh
```

You can also switch the image alone with `sudo sh /opt/parlornet/setup.sh update VERSION`, for example `update 1.0.0`.

### Just trying it

To try ParlorNet on any machine with Docker, such as a laptop, build the image from the source's top directory and start it with the web site, the native protocol, telnet and the admin menus:

```sh
docker build -t parlornet .
docker run -d --name parlornet -p 6500-6502:6500-6502 -p 127.0.0.1:6510:6510 -v parlornet:/data parlornet
```

Then open `http://localhost:6500/` in a browser, or `telnet localhost 6502`. `docker rm -f parlornet` stops it, and `docker volume rm parlornet` deletes its data.

### Ports

Players connect to these ports:

| Port | Used by |
|---|---|
| 6500 | web browsers |
| 6501 | programs that speak ParlorNet's own protocol |
| 6502 | telnet programs |
| 6503 | IOS clients for Reversi |
| 6505 | FIBS clients for Backgammon |
| 6506 | the Outland Gateway (the container listens on 4000) |
| 6507 | DOoM clients for Grid Words |
| 6508 | GameMaster |
| 6512 | NetBoxes, over NetSprocket |
| 6513 | ParlorNet Play |
| 6514 | the batnav clients |
| 6515 | Awale, over IRC |
| 6516 | Networdz |
| 6517 | NetLuff, published as 1744 as well |
| 6518 | xcheckers, over ICDS |
| 6519 | Worthy Opponent, dialed by modem |
| 6520 | GEnie's RSCARDS front ends, through a WiFi modem or a serial bridge |
| 6521 | dial-in gateways, which answer calls from modems ([deploy/README.md](deploy/README.md#dial-in-gateways-and-their-time-limits)) |

The parlor publishes these ports on every address of the host. NetLuff always connects to port 1744, so 6517 is published as 1744 too. ParlorNet Play, the client for current browsers and phones, is on the host's loopback address only, for an HTTPS proxy on the host, as [deploy/README.md](deploy/README.md#parlornet-play-over-https) shows. Your host's firewall decides who can reach the ports.

### Data and containment

The data directory, `/srv/parlornet`, keeps the players, the tables and the settings that the admin menus save. It also keeps the keys that the server extensions use to reach the core, in `frontends/`, which the first start creates. A restart or an update keeps it.

The container runs as one unprivileged user (uid 10042), with every capability dropped and no new privileges. The Containment part of [docs/security-design.md](docs/security-design.md#containment) describes two optional ways to separate the server extensions further.

### Signing up and signing in

By default, players sign up by choosing a password and then sign in with it. Signing up is a separate step. On the web site it is New account, at the telnet login it is `new`, on FIBS clients it is the name `guest`, and in an IOS client it is a new name in the login window. You choose the sign-in and sign-up methods when you install the parlor, and you can change them in the admin menus, under Sign-in. [docs/accounts.md](docs/accounts.md) explains each method.

### A LAN, a club night or a festival

With sign-in set to `none`, players sign in with their name alone. Answer `none` when the install script asks how players sign in, or give the answers in the environment:

```sh
sudo PARLOR_NAME=festival PARLOR_AUTH=none sh parlornet/deploy/setup.sh
```

### The open internet

On the open internet, players sign in with a password, and signing up checks their email address. For this, sign-in is `password` and sign-up is `email`. When a player signs up, the parlor mails them a temporary password that works for 24 hours. Their first sign-in with it asks them to choose a password of their own. An account that nobody signs into within a day is deleted.

The parlor therefore needs an SMTP relay. Any SMTP relay will do, as long as it gives the parlor an account that can send mail. You can set the relay in the admin menus, under Sign-in. You can also keep its settings out of the database, in the settings file `/etc/parlornet/settings.conf`. The install script creates the file empty and makes it readable only by the container's user. Edit it as root, and then run `sudo systemctl restart parlornet`:

```
email.smtp_host=smtp.example.org
email.smtp_port=587
email.smtp_user=parlor
email.smtp_password=...
email.from=ParlorNet <noreply@example.org>
```

The parlor always reaches the relay over TLS, with STARTTLS or with TLS on port 465. It checks the relay's certificate against `email.smtp_host`, so give the relay's name there, not its address.

### Settings

The install script writes your answers to `/opt/parlornet/.env`. The same file holds every other setting, each one commented out with its default and a line or two about it. To change a setting, edit the file and run `sudo systemctl restart parlornet`. The settings give a parlor its first values. Once the admin menus set a value, the parlor uses the value in its database instead.

- `PARLOR_NAME` is the server's name.
- `PARLOR_AUTH` is the sign-in method, `none` or `password`.
- `PARLOR_SIGNUP` is the sign-up method, `none`, `password` or `email`. With `email`, signing up mails the player a temporary password. By default, sign-up is `none` when sign-in is `none`, and `password` when sign-in is `password`.
- `PARLOR_SIGNUP_MIN_AGE` is the age a new player confirms at sign-up, 13, 16 or 18. By default it is 0, and sign-up asks about no age. A terms page adds the player's agreement to it.
- `PARLOR_ADAPTERS` lists the server extensions to start, for example `web,telnet,admin`.
- `PARLOR_CONTRIBUTE_URL` is the address that `{contribute}` in the message of the day shows. By default it is this project's home. If it is empty, that line is left out.
- `PARLOR_DOCS_URL` is the docs site that the web pages link to. By default it is http://docs.parlornet.org/. If it is empty, the pages have no link to it.

The settings for an HTTPS proxy, for dial-in gateways and for memory are in [deploy/README.md](deploy/README.md). With `docker run`, give each setting with `-e`, as in `-e PARLOR_AUTH=none`. There, `PARLOR_MOTD_FILE` names a file with the message of the day, and `PARLOR_ADMIN=1` starts the admin menus even if they were turned off.

The site directory, `/srv/parlornet-site`, holds the site's own files. These are its message of the day, words for the welcome page and pages of its own. [A site of your own](deploy/README.md#a-site-of-your-own) in deploy/README.md describes them.

If you forget the admin password, clear it with this command and restart the parlor. The log then shows a new setup password.

```sh
docker exec parlornet python -m parlord.admin --db /data/parlord.db --reset-password
sudo systemctl restart parlornet
```

## Branches and releases

The version number is in `VERSION`. Changes go into the `dev` branch by pull request, and each one is squashed. `main` takes only merges from `dev`, and that is how a release is made.

Every pull request and every push to `main` runs the fast tests on Python 3.13 and builds the Docker image (`.github/workflows/ci.yml`). A pull request into `main` fails unless it comes from `dev`. Every push to `dev` runs the same tests and build on the new commit (`.github/workflows/dev.yml`).

`PARLOR_TESTS=fast python3 -m unittest discover -s tests` runs the fast tests, and `python3 -m unittest discover -s tests` runs them all. `python3 tests/run_tests.py` runs the same tests on several cores, one worker per CPU (`-j N` or `PARLOR_TEST_JOBS=N` sets the number), and the release and slow workflows use it. The slow tests play whole games through the server extensions and the bot, use real timers and run the long matrices. They run together with the fast tests every night and by hand on `dev` (`.github/workflows/slow.yml`), and before a release is tagged (`.github/workflows/release.yml`). `tests/speed.py` says which tests are slow and how they are marked.

There is no separate dev pre-release, so the `dev` branch is the dev build.

A push to `main` whose version has no release yet runs the release workflow (`.github/workflows/release.yml`). It runs the tests and builds the linux/amd64 image. It pushes the image to GitHub's container registry as `ghcr.io/eric-cgn/parlornet:<version>`, tags the commit `v<version>` and publishes a GitHub Release of the source. The release has a file named `IMAGE-DIGEST`, which names the image by its digest, so a parlor can pull the exact image that was built from the tag.

## License

The MIT License covers ParlorNet's code. It doesn't cover the name ParlorNet, its icons or its branding, and OneInAMillion Software keeps all rights to those. If you fork ParlorNet, give it a new name and icon. You can (and are encouraged to) say it's based on ParlorNet.

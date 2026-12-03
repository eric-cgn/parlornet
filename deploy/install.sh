#!/bin/sh
# Starts, or restarts, the ParlorNet container on a Docker host. Run it as root once the
# image is loaded on the host. Running it again replaces the container and keeps the data.
#   sudo sh install.sh parlornet:VERSION
# It publishes ports 6500 (HTTP), 6501 (native), 6502 (telnet), 6503 (IOS), 6505 (FIBS),
# 6506 (Outland, the container's port 4000), 6507 (DOoM), 6508 (GameMaster, through the ParlorNet
# rulebook), 6512 (NetBoxes), 6514 (batnav), 6515 (Awale), 6516 (Networdz),
# 6517 (NetLuff), which it also publishes as 1744, the port NetLuff always connects to, 6518 (ICDS,
# for xcheckers), 6519 (Worthy Opponent, dialed by modem), 6520 (GEnie's RSCARDS front ends, by
# WiFi modem or serial bridge) and 6521 (calls from dial-in gateways). The host's own firewall decides who
# can reach them.
# ParlorNet Play (6513, plain HTTP) is published on the host's loopback only, for a reverse proxy on the host
# that terminates TLS (deploy/README.md); PARLOR_PLAY_OPEN=1 publishes it like the players' ports instead, for
# a parlor without a proxy. The analytics intake (6522, plain HTTP, for events your own tools post) is published
# on the host's loopback only as well. It listens when analytics.intake is set (docs/analytics.md).
#
# These settings come from this script's environment, for example
#   sudo PARLOR_NAME=games.example.org PARLOR_AUTH=password PARLOR_SIGNUP=email sh install.sh IMAGE
#   PARLOR_NAME       the server's name, shown in its greeting and in the mail it sends
#   PARLOR_AUTH       how players sign in: none or password (default password)
#   PARLOR_SIGNUP     how they sign up: none, password, or email, which mails them a password
#                     (default: the one PARLOR_AUTH goes with, none or password)
#   PARLOR_SIGNUP_MIN_AGE  the age a new player confirms at sign-up: 13, 16 or 18 (default 0: none). With a
#                     terms page in the site directory the player is also asked to agree to it
#   PARLOR_WEB_HOSTS  the names the web answers to, comma-separated (default: any name)
#   PARLOR_WEB_URL    the web site's own address when a proxy serves it on the usual ports, such as
#                     https://games.example.org/; its pages name their address there as canonical. The core
#                     (in the sign-in mail) and the Play extension (in its links) give players this address
#                     for the plain web pages too, with no port
#   PARLOR_WEB_PROXIES  the proxy's address as the container sees it, whose X-Forwarded-For the web
#                     believes: 172.30.4.1 (this network's gateway) for a proxy on the host
#   PARLOR_WEB_REPORT_LINK  on (the default) or off: whether the footer of every web page links the report form
#   PARLOR_PLAY_URL   the address players open for ParlorNet Play, through the proxy, such as
#                     https://games.example.org/play/; the web's /play answers 301 there
#   PARLOR_PLAY_PROXIES  the proxy's address as the container sees it, whose X-Forwarded-For the Play
#                     extension believes: 172.30.4.1 (this network's gateway) for a proxy on the host
#   PARLOR_PLAY_OPEN=1  publish 6513 like the players' ports, not just on the host's loopback
#   PARLOR_PLAY_PUSH_CONTACT  your mailto: or https: address, which ParlorNet Play gives the browsers' push
#                     services; Play's push notifications are off without it (and without PARLOR_PLAY_URL)
#   PARLOR_DIALIN_GATEWAYS  the dial-in gateways' addresses as the container sees them, comma-separated; a
#                     call they carry to 6521 has the dial-in time limits (deploy/README.md)
#   PARLOR_DIALIN_CALL_MINS, PARLOR_DIALIN_USER_MONTH_MINS, PARLOR_DIALIN_POOL_MONTH_MINS  those limits in
#                     minutes: one call, one player in a month, the whole parlor in a month (75, 60, 150)
#   PARLOR_DEFAULT_CALL_MINS, PARLOR_DEFAULT_USER_MONTH_MINS, PARLOR_DEFAULT_POOL_MONTH_MINS  the same for
#                     every other connection to 6501 (none by default)
#   PARLOR_ALERTS_TO  the address (or up to five, comma-separated) that gets the admin alerts and the daily
#                     summary; there are no alerts without it (docs/alerts.md)
#   PARLOR_ALERTS_NOW, PARLOR_ALERTS_DAILY, PARLOR_ALERTS_DAILY_HOUR, PARLOR_ALERTS_MAX_PER_DAY  which events
#                     are mailed at once, which wait for the summary, the summary's hour (UTC) and the most
#                     alert mails a day
#   PARLOR_ALERTS_MAX_REPORTS_PER_DAY  the most report mails a day, counted apart from the other alerts (50)
#   PARLOR_CHAT_MODE  what players may say: open (any line, the default), preset (only the numbered phrases
#                     of phrases.txt in the site directory, or the 20 that come with ParlorNet) or off
#                     (docs/chat-commands.md, Chat modes)
#   PARLOR_ADAPTERS   the server extensions the container starts, comma-separated, until the admin menus
#                     choose them (default: every one)
#   PARLOR_ANALYTICS_ENABLED  on or off: whether events are collected (default on; docs/analytics.md)
#   PARLOR_ANALYTICS_KEEP_DAYS  how many days the built-in provider keeps events, 1 to 90 (default 7)
#   PARLOR_ANALYTICS_INTAKE  where the intake listens for events your own tools post, such as 0.0.0.0:6522
#                     (default: off). It also needs analytics.intake_key in the settings file
#   PARLOR_CUSTOM_DIR  where the directory of your own analytics providers is inside the container (/custom)
#   PARLOR_ASSESS_FILE  a Python file inside the container, usually in PARLOR_CUSTOM_DIR, that defines
#                     assess_user_input(field_type, input_value) and so replaces the check of the names and machine
#                     lines that players enter (docs/accounts.md, Judging input with your own code). The core loads it
#                     when it starts. Default: none
# The admin menus and /etc/parlornet/settings.conf can set them too, and take precedence.
#
# These settings place the container on the host, and they are read on every run:
#   PARLOR_PUBLISH_IP  the host address that the players' ports are published on (default: every address).
#                     The admin menus stay on the host's loopback, and so does Play without PARLOR_PLAY_OPEN.
#   PARLOR_FRONTEND_PUBLISH  a host address to publish the extension channel (6590) on, for server
#                     extensions on another host (deploy/README.md). Use the address of a private link to
#                     that host, such as WireGuard. Without it, the channel stays inside the container.
#   PARLOR_MEMORY     the container's memory limit, Docker's --memory (default 448m)
#   PARLOR_MEMORY_SWAP  the limit on memory and swap together, Docker's --memory-swap (default: Docker's own)
#   PARLOR_REMOTE_EXTENSIONS  the server extensions that run on another host, comma-separated, such as
#                     web,telnet,play. The script enrolls a key for each one that has none and puts a copy
#                     of every key in /srv/parlornet-keys. Copy those files to the other host.
#   PARLOR_CUSTOM_HOST_DIR  a directory on the host with your own analytics providers, mounted read-only at
#                     PARLOR_CUSTOM_DIR (/custom). The analytics extension loads each *.py file in it that defines a
#                     provider (docs/analytics.md). The core never loads it. Without it, only the built-in provider runs.
#   PARLOR_SITE_DIR   a directory on the host with the site's own files, such as /srv/parlornet-site, mounted
#                     read-only at /run/parlornet/site. motd.txt there is the message of the day, welcome.htm
#                     goes on the welcome page, pages/NAME.htm are pages of their own and pages/terms.htm is the
#                     terms and privacy page, which each new player must agree to (deploy/README.md, "A site
#                     of your own").
#                     Without it the container uses the image's own message of the day.
set -eu
IMAGE=${1:?usage: install.sh IMAGE}
SITE=
if [ -n "${PARLOR_SITE_DIR:-}" ]; then
	case $PARLOR_SITE_DIR in
	/*[!A-Za-z0-9/._-]* | [!/]*)
		echo "install.sh: PARLOR_SITE_DIR is an absolute path of letters, digits and / . _ -" >&2
		exit 2 ;;
	esac
	[ -d "$PARLOR_SITE_DIR" ] || { echo "install.sh: PARLOR_SITE_DIR $PARLOR_SITE_DIR is not a directory" >&2; exit 2; }
	SITE="-v $PARLOR_SITE_DIR:/run/parlornet/site:ro"
fi
CUSTOM=
if [ -n "${PARLOR_CUSTOM_HOST_DIR:-}" ]; then
	case $PARLOR_CUSTOM_HOST_DIR in
	/*[!A-Za-z0-9/._-]* | [!/]*)
		echo "install.sh: PARLOR_CUSTOM_HOST_DIR is an absolute path of letters, digits and / . _ -" >&2
		exit 2 ;;
	esac
	[ -d "$PARLOR_CUSTOM_HOST_DIR" ] || { echo "install.sh: PARLOR_CUSTOM_HOST_DIR $PARLOR_CUSTOM_HOST_DIR is not a directory" >&2; exit 2; }
	CUSTOM="-v $PARLOR_CUSTOM_HOST_DIR:${PARLOR_CUSTOM_DIR:-/custom}:ro"
fi
IP=${PARLOR_PUBLISH_IP:+$PARLOR_PUBLISH_IP:}
PLAY_IP=127.0.0.1:
[ "${PARLOR_PLAY_OPEN:-}" = 1 ] && PLAY_IP=$IP

# Its own bridge, 172.30.4.0/24; the container reaches out only to the SMTP relay and, for Play's push
# notifications, the browsers' push services (HTTPS)
docker network inspect parlor >/dev/null 2>&1 || docker network create --subnet 172.30.4.0/24 \
	-o com.docker.network.bridge.name=br-parlor parlor >/dev/null

# Players, tables and games live in SQLite here, outside the container. The
# container runs as uid 10042 with no capabilities; every process in it is that
# user (docs/security-design.md, Containment: the alternatives are opt-in).
install -d -m 700 -o 10042 -g 10042 /srv/parlornet

# Keys for the server extensions on another host. Each is enrolled in the core's key directory as the
# core's user, in a throwaway container with no network. An existing key is kept.
if [ -n "${PARLOR_REMOTE_EXTENSIONS:-}" ]; then
	REMOTE=$(echo "$PARLOR_REMOTE_EXTENSIONS" | tr ',' ' ')
	# shellcheck disable=SC2086
	docker run --rm --user 10042:10042 --cap-drop ALL --security-opt no-new-privileges --read-only \
		--tmpfs /tmp:size=16m --network none -v /srv/parlornet:/data --entrypoint python "$IMAGE" \
		-m parlord.frontends --keys /data/frontends add $REMOTE >/dev/null
	install -d -m 700 /srv/parlornet-keys
	echo "install.sh: copy these keys to the other host:"
	for n in $REMOTE; do
		install -m 400 "/srv/parlornet/frontends/$n.key" "/srv/parlornet-keys/$n.key"
		echo "  /srv/parlornet-keys/$n.key"
	done
fi

# The admin menus (6510) are published on the host's loopback only. From another
# machine, open an SSH tunnel to the host (ssh -L 6510:127.0.0.1:6510 HOST), then
# telnet 127.0.0.1 6510.
docker rm -f parlornet >/dev/null 2>&1 || true
# shellcheck disable=SC2046
docker run -d --name parlornet --restart unless-stopped --network parlor \
	$(for p in 6500 6501 6502 6503 6505 6507 6508 6512 6514 6515 6516 6517 6518 6519 6520 6521; do
		echo "-p $IP$p:$p"; done) \
	-p "${IP}6506:4000" -p "${IP}1744:6517" -p "${PLAY_IP}6513:6513" -p 127.0.0.1:6510:6510 -p 127.0.0.1:6522:6522 \
	$([ -n "${PARLOR_FRONTEND_PUBLISH:-}" ] && echo "-p $PARLOR_FRONTEND_PUBLISH:6590:6590 -e PARLOR_FRONTEND_HOST=0.0.0.0") \
	-e PARLOR_MOTD_FILE=/app/deploy/motd.txt \
	$(for v in PARLOR_NAME PARLOR_AUTH PARLOR_SIGNUP PARLOR_SIGNUP_MIN_AGE PARLOR_ADAPTERS PARLOR_WEB_HOSTS PARLOR_WEB_URL \
		PARLOR_WEB_PROXIES PARLOR_WEB_REPORT_LINK PARLOR_PLAY_URL PARLOR_PLAY_PROXIES \
		PARLOR_PLAY_PUSH_CONTACT PARLOR_DIALIN_GATEWAYS PARLOR_DIALIN_CALL_MINS PARLOR_DIALIN_USER_MONTH_MINS \
		PARLOR_DIALIN_POOL_MONTH_MINS PARLOR_DEFAULT_CALL_MINS PARLOR_DEFAULT_USER_MONTH_MINS \
		PARLOR_DEFAULT_POOL_MONTH_MINS PARLOR_ALERTS_TO PARLOR_ALERTS_NOW PARLOR_ALERTS_DAILY \
		PARLOR_ALERTS_DAILY_HOUR PARLOR_ALERTS_MAX_PER_DAY PARLOR_ALERTS_MAX_REPORTS_PER_DAY PARLOR_CHAT_MODE \
		PARLOR_ANALYTICS_ENABLED PARLOR_ANALYTICS_KEEP_DAYS PARLOR_ANALYTICS_INTAKE PARLOR_CUSTOM_DIR PARLOR_ASSESS_FILE; do
		eval "x=\${$v:-}"; [ -n "$x" ] && echo "-e $v=$x"; done) \
	-v /srv/parlornet:/data \
	$([ -f /etc/parlornet/settings.conf ] && echo "-v /etc/parlornet/settings.conf:/run/parlornet/settings.conf:ro") \
	$SITE $CUSTOM \
	--user 10042:10042 --read-only --tmpfs /tmp:size=16m --cap-drop ALL --security-opt no-new-privileges \
	--pids-limit 64 --memory "${PARLOR_MEMORY:-448m}" \
	$([ -n "${PARLOR_MEMORY_SWAP:-}" ] && echo "--memory-swap $PARLOR_MEMORY_SWAP") \
	"$IMAGE"

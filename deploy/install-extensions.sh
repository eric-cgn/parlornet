#!/bin/sh
# Runs some of a parlor's server extensions on this host, against a core on another host. Run it as root
# once the image is loaded here, with the core's extension channel and the names of the extensions:
#   sudo PARLOR_CORE=10.0.0.1:6590 sh install-extensions.sh parlornet:VERSION web telnet play
# Running it again replaces the containers and keeps the data. It removes the containers of extensions
# that an earlier run started and this one does not name.
#
# The core's host runs deploy/install.sh with PARLOR_FRONTEND_PUBLISH and PARLOR_REMOTE_EXTENSIONS, which
# publish its extension channel on a private link and give a key for each of these extensions. Copy each
# key to this host's key directory as NAME.key. deploy/README.md, "Server extensions on another host",
# shows both hosts.
#
# Each extension runs in a container of its own under its own uid, as in deploy/install-split.sh. The
# script makes the container's copy of its key belong to that uid, with mode 400, and mounts it read-only.
# Every container runs with --cap-drop ALL, no capability added, no-new-privileges and a read-only root.
# None uses host networking. They share one Docker network, parlor-ext, whose subnet is 172.30.6.0/24 and
# whose gateway is 172.30.6.1. The containers cannot reach each other on it. A proxy on this host reaches
# them from the gateway, so 172.30.6.1 is the value for PARLOR_WEB_PROXIES and PARLOR_PLAY_PROXIES.
#
# These settings come from this script's environment:
#   PARLOR_CORE       the core's extension channel as host:port, such as 10.0.0.1:6590 over WireGuard
#                     (required)
#   PARLOR_NATIVE     the core's public port as host:port, for the dial-in extension, which sends each call to
#                     the native protocol there with a PROXY header and the one-time token of the core's check
#                     (docs/adapters.md, Dial-in extension). Without it the extension uses the host of
#                     PARLOR_CORE and port 6501, so set it when the core's port 6501 is published on another
#                     address than the channel's. The core takes the header from any address, because of the token
#   PARLOR_PUBLISH_IP  the host address that the players' ports are published on (default: every address)
#   PARLOR_KEYDIR     the directory that holds the keys copied from the core's host (/srv/parlornet-keys)
#   PARLOR_DATA       the directory for the extensions' own files (/srv/parlornet-extensions). ParlorNet
#                     Play keeps its push subscriptions and its VAPID key in play/ there.
#   PARLOR_WEB_HOSTS, PARLOR_WEB_URL, PARLOR_WEB_PROXIES  the web's names, its own address behind a proxy,
#                     and the proxies it believes, as for deploy/install.sh
#   PARLOR_WEB_REPORT_LINK  on (the default) or off: whether the footer of every web page links the report form
#   PARLOR_PLAY_URL, PARLOR_PLAY_PROXIES, PARLOR_PLAY_PUSH_CONTACT  the same for ParlorNet Play. The web
#                     also takes PARLOR_PLAY_URL, for its links to Play, and Play also takes
#                     PARLOR_WEB_URL, for its links to the plain web pages.
#   PARLOR_PLAY_OPEN=1  publish 6513 like the players' ports. Without it, Play is on the host's loopback
#                     only, for a TLS proxy on this host.
#   PARLOR_SITE_DIR   a directory on this host with the site's own files, mounted read-only into the web
#                     extension's container: welcome.htm and pages/NAME.htm (deploy/README.md, "A site of your
#                     own"). The message of the day, motd.txt, belongs on the core's host.
#   PARLOR_CONTRIBUTE_URL  the address {contribute} stands for in those files (default: the project's home)
#   PARLOR_ANALYTICS_KEEP_DAYS, PARLOR_ANALYTICS_INTAKE, PARLOR_ANALYTICS_INTAKE_KEY  for the analytics
#                     extension (docs/analytics.md): how many days its built-in provider keeps events (7), where
#                     its intake listens for events that your own tools post, such as 0.0.0.0:6522 (off), and the
#                     key those tools send (the intake stays off without it). Published on this host's loopback
#                     address only. The extension keeps its database in analytics/ under PARLOR_DATA. Its
#                     container is the one place that can see PARLOR_CUSTOM_HOST_DIR
#   PARLOR_CUSTOM_HOST_DIR  a directory on this host with your own analytics providers, mounted read-only into
#                     the analytics extension's container, at PARLOR_CUSTOM_DIR (/custom). The daily summary's
#                     traffic section and the admin menus' Analytics screen show what this extension reports
#                     to the core, so they work with the extension on another host too
#   PARLOR_MEMORY     each container's memory limit, Docker's --memory (default 96m)
#   PARLOR_MEMORY_SWAP  each container's limit on memory and swap together, Docker's --memory-swap
#                     (default: Docker's own)
# The admin menus' values for these settings reach only the extensions in the core's container.
set -eu
IMAGE=${1:?usage: install-extensions.sh IMAGE NAME...}
shift
[ $# -gt 0 ] || { echo "usage: install-extensions.sh IMAGE NAME..." >&2; exit 2; }
CORE=${PARLOR_CORE:?"PARLOR_CORE is the core's extension channel, host:port"}
case $CORE in *:[0-9]*) ;; *) echo "install-extensions.sh: PARLOR_CORE is host:port" >&2; exit 2 ;; esac
case ${PARLOR_NATIVE:-:0} in *:[0-9]*) ;; *) echo "install-extensions.sh: PARLOR_NATIVE is host:port" >&2; exit 2 ;; esac
case ${PARLOR_NATIVE:-} in *[!A-Za-z0-9.:_-]*) echo "install-extensions.sh: PARLOR_NATIVE is host:port" >&2; exit 2 ;; esac
KEYDIR=${PARLOR_KEYDIR:-/srv/parlornet-keys}
DATA=${PARLOR_DATA:-/srv/parlornet-extensions}
IP=${PARLOR_PUBLISH_IP:+$PARLOR_PUBLISH_IP:}
PLAY_IP=127.0.0.1:
[ "${PARLOR_PLAY_OPEN:-}" = 1 ] && PLAY_IP=$IP
MEMORY="--memory ${PARLOR_MEMORY:-96m}"
CUSTOM=
if [ -n "${PARLOR_CUSTOM_HOST_DIR:-}" ]; then
	case $PARLOR_CUSTOM_HOST_DIR in
	/*[!A-Za-z0-9/._-]* | [!/]*)
		echo "install-extensions.sh: PARLOR_CUSTOM_HOST_DIR is an absolute path of letters, digits and / . _ -" >&2
		exit 2 ;;
	esac
	[ -d "$PARLOR_CUSTOM_HOST_DIR" ] || { echo "install-extensions.sh: PARLOR_CUSTOM_HOST_DIR $PARLOR_CUSTOM_HOST_DIR is not a directory" >&2; exit 2; }
	CUSTOM="-v $PARLOR_CUSTOM_HOST_DIR:${PARLOR_CUSTOM_DIR:-/custom}:ro"
fi
SITE=
if [ -n "${PARLOR_SITE_DIR:-}" ]; then
	case $PARLOR_SITE_DIR in
	/*[!A-Za-z0-9/._-]* | [!/]*)
		echo "install-extensions.sh: PARLOR_SITE_DIR is an absolute path of letters, digits and / . _ -" >&2
		exit 2 ;;
	esac
	[ -d "$PARLOR_SITE_DIR" ] || { echo "install-extensions.sh: PARLOR_SITE_DIR $PARLOR_SITE_DIR is not a directory" >&2; exit 2; }
	SITE="-v $PARLOR_SITE_DIR:/run/parlornet/site:ro"
fi
if [ -n "${PARLOR_MEMORY_SWAP:-}" ]; then MEMORY="$MEMORY --memory-swap $PARLOR_MEMORY_SWAP"; fi
NET=parlor-ext
LABEL=org.parlornet.extension

# The server extensions players connect to (adapters/catalog.py), with the uid each has in the image, the
# port it listens on, the host ports it is published on, and the port it declares to the core when that is
# another one. The admin menus and the bot stay with the core.
EXTENSIONS="web 10043 adapters.web 6500 6500 -
telnet 10044 adapters.telnet 6502 6502 -
ios 10045 adapters.ios 6503 6503 -
fibs 10047 adapters.fibs 6505 6505 -
outland 10048 adapters.outland 4000 6506 6506
doom 10051 adapters.doom 6507 6507 -
gamemaster 10052 adapters.gamemaster 6508 6508 -
netsprocket 10054 adapters.netsprocket 6512 6512 -
play 10055 adapters.playserver 6513 6513 -
batnav 10057 adapters.batnav 6514 6514 -
awale 10056 adapters.awale 6515 6515 -
networdz 10061 adapters.networdz 6516 6516 -
netluff 10058 adapters.netluff 6517 6517,1744 1744
icds 10059 adapters.icds 6518 6518 -
worthy 10060 adapters.worthy 6519 6519 -
rscards 10062 adapters.rscards 6520 6520 -
dialin 10063 adapters.dialin 6521 6521 -
analytics 10064 adapters.analytics 6522 6522 -"

for n in "$@"; do
	case $n in *[!a-z0-9-]* | "") n= ;; esac
	if [ -z "$n" ] || ! echo "$EXTENSIONS" | grep -q "^$n "; then
		echo "install-extensions.sh: $* names an extension that this script does not run" >&2
		exit 2
	fi
	if [ ! -f "$KEYDIR/$n.key" ]; then
		echo "install-extensions.sh: $KEYDIR/$n.key is missing. Copy it from the core's host." >&2
		exit 2
	fi
done

docker network inspect "$NET" >/dev/null 2>&1 || docker network create --subnet 172.30.6.0/24 --gateway 172.30.6.1 \
	-o com.docker.network.bridge.name=br-parlor-ext -o com.docker.network.bridge.enable_icc=false "$NET" >/dev/null

# the same flags for every container: no capabilities, nothing gained by exec, read-only
SAFE="--cap-drop ALL --security-opt no-new-privileges --read-only --tmpfs /tmp:size=16m"
install -d -m 700 -o 0 -g 0 "$KEYDIR" "$DATA"

# The containers of an earlier run that this one does not name
for c in $(docker ps -aq --filter "label=$LABEL"); do
	n=$(docker inspect -f "{{index .Config.Labels \"$LABEL\"}}" "$c")
	case " $* " in *" $n "*) ;; *) docker rm -fv "$c" >/dev/null ;; esac
done

for n in "$@"; do
	read -r name uid module port publish declare <<EOF
$(echo "$EXTENSIONS" | grep "^$n ")
EOF
	chown "$uid:$uid" "$KEYDIR/$name.key"
	chmod 400 "$KEYDIR/$name.key"
	ports=
	for p in $(echo "$publish" | tr ',' ' '); do
		case $name in
		play) ports="$ports -p $PLAY_IP$p:$port" ;;
		analytics) ports="$ports -p 127.0.0.1:$p:$port" ;;
		*) ports="$ports -p $IP$p:$port" ;;
		esac
	done
	extra=
	if [ "$declare" != - ]; then extra="--public-port $declare"; fi
	if [ "$name" = dialin ] && [ -n "${PARLOR_NATIVE:-}" ]; then extra="$extra --native $PARLOR_NATIVE"; fi
	vars=
	if [ "$name" = web ]; then vars="PARLOR_WEB_HOSTS PARLOR_WEB_URL PARLOR_WEB_PROXIES PARLOR_WEB_REPORT_LINK PARLOR_PLAY_URL PARLOR_CONTRIBUTE_URL"; fi
	if [ "$name" = play ]; then vars="PARLOR_PLAY_URL PARLOR_WEB_URL PARLOR_PLAY_PROXIES PARLOR_PLAY_PUSH_CONTACT"; fi
	if [ "$name" = analytics ]; then
		vars="PARLOR_ANALYTICS_KEEP_DAYS PARLOR_ANALYTICS_INTAKE PARLOR_ANALYTICS_INTAKE_KEY PARLOR_CUSTOM_DIR"
	fi
	env=
	for v in $vars; do
		eval "x=\${$v:-}"
		if [ -n "$x" ]; then env="$env -e $v=$x"; fi
	done
	data=
	if [ "$name" = web ] && [ -n "$SITE" ]; then      # the site's own files, read-only
		data="$SITE -e PARLOR_SITE=/run/parlornet/site"
	fi
	if [ "$name" = play ]; then         # Play's own files: push subscriptions and its VAPID key
		install -d -m 700 -o "$uid" -g "$uid" "$DATA/play"
		data="-v $DATA/play:/data -e PARLOR_PLAY_DATA=/data"
	fi
	listen="--host 0.0.0.0 --port $port"
	if [ "$name" = analytics ]; then    # its database, the custom providers (read-only), and no listening arguments:
		install -d -m 700 -o "$uid" -g "$uid" "$DATA/analytics"     # the intake's address is analytics.intake
		data="-v $DATA/analytics:/data -e PARLOR_ANALYTICS_DATA=/data $CUSTOM"
		listen=
	fi
	docker rm -fv "parlornet-$name" >/dev/null 2>&1 || true     # -v: the image's empty /data volume
	# shellcheck disable=SC2086
	docker run -d --name "parlornet-$name" --label "$LABEL=$name" --restart unless-stopped --network "$NET" \
		--user "$uid:$uid" $SAFE --no-healthcheck --pids-limit 16 $MEMORY $ports $env $data \
		-v "$KEYDIR/$name.key:/run/parlornet/key:ro" --entrypoint python "$IMAGE" \
		-m "$module" $listen --core "$CORE" --key /run/parlornet/key $extra >/dev/null
done
echo "install-extensions.sh: started $* against the core at $CORE"

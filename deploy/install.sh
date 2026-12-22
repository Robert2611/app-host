#!/bin/bash
# Install or update app-host on Debian 13. Run as root; running it again
# updates the program and keeps every setting that is already there.
#
#   sudo ./install.sh                  newest release
#   sudo ./install.sh --version v1.2.0 a given release
#   sudo ./install.sh --wheels DIR     the two wheels in DIR (for tests)
#   sudo ./install.sh --reconfigure    ask for every setting again
#
# Settings that are missing are asked for. Without a terminal they come from
# the environment: APP_HOST_USER, APP_HOST_PASSWORD, APP_HOST_PORT,
# GHCR_USER (or "none"), GHCR_TOKEN, NAS_SHARE (//host/share, or "none"), NAS_USER,
# NAS_PASSWORD. APP_HOST_PYTHON replaces python3 (must be 3.13 or newer).
set -euo pipefail

REPOSITORY="Robert2611/app-host"
SERVICE_USER="app-host"
INSTALL_DIR="/opt/app-host"
ETC_DIR="/etc/app-host"
STATE_DIR="/var/lib/app-host"
NAS_DIR="/mnt/app-backup"
SECRETS="$ETC_DIR/secrets.env"
SERVICE_ENV="$ETC_DIR/service.env"
NAS_CREDENTIALS="$ETC_DIR/nas.credentials"
FSTAB_MARK="# app-host NAS"
PYTHON="${APP_HOST_PYTHON:-python3}"

version="" wheels="" reconfigure=no
while [ $# -gt 0 ]; do
    case "$1" in
        --version) version="$2"; shift 2 ;;
        --wheels) wheels="$(realpath "$2")"; shift 2 ;;
        --reconfigure) reconfigure=yes; shift ;;
        -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
        *) echo "Unbekannte Option: $1" >&2; exit 2 ;;
    esac
done

say() { printf '\n== %s\n' "$*"; }
fail() { printf 'Fehler: %s\n' "$*" >&2; exit 1; }
as_service() { runuser -u "$SERVICE_USER" -- "$@"; }

# ask NAME "Frage" [default] [secret]: the value from the environment or the terminal
ask() {
    local name="$1" question="$2" default="${3:-}" secret="${4:-}" value="${!1:-}"
    if [ -z "$value" ] && [ ! -t 0 ]; then
        value="$default"
        [ -n "$value" ] || fail "$name fehlt (ohne Terminal kommt es aus der Umgebung)"
    fi
    if [ -z "$value" ]; then
        local hint=""; [ -n "$default" ] && hint=" [$default]"
        if [ -n "$secret" ]; then read -rsp "$question$hint: " value; echo; else read -rp "$question$hint: " value; fi
        value="${value:-$default}"
    fi
    case "$value" in *$'\n'*|*$'\r'*) fail "$name darf keinen Zeilenumbruch enthalten" ;; esac
    printf -v "$name" '%s' "$value"
}

# the value of KEY in an env file, empty when missing
read_value() { [ -f "$2" ] && sed -n "s/^$1=//p" "$2" | tail -n1 || true; }

[ "$(id -u)" = 0 ] || fail "bitte mit sudo ausführen"

say "Pakete"
missing=()
command -v curl >/dev/null || missing+=(curl)
"$PYTHON" -c 'import venv, ensurepip' 2>/dev/null || missing+=(python3-venv)
command -v docker >/dev/null || missing+=(docker.io docker-compose)
if [ ${#missing[@]} -gt 0 ]; then
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${missing[@]}"
fi
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 13))' || fail "$PYTHON ist älter als 3.13"
docker compose version >/dev/null 2>&1 || fail "docker compose fehlt (Paket docker-compose)"
systemctl enable --now docker >/dev/null

say "Benutzer $SERVICE_USER"
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$STATE_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
fi
usermod -aG docker "$SERVICE_USER"
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$STATE_DIR"
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0755 "$INSTALL_DIR"
# install -d gives the owner only to the last folder: the self-update writes
# into wheels/ as app-host, so it gets its own call (and a chown on re-runs)
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0755 "$INSTALL_DIR/wheels"
chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR/wheels"
install -d -o root -g "$SERVICE_USER" -m 0750 "$ETC_DIR"

say "Zugangsdaten"
if [ "$reconfigure" = yes ] || [ ! -f "$SECRETS" ]; then
    ask APP_HOST_USER "Benutzername der Oberfläche" "$(read_value APP_HOST_USER "$SECRETS" || true)"
    APP_HOST_USER="${APP_HOST_USER:-admin}"
    ask APP_HOST_PASSWORD "Passwort der Oberfläche (mindestens 8 Zeichen)" "" secret
    ask GHCR_USER "GitHub-Benutzer für ghcr.io (none: nur öffentliche Images)" "$(read_value GHCR_USER "$SECRETS" || true)"
    if [ "$GHCR_USER" = none ]; then GHCR_USER="" GHCR_TOKEN=""; else ask GHCR_TOKEN "GitHub-Token mit read:packages" "" secret; fi
    write_secrets=yes
else
    echo "$SECRETS ist vorhanden (neu eingeben mit --reconfigure)"
    write_secrets=no
fi

if [ "$reconfigure" = yes ] || [ ! -f "$SERVICE_ENV" ]; then
    ask APP_HOST_PORT "Port der Oberfläche" "$(read_value APP_HOST_PORT "$SERVICE_ENV" || true)"
    APP_HOST_PORT="${APP_HOST_PORT:-8090}"
    [[ "$APP_HOST_PORT" =~ ^[0-9]+$ ]] || fail "der Port ist keine Zahl"
    install -o root -g root -m 0644 /dev/null "$SERVICE_ENV"
    printf 'APP_HOST_PORT=%s\n' "$APP_HOST_PORT" > "$SERVICE_ENV"
fi
APP_HOST_PORT="$(read_value APP_HOST_PORT "$SERVICE_ENV")"

say "Programm"
work="$(mktemp -d)"; chmod 0755 "$work"
trap 'rm -rf "$work"' EXIT
if [ -n "$wheels" ]; then
    cp "$wheels"/app_host-*.whl "$wheels"/app_host_client-*.whl "$work"/
else
    if [ -z "$version" ]; then
        version="$(curl -fsSL "https://api.github.com/repos/$REPOSITORY/releases/latest" \
            | "$PYTHON" -c 'import json, sys; print(json.load(sys.stdin)["tag_name"])')" \
            || fail "kein Release von $REPOSITORY gefunden"
    fi
    for package in app_host app_host_client; do
        curl -fsSL -o "$work/$package-${version#v}-py3-none-any.whl" \
            "https://github.com/$REPOSITORY/releases/download/$version/$package-${version#v}-py3-none-any.whl" \
            || fail "$package ${version#v} ließ sich nicht laden"
    done
fi
new_version="$(basename "$work"/app_host-*.whl | cut -d- -f2)"
[ -f "$work/app_host_client-$new_version-py3-none-any.whl" ] || fail "die Wheels haben nicht dieselbe Version"
# kept for the self-update, which can go back to this version
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" "$INSTALL_DIR/wheels/$new_version"
install -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0644 "$work"/*.whl "$INSTALL_DIR/wheels/$new_version/"
[ -x "$INSTALL_DIR/venv/bin/python" ] || as_service "$PYTHON" -m venv "$INSTALL_DIR/venv"
as_service "$INSTALL_DIR/venv/bin/python" -m pip install -q --disable-pip-version-check --upgrade pip
as_service "$INSTALL_DIR/venv/bin/python" -m pip install -q --disable-pip-version-check --force-reinstall --no-deps \
    "$INSTALL_DIR/wheels/$new_version"/*.whl
as_service "$INSTALL_DIR/venv/bin/python" -m pip install -q --disable-pip-version-check "$INSTALL_DIR/wheels/$new_version"/*.whl
echo "app-host $new_version installiert"

if [ "$write_secrets" = yes ]; then
    hash="$(printf '%s\n' "$APP_HOST_PASSWORD" | "$INSTALL_DIR/venv/bin/app-host-password")" || exit 1
    umask 027
    {
        printf 'APP_HOST_USER=%s\n' "$APP_HOST_USER"
        printf 'APP_HOST_PASSWORD_HASH=%s\n' "$hash"
        printf 'GHCR_USER=%s\n' "$GHCR_USER"
        printf 'GHCR_TOKEN=%s\n' "$GHCR_TOKEN"
    } > "$SECRETS.tmp"
    chown root:"$SERVICE_USER" "$SECRETS.tmp"; chmod 0640 "$SECRETS.tmp"
    mv "$SECRETS.tmp" "$SECRETS"
    umask 022
    say "Anmeldung bei ghcr.io"
    if [ -n "$GHCR_USER" ]; then
        # docker keeps it in ~app-host/.docker/config.json, for pulling the app images
        printf '%s' "$GHCR_TOKEN" | as_service env HOME="$STATE_DIR" docker login ghcr.io -u "$GHCR_USER" --password-stdin >/dev/null
        echo "angemeldet als $GHCR_USER"
    else
        as_service env HOME="$STATE_DIR" docker logout ghcr.io >/dev/null 2>&1 || true
        echo "ohne Anmeldung: nur öffentliche Images"
    fi
fi

say "NAS"
# the entry is the line after a line that is exactly the mark; mount only
# takes "#" at the start of a line as a comment
fstab_without_entry() {
    awk -v mark="$FSTAB_MARK" -v dir="$NAS_DIR" '
        $0 == mark { skip = 1; next }
        skip { skip = 0; if ($2 == dir) next }
        index($0, mark) || $2 == dir { next }   # also the invalid line of 0.2.0
        { print }' /etc/fstab
}
# the share itself, not only the automount point systemd puts there
nas_mounted() { findmnt -n -t cifs --mountpoint "$NAS_DIR" >/dev/null; }
if [ "$reconfigure" = yes ] || ! grep -qxF "$FSTAB_MARK" /etc/fstab; then
    ask NAS_SHARE "NAS-Freigabe (//host/freigabe, oder none für keine Sicherungen)" "none"
    if [ "$NAS_SHARE" = none ]; then
        if grep -qF "$FSTAB_MARK" /etc/fstab; then  # also the invalid line of 0.2.0
            mountpoint -q "$NAS_DIR" && umount "$NAS_DIR" || true
            fstab_without_entry > /etc/fstab.app-host.tmp
            mv /etc/fstab.app-host.tmp /etc/fstab
            rm -f "$NAS_CREDENTIALS"
            systemctl daemon-reload
        fi
        echo "Ohne NAS legt app-host keine Sicherungen an (die Oberfläche warnt)."
    else
        [[ "$NAS_SHARE" =~ ^//[^/[:space:]]+/[^[:space:]]+$ ]] || fail "die Freigabe muss //host/freigabe sein"
        ask NAS_USER "Benutzer auf dem NAS"
        ask NAS_PASSWORD "Passwort auf dem NAS" "" secret
        command -v mount.cifs >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q cifs-utils
        rm -f "$NAS_CREDENTIALS.bak"
        [ ! -f "$NAS_CREDENTIALS" ] || cp -p "$NAS_CREDENTIALS" "$NAS_CREDENTIALS.bak"
        install -o root -g root -m 0600 /dev/null "$NAS_CREDENTIALS"
        printf 'username=%s\npassword=%s\n' "$NAS_USER" "$NAS_PASSWORD" > "$NAS_CREDENTIALS"
        install -d -m 0755 "$NAS_DIR"
        uid="$(id -u "$SERVICE_USER")" gid="$(id -g "$SERVICE_USER")"
        fstab_without_entry > /etc/fstab.app-host.tmp
        printf '%s\n%s %s cifs credentials=%s,uid=%s,gid=%s,file_mode=0640,dir_mode=0750,_netdev,nofail,x-systemd.automount 0 0\n' \
            "$FSTAB_MARK" "$NAS_SHARE" "$NAS_DIR" "$NAS_CREDENTIALS" "$uid" "$gid" >> /etc/fstab.app-host.tmp
        # only parse errors: other entries of the VM may have their own complaints
        if grep -q 'parse error at line' <<<"$(findmnt --verify --tab-file /etc/fstab.app-host.tmp 2>&1 || true)"; then
            rm -f /etc/fstab.app-host.tmp
            fail "die neue Zeile für /etc/fstab ist ungültig; /etc/fstab bleibt unverändert"
        fi
        cp -p /etc/fstab /etc/fstab.app-host.bak
        mv /etc/fstab.app-host.tmp /etc/fstab
        systemctl daemon-reload
        mountpoint -q "$NAS_DIR" && umount "$NAS_DIR" || true
        if ! mount "$NAS_DIR"; then
            # back to the old fstab and credentials, so the next run asks for the share again
            mv /etc/fstab.app-host.bak /etc/fstab
            if [ -f "$NAS_CREDENTIALS.bak" ]; then mv "$NAS_CREDENTIALS.bak" "$NAS_CREDENTIALS"; else rm -f "$NAS_CREDENTIALS"; fi
            systemctl daemon-reload
            grep -qxF "$FSTAB_MARK" /etc/fstab && mount "$NAS_DIR" 2>/dev/null || true  # the share before, if any
            fail "die NAS-Freigabe ließ sich nicht einbinden; /etc/fstab ist unverändert. Lässt sich der Name des NAS nicht auflösen, seine IP angeben (//192.168.x.y/freigabe)."
        fi
        rm -f /etc/fstab.app-host.bak "$NAS_CREDENTIALS.bak"
    fi
elif ! nas_mounted; then
    # set up before, but not mounted now (NAS off, name or password changed)
    mount "$NAS_DIR" 2>/dev/null || true
    nas_mounted || echo "Warnung: $NAS_DIR ist nicht eingebunden; es werden keine Sicherungen angelegt. Prüfen mit: mount $NAS_DIR; neu einrichten mit: install.sh --reconfigure"
fi
if nas_mounted && [ ! -e "$NAS_DIR/.nas-marker" ]; then
    # without the marker app-host writes nothing, so backups never land on the local disk
    as_service touch "$NAS_DIR/.nas-marker"
    echo "Markierung $NAS_DIR/.nas-marker angelegt"
fi

say "Dienst"
# the release puts deploy/app-host.service in here; from a checkout it is read next to this script
unit="$(cat <<'UNIT'
@@SERVICE_UNIT@@
UNIT
)"
if [ "$unit" = "@@SERVICE_UNIT@@" ]; then
    unit="$(cat "$(dirname "$(realpath "$0")")/app-host.service")"
fi
printf '%s\n' "$unit" > /etc/systemd/system/app-host.service
systemctl daemon-reload
systemctl enable app-host >/dev/null
systemctl restart app-host
for _ in $(seq 30); do
    status="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$APP_HOST_PORT/api/status" || true)"
    [ "$status" = 401 ] && break
    sleep 1
done
[ "$status" = 401 ] || { journalctl -u app-host -n 30 --no-pager; fail "app-host antwortet nicht auf Port $APP_HOST_PORT"; }
echo "app-host $new_version läuft: http://$(hostname -I | cut -d' ' -f1):$APP_HOST_PORT/"

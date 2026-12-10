#!/bin/bash
# FiberFR operator screen: full-screen Firefox on the outlet service's operator page.
# Started at login by fiberfr-screen.desktop. Read-only: the page has no controls.
#   install -m 755 deploy/fiberfr-screen.sh ~/fiber-outlet/fiberfr-screen.sh
#   cp deploy/fiberfr-screen.desktop ~/.config/autostart/
set -u
URL="http://127.0.0.1:${FIBERFR_PORT:-8751}/"
# Not a hidden directory: Firefox installed as a snap cannot read dot-directories in $HOME.
PROFILE="${FIBERFR_PROFILE:-$HOME/fiber-outlet/screen-profile}"

# The service opens this port before it waits for the plugs, so this is normally quick.
until curl --silent --fail --max-time 2 --output /dev/null "${URL}api/operator"; do
    sleep 1
done
mkdir -p "$PROFILE"
exec firefox --kiosk --no-remote --profile "$PROFILE" "$URL"

#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
exec /bin/sh "$root/Aurea.app/Contents/Resources/launch-unix.sh" Linux "$root/portable"

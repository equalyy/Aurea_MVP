#!/bin/sh
set -eu

platform=$1
archives=$2
architecture=$(uname -m)

case "$platform:$architecture" in
    Linux:x86_64) variant=Linux-x64 ;;
    Linux:aarch64|Linux:arm64) variant=Linux-arm64 ;;
    macOS:x86_64) variant=macOS-Intel ;;
    macOS:arm64|macOS:aarch64) variant=macOS-Apple-Silicon ;;
    *) printf 'Aurea: unsupported system %s / %s\n' "$platform" "$architecture" >&2; exit 1 ;;
esac

case "$platform" in
    macOS)
        cache=$HOME/Library/Caches/Aurea/portable-v1.1.0
        entry=Aurea.app/Contents/MacOS/Aurea
        ;;
    Linux)
        cache=${XDG_CACHE_HOME:-"$HOME/.cache"}/aurea/portable-v1.1.0
        entry=Aurea/Aurea
        ;;
esac

application=$cache/$variant/$entry
if [ ! -x "$application" ]; then
    mkdir -p "$cache"
    staging=$(mktemp -d "$cache/.aurea.XXXXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    mkdir "$staging/$variant"
    tar -xzf "$archives/Aurea-$variant.tar.gz" -C "$staging/$variant"
    test -x "$staging/$variant/$entry"
    if ! mv "$staging/$variant" "$cache" 2>/dev/null && [ ! -x "$application" ]; then
        printf 'Aurea: could not prepare the application folder %s\n' "$cache" >&2
        exit 1
    fi
    rm -rf -- "$staging"
    trap - EXIT
fi
exec "$application"

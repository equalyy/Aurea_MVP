#!/bin/sh
# Общий запуск для Linux и macOS. Подбирает архив по архитектуре и хранит распакованную копию в кеше.
set -eu

platform=$1
archives=$2
architecture=$(uname -m)

# Имя варианта совпадает с именем встроенного архива.
case "$platform:$architecture" in
    Linux:x86_64) variant=Linux-x64 ;;
    Linux:aarch64|Linux:arm64) variant=Linux-arm64 ;;
    macOS:x86_64) variant=macOS-Intel ;;
    macOS:arm64|macOS:aarch64) variant=macOS-Apple-Silicon ;;
    *) printf 'Aurea: unsupported system %s / %s\n' "$platform" "$architecture" >&2; exit 1 ;;
esac

# Кеш и путь к исполняемому файлу зависят от системы.
case "$platform" in
    macOS)
        cache=$HOME/Library/Caches/Aurea/portable-v1.1.1
        entry=Aurea.app/Contents/MacOS/Aurea
        ;;
    Linux)
        cache=${XDG_CACHE_HOME:-"$HOME/.cache"}/aurea/portable-v1.1.1
        entry=Aurea/Aurea
        ;;
esac

application=$cache/$variant/$entry
# При первом запуске распаковываем во временную папку и переносим только готовый комплект.
if [ ! -x "$application" ]; then
    mkdir -p "$cache"
    staging=$(mktemp -d "$cache/.aurea.XXXXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    mkdir "$staging/$variant"
    tar -xzf "$archives/Aurea-$variant.tar.gz" -C "$staging/$variant"
    test -x "$staging/$variant/$entry"
    # Если другое окно уже успело подготовить кеш, используем его.
    if ! mv "$staging/$variant" "$cache" 2>/dev/null && [ ! -x "$application" ]; then
        printf 'Aurea: could not prepare the application folder %s\n' "$cache" >&2
        exit 1
    fi
    rm -rf -- "$staging"
    trap - EXIT
fi
# Распакованный сценарий вызывает локальный Python и открывает сайт в браузере.
exec "$application"

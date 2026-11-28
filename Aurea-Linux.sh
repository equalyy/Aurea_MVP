#!/bin/sh
# Сценарий запуска из полного ZIP для Linux. Определяет папку проекта по пути самого файла.
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
# Общий сценарий выбирает архив для архитектуры и запускает распакованный пакет.
exec /bin/sh "$root/Aurea.app/Contents/Resources/launch-unix.sh" Linux "$root/portable"

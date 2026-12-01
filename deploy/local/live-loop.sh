#!/usr/bin/env bash
# LIVE: перезапуск воркера после потери сигнала (stream_gap, обрыв RTSP, публикатор ещё не подключён).
# Воркер при разрыве закрывает визиты как «требует проверки» и завершается; здесь — повтор с паузой 2→4→5 с (iPhone переподключается быстро).
# SIGINT/SIGTERM (down.sh) передаётся воркеру, после его завершения цикл выходит.
child=""; stop=0; delay=2
trap 'stop=1; [ -n "$child" ] && kill -INT "$child" 2>/dev/null' INT TERM
while [ "$stop" = 0 ]; do
  started=$(date +%s)
  "$@" & child=$!
  while kill -0 "$child" 2>/dev/null; do wait "$child"; rc=$?; done
  child=""
  [ "$stop" = 1 ] && break
  ran=$(( $(date +%s) - started )); [ "$ran" -ge 60 ] && delay=2
  echo "$(date -u +%FT%TZ) live: воркер завершился (код ${rc:-?}, ${ran} с), повтор через ${delay} с"
  sleep "$delay" & wait $!
  delay=$(( delay * 2 > 5 ? 5 : delay * 2 ))
done
echo "$(date -u +%FT%TZ) live: остановлен"

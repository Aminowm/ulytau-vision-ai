#!/usr/bin/env bash
# Сторож сервера защиты. Запускается из defense.sh start под caffeinate (Mac не засыпает, пока сторож жив).
#  - каждые 10 с: главная и API обоих стендов; упавший процесс — перезапуск штатным up.sh;
#    API жив, но не отвечает 60 с — down + up (состояние показа хранится в run/demo-state.json);
#  - дубли воркеров одной камеры — предупреждение (запуск воркера и так защищён блокировкой M19);
#  - связь Tailscale: переходы «есть / нет» в журнал; после восстановления сети Funnel возвращается сам;
#    если владелец включал Funnel через defense.sh funnel-on, а публикация пропала — восстановить её;
#  - раз в минуту: RAM, swap, CPU, диск, питание → monitor.log; предупреждения при нехватке ресурсов.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
D="$HERE/defense.sh"
RELEASE="${UV_RELEASE_DIR:-$HOME/Projects/ulytau-release}"
STATE="${UV_DEFENSE_STATE:-$RELEASE/data/defense}"
LOGS="$STATE/logs"
TS="${UV_TAILSCALE:-/Applications/Tailscale.app/Contents/MacOS/Tailscale}"
say() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
healthy() { curl -fsS -m 4 "http://127.0.0.1:$1/healthz" >/dev/null 2>&1; }
api_alive() { local f="$RELEASE/data/$1/run/api.pid"; [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; }

trap 'say "сторож остановлен"; exit 0' TERM INT
say "сторож запущен (pid $$)"
FAIL_yellow=0; FAIL_parking=0
fails() { eval "echo \$FAIL_$1"; }
setfails() { eval "FAIL_$1=$2"; }
i=0; net=""
while true; do
  healthy 8140 || { say "главная не отвечает — перезапуск"; "$D" _ensure-landing >>"$LOGS/defense.log" 2>&1 && say "главная восстановлена"; }

  for x in "yellow 8141 release-yellow" "parking 8142 release-parking"; do
    set -- $x
    if healthy "$2"; then
      [ "$(fails "$1")" -gt 0 ] && say "$1: снова отвечает"
      setfails "$1" 0; continue
    fi
    setfails "$1" $(( $(fails "$1") + 1 ))
    if ! api_alive "$3"; then
      say "$1: API не работает — перезапуск"
      "$D" _up "$1" >>"$LOGS/defense.log" 2>&1 && say "$1: API перезапущен" || say "$1: ОШИБКА перезапуска (см. defense.log)"
    elif [ "$(fails "$1")" -ge 6 ]; then
      say "$1: API завис (нет ответа 60 с) — down + up"
      "$D" _down "$1" >>"$LOGS/defense.log" 2>&1; "$D" _up "$1" >>"$LOGS/defense.log" 2>&1 && say "$1: API перезапущен"
      setfails "$1" 0
    fi
  done

  for cam in cam-y-demo cam-y-01 cam-p-demo cam-p-01; do
    n=$(pgrep -f "cv\.worker.*--camera $cam( |$)" | wc -l | tr -d ' ')
    [ "$n" -gt 1 ] && say "ВНИМАНИЕ: воркеров камеры $cam — $n (ожидается не больше 1)"
  done

  if [ -x "$TS" ]; then
    if "$TS" status >/dev/null 2>&1; then now=up; else now=down; fi
    [ "$now" != "$net" ] && { say "Tailscale: $([ "$now" = up ] && echo 'связь есть' || echo 'НЕТ связи — стенды работают локально, ждём сеть')"; net=$now; }
    if [ "$now" = up ] && [ -f "$STATE/funnel.enabled" ] && [ $((i % 6)) -eq 0 ]; then
      fs="$("$TS" funnel status 2>&1 || true)"
      if ! echo "$fs" | grep -q "Funnel on"; then
        say "Funnel был включён владельцем, но публикация пропала — восстанавливаю"
        "$D" funnel-on >>"$LOGS/defense.log" 2>&1 && say "Funnel восстановлен" || say "ОШИБКА восстановления Funnel"
      fi
    fi
  fi

  if [ $((i % 6)) -eq 0 ]; then
    r="$("$D" monitor 2>/dev/null)"
    say "$r" >>"$LOGS/monitor.log"
    mem=$(sed -nE 's/.*mem_free=([0-9]+)%.*/\1/p' <<<"$r"); disk=$(sed -nE 's/.*disk_free=([0-9]+)GB.*/\1/p' <<<"$r")
    [ -n "$mem" ] && [ "$mem" -lt 15 ] && say "ВНИМАНИЕ: свободной памяти $mem% — закройте лишние приложения"
    [ -n "$disk" ] && [ "$disk" -lt 5 ] && say "ВНИМАНИЕ: на диске осталось $disk ГБ"
    grep -q "power=battery" <<<"$r" && [ $((i % 30)) -eq 0 ] && say "ВНИМАНИЕ: питание от батареи — подключите зарядку"
  fi
  i=$((i + 1))
  sleep 10
done

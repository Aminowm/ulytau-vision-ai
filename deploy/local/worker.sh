#!/usr/bin/env bash
# CV-воркер одной камеры в фоне. Камера и зоны должны быть созданы в интерфейсе.
#   запись:  deploy/local/worker.sh cam-p-01 --file /path/clip.webm --start 2024-01-03T00:00:00Z
#   поток:   ULYTAU_RTSP_URL='rtsp://…' deploy/local/worker.sh cam-p-01 --rtsp-env
# Адрес потока передаётся только переменной окружения процесса — не в аргументах и не в файлах.
source "$(dirname "$0")/common.sh"
CAM="${1:?укажите ID камеры}"; shift
[ -x "$CV_PY" ] || { echo "Нет $CV_PY — см. cv/README.md (окружение CV и модели)"; exit 1; }
[ -d "$MODELS" ] || { echo "Нет каталога моделей $MODELS (UV_MODELS_DIR)"; exit 1; }
alive "$RUN/api.pid" || { echo "Сначала запустите API: deploy/local/up.sh"; exit 1; }
if alive "$RUN/cv-$CAM.pid"; then echo "Воркер $CAM уже запущен"; exit 0; fi
export UV_WORKER_TOKEN="$(worker_token)" MPLCONFIGDIR="$RUN/mpl"
CAL="$RUN/cv-$CAM.calibration.json"
[ -f "$CAL" ] || echo '{"interval_ms": 200}' > "$CAL"   # калибровка CV; камера, зоны и тариф — из API
cd "$ROOT"
LOOP=()
case " $* " in *" --rtsp-env "*)
  # LIVE: адрес потока — из окружения или из файла 0600 (deploy/live/mediamtx.sh), не из аргументов
  if [ -z "${ULYTAU_RTSP_URL:-}" ] && [ -n "${UV_RTSP_URL_FILE:-}" ]; then ULYTAU_RTSP_URL="$(cat "$UV_RTSP_URL_FILE")"; fi
  [ -n "${ULYTAU_RTSP_URL:-}" ] || { echo "Нет адреса потока: ULYTAU_RTSP_URL или UV_RTSP_URL_FILE"; exit 1; }
  export ULYTAU_RTSP_URL; LOOP=("$ROOT/deploy/local/live-loop.sh")   # перезапуск после потери сигнала
esac
# Фоновый процесс неинтерактивного bash получает SIGINT в режиме «игнорировать»; восстанавливаем
# обработчик, чтобы down.sh мог корректно остановить воркер (KeyboardInterrupt → досылка очереди).
nohup ${LOOP[@]+"${LOOP[@]}"} "$CV_PY" -c 'import runpy, signal, sys; signal.signal(signal.SIGINT, signal.default_int_handler); sys.argv[0] = "cv.worker"; runpy.run_module("cv.worker", run_name="__main__", alter_sys=True)' --backend "http://127.0.0.1:$PORT" --camera "$CAM" --config "$CAL" \
  --models "$MODELS" --data-dir "$UV_DATA_DIR" --output "$UV_DATA_DIR/worker/$CAM" "$@" \
  >>"$RUN/cv-$CAM.log" 2>&1 &
echo $! > "$RUN/cv-$CAM.pid"
echo "Воркер $CAM запущен (pid $(cat "$RUN/cv-$CAM.pid"), журнал $RUN/cv-$CAM.log)"

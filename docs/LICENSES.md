# Реестр CV для P0

## Дополнение поставки 03.12.2026: приложение

Прямые версии API закреплены в `api/requirements.txt`, web — в `web/package-lock.json`; ниже сведения реестра зависимостей проекта, не юридическое заключение о конкретной поставке. До передачи сохранить оригинальные LICENSE/NOTICE и состав транзитивных зависимостей именно собранных Linux-окружений.

| Слой | Компоненты | Лицензии по метаданным проекта |
|---|---|---|
| API | FastAPI, SQLAlchemy, Alembic, Pydantic, pydantic-settings, argon2-cffi, openpyxl | MIT |
| API | Starlette, Uvicorn | BSD-3-Clause |
| API | Pillow | MIT-CMU/HPND; отдельно уведомления встроенных кодеков |
| API | tzdata, python-multipart | Apache-2.0 |
| API | email-validator | Unlicense |
| Web runtime | React, React DOM, React Router DOM, TanStack React Query, i18next, react-i18next | MIT |
| Шрифт | Inter (`@fontsource-variable/inter` 5.3.0) | OFL-1.1; текст лицензии передать со шрифтом |
| Test/dev | pytest, aiosmtpd, httpx | MIT / Apache-2.0 / BSD-3-Clause соответственно; не заменяют runtime-реестр |

Сведения web проверены по локальному lock: React/DOM 18.3.1, Router 6.30.6, Query 5.108.4, i18next 27.2.9, react-i18next 18.0.3. Последующие зависимости Claude (например, генератор QR) включить в инвентаризацию после интеграции; этот список относится к базе `6a316de`. Полный Linux SBOM и лицензии вложенных бинарников пока **не проверены**. Требуется сохранить `pip freeze --all` API/CV, `npm ls --all`, LICENSE/NOTICE бинарников MediaMTX/FFmpeg/ONNX Runtime/OpenCV и контрольные суммы поставки. Утверждение «все бинарники MIT» недопустимо: ниже зафиксированы GPL-компоненты одного из macOS-колёс.

## Модели и CV

Точные ревизии, имена файлов и контрольные суммы находятся в [manifest.json](../models/manifest.json). Команда загрузки публичных весов — `python -m cv.models .venv/ulytau-models --download`. Для автономной проверки тех же файлов запустить команду без флага загрузки. Сохранять лицензии, атрибуцию и применимые NOTICE при передаче.

| Компонент | Код | Веса и происхождение | Условия для поставки |
|---|---|---|---|
| YOLOX-S, экспорт OpenCV Zoo 2022nov | Apache-2.0 | FP32, обучение на COCO. OpenCV явно распространяет Apache-2.0 на все файлы каталога модели. | Бесплатное использование и передача с условиями Apache-2.0. [Указание OpenCV](https://github.com/opencv/opencv_zoo/tree/main/models/object_detection_yolox#license), [закреплённая копия](https://huggingface.co/opencv/object_detection_yolox/tree/78c368f74ce73ee28fc7a1be418a598c71b58b52) |
| PP-OCRv5 mobile det, en mobile rec и словарь rec | PaddleOCR, Apache-2.0 | Официальные экспорты издателя PaddlePaddle. Обе карточки ONNX указывают Apache-2.0. Полный перечень исходных обучающих изображений в карточках отсутствует. | Бесплатное использование и передача с условиями Apache-2.0. [Детектор](https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_det_onnx), [распознаватель](https://huggingface.co/PaddlePaddle/en_PP-OCRv5_mobile_rec_onnx) |
| ByteTrack | MIT, реализация supervision 0.25.1 | Отдельных весов нет | Сохранить уведомление MIT. [Реализация](https://github.com/roboflow/supervision/tree/0.25.1/supervision/tracker/byte_tracker) |

YOLOX-Tiny 0.1.1rc0 остаётся кандидатом. На странице оригинального релиза отдельно не указаны условия для чекпойнта. Для текущего конвейера выбран дистрибутив YOLOX с явным заявлением издателя о файлах модели. [Релиз Megvii](https://github.com/Megvii-BaseDetection/YOLOX/releases/tag/0.1.1rc0)

Данные COCO используются как происхождение весов. Права на изображения принадлежат авторам и проверяются по каждому изображению. Сами изображения COCO проект не распространяет. Паспорт разрешённой съёмки и права на передачу кадров оформляются отдельно владельцем. [Условия COCO](https://cocodataset.org/#termsofuse)

Прямые зависимости зафиксированы в [requirements.txt](../cv/requirements.txt). ONNX Runtime — MIT, NumPy — BSD-3-Clause, OpenCV — Apache-2.0 (обвязка opencv-python — MIT), PyYAML и PyAV — MIT, Shapely — BSD-3-Clause. Бинарные колёса включают сторонние библиотеки, в том числе FFmpeg и GEOS. Для поставки Linux требуется проверить конфигурацию FFmpeg, лицензии и уведомления именно поставляемых бинарников и транзитивных зависимостей. [PyAV](https://github.com/PyAV-Org/PyAV), [колёса OpenCV](https://github.com/opencv/opencv-python#licensing), [Shapely](https://github.com/shapely/shapely)

Для локальной проверки декодера и инференса использован открытый ролик *Cars Passing by at Night*, Maximilian Schönherr, Кёльн, 03.01.2024, CC BY-SA 4.0. SHA-256 оригинала `f15a2299b70fe4f43b87e411ccc05641d34e4dd74139c3247acf61f630e3b3c0`. Исходник и производные кадры хранятся вне Git. Для публикации производных потребуются атрибуция, указание изменений и сохранение лицензии. [Карточка файла](https://commons.wikimedia.org/wiki/File:Cars_Passing_by_at_Night.webm), [лицензия](https://creativecommons.org/licenses/by-sa/4.0/)

В локальном колесе PyAV 16.1.0 для macOS arm64 функции avcodec_license и avformat_license сообщили LGPL version 3 or later, версии библиотек 62.11.100 и 62.3.100 соответственно.

В arm64-колесе opencv-python 4.11.0.86 библиотеки libavcodec 61.19.100 и libavformat 61.7.100 сообщают GPL version 3 or later. Это отдельные бинарные зависимости пакета. Для передачи конкретной сборки Linux нужно зафиксировать её состав, тексты лицензий и выполнить условия распространения, в том числе предоставления соответствующих исходников для GPL-компонентов.

MediaMTX v1.21.4 (MIT) входит в продукт как шлюз LIVE-источников (RTSP/RTSPS, HLS, публикация iPhone по RTMP, см. [LIVE_SOURCES.md](LIVE_SOURCES.md)); запускается отдельным процессом, не линкуется с кодом проекта. Для поставки передать текст лицензии MIT из архива релиза. SHA-256 архива darwin_arm64 `20dfa23c1db149b935c2f23439ffbf0820a0ac1d6979a6eb9b21f74fc8376647` сверен с метаданными релиза. [MediaMTX](https://github.com/bluenviron/mediamtx/releases/tag/v1.21.4)

Эксперимент M2 использует LPD-YuNet FP32 2023mar, предоставленную Dong Xu, Watrix.ai и опубликованную OpenCV. Издатель явно распространяет Apache-2.0 на все файлы каталога, включая веса и пример декодирования. Конфигурация якорей и каналы четырёх точек в нашей реализации основаны на этом примере. Предобработка ROI, NMS по охватывающим прямоугольникам, проверка качества и интеграция написаны в проекте. В закреплённом дереве отдельного NOTICE нет. Контрольная сумма полученного ONNX проверена загрузчиком. Передавать оригинальную лицензию с поставкой. Источник обучения описан издателем как китайские номерные знаки, индивидуальный список изображений не опубликован. [Закреплённое дерево](https://huggingface.co/opencv/license_plate_detection_yunet/tree/dc7101d55d4569683faa4ccbba71de650eee25bf) · [Оригинальная лицензия](../models/LICENSE.LPD-YuNet) · [Манифест](../models/manifest.json)

# DEX Server Ubuntu 24.04

Пакет собирается GitHub Actions из исходников RustDesk Server и содержит hbbs, hbbr, Access Manager, SQLite и SSH-only веб-панель. Сборка сервера привязана к зафиксированному upstream commit; см. метаданные выпуска.

## Установка
Требуются Ubuntu 24.04, Docker Engine и Compose plugin: https://docs.docker.com/engine/install/ubuntu/
Распаковать единый серверный архив, перейти в каталог dex-server и выполнить:
sudo bash install.sh
Скрипт спросит публичный IP или DNS VPS. Данные и ключи сервера сохраняются в ./data.

## Админка через SSH
Панель слушает 127.0.0.1:8080:
ssh -N -L 8080:127.0.0.1:8080 USER@VPS_IP
Открыть http://127.0.0.1:8080. Не публиковать 8080.

## Порты
Для штатного RustDesk OSS: TCP 21115, 21116, 21117, 21118, 21119; UDP 21116.
Access Manager API пока привязан к 127.0.0.1:21120. Не открывать его наружу.

## Управление
sudo docker compose ps
sudo docker compose logs -f --tail=100
sudo docker compose restart
sudo docker compose stop
sudo docker compose start
sudo docker compose down
sudo bash status.sh
sudo bash update.sh
sudo bash backup.sh

## Текущее ограничение
Эта сборка включает upstream hbbs/hbbr и отдельный Access Manager. Интеграция проверок DEX-политик в протокол hbbs/hbbr и интеграция клиентского API ещё не завершены. Поэтому переключатели ключевой защиты не обеспечивают блокировку штатного протокола и должны оставаться выключенными. Не использовать пакет как завершённую систему принудительной авторизации.

# DEX Server Ubuntu 24.04

Комплект: hbbs (ID/rendezvous), hbbr (relay), Access Manager (SQLite, SSH-only admin UI, client policy API).

Требуются Ubuntu 24.04, Docker Engine и Compose plugin: https://docs.docker.com/engine/install/ubuntu/

Установка из каталога dex-server: sudo bash install.sh

Админка слушает только 127.0.0.1:8080. На ПК администратора: ssh -N -L 8080:127.0.0.1:8080 USER@VPS_IP, затем открыть http://127.0.0.1:8080. Не открывать 8080 в firewall.

Открыть TCP 21115,21116,21117 и UDP 21116. API Access Manager пока слушает только 127.0.0.1:21120 и не доступен извне. Не открывать 21120 до добавления клиентской аутентификации и сетевого enforcement.

Управление: sudo docker compose ps; sudo docker compose logs -f; sudo docker compose restart; sudo docker compose stop; sudo docker compose start; sudo docker compose down; sudo bash status.sh; sudo bash update.sh; sudo bash backup.sh.

ВАЖНО: Access Manager — отдельный API и интерфейс. Штатные hbbs/hbbr пока не интегрированы с ним автоматически. Политики в панели сохраняются и проверяются API, но пока не ограничивают штатный протокол. Не считать защиту готовой до завершения enforcement в hbbs/hbbr и интеграции клиента.

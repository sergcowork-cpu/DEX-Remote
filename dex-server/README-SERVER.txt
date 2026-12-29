DEX REMOTE — ИНСТРУКЦИЯ ПО УСТАНОВКЕ СЕРВЕРА
Версия 2.0 | 26.12.2026
Пакет: DEX-Server-Ubuntu24.04-amd64
Native-развёртывание: Ubuntu Server 24.04 LTS x86_64.

0. КАКОЙ АРТЕФАКТ СКАЧИВАТЬ

GitHub → DEX-Remote → Actions → DEX unified test and build → выберите нужный успешный run.
В разделе Artifacts скачайте DEX-Server-Ubuntu24.04-amd64.

GitHub скачивает и автоматически распаковывает артефакт. Пропустите unzip и перейдите к проверке SHA256SUMS.txt.

- DEX-Server-Ubuntu24.04-amd64.tar.gz — собственно серверный пакет;
- SHA256SUMS.txt — контрольная сумма TAR.GZ.

Важно: не передавайте внешний ZIP установщику. На VPS передаются оба внутренних файла.
Оба файла должны быть из одного и того же run. Не смешивайте разные сборки.
Артефакты CI хранятся ограниченное время (в текущем workflow — 14 дней).
Для скачивания артефакта именно нужного run используйте GitHub CLI:
   gh auth login
   gh run download RUN_ID --repo sergcowork-cpu/DEX-Remote --name DEX-Server-Ubuntu24.04-amd64 --dir ./DEX-Server-artifact
Замените RUN_ID числом из URL выбранного запуска GitHub Actions. Команда скачивает
внешний ZIP-артефакт в указанный каталог; затем выполните распаковку из раздела 2.

1. ПОДГОТОВКА VPS

Требуется Ubuntu Server 24.04 LTS x86_64, публичный IPv4 или DNS, sudo и SSH.

Подключитесь (замените user и SERVER):
   ssh user@SERVER

Проверьте ОС и архитектуру:
   . /etc/os-release && echo "$PRETTY_NAME"
   uname -m

Ожидается Ubuntu 24.04 и x86_64.

2. РАСПАКОВКА АРТЕФАКТА И ПЕРЕДАЧА НА VPS

Windows PowerShell на компьютере, где скачан внешний ZIP:
   Expand-Archive -LiteralPath .\DEX-Server-Ubuntu24.04-amd64.zip -DestinationPath .\DEX-Server-artifact -Force
   Get-ChildItem .\DEX-Server-artifact -Recurse

Найдите DEX-Server-Ubuntu24.04-amd64.tar.gz и SHA256SUMS.txt. Передайте оба файла:
   scp .\DEX-Server-artifact\DEX-Server-Ubuntu24.04-amd64.tar.gz user@SERVER:/tmp/
   scp .\DEX-Server-artifact\SHA256SUMS.txt user@SERVER:/tmp/

Если файлы распакованы во вложенный каталог, укажите фактические пути из Get-ChildItem.

Linux на компьютере, где скачан внешний ZIP:
   mkdir -p "$HOME/DEX-Server-artifact"
   unzip DEX-Server-Ubuntu24.04-amd64.zip -d "$HOME/DEX-Server-artifact"
   find "$HOME/DEX-Server-artifact" -maxdepth 3 -type f -print
   scp "$HOME/DEX-Server-artifact/DEX-Server-Ubuntu24.04-amd64.tar.gz" user@SERVER:/tmp/
   scp "$HOME/DEX-Server-artifact/SHA256SUMS.txt" user@SERVER:/tmp/

Если файлы вложены в дополнительную папку, скорректируйте пути по выводу find.

3. ПРОВЕРКА И РАСПАКОВКА НА VPS

Подключитесь:
   ssh user@SERVER

Проверьте наличие файлов и контрольную сумму:
   ls -lh /tmp/DEX-Server-Ubuntu24.04-amd64.tar.gz /tmp/SHA256SUMS.txt
   cd /tmp
   sha256sum -c SHA256SUMS.txt

Должно быть:
   DEX-Server-Ubuntu24.04-amd64.tar.gz: OK

Если FAILED — не продолжайте, скачайте заново оба файла из одного run.

Распакуйте:
   mkdir -p "$HOME/dex-remote-build"
   tar -xzf /tmp/DEX-Server-Ubuntu24.04-amd64.tar.gz -C "$HOME/dex-remote-build"
   cd "$HOME/dex-remote-build/dex-server"

Проверьте файлы, архитектуру и синтаксис:
   ls -l install-native.sh access_manager.py server-bin/hbbs server-bin/hbbr README-SERVER.txt
   file server-bin/hbbs server-bin/hbbr
   bash -n install-native.sh

Ожидается ELF 64-bit x86-64.

4. FIREWALL

Разрешите входящие подключения в firewall VPS и в панели провайдера:
- TCP 21115
- TCP 21116
- UDP 21116
- TCP 21117

НЕ открывайте для Интернета TCP 8080 (панель) и TCP 21120 (внутренний API).

Для UFW сначала разрешите SSH:
   sudo ufw allow OpenSSH
   : "${TEST_IP:?Set TEST_IP to a trusted test IP or VPN CIDR first}"
   sudo ufw allow from "$TEST_IP" to any port 21115 proto tcp
   sudo ufw allow from "$TEST_IP" to any port 21116 proto tcp
   sudo ufw allow from "$TEST_IP" to any port 21116 proto udp
   sudo ufw allow from "$TEST_IP" to any port 21117 proto tcp
   sudo ufw status verbose

Только после проверки SSH-правила и если UFW ещё не включён:
   sudo ufw enable

Если firewall уже настроен, не сбрасывайте его — добавьте только недостающие правила.

5. ПЕРВИЧНАЯ NATIVE SYSTEMD УСТАНОВКА — РЕКОМЕНДУЕТСЯ

Из каталога "$HOME/dex-remote-build/dex-server" выполните:
   sudo bash install-native.sh remote.example.com

Замените remote.example.com на публичный IP или DNS VPS. Не добавляйте схему http://,
https:// или номер порта. Пример:
   sudo bash install-native.sh 203.0.113.10

Установщик проверит ОС, поставит зависимости, создаст пользователя dex-remote,
установит hbbs/hbbr и Access Manager, создаст systemd-службы и каталог
/opt/dex-remote/data, включит автозапуск и создаст ключ сервера, если его нет.

Получить публичный ключ:
   sudo cat /opt/dex-remote/data/id_ed25519.pub

Проверить наличие ключей:
   sudo test -s /opt/dex-remote/data/id_ed25519
   sudo test -s /opt/dex-remote/data/id_ed25519.pub

Публичный ключ разрешено использовать в клиентской сборке. Приватный ключ
/opt/dex-remote/data/id_ed25519 не передавайте клиентам и не публикуйте.

ВАЖНО: если /opt/dex-remote/server.env уже существует, установщик берёт
DEX_SERVER_HOST из него. Аргумент команды не меняет адрес существующего сервера.

6. ПРОВЕРКА СЕРВЕРА

   sudo systemctl status dex-remote-access dex-remote-hbbs dex-remote-hbbr --no-pager
   sudo systemctl is-active dex-remote-access dex-remote-hbbs dex-remote-hbbr
   curl -fsS http://127.0.0.1:21120/v1/policy
   curl -fsS http://127.0.0.1:8080/ -o /dev/null
   sudo ss -lntup

Все три службы должны быть active.

Журналы:
   sudo journalctl -u dex-remote-access -n 100 --no-pager
   sudo journalctl -u dex-remote-hbbs -n 100 --no-pager
   sudo journalctl -u dex-remote-hbbr -n 100 --no-pager

Если служба не запускается:
   sudo journalctl -u ИМЯ_СЛУЖБЫ -b --no-pager

7. ПРИВЯЗКА WINDOWS-КЛИЕНТА

Получите публичный ключ:
   sudo cat /opt/dex-remote/data/id_ed25519.pub

GitHub → Repository → Settings → Secrets and variables → Actions.
Создайте Repository secret:
   Name: DEX_SERVER_PUBLIC_KEY
   Value: полная строка из id_ed25519.pub

Запустите следующую сборку Windows-клиента. Добавляйте только публичный ключ.
Не добавляйте id_ed25519 (без .pub) в Secrets и не публикуйте его.
В клиенте укажите IP/DNS сервера в ID Server и Relay Server, если эти поля
доступны в используемой версии.

8. ОБНОВЛЕНИЕ СУЩЕСТВУЮЩЕГО NATIVE СЕРВЕРА НОВОЙ СБОРКОЙ

Скачайте артефакт нового run, распакуйте внешний ZIP и передайте новые TAR.GZ
и SHA256SUMS.txt на VPS командами разделов 2–3. Проверка SHA256 обязательна.

Перейдите именно в каталог новой сборки:
   cd "$HOME/dex-remote-build/dex-server"

Сделайте дополнительную резервную копию:
   sudo systemctl stop dex-remote-hbbs dex-remote-hbbr dex-remote-access
   sudo tar -czf "/root/dex-remote-manual-backup-$(date -u +%Y%m%dT%H%M%SZ).tar.gz" -C /opt/dex-remote bin data access_manager.py server.env
   sudo systemctl start dex-remote-access dex-remote-hbbs dex-remote-hbbr

Посмотрите автоматические резервные копии установщика:
   sudo ls -lt /opt/dex-remote/backups/

Запустите обновление:
   sudo bash install-native.sh

При существующем server.env адрес сохранится. Установщик остановит службы и перед
заменой файлов создаст архив в /opt/dex-remote/backups/.

Проверьте результат:
   sudo systemctl is-active dex-remote-access dex-remote-hbbs dex-remote-hbbr
   curl -fsS http://127.0.0.1:21120/v1/policy
   sudo journalctl -u dex-remote-access -n 50 --no-pager
   sudo journalctl -u dex-remote-hbbs -n 50 --no-pager
   sudo journalctl -u dex-remote-hbbr -n 50 --no-pager

Не удаляйте резервные копии до завершения проверки.

9. ОТКАТ ПОСЛЕ НЕУДАЧНОГО ОБНОВЛЕНИЯ

Выберите нужную резервную копию:
   sudo ls -lt /opt/dex-remote/backups/pre-update-*.tar.gz

Остановите службы:
   sudo systemctl stop dex-remote-hbbs dex-remote-hbbr dex-remote-access

Восстановите архив, указав полный путь выбранного файла:
   sudo tar -xzf /PATH/TO/BACKUP.tar.gz -C /opt/dex-remote

Проверьте владельца данных:
   sudo chown -R dex-remote:dex-remote /opt/dex-remote/data

Запустите службы:
   sudo systemctl daemon-reload
   sudo systemctl start dex-remote-access
   sudo systemctl start dex-remote-hbbs dex-remote-hbbr
   sudo systemctl is-active dex-remote-access dex-remote-hbbs dex-remote-hbbr

Архив содержит bin, data, access_manager.py и server.env. Не удаляйте data:
там находятся ключи сервера и база Access Manager.

10. ДОСТУП К ПАНЕЛИ ТОЛЬКО ЧЕРЕЗ SSH

Не открывайте порт 8080 в firewall. На своём ПК:
   ssh -L 8080:127.0.0.1:8080 user@SERVER

Пока туннель открыт, откройте в браузере:
   http://127.0.0.1:8080

Порт 21120 также не публикуйте.

11. DOCKER COMPOSE — АЛЬТЕРНАТИВНЫЙ ЭКСПЕРИМЕНТАЛЬНЫЙ ВАРИАНТ

CI проверяет compose config, сборку образов и команды --help. Полноценная
эксплуатационная проверка Docker-развёртывания не подтверждена. Для рабочего
VPS рекомендуется native systemd установка из разделов 1–10.

Не запускайте Docker одновременно с native systemd службами на одном VPS:
они используют одинаковые порты.

Установите Docker из репозитория Ubuntu:
   sudo apt-get update
   sudo apt-get install -y docker.io docker-compose-v2
   sudo systemctl enable --now docker

Перейдите в распакованный каталог dex-server:
   cd "$HOME/dex-remote-build/dex-server"

Создайте конфигурацию:
   cp .env.example .env
   nano .env

В файле задайте фактический адрес:
   DEX_SERVER_HOST=remote.example.com

Создайте каталог данных:
   mkdir -p data

Проверьте Compose:
   sudo docker compose -f compose.yml config

Соберите образы и запустите:
   sudo docker compose -f compose.yml up -d --build

Проверьте контейнеры и журналы:
   sudo docker compose -f compose.yml ps
   sudo docker compose -f compose.yml logs --tail=100

Остановите без удаления данных:
   sudo docker compose -f compose.yml down

Данные Docker находятся в dex-server/data. Не удаляйте этот каталог.
Docker-путь экспериментальный; не смешивайте команды Docker и native systemd.

12. БЕЗОПАСНОСТЬ

- Не публикуйте TCP 8080 и TCP 21120.
- Не включайте обязательные registration/relay key policies без отдельной
  завершённой проверки безопасности и согласованного решения.
- Не передавайте приватный ключ сервера, PIN и токены доверенных устройств.
- Защищайте резервные копии.
- Успешная сборка CI не означает полной функциональной или security-приёмки.
- До завершения сетевых и security тестов учитывайте экспериментальный статус DEX Remote.
- Перед обновлением production VPS сначала проверьте новую сборку на тестовом VPS.

Native (Ubuntu 24.04), из каталога сборки
   sudo bash native-ops.sh status
   sudo bash native-ops.sh backup
   sudo bash native-ops.sh verify /opt/dex-remote/backups/NAME.tar.gz
Архив содержит закрытый ключ. Храните его и контрольную сумму в защищённом месте.
Проверка суммы выявляет повреждение. Для восстановления используйте только собственный доверенный архив.

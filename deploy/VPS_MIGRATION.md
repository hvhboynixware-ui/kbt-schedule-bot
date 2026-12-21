# Перенос проекта на VPS (чек-лист)

## 1. Перевыпуск токена бота перед продом
1. Открой `@BotFather` → `/revoke` для тестового токена (или создай боевого бота `/newbot`).
2. Узнай свой числовой Telegram ID (например, отправив `/admin` боту до включения или через `@userinfobot`).

## 2. Загрузка проекта на VPS (Ubuntu 22.04 / 24.04 или Debian 12)
Можно клонировать напрямую из публичного GitHub-репозитория ИЛИ загрузить готовый архив `kbt-bot-vps-bundle.zip`:

### Вариант А — через GitHub
```bash
sudo mkdir -p /opt/kbt-bot
sudo git clone https://github.com/hvhboynixware-ui/kbt-schedule-bot.git /opt/kbt-bot
cd /opt/kbt-bot
sudo cp .env.example .env
sudo chmod 600 .env
sudo nano .env
```

### Вариант Б — через локальный архив `kbt-bot-vps-bundle.zip`
На своём ПК в PowerShell:
```powershell
scp c:\Users\ogkysh\Documents\dotocustom\kbt-bot-vps-bundle.zip root@IP_ТВОЕГО_VPS:/opt/
```
На VPS:
```bash
apt update && apt install -y unzip nginx certbot python3-certbot-nginx
mkdir -p /opt/kbt-bot
unzip /opt/kbt-bot-vps-bundle.zip -d /opt/kbt-bot
cd /opt/kbt-bot
mv .env.vps .env
chmod 600 .env
nano .env
```

## 3. Что обязательно заполнить в `/opt/kbt-bot/.env`
```env
BOT_TOKEN=НОВЫЙ_БОЕВОЙ_ТОКЕН
ADMIN_IDS=ТВОЙ_TELEGRAM_ID
MINIAPP_URL=https://bot.твой-домен.ru
WEB_HOST=127.0.0.1
WEB_PORT=8080
ALLOW_DEV_AUTH=false
```
> Скрипт `deploy/setup_vps.sh` специально откажется запускать сервер на VPS, если `ALLOW_DEV_AUTH=true`.

## 4. Запуск бота и HTTPS для Mini App
```bash
cd /opt/kbt-bot
sudo bash deploy/setup_vps.sh
```
Подключи конфиг Nginx и выпусти бесплатный SSL-сертификат Let's Encrypt (нужен домен с A-записью на IP твоего VPS):
```bash
sudo cp /opt/kbt-bot/deploy/nginx-kbt-bot.conf /etc/nginx/sites-available/kbt-bot
sudo sed -i 's/your-domain.example/bot.твой-домен.ru/g' /etc/nginx/sites-available/kbt-bot
sudo ln -sf /etc/nginx/sites-available/kbt-bot /etc/nginx/sites-enabled/kbt-bot
sudo certbot --nginx -d bot.твой-домен.ru
sudo nginx -t && sudo systemctl reload nginx
```
После этого кнопка `📱 Открыть Mini App` автоматически появится в меню Telegram-бота.

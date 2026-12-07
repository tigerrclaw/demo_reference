# Помощник смены ПромТех

Учебный стенд: интерфейс на Angular, агент на FastAPI (GigaChat) и поиск по регламентам в Qdrant.

Нужен один ключ GigaChat на стенд. Открываете страницу, вставляете обращение смены и нажимаете «Отправить».

Выберите один способ запуска. Оба поднимают одно и то же приложение.

| | Docker | Из IDE |
| --- | --- | --- |
| Что ставить | только Docker Desktop | Docker Desktop, Python 3.12+, Node.js 20+ |
| Где открывать | http://localhost:8080 | http://localhost:4200 |
| Когда удобно | быстро показать стенд | править код и сразу видеть результат |

---

## 0. Ключ GigaChat

1. Возьмите **Authorization key** в [кабинете GigaChat](https://developers.sber.ru/studio).
2. В корне проекта скопируйте пример настроек:

```powershell
copy .env.example .env
```

3. Откройте `.env` и вставьте ключ в `GIGACHAT_CREDENTIALS=`. Кавычки не нужны. Файл `.env` в git не попадает.

Без ключа страница откроется, но «Отправить» ответит ошибкой: ключ не задан.

---

## Вариант А. Всё в Docker

Docker Desktop должен быть запущен (в трее значок кита, статус Running).

В корне проекта:

```powershell
docker compose up --build
```

Первый запуск долгий: ставятся зависимости и скачивается модель эмбеддингов. Дождитесь строк, что backend и frontend поднялись, без `exit` и `unhealthy`.

Откройте **http://localhost:8080**.

Проверка API: **http://localhost:8000/api/health** — в ответе `"ok": true`. Поле `"ready": true` значит, что ключ подхватился.

Остановка: в том же терминале `Ctrl+C`, затем

```powershell
docker compose down
```

Повторный запуск без пересборки: `docker compose up`. После правок кода снова `docker compose up --build`.

---

## Вариант Б. Из IDE

Откройте в Cursor или VS Code **папку `demo_reference`** (ту, где лежат `docker-compose.yml` и этот README). Нужны три процесса: Qdrant, backend, frontend. Удобно три терминала в IDE.

### 1. Qdrant

В корне проекта:

```powershell
docker compose up -d qdrant
```

Проверка: **http://localhost:6333/dashboard** открывается.

Остановка только базы: `docker compose stop qdrant`.

### 2. Адрес базы для локального backend

В `.env` раскомментируйте строку:

```
QDRANT_URL=http://localhost:6333
```

Для варианта «всё в Docker» эта строка не нужна: compose сам подставляет адрес внутри сети контейнеров.

### 3. Backend

Новый терминал, из папки `backend`:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Если PowerShell пишет, что скрипт активации запрещён, один раз в этом окне:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\.venv\Scripts\Activate.ps1
```

На macOS и Linux активация другая: `source .venv/bin/activate`, дальше те же `pip` и `uvicorn`.

Дождитесь `Application startup complete`. Первый старт ещё раз скачивает модель эмбеддингов — это несколько минут и нужен интернет.

Проверка: **http://127.0.0.1:8000/api/health**.

Ключ читается из корневого `.env` при старте. Если правили `.env`, перезапустите uvicorn.

### 4. Frontend

Ещё один терминал, из папки `frontend`:

```powershell
cd frontend
npm install
npm start
```

Откройте адрес из терминала, обычно **http://localhost:4200**.

Запросы к `/api` уходят на backend (`127.0.0.1:8000`) через `proxy.conf.json`. Отдельно прописывать адрес API в браузере не нужно.

Остановка backend и frontend: `Ctrl+C` в их терминалах.

---

## Что должно получиться

На странице есть поле обращения и кнопка «Отправить». После ответа агента заявку можно подтвердить. Подтверждение дневной лимит не тратит.

Лимит новых запусков за календарный день задаётся в `.env` как `DAILY_RUN_LIMIT` (по умолчанию 200). Счётчик лежит в `backend/outbox/daily_quota.json`.

Готовые пакеты заявок тоже пишутся в `backend/outbox/`. Эту папку можно очистить, кроме файла `.gitkeep`.

---

## Если не запускается

**`docker` не находится или daemon не запущен.** Откройте Docker Desktop и подождите, пока он станет Running. Затем повторите команду.

**Страница есть, «Отправить» пишет, что ключ не задан.** В `.env` пустой `GIGACHAT_CREDENTIALS`. Для Docker после правки ключа перезапустите `docker compose up --build`. Для IDE перезапустите uvicorn.

**Backend из IDE не видит Qdrant.** Контейнер должен быть запущен (`docker compose ps` показывает `qdrant` в состоянии Up), а в `.env` указано `QDRANT_URL=http://localhost:6333`. Адрес `http://qdrant:6333` работает только внутри Docker.

**Порт занят.** 8080 — страница в Docker, 8000 — API, 4200 — страница из IDE, 6333 — Qdrant. Закройте старый `docker compose` или прошлый `npm start`.

**Первый запуск обрывается на скачивании модели.** Нужен доступ к Hugging Face. Повторите ту же команду: уже скачанное не качается заново.

**`npm install` не ставит пакеты.** Проверьте `node -v` (нужна ветка 20 или 22) и доступ к registry.npmjs.org.

# Выпуск Music Rating для Windows

## 1. Собери EXE и установщик

Нужны Windows x64, Python 3.11 x64 и Inno Setup 6.3 или новее. Для Inno Setup 7 можно передать путь к компилятору через `-Iscc`. [Загрузка Inno Setup](https://jrsoftware.org/inno-setup/downloads)

Выполни эти команды в PowerShell из папки проекта.

```powershell
py -3.11 -m venv .venv
$python = (Resolve-Path .venv/Scripts/python.exe).Path
& $python -m pip install -r requirements.txt 'PyInstaller==6.17.0'
& ./packaging/build.ps1 -Python $python
```

Если `py` не видит Python, создай окружение через её `python.exe`. На этом компьютере подойдёт следующая команда.

```powershell
& "$env:LOCALAPPDATA/Programs/Python/Python311/python.exe" -m venv .venv
```

Если скрипт не нашёл Inno Setup, укажи путь к `ISCC.exe`. Для сборки только переносимого EXE передай `-AppOnly`.

```powershell
& ./packaging/build.ps1 -Python $python -Iscc 'C:/Program Files (x86)/Inno Setup 6/ISCC.exe'
```

В `dist/` появятся `MusicRating.exe` для прямого запуска и `MusicRating-Setup.exe` для установки и обновления. Первый установщик запускается вручную. По умолчанию он ставит приложение в `%LOCALAPPDATA%\Programs\Music Rating` для текущего пользователя. Для проверки исходников в этой рабочей копии можно запустить `& $python checks/run.py`.

## 2. Замени исходники старой версии в Git

Сделай свежий клон. `git rm` ниже подготавливает удаление старых файлов **в этом клоне**. История коммитов сохраняется. Просмотри список изменений перед коммитом.

```powershell
# Запускай из корня текущего проекта
$source = (Get-Location).Path
$upload = Join-Path (Split-Path -Parent $source) 'music-rating-release'
git clone https://github.com/FuryMask/music-rating.git $upload
git -C $upload switch -c release-1.0.0
git -C $upload rm -r -- .
foreach ($item in @('app','packaging','checks','supabase','.gitignore','main.py','requirements.txt','RELEASE.md')) {
    Copy-Item -LiteralPath (Join-Path $source $item) -Destination $upload -Recurse
}
git -C $upload add -- app packaging checks supabase .gitignore main.py requirements.txt RELEASE.md
git -C $upload diff --cached --name-status
git -C $upload commit -m 'Release Music Rating 1.0.0'
git -C $upload push -u origin release-1.0.0
```

На GitHub открой pull request в `main` и объедини его. База, обложки, резервные копии, ключи и бинарники в этот коммит не входят. Если ключ раньше был в Git или в выложенной сборке, отзови его у сервиса и выпусти новый. Для удаления старых копий секрета из истории потребуется отдельная очистка. [Удаление конфиденциальных данных из репозитория](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)

## 3. Опубликуй первый релиз

1. В репозитории открой **Releases → Draft a new release**.
2. Создай тег `v1.0.0` от коммита новой версии в `main`.
3. Прикрепи `dist/MusicRating-Setup.exe` с исходным именем. Выбери стабильный выпуск и сделай его последним, если GitHub предлагает этот параметр. Нажми **Publish release**.
4. Установи `1.0.0` этим установщиком. Чтобы проверить появление кнопки обновления, выпусти `1.0.1` и запусти установленную `1.0.0`.

Релиз должен быть публично доступен. Music Rating проверяет последний стабильный релиз `FuryMask/music-rating` при старте и затем каждые четыре часа. Кнопка включается, когда тег новее установленной версии и GitHub отдаёт SHA-256 файла `MusicRating-Setup.exe`. После нажатия программа сверяет размер и SHA-256 загрузки и запускает установщик. [GitHub Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases), [API вложений релиза](https://docs.github.com/en/rest/releases/assets)

50 MiB — порог предупреждения для обычного файла в Git. GitHub блокирует обычные файлы свыше 100 MiB. Во вложения Releases можно загружать файлы размером **менее 2 GiB каждый**. Прикрепляй установщик к релизу. [Ограничения файлов в Git](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github), [Ограничения Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)

## 4. Выпускай обновления

1. Увеличь `VERSION` в `app/version.py`, например до `1.0.5`. Это число отображается слева снизу и сравнивается с тегом релиза.
2. В клоне репозитория создай ветку `git switch -c release-1.0.5` от актуальной `main`. Перенеси в неё изменённые исходники из рабочей папки. Прогони проверки, пересобери установщик и закоммить исходники в этой ветке.
3. Отправь ветку командой `git push -u origin release-1.0.5`. На GitHub открой pull request из этой ветки в `main` и объедини его.
4. Создай релиз с тегом `v1.0.5` на коммите из `release-1.0.5`, из которого собран установщик. Прикрепи `MusicRating-Setup.exe`.
5. Запусти прежнюю версию, нажми «Обновить» и пройди установку. После запуска проверь версию, профиль и содержимое библиотеки.

## Данные и ключи

- База находится в `Документы\Music Rating\library.db`, обложки — в подпапке `covers`. Если Windows перенаправила «Документы» в OneDrive или в другое место, используется эта папка. Сделать архив можно через «Профиль → Настройки → Экспорт базы». Установка и обновление работают в другой папке.
- При первом запуске открывается вход в Music Rating через Supabase. Используй Email и пароль аккаунта из Supabase Auth. Сеанс сохраняется между запусками. При обновлении с прежних версий альбомы и оценки остаются в SQLite, а сохранённый облачный вход переносится, если он уже был настроен.
- Общие ключи Spotify и Genius настраиваются один раз в Supabase. Пользователю достаточно войти в облако Music Rating. [Настройка общего каталога](#общие-ключи-spotify-и-genius)
- Spotify использует общие ключи из Supabase. Для прямого доступа клиент читает ранее настроенный защищённый файл `spotify_credentials.json` или переменные `MUSICRATING_SPOTIFY_CLIENT_ID` и `MUSICRATING_SPOTIFY_CLIENT_SECRET`.
- Genius также принимает локальный ключ из защищённого Windows DPAPI файла `genius_credentials.json` или переменной `MUSICRATING_GENIUS_TOKEN`. Когда API недоступен, приложение разбирает открытые страницы Genius. Ключи исключены из сборки, экспорта и Git.

Чтобы сохранить свой ключ локально на другом ПК или заменить его, выполни из папки исходников с установленными зависимостями. Ввод ключа скрыт.

```powershell
& $python -c "from getpass import getpass; from app.services.genius import save_access_token; save_access_token(getpass('Genius API token: '))"
```

## Общая библиотека в Supabase

1. Открой **SQL Editor → New query** в проекте Supabase для Music Rating. Если [первая миграция](supabase/migrations/202611200001_music_rating_library.sql) ещё не выполнена, запусти её. Затем выполни [миграцию общей библиотеки](supabase/migrations/202611200002_music_rating_shared.sql) и [миграцию отображаемых имён](supabase/migrations/202611230001_music_rating_display_names.sql), если они ещё не применены. Затем выполни [миграцию повторных записей при загрузке](supabase/migrations/202611300001_music_rating_shared_upload_dedup.sql) и [миграцию счётчика облачной библиотеки](supabase/migrations/202611300002_music_rating_shared_revision_where.sql). Для аватаров аккаунтов и удаления оценок бывших участников также выполни [миграцию аватаров](supabase/migrations/202612020001_music_rating_profile_avatars.sql) и [миграцию удаления оценок](supabase/migrations/202612020002_music_rating_rating_removals.sql).
2. В **Authentication → Sign In / Providers** оставь включённым вход по почте. Для регистрации с кодом подключи [свой SMTP-сервер](https://supabase.com/docs/guides/auth/auth-smtp) и сохрани [шаблон с кодом](#подтверждение-почты-кодом).
3. Когда участники подтвердят свои облачные аккаунты, скопируй их **UID** из **Authentication → Users**. В **SQL Editor** выдай доступ к общей библиотеке, подставив UID и имена в запрос ниже. У каждого участника должно быть своё отображаемое имя.

```sql
insert into public.music_rating_members (user_id, display_name) values
    ('UID_ГЕОРГИЯ', 'Георгий'),
    ('UID_ВОЛОДИ', 'Володя'),
    ('UID_ТРЕТЬЕГО_УЧАСТНИКА', 'Имя третьего участника')
on conflict (user_id) do update set display_name = excluded.display_name;
```

4. Войди в Music Rating в окне первого запуска или через кнопку профиля слева внизу. В **Профиль → Данные** задай своё имя. Оно сохраняется в Supabase Auth и появляется в мастере оценивания под тем же UID. До выдачи доступа к общей библиотеке пользователь может оценивать локально от своего имени. После выдачи доступа мастер показывает остальных участников из списка, а окно отправки позволяет опубликовать оценки.
5. При запуске приложение сравнивает облачную библиотеку с локальной. Чтобы повторить сравнение, нажми кнопку с круговой стрелкой справа вверху. Если в облаке есть данные для скачивания, **Предосмотр** покажет их, а **Скачать** применит их и сохранит несинхронизированные локальные правки. Если один и тот же участник переоценил альбом, следующая отправка обновит его столбец.

Прежние приватные выгрузки доступны их владельцам через окно сравнения баз. Чтобы поделиться ими с остальными участниками, после восстановления отправь нужные локальные данные через облако слева внизу. Без сети уже скачанная библиотека доступна в SQLite.

## Заметки к трекам и альбомам

Заметки к альбому открываются только на странице альбома по значку справа от названия. Они сохраняются без привязки ко времени, отдельно от заметок к трекам. Дополнительная миграция для них не нужна.

Для нового проекта Supabase после настройки общей библиотеки один раз выполни [миграцию заметок](supabase/migrations/20261227035719_music_rating_track_notes.sql). Если таблица `music_rating_track_notes` уже создана этой миграцией, повторять её не нужно.

Заметки требуют подключения к интернету и членства в `music_rating_members`. Нажатие «Сохранить» сразу отправляет заметку в Supabase. Другие участники увидят её при следующем открытии заметок соответствующего трека или альбома. Менять и удалять заметки может только их автор. Локальный экспорт SQLite не содержит облачных заметок.

В плеере у верхнего края шкалы видны отметки заметок текущего трека. Наведи курсор на отметку, чтобы увидеть время, автора и комментарий. Стрелки переключают соседние комментарии. Нажми на текст или отметку, чтобы открыть реакции ❤️ 😂 🔥 💀. Повторный клик снимает твою реакцию. Закрыть карточку можно крестиком, кликом вне неё или клавишей Esc.

Для нового проекта после миграции заметок выполни [миграцию реакций](supabase/migrations/20261228074225_music_rating_note_reactions.sql). В действующем проекте Music Rating она уже применена. Каждый участник может оставить по одной реакции каждого вида на комментарий. При удалении заметки её реакции удаляются автоматически. Локальный экспорт SQLite не содержит реакций.

## Общие ключи Spotify и Genius

1. Убедись, что [общая библиотека](#общая-библиотека-в-supabase) настроена и UID пользователей добавлены в `music_rating_members`. Сервер проверяет доступ к общей библиотеке при каждом запросе каталога.
2. В Supabase открой **Edge Functions → Secrets** и добавь три значения. [Документация Supabase Secrets](https://supabase.com/docs/guides/functions/secrets)

| Имя | Значение |
| --- | --- |
| `SPOTIFY_CLIENT_ID` | Client ID из Spotify Developer Dashboard |
| `SPOTIFY_CLIENT_SECRET` | Client Secret того же приложения Spotify |
| `GENIUS_ACCESS_TOKEN` | Client Access Token из Genius API Clients |

3. Открой **Edge Functions → Deploy a new function → Via Editor**. Назови функцию `music-catalog`, замени содержимое `index.ts` на [код функции](supabase/functions/music-catalog/index.ts) и нажми **Deploy Function**. Оставь проверку JWT включённой. [Публикация функции через Dashboard](https://supabase.com/docs/guides/functions/quickstart-dashboard)
4. Проверь импорт ссылок Spotify и Genius из свежей сборки после входа в облако Music Rating. Для Spotify в Development Mode владельцу приложения требуется активная подписка Premium. [Правила Spotify Development Mode](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide)

При входе через Supabase Spotify сначала использует общий каталог. Собственные ключи Spotify поддерживаются для прямого обращения к API. Значения общих ключей можно менять в Supabase без пересборки `.exe`.

Если Supabase возвращает `404 NOT_FOUND` для `/functions/v1/music-catalog`, опубликуй функцию в этом проекте. Имена секретов и публикация функции настраиваются отдельно. Каталог Spotify использует рынок `US` по умолчанию. При необходимости можно задать другой двухбуквенный код страны через `SPOTIFY_MARKET` в Secrets. [Параметр `market` в Spotify API](https://developer.spotify.com/documentation/web-api/reference/get-an-album)

## Подтверждение почты кодом

В панели Supabase редактор шаблонов становится доступен после подключения Custom SMTP. В [Email Templates](https://supabase.com/dashboard/project/_/auth/templates) открой **Confirm sign up → Body → Source** и вставь этот HTML.

```html
<h2>Подтверждение почты Music Rating</h2>
<p>Введите код в окне Music Rating.</p>
<p><strong>{{ .Token }}</strong></p>
```

Если аккаунт уже создан, введи почту и пароль и нажми **«Войти»**. При неподтверждённой почте откроется форма кода. Нажми **«Выслать новый код»**, введи код из свежего письма и нажми **«Подтвердить»**. Загрузка начнётся после нажатия **«Да»**. [Шаблоны писем Supabase](https://supabase.com/docs/guides/auth/auth-email-templates)

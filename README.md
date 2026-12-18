# Property Radar 1.7.0 — jeden stały obszar
**Wydanie 18.12.2026** · Cloudflare Worker + D1 · Python/Playwright w GitHub Actions · WWW / Telegram

## Co zmieniono

- Usunięto obsługę wielu profili z panelu, Workera, skanera, harmonogramu i workflow. Jedynym źródłem ustawień wyszukiwania jest główny plik `search-config.json`.
- Bieśnik (49.82625, 20.80990), promień 10 km w linii prostej, działki na sprzedaż, dziewięć miejscowości i dotychczasowe wykluczenia/gwarancje administracyjne. Wszystkie 11 portali oraz plan ich zapytań i ponowienia są takie same jak w poprzedniej wersji.
- Worker nie odrzuca poprawnych ofert sprzedaży tylko dlatego, że opis wspomina np. o najmie, wynajmie w przyszłości lub racie kredytu. Nadal odrzuca faktyczny wynajem, błędne kategorie i znane oferty poza obszarem.
- Usunięto kasowanie ofert przy odczycie API. Administrator nadal może użyć „Usuń i zablokuj”, ale rekord jest archiwizowany, a adres blokowany. Zachowana zostaje historia. Nie kasujemy tabel ani bazy produkcyjnej.
- Stare tabele profili w istniejącej D1 pozostaną nieużywane; nowa instalacja ich nie tworzy. Nie trzeba migrować istniejącej bazy. Nie uruchamiaj setupu ani skryptów RESET przy aktualizacji.
- OLX zachowuje kolektor publicznego stanu wyników z wcześniejszej poprawki, z kontrolą stron, unikatowych ID i zadeklarowanego licznika. Zapytanie Zakliczyn + 15 km obejmuje szukany obszar, po czym właściwy filtr nadal stosuje Bieśnik + 10 km i pozostałe wykluczenia.
- Brak oferty w skanie nie powoduje automatycznego wygaszenia przy niepotwierdzonym pokryciu lub błędach. Skan nie obchodzi HTTP 403/429; przy odmowie rejestruje błąd. Jawnie archiwalne oferty nadal mogą być wygaszane.

## 1. Konfiguracja — jeden plik

`search-config.json`:
- `locations.center` — środek i promień;
- `locations.localities` i `locations.excluded_areas` — miejscowości i wykluczenia;
- `filters` — typ, opcjonalne widełki cen, metraż i słowa kluczowe;
- `sources` — aktywne portale;
- `schedule` — 09:07 i 20:07 czasu polskiego; Worker budzi się co minutę, by uruchamiać skan tylko o określonych porach;
- `notifications` — ustawienia alertów.

Po zmianach w tym pliku aktualizuj **zarówno GitHub, jak i Workera**. Techniczne ustawienia kolektorów, geokodera, gminy i lokalnych alertów są nadal w `scraper/config.json`. To nie jest drugi profil. Jeżeli w przyszłości przeniesiesz obszar do innego powiatu, trzeba zweryfikować także te ustawienia oraz pokrycie tras OLX. Nie zmieniono zasad kwalifikowania alertów: wymagają wiarygodnej lokalizacji i daty publikacji; środek miejscowości nie wystarcza domyślnie. Współrzędne ogłoszenia mogą być przybliżone.

## 2. Wdrożenie do istniejącej instalacji (Windows / terminal)

**Nie twórz nowej bazy ani Workera. Nie uruchamiaj Setup D1 + Telegram ani `RESET_*.sql`.**

1. Zapisz kopię repozytorium i aktualnego `wrangler.jsonc`. Na GitHub w Actions tymczasowo wyłącz workflow **Scan nieruchomosci** i zaczekaj na zakończenie trwających skanów.
2. Rozpakuj ZIP. W katalogu zawierającym `package.json` wykonaj (Node.js 22+):
   ```powershell
   npm ci
   npx wrangler login
   npx wrangler whoami
   npx wrangler d1 export dzialki --remote --output ../dzialki-backup-2026-12-18.sql
   ```
   Sprawdź konto, nazwę oraz ID bazy D1. Kopię SQL przechowuj prywatnie, poza repozytorium. Jeżeli masz inne ustawienia niż w dołączonym `wrangler.jsonc`, zachowaj produkcyjne wartości (w szczególności nazwę Workera, binding DB i ID bazy oraz repozytorium).
3. Skopiuj **zawartość** rozpakowanego folderu do istniejącego repozytorium, w tym ukryty folder `.github`, `.gitignore` i `search-config.json`, zachowując istniejący `.git`. Usuń cztery wycofane pliki (jeśli istnieją):
   ```powershell
   git rm --ignore-unmatch config.yaml config.example.yaml scraper/app/profiles.py scraper/test_profiles.py
   git status --short
   git add -A
   git diff --cached --stat
   git commit -m "Property Radar 1.7.0 - fixed search area and Worker fixes"
   git push
   ```
   Wypchnij gałąź, z której korzystają skany (zwykle główna gałąź repozytorium). Nie commituj tokenów ani SQL z kopią bazy. Jeśli lokalna gałąź nie ma upstream, wybierz właściwą gałąź i ustaw upstream zamiast zakładać jej nazwę.
4. Na GitHub uruchom **Test scraper (bez D1)**: najpierw wpisz `OLX` w polu source, następnie wykonaj test z pustym polem dla wszystkich 11. Sprawdź artefakty zgodnie z pkt 4 poniżej. Workflow Selftest sprawdza testy automatyczne.
5. W katalogu z **tą samą wersją** (i prawidłowym `wrangler.jsonc`) wgraj Worker wraz z panelem:
   ```powershell
   npm ci
   npm run test:worker
   npx wrangler deploy --dry-run --keep-vars
   npx wrangler deploy --keep-vars
   ```
   Nie wklejaj tylko `src/index.js` do edytora Cloudflare, bo importuje JSON i wymaga zasobów panelu. Wrangler pakuje wszystko jednocześnie. Nie musisz podłączać Cloudflare do GitHuba.
6. Sprawdź istniejący Worker `dzialki`, D1 `dzialki`, binding `DB` i `ASSETS`, sekret sesji, hasło panelu, GitHub token, Telegram token/webhook oraz zmienne `GITHUB_REPO` i (jeśli ustawiona) `GITHUB_BRANCH`. Nie zmieniaj sekretów bez powodu. Gdy GITHUB_BRANCH nie ustawiono, dyspozytor odczytuje domyślną gałąź repozytorium. GitHub Secrets pozostają w środowisku production: CF_ACCOUNT_ID, CF_D1_DATABASE_ID, CF_D1_API_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_IDS.
7. Otwórz panel, odśwież go bez cache (Ctrl+F5), zaloguj się i sprawdź, czy nie ma „Profile”, czy widać dotychczasowe oferty, szczegóły, zdjęcia oraz historię cen. Włącz ponownie **Scan nieruchomosci**, wykonaj jeden kontrolny skan produkcyjny (np. z panelu lub Actions), sprawdź wynik oraz Telegram. Upewnij się, że automatyczny skan działa o skonfigurowanej godzinie.

## 3. Testy lokalne bez produkcji

Python 3.12+ i Node.js 22+:
```powershell
python -m pip install -r scraper/requirements.txt
python -m playwright install chromium
python scraper/selftest.py
python -m unittest discover -s scraper -p "test_*.py" -v
npm ci
npm run test:worker
npm run preview
```
Podgląd: http://127.0.0.1:4173. Wczytuje próbki z raportów, nie łączy się z D1 ani nie wysyła Telegrama. Nie potwierdza liczby bieżących ofert. Test UI: w drugim terminalu `python scripts/test_ui.py`.

## 4. Jak weryfikować portale

```powershell
python scripts/check_all_sources.py --sample 2
python scraper/main.py --dry-run --source OLX --limit 200 --strict
python scraper/main.py --dry-run --limit 200 --strict
```
Pierwszy test szybko sprawdza ograniczoną próbkę stron/szczegółów. Dwie następne komendy uruchamiają pełny zaplanowany zakres skanera, ale nie zapisują D1, nie wygaszają ofert i nie wysyłają Telegrama. `--limit` ogranicza zawartość raportu, nie liczbę odczytanych ofert w dry-run. Raport JSON/CSV trafia do `logs/dry-runs/`, a na GitHub do artefaktu `dry-run-...`. Szybki test zapisuje `logs/live-source-check.json`.

W raporcie kontroluj:
- `found`, `processed`, `accepted`, `rejected`, `rejection_reasons`, `duplicates`, `healthy`, `errors`, kompletność pól i adresy zdjęć. Wiele odrzuconych ofert może być normalne (filtr lokalizacji); nie oceniaj skanera wyłącznie na podstawie sumy pobranych.
- OLX: `geographic_pages_complete=true`, zadeklarowana liczba wyników = unikatowe ID, wszystkie oczekiwane strony, brak błędów parsowania i blokady. `coverage_complete` pozostaje false jako bezpieczna ochrona wygaszania, nie jako obietnica kompletności wszystkich ofert.
- Pozostałe źródła: porównaj liczby z widocznymi na portalach przy tym samym obszarze; sprawdź błędy paginacji, odmowę dostępu i przykładowe odrzucenia. Sam status 200 ani liczba rekordów nie dowodzą kompletności. 0 zaakceptowanych może być prawidłowe; 0 pobranych przy niepustej stronie wymaga diagnostyki.
- `with_images` oznacza URL zdjęcia, nie potwierdzenie pobrania obrazka. Otwórz kilka miniaturek i oryginalnych ogłoszeń ręcznie. Sprawdź też datę publikacji i historię cen.
- Porównaj skan przed/po na zestawie URL, przyczynach odrzuceń i statusie źródeł. Skan w Actions może dawać inne wyniki niż lokalny ze względu na dostęp sieciowy i zmiany w serwisach.

## 5. Wyniki weryfikacji wydania (18.12.2026)

- SELFTEST OK v1.7.0, 85/85 testów Python, 11/11 Worker, testy UI na 320/390/768/1440/1920 px, brak błędów konsoli; budowanie Wrangler dry-run pomyślne.
- Pełny geograficzny skan OLX: 54/54 unikatowych ID, 2/2 strony HTTP 200, 54/54 przetworzonych, 7 dopasowanych, 47 odrzuconych przez filtry obszaru, 0 błędów parsowania, 7 adresów zdjęć. Raport `reports/olx-fixed-area-live-2026-12-18.json`.
- Ograniczony świeży test 11 portali: 11/11 źródeł zwróciło rekordy, 21 rekordów (limit próbki 2 na źródło), 20 adresów zdjęć. OLX ma znacznik record_limit wynikający z celowego ograniczenia próbki. Raport `reports/fixed-area-11-sample-2026-12-18.json`. Nie jest to dowód kompletności pełnego skanu 11 portali.
- Brak wdrożenia na produkcję, ingerencji w Twoje D1 i wysyłki powiadomień. Dostępu do produkcyjnej bazy i sieci GitHub nie weryfikowano. Raporty historyczne są w `reports/history/`.

Kopia D1 i kopia poprzedniego kodu pozwolą wrócić do poprzedniego wdrożenia, jeśli test produkcyjny wykaże problem. Nie importuj kopii D1 bez uprzedniej analizy, bo odtworzenie może nadpisać nowe dane.

**Pozostała niezgodność danych źródłowych do sprawdzenia:** w OLX jedna oferta ma w tytule 27,60 ar, a pole metrażu wyniosło 27,6 m²; inna ma tytuł 11 ar, a pole 2400 m². Nie rozstrzygano, która wartość jest prawidłowa, i nie nadpisywano pola źródłowego tytułem. Przed wykorzystaniem ceny za m² sprawdź te oferty na portalu. Jest to odrębne od kompletności pobierania i zmian Workera.

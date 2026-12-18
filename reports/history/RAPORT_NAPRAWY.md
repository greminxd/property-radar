> Raport historyczny — dotyczy poprzednich wersji. Aktualna instrukcja: [README](../../README.md).

# Property Radar – poprawki niezawodności skanera

> Raport pierwszego etapu. Nowsze wyniki rzeczywistych testów i zmiany w kolektorach opisano w RAPORT_LIVE_2026-12-18.md.

Data: 18.12.2026. Baza: dostarczone archiwum `property-radar-main.zip`, commit opisany w archiwum: `b033f83dc88fe9acd0821e8eb5313d9bcd144754`.

## Punkt odniesienia

| Źródło | Stary skan | Nowy skan przed poprawką |
|---|---:|---:|
| Otodom | 19 | 8 |
| OLX | 117 | 49 |
| Morizon | 23 | 11 |
| Gratka | 24 | 44 |
| Nieruchomosci-online | 31 | 42 |
| Adresowo | 80 | 80 |
| Domiporta | 30 | 69 |
| Sprzedajemy | 79 | 79 |
| Lento | 33 | 0 |
| Oferty.net | 0 | 20 |
| Tabelaofert | 20 | 0 |
| Łącznie | 456 | 402 |
| Przyjęto | 91 | 51 |

Są to wyniki jednego skanu, nie docelowe normy. W szczególności nie wiadomo, ile z dodatkowych rekordów starej wersji stanowiły duplikaty, oferty spoza obszaru, najem lub ogłoszenia nieaktualne. Dostarczony TXT zawiera skompilowany Worker JS, a nie diagnostykę GitHub Actions. Nie da się na tej podstawie ustalić dokładnej przyczyny każdego historycznego odrzucenia.

## Naprawione problemy

1. **Utrata częściowych wyników.** Timeout lub błąd całego portalu zwraca wcześniej zweryfikowane i odduplikowane rekordy. Zbiór pozostaje niepełny; nie może stanowić podstawy do wygaszania ofert.
2. **OLX.** API nie uznaje zapytania za ukończone po pierwszej stronie, gdy kolejna zawodzi. Linki z normalnego wyszukiwania w przeglądarce uzupełniają już pobrane rekordy, nie tylko całkowicie pusty wynik API. Każde zapytanie ma ograniczony czas; po odmowie dostępu nie powtarza się go w nieskończoność. Zadania szczegółów są rozpoczynane partiami, a nie anulowane podczas oczekiwania na semafor.
3. **Otodom.** Zabezpieczenie przed powtarzającymi się stronami; użycie prawidłowych danych z listy dla szczegółów HTTP 200, gdy szczegóły są niepełne; weryfikacja adresu po przekierowaniu. Większy limit stron i budżet szczegółów.
4. **Wspólne zbieranie – Morizon, Gratka, Nieruchomosci-online, Adresowo, Domiporta, Sprzedajemy, Lento, Oferty.net, Tabelaofert.** Oddzielny czas discovery i szczegółów, zachowanie pierwszych stron po błędach następnych, normalne zapytania HTTP z ograniczonym retry, kontrola hosta paginacji, raportowanie pominiętych szczegółów. Dla Lento HTTP-first (pierwsza strona zwróciła 11 pasujących linków); dla Tabelaofert normalna przeglądarka jako podstawowy sposób. Bez proxy, stealth i obchodzenia CAPTCHA.
5. **Lento.** Wzorzec dopuszcza zarówno główną domenę, jak i subdomeny z adresem zakończonym identyfikatorem i `.html`. Nagłówek kategorii H1 nie zastępuje właściwego tytułu H2 oferty. W rzeczywistej stronie Lento dodatkowe linki w menu i ogólnopolskie reklamy znalazły się przed lokalnymi ofertami; teraz rzeczywiste karty mają priorytet, reklamy są na końcu, menu pomijane.
6. **Tabelaofert.** Nie odcina linków według pozycji w DOM tylko dlatego, że znaleziono N wyników; jawny licznik 0 usuwa linki z rekomendacji. Zwiększenie limitów szczegółów i stron. Rata kredytu w opisie nie jest mylona z najmem.
7. **Lokalizacje.** Poprawione trasy Morizon (gmina-zakliczyn/miejscowość) oraz Oferty.net (zakliczyn,miejscowość), zgodne z publiczną nawigacją. Poprawne polskie slugi (Słona → slona, Lusławice → luslawice, Wesołów → wesolow). Nazwa wsi z tytułu może uzupełnić ogólną lokalizację gminy w geokodowaniu bez utraty powiatu. Wzmianka o odległości do wykluczonej miejscowości nie jest utożsamiana z lokalizacją działki. Nadal obowiązują docelowe geograficzne zabezpieczenia, blokady oraz filtry profilu. Profil D1 pozostaje źródłem konfiguracji produkcyjnej.
8. **Miniatury.** Brak nowego zdjęcia w pojedynczym skanie nie usuwa już istniejącego `image_url` w D1; typowe placeholdery szerokości/wysokości w URL są rozwijane.
9. **Diagnostyka.** Pełne adresy odebranych i przyjętych rekordów, przyczyny odrzucenia, liczba pominiętych i stan źródeł. Szczegóły trafiają do artefaktu JSON, nie powiększają zbędnie metadanych w D1. Brak lub błąd źródła nie jest raportowany jako pełna poprawność całego skanu.

Nie zmieniono publicznego frontendu, Workera, schematu D1 ani sekretów. Nie wykonano migracji i nie zresetowano bazy. Ustawienia budżetów poszczególnych portali w `scraper/config.json` są dłuższe niż wcześniej; priorytetem jest kompletność, a nie rekordowy czas skanu.

## Wdrożenie i test

1. Zrób kopię obecnego repozytorium i zachowaj działający stary skaner (oddzielna gałąź/tag).
2. Rozpakuj paczkę. Przenieś zawartość katalogu `property-radar-main` do repozytorium GitHub, zachowując istniejące sekrety i ustawienia repozytorium. Zatwierdź i wypchnij zmiany. Samo wgranie kodu Worker do Cloudflare nie uruchomi poprawionego Pythona.
3. W GitHub Actions wybierz **Test scraper (bez D1)** → Run workflow. Najpierw osobno Lento, Tabelaofert, OLX i Otodom, następnie wszystkie 11 źródeł. Puste pole source oznacza wszystkie. Workflow nie wykorzystuje sekretów produkcyjnych, nie zapisuje do D1, nie wygasza ofert i nie wysyła Telegrama. Przy niepełnym źródle workflow kończy się błędem, ale raport pozostaje dostępny w Artifacts.
4. Lokalnie: `python -m pip install -r scraper/requirements.txt`, `python -m playwright install chromium`, `python scraper/main.py --dry-run --source Lento --limit 200`. Usuń `--source Lento` dla wszystkich źródeł.
5. Dry run używa profilu z `config.yaml` i nie wykonuje sieciowego geokodowania/EGiB, zatem liczby przyjętych w nim nie są bezpośrednio porównywalne z produkcją. Do rzetelnego A/B użyj identycznego profilu, filtrów, limitów i zbliżonej pory skanowania. Najlepiej testować stary i nowy kod na odrębnych bazach lub bez zapisu.
6. Po ocenie raportu uruchom zwykły workflow **Scan nieruchomosci**. Pobierz artefakt `scan-diagnostics-.../scan_diagnostics.json`.
7. Porównanie dwóch raportów: `python scripts/compare_scans.py stary.json nowy.json --output porownanie.json`. Jeżeli historyczny raport zawiera tylko liczby, skrypt nie zgaduje brakujących URL. Gdy oba raporty zawierają listy URL, pokazuje wspólne oferty i konkretne adresy występujące tylko w jednej wersji.

Warto zebrać co najmniej 5 sparowanych skanów. Sprawdź każdy portal oddzielnie: odkryte URL, odebrane, przyjęte, odrzucone według powodu, miniatury, czas, blokady. Nie oceniaj jakości tylko po liczbie rekordów.

## Stan walidacji

- Oryginalny selftest i 45 dotychczasowych testów Pythona: OK.
- Nowe testy regresji (16), w tym rozpoznawanie formatów URL wszystkich 11 portali, timeout, utrata częściowych danych, niepełna paginacja OLX, Lento, Tabelaofert, geokodowanie, miniatury: OK.
- Testy Workera (9): OK.
- Sprawdzenie składni JS: OK.
- Testy źródeł online nie są dowodem kompletnej pracy na GitHub Actions. Wstępny test pojedynczych stron wyszukiwania: 9 × HTTP 200, Nieruchomosci-online HTTP 503, Tabelaofert HTTP 403. Z pierwszej strony Lento wyodrębniono 11 linków, Otodom 8, OLX 24, Morizon 11, Gratka 11, Adresowo 39, Domiporta 36, Sprzedajemy 1, Oferty.net 0 (HTTP zwrócił formularz wyszukiwania również pod skorygowanym adresem; pozostawiono normalną przeglądarkę jako podstawę discovery). To pomiar linków, nie zweryfikowanych ofert. Nie obchodzono blokad. Skuteczność po wdrożeniu i wynik przyjętych ofert trzeba zweryfikować przy użyciu nowych raportów.

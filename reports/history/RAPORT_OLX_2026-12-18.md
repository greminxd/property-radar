> Raport historyczny — dotyczy poprzednich wersji. Aktualna instrukcja: [README](../../README.md).

# OLX – pełny test geograficzny, 18.12.2026

## Werdykt

Test rzeczywistego kolektora z profilem startowym zapisanym w repozytorium, bez D1, powiadomień i wygaszania. Nie jest to ograniczona próbka.

| Miara | Wynik |
|---|---:|
| Wyniki deklarowane przez OLX | 54 |
| Unikatowe identyfikatory odczytane | 54 |
| Zweryfikowane strony | 2/2 |
| Odpowiedzi HTTP | 200, 200 |
| Rekordy zebrane | 54 |
| Błędy parsera | 0 |
| Zaakceptowane w profilu startowym | 7 |
| Odrzucone przez filtry obszaru | 47 |
| Zapisany URL zdjęcia w zaakceptowanych | 7/7 |
| Czas kolektora | 16,67 s |
| Testy automatyczne | 85 Python + 9 Worker |

Strona 1 zawierała 42 pozycje, 41 unikatowych identyfikatorów; strona 2 zawierała 14 pozycji, 13 nowych identyfikatorów. Powtórzone oferty promowane nie są liczone wielokrotnie. Każdy z 7 zaakceptowanych rekordów ma cenę, powierzchnię, cenę/m², opis, lokalizację, współrzędne, kategorię, datę publikacji i URL zdjęcia. Nie weryfikowano transferu plików zdjęć (thumbnails_verified=0).

Odrzucenia: inny powiat (11), inna gmina (12), poza promieniem (19), wykluczona miejscowość (5). To filtry już znajdujące się w projekcie. Nie modyfikowano ich dla poprawienia statystyk.

## Przyczyny problemów i naprawy

1. Poprzedni kolektor widział link do strony 2 nawet wtedy, gdy rzeczywiste lokalne wyszukiwanie Zakliczyna miało tylko 2 pozycje i 1 stronę. Dalsza paginacja dotyczyła osobnego zestawu rozszerzonych rekomendacji (408 wyników w obserwowanej odpowiedzi). Próba wejścia na stronę 2 dawała przekierowanie 301 na pierwszą. Nowy kolektor nie miesza tych zestawów.
2. OLX publicznie serializuje główne wyniki w `window.__PRERENDERED_STATE__`. Parser odczytuje JSON, a nie wykonuje skryptu. Weryfikuje kategorię 24 (działki na sprzedaż), identyfikator miejscowości i regionu, promień, offset, numer strony oraz liczbę wyników. Dawna kategoria 3 obejmowała wszystkie nieruchomości.
3. Adres `biesnik/` wskazywał w OLX na inną wieś: Bieśnik w woj. dolnośląskim. Zamiast zgadywać nazwę lokalizacji, wyszukiwanie wykorzystuje zweryfikowane punkty. Zakliczyn (city_id=20429, region_id=4), promień 15 km obejmuje profil Bieśnik + 10 km. Zweryfikowane punkty alternatywne: Wesołów, Paleśnica, Lusławice. Ostateczne filtrowanie nadal używa oryginalnego środka i promienia.
4. Dwie oferty na sprzedaż były mylnie klasyfikowane jako wynajem, ponieważ w opisach wspominały o domkach na wynajem w sąsiedztwie lub przyszłym wykorzystaniu domu. Po zmianie rozpoznawania jawnych deklaracji sprzedaży kolektor odzyskał 2 rekordy. Filtr nadal odrzuca wyraźne ogłoszenia najmu. Obie odzyskane działki odpadły później z powodu właściwych filtrów obszaru.
5. Przy timeoutach dostępne są ograniczone ponowienia oraz alternatywne, zweryfikowane zapytania geograficzne o równoważnym pokryciu. Jeżeli portal publikuje jawne następne zapytanie JSON, możliwe jest odzyskanie brakującej strony po zweryfikowaniu jego parametrów. Te scenariusze przetestowano automatycznie; w końcowym teście na żywo nie były potrzebne. Po 403/429 kolektor wstrzymuje próby; nie omija zabezpieczeń.
6. Zwrócenie tej samej strony, niepełna liczba identyfikatorów, rozbieżny obszar, limit stron lub błędy dekodowania nie są oznaczane jako zdrowy skan. Częściowe wyniki pozostają dostępne. Wygaszanie na podstawie wyników OLX jest nadal wyłączone: kompletność stron w zapytaniu nie dowodzi kompletności całego portalu.

## Powtórzenie testu po aktualizacji

```bash
python scraper/main.py --dry-run --source OLX --limit 200 --strict
cd scraper
python -m unittest discover -v
cd ..
npm run test:worker
```

W raporcie źródła należy sprawdzić `healthy`, `geographic_pages_complete`, `geo_attempts`, `pages_verified`, `unique_primary_ids` oraz `parse_failures`. Parametr `--limit` ogranicza zawartość raportu, nie liczbę zbieranych stron.

Pełna diagnostyka zapisana w `reports/olx-full-profile-2026-12-18.json` (usunięto kopie opisów i pola telefonów z przykładowych rekordów). Test zakończony o 11:48:55 czasu polskiego. Inne portale nie były ponownie testowane w tym pełnym skanie OLX; zachowano poprzednie raporty z ograniczonej próbki 11/11.

## Ograniczenia

Liczb 54/7 z lokalnego profilu startowego nie należy porównywać wprost z 117 albo 49 na wcześniejszym zrzucie Telegrama: stary kolektor mógł liczyć inne zapytania, rekomendacje i powtórzenia, a konfiguracja D1 może różnić się od profilu startowego. Nie ma gwarancji stałej dostępności zewnętrznego portalu ani identycznej odpowiedzi z GitHub Actions. Nie wdrażano repozytorium, Workera ani bazy; użytkownik może zweryfikować wdrożony skan przy aktualnej konfiguracji D1.

> Raport historyczny — dotyczy poprzednich wersji. Aktualna instrukcja: [README](../../README.md).

# Property Radar – testy 11 portali i poprawki z 18.12.2026

## Wyniki rzeczywistego testu (nie pełnego skanu)

Wykonano zwykłe pobranie bieżących publicznych stron wyników i stron szczegółów realnych ogłoszeń. Test ograniczono do pierwszej strony wyszukiwania i maks. dwóch szczegółów na portal. Nie uruchomiono D1 ani Telegrama i nie zmieniono produkcji.

| Portal | Linki z próbki strony wyników | Poprawnie odczytane szczegóły | Cena / metraż / lokalizacja | URL zdjęcia | Błędy |
|---|---:|---:|---:|---:|---:|
| Otodom | 8 | 2 | 2/2/2 | 2 | 0 |
| OLX | 24 | 2 | 2/2/2 | 2 | 0 |
| Morizon | 11 | 2 | 2/2/2 | 2 | 0 |
| Gratka | 11 | 2 | 2/2/2 | 2 | 0 |
| Nieruchomosci-online | 14 | 2 | 2/2/2 | 2 | 0 |
| Adresowo | 39 | 2 | 2/2/2 | 2 | 0 |
| Domiporta | 36 | 2 | 2/2/2 | 2 | 0 |
| Sprzedajemy | 1 | 1 | 1/1/1 | 1 | 0 |
| Lento | 11 | 2 | 2/2/2 | 1 | 0 |
| Oferty.net | 12 | 2 | 2/2/2 | 2 | 0 |
| Tabelaofert | 12 | 2 | 2/2/2 | 2 | 0 |

**11/11** portali zwróciło rzeczywiste rekordy. Łącznie 21 sprawdzonych rekordów, wszystkie z ceną, metrażem i lokalizacją. 20 z 21 miało URL zdjęcia. Brak zdjęcia na jednej ofercie Lento był faktyczny (portal prosił o dodanie zdjęć). Nie podstawiono grafiki witryny ani zdjęć innych ofert. Nie sprawdzono transferu każdego pliku zdjęcia przez produkcyjny Worker.

W drugim, większym teście czterech źródeł sprawdzono do pięciu szczegółów na portal:

| Portal | Poprawnie odczytane szczegóły | URL zdjęcia | Błędy |
|---|---:|---:|---:|
| OLX | 5 | 5 | 0 |
| Lento | 5 | 4 | 0 |
| Oferty.net | 5 | 5 | 0 |
| Tabelaofert | 5 | 5 | 0 |

## Naprawy
- **OLX**: zwykła strona wyników i strony szczegółów jako pierwsza ścieżka; maks. 2 strony na zapytanie produkcyjne, limit 140 szczegółów; lokalizacje profilu nadal generują zapytania. Awaryjne API tylko przy problemie technicznym, nie po odmowie 403/429. Weryfikacja sprzedaży i kategorii działek.
- **Oferty.net**: poprawny formularz publiczny `m.oferty.net/oferty` z parametrami sprzedaży, działki, lokalizacji (polskie znaki zachowane); dodatkowe standardowe wyszukiwanie www. Działają szczegóły desktopowe; awaryjny parser mobilny odczytuje opis, lokalizację i zdjęcie. Mobilne i desktopowe linki są normalizowane do tej samej postaci URL.
- **Tabelaofert**: pierwsza ścieżka HTTP zamiast samej przeglądarki; lokalizacja, region i współrzędne z zagnieżdżonej encji JSON-LD. Oferty z innych miejscowości nie stają się automatycznie ofertami zgodnymi z profilem.
- **Lento**: pomijanie logotypu i zdjęć innych ogłoszeń w przypadku braku rzeczywistego zdjęcia. W bazie przy ponownym skanie usuwane są stare zastępcze grafiki Lento, a prawdziwe zachowywane w razie chwilowego braku źródła.
- Zabezpieczona paginacja: najpierw semantyczny przycisk następnej strony, nie dowolny link z tekstem Dalej.
- Zachowany mechanizm częściowego wyniku i ochrona przed wygaszaniem po niepełnym skanie. Interfejs i konfiguracja D1 bez zmian.

## Weryfikacja i uruchomienie

- 71 testów Python + 9 testów Worker: wszystkie zaliczone.
- Ograniczony skan: `python scripts/check_all_sources.py --sample 2`.
- Pełne porównanie profilu bez zapisu: `python scraper/main.py --dry-run --limit 200`.
- Raporty rzeczywistych testów w `reports/live-all-11.json` i `reports/live-priority-4.json`.

## Ograniczenia

179 linków z próbek stron wyników nie oznacza 179 poprawnych, unikatowych ani pasujących ofert. Testy celowo nie obejmują całego promienia i wszystkich stron wyników; nie są bezpośrednio porównywalne z liczbami 456 / 91 albo 402 / 51 ze zrzutów. Pełną liczbę rzeczywiście zaakceptowanych ofert ustali skan z aktualnym profilem użytkownika na docelowym środowisku. Portale mogą zmienić HTML lub przestać udostępniać wyniki. Nie wykonano migracji istniejących URL-i Oferty.net w bazie; nowe linki mają spójną postać desktopową. Nie wdrażano ani nie resetowano D1.

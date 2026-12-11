# Pitch Lab

Strona z porównaniem kursów kilku bukmacherów na statystyki zawodników (strzały, celne strzały, faule, faulowany, spalone, obrony bramkarza, odbiory, podania), z pokryciem linii z ostatnich meczów, listą TOP Value i archiwum typów (paper). Aktualizuje się sama 3 razy dziennie na GitHubie.

## Uruchomienie (raz, ok. 5 minut, wszystko w przeglądarce)

1. **Nowe repozytorium**: github.com → **New repository** → nazwa `pitch-lab` → **Public** → **Create repository**.
2. **Wgraj pliki**: na stronie repozytorium kliknij **uploading an existing file**. Otwórz rozpakowany folder `pitch-lab`, zaznacz **wszystko w środku** (Ctrl+A, razem z folderem `.github`) i przeciągnij na stronę → **Commit changes**.
   Nie przeciągaj samego folderu `pitch-lab`, tylko jego zawartość.
3. **Klucz do kursów**: **Settings → Secrets and variables → Actions → New repository secret**. Name: `ODDS_API_KEY`, Secret: Twój klucz z odds-api.io → **Add secret**.
4. **Włącz stronę**: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
5. **Pierwsze uruchomienie**: zakładka **Actions → Aktualizacja danych → Run workflow**. Po 2–5 minutach strona jest pod adresem `https://TWOJ-LOGIN.github.io/pitch-lab/`.

Potem wszystko dzieje się samo: 7:10, 13:10 i 18:10 (czasu polskiego zimą).

## Bukmacherzy

Domyślnie strona bierze bukmacherów, których masz **wybranych na koncie odds-api.io**. Ilu możesz porównać, zależy od planu (Solo: 2, Starter: 5, Growth: 10). Polscy bukmacherzy w odds-api.io: `STS PL`, `Superbet PL`, `Betclic PL`, `eFortuna PL`, `Betfan PL`, `LVbet PL`.

Możesz też wpisać ich na sztywno w `config.json`, np. `"bookmakers": ["STS PL", "Superbet PL", "Betclic PL"]`.
Uwaga: zapytanie o bukmachera spoza wyboru zajmuje wolny slot w planie, jeśli jakiś masz.

## Skąd dane

- **Kursy**: odds-api.io (Twój klucz).
- **Statystyki zawodników**: darmowe, nieoficjalne API ESPN – Premier League, LaLiga, Serie A, Bundesliga, Ligue 1. Liczone są tylko mecze ligowe i tylko występy od 30 minut.
- **Ekstraklasa**: na razie tylko porównanie kursów (ESPN jej nie ma). Statystyki dla Ekstraklasy oraz odbiorów i podań wymagałyby płatnego źródła (np. API-Football Pro).

## Jak liczone są liczby

- **L5 / L10**: w ilu z ostatnich 5 / 10 występów zawodnik przebił linię.
- **Przewaga**: o ile najlepszy kurs jest wyższy od średniej u bukmacherów.
- **p**: historia zawodnika (wygładzona, z większą wagą dla ostatnich 5 meczów) zmieszana z ceną rynkową bez marży. Przy 10 meczach historia waży ok. 45%.
- **EV** = p × najlepszy kurs − 1, bez podatku.
- **Archiwum**: najlepsze typy z TOP Value zapisują się przed meczem po najlepszym kursie (1 j.) i rozliczają się po meczu. Wygrana z podatkiem 12%: 0,88 × kurs − 1. Zawodnik, który nie zagrał = zwrot.

Progi (minimalne EV, kursy, liczba meczów itd.) zmienisz w `config.json`.

## Gdy coś nie działa

Zakładka **Diagnostyka** na stronie pokazuje błędy, którzy bukmacherzy mają propsy, jakie rynki przyszły i których zawodników nie udało się dopasować. Szczegóły ostatniego uruchomienia są też w zakładce **Actions** na GitHubie.

Podgląd na zmyślonych danych lokalnie: `python scripts/update.py --demo`, potem otwórz `site/index.html` przez dowolny serwer (np. `python -m http.server -d site`).

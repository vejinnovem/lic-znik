# lic-znik v0.13.0

Obsługa fizycznych liczników samochodowych w symulatorach. Pierwszy profil: BMW E90 diesel UK (mph), Arduino Leonardo + Seeed CAN-BUS Shield V2 (MCP2515, 16 MHz, CS D9, 100 kb/s). Pierwsza integracja: BeamNG.drive (OutGauge + opcjonalne rozszerzenie Lua). Wyłącznie do stanowisk symulacyjnych, nie do podłączania do działającego pojazdu.

## Uruchomienie (Windows)

1. Pobierz repozytorium jako ZIP i rozpakuj do własnego katalogu (lub użyj `git clone`). Python 3.10+ musi być zainstalowany.
2. Uruchom `START.bat` – instaluje pyserial, próbuje zainstalować/odświeżyć moduł BeamNG w aktywnym User Folder, uruchamia serwer i otwiera przeglądarkę.
3. Wybierz COM i połącz przy pierwszym uruchomieniu. Kolejne uruchomienia zachowują COM, port UDP, limit i tryb RPM w `%LOCALAPPDATA%\E90Control\settings.json` (zgodność z v0.12).
4. W BeamNG włącz OutGauge UDP 127.0.0.1:4444, 30 Hz (Options → Other → Protocols). Po instalacji modułu przeładuj pojazd lub zrestartuj grę. Jeśli folder niestandardowy nie został wykryty, `INSTALL.bat` pozwala wkleić ścieżkę z Launchera → Manage User Folder → Open in Explorer. Moduł E909 ma stały port 4444; aby korzystać z pełnej telemetrii, ustaw również port OutGauge na 4444. Nie instalujemy innych modów ani nie nadpisujemy ustawień gry.

## Skala RPM

Na zakładce Integracje jeden przycisk przełącza Diesel/1:1 (rzeczywiste obroty ograniczone do zakresu licznika) oraz Benzyna/skalowana (domyślnie 8000 RPM silnika → 6000 RPM licznika, proporcjonalnie). Maksymalne RPM silnika można ustawić ręcznie. Tryb zapamiętany; działa podczas jazdy bez restartu. Automatyczny odczyt czerwonego pola i kolejne profile to następny etap. Surowe RPM w diagnostyce pozostają bez skalowania.

## Wgrywanie Arduino bez IDE

Aktualny firmware v0.4.1: `firmware/e90/e90.ino`, pełna kopia TXT `E90_Serial_Lab_v041.txt`. Jeśli już go masz, nie flashuj ponownie. Zamknij serwer i Serial Monitor. Uruchom `FLASH.bat`; jeśli nie ma Arduino CLI, skrypt może zaproponować instalację przez winget (`winget install --id ArduinoSA.CLI --exact`). Jeśli PATH nie odświeży się po instalacji, uruchom FLASH.bat ponownie. Wybierz port Arduino Leonardo, potwierdź TAK. Narzędzie instaluje AVR core i `mcp_can@1.5.1`, kompiluje i wgrywa szkic. Arduino CLI może automatycznie obsłużyć reset Caterina i port bootloadera. Jeżeli COM po flashowaniu zmieni się, wybierz nowy port w panelu. Flash nie jest wykonywany przy aktualizacjach ani starcie aplikacji. Test na prawdziwej płytce wymagany.

## Aktualizacje

Zamknij serwer i uruchom `UPDATE.bat` (dla ZIP). Aktualizator pobiera aktualny commit `main` z tego repo, weryfikuje pliki względem drzewa Git, odkłada poprzednie wersje zmienionych plików do `%LOCALAPPDATA%\E90Control\updates`, wymienia pliki i zachowuje lokalną konfigurację. Nie usuwa nieśledzonych/wycofanych plików ani nie flashuje Arduino. Dla czystego klonu Git na main UPDATE.bat wykonuje `git pull --ff-only origin main`. `START.bat` przy kolejnym uruchomieniu aktualizuje Lua, jeśli się zmieniła. Aktualizuj tylko z zaufanej gałęzi. Nie uruchamiaj równolegle starej i nowej wersji. Brak podpisu wydania; zaufanie opiera się na HTTPS i repozytorium.

## Architektura i ograniczenia

`profiles.py` – rejestr profili i mapowanie RPM; `beamng.py` – adapter i aktualne mapowanie poleceń E90; `server.py` – HTTP/serial, konfiguracja; `e90control.lua` – rozszerzenie E909; `setup_tool.py`, `updater.py` – narzędzia instalacji. Kolejne liczniki wymagają osobnych sterowników/firmware, kolejne gry osobnych adapterów telemetrii; w tej wersji nie udajemy, że są obsługiwane. Docelowo oddzielić normalizację telemetrii od mapowania poleceń sprzętowych. Planowane ETS2, DiRT 3, FS22. Działające ostrzeżenia pozostają: CC24 jako zastępczy żółty symbol hamulca dla ABS, DSC/DTC, temperatury, olej, awarie silnika. Brak dźwięków aplikacji. CC216, podpowiedzi biegów i fizyczne potwierdzenie wszystkich ostrzeżeń pozostają otwarte. Spalanie rzeczywiste z ubytku paliwa i dystansu, do 30 l/100 km. Prędkość powoduje naturalne naliczanie przebiegu licznika.

Dokumentacja zewnętrzna: [BeamNG User Folder](https://documentation.beamng.com/support/version/), [Arduino CLI](https://docs.arduino.cc/arduino-cli/), [mcp_can](https://github.com/coryjfowler/MCP_CAN_lib).

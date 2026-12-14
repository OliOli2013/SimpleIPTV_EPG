# Simple IPTV EPG 4.0.3 Stable

**Paweł Pawełek · AIO Team** · Wtyczka dla Enigma2 do uzupełniania EPG i piconów kanałów IPTV.

## Zmiany w 4.0.3-r1

OpenPLi 10.0. Usunięto awarię przy otwieraniu wtyczki oraz okna logu. Przewijanie statusu i odczyt postępu trwającego importu zaczynają się po utworzeniu elementów ekranu. Zachowano poprawione zależności pakietu IPK z wersji 4.0.2.

## Zmiany w 4.0.2-r1

Pakiet IPK dla OpenPLi i innych obrazów OPKG wymienia używane moduły Pythona 3. Pakiet DEB zachowuje zależność python3. W razie problemu z instalacją sprawdź komunikat menedżera pakietów. Nie wymuszaj pomijania zależności.

## Zmiany w 4.0.1-r1

Wtyczka rozpoznaje UK i GB jako tę samą edycję brytyjską. Różne regiony i kolizje z SAT nadal blokują import. Przy sprawdzaniu aktualizacji uwzględniana jest też rewizja pakietu i etap wydania. Możesz wybrać IPK dla OPKG lub DEB dla DPKG. Kod używany do budowy znajduje się w katalogu src.

## Działanie

Tryb **Wszystkie bukiety IPTV (AUTO)** obejmuje listy AIO Team i pozostałe bukiety, także gdy są zainstalowane jednocześnie. Tryb **Tylko listy AIO Team (AUTO)** ogranicza import do AIO Team.

Wtyczka wykorzystuje jednoznaczne oznaczenia kraju i edycji stacji oraz istniejące mapowania BouquetMakerXtream, jeśli pasują do referencji kanału. Sprawdza kilka źródeł równolegle. Niedostępne źródło nie zatrzymuje sprawdzania kolejnych. Raport pokazuje osobny wynik dla bukietów spoza AIO Team.

Nowy mechanizm rozpoznaje m.in. kanały Pluto TV, Samsung TV Plus i Plex. Nie zgaduje programu przy niejednoznacznym dopasowaniu. W trybie AUTO sprawdza zapis w pamięci EPG Enigma2 i nie nadpisuje istniejących emisji. Import nie zmienia bukietów ani adresów strumieni.

## Instalacja

1. Pobierz pakiet IPK z [GitHub Releases](https://github.com/OliOli2013/SimpleIPTV_EPG/releases/tag/4.0.3) albo [bezpośrednio z repozytorium](https://github.com/OliOli2013/SimpleIPTV_EPG/raw/refs/heads/main/dist/enigma2-plugin-extensions-simpleiptvepg_4.0.3-r1_all.ipk) i skopiuj go do `/tmp` na tunerze.
2. W systemie z OPKG najpierw odśwież listy pakietów poleceniem `opkg update`. Po udanym odświeżeniu wykonaj `opkg install /tmp/enigma2-plugin-extensions-simpleiptvepg_4.0.3-r1_all.ipk`.
3. Uruchom ponownie GUI Enigma2. Otwórz wtyczkę, wybierz źródło i użyj zielonego przycisku **Importuj EPG**.

Na obrazie z DPKG użyj pliku DEB oraz polecenia `dpkg -i /tmp/enigma2-plugin-extensions-simpleiptvepg_4.0.3-r1_all.deb`. Wymagany jest Python 3. Przy przejściu z bety serii 4.0.0 użyj IPK: wcześniejszy mechanizm sprawdzania aktualizacji nie odróżnia bety od Stable o tym samym numerze. Nie trzeba usuwać `epg.dat` ani ponownie wgrywać list. Instalator repozytorium pozostaje dostępny dla dotychczasowych użytkowników.

Brak ramówki może wynikać z braku bieżącego programu u źródła, niejednoznacznego dopasowania lub nieużytecznej referencji kanału. Wtyczka nie dostarcza list IPTV ani strumieni. Import EPG nie wymaga osobnej wtyczki EPGImport.

## Picony IPTV

W otwartej wtyczce naciśnij **MENU** na pilocie i wybierz **Uzupełnij prawdziwe picony IPTV (bez atrap)**. To osobna funkcja od zielonego przycisku **Importuj EPG**. Wtyczka dodaje logotypy tam, gdzie znajdzie dopasowanie.

## Źródła i zgłoszenia

- Katalog: [iptv-org/api](https://github.com/iptv-org/api).
- Ramówki: [i.mjh.nz](https://github.com/matthuisman/i.mjh.nz), [EPG.OVH](https://epg.ovh/), [EPGShare01](https://epgshare01.online/epgshare01/), [EPG.PW](https://epg.pw/xmltv.html?lang=en) oraz dostępne skonfigurowane źródła.
- Do zgłoszenia dołącz nazwę obrazu, model tunera i opis objawu. Nie publikuj adresów strumieni, danych logowania ani kluczy.

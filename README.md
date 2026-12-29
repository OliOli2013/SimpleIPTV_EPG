# Simple IPTV EPG 4.1.0 Stable

**Paweł Pawełek · AIO Team** · Wtyczka dla Enigma2 do uzupełniania EPG i piconów kanałów IPTV.

## Zmiany w 4.1.0-r1

- Picony IPTV korzystają ze wspólnej bazy AIO. Wtyczka rozróżnia stację, kraj i wariant emisji. Jeśli logo jest niedostępne, sprawdza następne adresy tej samej stacji. Istniejące grafiki użytkownika mają pierwszeństwo. Dodatkowe formaty JPEG, GIF i WebP wymagają Pillow.
- **MENU → Raport braków EPG i piconów** pokazuje ostatnie wyniki obu operacji. Po wybraniu stacji naciśnij **OK**, aby sprawdzić przyczynę. Picony uruchamiasz osobno w narzędziach.
- **Źródło EPG → AIO XMLTV – własna ramówka AIO** pozwala czytać własny wygenerowany program. Wybierz pole adresu, naciśnij **OK**, podaj pełny adres HTTP lub HTTPS do XMLTV lub XMLTV.GZ, a następnie naciśnij zielony przycisk. Plik powinien zawierać kanały i audycje. Sama lista identyfikatorów nie dostarcza ramówki. W tym trybie wtyczka uzupełnia wolne przedziały. W razie pomyłki lub braku ramówki wróć do poprzedniego źródła. Domyślne AUTO pozostaje bez zmian.
- Przypisania zapisane w plikach `userbouquet.*.tv.aio.json` są odczytywane po sprawdzeniu sumy SHA-256 bukietu, nazwy i referencji kanału. Po ręcznej edycji listy nieaktualne przypisania są ignorowane. Zapisane wyjątki użytkownika pozostają na dysku. Sprzeczne identyfikatory i kolizje z SAT blokują niepewne dopasowanie.

## Zmiany w 4.0.4-r1

OpenPLi 10.0. Poprawiono obsługę importu EPG po zamknięciu okna oraz odczyt czasu i opisów z pamięci EPG. Wtyczka rozpoznaje domyślne pliki kanałów EPGImport i różne zapisy identyfikatorów. Ochrona przed kolizjami z SAT obejmuje też ręcznie wybrane źródła. Instalator sprawdza stan OPKG i wersję plików. Zmiana czasu plików w pakiecie zapobiega użyciu starego kodu po aktualizacji.

W trybie **Własny URL XML/XML.GZ** można podać adres z lokalnego pliku `*.sources.xml` w `/etc/epgimport`. Jeżeli do tego adresu przypisano jeden lokalny plik mapowań, wtyczka skorzysta z niego. Gdy brakuje atrybutu `channels`, dla `operator.sources.xml` szuka `operator.channels.xml`. Pliki EPGImport pozostają bez zmian.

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

1. Na OpenPLi 10.0 wybierz pakiet IPK z [GitHub Releases](https://github.com/OliOli2013/SimpleIPTV_EPG/releases/tag/4.1.0) albo [bezpośrednio z repozytorium](https://github.com/OliOli2013/SimpleIPTV_EPG/raw/refs/heads/main/dist/enigma2-plugin-extensions-simpleiptvepg_4.1.0-r1_all.ipk) i skopiuj go do `/tmp` na tunerze.
2. W systemie z OPKG najpierw odśwież listy pakietów poleceniem `opkg update`. Po udanym odświeżeniu wykonaj `opkg install /tmp/enigma2-plugin-extensions-simpleiptvepg_4.1.0-r1_all.ipk`.
3. Uruchom ponownie GUI Enigma2. Otwórz wtyczkę, wybierz źródło i użyj zielonego przycisku **Importuj EPG**.

Na obrazie z DPKG użyj pliku DEB oraz polecenia `dpkg -i /tmp/enigma2-plugin-extensions-simpleiptvepg_4.1.0-r1_all.deb`. Wymagany jest Python 3. Przy przejściu z wersji beta 4.0.0 na odbiorniku z OPKG zainstaluj IPK ręcznie. Nie trzeba usuwać `epg.dat` ani ponownie wgrywać list. Instalator repozytorium pozostaje dostępny dla dotychczasowych użytkowników.

Brak ramówki może wynikać z braku bieżącego programu u źródła, niejednoznacznego dopasowania lub nieużytecznej referencji kanału. Wtyczka nie dostarcza list IPTV ani strumieni. Import EPG nie wymaga osobnej wtyczki EPGImport.

Po restarcie sprawdź numer **4.1.0-r1** na ekranie wtyczki. Jeśli nazwa na liście wtyczek nie zmieniła się, sprawdź `opkg status enigma2-plugin-extensions-simpleiptvepg`. W polu `Version` powinna widnieć wartość `4.1.0-r1`, a w polu `Status` wartość `install ok installed` lub `install user installed`. Przy zgłoszeniu problemu podaj wynik instalacji i wersję obrazu. Usuń z logu adresy strumieni i dane logowania.

## Picony IPTV

W otwartej wtyczce naciśnij **MENU** na pilocie i wybierz **Uzupełnij prawdziwe picony IPTV (bez atrap)**. To osobna funkcja od zielonego przycisku **Importuj EPG**. Wtyczka dodaje logotypy tam, gdzie znajdzie dopasowanie.

## Źródła i zgłoszenia

- Katalog: [iptv-org/api](https://github.com/iptv-org/api).
- Ramówki: [i.mjh.nz](https://github.com/matthuisman/i.mjh.nz), [EPG.OVH](https://epg.ovh/), [EPGShare01](https://epgshare01.online/epgshare01/), [EPG.PW](https://epg.pw/xmltv.html?lang=en) oraz dostępne skonfigurowane źródła.
- Do zgłoszenia dołącz nazwę obrazu, model tunera i opis objawu. Nie publikuj adresów strumieni, danych logowania ani kluczy.

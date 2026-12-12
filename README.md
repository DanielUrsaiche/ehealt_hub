# E-Health Hub, versiune cu backend real

Backend în Python 3 (doar biblioteca standard) cu SQLite. Nu cere nicio instalare de pachete.

## Pornire

    python3 server.py

Deschide http://127.0.0.1:8000. Pentru rețea locală: `EHUB_HOST=0.0.0.0 python3 server.py`.
Deschide două browsere (sau un browser normal și unul privat): unul ca facilitator, altul ca medic. Cazul trimis apare la medic în câteva secunde.

## Conturi demo (parola implicită: demo1234)

| Utilizator | Rol | Ce poate face |
|---|---|---|
| facilitator1, facilitator2, facilitator3 | facilitator, câte un sat | înregistrează pacienți și vede răspunsurile doar pentru satul lui |
| medic | medic Hub | vede coada, finalizează consulturi |
| admin | administrator | vede indicatori fără date clinice și jurnalul de acces |

Parola se schimbă la prima pornire (baza de date nouă) cu `EHUB_DEMO_PASSWORD=ceva python3 server.py`.

## API

| Metodă și cale | Rol | Descriere |
|---|---|---|
| POST /api/login | oricine | primește token de sesiune (8 ore) |
| GET /api/me | autentificat | utilizatorul curent |
| GET /api/cases | facilitator, medic, admin | cazuri filtrate pe rol (admin primește date redactate) |
| POST /api/cases | facilitator | creează caz, cere consimțământ, triajul se calculează pe server; `vit` acceptă și spirometrie: `fvc` (L), `fev1` (L), `pef` (L/min) |
| POST /api/cases/{id}/finalize | medic | răspunsul medicului, o singură dată per caz; poate include `reteta` (`{name, b64}`: PDF, JPG sau PNG, maxim 2 MB, tipul se stabilește după antet) |
| GET /api/audit | admin | ultimele 100 de acțiuni |
| POST /api/cases/{id}/finalize | medic | acum cere și `tri_final`: nivelul de triaj validat sau modificat de medic |
| GET /api/slots?sat= | facilitator (satul lui), medic, admin | următoarele 5 zile lucrătoare, 4 intervale pe zi |
| GET, POST /api/appts | facilitator (POST), toți (GET) | programări; dubla rezervare returnează 409 |
| GET /api/points | autentificat | puncte active și candidate, cu scor de prioritate de amplasare |
| POST /api/points/{id}/acord | medic, admin | starea parteneriatului cu autoritatea locală |
| GET /api/trend?id= | facilitator (satul lui), medic | evoluția parametrilor aceluiași pacient |
| GET /api/media/{id} | facilitator (satul lui), medic | înregistrarea stetoscopului, ecografia sau rețeta (fișier) atașată unui caz |

## Acoperirea provocării 19 (Hub & Spoke)

| Cerința | În aplicație |
|---|---|
| Teleconsultație asistată în punctul satelit | Fluxul facilitator → medic, cu coadă prioritizată. Videoul rămâne simulat. |
| Dispozitive de telemonitorizare | Spirometru (FVC, FEV1, FEV1/FVC, PEF, curbă debit-volum orientativă; un raport FEV1/FVC sub 70% ridică sugestia de triaj la prioritar), stetoscop electronic și ecograf portabil, simulate: înregistrarea WAV și imaginea sunt atașate cazului și le vede medicul. Evoluția tensiunii se vede între vizite. |
| Amplasare, programare, parteneriat local | Fila „Rețea și programări”: hartă, scor de prioritate, calendar de intervale, starea acordului cu primăria. |
| Finanțare publică și locală | Fila „Finanțare”: investiție, fonduri nerambursabile, decontare, contribuție locală, prag de echilibru. Ipotezele sunt exemple. |
| Decizia medicală aparține medicului | Triajul automat este doar o sugestie, medicul validează nivelul, iar modificările apar în jurnalul de audit. |

Datele din demo (sate, populații, istoricul pacienților) sunt fictive. `EHUB_SEED=0` pornește fără istoric de exemplu.

## Fluxul răspunsului medicului

Medicul scrie recomandările, poate încărca rețeta electronică ca fișier (PDF, JPG sau PNG) și finalizează. Facilitatorul din satul respectiv primește imediat (notificare în interfață) recomandările, trimiterea, data controlului și rețeta, pe care o descarcă din „Răspunsuri primite de la Hub”. Rețeta este vizibilă doar pentru facilitatorul satului și pentru medic, nu și pentru administrator.

## Ce este implementat

Parole cu PBKDF2 (200.000 de iterații) și sare per utilizator, token-uri stocate doar ca hash, limitare la 5 încercări de login greșite pe 5 minute, validarea tuturor câmpurilor, acces pe roluri, consimțământ obligatoriu, jurnal de audit (inclusiv accesul la înregistrări și modificarea triajului), validarea fișierelor media după tip și antet, date clinice ascunse pentru administrator, antete de securitate (CSP, nosniff). Testele: `python3 test_api.py`.

## Ce lipsește pentru producție

HTTPS (reverse proxy, de exemplu nginx sau Caddy), criptarea bazei de date la repaus, videoconsult real (WebRTC), validarea clinică a regulilor de triaj, integrarea cu dosarul electronic de sănătate, politica de retenție a datelor și evaluarea de impact GDPR. Folosește doar date fictive sau inițiale în demo.

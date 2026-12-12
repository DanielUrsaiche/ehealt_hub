#!/usr/bin/env python3
"""E-Health Hub: backend real de demonstrație (doar biblioteca standard Python, SQLite)."""
import base64, datetime, hashlib, hmac, json, os, re, secrets, sqlite3, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE = Path(__file__).parent
SATE = ['Valea Mare', 'Dealu Pietros', 'Poiana Seacă']
TRIMITERI = ['Fără trimitere', 'Specialist (teleconsult programat)', 'Unitate cu examen fizic, prioritar', 'Urgență, transfer prin 112']
CONTROALE = ['2 săptămâni', '1 lună', '3 luni']
NIVELE = ['normal', 'prioritar', 'urgent']
ACORDURI = ['neinițiat', 'în negociere', 'acord semnat']
MEDIA = {'stetoscop': ('audio/wav', b'RIFF'), 'ecograf': ('image/jpeg', b'\xff\xd8\xff')}
RETETA = {'application/pdf': b'%PDF-', 'image/jpeg': b'\xff\xd8\xff', 'image/png': b'\x89PNG\r\n\x1a\n'}
EXT = {'application/pdf': '.pdf', 'image/jpeg': '.jpg', 'image/png': '.png'}
MAX_RETETA = 2_000_000
# fvc/fev1 în litri, pef în L/min (spirometrie)
LIMITE = {'s': (40, 300), 'd': (20, 200), 'spo2': (50, 100), 'glic': (10, 900), 'temp': (30, 45),
          'fvc': (0.5, 8), 'fev1': (0.3, 7), 'pef': (50, 900)}
TTL, MAX_BODY = 8 * 3600, 64 * 1024
FAILS, LAST_READ = {}, {}


class ApiError(Exception):
    def __init__(self, code, msg):
        self.code, self.msg = code, msg


def db():
    # autocommit: nicio tranzacție nu rămâne deschisă după o cerere refuzată
    c = sqlite3.connect(os.environ.get('EHUB_DB', str(BASE / 'ehealth.db')), timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    return c


def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), 200_000).hex()


def init_db():
    c = db()
    c.executescript('''
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, pw_hash TEXT, salt TEXT, role TEXT, sat TEXT);
    CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER, exp REAL);
    CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY, nume TEXT, varsta INTEGER, sat TEXT, vul TEXT, motiv TEXT, spec TEXT,
      vit TEXT, tri TEXT, status TEXT DEFAULT 'queue', consent INTEGER, created REAL, facilitator TEXT,
      doctor TEXT, rec TEXT, ret TEXT, trimitere TEXT, ctl TEXT, finalized REAL, tri_final TEXT);
    CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts REAL, username TEXT, action TEXT, case_id INTEGER);
    CREATE TABLE IF NOT EXISTS points(id INTEGER PRIMARY KEY, sat TEXT UNIQUE, lat REAL, lng REAL, populatie INTEGER, varstnici INTEGER,
      km_cabinet INTEGER, internet INTEGER, partener TEXT, acord TEXT, activ INTEGER);
    CREATE TABLE IF NOT EXISTS appts(id INTEGER PRIMARY KEY, sat TEXT, slot TEXT, patient TEXT, motiv TEXT, spec TEXT, by_user TEXT, UNIQUE(sat, slot));
    CREATE TABLE IF NOT EXISTS media(id INTEGER PRIMARY KEY, case_id INTEGER, kind TEXT, mime TEXT, data BLOB);
    ''')
    if not c.execute('SELECT 1 FROM users').fetchone():
        pw = os.environ.get('EHUB_DEMO_PASSWORD', 'demo1234')
        for u, r, s in [('facilitator1', 'facilitator', SATE[0]), ('facilitator2', 'facilitator', SATE[1]),
                        ('facilitator3', 'facilitator', SATE[2]), ('medic', 'doctor', None), ('admin', 'admin', None)]:
            salt = secrets.token_hex(16)
            c.execute('INSERT INTO users(username,pw_hash,salt,role,sat) VALUES(?,?,?,?,?)', (u, hash_pw(pw, salt), salt, r, s))
    try:
        c.execute('ALTER TABLE cases ADD COLUMN tri_final TEXT')
    except sqlite3.OperationalError:
        pass
    if not c.execute('SELECT 1 FROM points').fetchone():  # date fictive
        for p in [('Valea Mare', 45.10, 25.30, 1800, 520, 38, 1, 'Primăria Valea Mare', 'acord semnat', 1),
                  ('Dealu Pietros', 45.30, 25.65, 950, 340, 52, 1, 'Primăria Dealu Pietros', 'în negociere', 1),
                  ('Poiana Seacă', 44.95, 25.55, 640, 210, 61, 0, 'Primăria Poiana Seacă', 'în negociere', 1),
                  ('Râpa Albă', 45.22, 25.10, 1200, 430, 45, 1, 'Primăria Râpa Albă', 'neinițiat', 0),
                  ('Cătun Izvor', 45.05, 25.80, 420, 160, 70, 0, 'Neidentificat', 'neinițiat', 0)]:
            c.execute('INSERT INTO points(sat,lat,lng,populatie,varstnici,km_cabinet,internet,partener,acord,activ) VALUES(?,?,?,?,?,?,?,?,?,?)', p)
    if os.environ.get('EHUB_SEED', '1') != '0' and not c.execute('SELECT 1 FROM cases').fetchone():  # istoric fictiv pentru grafice
        now = time.time()
        series = [('I. C.', 72, SATE[0], ['Vârstnic', 'Venit redus'], 'Control hipertensiune', 'Cardiologie',
                   [{'s': 168, 'd': 98}, {'s': 164, 'd': 96}, {'s': 158, 'd': 94}, {'s': 152, 'd': 92}, {'s': 146, 'd': 90}]),
                  ('M. D.', 58, SATE[1], [], 'Control diabet', 'Diabetologie', [{'glic': 214}, {'glic': 198}, {'glic': 186}, {'glic': 171}])]
        for nume, a, sat, vul, motiv, spec, vits in series:
            for i, v in enumerate(vits):
                t, tri = now - 14 * 86400 * (len(vits) - i), triage(v)
                c.execute('INSERT INTO cases(nume,varsta,sat,vul,motiv,spec,vit,tri,status,consent,created,facilitator,doctor,rec,ret,trimitere,ctl,finalized,tri_final) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                          (nume, a, sat, json.dumps(vul, ensure_ascii=False), motiv, spec, json.dumps(v), tri, 'done', 1, t, 'demo', 'medic',
                           'Control periodic, tratament continuat.', '', 'Fără trimitere', '1 lună', t + 600, tri))
    c.commit()
    c.close()


def audit(c, user, action, case_id=None):
    c.execute('INSERT INTO audit(ts,username,action,case_id) VALUES(?,?,?,?)', (time.time(), user, action, case_id))


def triage(v):
    """Reguli ilustrative, nevalidate clinic. Serverul este sursa de adevăr."""
    l = 0
    g = lambda k: v.get(k)
    if g('s') is not None and (g('s') >= 180 or g('d') >= 120): l = 2
    elif g('s') is not None and (g('s') >= 140 or g('d') >= 90): l = max(l, 1)
    if g('spo2') is not None: l = max(l, 2 if g('spo2') < 90 else 1 if g('spo2') < 94 else 0)
    if g('glic') is not None: l = max(l, 2 if g('glic') >= 300 else 1 if g('glic') >= 180 else 0)
    if g('temp') is not None: l = max(l, 2 if g('temp') >= 39.5 else 1 if g('temp') >= 38 else 0)
    if g('fev1') is not None and g('fvc'): l = max(l, 1 if g('fev1') / g('fvc') < 0.7 else 0)  # tipar obstructiv
    return ['normal', 'prioritar', 'urgent'][l]


def user_out(u):
    return {'username': u['username'], 'role': u['role'], 'sat': u['sat']}


def login(ip, b):
    now = time.time()
    f = [t for t in FAILS.get(ip, []) if now - t < 300]
    if len(f) >= 5:
        raise ApiError(429, 'Prea multe încercări. Reîncearcă peste câteva minute.')
    c = db()
    u = c.execute('SELECT * FROM users WHERE username=?', (str(b.get('username', '')),)).fetchone()
    ok = u and hmac.compare_digest(hash_pw(str(b.get('password', '')), u['salt']), u['pw_hash'])
    if not ok:
        FAILS[ip] = f + [now]
        audit(c, str(b.get('username', ''))[:40], 'login_esuat'); c.commit()
        raise ApiError(401, 'Utilizator sau parolă greșite.')
    tok = secrets.token_urlsafe(32)
    c.execute('INSERT INTO sessions VALUES(?,?,?)', (hashlib.sha256(tok.encode()).hexdigest(), u['id'], now + TTL))
    audit(c, u['username'], 'login'); c.commit()
    return {'token': tok, 'user': user_out(u)}


def auth(h):
    tok = (h.headers.get('Authorization') or '')[7:]
    c = db()
    r = c.execute('SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.exp>?',
                  (hashlib.sha256(tok.encode()).hexdigest(), time.time())).fetchone()
    if not r:
        raise ApiError(401, 'Sesiune invalidă sau expirată.')
    return r


def need(u, *roles):
    if u['role'] not in roles:
        raise ApiError(403, 'Nu aveți drept pentru această acțiune.')


def case_out(r, role):
    d = {k: r[k] for k in ('id', 'nume', 'varsta', 'sat', 'motiv', 'spec', 'tri', 'tri_final', 'status', 'rec', 'ret', 'ctl')}
    d.update(trim=r['trimitere'], vul=json.loads(r['vul']), vit=json.loads(r['vit']), reteta=None)
    if role == 'admin':  # administratorul vede doar date agregabile, fără date clinice
        d.update(nume='(ascuns)', vit={}, rec='', ret='')
    return d


def media_map(c):
    m = {}
    for r in c.execute('SELECT id,case_id,kind,mime FROM media'):
        m.setdefault(r['case_id'], []).append({'id': r['id'], 'kind': r['kind'], 'mime': r['mime']})
    return m


def list_cases(u):
    need(u, 'facilitator', 'doctor', 'admin')
    c = db()
    q, a = 'SELECT * FROM cases', ()
    if u['role'] == 'facilitator':
        q, a = q + ' WHERE sat=?', (u['sat'],)
    rows = c.execute(q + ' ORDER BY id DESC LIMIT 500', a).fetchall()
    if time.time() - LAST_READ.get(u['username'], 0) > 60:  # jurnalizare acces, fără zgomot din polling
        LAST_READ[u['username']] = time.time(); audit(c, u['username'], 'consultare_lista'); c.commit()
    mm = media_map(c)
    out = []
    for r in rows:
        d = case_out(r, u['role'])
        ml = [] if u['role'] == 'admin' else mm.get(r['id'], [])
        d['media'] = [m for m in ml if m['kind'] != 'reteta']
        rt = next((m for m in ml if m['kind'] == 'reteta'), None)
        if rt:
            d['reteta'] = {'id': rt['id'], 'name': r['ret'] or 'reteta', 'mime': rt['mime']}
        out.append(d)
    return {'cases': out}


def create_case(u, b):
    need(u, 'facilitator')
    if b.get('consent') is not True:
        raise ApiError(400, 'Este necesar consimțământul pacientului.')
    nume = str(b.get('nume', '')).strip()[:80]
    varsta = b.get('varsta')
    if not nume or not isinstance(varsta, int) or not 0 <= varsta <= 120:
        raise ApiError(400, 'Nume sau vârstă invalide.')
    if b.get('sat') != u['sat']:
        raise ApiError(403, 'Puteți trimite cazuri doar din punctul dumneavoastră.')
    vit = {}
    for k, (lo, hi) in LIMITE.items():
        if k in (b.get('vit') or {}):
            x = b['vit'][k]
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not lo <= x <= hi:
                raise ApiError(400, 'Valoare invalidă pentru ' + k + '.')
            vit[k] = x
    if not vit:
        raise ApiError(400, 'Este necesar cel puțin un parametru măsurat.')
    if ('fvc' in vit) != ('fev1' in vit) or ('pef' in vit and 'fvc' not in vit):
        raise ApiError(400, 'Spirometria cere FVC și FEV1 împreună.')
    if 'fvc' in vit and vit['fev1'] > vit['fvc']:
        raise ApiError(400, 'FEV1 nu poate depăși FVC.')
    vul = [str(x)[:60] for x in (b.get('vul') or [])][:6]
    media = []
    for m in (b.get('media') or [])[:2]:
        spec = MEDIA.get(m.get('kind'))
        try:
            raw = base64.b64decode(m.get('b64', ''), validate=True)
        except Exception:
            raw = b''
        if not spec or m.get('mime') != spec[0] or not raw.startswith(spec[1]) or len(raw) > 800_000:
            raise ApiError(400, 'Fișier media invalid.')
        media.append((m['kind'], spec[0], raw))
    c = db()
    cur = c.execute('INSERT INTO cases(nume,varsta,sat,vul,motiv,spec,vit,tri,consent,created,facilitator) VALUES(?,?,?,?,?,?,?,?,1,?,?)',
                    (nume, varsta, u['sat'], json.dumps(vul, ensure_ascii=False), str(b.get('motiv', ''))[:100],
                     str(b.get('spec', ''))[:100], json.dumps(vit), triage(vit), time.time(), u['username']))
    for k, mime, raw in media:
        c.execute('INSERT INTO media(case_id,kind,mime,data) VALUES(?,?,?,?)', (cur.lastrowid, k, mime, raw))
    audit(c, u['username'], 'caz_creat', cur.lastrowid)
    d = case_out(c.execute('SELECT * FROM cases WHERE id=?', (cur.lastrowid,)).fetchone(), u['role'])
    d['media'] = media_map(c).get(cur.lastrowid, [])
    return d


def parse_reteta(b):
    """Rețeta electronică: fișier PDF, JPG sau PNG (base64 în JSON). Tipul se stabilește după antet, nu după ce declară clientul."""
    r = b.get('reteta')
    if r is None:
        return None
    if not isinstance(r, dict):
        raise ApiError(400, 'Fișier de rețetă invalid.')
    try:
        raw = base64.b64decode(r.get('b64', ''), validate=True)
    except Exception:
        raw = b''
    mime = next((m for m, h in RETETA.items() if raw.startswith(h)), None)
    if not mime or len(raw) > MAX_RETETA:
        raise ApiError(400, 'Rețeta trebuie să fie un fișier PDF, JPG sau PNG de maxim 2 MB.')
    stem = os.path.splitext(re.sub(r'[^\w. \-]', '', os.path.basename(str(r.get('name', '')))).strip())[0].strip()
    return (stem[:90] or 'reteta') + EXT[mime], mime, raw


def finalize(u, cid, b):
    need(u, 'doctor')
    rec, tf = str(b.get('rec', '')).strip()[:2000], b.get('tri_final')
    if not rec or b.get('trim') not in TRIMITERI or b.get('ctl') not in CONTROALE or tf not in NIVELE:
        raise ApiError(400, 'Recomandări, trimitere, control sau nivel de triaj invalide.')
    f = parse_reteta(b)  # validat înainte de orice modificare
    c = db()
    c.execute('BEGIN IMMEDIATE')  # cazul și rețeta se salvează împreună sau deloc
    try:
        r = c.execute("SELECT tri FROM cases WHERE id=? AND status='queue'", (cid,)).fetchone()
        n = r and c.execute("UPDATE cases SET status='done',doctor=?,rec=?,ret=?,trimitere=?,ctl=?,finalized=?,tri_final=? WHERE id=? AND status='queue'",
                            (u['username'], rec, f[0] if f else '', b['trim'], b['ctl'], time.time(), tf, cid)).rowcount
        if n and f:
            c.execute('INSERT INTO media(case_id,kind,mime,data) VALUES(?,?,?,?)', (cid, 'reteta', f[1], f[2]))
        c.execute('COMMIT' if n else 'ROLLBACK')
    except BaseException:
        if c.in_transaction:
            c.execute('ROLLBACK')
        raise
    if not n:
        raise ApiError(404, 'Cazul nu există sau a fost deja finalizat.')
    audit(c, u['username'], 'caz_finalizat', cid)
    if f:
        audit(c, u['username'], 'reteta_incarcata', cid)
    if tf != r['tri']:  # medicul a modificat sugestia automată
        audit(c, u['username'], 'triaj_modificat', cid)
    return {'ok': True}


def get_media(u, mid):
    need(u, 'facilitator', 'doctor')
    c = db()
    r = c.execute('SELECT m.mime,m.data,c.sat,c.id cid FROM media m JOIN cases c ON c.id=m.case_id WHERE m.id=?', (mid,)).fetchone()
    if not r or (u['role'] == 'facilitator' and r['sat'] != u['sat']):
        raise ApiError(404, 'Negăsit.')
    audit(c, u['username'], 'media_vizualizat', r['cid'])
    return r['mime'], bytes(r['data'])


def trend(u, cid):
    need(u, 'facilitator', 'doctor')
    c = db()
    b = c.execute('SELECT nume,sat FROM cases WHERE id=?', (cid,)).fetchone()
    if not b or (u['role'] == 'facilitator' and b['sat'] != u['sat']):
        raise ApiError(404, 'Negăsit.')
    rows = c.execute('SELECT created,vit FROM cases WHERE nume=? AND sat=? ORDER BY created DESC LIMIT 12', (b['nume'], b['sat'])).fetchall()
    out = []
    for r in reversed(rows):
        v = json.loads(r['vit'])
        out.append({'ts': r['created'], 's': v.get('s'), 'd': v.get('d'), 'glic': v.get('glic')})
    audit(c, u['username'], 'evolutie_vizualizata', cid)
    return {'trend': out}


def slot_list():
    d, days = datetime.date.today(), []
    while len(days) < 5:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            days.append(d)
    return [f'{x.isoformat()} {h:02d}:00' for x in days for h in (9, 10, 11, 12)]


def get_slots(u, sat):
    if sat not in SATE or (u['role'] == 'facilitator' and sat != u['sat']):
        raise ApiError(403, 'Punct indisponibil pentru dumneavoastră.')
    taken = {r['slot'] for r in db().execute('SELECT slot FROM appts WHERE sat=?', (sat,))}
    return {'slots': [{'slot': x, 'free': x not in taken} for x in slot_list()]}


def book(u, b):
    need(u, 'facilitator')
    pat = str(b.get('patient', '')).strip()[:80]
    if b.get('sat') != u['sat'] or b.get('slot') not in slot_list() or not pat:
        raise ApiError(400, 'Interval sau pacient invalid.')
    c = db()
    try:
        c.execute('INSERT INTO appts(sat,slot,patient,motiv,spec,by_user) VALUES(?,?,?,?,?,?)',
                  (u['sat'], b['slot'], pat, str(b.get('motiv', ''))[:100], str(b.get('spec', ''))[:100], u['username']))
    except sqlite3.IntegrityError:
        raise ApiError(409, 'Intervalul a fost ocupat între timp.')
    audit(c, u['username'], 'programare_creata')
    return {'ok': True}


def list_appts(u):
    q, a = 'SELECT * FROM appts WHERE slot>=?', [datetime.date.today().isoformat()]
    if u['role'] == 'facilitator':
        q, a = q + ' AND sat=?', a + [u['sat']]
    rows = db().execute(q + ' ORDER BY slot LIMIT 200', a).fetchall()
    return {'appts': [{'id': r['id'], 'sat': r['sat'], 'slot': r['slot'], 'motiv': r['motiv'], 'spec': r['spec'],
                       'patient': '(ascuns)' if u['role'] == 'admin' else r['patient']} for r in rows]}


def score(p):
    """Prioritate de amplasare 0-100: distanța până la cabinet, ponderea vârstnicilor, populația."""
    return round(50 * min(p['km_cabinet'] / 70, 1) + 35 * min(p['varstnici'] / max(p['populatie'], 1) / 0.4, 1) + 15 * min(p['populatie'] / 2000, 1))


def list_points(u):
    rows = [dict(r) for r in db().execute('SELECT * FROM points').fetchall()]
    for p in rows:
        p['scor'] = score(p)
    return {'points': sorted(rows, key=lambda p: -p['scor'])}


def set_acord(u, pid, b):
    need(u, 'doctor', 'admin')
    if b.get('acord') not in ACORDURI:
        raise ApiError(400, 'Stare invalidă.')
    c = db()
    if not c.execute('UPDATE points SET acord=? WHERE id=?', (b['acord'], pid)).rowcount:
        raise ApiError(404, 'Negăsit.')
    audit(c, u['username'], 'acord_modificat')
    return {'ok': True}


def get_audit(u):
    need(u, 'admin')
    rows = db().execute('SELECT ts,username,action,case_id FROM audit ORDER BY id DESC LIMIT 100').fetchall()
    return {'audit': [dict(r) for r in rows]}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def out(self, code, obj=None, raw=None, ctype='application/json; charset=utf-8'):
        body = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in {'Content-Type': ctype, 'Content-Length': str(len(body)), 'Cache-Control': 'no-store',
                     'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
                     'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' blob:; media-src 'self' blob:"}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body(self, lim=MAX_BODY):
        n = int(self.headers.get('Content-Length') or 0)
        if n > lim:
            raise ApiError(413, 'Cerere prea mare.')
        try:
            b = json.loads(self.rfile.read(n) or b'{}')
        except ValueError:
            raise ApiError(400, 'JSON invalid.')
        if not isinstance(b, dict):
            raise ApiError(400, 'JSON invalid.')
        return b

    def route(self, m):
        p = urlparse(self.path).path
        if m == 'GET' and p in ('/', '/index.html'):
            return self.out(200, raw=(BASE / 'public' / 'index.html').read_bytes(), ctype='text/html; charset=utf-8')
        if not p.startswith('/api/'):
            raise ApiError(404, 'Negăsit.')
        p = p[5:]
        if m == 'POST' and p == 'login':
            return self.out(200, login(self.client_address[0], self.body()))
        u = auth(self)
        if m == 'GET' and p == 'me': return self.out(200, {'user': user_out(u)})
        if m == 'GET' and p == 'cases': return self.out(200, list_cases(u))
        if m == 'POST' and p == 'cases': return self.out(201, create_case(u, self.body(3_000_000)))
        if m == 'POST' and p.startswith('cases/') and p.endswith('/finalize') and p[6:-9].isdigit():
            return self.out(200, finalize(u, int(p[6:-9]), self.body(3_500_000)))
        if m == 'GET' and p == 'audit': return self.out(200, get_audit(u))
        q = parse_qs(urlparse(self.path).query)
        if m == 'GET' and p == 'points': return self.out(200, list_points(u))
        if m == 'POST' and p.startswith('points/') and p.endswith('/acord') and p[7:-6].isdigit():
            return self.out(200, set_acord(u, int(p[7:-6]), self.body()))
        if m == 'GET' and p == 'slots': return self.out(200, get_slots(u, (q.get('sat') or [''])[0]))
        if m == 'GET' and p == 'appts': return self.out(200, list_appts(u))
        if m == 'POST' and p == 'appts': return self.out(200, book(u, self.body()))
        if m == 'GET' and p == 'trend' and (q.get('id') or [''])[0].isdigit(): return self.out(200, trend(u, int(q['id'][0])))
        if m == 'GET' and p.startswith('media/') and p[6:].isdigit():
            mime, data = get_media(u, int(p[6:]))
            return self.out(200, raw=data, ctype=mime)
        raise ApiError(404, 'Negăsit.')

    def handle_any(self, m):
        try:
            self.route(m)
        except ApiError as e:
            self.out(e.code, {'error': e.msg})
        except Exception as e:  # nu expunem detalii interne
            print('Eroare internă:', repr(e))
            self.out(500, {'error': 'Eroare internă.'})

    def do_GET(self): self.handle_any('GET')
    def do_POST(self): self.handle_any('POST')


def make_server(host='127.0.0.1', port=8000):
    init_db()
    return ThreadingHTTPServer((host, port), H)


if __name__ == '__main__':
    host, port = os.environ.get('EHUB_HOST', '127.0.0.1'), int(os.environ.get('EHUB_PORT', '8000'))
    print(f'E-Health Hub rulează pe http://{host}:{port}  (conturi demo: facilitator1..3, medic, admin)')
    make_server(host, port).serve_forever()

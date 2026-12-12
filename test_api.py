"""Test de fum pentru API: rulează cu `python3 test_api.py` (folosește o bază de date temporară)."""
import json, os, tempfile, threading, urllib.request, urllib.error
os.environ['EHUB_SEED'] = '0'
os.environ['EHUB_DB'] = os.path.join(tempfile.mkdtemp(), 't.db')
import server

srv = server.make_server('127.0.0.1', 0)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()


def call(method, path, body=None, tok=None):
    req = urllib.request.Request(f'http://127.0.0.1:{PORT}/api/{path}', method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + tok} if tok else {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def tok(u):
    return call('POST', 'login', {'username': u, 'password': 'demo1234'})[1]['token']


f1, f2, med, adm = tok('facilitator1'), tok('facilitator2'), tok('medic'), tok('admin')
case = {'nume': 'T. T.', 'varsta': 70, 'sat': 'Valea Mare', 'vul': ['Vârstnic'], 'motiv': 'Control hipertensiune',
        'spec': 'Cardiologie', 'vit': {'s': 190, 'd': 100, 'spo2': 97}, 'consent': True}

assert call('GET', 'cases')[0] == 401, 'fără token trebuie refuzat'
assert call('POST', 'cases', {**case, 'consent': False}, f1)[0] == 400, 'fără consimțământ'
assert call('POST', 'cases', case, f2)[0] == 403, 'alt sat'
assert call('POST', 'cases', case, med)[0] == 403, 'medicul nu creează cazuri'
assert call('POST', 'cases', {**case, 'vit': {'s': 9999, 'd': 80}}, f1)[0] == 400, 'valoare absurdă'
c, made = call('POST', 'cases', case, f1)
assert c == 201 and made['tri'] == 'urgent', 'triajul se calculează pe server'
assert len(call('GET', 'cases', tok=f1)[1]['cases']) == 1
assert call('GET', 'cases', tok=f2)[1]['cases'] == [], 'facilitatorul altui sat nu vede cazul'
assert call('GET', 'cases', tok=med)[1]['cases'][0]['nume'] == 'T. T.'
a = call('GET', 'cases', tok=adm)[1]['cases'][0]
assert a['nume'] == '(ascuns)' and a['vit'] == {}, 'administratorul nu vede date clinice'
ok = {'rec': 'Control urgent.', 'trim': 'Urgență, transfer prin 112', 'ctl': '2 săptămâni', 'tri_final': 'urgent'}
assert call('POST', f"cases/{made['id']}/finalize", ok, f1)[0] == 403
assert call('POST', f"cases/{made['id']}/finalize", ok, med)[0] == 200
assert call('POST', f"cases/{made['id']}/finalize", ok, med)[0] == 404, 'nu se finalizează de două ori'
assert call('GET', 'cases', tok=f1)[1]['cases'][0]['status'] == 'done'
acts = [x['action'] for x in call('GET', 'audit', tok=adm)[1]['audit']]
assert 'caz_creat' in acts and 'caz_finalizat' in acts, 'jurnal de audit'
assert call('GET', 'audit', tok=med)[0] == 403
# triaj validat de medic
_, k2 = call('POST', 'cases', {**case, 'nume': 'V. V.', 'vit': {'s': 120, 'd': 80}}, f1)
assert call('POST', f"cases/{k2['id']}/finalize", {**ok, 'tri_final': 'x'}, med)[0] == 400
assert call('POST', f"cases/{k2['id']}/finalize", {**ok, 'tri_final': 'prioritar'}, med)[0] == 200
assert 'triaj_modificat' in [x['action'] for x in call('GET', 'audit', tok=adm)[1]['audit']]
# programare
s0 = call('GET', 'slots?sat=Valea%20Mare', tok=f1)[1]['slots'][0]['slot']
bk = {'sat': 'Valea Mare', 'slot': s0, 'patient': 'A. B.', 'motiv': 'x', 'spec': 'y'}
assert call('POST', 'appts', bk, f1)[0] == 200
assert call('POST', 'appts', bk, f1)[0] == 409, 'dublă programare'
assert call('POST', 'appts', {**bk, 'sat': 'Dealu Pietros'}, f1)[0] == 400
assert call('GET', 'slots?sat=Dealu%20Pietros', tok=f1)[0] == 403
assert call('GET', 'appts', tok=adm)[1]['appts'][0]['patient'] == '(ascuns)'
# puncte și parteneriat
pts = call('GET', 'points', tok=f1)[1]['points']
assert len(pts) == 5 and pts[0]['scor'] >= pts[-1]['scor']
assert call('POST', f"points/{pts[0]['id']}/acord", {'acord': 'acord semnat'}, f1)[0] == 403
assert call('POST', f"points/{pts[0]['id']}/acord", {'acord': 'acord semnat'}, med)[0] == 200
# telemonitorizare
import base64
w = base64.b64encode(b'RIFF' + b'\0' * 100).decode()
mc = {**case, 'nume': 'W. W.', 'media': [{'kind': 'stetoscop', 'mime': 'audio/wav', 'b64': w}]}
code, made2 = call('POST', 'cases', mc, f1)
assert code == 201 and len(made2['media']) == 1
bad = {**mc, 'media': [{'kind': 'stetoscop', 'mime': 'audio/wav', 'b64': base64.b64encode(b'nope').decode()}]}
assert call('POST', 'cases', bad, f1)[0] == 400, 'fișier cu antet greșit'
mid = made2['media'][0]['id']
assert call('GET', f'media/{mid}', tok=adm)[0] == 403 and call('GET', f'media/{mid}', tok=f2)[0] == 404
assert call('GET', f"trend?id={made['id']}", tok=med)[0] == 200 and call('GET', f"trend?id={made['id']}", tok=adm)[0] == 403
# spirometrie
sp = {**case, 'nume': 'S. S.', 'vit': {'fvc': 3.5, 'fev1': 1.9, 'pef': 280}}
code, sp1 = call('POST', 'cases', sp, f1)
assert code == 201 and sp1['tri'] == 'prioritar' and sp1['vit']['fev1'] == 1.9, 'tipar obstructiv -> prioritar'
assert call('POST', 'cases', {**sp, 'vit': {'fvc': 3.0, 'fev1': 3.5}}, f1)[0] == 400, 'FEV1 > FVC'
assert call('POST', 'cases', {**sp, 'vit': {'fvc': 3.0}}, f1)[0] == 400, 'FVC fără FEV1'
assert call('POST', 'cases', {**sp, 'vit': {'fvc': 99, 'fev1': 2}}, f1)[0] == 400, 'valoare absurdă'
_, sp2 = call('POST', 'cases', {**sp, 'nume': 'N. N.', 'vit': {'fvc': 4.2, 'fev1': 3.4, 'pef': 500}}, f1)
assert sp2['tri'] == 'normal'
# rețetă electronică: fișier încărcat de medic, descărcat de facilitator
pdf = base64.b64encode(b'%PDF-1.4 reteta de test').decode()
rz = {**ok, 'tri_final': 'prioritar', 'reteta': {'name': 'C:\\\\x\\..\\reteta<1>.txt', 'b64': pdf}}
assert call('POST', f"cases/{sp1['id']}/finalize", {**rz, 'reteta': {'name': 'r.pdf', 'b64': base64.b64encode(b'nu e pdf').decode()}}, med)[0] == 400, 'fișier invalid'
assert call('POST', f"cases/{sp1['id']}/finalize", {**rz, 'reteta': {'name': 'r.pdf', 'b64': base64.b64encode(b'%PDF-' + b'0' * 2_000_001).decode()}}, med)[0] == 400, 'prea mare'
assert [c for c in call('GET', 'cases', tok=med)[1]['cases'] if c['id'] == sp1['id']][0]['status'] == 'queue', 'cazul rămâne în coadă după fișier invalid'
assert call('POST', f"cases/{sp1['id']}/finalize", rz, f1)[0] == 403
assert call('POST', f"cases/{sp1['id']}/finalize", rz, med)[0] == 200
fc = [c for c in call('GET', 'cases', tok=f1)[1]['cases'] if c['id'] == sp1['id']][0]
assert fc['rec'] == ok['rec'] and fc['reteta']['mime'] == 'application/pdf' and fc['reteta']['name'].endswith('.pdf'), 'facilitatorul primește recomandările și rețeta'
assert '/' not in fc['reteta']['name'] and '\\' not in fc['reteta']['name'] and '<' not in fc['reteta']['name'], 'nume de fișier curățat'
assert all(m['kind'] != 'reteta' for m in fc['media'])
rid = fc['reteta']['id']
assert call('GET', f'media/{rid}', tok=f2)[0] == 404, 'alt sat nu vede rețeta'
assert call('GET', f'media/{rid}', tok=adm)[0] == 403, 'administratorul nu vede rețeta'
req = urllib.request.Request(f'http://127.0.0.1:{PORT}/api/media/{rid}', headers={'Authorization': 'Bearer ' + f1})
with urllib.request.urlopen(req) as r:
    assert r.headers['Content-Type'] == 'application/pdf' and r.read().startswith(b'%PDF-')
a2 = call('GET', 'cases', tok=adm)[1]['cases']
assert all(c['reteta'] is None for c in a2), 'rețeta nu apare la administrator'
assert 'reteta_incarcata' in [x['action'] for x in call('GET', 'audit', tok=adm)[1]['audit']]
# finalizare fără rețetă rămâne posibilă
assert call('POST', f"cases/{sp2['id']}/finalize", ok, med)[0] == 200
assert [c for c in call('GET', 'cases', tok=f1)[1]['cases'] if c['id'] == sp2['id']][0]['reteta'] is None
for _ in range(5):
    call('POST', 'login', {'username': 'medic', 'password': 'x'})
assert call('POST', 'login', {'username': 'medic', 'password': 'demo1234'})[0] == 429, 'limitare încercări'
print('Toate testele au trecut.')

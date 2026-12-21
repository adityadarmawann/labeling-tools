"""Training di server yang penariknya mati harus bisa disambung, bukan hilang.

LATAR BELAKANG. Backend "server" menjalankan training di GPU mesin lain
(clvision). Yang ada di ANNOTATE cuma PENARIK: subproses lokal yang menyalin
results.csv dan bobot dari sana tiap 20 detik.

MASALAHNYA penarik itu bisa mati tanpa trainingnya ikut mati: mesin ini
dimulai ulang, prosesnya terbunuh, atau jaringan putus lebih dari sepuluh
menit (poller menyerah setelah 30 kali gagal, dan memang SENGAJA tidak
menyentuh folder remote karena training di sana bisa masih berjalan).

Begitu penarik mati, status() melihat pid yang sudah tak ada lalu menandai
runnya "hilang" -- padahal GPU di sebelah sana masih melatih, dan lokasinya
sudah tercatat rapi di `remote_run`. Sebelum ini tak ada yang membaca catatan
itu: hasilnya hanya bisa diambil manual lewat SSH.

SOLUSI: /api/latih/sambung-server menempel kembali ke run itu. Ia tidak
melatih apa pun, cuma mulai mendengarkan lagi.
"""
from __future__ import annotations

import json
import pathlib
from types import SimpleNamespace

from app.services import latih, latih_server

JS = (pathlib.Path(__file__).resolve().parents[1]
      / "app" / "static" / "latih.js").read_text()


# ---------------------------------------------------- di mana run remote-nya

def test_run_baru_dapat_folder_baru():
    st = SimpleNamespace(remote_ssh="clv@host")
    host, rroot, run_id = latih_server.lokasi_remote({}, st, "~/t", 7, False)
    assert host == "clv@host"
    assert rroot.startswith("~/t/L7-") and run_id.startswith("L7-")


def test_sambung_memakai_host_DARI_CATATAN_bukan_setelan():
    """Setelan bisa sudah menunjuk mesin lain sementara training yang dicari
    ada di mesin yang lama. Menempel ke host yang salah berarti menempel ke
    folder yang tidak ada."""
    st = SimpleNamespace(remote_ssh="baru@mesin-lain")
    rek = {"remote_run": {"host": "lama@clvision", "dir": "~/t/L7-abc123",
                          "run_id": "L7-abc123"}}
    assert latih_server.lokasi_remote(rek, st, "~/t", 7, True) == \
        ("lama@clvision", "~/t/L7-abc123", "L7-abc123")


def test_sambung_tanpa_catatan_ditolak_dengan_alasan():
    st = SimpleNamespace(remote_ssh="clv@host")
    try:
        latih_server.lokasi_remote({}, st, "~/t", 7, True)
    except RuntimeError as e:
        assert "tak menyebut lokasi" in str(e)
    else:
        raise AssertionError("menyambung ke ketiadaan seharusnya ditolak")


def test_mode_sambung_dibaca_dari_argumen():
    src = (pathlib.Path(__file__).resolve().parents[1]
           / "app" / "services" / "latih_server.py").read_text()
    assert 'sambung = "--sambung" in sys.argv[3:]' in src
    # dan jalankan() meneruskannya
    lat = (pathlib.Path(__file__).resolve().parents[1]
           / "app" / "services" / "latih.py").read_text()
    assert 'perintah.append("--sambung")' in lat


def test_persiapan_dilewati_saat_menyambung():
    """Mengirim ulang dataset puluhan ribu gambar ke run yang SEDANG dipakai
    bukan cuma pemborosan: ia menimpa data yang sedang dibaca."""
    src = (pathlib.Path(__file__).resolve().parents[1]
           / "app" / "services" / "latih_server.py").read_text()
    # `if not sambung:` muncul dua kali; yang dijaga di sini penjaga blok
    # PERSIAPAN, bukan cabang di lokasi_remote. Blok diambil dengan membaca
    # indentasinya, bukan sekian ratus karakter sesudahnya: panjangnya berubah
    # tiap kali isinya disunting, dan uji yang memotong sembarang akan lulus
    # atau gagal karena alasan yang salah.
    baris = src.splitlines()
    i = next(n for n, b in enumerate(baris)
             if b.strip() == "if not sambung:" and "Praperiksa" in
             "\n".join(baris[n:n + 3]))
    dalam = len(baris[i]) - len(baris[i].lstrip())
    blok = []
    for b in baris[i + 1:]:
        if b.strip() and (len(b) - len(b.lstrip())) <= dalam:
            break
        blok.append(b)
    teks = "\n".join(blok)
    assert "Praperiksa koneksi" in teks
    assert "jalan.sh" in teks, "peluncuran remote ikut harus dilewati"
    assert "_rsync(" in teks, "pengiriman dataset ikut harus dilewati"


def test_waktu_mulai_tak_direset_saat_menyambung():
    """Kalau direset, "Terpakai" menghitung dari saat disambung, bukan dari
    saat trainingnya mulai -- dan angka itu dipakai menaksir sisa waktu."""
    src = (pathlib.Path(__file__).resolve().parents[1]
           / "app" / "services" / "latih_server.py").read_text()
    assert 'awal = {} if sambung else {"mulai_pada": _sekarang()}' in src


# --------------------------------------------------------------------- rute

def _rek(d, nomor, **nilai):
    p = d / ".latih"
    p.mkdir(parents=True, exist_ok=True)
    isi = {"nomor": nomor, "versi": 1, "nama": f"L{nomor}", "oleh": "paul"}
    isi.update(nilai)
    (p / f"L{nomor}.json").write_text(json.dumps(isi))


def test_rute_menolak_backend_lain(lingkungan, klien):
    from conftest import PW_PAUL, masuk
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "sv1"
    d.mkdir(parents=True, exist_ok=True)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    _rek(d, 1, backend="kaggle", keadaan="hilang")
    r = klien.post("/api/latih/sambung-server?nomor=1").json()
    assert r["ok"] is False and "server" in r["error"]


def test_rute_menolak_yang_penariknya_masih_hidup(lingkungan, klien,
                                                  monkeypatch):
    """Penarik kedua untuk run yang sama membuat dua proses menyalin ke
    folder yang sama.

    `hidup()` dipalsukan, bukan dipakai apa adanya: ia memeriksa cmdline
    /proc untuk memastikan pid itu memang subproses training, jadi pid pytest
    sendiri justru dijawab TIDAK hidup -- benar untuk aplikasinya, tetapi
    membuat premis ujinya tak terbentuk.
    """
    from conftest import PW_PAUL, masuk
    from app.services import latih as svc
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "sv2"
    d.mkdir(parents=True, exist_ok=True)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    _rek(d, 1, backend="server", keadaan="jalan", pid=4242,
         remote_run={"host": "a@b", "dir": "~/t/L1-x", "run_id": "L1-x"})
    monkeypatch.setattr(svc, "hidup", lambda pid: True)
    diluncurkan = []
    monkeypatch.setattr(svc, "jalankan",
                        lambda *a, **k: diluncurkan.append(a) or {})
    r = klien.post("/api/latih/sambung-server?nomor=1").json()
    assert r["ok"] is False and "masih berjalan" in r["error"]
    assert not diluncurkan, "penarik kedua tetap diluncurkan"


def test_run_jalan_yang_penariknya_sudah_mati_boleh_disambung(lingkungan,
                                                              klien,
                                                              monkeypatch):
    """Inilah bentuk kejadiannya: catatan masih tertulis "jalan" karena
    penariknya mati tanpa sempat menulis apa pun."""
    from conftest import PW_PAUL, masuk
    from app.services import latih as svc
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "sv5"
    d.mkdir(parents=True, exist_ok=True)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    _rek(d, 1, backend="server", keadaan="jalan", pid=999999999,
         remote_run={"host": "a@b", "dir": "~/t/L1-x", "run_id": "L1-x"})
    monkeypatch.setattr(svc, "hidup", lambda pid: False)
    dicatat = {}
    monkeypatch.setattr(svc, "jalankan",
                        lambda ds, n, sambung=False: dicatat.update(
                            {"sambung": sambung}) or {})
    r = klien.post("/api/latih/sambung-server?nomor=1").json()
    assert r["ok"] is True, r
    assert dicatat == {"sambung": True}


def test_rute_menolak_tanpa_lokasi_remote(lingkungan, klien):
    from conftest import PW_PAUL, masuk
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "sv3"
    d.mkdir(parents=True, exist_ok=True)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    _rek(d, 1, backend="server", keadaan="hilang")
    r = klien.post("/api/latih/sambung-server?nomor=1").json()
    assert r["ok"] is False and "lokasi run" in r["error"]


def test_rute_meluncurkan_penarik_dalam_mode_sambung(lingkungan, klien,
                                                     monkeypatch):
    from conftest import PW_PAUL, masuk
    from app.services import latih as svc
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / "sv4"
    d.mkdir(parents=True, exist_ok=True)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    _rek(d, 1, backend="server", keadaan="hilang", pid=999999999,
         remote_run={"host": "clv@h", "dir": "~/t/L1-abc", "run_id": "L1-abc"})

    dicatat = {}
    monkeypatch.setattr(svc, "jalankan",
                        lambda ds, n, sambung=False: dicatat.update(
                            {"n": n, "sambung": sambung}) or {})
    r = klien.post("/api/latih/sambung-server?nomor=1").json()
    assert r["ok"] is True, r
    assert dicatat == {"n": 1, "sambung": True}


# ------------------------------------------------------------------ sisi UI

def test_tombol_hanya_untuk_run_server_yang_berhenti_dan_punya_lokasi():
    i = JS.index("function bisaSambungServer(")
    blok = JS[i:i + 400]
    assert "t.backend !== 'server'" in blok
    assert "['antre', 'jalan'].includes(t.keadaan)" in blok
    assert "rr.dir && rr.host" in blok


def test_tombolnya_dipasang_di_kartu():
    assert "data-sambungserver=" in JS
    assert "/api/latih/sambung-server?nomor=" in JS

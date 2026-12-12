"""
Verifikasi keluaran: satu pembuatan versi SUNGGUHAN sampai berkasnya ada.

Uji lain di tests/test_versi_serentak_satu_nomor.py menjaga penjaganya. Yang
ini menjawab pertanyaan yang berbeda dan lebih penting: apakah versi yang
dibangun sekarang BENAR-BENAR menghasilkan berkas yang bisa dilatih, lengkap
dan konsisten.

Diperiksa yang persis gagal pada v1 coca-cola:
  - data.yaml ada dan terbaca (tanpa ini /api/latih/bahan tidak menandai siap)
  - jumlah gambar = jumlah label di SETIAP split (v1: 37.749 vs 37.771)
  - jumlah berkas di disk = angka yang dicatat di v1.json (v1: 38.475 vs 327.882)
  - panel detail punya contoh gambar (v1: kosong)
  - halaman Hasil dan thumbnailnya melayani berkas versi itu

Dijalankan dengan resep yang SAMA dengan yang dipakai di coca-cola v1, pada
salinan sebagian gambarnya kalau projek itu ada di mesin ini -- supaya yang
diuji isi sungguhan (frame video + varian rotasi/zoom), bukan kotak sintetis.
"""
import json
import shutil
import time
from pathlib import Path

import pytest

from app.services import buatversi
from tests.test_versi_buat import PW_PAUL, masuk

PROD = Path("/home/paul/computer-vision/datasets/_unggahan/darma/coca-cola")

# Delapan kelas yang DIPERTAHANKAN resep v1 (dari v1.json "hasil.per_kelas").
# Sisanya, 46 kelas termasuk semua logo_*, dibuang langkah Kelas. Itu penting
# bagi ujinya: tanpa pembuangan itu, penjaga "tolak campuran" menolak format
# poligon karena logo didominasi kotak -- jadi resep yang tidak menyertakan
# langkah Kelas sama sekali bukan resep yang dipakai di coca-cola.
KELAS_DIPAKAI = ["pet_ades", "pet_coca-cola", "pet_sprite", "pet_powerade",
                 "pet_minute-maid", "pet_fanta", "pet_frestea", "pet_nutriboost"]

# Resep v1 coca-cola, dibaca dari v1.json pada 12 Desember 2026. Ditulis di
# sini apa adanya supaya ujinya tidak bergantung pada berkas projek yang bisa
# dihapus -- termasuk latar_bawaan yang memang TIDAK ada di resep aslinya.
RESEP_V1 = {
    "aug": {"hue_sat": {"aktif": True}, "blackbody": {"aktif": True},
            "iluminan": {"aktif": True}, "color_jitter": {"aktif": True},
            "grayscale": {"aktif": True}, "saturasi": {"aktif": True},
            "flip_h": {"aktif": True}, "flip_v": {"aktif": True}},
    "fase": {"crop_zoom": {"aktif": True}, "balans_skala": {"aktif": True},
             "balans_kelas": {"aktif": True}, "porsi_negatif": {"aktif": True}},
    "volume": {"per_gambar": 1, "aug_negatif": False},
    "warna": {"mode": "warna"},
    "format": "poligon",
}


def _ruang_paul(klien) -> Path:
    from tests.test_versi_buat import _ruang
    return _ruang(klien)


def _salin_contoh(tujuan: Path, n: int) -> int:
    """Salin n pasang gambar+json dari coca-cola, campur jenis namanya."""
    tujuan.mkdir(parents=True, exist_ok=True)
    nama = sorted(p.stem for p in PROD.glob("*.jpg"))
    # Ambil merata dari seluruh daftar supaya kena frame video (VID-*), varian
    # rotasi (_rm10/_rp20), dan varian zoom (_z30b) sekaligus.
    langkah = max(1, len(nama) // n)
    dipakai = 0
    for s in nama[::langkah][:n]:
        j = PROD / f"{s}.json"
        g = PROD / f"{s}.jpg"
        if not (j.exists() and g.exists()):
            continue
        shutil.copy2(g, tujuan / g.name)
        d = json.loads(j.read_text())
        d["imagePath"] = g.name
        d["imageData"] = None
        (tujuan / j.name).write_text(json.dumps(d))
        dipakai += 1
    return dipakai


# Satu kelas DIGANTI NAMA, bukan hanya dibuang: langkah Kelas juga mengganti
# nama, dan penggantian nama yang diam-diam tidak terpakai akan menghasilkan
# data.yaml yang namanya tidak cocok dengan yang dipilih orang.
RENAME_DARI, RENAME_JADI = "pet_fanta", "fanta-pet"


def _resep(klien):
    """RESEP_V1 ditambah langkah Kelas yang dibangun dari urutan kelas projek
    SALINAN ini. Indeksnya tidak boleh dijiplak dari v1.json: urutan kelas
    tergantung isi projeknya, dan salinan sebagian punya urutan sendiri.

    Mengembalikan (resep, daftar_kelas, nama_dibuang).
    """
    # daftar_kelas berasal dari perkiraan, rute yang sama dengan yang mengisi
    # panel "Kelas" di wizard. Indeksnya itu pula yang dibaca _pra_ubah_kelas.
    sm = klien.post("/api/versi/estimasi?split=80,10,10",
                    json={"resep": json.loads(json.dumps(RESEP_V1))}).json()
    daftar = sm.get("daftar_kelas")
    assert daftar, sm
    buang = {k["nama"] for k in daftar if k["nama"] not in KELAS_DIPAKAI}
    peta = {str(k["i"]): None for k in daftar if k["nama"] in buang}
    nama = {str(k["i"]): RENAME_JADI
            for k in daftar if k["nama"] == RENAME_DARI}
    r = json.loads(json.dumps(RESEP_V1))
    r["pra"] = {"ubah_kelas": {"aktif": True, "peta": peta, "nama": nama}}
    return r, daftar, buang


def _sidik(d: Path) -> dict[str, bytes]:
    """Isi SELURUH berkas labelme projek sumber, untuk dibandingkan sesudahnya."""
    import hashlib
    return {p.name: hashlib.sha256(p.read_bytes()).digest()
            for p in sorted(d.glob("*.json"))}


def _tunggu(akun: str, batas: float = 1800.0) -> dict:
    t0 = time.time()
    while time.time() - t0 < batas:
        k = buatversi.kemajuan(akun)
        if k.get("selesai") or k.get("galat") or k.get("batal"):
            return k
        time.sleep(0.5)
    return {"galat": f"tidak selesai dalam {batas} detik"}


def _nama_kelas(yaml_teks: str) -> list[str]:
    for baris in yaml_teks.splitlines():
        if baris.startswith("names:"):
            isi = baris.split(":", 1)[1].strip().strip("[]")
            return [x.strip().strip("'\"") for x in isi.split(",") if x.strip()]
    return []


@pytest.mark.skipif(not PROD.is_dir(), reason="projek coca-cola tak ada di mesin ini")
def test_versi_coca_cola_keluarannya_lengkap(klien, lingkungan):
    masuk(klien, "paul", PW_PAUL)
    d = _ruang_paul(klien) / "verifikasi-cc"
    n_sumber = _salin_contoh(d, 300)
    assert n_sumber >= 200, f"cuma {n_sumber} pasang gambar+json yang tersalin"
    klien.post(f"/setsrc?path={d}")

    buatversi.bersihkan_maju("paul")
    resep, daftar, dibuang = _resep(klien)
    assert RENAME_DARI in {k["nama"] for k in daftar}, "kelas untuk diuji rename tak ada"
    assert dibuang, "tak ada kelas yang dibuang, management kelas tak teruji"
    sebelum = _sidik(d)
    r = klien.post("/api/versi/mulai?split=80,10,10&catatan=verifikasi",
                   json={"resep": resep}).json()
    assert r["ok"], r
    nomor = r["nomor"]
    k = _tunggu("paul")
    assert k.get("selesai"), k

    dv = buatversi.dir_versi(d, nomor)

    # 1. data.yaml: inilah yang hilang di v1, dan satu-satunya yang dipakai
    #    /api/latih/bahan untuk menandai sebuah versi siap dilatih.
    yml = dv / "data.yaml"
    assert yml.exists() and yml.stat().st_size > 0
    kelas = _nama_kelas(yml.read_text())
    assert kelas, yml.read_text()[:300]
    assert (dv / "MANIFES.json").exists()

    # 2. Tiap gambar punya labelnya, tiap label punya gambarnya. Selisih 22
    #    berkas di v1 adalah sisa penghapusan di tengah penulisan.
    total = 0
    for s in ("train", "valid", "test"):
        gbr = {p.stem for p in (dv / s / "images").glob("*.jpg")}
        lab = {p.stem for p in (dv / s / "labels").glob("*.txt")}
        assert gbr == lab, (
            f"{s}: {len(gbr)} gambar vs {len(lab)} label, "
            f"gambar tanpa label {sorted(gbr - lab)[:5]}, "
            f"label tanpa gambar {sorted(lab - gbr)[:5]}")
        total += len(gbr)
    assert total > n_sumber, "tak satu pun hasil augmentasi tertulis"

    # 3. Angka yang dilaporkan = berkas yang benar-benar ada. v1 mencatat
    #    327.882 sementara di disk cuma 38.475, jadi UI menjanjikan dataset
    #    yang tidak ada.
    v = json.loads((d / ".versi" / f"v{nomor}.json").read_text())
    assert v["hasil"]["n"] == total, (v["hasil"]["n"], total)
    assert sum(v["hasil"]["jumlah"].values()) == total

    # 4. Indeks kelas di label tak boleh melebihi daftar nama di data.yaml.
    for p in list((dv / "train" / "labels").glob("*.txt"))[:400]:
        for baris in p.read_text().splitlines():
            if baris.strip():
                i = int(baris.split()[0])
                assert 0 <= i < len(kelas), f"{p.name}: kelas {i} dari {len(kelas)}"

    # 5. Panel detail: contoh gambar hasil, yang di v1 kosong.
    isi = buatversi.isi_versi(d, nomor)
    assert not isi.get("rusak"), isi
    assert isi["contoh"], "panel detail tak punya contoh gambar"
    assert sum(isi["jumlah"].values()) == total

    bahan = klien.get("/api/latih/bahan").json()
    vv = [x for x in bahan["versi"] if x["nomor"] == nomor][0]
    assert vv["siap"] is True and vv["alasan"] == ""

    # 6. Halaman Hasil + thumbnailnya melayani berkas versi itu.
    h = klien.get(f"/versi/hasil?nomor={nomor}&per=60")
    assert h.status_code == 200 and 'id="vh-grid"' in h.text
    g = klien.get(f"/versi/gambar?nomor={nomor}"
                  f"&nama={isi['contoh'][0]}&s=200")
    assert g.status_code == 200 and len(g.content) > 500

    # 7. MANAGEMENT KELAS. Yang dibuang hilang dari daftar kelas versi, yang
    #    diganti nama muncul dengan nama BARUNYA, dan tak ada satu pun nama
    #    lama yang bocor ikut.
    assert RENAME_JADI in kelas, kelas
    assert RENAME_DARI not in kelas, kelas
    assert not (set(kelas) & dibuang), sorted(set(kelas) & dibuang)
    diharapkan = {k for k in KELAS_DIPAKAI if k != RENAME_DARI} | {RENAME_JADI}
    assert set(kelas) <= diharapkan, sorted(set(kelas) - diharapkan)
    assert v["hasil"]["per_kelas"].get(RENAME_JADI, 0) > 0, v["hasil"]["per_kelas"]

    # 8. Yang dihapus adalah LABELNYA, bukan gambarnya. Gambar sumber yang
    #    seluruh objeknya dibuang harus tetap ada di versi, dengan label
    #    kosong: itu sampel negatif, bukan gambar yang hilang.
    hanya_dibuang = []
    for jp in sorted(d.glob("*.json")):
        lab = {sh.get("label") for sh in json.loads(jp.read_text()).get("shapes") or []}
        if lab and lab <= dibuang:
            hanya_dibuang.append(jp.stem)
    assert hanya_dibuang, "tak ada gambar yang semua objeknya dibuang"
    stem_keluar = {p.stem for s in ("train", "valid", "test")
                   for p in (dv / s / "images").glob("*.jpg")}
    hilang = [n for n in hanya_dibuang if not any(
        t == n or t.startswith(n + "_") for t in stem_keluar)]
    assert not hilang, f"{len(hilang)} gambar ikut terhapus: {hilang[:5]}"
    kosong = 0
    for s in ("train", "valid", "test"):
        for p in (dv / s / "labels").glob("*.txt"):
            if not p.read_text().strip():
                kosong += 1
    assert kosong, "tak ada label kosong, gambar negatif ikut terbuang"

    # 9. Projek SUMBER tidak disentuh. Pembuangan kelas terjadi di versinya,
    #    jadi anotasi aslinya harus utuh byte per byte.
    assert _sidik(d) == sebelum, "berkas labelme projek sumber berubah"

    print(f"\nVERIFIKASI: v{nomor} dari {n_sumber} gambar sumber -> {total} "
          f"berkas, {len(kelas)} kelas {kelas}, split {v['hasil']['jumlah']}, "
          f"{len(dibuang)} kelas dibuang, {kosong} label kosong (negatif)")


@pytest.mark.skipif(not PROD.is_dir(), reason="projek coca-cola tak ada di mesin ini")
def test_enam_klik_menghasilkan_satu_versi_utuh(klien, lingkungan):
    """Enam klik berurutan: satu diterima, lima ditolak, hasilnya tetap utuh.

    Inilah bentuk kejadian aslinya. Yang diperiksa bukan cuma penolakannya,
    tapi bahwa versi yang jadi tetap lengkap sesudahnya.
    """
    masuk(klien, "paul", PW_PAUL)
    d = _ruang_paul(klien) / "verifikasi-klik"
    assert _salin_contoh(d, 60) >= 40
    klien.post(f"/setsrc?path={d}")
    buatversi.bersihkan_maju("paul")
    resep, _daftar, _buang = _resep(klien)

    jawab = [klien.post("/api/versi/mulai?split=80,10,10",
                        json={"resep": resep}).json() for _ in range(6)]
    diterima = [j for j in jawab if j.get("ok")]
    ditolak = [j for j in jawab if not j.get("ok")]
    assert len(diterima) == 1, [j.get("error") for j in jawab]
    assert len(ditolak) == 5
    assert all("berjalan" in j["error"] for j in ditolak), ditolak

    nomor = diterima[0]["nomor"]
    assert nomor == 1, "klik pertama harus dapat v1"
    k = _tunggu("paul")
    assert k.get("selesai"), k

    dv = buatversi.dir_versi(d, nomor)
    assert (dv / "data.yaml").exists()
    for s in ("train", "valid", "test"):
        gbr = {p.stem for p in (dv / s / "images").glob("*.jpg")}
        lab = {p.stem for p in (dv / s / "labels").glob("*.txt")}
        assert gbr == lab, s
    # Tidak ada folder versi kedua yang menganggur dari klik yang ditolak.
    lain = sorted(p.name for p in (d / ".versi").glob("v*") if p.name != f"v{nomor}"
                  and p.name != f"v{nomor}.json")
    assert not lain, f"klik yang ditolak meninggalkan {lain}"

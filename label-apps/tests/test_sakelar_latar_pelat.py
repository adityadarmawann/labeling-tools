"""
Foto latar ruang detektor jadi OPSI, dan panel inputnya baru muncul sesudah
diceklis.

LATAR BELAKANG

`latar_bawaan` sudah ada di resep, tapi tak pernah terlihat di layar: panel
"Foto ruang detektor" selalu terpampang di langkah 5, dan nilainya default
True. Akibatnya projek yang tak pernah mengunggah satu pun foto ruang tetap
kemasukan 9 pelat ruang RVM bawaan aplikasi lewat fase crop/zoom dan
seimbangkan ukuran.

Terukur di projek coca-cola: `pelat_projek(ds, pakai_bawaan=False)` -> 0,
`pakai_bawaan=True` -> 9, dan resep v1 tidak menyetel latar_bawaan sama
sekali. Jadi botol PET-nya ditempel ke foto ruang detektor tanpa ada yang
memilih itu.

Sekarang ada sakelar induknya. Mati berarti TIDAK ADA pelat sama sekali,
bukan cuma yang bawaan, dan bawaannya ikut apakah projek ini punya foto
ruangnya sendiri.
"""
import numpy as np
import pytest

from app.services import buatversi, olah


def test_sakelar_mati_berarti_tanpa_pelat_sama_sekali(tmp_path):
    ds = tmp_path / "projek"
    (ds / ".versi").mkdir(parents=True)

    def pelat(resep):
        job = buatversi.Pekerjaan(ds, 1, [], {}, resep, {}, kunci="uji",
                                  dipesan=False)
        return job.pelat

    # Tanpa sakelar: perilaku lama dipertahankan, pelat bawaan ikut. Versi lama
    # dan projek RVM tidak boleh berubah hanya karena sakelarnya ditambahkan.
    assert len(pelat({})) == len(olah.pelat_projek(ds, pakai_bawaan=True))
    assert pelat({}), "pelat bawaan aplikasi tak terbaca, uji ini tak bermakna"

    # Sakelar mati: kosong, walau latar_bawaan menyala. Sakelar induk menang.
    assert pelat({"latar": False}) == []
    assert pelat({"latar": False, "latar_bawaan": True}) == []

    # Sakelar nyala: sama dengan perilaku lama.
    assert len(pelat({"latar": True})) == len(pelat({}))


def test_tanpa_pelat_bantalannya_warna_rata():
    """Fase yang memakai pelat tetap jalan, bantalannya jadi warna rata.

    Itu yang membuat sakelarnya aman dimatikan: crop/zoom tidak rusak, cuma
    latarnya polos. Dan itu pula yang harus disebutkan di layar, karena
    bantalan polos adalah sebab v13 jatuh 0/7 di ruang detektor sungguhan.
    """
    import random
    k = olah.kanvas_latar(64, 64, random.Random(1), [])
    assert k.shape == (64, 64, 3)
    # Satu warna rata: semua piksel sama.
    assert len(np.unique(k.reshape(-1, 3), axis=0)) == 1


def test_panel_input_tersembunyi_sampai_diceklis():
    from pathlib import Path
    html = Path("app/templates/versi.html").read_text(encoding="utf-8")
    js = Path("app/static/versi.js").read_text(encoding="utf-8")

    # Sakelarnya ada, dan TIDAK tercentang di markup: projek yang belum punya
    # foto ruang sendiri tidak boleh mulai dengan keadaan menyala.
    i = html.index('id="wz-f-latar"')
    baris = html[html.rindex("<label", 0, i):html.index("</label>", i)]
    assert "checked" not in baris, baris

    # Panel inputnya dibungkus wadah yang hidden sejak awal.
    assert 'id="wz-latar-isi" hidden' in html
    # Dan seluruh formulirnya benar-benar BERADA DI DALAM wadah itu: wadah
    # hidden yang kosong tidak menyembunyikan apa pun. Diperiksa lewat urutan
    # posisinya -- sakelar, lalu wadah, lalu isi formulirnya.
    i_sw = html.index('id="wz-f-latar"')
    i_wadah = html.index('id="wz-latar-isi"')
    assert i_sw < i_wadah
    for oid in ('id="lt-daftar"', 'id="lt-mode"', 'id="lt-berkas"',
                'id="lt-info"'):
        assert i_wadah < html.index(oid), oid

    # Satu fungsi yang menyetel checkbox, penampakan panel, dan resep.
    blok = js.split("function setLatar(")[1].split("function catatanLatar")[0]
    for potong in ("cb.checked", "isi.hidden = !on",
                   "resep.latar =", "resep.latar_bawaan ="):
        assert potong in blok, potong

    # Resep yang dikirim dibangun dari checkbox, bukan dari keadaan lain.
    kr = js.split("function kumpulkanResep()")[1].split("return resep;")[0]
    assert "el('wz-f-latar')" in kr

    # Bawaan: nyala hanya kalau projek punya fotonya sendiri.
    assert "setLatar(r.foto.length > 0)" in js

    # Preset menyetel checkboxnya, bukan cuma resepnya.
    assert "setLatar(p.latarRvm !== false)" in js


def test_tinjauan_menyebut_keadaan_latar():
    """Tinjauan langkah 6 menyebut keadaan latar DAN akibatnya pada fase.

    Keadaan latar mengubah isi gambar keluaran dan ikut mematikan dua fase,
    dan tidak satu pun dari itu kelihatan dari daftar operasi mana pun.
    """
    from pathlib import Path
    js = Path("app/static/versi.js").read_text(encoding="utf-8")
    assert "latarTinjau" in js
    blok = js.split("const latarTinjau")[1][:300]
    assert "ruang detektor" in blok
    assert "ikut mati" in blok


@pytest.mark.parametrize("sakelar", [True, False])
def test_versi_jadi_dengan_sakelar_apa_pun(klien, lingkungan, sakelar):
    """Sakelarnya tidak boleh menggagalkan pembuatan versi, dua-duanya."""
    from tests.test_versi_buat import PW_PAUL, _ds, _mulai, masuk
    import time
    masuk(klien, "paul", PW_PAUL)
    d = _ds(klien, n_botol=8, n_kaleng=4, n_negatif=4)
    klien.post(f"/setsrc?path={d}")
    buatversi.bersihkan_maju("paul")
    r = _mulai(klien, resep={"latar": sakelar, "latar_bawaan": sakelar,
                             "fase": {"crop_zoom": {"aktif": True},
                                      "balans_skala": {"aktif": True}},
                             "volume": {"per_gambar": 2}})
    assert r["ok"], r
    for _ in range(1200):
        k = buatversi.kemajuan("paul")
        if k.get("selesai") or k.get("galat"):
            break
        time.sleep(0.1)
    assert buatversi.kemajuan("paul").get("selesai"), buatversi.kemajuan("paul")
    dv = buatversi.dir_versi(d, r["nomor"])
    assert (dv / "data.yaml").exists()
    for s in ("train", "valid", "test"):
        gbr = {p.stem for p in (dv / s / "images").glob("*.jpg")}
        lab = {p.stem for p in (dv / s / "labels").glob("*.txt")}
        assert gbr == lab, s


def test_halaman_versi_terender_dengan_sakelarnya(klien, lingkungan):
    """Templatnya harus benar-benar terender, bukan cuma lolos pembacaan teks."""
    from tests.test_versi_buat import PW_PAUL, _ds, masuk
    masuk(klien, "paul", PW_PAUL)
    d = _ds(klien, n_botol=3, n_kaleng=2, n_negatif=1)
    klien.post(f"/setsrc?path={d}")
    # ?ds= wajib: tanpa itu /versi mengalihkan ke /pilih, dan ujinya akan
    # memeriksa halaman yang salah sambil tetap melihat status 200.
    h = klien.get(f"/versi?ds={d.name}")
    assert h.status_code == 200
    assert 'id="wz-f-crop"' in h.text, "wizardnya tidak terender, ujinya hampa"
    for oid in ('id="wz-f-latar"', 'id="wz-latar-isi"', 'id="wz-latar-ket"',
                'id="lt-daftar"'):
        assert oid in h.text, oid
    # Panel inputnya tidak boleh terbuka pada muatan pertama.
    assert 'id="wz-latar-isi" hidden' in h.text

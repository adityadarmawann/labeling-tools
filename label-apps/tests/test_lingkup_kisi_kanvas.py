"""Kanvas dan halaman Lihat harus menyusuri PERSIS yang ditampilkan kisi.

Dilaporkan 11 Desember 2026: kisi Dataset disaring kelas, lalu satu gambar
diklik, dan kanvas menyebut nomor dari seluruh projek, bukan dari hasil
saringan. Ditelusuri pada darma/sirsak-general (19.383 gambar) dan dua
sebabnya terpisah.

SATU, kisi POLOS pun sudah salah. Penjaganya dulu ada_lingkup(), yang
menganggap kisi tanpa saringan berarti "tak ada lingkup" lalu menjatuhkan
navigasi ke seluruh isi projek. Padahal kisi Dataset tak pernah menampilkan
seluruh projek: bawaannya hanya isi dataset. Terukur: kisi menampilkan 18.166,
kanvas menyebut "1 / 19383". Selisih 1.217 itu gambar yang memang tidak ada di
layar, dan panah kanan menyusurinya.

Akarnya satu fungsi menjawab dua pertanyaan yang berbeda. "Perlukah membangun
subset ber-facet yang mahal?" dijawab dari saringan TAMPILAN; "gambar mana yang
tampil?" dijawab dari saringan tampilan DITAMBAH lingkup dataset. Keduanya kini
terpisah: ada_saring_tampilan() dan daftar_tampil().

DUA, kunci snapshot navigasi tidak memuat `dsf`. Berpindah tab "Di dataset" /
"Belum masuk" / "Semua" karena itu tidak membatalkan snapshot, jadi kanvas
terus menyusuri daftar tab sebelumnya sementara layar sudah menunjukkan tab
yang lain.

Diperiksa menyeluruh pada data prod sesudahnya: 25 kombinasi saringan (kelas
tunggal dan ganda, mode dan/atau, tag, unggahan, cari, delapan urutan, tiga
tab dataset, dan campurannya) dibandingkan berkas per berkas antara daftar
yang DITAMPILKAN kisi dan daftar yang DISUSURI kanvas. Ke-25 cocok persis.
"""
from __future__ import annotations

import json

import cv2
import numpy as np

from conftest import PW_PAUL, masuk


def _buat(d, spek):
    """spek: daftar kelas per gambar; None berarti belum dilabeli."""
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for i, kelas in enumerate(spek):
        ip = d / f"g{i:03d}.jpg"
        cv2.imwrite(str(ip), np.full((40, 60, 3), 30 + i, np.uint8))
        if kelas is not None:
            ip.with_suffix(".json").write_text(json.dumps({
                "version": "0.4.36", "flags": {},
                "shapes": [{"label": kelas, "shape_type": "polygon",
                            "points": [[2, 2], [50, 2], [50, 30], [2, 30]]}],
                "imagePath": ip.name, "imageData": None,
                "imageHeight": 40, "imageWidth": 60}))
        out.append(str(ip))
    return out


def _siapkan(lingkungan, klien, nama="lingkup"):
    """Projek dengan 12 gambar; 9 masuk dataset, 3 tidak."""
    masuk(klien, "paul", PW_PAUL)
    d = lingkungan["ruang"] / nama
    spek = (["botol", "kaleng", "botol", "plastic-cup"] * 3)
    semua = _buat(d, spek)
    assert klien.post(f"/setsrc?path={d}").json()["ok"] is True
    di_dataset = semua[:9]
    r = klien.post("/api/tugas/dataset", json={"gambar": di_dataset}).json()
    assert r.get("ok") is not False, r
    return d, semua, di_dataset


def _posisi(klien, jalur, qs=""):
    j = klien.get(f"/api/label-data?path={jalur}" + (f"&{qs}" if qs else "")).json()
    assert j.get("ok") is not False, j
    return j["posisi"]


def test_kisi_polos_pun_punya_lingkup(lingkungan, klien):
    """Kisi Dataset tak pernah menampilkan seluruh projek."""
    d, semua, di_dataset = _siapkan(lingkungan, klien, "polos")
    assert len(semua) == 12 and len(di_dataset) == 9

    _, n = _posisi(klien, di_dataset[0], f"ds={d.name}")
    assert n == 9, (
        f"kanvas menyusuri {n} gambar, padahal kisi menampilkan 9 "
        "(3 gambar lain belum masuk dataset dan tidak ada di layar)")


def test_saringan_kelas_terbawa_ke_kanvas(lingkungan, klien):
    d, semua, di_dataset = _siapkan(lingkungan, klien, "kelas")
    # Dari 9 yang di dataset: botol di indeks 0,2,4,6,8 -> 5 gambar.
    html = klien.get(f"/?ds={d.name}&c=botol").text
    import re
    from urllib.parse import unquote
    kartu = [unquote(x) for x in re.findall(r'/label\?path=([^"&]+)', html)]
    assert len(kartu) == 5, f"kisi menampilkan {len(kartu)} kartu"

    _, n = _posisi(klien, kartu[0], f"ds={d.name}&c=botol")
    assert n == 5, f"kanvas menyusuri {n}, kisi menampilkan 5"


def test_ganti_tab_dataset_membatalkan_snapshot(lingkungan, klien):
    """Kunci snapshot harus memuat `dsf`; kalau tidak, tab berganti tetapi
    kanvas menyusuri daftar tab sebelumnya."""
    d, semua, di_dataset = _siapkan(lingkungan, klien, "tab")

    _, n_di = _posisi(klien, di_dataset[0], f"ds={d.name}")
    assert n_di == 9

    # Tab "Semua": 12 gambar. Snapshot tab sebelumnya tak boleh dipakai ulang.
    _, n_semua = _posisi(klien, di_dataset[0], f"ds={d.name}&dsf=semua")
    assert n_semua == 12, (
        f"tab Semua menyusuri {n_semua} gambar, bukan 12 -- snapshot tab "
        "sebelumnya dipakai ulang")

    # Dan kembali lagi harus kembali ke 9, bukan tersangkut di 12.
    _, n_balik = _posisi(klien, di_dataset[0], f"ds={d.name}")
    assert n_balik == 9, f"kembali ke tab Di dataset menyusuri {n_balik}"


def test_halaman_lihat_memakai_lingkup_yang_sama(lingkungan, klien):
    """Halaman Lihat menyebut "x dari y"; y harus y yang sama."""
    d, semua, di_dataset = _siapkan(lingkungan, klien, "lihat")
    import re
    r = klien.get(f"/view?path={di_dataset[0]}&ds={d.name}")
    assert r.status_code == 200
    m = re.search(r'class="lh-posisi"><b>(\d+)</b>/(\d+)<', r.text)
    assert m, "penunjuk posisi tak ditemukan di halaman Lihat"
    assert (int(m.group(1)), int(m.group(2))) == (1, 9), \
        f"halaman Lihat menyebut {m.group(1)}/{m.group(2)}, kisi menampilkan 9"

    # Dan ikut saringan kelas, sama seperti kanvas.
    html = klien.get(f"/?ds={d.name}&c=botol").text
    from urllib.parse import unquote
    kartu = [unquote(x) for x in re.findall(r'/view\?path=([^"&]+)', html)]
    r2 = klien.get(f"/view?path={kartu[0]}&ds={d.name}&c=botol")
    m2 = re.search(r'class="lh-posisi"><b>(\d+)</b>/(\d+)<', r2.text)
    assert m2 and int(m2.group(2)) == 5, \
        f"halaman Lihat tersaring menyebut dari {m2.group(2) if m2 else '?'}, bukan 5"


def test_kunci_lingkup_memuat_semua_saringan():
    """Penjaga sumber: satu saringan yang tertinggal dari kunci berarti
    snapshot basi yang dipakai ulang diam-diam."""
    from app.services import konteks_kisi
    from starlette.datastructures import QueryParams

    dasar = konteks_kisi.baca(QueryParams("ds=x"))
    k0 = konteks_kisi.kunci_lingkup(dasar)
    for qs in ("f=label", "dsf=semua", "dsf=belum", "s=nama-turun",
               "q=abc", "m=dan", "c=botol", "x=latar", "tg=darmi",
               "bt=unggahan-1", "sp=train", "tu=aug"):
        p = konteks_kisi.baca(QueryParams("ds=x&" + qs))
        assert konteks_kisi.kunci_lingkup(p) != k0, \
            f"saringan {qs} tidak mengubah kunci snapshot"


def test_dua_pertanyaan_tak_lagi_dijawab_satu_fungsi():
    """ada_saring_tampilan menjawab "perlukah subset mahal", BUKAN "adakah
    lingkup". Memasukkan dsf ke sana menghidupkan lagi bug pertama."""
    from app.services import konteks_kisi
    from starlette.datastructures import QueryParams

    polos = konteks_kisi.baca(QueryParams("ds=x"))
    assert konteks_kisi.ada_saring_tampilan(polos) is False
    # dsf bukan saringan tampilan: ia lingkup dasar kisi.
    assert konteks_kisi.ada_saring_tampilan(
        konteks_kisi.baca(QueryParams("ds=x&dsf=semua"))) is False
    assert konteks_kisi.ada_saring_tampilan(
        konteks_kisi.baca(QueryParams("ds=x&c=botol"))) is True

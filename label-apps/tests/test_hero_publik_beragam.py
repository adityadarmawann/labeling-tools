"""
Hero tiga halaman dalam tidak boleh seragam.

KENAPA ADA TES INI. Fitur, Cara penggunaan, dan Tentang sempat memakai
satu hero yang sama persis: plat tinggi di kiri berisi lambang ANNOTATE
yang itu-itu juga, seukuran itu juga. Tiga halaman berturut-turut dibuka
gambar yang sama membuat pemakai kehilangan penanda sedang ada di mana,
dan satu simbol besar yang berulang jadi perabot, bukan isi.

Sekarang tiap halaman punya bentuk, letak, dan ukuran gambarnya sendiri:

  (bawaan)     Fitur             plat di KIRI, lambang aplikasi
  gaya-rel     Cara penggunaan   kartu lebar pendek di KANAN, jalur tempuh
  gaya-emblem  Tentang           satu kolom di TENGAH, emblem kecil

Yang dijaga di sini: ketiganya tetap beda, lambang besar tetap cuma di
satu halaman, dan gambar barunya tetap kecil.
"""
from __future__ import annotations

import re
from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
GAYA = (AKAR / "app" / "static" / "publik.css").read_text(encoding="utf-8")
DALAM = ("/fitur", "/cara", "/tentang")


def _kelas_hero(s: str) -> str:
    cocok = re.search(r'<div class="(page-head[^"]*)"', s)
    assert cocok, "hero halaman tidak ketemu"
    return cocok.group(1)


def test_tiga_halaman_dalam_tiga_perlakuan_berbeda(klien):
    kelas = {j: _kelas_hero(klien.get(j).text) for j in DALAM}
    assert len(set(kelas.values())) == 3, f"hero masih seragam: {kelas}"
    assert kelas["/fitur"] == "page-head"
    assert kelas["/cara"] == "page-head gaya-rel"
    assert kelas["/tentang"] == "page-head gaya-emblem"


def test_lambang_besar_hanya_di_satu_halaman(klien):
    """logo-512.png adalah gambar terbesar yang dipunya halaman publik.

    Kalau ia muncul di lebih dari satu halaman, keempatnya kembali dibuka
    simbol yang sama dan tes di atas tak cukup menahan.
    """
    pakai = [j for j in ("/landing",) + DALAM if "logo-512.png" in klien.get(j).text]
    assert pakai == ["/fitur"], f"lambang besar dipakai di {pakai}"


def test_tiap_halaman_dalam_punya_gambar_sendiri(klien):
    isi = {j: klien.get(j).text for j in DALAM}
    assert 'class="plate"' in isi["/fitur"]
    assert 'class="rel"' in isi["/cara"] and 'class="plate"' not in isi["/cara"]
    assert 'class="emblem"' in isi["/tentang"] and 'class="plate"' not in isi["/tentang"]


def test_gambar_tiap_halaman_beda_bentuk_dan_tak_membesar():
    """Yang dijaga bukan cuma ukurannya, tetapi BENTUKNYA.

    Tiga gambar sama ukuran tapi beda isi masih terasa seragam, karena yang
    pertama ditangkap mata adalah petak sebesar apa di sebelah mana. Jadi:
    plat halaman Fitur tegak, kartu /cara lebar pendek, emblem /tentang
    sekadar emblem. Angkanya dipatok supaya perubahan berikutnya tidak
    diam-diam mengembalikan ketiganya ke satu petak besar yang sama.
    """
    def angka(pola: str) -> int:
        cocok = re.search(pola, GAYA, re.M)
        assert cocok, f"aturan {pola} hilang dari publik.css"
        return int(cocok.group(1))

    plat = angka(r"^\.plate\{[^}]*max-width:(\d+)px")
    rel = angka(r"^\.rel\{[^}]*max-width:(\d+)px")
    emblem = angka(r"^\.emblem\{width:(\d+)px")
    assert plat <= 400, f"plat halaman Fitur membesar lagi: {plat}px"
    assert rel <= 480, f"kartu /cara membesar lagi: {rel}px"
    assert emblem <= 96, f"emblem /tentang bukan lagi emblem: {emblem}px"

    # Perbandingan sisi gambarnya, diambil dari viewBox masing-masing.
    def bentuk(berkas: str) -> float:
        isi = (AKAR / "app" / "templates" / berkas).read_text(encoding="utf-8")
        vb = re.search(r'viewBox="([\d.\s-]+)"', isi)
        assert vb, f"{berkas} tanpa viewBox"
        _, _, w, h = (float(x) for x in vb.group(1).split())
        return w / h

    # Plat tidak punya viewBox; bentuknya dari aspect-ratio di publik.css.
    ar = re.search(r"^\.plate\{[^}]*aspect-ratio:(\d+)/(\d+)", GAYA, re.M)
    assert ar, "aspect-ratio plat hilang"
    plat_b = int(ar.group(1)) / int(ar.group(2))
    cara_b = bentuk("_ilus_cara.html")
    tentang_b = bentuk("_ilus_tentang.html")
    assert cara_b > plat_b * 1.3, \
        f"kartu /cara ({cara_b:.2f}) tidak cukup lebih lebar dari plat ({plat_b:.2f})"
    assert tentang_b < cara_b, "emblem /tentang selebar kartu /cara"


def test_perlakuan_hero_tidak_membuat_konteks_penumpukan():
    """Pengulangan bug lama dijaga di sini juga.

    z-index pada pembungkus hero dulu mengurung strip bab sehingga isi
    halaman tergambar menembusnya saat digulir. Perlakuan baru menambah
    aturan pada .page-head, jadi larangan yang sama berlaku untuk mereka.
    """
    terlarang = ("z-index", "transform", "filter", "backdrop-filter",
                 "perspective", "will-change", "opacity", "isolation",
                 "contain", "mix-blend-mode")
    for blok in re.findall(r"^\.page-head\.gaya-[a-z-]+[^{]*\{([^}]*)\}", GAYA, re.M):
        for sifat in terlarang:
            assert not re.search(rf"(^|;)\s*{re.escape(sifat)}\s*:", blok), \
                f"perlakuan hero memakai {sifat}: {blok}"

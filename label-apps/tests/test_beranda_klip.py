"""
Pita "model bekerja" di beranda: lima klip hasil model sungguhan.

KENAPA ADA TES INI. Pita ini satu-satunya bagian halaman yang isinya
BERKAS, bukan markup. Markup yang hilang langsung kelihatan saat halaman
dibuka; berkas yang hilang tidak. Yang tampil hanya kotak kosong berwarna
latar, halaman tetap 200, dan tak ada satu pun galat di log. Jadi yang
dijaga di sini bukan "ada bagian video di beranda", melainkan:

  - kelima klip DAN poster diamnya benar-benar ada dan benar-benar disajikan
  - tiap klip punya keterangan terbaca, bukan cuma gambar bergerak
  - atribut pemutarnya utuh

Atribut itu bukan kerapian. `muted` + `playsinline` yang hilang membuat
ponsel MENOLAK memutar sendiri (dan iOS malah membuka pemutar layar
penuh), sedangkan `preload="none"` yang hilang membuat kelima berkas ikut
diunduh di muatan pertama beranda -- halaman pertama yang dilihat calon
pemakai, lewat jaringan apa pun yang kebetulan ia punya.
"""
from __future__ import annotations

from pathlib import Path

AKAR = Path(__file__).resolve().parents[1]
VIDEO = AKAR / "app" / "static" / "video"
KLIP = ("sirsak", "pet", "logo", "pose", "pemain")
# Keenamnya TIDAK diunduh bersamaan: panggungnya cuma satu dan hanya klip
# yang sedang dipilih yang diambil, jadi yang ditanggung muatan pertama
# satu berkas saja. Dua batas, dua sebabnya: BATAS_SATU menjaga yang
# pertama kali diunduh tetap ringan, dan itu yang menentukan apakah calon
# pemakai bertahan di beranda; BATAS_TOTAL menjaga seluruh pita tetap
# wajar bagi yang menonton sampai habis.
BATAS_SATU_KB = 900
BATAS_TOTAL_KB = 3000

# Nama projek di akun prod adalah nama KLIEN. Beranda halaman publik, dan
# daftar klien bukan milik kami untuk dipamerkan di sana. Nama-nama ini
# pernah tertulis di pita dan terpanggang ke dalam klipnya, jadi yang
# dijaga di sini bukan kemungkinan melainkan kejadian yang sudah pernah
# ada.
RAHASIA = ("coca-cola", "frisian-flag", "sirsak-general",
           "basket-object-detection", "pet_", "logo_", "_ff")


def test_berkas_klip_dan_posternya_ada():
    kurang = [n for n in KLIP
              if not (VIDEO / f"{n}.mp4").exists() or not (VIDEO / f"{n}.jpg").exists()]
    assert not kurang, f"klip atau posternya hilang: {kurang}"


def test_berat_pita_tetap_wajar():
    berat = {n: (VIDEO / f"{n}.mp4").stat().st_size // 1024 for n in KLIP}
    besar = {n: kb for n, kb in berat.items() if kb > BATAS_SATU_KB}
    assert not besar, f"klip terlalu berat untuk sekali unduh: {besar}"
    total = sum((VIDEO / f"{n}{e}").stat().st_size
                for n in KLIP for e in (".mp4", ".jpg"))
    kb = total // 1024
    assert kb <= BATAS_TOTAL_KB, (
        f"pita klip beranda {kb} KB, lewat batas {BATAS_TOTAL_KB} KB")


def test_beranda_memasang_kelima_klip(klien):
    h = klien.get("/landing").text
    assert 'class="demo-panggung"' in h, "pita klip tidak ada di beranda"
    for n in KLIP:
        assert f"/static/video/{n}.mp4" in h, f"klip {n} tidak dipasang"
        assert f"/static/video/{n}.jpg" in h, f"poster {n} tidak dipasang"


def test_berkas_klip_benar_benar_disajikan(klien):
    """Terpasang di HTML tidak sama dengan bisa diambil.

    Berkas yang ada di cakram tapi tak terjangkau rute static tetap
    menghasilkan tile kosong, dan itu persis kegagalan yang tak terlihat
    dari sisi pengembang karena halamannya sendiri tetap 200.
    """
    for n in KLIP:
        for alamat, jenis in ((f"/static/video/{n}.mp4", "video"),
                              (f"/static/video/{n}.jpg", "image")):
            r = klien.get(alamat)
            assert r.status_code == 200, (alamat, r.status_code)
            assert r.headers["content-type"].startswith(jenis), \
                (alamat, r.headers["content-type"])


def test_tiap_klip_punya_keterangan_terbaca(klien):
    """Gambar bergerak tanpa nama cuma hiasan.

    Yang membuat pita ini berarti adalah tiap baris menyebut contoh apa dan
    tugasnya: pembaca jadi tahu ia sedang melihat segmentasi, deteksi, atau
    titik kunci.
    """
    h = klien.get("/landing").text
    for tugas in ("Segmentasi", "Deteksi", "Skeleton"):
        assert tugas in h, f"tugas {tugas} tak tertulis di pita"
    for contoh in ("Jenis kemasan", "Logo kemasan",
                   "Pose pemain", "Pemain basket"):
        assert contoh in h, f"contoh {contoh} tak tertulis di pita"


def test_nama_klien_tidak_bocor_ke_halaman_publik(klien):
    """Beranda tidak menyebut klien mana pun, dan tak boleh mulai.

    Mudah sekali terulang: nama projek adalah pegangan paling jelas saat
    menambah contoh baru, dan ia masuk ke markup tanpa terasa salah.
    """
    for alamat in ("/landing", "/fitur"):
        h = klien.get(alamat).text.lower()
        bocor = [n for n in RAHASIA if n in h]
        assert not bocor, f"{alamat} menyebut {bocor}"


def test_atribut_pemutar_utuh(klien):
    h = klien.get("/landing").text
    potong = h.split('class="demo-video"')[1:]
    assert len(potong) == len(KLIP), f"video di pita ada {len(potong)}"
    for i, bagian in enumerate(potong):
        tag = bagian.split(">", 1)[0]
        for atribut in ("muted", "playsinline", 'preload="none"'):
            assert atribut in tag, f"video ke-{i + 1} kehilangan {atribut}"
        assert "aria-label=" in tag, f"video ke-{i + 1} tanpa aria-label"


def test_satu_klip_tampil_sisanya_disembunyikan(klien):
    """Panggungnya satu, dan hanya satu klip boleh menempatinya.

    Semua video memang ada di markup supaya daftarnya bisa dipakai tanpa
    menunggu apa pun, tapi empat di antaranya harus `hidden` sejak awal.
    Kalau tidak, kelimanya saling bertumpuk di kotak yang sama dan yang
    terlihat cuma klip terakhir, sementara daftar di sebelahnya menyebut
    yang pertama.
    """
    h = klien.get("/landing").text
    tag = [b.split(">", 1)[0] for b in h.split('class="demo-video"')[1:]]
    sembunyi = [t for t in tag if "hidden" in t]
    assert len(sembunyi) == len(KLIP) - 1, (
        f"yang disembunyikan {len(sembunyi)}, harusnya {len(KLIP) - 1}")
    assert "hidden" not in tag[0], "klip pertama justru disembunyikan"


def test_daftar_model_sejalan_dengan_klipnya(klien):
    """Daftar di sebelah panggung adalah kemudinya, bukan hiasan.

    Satu tombol per klip, dan yang pertama terpilih: begitulah pemakai tahu
    projek mana yang sedang jalan. Kalau jumlahnya beda, ada tombol yang
    menunjuk klip yang tak ada, atau klip yang tak bisa dipilih sama
    sekali.
    """
    h = klien.get("/landing").text
    tombol = [b.split(">", 1)[0] for b in h.split('class="demo-pilih"')[1:]]
    assert len(tombol) == len(KLIP), f"tombol pilih ada {len(tombol)}"
    terpilih = [t for t in tombol if 'aria-pressed="true"' in t]
    assert len(terpilih) == 1, f"yang terpilih ada {len(terpilih)}, harus satu"
    assert 'aria-pressed="true"' in tombol[0], "yang terpilih bukan yang pertama"
    for i in range(len(KLIP)):
        assert f'data-klip="{i}"' in h, f"tombol ke-{i} tak menunjuk klip mana pun"


def test_pemutarnya_menghormati_permintaan_kurangi_gerak():
    """Klip yang berputar sendiri bukan pilihan semua orang.

    Yang menyetel "kurangi gerak" di sistemnya sering melakukannya karena
    gerakan membuatnya pusing atau mual, bukan karena selera. Di keadaan
    itu pita ini harus diam dan menampilkan posternya, dengan satu tombol
    kalau ia memang ingin memutarnya.
    """
    isi = (AKAR / "app" / "templates" / "_publik.html").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in isi, "pemutar klip tak memeriksa kurangi-gerak"
    assert "demo-jeda" in isi, "tak ada kemudi putar/jeda untuk klip"


def test_klip_bisa_dihentikan_pemakai():
    """WCAG 2.2.2, dan bukan cuma demi lulus pedoman.

    Pita beranda bergerak sendiri sembilan detik lalu berpindah ke contoh
    berikutnya, dan klip di halaman Fitur berputar terus. Keduanya jauh di
    atas lima detik, dan keduanya mulai tanpa diminta. Tanpa tombol
    hentinya, pemakai yang ingin mengamati satu frame, atau yang terganggu
    oleh gerakan, tak punya jalan keluar selain menutup halaman.
    """
    isi = (AKAR / "app" / "templates" / "_publik.html").read_text(encoding="utf-8")
    assert "pasangJeda" in isi, "tak ada pemasang tombol jeda"
    # Dua pemakaian: satu untuk panggung beranda, satu untuk tiap klip
    # halaman Fitur. Satu saja berarti salah satu pita tak bisa dihentikan.
    assert isi.count("pasangJeda(") >= 3, "ada pita yang tak bisa dihentikan"
    css = (AKAR / "app" / "static" / "publik.css").read_text(encoding="utf-8")
    assert ".demo-jeda{" in css, "tombol jeda tak punya rupa"


def test_perpindahan_contoh_diumumkan_ke_pembaca_layar(klien):
    """Panggung yang berganti sendiri tak mengumumkan apa-apa.

    Yang tidak melihat videonya hanya mendengar sunyi sementara contohnya
    sudah berpindah dua kali. Daerah siar sopan (`aria-live="polite"`)
    menyebut contoh yang sedang jalan tanpa memotong apa pun yang sedang
    dibacakan.
    """
    h = klien.get("/landing").text
    assert 'class="demo-siar"' in h, "tak ada daerah siar di pita beranda"
    potong = h.split('class="demo-siar"')[1].split(">", 1)[0]
    assert 'aria-live="polite"' in potong, "daerah siarnya tidak sopan"
    assert 'role="status"' in potong, "daerah siar tanpa peran status"


def test_tombol_contoh_bukan_tab_palsu(klien):
    """Peran `tab` menjanjikan kemudi panah kiri-kanan dan satu persinggahan
    Tab saja. Daftar ini tidak memberikannya, jadi perannya akan berbohong
    kepada pembaca layar; tombol biasa dengan `aria-pressed` menyatakan hal
    yang sama tanpa janji yang tak ditepati.
    """
    h = klien.get("/landing").text
    pita = h.split('class="demo-daftar"')[1].split("</ul>")[0]
    assert 'role="tab"' not in pita, "tombol contoh menyamar jadi tab"
    assert pita.count('aria-pressed=') == len(KLIP), "aria-pressed tak lengkap"
    assert pita.count('aria-pressed="true"') == 1, "yang ditekan harus satu"


def test_klip_dan_poster_ikut_git():
    """Ada di cakram SINI tidak sama dengan ikut naik ke prod.

    22 Desember 2026: kelima klip ikut git, posternya tidak. `*.jpg` memang
    diabaikan menyeluruh supaya gambar dataset tak pernah tersangkut, dan
    poster beranda kena aturan yang sama. Di folder tempat ia dibuat semua tes
    hijau; di prod yang tampil kotak hitam, tanpa satu pun galat. Yang dijaga
    di sini bukan keberadaan berkasnya, melainkan keikutsertaannya.
    """
    import subprocess

    hasil = subprocess.run(
        ["git", "ls-files", "--", "app/static/video"],
        cwd=AKAR, capture_output=True, text=True,
    )
    if hasil.returncode != 0:          # salinan tanpa git, bukan kegagalan kode
        import pytest
        pytest.skip("bukan salinan git")
    ikut = set(hasil.stdout.split())
    kurang = [f"app/static/video/{n}{e}"
              for n in KLIP for e in (".mp4", ".jpg")
              if f"app/static/video/{n}{e}" not in ikut]
    assert not kurang, f"ada di cakram tapi tidak ikut git: {kurang}"

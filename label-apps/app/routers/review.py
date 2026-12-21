"""Papan periksa: grid, tampilan besar, thumbnail, tandai latar."""
from __future__ import annotations

import asyncio
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from ..config import Settings, get_settings
from ..deps import current_session, current_session_api, is_local, require_local
from ..security import safe_slug
from ..services import (annotations, anylabeling, konteks_kisi,
                        projek as svc_projek, render, scanner, tambah,
                        tugas)
from ..services.annotations import Menolak
from ..session import Session
from ..templating import templates
from .datasets import picker_context
from .. import i18n

router = APIRouter(tags=["review"])

THUMB_MIN, THUMB_MAX = 32, 2000


# Pilihan urutan, keadaan tanpa-kelas, dan aturan saring+urut TINGGAL DI
# services/konteks_kisi.py. Halaman kanvas harus menyusuri subset yang SAMA
# dengan yang dilihat orang di kisi, dan dua salinan aturan selalu berakhir
# berbeda tanpa ada yang mengeluh. Nama lama dipertahankan sebagai alias
# supaya pemanggil dan uji yang sudah ada tidak perlu diubah.
URUT = konteks_kisi.URUT
URUT_BAWAAN = konteks_kisi.URUT_BAWAAN

# Jumlah kartu per halaman. Empat pilihan saja, dan angkanya sengaja bulat:
# yang dibutuhkan orang bukan angka bebas, melainkan "sedikit dulu" atau
# "sekalian semuanya". 50 jadi bawaan mengikuti Roboflow — pada projek 11.319
# gambar, memuat semuanya sekali jalan berarti HTML puluhan megabita.
PER_PILIHAN = (50, 100, 500, 1000)
PER_BAWAAN = 50
# Nama cookie yang mengingat pilihan "per halaman" antar kunjungan. Satu untuk
# seluruh aplikasi: orang yang suka 100 di grid hampir pasti juga mau 100 di
# halaman job, dan menyetelnya di dua tempat terpisah cuma menambah kejutan.
KUKI_PER = "hpp"


def per_efektif(per_q: int, request) -> int:
    """Jumlah per halaman: dari URL kalau disebut, kalau tidak dari cookie.

    Dipakai grid Dataset dan halaman job. `per_q` 0 berarti URL tidak
    menyebutkannya (bukan "nol per halaman"), jadi jatuh ke preferensi yang
    tersimpan di cookie; menyimpannya dikerjakan `simpan_per` pada responsnya.
    """
    if per_q in PER_PILIHAN:
        return per_q
    c = (request.cookies.get(KUKI_PER) or "").strip()
    if c.isdigit() and int(c) in PER_PILIHAN:
        return int(c)
    return PER_BAWAAN


def simpan_per(response, per_q: int) -> None:
    """Ingat pilihan per-halaman kalau URL menyebutnya — supaya sekali pilih
    100 ia bertahan antar kunjungan tanpa perlu diketik ulang. Setahun, karena
    ini preferensi tampilan, bukan data."""
    if per_q in PER_PILIHAN:
        response.set_cookie(KUKI_PER, str(per_q), max_age=31536000,
                            samesite="lax")

# Keadaan "tanpa kelas" yang bisa ikut dicentang di dropdown kelas. Keduanya
# sama-sama gambar tanpa objek, tetapi artinya berlawanan: `latar` sudah selesai
# diperiksa dan sengaja dikosongkan (padanan Mark Null di Roboflow), `unlab`
# justru pekerjaan yang belum dikerjakan.
TANPA_KELAS = konteks_kisi.TANPA_KELAS


_urutkan = konteks_kisi.urutkan
_filter = konteks_kisi.saring
# Nilai `f` yang sah. Dipakai menjepit masukan URL; padanannya di halaman job
# (routers/tugas.py) sudah memakai daftar putih sejak dulu.
KEADAAN_SAH = ("all", "tugasku", "issue", "bg", "sudah", "unlab", "dicek",
               "verif")


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, f: str = "all",
                # Alias dipakai supaya URL-nya tetap pendek (?s=&q=) tanpa nama
                # `s` dan `q` masuk ke ruang nama fungsi ini — di bawah ada
                # `for s in it["shapes"]` yang akan MENIMPA parameternya, dan
                # akibatnya bukan urutan yang salah melainkan TypeError saat ada
                # gambar berlabel.
                urut_q: str = Query(URUT_BAWAAN, alias="s"),
                cari_q: str = Query("", alias="q"),
                # Boleh muncul berkali-kali: ?c=botol&c=kaleng. Satu nilai tetap
                # bekerja seperti sebelumnya, jadi tautan lama tidak rusak.
                kelas_q: list[str] = Query([], alias="c"),
                # Keadaan tanpa-kelas, dipilih dari dropdown yang sama. Dipisah
                # dari `c` supaya tidak mungkin bentrok dengan kelas yang
                # kebetulan bernama "latar" atau "unlab".
                tanpa_q: list[str] = Query([], alias="x"),
                # Aturan penggabungan centang: "atau" (bawaan, seperti Roboflow)
                # atau "dan" (semuanya harus ada dalam satu gambar).
                mode_q: str = Query("atau", alias="m"),
                # Projek yang mau dibuka, dipakai tautan di sidebar.
                # Tanpa ini, menekan "Dataset" di sidebar projek A
                # menampilkan projek B yang kebetulan masih terbuka.
                # Tag dan nama unggahan yang dipilih. Keduanya keterangan yang
                # dipasang orang, dan satu-satunya cara menemukan kembali
                # sekelompok gambar yang tidak punya ciri lain yang bisa dicari.
                tag_q: list[str] = Query([], alias="tg"),
                # Flag tingkat GAMBAR (panel FLAGS di kanvas). Beda dari tag:
                # tag dipasang dari kisi dan tinggal di .tag.json, flag
                # dipasang dari kanvas dan tinggal di berkas anotasinya.
                flag_q: list[str] = Query([], alias="fl"),
                batch_q: str = Query("", alias="bt"),
                # Split asal (train/valid/test) pada ekspor bersplit, dan
                # asal-usul gambar (foto asli, hasil augmentasi, hasil
                # penyeimbangan) pada dataset yang diunggah sudah ber-aug-bal.
                # Keduanya di satu menu karena keduanya menjawab pertanyaan yang
                # sama: bagian mana dari dataset ini yang sedang saya lihat.
                split_q: list[str] = Query([], alias="sp"),
                turunan_q: list[str] = Query([], alias="tu"),
                # Paginasi. Sebelum ini seluruh hasil saringan dirender sekali
                # jalan: projek produksi terbesar 11.319 gambar berarti 11.319
                # kartu dan 11.319 <img> dalam satu HTML. loading="lazy"
                # menahan unduhan gambarnya, tetapi tidak menahan HTML-nya, dan
                # bukan itu yang membuat halamannya berat.
                per_q: int = Query(0, alias="per"),
                hal_q: int = Query(1, alias="hal"),
                # Nomor gambar pertama yang sedang terlihat, dikirim HANYA oleh
                # pengatur "per halaman". Dengan ini mengubah 100 jadi 50 tidak
                # melempar orang ke halaman 1: ia mendarat di halaman yang
                # memuat gambar yang sama, dan perpindahannya bisa diramalkan.
                dari_q: int = Query(0, alias="dari"),
                ds: str = "",
                sess: Session = Depends(current_session),
                settings: Settings = Depends(get_settings)):
    if ds:
        # `ds` datang dari URL, jadi ia diselesaikan lewat projek.temukan yang
        # memegang aturannya: projek sendiri, atau projek orang lain yang
        # mengundang akun ini. Selain itu None, dan tidak ada yang terbuka.
        d = svc_projek.temukan(settings.uploads_root, sess.user, ds)
        if d is None:
            # Diam-diam menampilkan projek lain yang kebetulan masih terbuka
            # adalah jawaban yang paling menyesatkan: halamannya terbuka,
            # isinya bukan yang diminta, dan tidak ada yang menyebutkan itu.
            return RedirectResponse("/pilih", status_code=303)
        if str(sess.src or "") != str(d):
            await asyncio.to_thread(sess.load, d)
        else:
            await asyncio.to_thread(sess.periksa_disk)
    elif sess.src is not None:
        # Dataset yang dibuka lewat path server tidak membawa `ds` di URL-nya,
        # jadi dulu ia melewatkan penyegaran sama sekali: memuat ulang halaman
        # menampilkan keadaan saat folder itu pertama dibuka, entah berapa lama
        # sebelumnya. Sejak "Pindai ulang" dibuang, memuat ulang halamanlah
        # satu-satunya cara meminta keadaan terbaru — dan ia harus benar di
        # kedua macam dataset, bukan cuma di projek.
        await asyncio.to_thread(sess.periksa_disk)

    # Belum memilih dataset -> tampilkan pemilih, bukan grid kosong.
    if sess.src is None:
        return templates.TemplateResponse(request, "pick.html",
                                          picker_context(request, sess, settings))

    with sess.lock:
        seluruh = list(sess.items)

    # Halaman ini adalah "Dataset", dan datasetnya HANYA gambar yang sudah
    # dinyatakan masuk lewat Tambahkan ke dataset. Tanpa saringan ini, gambar
    # yang baru diunggah — belum dilabeli, belum ditugaskan, belum diperiksa
    # siapa pun — langsung tampil di sini seolah sudah jadi, padahal alurnya
    # justru: unggah, kerjakan di Anotasi, baru masuk dataset.
    #
    # Ekspor, splitting, dan versi sudah memakai saringan yang sama sejak
    # awal. Yang tertinggal cuma halamannya, dan itu membuat halaman ini
    # menyebut angka yang berbeda dari yang benar-benar diekspor.
    # Lingkup DATASET sebagai saringan yang terlihat, sejajar tab di halaman
    # job. Bawaannya tetap "di" (hanya isi dataset). Tanpa pilihan ini, gambar
    # yang sudah dianotasi tetapi belum dinyatakan masuk -- persis keadaan
    # hasil auto-label sebatch -- tidak punya permukaan sama sekali.
    # Keadaan yang TIDAK dikenal dijepit ke "all". Dulu ?f=ngawur jatuh ke
    # cabang terakhir _filter dan mengembalikan semuanya, tetapi templat tetap
    # menganggapnya saringan aktif: tombolnya menyala hitam berisi caret saja,
    # dan chip "Bersihkan saringan 1" menyebut nama kosong.
    if f not in KEADAAN_SAH:
        f = "all"
    dsf = str(request.query_params.get("dsf") or "di")
    dsf = dsf if dsf in ("di", "belum", "semua") else "di"
    items, hitung_ds = await asyncio.to_thread(
        konteks_kisi.pilih_dataset, seluruh, sess.src,
        settings.uploads_root, dsf)

    # Dua angka per kelas, dan keduanya disebut satuannya di antarmuka.
    #
    # Dulu hanya ada satu: jumlah OBJEK. Padahal saringannya bekerja per
    # GAMBAR, jadi menu berkata "botol 842" lalu hasilnya "310 gambar" dan tak
    # ada apa pun di layar yang menjelaskan kenapa. Lebih buruk, dua baris
    # pertama di daftar yang sama (Latar, Belum dilabeli) memang hitungan
    # gambar: satu kolom angka, dua satuan, tanpa satuan ditulis.
    #
    # Pelipatan instance pose dipakai di sini juga, lewat aturan yang sama
    # dengan halaman Lihat. Tanpa itu projek keypoint mendaftar 33 "kelas"
    # bernama 01..33 berisi slot titik.
    _tdata_kelas = await asyncio.to_thread(
        tugas.baca_projek, sess.src, settings.uploads_root)
    _skel = str(((_tdata_kelas.get("skeleton") or {}).get("kelas") or "")).strip()

    mode = "dan" if mode_q == "dan" else "atau"
    urut = urut_q if urut_q in URUT else URUT_BAWAAN
    cari = (cari_q or "").strip()
    # Kelas yang tidak dikenal SENGAJA dipertahankan, bukan dibuang. Membuangnya
    # membuat saringan diam-diam tidak berlaku dan grid menampilkan semuanya —
    # terlihat seperti saringan yang bekerja padahal tidak. Dibiarkan apa adanya,
    # hasilnya nol, dan penunjuk "0 dari N gambar tampil" yang menjelaskannya.
    kelas = list(dict.fromkeys(k for k in kelas_q if k))
    tanpa = [t for t in dict.fromkeys(tanpa_q) if t in TANPA_KELAS]
    # Di mode "semuanya", keadaan tanpa-kelas dibuang seluruhnya — termasuk dari
    # daftar chip — supaya URL lama atau hasil suntingan tangan tidak
    # menghasilkan saringan yang tidak bisa dibuat lewat antarmukanya sendiri.
    if mode_q == "dan":
        tanpa = []
    # Penugasan dibaca sekali per permintaan. Kunci per gambar dihitung dari
    # akar projek, sama seperti di berkas tag, supaya satu gambar tidak punya
    # dua nama di dua berkas pendamping.
    from ..services import tag as svc_tag
    from ..services import tugas as svc_tugas
    tdata = svc_tugas.baca_projek(sess.src, settings.uploads_root)
    pelabel_dari = {}
    tugasku_id = set()
    # Jatah di SELURUH projek, bukan cuma yang sudah masuk dataset. Chip
    # "Tugasku" menghitung dalam lingkup halaman ini — dan itu benar — tetapi
    # seorang pelabel yang membukanya untuk mencari pekerjaannya selalu
    # melihat angka yang lebih kecil daripada jatahnya, dan pada projek yang
    # baru dibagi melihat nol. Selisihnya disebutkan, dengan jalan ke tempat
    # pekerjaan itu benar-benar ada.
    n_jatah_projek = sum(
        1 for x in tdata["tugas"].values() if x.get("pelabel") == sess.user
        for _ in (x.get("gambar") or []))
    if not tdata["warisan"]:
        for it in items:
            k = svc_tag.kunci_gambar(sess.src, it["img"])
            siapa = svc_tugas.pelabel_gambar(tdata, k)
            if siapa:
                pelabel_dari[id(it)] = siapa
                if siapa == sess.user:
                    tugasku_id.add(id(it))

    tdata_tag = svc_tag.baca_cepat(sess.src)
    tag_dari = {}
    if tdata_tag["gambar"]:
        for it in items:
            r = svc_tag.untuk(tdata_tag, svc_tag.kunci_gambar(sess.src, it["img"]))
            if r["tag"] or r["batch"]:
                tag_dari[id(it)] = r

    # Saringan dan hitungan ber-facet dalam SATU jalan.
    #
    # Dulu daftar ini disaring di sini langkah demi langkah, sementara angka
    # tiap saringan dihitung terpisah atas SELURUH dataset. Akibatnya: orang
    # menyaring split "valid", membuka menu kelas, melihat "botol 842",
    # mencentangnya, dan mendapat nol hasil -- karena 842 itu angka seluruh
    # dataset dan tak ada apa pun di layar yang menjelaskannya.
    #
    # Kini tiap dimensi dihitung atas hasil saringan LAIN yang sedang aktif,
    # dengan predikat yang sama persis yang dipakai menyaring. Dimensi sebuah
    # facet tidak ikut menyaring dirinya sendiri: kalau ikut, mencentang satu
    # kelas membuat semua kelas lain menunjukkan nol dan daftarnya berhenti
    # bisa dipakai memilih.
    tag_pilih = [x for x in dict.fromkeys(tag_q) if x]
    flag_pilih = [x for x in dict.fromkeys(flag_q) if x]
    split_pilih = [x for x in dict.fromkeys(split_q) if x]
    turunan_pilih = [x for x in dict.fromkeys(turunan_q)
                     if x in ("asli", "aug", "bal")]
    prm = {"f": f, "urut": urut, "cari": cari, "kelas": kelas, "tanpa": tanpa,
           "mode": mode, "tag": tag_pilih, "flag": flag_pilih,
           "batch": batch_q,
           "split": split_pilih, "turunan": turunan_pilih, "dsf": dsf}
    fk = konteks_kisi.fakta(items, sess.src, sess.user, tdata, tdata_tag, _skel)
    fc = konteks_kisi.facet(fk, prm)
    tampil = _urutkan(fc["tampil"], urut)

    # Potong jadi satu halaman. Dihitung SESUDAH seluruh saringan dan urutan,
    # supaya "halaman 2" berarti halaman kedua dari yang sedang dilihat, bukan
    # dari dataset penuh.
    per = per_efektif(per_q, request)
    n_tampil = len(tampil)
    n_hal = max(1, -(-n_tampil // per))          # pembulatan ke atas
    hal = (dari_q - 1) // per + 1 if dari_q > 0 else hal_q
    # Nomor halaman di luar rentang DIJEPIT, bukan dijawab dengan halaman
    # kosong: datanya ada, nomornya yang salah, dan "tidak ada yang cocok" di
    # situ adalah jawaban yang keliru.
    hal = min(max(hal, 1), n_hal)
    mulai = (hal - 1) * per
    halaman = tampil[mulai:mulai + per]
    # Jejak "diedit <kapan> oleh <siapa>" per kartu. Dibaca HANYA untuk halaman
    # yang tampil supaya murah pada dataset puluhan ribu gambar.
    for it in halaman:
        it["meta"] = scanner.meta_simpan(it)
    # Hak tulis per gambar, HANYA untuk kartu yang benar-benar tampil. Tombol
    # "Latar" dulu dirender tanpa penjaga apa pun sementara rutenya menolak
    # lewat tolak_tulis: pelabel spesifik melihat tombol di setiap kartu,
    # menekannya, dan dijawab "gambar ini ditugaskan ke ...". Halaman Lihat dan
    # halaman job sudah menyerahkan hak ini ke templatnya sejak dulu.
    boleh_latar = {scanner.rp(it) for it in halaman
                   if not tugas.tolak_tulis(sess.src, sess.user, it["img"])}

    # Sidebar projek. Hanya untuk dataset yang ada di ruang kerja seseorang:
    # dataset yang dibuka langsung dari path server tidak punya halaman Unggah,
    # Anotasi, maupun Versi, dan menampilkan menunya berarti menawarkan empat
    # tautan yang semuanya berujung ke daftar projek.
    pr = None
    if svc_projek.pemilik_dari(settings.uploads_root, sess.src):
        pr = await asyncio.to_thread(svc_projek.konteks, sess.src,
                                     settings.uploads_root, sess.user)

    resp = templates.TemplateResponse(request, "index.html", {
        "boleh_latar": boleh_latar,
        # Jumlah GAMBAR per kelas, pasangan dari kelas_hitung (objek).
        "kelas_gambar": fc["kelas_gambar"],
        # Lingkup dataset yang sedang berlaku (di / belum / semua), dan
        # apakah projek ini memang tunduk aturan dataset. Folder dataset
        # bersama tidak punya konsep itu, jadi pilihannya tak ditawarkan.
        "dsf": dsf, "warisan": bool(hitung_ds.get("warisan")),
        "sess": sess,
        "pr": pr,
        "aktif": "dataset",
        # `n_luar` -- berapa gambar projek ini yang belum masuk dataset --
        # TIDAK lagi diserahkan. Ia mengukur pekerjaan pelabelan, dan halaman
        # ini memuat yang sudah selesai; angkanya ada di halaman Anotasi dan di
        # lencana sidebarnya, tempat pekerjaan itu benar-benar dikerjakan.
        "n_projek": hitung_ds["n_semua"],
        "local": is_local(request),
        "items": halaman,
        # Warna kelas pilihan projek untuk swatch chip kelas di kartu.
        "warna_peta": tdata.get("kelas_warna") or {},
        # Apakah ADA gambar bertemuan di halaman ini. Kalau tidak satu pun,
        # baris "temuan" yang biasa dicadangkan di tiap kartu dirapatkan (nol
        # tinggi) -- dataset yang bersih tak perlu menyisakan ruang kosong.
        # Dihitung dari halaman yang tampil supaya kartu sebaris tetap rata.
        "ada_temuan": any(i.get("issues") for i in halaman),
        "urut": urut,
        "urut_pilihan": i18n.Tpeta(URUT),
        "cari": cari,
        "n_tampil": n_tampil,
        # Paginasi. `mulai`/`akhir` sudah 1-berbasis supaya templatnya tidak
        # perlu menambah satu di dua tempat dan lupa di salah satunya.
        "per": per,
        "per_pilihan": PER_PILIHAN,
        "per_bawaan": PER_BAWAAN,
        "hal": hal,
        "n_hal": n_hal,
        "mulai": mulai + 1 if halaman else 0,
        "akhir": mulai + len(halaman),
        "severity": scanner.severity,
        "flt": f,
        "kelas": kelas,
        "tanpa": tanpa,
        # Nama tampil dari seluruh yang tercentang, dihitung di sini supaya
        # templatnya tidak perlu menggabungkan dua daftar yang bentuknya beda.
        "pilihan_nama": [i18n.T(TANPA_KELAS[t][0]) for t in tanpa] + list(kelas),
        "mode": mode,
        "tanpa_nama": {k: i18n.T(v[0]) for k, v in TANPA_KELAS.items()},
        "total": len(items),
        # Empat keadaan yang saling lepas dan jumlahnya pas `total`; itu yang
        # dipakai bilah kemajuan. n_sudah SENGAJA tumpang tindih dengan n_warn
        # dan n_bg — chip "Sudah dilabeli" memang memuat yang perlu dicek dan
        # yang ditandai latar — jadi ia tidak bisa dipakai sebagai potongan
        # bilah.
        "n_ok": fc["keadaan"]["sudah"] - fc["keadaan"]["issue"]
                - fc["keadaan"]["bg"],
        # Semua angka di bawah ber-FACET: dihitung atas hasil saringan lain
        # yang sedang aktif, bukan atas seluruh dataset.
        "n_warn": fc["keadaan"]["issue"],
        "n_stop": fc["keadaan"]["unlab"],
        "n_bg": fc["keadaan"]["bg"],
        # Hasil auto-label yang belum/sudah diperiksa manusia. Dihitung dari
        # field item perlu_dicek (ikut cache pindai, jadi gratis).
        "n_dicek": fc["keadaan"]["dicek"],
        "n_verif": fc["keadaan"]["verif"],
        "n_sudah": fc["keadaan"]["sudah"],
        # Dihitung dengan aturan yang SAMA seperti daftar kelas dan halaman
        # Lihat: instance pose dilipat jadi satu objek. Dulu ia menjumlah
        # BENTUK, jadi satu gambar court berisi satu objek dilaporkan 34.
        "n_obj": fc["n_obj_semua"],
        # Objek pada hasil saringan yang sedang tampil, bukan seluruh dataset.
        "n_obj_tampil": fc["n_obj_tampil"],
        # Penugasan: siapa pemilik tiap gambar, dan berapa jatahku. Kosong di
        # projek yang belum pernah dibagi, dan chip-nya pun tidak muncul.
        "tag_hitung": {"tag": fc["tag"], "flag": fc["flag"],
                       "batch": fc["batch"]},
        "tag_pilih": tag_pilih,
        "flag_pilih": flag_pilih,
        "batch_pilih": batch_q,
        # Menu Split hanya digambar kalau ada yang bisa dipilih. Dataset labelme
        # biasa tidak punya split sama sekali, dan dataset yang belum pernah
        # diaugmentasi tidak punya turunan; menu kosong di sana cuma satu
        # tombol lagi untuk dilewati.
        "split_hitung": fc["split"],
        "turunan_hitung": dict(sorted(fc["turunan"].items())),
        "split_pilih": split_pilih,
        "turunan_pilih": turunan_pilih,
        # `pelabel_dari` sendiri tidak lagi diserahkan: kartu tidak mencetak
        # cap pelabel lagi. Perhitungannya TETAP dipakai di bawah untuk
        # `ada_tugas`, yang menentukan muncul tidaknya saringan "Tugasku".
        "n_tugasku": fc["keadaan"]["tugasku"],
        # `n_jatah_projek` sendiri tidak diserahkan: sisa jatah disebutkan di
        # halaman Anotasi, bukan di sini. Hitungannya TETAP dipakai untuk
        # `ada_tugas`, yang menentukan muncul tidaknya saringan "Tugasku".
        "ada_tugas": bool(pelabel_dari) or bool(n_jatah_projek),
        "pemilik_projek": tdata["pemilik"],
        "kelas_hitung": fc["kelas_objek"],
        # Kenapa dataset ini tidak bisa ditambahi gambar. Dulu kalimat ini
        # menempel pada chip "Tambah gambar" yang dimatikan; chipnya sudah
        # tidak ada (memasukkan gambar dikerjakan lewat "Unggah data" di
        # sidebar), tetapi kalimatnya tetap perlu — justru untuk dataset yang
        # TIDAK punya sidebar, karena di sana tidak ada pintu unggah sama
        # sekali dan tanpa keterangan itu terbaca seperti fitur yang hilang.
        "tolak_tambah": tambah.boleh_ditambahi(
            sess.src, settings.uploads_root / safe_slug(sess.user)),
    })
    simpan_per(resp, per_q)
    return resp


def svc_tag_baca(src):
    from ..services import tag as svc_tag
    return svc_tag.baca(src)


@router.get("/view", response_class=HTMLResponse)
async def view(request: Request, path: str = "",
               sess: Session = Depends(current_session),
               settings: Settings = Depends(get_settings)):
    # Sama alasannya dengan halaman kanvas: yang ditampilkan harus keadaan
    # sekarang, bukan keadaan saat projek ini pertama dibuka sesi ini.
    await asyncio.to_thread(sess.segarkan)
    it = sess.find(path)
    if not it:
        return templates.TemplateResponse(
            request, "notfound.html", {"sess": sess},
            status_code=404)
    # Lingkup saringan kisi ikut dihormati di sini, sama seperti di kanvas.
    # Dulu halaman ini selalu menyusuri sess.items penuh: alur "saring Belum
    # diverifikasi -> Lihat -> panah kanan" putus di langkah kedua, mendarat di
    # gambar yang tidak ada di saringannya, dan "37 dari 204" menyebut posisi
    # di seluruh dataset alih-alih di 12 hasil yang sedang diperiksa.
    lingkup = konteks_kisi.baca(request.query_params)
    # Dua bentuk: '?...' untuk kembali ke kisi, '&...' untuk menempel sesudah
    # ?path= pada tautan pindah gambar.
    ctx_kisi = konteks_kisi.ke_query(lingkup, "?")
    ctx_nav = konteks_kisi.ke_query(lingkup, "&")
    # Daftarnya dibangun untuk SETIAP kunjungan dari kisi, bukan cuma yang
    # bersaringan. Penjaga lamanya menganggap kisi tanpa saringan berarti "tak
    # ada lingkup" lalu memakai seluruh isi projek -- padahal kisi Dataset tak
    # pernah menampilkan seluruh projek, bawaannya hanya isi dataset. Di prod
    # pada darma/sirsak-general itu selisih 1.217 gambar, dan halaman ini
    # menyebut "x dari 19383" untuk kisi berisi 18.166.
    #
    # Hasilnya dititipkan ke snapshot navigasi sesi dengan kunci yang SAMA
    # dengan yang dipakai kanvas. Tanpa itu, membangunnya ulang di tiap
    # kunjungan menambah 1,5 detik ke tiap pembukaan halaman Lihat; dengan
    # itu, kanvas dan halaman ini berbagi daftar yang sudah jadi -- dan
    # keduanya memang wajib memakai daftar yang sama.
    daftar = None
    nkunci = konteks_kisi.kunci_lingkup(lingkup)
    beku = sess.nav_ambil(nkunci)
    if beku is not None:
        daftar = [x for x in (sess.find(q) for q in beku["paths"])
                  if x is not None]
    else:
        with sess.lock:
            semua = list(sess.items)
        try:
            daftar = konteks_kisi.daftar_tampil(
                semua, sess.src, sess.user, settings.uploads_root, lingkup)
        except OSError:
            daftar = None
        if daftar is not None:
            sess.nav_simpan(nkunci, {
                "kunci": nkunci,
                "nama": [x["img"].name for x in daftar],
                "paths": [scanner.rp(x) for x in daftar]})
    with sess.lock:
        items = daftar if daftar is not None else sess.items
        # Identitas, BUKAN items.index(it): item memuat bentuk ber-`pts` array
        # numpy, dan list.index (pakai `==`) melempar "truth value of an array
        # is ambiguous". `it` objek yang sama dari sess.items (sess.find). Sama
        # alasannya dengan annotate._nav.
        i = next((j for j, x in enumerate(items) if x is it), -1)
        if i < 0:
            prev_it = next_it = None
            posisi = (0, len(items))
        else:
            prev_it = items[i - 1] if i > 0 else None
            next_it = items[i + 1] if i < len(items) - 1 else None
            posisi = (i + 1, len(items))

    from ..services import tag as svc_tag
    from ..services import tugas as svc_tugas

    tdata = svc_tag.baca(sess.src)
    kunci = svc_tag.kunci_gambar(sess.src, it["img"])
    # Siapa yang ditugaskan melabeli gambar ini. Dulu ini dicetak sebagai cap
    # di sudut gambar tiap kartu grid, dan di sana ia mengganggu: kartu jadi
    # ramai justru di bagian yang dipakai orang memeriksa fotonya. Tempatnya
    # di sini, sebaris dengan keterangan lain tentang satu gambar.
    tugas_data = svc_tugas.baca_projek(sess.src, settings.uploads_root)

    # "Objek per kelas": satu INSTANCE pose (titik-titik ber-group_id sama) =
    # SATU objek, kelasnya dari KOTAK bbox-nya ("court"), bukan tiap keypoint
    # dihitung kelas tersendiri. Tanpa ini projek keypoint tampil sebagai
    # "34 objek · 34 kelas" berisi slot titik 01..33 — padahal di gambar cuma
    # ADA SATU court. Bentuk tanpa group (objek biasa) tetap dihitung per bentuk
    # seperti dulu. Kelas instance jatuh ke skeleton.kelas, lalu "objek", kalau
    # instance-nya kebetulan tak punya kotak (mis. pose berbasis hull).
    skel_kelas = str(((tugas_data.get("skeleton") or {}).get("kelas") or "")).strip()
    hitung, n_obj = scanner.objek_per_kelas(it, skel_kelas)

    return templates.TemplateResponse(request, "view.html", {
        "sess": sess, "local": is_local(request), "it": it,
        "sev": scanner.severity(it), "prev_it": prev_it, "next_it": next_it,
        "posisi": posisi, "hitung": dict(sorted(hitung.items())), "n_obj": n_obj,
        "ctx_kisi": ctx_kisi, "ctx_nav": ctx_nav,
        "tag": svc_tag.untuk(tdata, kunci),
        "pelabel": ("" if tugas_data["warisan"]
                    else svc_tugas.pelabel_gambar(tugas_data, kunci)),
        # Menandai gambar itu MENULIS keterangan tentangnya, jadi ia tunduk
        # pada aturan yang sama dengan menyunting labelnya.
        "boleh_tag": not svc_tugas.tolak_tulis(sess.src, sess.user, it["img"]),
        # Warna kelas pilihan projek untuk daftar kelas di panel kanan.
        "warna_peta": tugas_data.get("kelas_warna") or {},
    })


@router.get("/thumb")
async def thumb(request: Request, path: str = "", s: int = 320,
                v: str = "", sess: Session = Depends(current_session)):
    it = sess.find(path)
    if not it:
        return Response(status_code=404)
    side = min(max(s, THUMB_MIN), THUMB_MAX)

    # ETag dari nama berkas thumbnail, yang sudah memuat kunci ISI gambar dan
    # anotasinya (render.nama_thumb): ia berubah tepat ketika thumbnailnya
    # berubah, dan tidak ketika yang lain. Itu yang membuat cache agresif aman
    # walau URL `/thumb?path=...` tetap sama sesudah anotasi disunting.
    #
    # Kenapa ini penting: satu halaman job/grid memuat puluhan thumbnail, dan
    # menggulir bolak-balik atau pindah halaman lalu kembali memintanya lagi.
    # Dengan ETag, peramban cukup bertanya "masih sama?" dan server menjawab
    # 304 tanpa mengirim ulang satu byte gambar pun — jauh lebih murah daripada
    # mengirim ulang JPEG-nya, dan itulah yang membuat halaman terasa ringan
    # pada kunjungan kedua.
    etag = '"' + render.nama_thumb(it, side).rsplit(".", 1)[0] + '"'

    # Dua perilaku cache, ditentukan ADA-TIDAKNYA `v` di URL.
    #
    # Tanpa `v` URL-nya tetap sama selamanya, jadi satu-satunya yang aman
    # adalah menyuruh peramban bertanya ulang tiap kali. Itu benar, tetapi
    # pada grid berisi ratusan gambar berarti ratusan perjalanan bolak-balik
    # SETIAP halaman dibuka, walau tak ada satu pun yang berubah.
    #
    # Dengan `v` (lihat render.kunci_cache_thumb) URL-nya berubah sendiri
    # begitu gambar atau anotasinya berubah. URL lama tak akan pernah diminta
    # lagi, jadi menyimpannya setahun TIDAK mungkin menampilkan yang basi --
    # dan peramban berhenti bertanya sama sekali. `immutable` membuatnya tidak
    # bertanya ulang bahkan saat halaman dimuat ulang paksa.
    #
    # Nilai `v` TIDAK dipakai memilih isi: isinya tetap ditentukan item dan
    # `side`. Ia murni kunci cache, jadi nilai yang salah atau usang paling
    # jauh hanya membuat peramban menyimpan di laci yang berbeda.
    cc = ("private, max-age=31536000, immutable" if v
          else "private, no-cache")
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={
            "ETag": etag, "Cache-Control": cc})

    # Sumbernya bisa terhapus/terpindah di tengah churn (buang ke sampah,
    # re-ekstraksi) -> pembuatan thumbnail atau pembacaannya gagal. 404 bersih,
    # bukan 500: satu thumbnail hilang tak boleh menjatuhkan seluruh halaman grid.
    # Thumbnail MENGGAMBAR anotasinya di atas gambar, jadi ia butuh geometri --
    # dan geometri sengaja tidak ikut dibongkar dari cache pindai supaya buka
    # projek tetap cepat. Grid meminta puluhan thumbnail beberapa ratus
    # milidetik sesudah projek terbuka, jauh sebelum utas latar selesai
    # mengisinya, dan tanpa baris ini render.py:271 melempar KeyError: seluruh
    # kotak preview kosong di tab Dataset. Satu item, satu berkas; sesudah
    # terisi, panggilan ini tak berbuat apa-apa.
    await asyncio.to_thread(sess.pastikan_geometri_item, it)
    try:
        tp = await asyncio.to_thread(render.thumb_path, sess, it, side)
        if not tp:
            return Response(status_code=404)
        isi = tp.read_bytes()
    except OSError:
        return Response(status_code=404)
    return Response(isi, media_type="image/jpeg",
                    headers={"ETag": etag, "Cache-Control": cc})


@router.post("/markbg")
async def mark_bg(path: str = "", sess: Session = Depends(current_session_api)):
    return _set_bg(sess, path, True)


@router.post("/unmarkbg")
async def unmark_bg(path: str = "", sess: Session = Depends(current_session_api)):
    return _set_bg(sess, path, False)


def _set_bg(sess: Session, path: str, on: bool):
    it = sess.find(path)
    if not it:
        return {"ok": False, "error": i18n.T("berkas tidak dikenal di dataset ini")}
    # Menandai latar itu MENULIS anotasi (berkas dengan shapes kosong), jadi ia
    # tunduk pada aturan yang sama dengan menyimpan bentuk.
    tolak = tugas.tolak_tulis(sess.src, sess.user, it["img"])
    if tolak:
        return {"ok": False, "error": tolak}
    try:
        with sess.lock:
            if on:
                annotations.mark_background(it)
                msg = "ditandai sebagai latar"
            else:
                annotations.unmark_background(it)
                msg = "tanda latar dilepas"
            sess.drop_thumbs_for(it)
    except Menolak as e:
        return {"ok": False, "error": str(e)}
    except OSError as e:
        return {"ok": False, "error": str(e)[:90]}
    # Sesi lain memegang salinan isi projek ini; tanpa penanda, papan kemajuan
    # mereka membeku di angka sebelum perubahan ini.
    from ..session import tandai_berubah
    tandai_berubah(sess.src, it["img"])
    return {"ok": True, "msg": msg}


@router.post("/open", dependencies=[Depends(require_local)])
async def open_in_anylabeling(path: str = "",
                              sess: Session = Depends(current_session_api),
                              settings: Settings = Depends(get_settings)):
    """Jalankan AnyLabeling di mesin server — hanya untuk akses lokal."""
    it = sess.find(path)
    if not it:
        return {"ok": False, "error": i18n.T("berkas tidak dikenal di dataset ini")}
    try:
        anylabeling.launch(sess, it["img"])
    except FileNotFoundError:
        return {"ok": False,
                "error": i18n.T(
                    "perintah '%(a1)s' tidak ditemukan",
                    a1=f'{settings.anylabeling}')}
    except OSError as e:
        return {"ok": False, "error": str(e)[:90]}
    msg = (i18n.T("folder dibuka — pakai A / D untuk pindah gambar")
           if settings.open_mode == "dir" else it["img"].name)
    return {"ok": True, "msg": msg}

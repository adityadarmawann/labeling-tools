"""
Halaman anotasi: kanvas di browser.

Tata letaknya mengikuti AnyLabeling — toolbar alat di kiri, kanvas di tengah,
panel Labels / Objects / Files di kanan — supaya yang sudah biasa dengan
aplikasi desktopnya tidak perlu belajar ulang.

Yang ditulis ke disk tetap `.json` labelme, jadi satu dataset bisa dibuka
bergantian di web ini dan di AnyLabeling desktop tanpa konversi.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

import bisect

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from ..config import Settings, get_settings
from ..deps import current_session, current_session_api, is_local, bodi_json
from ..services import (annotations, autolabel, konteks_kisi, scanner, tag,
                        tugas)
from ..services.autolabel import GpuPenuh, TidakAdaObjek
from ..session import Session
from ..log import catat
from ..templating import templates
from .. import i18n

log = catat("labelapp.anotasi")

router = APIRouter(tags=["annotate"])

LABELME_VERSION = "0.4.36"

MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
        ".bmp": "image/bmp", ".webp": "image/webp",
        ".tif": "image/tiff", ".tiff": "image/tiff"}


def daftar_kelas(sess: Session) -> list[str]:
    """Kelas yang sudah dipakai + kelas STARTER projek + kelas tambahan setelan.

    kelas_awal (starter per-projek, mis. set Basket) membuat taksonomi muncul di
    dropdown SEBELUM satu objek pun dilabeli. Projek tanpa starter -> [] -> sama
    persis seperti perilaku lama."""
    dipakai = {str(s["label"]).strip() for it in sess.items for s in it["shapes"]
               if s["label"] is not None and str(s["label"]).strip()}
    awal: set[str] = set()
    if sess.src:
        try:
            awal = set(tugas.baca(Path(sess.src)).get("kelas_awal") or [])
        except OSError:
            awal = set()
    return sorted(dipakai | awal | set(sess.settings.extra_labels))


def _hitung_kelas(sess) -> dict:
    """Berapa objek memakai tiap kelas -- supaya kanvas tahu kelas mana yang
    AMAN dibuang dari daftar (0 objek) dan mana yang masih dipakai."""
    h: dict[str, int] = {}
    for it in sess.items:
        for s in it["shapes"]:
            n = str(s["label"]).strip() if s["label"] is not None else ""
            if n:
                h[n] = h.get(n, 0) + 1
    return h


def kelas_resmi(sess: Session) -> list[str]:
    """
    Daftar kelas yang DIDEKLARASIKAN dataset — dari data.yaml atau classes.txt.

    Dibedakan dari `daftar_kelas`, yang hanya mengumpulkan nama yang kebetulan
    sudah dipakai. Pembedaan itu yang memungkinkan kanvas menahan salah ketik:
    tanpa daftar resmi, "Botol" dan "botol" sama-sama tampak sah karena
    dua-duanya "sudah dipakai" begitu satu objek terlanjur diberi nama itu.

    Kosong untuk dataset labelme yang memang tidak mendeklarasikan kelas; di
    situ penahanan tidak berlaku dan hanya kemiripan nama yang diperingatkan.
    """
    return [str(n).strip() for _, n in sorted(sess.names.items()) if str(n).strip()]


# Field tingkat atas dan per-bentuk yang memang milik kita. Sisanya dianggap
# titipan AnyLabeling dan harus dikembalikan apa adanya saat menyimpan.
KUNCI_ATAS = {"version", "flags", "shapes", "imagePath", "imageData",
              "imageHeight", "imageWidth", "pelabel", "disunting", "perlu_dicek"}
# `perlu_dicek`: ditulis auto-label (prelabel/autolabel_zero) = "hasil AI, belum
# diverifikasi". Masuk KUNCI_ATAS supaya saat manusia MENYIMPAN gambar ini, field
# itu TIDAK dikembalikan (isi dibangun ulang tanpa menyetelnya) -> otomatis
# bersih: menyimpan manual = sudah diverifikasi.
# `pelabel` + `disunting`: siapa yang terakhir menyimpan anotasi gambar ini dan
# kapan (epoch detik). Dicatat supaya grid & kanvas bisa menampilkan "diedit
# <kapan> oleh <siapa>" tanpa menebak dari pemilik job (gambar bisa pindah job,
# dan pemilik/editor pun bisa menyunting gambar pelabel lain).
# `description` SENGAJA tidak ada di sini. Ia milik labelme 5.x dan
# X-AnyLabeling, kanvas kita tidak pernah menyuntingnya, jadi biarkan ia lewat
# jalur titipan seperti field asing lainnya. Dulu ia terdaftar di sini —
# dikeluarkan dari titipan, lalu tidak pernah ditulis kembali — sehingga seluruh
# deskripsi per objek hilang pada penyimpanan pertama dari web.
KUNCI_BENTUK = {"label", "text", "points", "group_id", "shape_type", "flags"}


def baca_mentah(jp: Path) -> dict:
    """Isi .json apa adanya, untuk mempertahankan field yang tidak kita pakai."""
    if not jp.exists():
        return {}
    try:
        d = json.loads(jp.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def selamatkan_rusak(jp: Path) -> str:
    """
    Sisihkan berkas anotasi yang tidak bisa dibaca, sebelum ditimpa.

    Penyimpanan menulis ulang SELURUH berkas. Kalau isinya tidak bisa dibaca,
    seluruh field yang biasanya dipertahankan hilang — dan bersamanya hilang
    pula satu-satunya kesempatan memperbaikinya dengan tangan. Berkasnya sudah
    rusak, jadi tidak ada yang bisa diselamatkan otomatis; yang bisa dilakukan
    cuma tidak ikut menghapusnya.

    Mengembalikan nama berkas cadangannya, atau "" kalau tidak ada yang perlu
    disisihkan.
    """
    if not jp.is_file():
        return ""
    try:
        isi = json.loads(jp.read_text(encoding="utf-8"))
        if isinstance(isi, dict):
            return ""
    except (OSError, json.JSONDecodeError):
        pass
    cadangan = jp.with_suffix(f".json.rusak-{int(time.time())}")
    try:
        jp.replace(cadangan)
    except OSError:
        return ""
    log.warning("berkas anotasi rusak disisihkan: %s -> %s", jp, cadangan.name)
    return cadangan.name


def bentuk_untuk_kanvas(it: dict, mentah: dict) -> list[dict]:
    """
    Bentuk hasil pindai -> bentuk siap dikirim ke JavaScript.

    Field yang tidak dikenali kanvas (difficult, attributes, kie_linking, ...)
    dibawa serta sebagai `titipan` supaya bisa dikembalikan utuh saat disimpan.
    Tanpa ini, berkas yang dibuat di AnyLabeling akan kehilangan datanya begitu
    disimpan ulang dari web — kerusakan yang tidak terlihat sampai terlambat.
    """
    asli = mentah.get("shapes") or []
    out = []
    for i, s in enumerate(it["shapes"]):
        # Nomor urut DI BERKAS, bukan di daftar hasil pindai. Pemindai boleh
        # melewati bentuk yang tidak bisa digambar, dan begitu itu terjadi kedua
        # nomor tidak lagi sama.
        j = s.get("idx", i)
        a = asli[j] if j < len(asli) and isinstance(asli[j], dict) else {}
        out.append({
            "label": "" if s["label"] is None else str(s["label"]),
            "shape_type": s["type"],
            # Titik ASLI, bukan yang sudah dimekarkan untuk digambar. Dulu di
            # sini dipakai `s["pts"]`, sehingga rectangle 2 titik buatan
            # AnyLabeling berubah jadi 4 titik lalu tersimpan begitu — dan
            # berkasnya tidak bisa dibuka lagi di desktop, karena shape.py:160
            # di sana menuntut rectangle tepat 1 atau 2 titik.
            "points": s.get("pts_asli")
                      or [[float(x), float(y)] for x, y in s["pts"].tolist()],
            # Untuk dataset YOLO, group_id/teks/flag sudah digabungkan pemindai
            # dari cadangan .json dengan penjagaan jumlah bentuk; nilai itu yang
            # dipakai. Untuk labelme, diambil langsung dari berkasnya.
            "text": s.get("text", a.get("text", "")) or "",
            "group_id": s.get("group_id", a.get("group_id")),
            "flags": s.get("flags") or a.get("flags") or {},
            "titipan": s.get("titipan")
                       or {k: v for k, v in a.items() if k not in KUNCI_BENTUK},
        })
    return out


def _kunci_nav(job, saring, dsf, kelas, latar, cari="", urut="nama",
               tag=(), batch="", flag=()):
    """Kunci konteks navigasi: job + semua filter yang membentuk subsetnya.

    SEMUANYA ikut, dan tiap kali satu tertinggal akibatnya sama: snapshot basi
    dipakai ulang, jadi panah kiri/kanan menyusuri daftar yang lama sementara
    layar sudah menunjukkan yang baru. Cari dan urutan pernah tertinggal;
    tag dan unggahan ditambahkan bersama saringannya.
    """
    return (job or "", saring, dsf,
            tuple(sorted(str(k) for k in (kelas or ()))), bool(latar),
            str(cari or ""), str(urut or "nama"),
            tuple(sorted(str(t) for t in (tag or ()))), str(batch or ""),
            tuple(sorted(str(t) for t in (flag or ()))))




def _subset_kisi(sess: Session, kisi: dict, uploads_root):
    """Gambar yang BENAR-BENAR tampil di kisi Dataset untuk saringan `kisi`.

    Dua langkahnya sama persis dengan rute kisi: isi dataset dulu
    (saring_dataset), baru saringan tampilan. Melewatkan langkah pertama
    membuat panah kanvas keluar dari dataset ke gambar yang di halaman itu
    memang tidak ada.
    """
    with sess.lock:
        items = list(sess.items)
    try:
        return konteks_kisi.daftar_tampil(items, sess.src, sess.user,
                                          uploads_root, kisi)
    except OSError:
        return None


def _nav(sess: Session, it: dict, *, job: str = "", saring: str = "semua",
         dsf: str = "semua", kelas=(), latar: bool = False, uploads_root=None,
         bekukan: bool = False, kisi: dict | None = None,
         cari: str = "", urut: str = "nama", perlu_daftar: bool = True,
         tag=(), batch: str = "", flag=()):
    """(prev_it, next_it, posisi, daftar) untuk panah kiri/kanan kanvas.

    Kalau `job` diberi, navigasi dibatasi ke subset penugasan itu yang cocok
    filter (mis. "belum dianotasi") -- subset yang SAMA dengan grid job. Subset
    itu DIBEKUKAN di sesi (sess.nav_ambil/nav_simpan) saat masuk labeler (bekukan=True di
    /label), lalu panah kiri/kanan (/api/label-data) memakai snapshot yang sama.
    Dengan begitu melabeli SATU gambar tidak membuatnya keluar dari daftar lalu
    nomor "1/600" menyusut dan posisi hilang -- daftar tetap 600 sampai keluar
    ke papan lalu buka lagi (bekukan ulang). Tanpa `job`, seluruh isi projek
    (kanvas dibuka dari grid Dataset / /view). `daftar` juga mengisi panel Files.

    `perlu_daftar=False` melewati pembangunan `daftar` itu. Yang membutuhkannya
    hanya /label, yang memang mengirim panel Files sekali saat halaman dibuka.
    /api/label-data MEMBUANGNYA, dan membangunnya tetap mahal: tiap path di
    snapshot diselesaikan lewat sess.find, dan find memanggil Path.resolve
    yang satu syscall. Diukur pada projek prod darma/coca-cola (24.827
    gambar): 23 mikrodetik per berkas, 572 ms hanya untuk resolve, 1.166 ms
    untuk seluruh pembangunan daftarnya. Pada 1 Desember 2026 median
    /api/label-data yang tercatat lambat adalah 1,93 detik, dan inilah
    sebagian besar isinya -- pekerjaan yang hasilnya langsung dibuang.
    """
    if job and sess.src is not None:
        kunci = _kunci_nav(job, saring, dsf, kelas, latar, cari, urut,
                           tag, batch, flag)
        beku = sess.nav_ambil(kunci)
        if bekukan or beku is None:
            with sess.lock:
                items = list(sess.items)
            try:
                data = tugas.baca_projek(sess.src, uploads_root)
                daftar0 = tugas.gambar_konteks_job(
                    items, data, sess.src, job, saring=saring, dsf=dsf,
                    kelas=list(kelas), latar=latar, cari=cari, urut=urut,
                    tag=list(tag), batch=batch, flag=list(flag))
            except OSError:
                daftar0 = None
            if daftar0 is not None:
                beku = {"kunci": kunci,
                        "nama": [x["img"].name for x in daftar0],
                        "paths": [scanner.rp(x) for x in daftar0]}
                sess.nav_simpan(kunci, beku)
            else:
                sess.nav_simpan(kunci, None)
                beku = None
        if beku is not None:
            nama, paths = beku["nama"], beku["paths"]
            daftar = ([x for x in (sess.find(p) for p in paths) if x is not None]
                      if perlu_daftar else [])
            # Posisi lewat PETA path, bukan pencarian biner atas nama. Kisi job
            # kini punya delapan urutan dan hanya satu di antaranya urut nama;
            # pencarian biner atas daftar yang tak terurut nama memberi
            # tetangga yang salah tanpa suara. Gambar yang sedang dibuka TETAP
            # di snapshot walau sudah dilabeli, jadi maju/mundur tetap stabil
            # dan jumlahnya tak menyusut.
            _pos = beku.get("pos")
            if _pos is None:
                _pos = beku["pos"] = {q: j for j, q in enumerate(paths)}
            i = _pos.get(scanner.rp(it), -1)
            ada = i >= 0
            if not ada:
                # Tak ada di snapshot (mis. dibuka dari luar subset): sisipkan
                # pada posisi urut nama supaya panahnya tetap masuk akal.
                i = bisect.bisect_left(nama, it["img"].name)

            def _it(idx):
                return sess.find(paths[idx]) if 0 <= idx < len(paths) else None

            prev_it = _it(i - 1) if i > 0 else None
            if ada:
                next_it = _it(i + 1)
                posisi = (i + 1, len(nama))
            else:
                next_it = _it(i)
                posisi = (i, len(nama))
            return prev_it, next_it, posisi, daftar
    # Lingkup KISI Dataset. Dulu cabang ini tak ada sama sekali: membuka
    # gambar dari kisi yang sedang disaring membuat panah kiri/kanan menyusuri
    # SELURUH projek. Terukur: kisi menampilkan 00, 02, 04 sementara kanvas
    # melompat dari 00 ke 01 -- gambar yang bahkan tidak ada di saringannya.
    # Masuk ke sini untuk SETIAP permintaan yang datang dari kisi Dataset,
    # bukan cuma yang bersaringan. Dulu penjaganya ada_lingkup(), yang
    # menganggap kisi tanpa saringan berarti "tak ada lingkup" lalu
    # menjatuhkan navigasi ke SELURUH isi projek. Padahal kisi Dataset tak
    # pernah menampilkan seluruh projek: bawaannya hanya isi dataset.
    # Terukur di prod pada darma/sirsak-general: kisi menampilkan 18.166
    # gambar, kanvas menyebut "1 / 19383". Selisih 1.217 itu gambar yang
    # memang tak ada di layar, dan panah kanan menyusurinya.
    if kisi and sess.src is not None:
        kunci = konteks_kisi.kunci_lingkup(kisi)
        beku = sess.nav_ambil(kunci)
        if bekukan or beku is None:
            daftar0 = _subset_kisi(sess, kisi, uploads_root)
            if daftar0 is not None:
                beku = {"kunci": kunci,
                        "nama": [x["img"].name for x in daftar0],
                        "paths": [scanner.rp(x) for x in daftar0]}
                sess.nav_simpan(kunci, beku)
            else:
                sess.nav_simpan(kunci, None)
                beku = None
        if beku is not None:
            paths = beku["paths"]
            daftar = ([x for x in (sess.find(q) for q in paths) if x is not None]
                      if perlu_daftar else [])
            # Posisi dicari lewat PATH, bukan bisect atas nama: kisi punya
            # delapan urutan (terbaru dilabeli, objek terbanyak, ...) dan hanya
            # satu di antaranya urut nama. Pencarian biner atas daftar yang tak
            # terurut nama memberi tetangga yang salah tanpa suara.
            posisi_dari = {q: j for j, q in enumerate(paths)}
            i = posisi_dari.get(scanner.rp(it), -1)

            def _ambil(idx):
                return sess.find(paths[idx]) if 0 <= idx < len(paths) else None

            if i < 0:                       # tak ada di subset (mis. baru lolos saring)
                return None, None, (0, len(paths)), daftar
            return (_ambil(i - 1), _ambil(i + 1), (i + 1, len(paths)), daftar)

    # daftar penuh (tanpa job, tanpa lingkup kisi, atau job tak dikenal)
    with sess.lock:
        items = list(sess.items)
    # Cari lewat IDENTITAS, bukan items.index(it): tiap item memuat bentuk
    # ber-`pts` array numpy, dan list.index memakai `==` yang melempar pada
    # numpy ("truth value of an array is ambiguous"). `is` menghindarinya.
    i = next((j for j, x in enumerate(items) if x is it), -1)
    if i < 0:
        return None, None, (0, len(items)), items
    prev_it = items[i - 1] if i > 0 else None
    next_it = items[i + 1] if i < len(items) - 1 else None
    return prev_it, next_it, (i + 1, len(items)), items


@router.get("/label", response_class=HTMLResponse)
async def halaman(request: Request, path: str = "",
                  job: str = "", saring: str = "semua", dsf: str = "semua",
                  c: list[str] = Query(default=[]), bg: int = 0,
                  q: str = "", s: str = "nama",
                  sess: Session = Depends(current_session),
                  settings: Settings = Depends(get_settings)):
    # Isi projek dipindai sekali lalu dipakai dari ingatan sesi. Di halaman ini
    # itu bukan sekadar angka yang basi: orang membuka gambar, melihat anotasi
    # versi lama, menyuntingnya, lalu menyimpan — dan pekerjaan orang lain yang
    # ditulis di antaranya tertimpa oleh dasar yang sudah usang. Murah kalau
    # tidak ada yang berubah: yang menaikkan penandanya cuma penulisan
    # sungguhan.
    # Belum ada projek yang dibuka (mis. sesudah login / restart prod yang
    # mengosongkan sesi): arahkan ke pemilih projek -- sama seperti route lain
    # (/latih, /tugas, /unggah) -- bukan 404 buntu yang membuat orang mengira
    # tautannya rusak.
    if sess.src is None:
        return RedirectResponse("/pilih", status_code=303)
    await asyncio.to_thread(sess.segarkan)
    if not sess.items:
        return templates.TemplateResponse(request, "notfound.html", {"sess": sess},
                                          status_code=404)
    # Path kosong berarti "buka yang pertama", dan itu memang dipakai. Path
    # yang DISEBUT tetapi tidak dikenal beda perkara: diam-diam membuka gambar
    # lain membuat orang menyunting gambar yang bukan yang diklik. /view sudah
    # menjawab 404 untuk hal yang sama.
    it = sess.find(path) if path else sess.items[0]
    if it is None:
        return templates.TemplateResponse(request, "notfound.html", {"sess": sess},
                                          status_code=404)
    # Geometri dipisahkan dari cache pindai supaya membuka projek tetap cepat,
    # lalu diisi kembali oleh utas latar. Halaman ini bisa tiba SEBELUM utas itu
    # selesai -- dan memang tiba, sebab orang menekan "Perbaiki" lalu langsung
    # sampai di sini. Tanpa baris ini, bentuknya datang tanpa `pts` dan
    # bentuk_untuk_kanvas melempar KeyError: 1.520 "Internal Server Error" di
    # produksi sejak 18 Desember 2026. Satu item saja, jadi ongkosnya satu
    # berkas, bukan 4,78 detik milik seluruh projek.
    await asyncio.to_thread(sess.pastikan_geometri_item, it)
    mentah = baca_mentah(it["img"].with_suffix(".json"))
    # Masuk labeler = BEKUKAN snapshot navigasi untuk konteks ini (job+filter).
    # Panah berikutnya (/api/label-data) memakai snapshot yang sama sampai keluar
    # lalu masuk lagi -> jumlah "1/600" tak menyusut saat melabeli.
    # Tag dan unggahan dibaca dari `kisi`, yang memang sudah mem-parse tg/bt.
    # Satu kosakata untuk dua halaman: kisi Dataset dan halaman job memakai
    # nama parameter yang sama, jadi label.js tak perlu daftar kunci kedua.
    lingkup = konteks_kisi.baca(request.query_params)
    prev_it, next_it, posisi, daftar = _nav(
        sess, it, job=job, saring=saring, dsf=dsf, kelas=c, latar=bool(bg),
        uploads_root=settings.uploads_root, bekukan=True,
        cari=q, urut=s, kisi=lingkup,
        tag=lingkup["tag"], batch=lingkup["batch"], flag=lingkup["flag"])
    # `split` ikut dikirim: pada ekspor Roboflow, nama berkas yang sama bisa
    # muncul di train/valid/test sebagai baris yang tampak kembar, dan tanpa
    # penandanya orang tidak tahu mana yang sedang dibuka.
    berkas = [{"nama": x["img"].name, "path": scanner.rp(x),
               "n": len(x["shapes"]), "sev": scanner.severity(x),
               "split": x.get("split", "")} for x in daftar]

    # Hak sunting gambar INI, dihitung sekali di server. Kanvas yang membiarkan
    # orang menggambar lalu menolak saat Simpan ditekan membuang pekerjaannya;
    # yang jujur sejak dibuka tidak.
    tolak = tugas.tolak_tulis(sess.src, sess.user, it["img"]) if sess.src else ""

    # Template skeleton (keypoint) projek + hak mengelolanya. Pelabel butuh
    # nama/urutan keypoint untuk melabeli; hanya pemilik yang menyunting
    # templatnya (editor dibuka dari kanvas kalau boleh_kelola).
    tdata = (await asyncio.to_thread(tugas.baca_projek, sess.src,
                                     settings.uploads_root)
             if sess.src else tugas.kosong())
    skeleton = tdata.get("skeleton") or {}
    boleh_kelola = tugas.boleh_kelola(tdata, sess.user)
    # Hak MEMBUANG gambar, dan sengaja dibaca dari fungsi yang SAMA dengan
    # yang dipakai /api/tugas/hapus-gambar. Tombol yang dirender dengan
    # penjaga sendiri selalu berakhir sama: ia tampil untuk orang yang
    # rutenya tolak, lalu satu-satunya kabar yang ia terima adalah pesan
    # galat sesudah menekannya.
    boleh_buang = tugas.boleh_unggah(tdata, sess.user)
    # Warna kelas pilihan projek + apakah pemakai ini boleh menggantinya
    # (pemilik atau Editor — warna identitas itu keputusan tingkat projek).
    kelas_warna = tdata.get("kelas_warna") or {}
    boleh_warna = tugas.boleh_bagi(tdata, sess.user)

    # Berkas anotasi yang tidak bisa dibaca HARUS disebut di layar. Tanpa itu
    # kanvasnya terbuka dengan nol objek dan status "siap" — tidak ada satu pun
    # tanda bahwa berkasnya rusak — lalu orang melabeli dari nol dan
    # menyimpannya, dan berkas lamanya hilang tanpa pernah dilihat siapa pun.
    rusak = "berkas anotasi rusak" in (it.get("issues") or [])
    # Hasil auto-label yang belum diverifikasi manusia. severity() TIDAK bisa
    # melihat ini: hasil AI yang mulus severity-nya "ok", persis seperti
    # pekerjaan manusia yang sudah diperiksa, jadi tanpa flag ini labeler
    # membuka 150 gambar hasil AI tanpa satu pun tanda bahwa belum ada manusia
    # yang menyetujuinya.
    perlu_dicek = bool(it.get("perlu_dicek"))
    return templates.TemplateResponse(request, "label.html", {
        "anotasi_rusak": rusak,
        "perlu_dicek": perlu_dicek,
        "boleh_ubah": not tolak,
        "alasan_tolak": tolak,
        "sess": sess,
        "local": is_local(request),
        "it": it,
        "posisi": posisi,
        "prev_path": scanner.rp(prev_it) if prev_it else "",
        "next_path": scanner.rp(next_it) if next_it else "",
        "kelas": daftar_kelas(sess),
        "kelas_resmi": kelas_resmi(sess),
        # Kelas STARTER projek yang tersimpan (kelas_awal). Dikirim supaya kanvas
        # bisa MENAMBAHKANNYA saat pemilik mengetik kelas baru -- tanpa ini,
        # kelas yang diketik tapi belum dipakai melabeli hilang saat refresh.
        "kelas_awal": (sorted(tugas.baca(Path(sess.src)).get("kelas_awal") or [])
                       if sess.src else []),
        # Jumlah objek per kelas -> kanvas menampilkan tombol hapus hanya untuk
        # kelas yang belum dipakai (aman dibuang dari daftar tanpa ubah data).
        "kelas_hitung": _hitung_kelas(sess),
        "bentuk": bentuk_untuk_kanvas(it, mentah),
        # Flag bawaan selalu tampil dengan nilai false lalu ditimpa isi berkas —
        # persis label_widget.py:2187-2192. Tanpa daftar bawaan, nama flag harus
        # diketik ulang persis di tiap gambar dan satu salah ketik diam-diam
        # membuat dua flag berbeda.
        "flags_gambar": {**dict.fromkeys(sess.settings.flags, False),
                         **(mentah.get("flags") or {})},
        # other_data["image_text"] (label_widget.py:1699): catatan tingkat
        # GAMBAR, berbeda dari catatan per objek.
        "teks_gambar": mentah.get("image_text") or "",
        "berkas": berkas,
        "sam": autolabel.info(),
        # Template keypoint projek + hak ubah (editor template owner-only).
        "skeleton": skeleton,
        "boleh_kelola": boleh_kelola,
        "boleh_buang": boleh_buang,
        # Format anotasi projek -> alat DEFAULT di labeler (kotak/kerangka/poligon).
        "jenis_anotasi": tdata.get("jenis_anotasi") or "",
        # Siapa yang TERAKHIR menyimpan anotasi gambar ini & kapan (epoch detik),
        # ditampilkan kecil di kepala kanvas. Kosong kalau belum pernah disimpan.
        "pelabel_terakhir": str(mentah.get("pelabel") or ""),
        "disunting": int(mentah.get("disunting") or 0),
        # Warna identitas kelas pilihan projek + hak menggantinya (kanvas
        # memakai ini untuk swatch + pemilih warna).
        "kelas_warna": kelas_warna,
        "boleh_warna": boleh_warna,
    })


@router.get("/api/label-data")
async def label_data(request: Request, path: str = "", job: str = "",
                     saring: str = "semua", dsf: str = "semua",
                     c: list[str] = Query(default=[]), bg: int = 0,
                     q: str = "", s: str = "nama",
                     sess: Session = Depends(current_session),
                     settings: Settings = Depends(get_settings)):
    """
    Data SATU gambar untuk kanvas — anotasi, tetangga, posisi — sebagai JSON.

    Padanan ringan /label: kanvas memakainya untuk pindah gambar TANPA memuat
    ulang halaman. Yang tidak berubah antar gambar di projek yang sama (daftar
    berkas 1,4 MB pada projek besar, daftar kelas, setelan SAM) sengaja TIDAK
    ikut — itu sudah ada di peramban sejak halaman pertama dibuka, dan mengirim
    ulangnya tiap pindah gambar justru yang membuat panah terasa lama.

    `job`+filter (kalau ada) membatasi prev/next ke gambar penugasan itu yang
    cocok filter — dihitung ULANG tiap pindah, jadi begitu satu gambar dilabeli
    ia keluar dari subset "belum dianotasi" dengan sendirinya.
    """
    await asyncio.to_thread(sess.segarkan)
    it = sess.find(path) if path else (sess.items[0] if sess.items else None)
    if it is None:
        return {"ok": False, "error": i18n.T("gambar tidak ada di dataset ini")}
    # Jaminan yang sama dengan /label, dan memang harus ada DI SINI juga:
    # inilah jalur yang dipakai panah kiri/kanan di kanvas, jadi ia justru
    # dipanggil jauh lebih sering daripada halamannya sendiri. Tanpa baris ini
    # perbaikan kemarin hanya menutup gambar PERTAMA, dan gambar kedua dan
    # seterusnya tetap menjawab "Internal Server Error".
    await asyncio.to_thread(sess.pastikan_geometri_item, it)
    mentah = baca_mentah(it["img"].with_suffix(".json"))
    # perlu_daftar=False: panel Files dikirim sekali oleh /label dan sudah ada
    # di peramban. Membangunnya lagi tiap pindah gambar memakan 1,166 dtk pada
    # projek 24.827 gambar, dan hasilnya dibuang di baris ini juga.
    lingkup = konteks_kisi.baca(request.query_params)
    prev_it, next_it, posisi, _ = _nav(
        sess, it, job=job, saring=saring, dsf=dsf, kelas=c, latar=bool(bg),
        uploads_root=settings.uploads_root, cari=q, urut=s,
        kisi=lingkup, perlu_daftar=False,
        tag=lingkup["tag"], batch=lingkup["batch"], flag=lingkup["flag"])
    tolak = tugas.tolak_tulis(sess.src, sess.user, it["img"]) if sess.src else ""
    return {
        "ok": True,
        "path": scanner.rp(it),
        "nama": it["img"].name,
        "W": it["W"], "H": it["H"],
        "shapes": bentuk_untuk_kanvas(it, mentah),
        "flags_gambar": {**dict.fromkeys(sess.settings.flags, False),
                         **(mentah.get("flags") or {})},
        "teks_gambar": mentah.get("image_text") or "",
        "prev": scanner.rp(prev_it) if prev_it else "",
        "next": scanner.rp(next_it) if next_it else "",
        "posisi": list(posisi),
        "boleh_ubah": not tolak,
        "alasan_tolak": tolak,
        "rusak": "berkas anotasi rusak" in (it.get("issues") or []),
        "sev": scanner.severity(it),
        "n": len(it["shapes"]),
        # Siapa terakhir menyimpan gambar INI & kapan, supaya jejak di kepala
        # kanvas ikut berubah saat pindah gambar pakai panah (dulu hanya diisi
        # saat halaman penuh dimuat / sesudah Simpan, jadi basi saat navigasi).
        "pelabel_terakhir": str(mentah.get("pelabel") or ""),
        "disunting": int(mentah.get("disunting") or 0),
        # Hasil AI yang belum diverifikasi. Pindah gambar memakai rute INI,
        # bukan memuat ulang halaman, jadi tanpa field ini spanduk verifikasi
        # gambar PERTAMA menempel di seluruh 150 gambar berikutnya.
        "perlu_dicek": bool(it.get("perlu_dicek")),
    }


@router.get("/gambar")
async def gambar(path: str = "", sess: Session = Depends(current_session)):
    """
    Gambar apa adanya, tanpa mask dibakar ke dalamnya — kanvas menggambar
    bentuknya sendiri. Berbeda dari /thumb yang sudah ber-overlay.
    """
    it = sess.find(path)
    if not it:
        return Response(status_code=404)
    p: Path = it["img"]
    try:
        isi = p.read_bytes()
    except OSError:
        # Frame sempat ADA saat sesi memindai, lalu terhapus/terpindah di tengah
        # labeling (dibuang ke sampah, re-ekstraksi, dll). Tanpa tangkapan ini
        # `read_bytes` melempar FileNotFoundError -> 500 "server error" yang
        # menakutkan tiap kali pindah ke gambar berikutnya. 404 bersih: gambar
        # itu memang tak ada lagi, navigasi lain tetap jalan.
        return Response(status_code=404)
    return Response(isi,
                    media_type=MIME.get(p.suffix.lower(), "application/octet-stream"),
                    headers={"Cache-Control": "private, max-age=300"})


@router.post("/api/sam")
async def api_sam(request: Request, sess: Session = Depends(current_session_api)):
    """
    Prompt dari kanvas -> poligon.

    Menerima `box: [x1,y1,x2,y2]` atau `points: [[x,y],...]` dengan
    `point_labels` (1 = bagian objek, 0 = bukan objek). Titik berlabel 0
    dipakai untuk memangkas mask yang meluber tanpa menggambar ulang.
    """
    body = await bodi_json(request)
    it = sess.find(body.get("path", ""))
    if not it:
        return {"ok": False, "error": i18n.T("berkas tidak dikenal di dataset ini")}

    model = body.get("model") or autolabel.MODEL_DEFAULT
    eps = min(max(float(body.get("eps", autolabel.EPSILON_ANYLABELING)), 0.0005), 0.05)
    try:
        if body.get("box"):
            x1, y1, x2, y2 = (float(v) for v in body["box"])
            u = await autolabel.di_kolam(autolabel.dari_kotak, it["img"],
                                         x1, y1, x2, y2, model, eps)
        elif body.get("points"):
            u = await autolabel.di_kolam(autolabel.dari_titik, it["img"],
                                         body["points"], body.get("point_labels"),
                                         model, eps)
        else:
            return {"ok": False, "error": i18n.T("tidak ada prompt")}
    except GpuPenuh as e:
        # Ditandai tersendiri supaya layar bisa menjelaskannya sebagai
        # keadaan yang bisa dimengerti ("training sedang memakai GPU"),
        # bukan sebagai galat teknis yang membingungkan.
        return {"ok": False, "gpu_penuh": True, "error": str(e)}
    except TidakAdaObjek as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": str(e)[:140]}

    return {"ok": True, "points": u.points, "bbox": u.bbox,
            "model": u.model, "dari_cache": u.dari_cache}


@router.post("/api/sam/panaskan")
async def api_sam_panaskan(request: Request,
                           sess: Session = Depends(current_session_api)):
    """Siapkan embedding SAM sebuah gambar lebih awal, tanpa menghasilkan mask.

    Dipanggil kanvas begitu gambarnya tampil. Klik pertama pada sebuah gambar
    membayar satu kali jalan encoder (1,5 sampai 2,0 detik pada sam2:small),
    klik berikutnya 0,03 detik. Selisih itu tak hilang dengan model yang lebih
    cepat karena ia memang harga sekali encode; yang bisa dilakukan adalah
    membayarnya saat orangnya masih memandangi objek sebelum mengklik.

    Sengaja tak pernah menjawab galat yang perlu ditindaklanjuti: ini
    kenyamanan, bukan pekerjaan. Kalau gagal, klik pertama cuma kembali
    selambat sebelumnya.

    Dijalankan di kolam utas SAM (autolabel.di_kolam), bukan kolam bawaan yang
    dipakai seluruh aplikasi: pindah gambar tidak boleh ikut menunggu antrean
    SAM. Dan kalau mesinnya sedang dipakai, pemanasan MENGALAH, tidak antre.
    """
    body = await bodi_json(request)
    it = sess.find(body.get("path", ""))
    if it is None:
        return {"ok": False, "siap": False}
    model = body.get("model") or autolabel.MODEL_DEFAULT
    try:
        siap = await autolabel.di_kolam(autolabel.panaskan, it["img"], model)
    except Exception:                                  # noqa: BLE001
        return {"ok": False, "siap": False}
    return {"ok": True, "siap": bool(siap)}


@router.post("/api/deteksi")
async def api_deteksi(request: Request, sess: Session = Depends(current_session_api)):
    """
    Prompt TEKS: sebutkan nama kelasnya, seluruh gambar dipindai sekaligus.

    Menjawab dua hal yang di AnyLabeling terpisah — prompt teks SAM 3 dan
    tombol Run yang melabeli satu gambar penuh — karena di sini keduanya satu
    jalur kode.

    Bobot modelnya diunduh sendiri oleh osam saat pertama dipakai, dan itu bisa
    ratusan MB sampai beberapa GB. Karena itu permintaan ini bisa menggantung
    lama pada pemakaian pertama; ukurannya sudah disebutkan di antarmuka
    sebelum tombolnya ditekan.
    """
    body = await bodi_json(request)
    it = sess.find(body.get("path", ""))
    if not it:
        return {"ok": False, "error": i18n.T("berkas tidak dikenal di dataset ini")}

    model = body.get("model") or "yoloworld:latest"
    teks = body.get("teks") or []
    if isinstance(teks, str):
        teks = [t for t in re.split(r"[,\n]", teks)]
    ambang = min(max(float(body.get("ambang", 0.1)), 0.01), 0.95)
    maks = min(max(int(body.get("maks", 100)), 1), 500)
    eps = min(max(float(body.get("eps", autolabel.EPSILON_ANYLABELING)), 0.0005), 0.05)
    try:
        temuan = await autolabel.di_kolam(autolabel.dari_teks, it["img"], teks,
                                          model, ambang, maks, eps)
    except TidakAdaObjek as e:
        return {"ok": False, "error": str(e)}
    except GpuPenuh as e:
        return {"ok": False, "gpu_penuh": True, "error": str(e)}
    except Exception as e:                       # unduhan gagal, model rusak, dst.
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}

    return {"ok": True, "model": model, "n": len(temuan),
            "bentuk": [{"label": t.label, "shape_type": t.shape_type,
                        "points": t.points, "skor": round(t.skor, 3)}
                       for t in temuan]}


@router.post("/api/simpan")
async def api_simpan(request: Request, sess: Session = Depends(current_session_api)):
    """
    Tulis seluruh bentuk pada satu gambar ke `.json` labelme.

    Ditulis utuh, bukan menambah sebagian: kanvas selalu mengirim keadaan
    lengkap gambar itu, sehingga bentuk yang dihapus di kanvas juga hilang di
    berkas. Ditulis ke .tmp lalu diganti nama, supaya proses yang terputus
    tidak meninggalkan JSON rusak yang membuat gambar tampak "anotasi rusak".

    Tanpa bentuk sama sekali, berkasnya tetap ditulis dengan shapes kosong —
    itu penanda "latar", sama artinya dengan Mark Null di Roboflow, bukan
    "belum dilabeli".
    """
    body = await bodi_json(request)
    it = sess.find(body.get("path", ""))
    if not it:
        return {"ok": False, "error": i18n.T("berkas tidak dikenal di dataset ini")}
    # Diperiksa di RUTE, bukan hanya disembunyikan dari kanvas. Kanvas orang
    # lain tetap bisa mengirim permintaan ini, dan aturan yang cuma berlaku di
    # tampilan bukan aturan.
    tolak = tugas.tolak_tulis(sess.src, sess.user, it["img"])
    if tolak:
        return {"ok": False, "error": tolak}

    # Penjagaan tabrakan. Kanvas mengirim kembali `dasar`, yaitu cap waktu
    # anotasi yang SEDANG ia pegang (server sendiri yang mengirimkannya saat
    # gambar dibuka). Kalau berkas di disk ternyata lebih baru, berarti ada
    # orang lain -- atau jalur auto-label, atau tab kedua milik orang yang
    # sama -- yang menulis di antaranya.
    #
    # Dulu rute ini menulis ulang SELURUH berkas tanpa membandingkan apa pun,
    # padahal datanya sudah ada di kedua sisi: server mengirim `disunting`,
    # kanvas menyimpannya, dan tak satu pun memakainya. Yang kalah bahkan tak
    # tahu pernah ada yang menulis: tidak ada toast, tidak ada konflik, tidak
    # ada cadangan. Autosave membuatnya terjadi tanpa seorang pun menekan apa
    # pun.
    #
    # Tanpa `dasar` permintaannya tetap diterima: kanvas versi lama di tab
    # yang belum dimuat ulang tak boleh jadi terkunci selamanya.
    dasar = body.get("dasar")
    if dasar is not None:
        try:
            sekarang = int(scanner.meta_simpan(it).get("disunting") or 0)
            dasar_i = int(dasar or 0)
        except (TypeError, ValueError):
            sekarang = dasar_i = 0
        if sekarang and dasar_i and sekarang > dasar_i:
            siapa = str(scanner.meta_simpan(it).get("pelabel") or "").strip()
            # DICATAT. Konflik yang sah (dua orang, satu gambar) dan konflik
            # palsu (dua simpanan dari tab yang SAMA saling mendahului)
            # terlihat sama persis bagi orang yang memakainya, dan keduanya
            # muncul sebagai kotak "anotasi gambar ini sudah berubah di disk".
            # Tanpa baris ini tak ada cara menghitung mana yang terjadi, dan
            # pada 1 Desember 2026 pertanyaan itu tidak bisa dijawab sama
            # sekali. Yang membedakan: `siapa` sama dengan peminta berarti
            # tulisannya sendiri, yaitu pertanda konflik palsu.
            log.warning("konflik simpan %s: dasar %d < disk %d, terakhir oleh "
                        "%r, yang menyimpan sekarang %r%s",
                        it["img"].name, dasar_i, sekarang, siapa, sess.user,
                        " (DIRI SENDIRI)" if siapa == sess.user else "")
            return {"ok": False, "konflik": True, "disunting": sekarang,
                    "error": (i18n.T("anotasi gambar ini sudah berubah di disk")
                              + (i18n.T(" (terakhir disimpan %(a1)s)", a1=siapa)
                                 if siapa else "")
                              + i18n.T(". Muat ulang gambarnya dulu supaya kerja "
                                       "orang lain tidak tertimpa."))}

    bentuk = []
    W, H = it["W"], it["H"]
    bentuk_masuk = body.get("shapes")
    if not isinstance(bentuk_masuk, (list, tuple)):
        return {"ok": False, "error": i18n.T("daftar bentuk tidak berbentuk larik")}
    kurang_titik = 0
    for s in bentuk_masuk:
        if not isinstance(s, dict):
            return {"ok": False, "error": i18n.T("ada bentuk yang bukan objek")}
        # Dikurung ke dalam gambar di sini juga, bukan hanya di kanvas.
        # Penulisan YOLO (scanner.tulis_yolo) selalu mengurung, jadi titik di
        # luar gambar membuat `.json` dan `.txt` menyimpan bentuk yang berbeda
        # untuk gambar yang sama. Menyamakannya di satu tempat lebih murah
        # daripada menjaga setiap jalur gambar di kanvas tidak pernah lalai.
        titik = [[min(max(float(x), 0.0), float(W)),
                  min(max(float(y), 0.0), float(H))]
                 for x, y in s.get("points", [])]
        label = str(s.get("label", "")).strip()
        jenis = s.get("shape_type") or "polygon"
        if jenis not in scanner.JENIS_BENTUK:
            jenis = "polygon"
        if not label:
            return {"ok": False, "error": i18n.T(
                "ada bentuk tanpa kelas. Pilih kelasnya dulu")}
        # Tiap tipe punya jumlah titik minimal sendiri (shape.py AnyLabeling):
        # point 1, rectangle/circle/line/linestrip 2, polygon 3. Tanpa
        # pembedaan ini, titik dan garis akan terbuang diam-diam.
        if len(titik) < scanner.JENIS_BENTUK[jenis]:
            kurang_titik += 1
            continue
        # Rectangle dan circle SELALU disimpan 2 titik. Kanvas boleh mengirim
        # bentuk yang sudah dimekarkan; yang menentukan isi berkas adalah
        # konvensi labelme, bukan apa yang kebetulan mudah digambar.
        if jenis == "rectangle" and len(titik) > 2:
            xs = [p[0] for p in titik]
            ys = [p[1] for p in titik]
            titik = [[min(xs), min(ys)], [max(xs), max(ys)]]
        elif jenis in ("circle", "line") and len(titik) > 2:
            titik = titik[:2]
        elif jenis == "point" and len(titik) > 1:
            titik = titik[:1]
        elif jenis == "polygon":
            # Cincin ditutup di berkas, seperti AnyLabeling dan Roboflow.
            # Kanvas memakainya terbuka; pembukaannya di scanner.read_json.
            titik = scanner.tutup_cincin(titik)
        # Titipan dikembalikan lebih dulu supaya field milik kita tetap menang.
        bentuk.append({
            **(s.get("titipan") if isinstance(s.get("titipan"), dict) else {}),
            "label": label,
            "text": s.get("text") or "",
            "points": titik,
            "group_id": s.get("group_id"),
            "shape_type": jenis,
            "flags": s.get("flags") or {},
        })

    # Berkas anotasi kosong BUKAN "tidak ada objek yang tersimpan": ia penanda
    # latar, dan gambarnya lalu ikut terekspor sebagai contoh negatif.
    # Menulisnya karena SELURUH bentuk kebetulan terbuang berarti orang
    # menggambar sesuatu, menekan simpan, dan gambarnya diam-diam berubah jadi
    # sampel negatif — dengan balasan ok:true dan tanpa satu pun peringatan.
    if kurang_titik and not bentuk:
        return {"ok": False, "error": (
            i18n.T(
                "%(a1)s bentuk dibuang karena titiknya kurang — poligon minimal 3 "
                "titik, kotak dan garis 2. Gambar tidak diubah.",
                a1=f'{kurang_titik}'))}

    jp: Path = it["img"].with_suffix(".json")
    # Berkas yang tidak bisa dibaca disisihkan lebih dulu, bukan ditimpa.
    cadangan_rusak = selamatkan_rusak(jp)
    lama = baca_mentah(jp)
    # Bentuk yang tidak pernah sampai ke kanvas dikembalikan apa adanya. Ia tidak
    # bisa digambar, tetapi tetap milik orang yang membuatnya — dan penyimpanan
    # ini menulis ulang SELURUH daftar bentuk, jadi tanpa dikembalikan ia hilang
    # permanen tanpa pemakainya pernah menyentuhnya.
    bentuk += scanner.bentuk_terlewat(lama)
    isi = {
        # Field tingkat atas yang bukan milik kita (mis. sumber kustom) ikut
        # dipertahankan, begitu juga imageData kalau berkasnya memang menanam
        # gambar — membuangnya berarti mengubah berkas orang tanpa diminta.
        **{k: v for k, v in lama.items() if k not in KUNCI_ATAS},
        "version": lama.get("version") or LABELME_VERSION,
        "flags": body.get("flags") if body.get("flags") is not None
                 else (lama.get("flags") or {}),
        "shapes": bentuk,
        "imagePath": it["img"].name,
        "imageData": lama.get("imageData"),
        "imageHeight": it["H"],
        "imageWidth": it["W"],
        # Siapa yang menyimpan ini & kapan. Pemanggilnya sudah lolos tolak_tulis
        # di atas, jadi sess.user memang berhak menyunting gambar ini.
        "pelabel": sess.user,
        "disunting": int(time.time()),
    }
    if "teks_gambar" in body:
        isi["image_text"] = str(body.get("teks_gambar") or "")
    tmp = jp.with_suffix(".json.tmp")
    # Di dataset YOLO, berkas .json di sebelah gambar BUKAN sumber kebenaran —
    # labelnya dibaca dari labels/*.txt. Ia cadangan untuk yang tidak muat di
    # sana: group_id, catatan objek, dan bentuk yang bukan kotak. scanner
    # _gabung_cadangan yang memasangkannya kembali saat membaca, dan ia
    # mengabaikan cadangan yang jumlah atau kelasnya tidak lagi cocok.
    try:
        tmp.write_text(json.dumps(isi, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(jp)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        return {"ok": False, "error": str(e)[:100]}

    peringatan: list[str] = []
    if it.get("yolo"):
        # Kelas BARU (dibuat lewat dialog kanvas) belum ada di daftar kelas
        # dataset (data.yaml/classes.txt). Di dataset YOLO, indeks itulah yang
        # ditulis ke label — tanpa mendaftarkannya lebih dulu, tulis_yolo tak
        # bisa memetakan namanya, objeknya terbuang, dan gambarnya jadi latar.
        # Didaftarkan di sini, dengan indeks BERIKUTNYA supaya label lama tak
        # bergeser artinya, lalu sess.names ikut diperbarui untuk sesi ini.
        ada_nama = set(sess.names.values())
        baru = []
        for s in bentuk:
            nm = str(s.get("label") or "").strip()
            if nm and nm not in ada_nama and nm not in baru:
                baru.append(nm)
        if baru:
            names_baru = scanner.daftarkan_kelas(sess.src, sess.names, baru)
            with sess.lock:
                sess.names = names_baru
        # Dataset YOLO: berkas .txt itulah yang dibaca saat melatih, jadi dia
        # yang harus ikut berubah. Tanpa ini, menyimpan dari web terasa
        # berhasil tetapi hasilnya tidak pernah terpakai — dan hilang begitu
        # dataset dipindai ulang.
        indeks = {n: i for i, n in sess.names.items()}
        try:
            _, peringatan = scanner.tulis_yolo(
                it["labels"], bentuk, it["W"], it["H"], indeks)
        except OSError as e:
            return {"ok": False, "error": i18n.T(
                "gagal menulis label YOLO: %(a1)s",
                a1=f'{str(e)[:80]}')}

    # Perbarui keadaan sesi supaya grid dan panel Files ikut berubah tanpa
    # perlu memindai ulang seluruh folder.
    with sess.lock:
        try:
            if it.get("yolo"):
                sh = scanner.read_yolo(it["labels"], it["W"], it["H"], sess.names,
                                       kpt=sess.kpt_sesi())
                _, fl = scanner._gabung_cadangan(it["img"], sh)
                it["shapes"] = sh
                it["issues"] = scanner.inspect(sh, it["W"], it["H"], True)
                it["flag"] = fl
            else:
                sh, W, H, _, fl = scanner.read_json(jp)
                it["shapes"] = sh
                it["issues"] = scanner.inspect(sh, W or it["W"], H or it["H"], True)
                it["flag"] = fl
        except Exception:
            it["issues"] = ["berkas anotasi rusak"]
        sess.drop_thumbs_for(it)
        annotations.write_label_file(sess)

    # Sesi lain memegang salinan isi projek ini. Tanpa penanda, papan kemajuan
    # mereka membeku di angka saat mereka membukanya — dan yang paling sering
    # membeku justru papan pemilik projek, satu-satunya orang yang membukanya
    # untuk melihat kemajuan orang lain.
    from ..session import tandai_berubah
    # Sebutkan GAMBAR yang berubah, bukan None. tandai_berubah(src) tanpa gambar
    # menandai perubahan "tak bisa disebut per berkas", yang MEMAKSA sesi mana
    # pun — termasuk sesi ini sendiri pada perpindahan berikutnya — memindai
    # ulang SELURUH folder di segarkan() (5,8 dtk pada projek 11 ribu gambar).
    # Padahal yang berubah persis satu berkas: gambar inilah. Dengan menyebutnya,
    # segarkan cuma memuat ulang satu item itu — dan sesi ini sudah punya
    # bentuknya di memori, jadi ongkosnya nyaris nol.
    tandai_berubah(sess.src, it["img"])
    # Sebagian terbuang tetap disebutkan. Diam soal itu membuat orang mengira
    # seluruh yang digambarnya tersimpan.
    # Cap waktu BARU ikut dikembalikan supaya kanvas memperbarui dasarnya.
    # Tanpa ini, simpanan kedua dari orang yang sama akan membandingkan dirinya
    # dengan simpanan pertamanya sendiri dan selalu menyimpulkan konflik.
    return {"ok": True, "n": len(bentuk), "kurang_titik": kurang_titik,
            "cadangan_rusak": cadangan_rusak,
            "issues": it["issues"],
            "disunting": int(scanner.meta_simpan(it).get("disunting") or 0),
            "sev": scanner.severity(it), "peringatan": peringatan}

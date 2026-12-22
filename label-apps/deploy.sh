#!/usr/bin/env bash
#
# Naikkan kode yang sudah dicoba di dev (8043) ke produksi (8042).
#
#   ./deploy.sh                 uji dulu, minta konfirmasi, lalu restart prod
#   ./deploy.sh -y              tanpa bertanya
#   ./deploy.sh --lewati-uji    lewati pytest (hanya kalau baru saja dijalankan)
#   ./deploy.sh --status        lihat apa yang sedang jalan, tanpa mengubah apa pun
#   ./deploy.sh --dari-dev      gabungkan cabang dev ke main lebih dulu, lalu naikkan
#   ./deploy.sh --uji-cpu       uji tanpa GPU (lihat "GPU ITU MILIK BERSAMA")
#   ./deploy.sh --paksa-gpu     uji di GPU walau ada training berjalan
#   ./deploy.sh --paksa-restart restart walau perubahannya cuma tampilan
#
# GPU ITU MILIK BERSAMA
# ---------------------
# Suite dalam mode gpu memuat SAM dan YOLO ke VRAM. Mesin ini punya 8 GB dan
# itu VRAM yang sama yang sedang dipakai training milik orang lain, jadi uji
# deploy bisa membuat training yang sudah berjalan berjam-jam mati "CUDA out
# of memory". Karena itu modenya dipilih menurut keadaan, bukan dipaku:
#   - perubahannya cuma templat/CSS/uji  -> cpu (jalur GPU memang tak tersentuh)
#   - ada training memegang GPU          -> cpu, dan dikatakan apa yang dilewat
#   - selain itu                          -> seperti prod.env (gpu)
# Restart sendiri TIDAK membunuh training: unitnya KillMode=process dan
# training dijalankan di sesi sendiri. Yang terputus adalah sesi pemakai.
#
# KENAPA PERLU SKRIP, BUKAN SEKADAR RESTART
# -----------------------------------------
# Prod tidak memuat ulang kode sendiri (--reload sengaja hanya di dev), jadi
# perubahan Python baru hidup setelah proses lamanya diganti. Templat dan CSS
# lain ceritanya: keduanya dibaca dari disk tiap permintaan, jadi perubahan
# tampilan sudah tayang tanpa restart. Skrip ini yang tahu bedanya dan
# mengatakannya, supaya tidak ada restart yang sebenarnya tidak perlu.
#
# Restart memutus SEMUA sesi yang sedang berjalan: orang harus login lagi, dan
# splitting atau ekspor yang sedang jalan mati di tengah jalan. Karena itu ia
# bertanya lebih dulu.
set -euo pipefail
cd "$(dirname "$0")"

# Tidak satu pun keluaran git di sini boleh membuka pager. `git log` yang lebih
# tinggi daripada terminal berhenti di `less` dengan prompt ":" yang tidak
# menyebutkan sedang menunggu apa, dan skripnya tampak menggantung di tengah
# deploy. Akibat keduanya lebih halus: menutup pager menyisakan ketikan di
# stdin, dan sisa itu kemudian termakan prompt konfirmasi di langkah 3 --
# deploy membatalkan dirinya sendiri sedetik setelah bertanya.
export GIT_PAGER=cat

UJI=1; TANYA=1; STATUS=0; DARIDEV=0
UJI_CPU=0; PAKSA_GPU=0; PAKSA_RESTART=0; DEPAN_SAJA=0
for a in "$@"; do
  case "$a" in
    --lewati-uji) UJI=0 ;;
    --uji-cpu|--tanpa-gpu) UJI_CPU=1 ;;
    --paksa-gpu)  PAKSA_GPU=1 ;;
    --paksa-restart) PAKSA_RESTART=1 ;;
    --dari-dev)   DARIDEV=1 ;;
    -y|--ya)      TANYA=0 ;;
    --status)     STATUS=1 ;;
    -h|--help)    sed -n '3,13p' "$0" | sed 's/^# \?//'; exit 0 ;;
    *) echo "  Argumen tidak dikenal: $a"; exit 2 ;;
  esac
done

merah()  { printf '\033[31m%s\033[0m\n' "$1"; }
hijau()  { printf '\033[32m%s\033[0m\n' "$1"; }
kuning() { printf '\033[33m%s\033[0m\n' "$1"; }
redup()  { printf '\033[2m%s\033[0m\n' "$1"; }

PORT=$(grep -oP '^ANNOTATE_PORT=\K.*' env/prod.env)

# Venv yang akan dipakai prod, diturunkan dengan aturan yang SAMA seperti
# start.sh. Dulu langkah 2 dipaku ke '.venv'; begitu prod berjalan
# ANNOTATE_OLAH=gpu dari .venv-gpu, deploy menguji interpreter yang bukan yang
# dijalankan — suite hijau di venv yang salah tidak membuktikan apa pun.
#
# SEBUAH FUNGSI, dan dipanggil SESUDAH langkah 0, bukan di sini. Versi
# pertamanya membacanya di baris ini — sebelum `git merge dev` — sehingga pada
# deploy yang justru menyalakan mode gpu, nilainya masih yang LAMA. Akibatnya
# tepat kebalikan dari maksudnya: pemeriksaan kesiapan di langkah 1 dilewati
# karena mengira modenya cpu, merge membawa masuk ANNOTATE_OLAH=gpu, langkah 4
# membunuh prod, lalu start.sh di langkah 5 berhenti karena torch belum ada —
# dan prod sudah telanjur mati.
baca_olah() {
  OLAH=$(grep -oP '^ANNOTATE_OLAH=\K.*' env/prod.env || echo cpu)
  OLAH="${OLAH:-cpu}"
  VENV=".venv"
  [[ "$OLAH" == "gpu" && -x ".venv-gpu/bin/python" ]] && VENV=".venv-gpu"
  return 0
}
LOG=logs/prod.log
CAP=run/prod.commit
mkdir -p logs run

pid_prod() { pgrep -f "run\.py .*--port $PORT" || true; }

# PID training yang SEDANG memegang GPU, kalau ada. Penandanya ditulis oleh
# subproses training sendiri lewat app/services/gpu_sinyal.py, berisi pid-nya,
# justru supaya penanda basi (training dibunuh OOM-killer tanpa sempat
# membersihkan) bisa dikenali dari prosesnya yang sudah tak ada. Deploy ikut
# membacanya, bukan menebak dari nvidia-smi: yang ingin diketahui bukan
# "VRAM terpakai" melainkan "ada pekerjaan orang yang akan rusak".
latih_aktif() {
  local f=/tmp/labelapp-latih-gpu-aktif.json p
  [[ -r "$f" ]] || return 1
  p=$(grep -oP '"pid"[[:space:]]*:[[:space:]]*\K[0-9]+' "$f" 2>/dev/null || true)
  [[ -n "$p" ]] && kill -0 "$p" 2>/dev/null || return 1
  echo "$p"
}

# Nama unit systemd yang MEMEGANG prod. Kosong berarti prod bukan milik
# systemd (dinyalakan dengan tangan, atau oleh skrip ini sendiri).
#
# Sejak prod punya unit systemd, langkah "matikan lalu nyalakan" di bawah tak
# lagi aman dijalankan apa adanya. Membunuh prod membuat wrapper unitnya ikut
# berhenti, systemd menyalakannya kembali karena Restart=on-failure, dan pada
# saat yang sama skrip ini sudah menyalakan prod yang kedua sendiri. Keduanya
# lalu berebut port yang sama, dan dev ikut mati tanpa ada yang memintanya.
#
# Namanya DIBACA dari cgroup prosesnya, tidak lagi dipaku. Dulu baris ini
# mencari nama unit yang lama secara harfiah, dan begitu unitnya berganti nama
# jadi annotate.service pemeriksaan ini diam-diam selalu menjawab "bukan milik
# systemd". Akibatnya terjadi sungguhan 21 Desember 2026: deploy membunuh prod
# milik unit lalu menyalakan prod sendiri di luar systemd, unitnya gagal
# mengikat port 8142, dan systemd mencoba lagi 269 kali tanpa ada yang tahu.
# Dibaca dari prosesnya, pergantian nama berikutnya tak bisa merusak ini lagi.
#
# Diperiksa lewat cgroup prosesnya, bukan sekadar "unitnya aktif": prod bisa
# saja dinyalakan dengan tangan sementara unitnya kebetulan juga hidup.
unit_prod() {
  local p; p=$(pid_prod)
  [[ -n "$p" ]] || return 0
  sed -n 's#.*/\([A-Za-z0-9_.@-]*\.service\).*#\1#p' "/proc/$p/cgroup" \
    2>/dev/null | head -1
}

ringkas() {
  local p; p=$(pid_prod)
  if [[ -n "$p" ]]; then
    echo "  prod   : hidup (pid $p, sejak $(ps -o lstart= -p "$p" | xargs))"
  else
    echo "  prod   : MATI"
  fi
  local d; d=$(pgrep -f "run\.py .*--port 8043" || true)
  [[ -n "$d" ]] && echo "  dev    : hidup (pid $d)" || echo "  dev    : mati"
  echo "  kode   : $(git rev-parse --short HEAD) $(git log -1 --pretty=%s)"
  [[ -f "$CAP" ]] && echo "  ternaik: $(cat "$CAP")" || true
}

if [[ "$STATUS" == 1 ]]; then ringkas; exit 0; fi

# ---------------------------------------------------------------- 0. dev -> main
# Cabang dev hidup di worktree sendiri (../labeling-tools-dev). Menggabungkannya
# dari sini, bukan dari sana, disengaja: yang menentukan apa yang tayang adalah
# folder yang dijalankan prod.
if [[ "$DARIDEV" == 1 ]]; then
  echo "0/5  Menggabungkan cabang dev"
  git rev-parse --verify --quiet dev >/dev/null || {
    merah "     Cabang 'dev' tidak ada."; exit 1; }
  N=$(git rev-list --count main..dev)
  if [[ "$N" == 0 ]]; then
    echo "     Tidak ada commit baru di dev."
  else
    git log --pretty='       %h %s' main..dev
    git merge --no-edit dev | sed 's/^/     /'
  fi
elif git rev-parse --verify --quiet dev >/dev/null; then
  N=$(git rev-list --count main..dev 2>/dev/null || echo 0)
  if [[ "$N" != 0 ]]; then
    kuning "     Ada $N commit di cabang dev yang belum digabung (pakai --dari-dev)."
  fi
fi

# Dibaca SESUDAH langkah 0: env/prod.env yang menentukan adalah yang sudah
# tergabung, bukan yang ada sebelum merge.
baca_olah

# ---------------------------------------------------------------- 1. periksa
echo "1/5  Memeriksa keadaan repo"
if [[ -n "$(git status --porcelain -- . )" ]]; then
  merah "     Ada perubahan yang belum di-commit di label-apps."
  git status --short -- . | sed 's/^/       /'
  echo   "     Commit dulu; prod harus selalu bisa ditunjuk ke satu commit."
  exit 1
fi
# Venv harus sanggup menjalankan mode yang diminta prod.env, dan itu diperiksa
# DI SINI -- sebelum satu pun hal destruktif terjadi. Langkah 4 membunuh prod
# lebih dulu lalu langkah 5 baru menyalakan yang baru; kalau start.sh berhenti
# di sana karena torch belum terpasang, prod sudah telanjur MATI dan yang
# tersisa cuma pesan "kembalikan dengan...". Ditolak di langkah 1, prod yang
# lama tidak pernah disentuh dan tetap melayani.
if [[ "${OLAH:-cpu}" == "gpu" ]]; then
  KURANG=()
  for paket in torch ultralytics; do
    compgen -G "$VENV/lib/python*/site-packages/$paket" >/dev/null || KURANG+=("$paket")
  done
  if (( ${#KURANG[@]} )); then
    merah "     env/prod.env meminta ANNOTATE_OLAH=gpu, tetapi '$VENV' belum berisi ${KURANG[*]}."
    echo  "     Lengkapi dulu -- prod yang lama TIDAK disentuh dan tetap jalan:"
    echo  "       $VENV/bin/python -m pip install -r requirements.txt -r requirements-gpu.txt"
    echo  "       $VENV/bin/python -m pip uninstall -y onnxruntime"
    echo  "       $VENV/bin/python -m pip install --force-reinstall --no-deps onnxruntime-gpu"
    exit 1
  fi
fi

CABANG=$(git rev-parse --abbrev-ref HEAD)
[[ "$CABANG" == "main" ]] || kuning "     Cabangnya '$CABANG', bukan main."
KINI=$(git rev-parse --short HEAD)

LAMA=""
[[ -f "$CAP" ]] && LAMA=$(cat "$CAP") || true   # set -e: tanpa ini, deploy pertama berhenti di sini
if [[ -n "$LAMA" ]] && git rev-parse --verify --quiet "$LAMA" >/dev/null; then
  N=$(git rev-list --count "$LAMA..HEAD")
  if [[ "$N" == 0 ]]; then
    hijau "     Prod sudah di commit ini ($KINI)."
  else
    echo "     $N commit akan naik:"
    git log --pretty='       %h %s' "$LAMA..HEAD"
    # Kalau yang berubah cuma templat/CSS/uji, restart tidak mengubah apa pun.
    if ! git diff --name-only "$LAMA..HEAD" -- . \
         | grep -qvE '^label-apps/(app/(templates|static)/|tests/|tools/|deploy\.sh$|[A-Z]+\.md$)'; then
      DEPAN_SAJA=1
      kuning "     Semuanya templat/CSS/uji — itu sudah tayang tanpa restart."
    fi
  fi
else
  redup "     Belum ada catatan commit prod; ini pendataan pertama."
fi

# ---------------------------------------------------------------- 2. uji
# Mode uji dipilih menurut keadaan, bukan dipaku ke prod.env. Interpreternya
# TETAP venv yang dipakai prod -- yang diubah cuma ANNOTATE_OLAH dan GPU yang
# disembunyikan lewat CUDA_VISIBLE_DEVICES kosong. Menguji dari '.venv' akan
# salah sasaran: di folder prod venv itu tinggal sisa yang basi, dan suite
# hijau di interpreter yang bukan milik prod tidak membuktikan apa pun.
MODE_UJI="${OLAH:-cpu}"; SEBAB=""
LATIH=$(latih_aktif || true)
if [[ "$UJI_CPU" == 1 ]]; then
  MODE_UJI=cpu; SEBAB="diminta lewat --uji-cpu"
elif [[ "$DEPAN_SAJA" == 1 ]]; then
  MODE_UJI=cpu; SEBAB="yang naik cuma templat/CSS/uji, jalur GPU tak tersentuh"
elif [[ "$MODE_UJI" == gpu && -n "$LATIH" && "$PAKSA_GPU" == 0 ]]; then
  MODE_UJI=cpu; SEBAB="ada training memegang GPU (pid $LATIH)"
fi

if [[ "$UJI" == 1 ]]; then
  echo "2/5  Menjalankan pytest ($VENV, ANNOTATE_OLAH=$MODE_UJI)"
  if [[ -n "$SEBAB" ]]; then
    kuning "     Mode cpu: $SEBAB."
    # Saran mengulang di GPU HANYA kalau jalur itu memang tak terjaga.
    # Kalau yang naik cuma templat dan CSS, tak ada yang perlu diulang,
    # dan menyuruhnya tiap kali justru melatih orang mengabaikan pesan.
    if [[ "${OLAH:-cpu}" == gpu && "$DEPAN_SAJA" != 1 ]]; then
      redup "     Jalur GPU TIDAK diuji di sini. Sesudah training selesai:"
      redup "       ANNOTATE_OLAH=gpu $VENV/bin/python -m pytest"
    fi
  fi
  # TANPA -q tambahan: pytest.ini sudah memasang -q di addopts, dan yang kedua
  # menjadikannya -qq -- yang justru MENELAN baris "N passed", sehingga deploy
  # selesai tanpa pernah menyebut berapa tes yang lolos.
  # Keluaran LENGKAP disimpan, bukan cuma lima baris terakhir.
  #
  # Dulu pipanya langsung ke `tail -5`, jadi saat gerbang ini menolak, daftar
  # tes yang gagal IKUT TERBUANG. 17 Desember 2026 itu menyandera setengah
  # hari: 15 tes merah, cuma 4 namanya sempat terlihat, dan sebelas sisanya
  # tak pernah bisa diperiksa siapa pun. Yang ditolak gerbang justru yang
  # paling butuh jejak.
  UJILOG="logs/pytest-deploy.txt"
  mkdir -p logs
  if [[ "$MODE_UJI" == cpu ]]; then
    # GPU disembunyikan, bukan sekadar tidak diminta: satu tes yang memanggil
    # torch langsung akan tetap mengambil VRAM walau ANNOTATE_OLAH=cpu.
    ANNOTATE_OLAH=cpu CUDA_VISIBLE_DEVICES="" \
      "$VENV/bin/python" -m pytest > "$UJILOG" 2>&1
  else
    ANNOTATE_OLAH=gpu "$VENV/bin/python" -m pytest > "$UJILOG" 2>&1
  fi
  KODE_UJI=$?
  tail -5 "$UJILOG" | sed 's/^/       /'
  if [[ $KODE_UJI -ne 0 ]]; then
    merah "     Uji GAGAL — prod tidak disentuh."
    echo "     Yang gagal:"
    grep -E '^(FAILED|ERROR)' "$UJILOG" | sed 's/^/       /'
    redup "     Keluaran lengkap: $UJILOG"
    exit 1
  fi
else
  kuning "2/5  pytest dilewati atas permintaan"
fi

# ---------------------------------------------------------------- 3. konfirmasi
LEWATI_RESTART=0
if [[ "$DEPAN_SAJA" == 1 && "$PAKSA_RESTART" == 0 ]]; then LEWATI_RESTART=1; fi

if [[ "$LEWATI_RESTART" == 1 ]]; then
  echo "3/5  Tidak ada proses yang perlu diganti"
  hijau "     Templat dan CSS dibaca dari disk tiap permintaan, jadi yang naik"
  hijau "     sudah tayang. Sesi pelabel tidak diputus."
else
echo "3/5  Bersiap mengganti proses prod"
ringkas | sed 's/^/     /'
if [[ -n "$LATIH" ]]; then
  kuning "     Ada training jalan (pid $LATIH). Ia TIDAK ikut mati:"
  redup "     unitnya KillMode=process dan training punya sesi sendiri."
fi
if [[ "$TANYA" == 1 ]]; then
  kuning "     Restart memutus semua sesi yang sedang berjalan."
  # Buang ketikan yang terlanjur mengantre. Pertanyaan yang menentukan nasib
  # produksi harus dijawab sesudah dibaca, bukan oleh tombol yang ditekan
  # sebelum ia muncul.
  #
  # HANYA kalau stdin sebuah terminal. Lewat pipa seluruh masukan sudah
  # tersedia saat ini juga, jadi pengurasnya akan ikut menelan jawabannya
  # sendiri dan `echo ya | ./deploy.sh` tidak akan pernah lanjut.
  if [[ -t 0 ]]; then
    while read -r -t 0 2>/dev/null; do read -r _ || break; done
  fi
  read -rp "     Ketik 'ya' untuk lanjut: " j
  [[ "$j" == "ya" ]] || { echo "     Dibatalkan."; exit 1; }
fi
fi

# ---------------------------------------------------------------- 4. ganti
echo "     --- $(date '+%F %T') deploy $KINI ---" >> "$LOG"
UNIT=$(unit_prod)
if [[ "$LEWATI_RESTART" == 1 ]]; then
  echo "4/5  Restart dilewati (tidak ada kode Python yang berubah)"
  redup "     Paksa dengan --paksa-restart kalau memang perlu."
elif [[ -n "$UNIT" ]]; then
  echo "4/5  Menyalakan ulang lewat systemd ($UNIT)"
  kuning "     Unitnya menyalakan prod DAN dev, jadi keduanya ikut restart."
  if ! sudo systemctl restart "$UNIT"; then
    merah "     Gagal menyalakan ulang unitnya. Kodenya sudah telanjur naik,"
    merah "     jadi jalankan 'sudo systemctl restart $UNIT' sendiri."
    exit 1
  fi
else
  echo "4/5  Mematikan yang lama, menyalakan yang baru"
  P=$(pid_prod)
  if [[ -n "$P" ]]; then
    kill -TERM $P 2>/dev/null || true
    for _ in $(seq 1 20); do [[ -z "$(pid_prod)" ]] && break; sleep 0.5; done
    if [[ -n "$(pid_prod)" ]]; then
      kuning "     Belum mau berhenti, dipaksa."
      kill -KILL $(pid_prod) 2>/dev/null || true
      sleep 1
    fi
  fi
  setsid nohup ./start.sh prod >> "$LOG" 2>&1 < /dev/null &
  disown || true
fi

# ---------------------------------------------------------------- 5. buktikan
echo "5/5  Menunggu prod menjawab"
for i in $(seq 1 40); do
  KODE=$(curl -s -o /dev/null -m 2 -w '%{http_code}' "http://127.0.0.1:$PORT/login" || true)
  [[ "$KODE" == 200 ]] && break
  sleep 0.5
done
if [[ "${KODE:-}" != 200 ]]; then
  merah "     Prod TIDAK menjawab (HTTP '${KODE:-kosong}'). Sepuluh baris terakhir log:"
  tail -10 "$LOG" | sed 's/^/       /'
  merah "     Kembalikan dengan:  git checkout ${LAMA:-<commit lama>} && ./deploy.sh -y --lewati-uji"
  exit 1
fi
echo "$KINI" > "$CAP"
# Alamat yang DIPAKAI ORANG, bukan alamat yang kebetulan dipakai mesin.
#
# Dulu baris ini mencetak http://<IP publik>:$PORT/. Itu selalu tautan mati:
# prod mengikat 127.0.0.1 saja dan nginx yang melayani dari luar, jadi port
# itu tak pernah terjangkau dari laptop mana pun. Deploy yang berhasil lalu
# tampak gagal, dan yang dicurigai justru backendnya.
PUBLIK="${LABELAPP_URL_PUBLIK:-https://annotate.higo.id/}"
hijau "     Prod hidup di commit $KINI"
redup "     Dicek di : http://127.0.0.1:$PORT/login  (loopback, di balik nginx)"
redup "     Buka di  : $PUBLIK"
redup "     Log      : $LOG"

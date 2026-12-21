# Lambang ANNOTATE

`logo-asal.png` adalah berkas MASTER, 1024x1024 RGBA, sebagaimana diberikan
21 Desember 2026. Semua ukuran di `app/static/` dibuat ulang darinya, jangan
disunting satu per satu.

Latarnya sudah tembus pandang, tetapi piksel yang tembus pandang itu MASIH
menyimpan warna abu dari tekstur aslinya. Kalau diperkecil begitu saja, warna
abu itu ikut tercampur ke tepi dan logonya jadi berbingkai kotor. Karena itu
piksel tembus pandang disamakan dulu warnanya dengan biru logo sebelum
diperkecil.

Membuat ulang:

    .venv-gpu/bin/python merek/buat-ukuran.py

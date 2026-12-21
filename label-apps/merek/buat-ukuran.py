"""Buat ulang seluruh ukuran lambang dari berkas master. Lihat merek/README.md."""
from pathlib import Path

from PIL import Image

AKAR = Path(__file__).resolve().parent
asal = Image.open(AKAR / "logo-asal.png").convert("RGBA")
keluar = AKAR.parent / "app" / "static"

# Piksel tembus pandang masih menyimpan warna abu tekstur aslinya; disamakan
# dulu dengan biru logo supaya tepinya tidak kotor saat diperkecil.
rata = Image.alpha_composite(Image.new("RGBA", asal.size, (0, 140, 253, 0)), asal)
rata = rata.crop(rata.getchannel("A").getbbox())

for n in (512, 192, 180, 32):
    rata.resize((n, n), Image.LANCZOS).save(keluar / f"logo-{n}.png")
rata.resize((48, 48), Image.LANCZOS).save(
    keluar / "favicon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
print("selesai ->", keluar)

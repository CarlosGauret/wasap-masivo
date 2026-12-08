"""Genera icon.png e icon.ico (se ejecuta al compilar)."""
from PIL import Image, ImageDraw

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.ellipse((8, 8, S - 8, S - 8), fill="#25D366")
d.ellipse((24, 24, S - 24, S - 24), fill="#00A884")

# burbuja trasera
d.rounded_rectangle((150, 110, 420, 300), radius=60, fill="#D9FDD3")
# burbuja delantera con cola
d.rounded_rectangle((92, 180, 370, 380), radius=64, fill="white")
d.polygon([(130, 350), (100, 430), (210, 372)], fill="white")
# puntos
for x in (165, 231, 297):
    d.ellipse((x - 22, 258, x + 22, 302), fill="#00A884")

img.save("icon.png")
img.save("icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon.png / icon.ico generados")

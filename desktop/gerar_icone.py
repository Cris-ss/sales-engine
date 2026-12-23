"""Gera desktop/icone.ico (quadrado escuro arredondado com "SE" em itálico, no estilo da interface)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

LADO = 256
SAIDA = Path(__file__).with_name("icone.ico")


def fonte(tamanho: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for nome in ("seguibli.ttf", "seguibl.ttf", "segoeuib.ttf", "arialbi.ttf"):
        caminho = Path("C:/Windows/Fonts") / nome
        if caminho.exists():
            return ImageFont.truetype(str(caminho), tamanho)
    return ImageFont.load_default()


def main() -> None:
    img = Image.new("RGBA", (LADO, LADO), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, LADO - 8, LADO - 8), radius=56, fill=(20, 20, 22, 255), outline=(58, 58, 64, 255), width=6)
    f = fonte(132)
    caixa = d.textbbox((0, 0), "SE", font=f)
    x = (LADO - (caixa[2] - caixa[0])) / 2 - caixa[0]
    y = (LADO - (caixa[3] - caixa[1])) / 2 - caixa[1] - 6
    d.text((x, y), "SE", font=f, fill=(237, 237, 238, 255))
    d.ellipse((LADO - 74, LADO - 74, LADO - 46, LADO - 46), fill=(47, 191, 113, 255))  # "online"
    img.save(SAIDA, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"ícone salvo em {SAIDA}")


if __name__ == "__main__":
    main()

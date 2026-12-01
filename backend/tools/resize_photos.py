"""
Shrinks photos so they upload to Roboflow quickly.

Usage (from the backend folder, venv active):
    py tools\resize_photos.py "C:\\path\\to\\original_photos" "C:\\path\\to\\small_photos" [prefix_]

- Keeps the photo the right way up (phone photos store rotation separately).
- Longest side becomes 1280 px, saved as .jpg.
- Works with .jpg .jpeg .png and iPhone .heic/.heif (needs: pip install pillow-heif).
- The optional prefix (e.g. uneven_) is added to every file name so Roboflow
  does not mistake them for photos you already uploaded.
"""
import os
import sys

from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIC_OK = True
except Exception:
    HEIC_OK = False

EXTS = (".jpg", ".jpeg", ".png", ".heic", ".heif")


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    src, dst = sys.argv[1], sys.argv[2]
    prefix = sys.argv[3] if len(sys.argv) > 3 else ""
    if not os.path.isdir(src):
        print("Folder not found:", src)
        sys.exit(1)
    os.makedirs(dst, exist_ok=True)

    done = skipped = 0
    for name in sorted(os.listdir(src)):
        if not name.lower().endswith(EXTS):
            continue
        if name.lower().endswith((".heic", ".heif")) and not HEIC_OK:
            print("HEIC photo skipped (run: pip install pillow-heif):", name)
            skipped += 1
            continue
        try:
            im = Image.open(os.path.join(src, name))
            im = ImageOps.exif_transpose(im)
            im.thumbnail((1280, 1280))
            out = os.path.join(dst, prefix + os.path.splitext(name)[0] + ".jpg")
            im.convert("RGB").save(out, quality=90)
            done += 1
        except Exception as e:
            print("Could not read", name, "-", e)
            skipped += 1
    print(f"Done: {done} photos resized, {skipped} skipped. Output: {dst}")


if __name__ == "__main__":
    main()
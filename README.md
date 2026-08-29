# Background Remover

Knock specific HEX-based colors out of an image and save it with a transparent background. I might potentially rewrite in Luau (Lute/Lune) in the future, as the intended usage is for Roblox developers and I believe it's important for people who use tools to understand what they're doing.

The script is written in PascalCase to match regular architecture for recommended Luau methods.

```bash
pip install -r requirements.txt

python RemoveBg.py logo.png -c ffffff
python RemoveBg.py art.jpg -c "F3FE00,B6BF00" -t 20 -o art.png
python RemoveBg.py art.jpg -c F3FE00 -t 20 --report 
```

## So Kaden, why does it work on regions, and not pixels?

Great question!

A plain color match also hits the subject wherever it happens to share the
background's color; a tinted hair outline, a logo fill, a highlight. So
matched pixels are grouped into connected regions first:

- Regions below `--min-region` (default `0.1%` of the image) are *spared*,
  which protects small same-colored details inside the subject regions.
- A spared region stranded on a small island in the cleared background is
  **cleared anyway**, so speckle and texture lying on the background still go.
  I've implemented `--keep-speckle` to manually disable that.

`--anywhere` clears every matched pixel, which is color-matched behavior.

## Notes

- Output must be a format that stores alpha; `-o out.jpg` is not allowed.
- Existing transparency is (now) preserved, so re-running on an output is safe.
- Tolerance is per-channel distance, so a pixel matches when every channel is within `N` of the target.
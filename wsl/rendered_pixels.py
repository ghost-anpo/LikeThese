"""Render the visible frame before resizing, analysis or metadata removal."""


def visible_pixels(image, *, keep_alpha=False):
    from PIL import Image, ImageOps

    frame = ImageOps.exif_transpose(image)
    if "A" in frame.getbands() or "a" in frame.getbands() or "transparency" in frame.info:
        rgba = frame.convert("RGBA")
        alpha = rgba.getchannel("A")
        if keep_alpha:
            # Do not export the hidden RGB payload of fully transparent pixels.
            rgba.paste((0, 0, 0, 0), mask=alpha.point([255] + [0] * 255))
            return rgba
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=alpha)
        return background
    return frame if frame.mode == "RGB" else frame.convert("RGB")

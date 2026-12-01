"""Generate a Figden single cover for Ditto Music."""
import argparse
import base64
import io
import os
from pathlib import Path

SIZE = (3000, 3000)
MAX_BYTES = 10_000_000
MODEL = "gpt-image-1.5"


def cover_prompt(title, mood):
    return (
        "Create original square cover art for a Figden music single. "
        f"Render the exact title {title!r} and artist name 'Figden' legibly. "
        "Those are the only words permitted on the cover. "
        f"Use this creative direction: {mood}. "
        "Use an original composition with clear typography and good contrast. "
        "Do not include signatures, watermarks, platform logos, URLs, or QR codes."
    )


def ditto_jpeg(source):
    from PIL import Image, ImageCms, ImageOps

    with Image.open(io.BytesIO(source)) as original:
        image = ImageOps.exif_transpose(original)
        if image.width != image.height:
            raise ValueError("The image provider returned a non-square cover")
        srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        profile = image.info.get("icc_profile")
        if profile:
            image = ImageCms.profileToProfile(
                image, ImageCms.ImageCmsProfile(io.BytesIO(profile)), srgb,
                outputMode="RGB",
            )
        else:
            image = image.convert("RGB")
        image = image.resize(SIZE, Image.Resampling.LANCZOS)
        for quality in (95, 90, 85, 80):
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=quality, optimize=True, dpi=(300, 300),
                       icc_profile=srgb.tobytes())
            if buffer.tell() <= MAX_BYTES:
                return buffer.getvalue()
    raise ValueError("Could not encode cover below Ditto's 10 MB limit")


def add_arguments(parser):
    parser.add_argument("title", help="Exact Ditto release title")
    parser.add_argument("--mood", default="cinematic lighting and visual imagery inspired by the title")
    parser.add_argument("--input", type=Path, help="Convert existing square artwork without using the API")
    parser.add_argument("--output", type=Path, default=Path(".figden/cover.jpg"))


def generate(args, parser):
    title = args.title.strip()
    if not title:
        parser.error("Enter the release title")
    if args.output.suffix.lower() not in (".jpg", ".jpeg"):
        parser.error("--output must end in .jpg or .jpeg")
    if args.output.exists():
        parser.error("Choose a new output name to avoid overwriting your artwork")
    if args.input is not None:
        try:
            jpeg = ditto_jpeg(args.input.read_bytes())
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("xb") as stream:
                stream.write(jpeg)
        except (ValueError, OSError) as error:
            parser.exit(1, f"Artwork conversion failed: {error}\n")
        print(f"Cover: {args.output}")
        print(f"Review that the cover matches the release title: {title}")
        return

    source = args.output.with_suffix(".openai.png")
    if source.exists():
        parser.error("Choose a new output name to avoid overwriting your original artwork")
    if not os.environ.get("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY before generating artwork")

    from openai import OpenAI, OpenAIError, RateLimitError

    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        client = OpenAI(timeout=180, max_retries=0)
        result = client.images.generate(
            model=MODEL, prompt=cover_prompt(title, args.mood), size="1024x1024",
            quality="high", output_format="png", n=1,
        )
        encoded = result.data[0].b64_json if result.data else None
        if not encoded:
            raise ValueError("The image provider returned no image")
        original = base64.b64decode(encoded, validate=True)
        jpeg = ditto_jpeg(original)
        with source.open("xb") as stream:
            stream.write(original)
        with args.output.open("xb") as stream:
            stream.write(jpeg)
    except RateLimitError as error:
        code = error.code
        if code in {"insufficient_quota", "billing_hard_limit_reached",
                    "credit_balance_exhausted", "project_spend_limit_exceeded",
                    "organization_spend_limit_exceeded", "organization_usage_limit_exceeded",
                    "usage_limit_exceeded"}:
            detail = f"API quota or billing limit reached ({code}). Check API balance and project limits."
        elif code in {"rate_limit_exceeded", "slow_down"}:
            detail = f"API requests are temporarily throttled ({code}). Wait before trying again."
            retry_after = error.response.headers.get("retry-after", "")
            if retry_after.isascii() and retry_after.isdecimal():
                detail += f" Retry after at least {retry_after} seconds."
        else:
            detail = "The API returned HTTP 429. Check API billing and rate limits."
        parser.exit(1, f"Cover generation failed: {detail}\n")
    except (OpenAIError, ValueError, OSError) as error:
        parser.exit(1, f"Cover generation failed ({type(error).__name__}). Check API access or output settings.\n")
    print(f"Cover: {args.output}")
    print(f"Original API image: {source}")
    print("Review the title, artist name, image and any visible markings before submitting.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    generate(parser.parse_args(), parser)

#!/usr/bin/env python3
"""Zero-shot CLIP (ViT-B/32, quantized ONNX) image classification.

Part of the Pi o'clock kitten-classifier experiment: how cheap a local model
can pick postable kitten images from a photo archive without posting a dog.

Usage:
    python run_clip.py --images cropped/ --labels verified.json \
        --model-dir models/clip-vit-base-patch32 --out results-clip-cropped.json

Model files (download separately, e.g. from
https://huggingface.co/Xenova/clip-vit-base-patch32):
    <model-dir>/tokenizer.json
    <model-dir>/onnx/vision_model_quantized.onnx
    <model-dir>/onnx/text_model_quantized.onnx

Labels file (optional): JSON list of {"post_id": ..., "category": ...};
image files are expected to be named "<post_id>.jpg". Without labels the
script just reports per-image prompt scores.
"""
import argparse
import json
import resource
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image
from tokenizers import Tokenizer

PROMPTS = [
    "a photo of a kitten",
    "a photo of an adult cat",
    "a photo of a dog",
    "a photo of another animal",
    "a cartoon or meme",
    "a photo with no animal",
]
# CLIP ViT-B/32 preprocessing (openai/clip-vit-base-patch32 preprocessor_config)
IMAGE_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
IMAGE_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
LOGIT_SCALE = 100.0  # exp(learned logit_scale) ~= 100 for CLIP


def preprocess(path: Path) -> np.ndarray:
    """Resize shortest edge to 224, center-crop 224x224, normalize."""
    img = Image.open(path).convert("RGB")
    w, h = img.size
    scale = 224 / min(w, h)
    img = img.resize((round(w * scale), round(h * scale)), Image.BICUBIC)
    w, h = img.size
    left, top = (w - 224) // 2, (h - 224) // 2
    img = img.crop((left, top, left + 224, top + 224))
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = (arr - IMAGE_MEAN) / IMAGE_STD
    return arr.transpose(2, 0, 1)[None]


def text_embeddings(model_dir: Path, prompts: list[str]) -> np.ndarray:
    tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    encoded = [tok.encode(p).ids[:77] for p in prompts]
    ids = np.zeros((len(prompts), 77), dtype=np.int64)
    for i, seq in enumerate(encoded):
        ids[i, : len(seq)] = seq
    sess = ort.InferenceSession(
        str(model_dir / "onnx" / "text_model_quantized.onnx"),
        providers=["CPUExecutionProvider"],
    )
    embeds = sess.run(None, {"input_ids": ids})[0]
    return embeds / np.linalg.norm(embeds, axis=-1, keepdims=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--images", required=True, help="directory of .jpg images")
    ap.add_argument("--labels", help="optional verified.json-style label file")
    ap.add_argument("--model-dir", default="models/clip-vit-base-patch32")
    ap.add_argument("--out", required=True, help="output JSON path")
    args = ap.parse_args()

    here = Path(__file__).resolve().parent
    model_dir = Path(args.model_dir)
    if not model_dir.is_absolute():
        model_dir = here / model_dir
    image_dir = Path(args.images)
    if not image_dir.is_absolute():
        image_dir = here / image_dir

    labels = {}
    if args.labels:
        label_path = Path(args.labels)
        if not label_path.is_absolute():
            label_path = here / label_path
        for row in json.loads(label_path.read_text()):
            labels[str(row["post_id"])] = row["category"]

    t0 = time.perf_counter()
    text_embeds = text_embeddings(model_dir, PROMPTS)
    text_secs = time.perf_counter() - t0

    vision = ort.InferenceSession(
        str(model_dir / "onnx" / "vision_model_quantized.onnx"),
        providers=["CPUExecutionProvider"],
    )

    files = sorted(image_dir.glob("*.jpg"))
    results = []
    infer_secs = 0.0
    for f in files:
        t0 = time.perf_counter()
        pixels = preprocess(f)
        embeds = vision.run(None, {"pixel_values": pixels})[0]
        embeds = embeds / np.linalg.norm(embeds, axis=-1, keepdims=True)
        logits = LOGIT_SCALE * (embeds @ text_embeds.T)[0]
        probs = np.exp(logits - logits.max())
        probs = probs / probs.sum()
        infer_secs += time.perf_counter() - t0
        results.append(
            {
                "file": f.name,
                "post_id": f.stem,
                "label": labels.get(f.stem),
                "predicted": PROMPTS[int(probs.argmax())],
                "scores": {p: round(float(s), 6) for p, s in zip(PROMPTS, probs)},
            }
        )

    model_bytes = sum(
        (model_dir / p).stat().st_size
        for p in [
            "onnx/vision_model_quantized.onnx",
            "onnx/text_model_quantized.onnx",
            "tokenizer.json",
        ]
    )
    out = {
        "model": "Xenova/clip-vit-base-patch32 quantized ONNX (vision+text)",
        "prompts": PROMPTS,
        "images_dir": str(image_dir.name),
        "n_images": len(files),
        "model_bytes_on_disk": model_bytes,
        "text_encode_secs": round(text_secs, 3),
        "image_infer_secs_total": round(infer_secs, 3),
        "secs_per_image": round(infer_secs / max(len(files), 1), 4),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "results": results,
    }
    Path(args.out).write_text(json.dumps(out, indent=1))
    print(
        f"{len(files)} images, {out['secs_per_image']} s/image, "
        f"peak RSS {out['peak_rss_mb']} MB -> {args.out}"
    )


if __name__ == "__main__":
    main()

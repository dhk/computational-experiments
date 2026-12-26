#!/usr/bin/env python3
"""ImageNet classifier (MobileNetV2 / EfficientNet-Lite4 ONNX) as a cat detector.

Rung 1 of the Pi o'clock kitten-classifier experiment: the cheapest possible
local floor. ImageNet has cat *breeds* (classes 281-285) but no notion of
kitten vs adult cat, so this can only answer "cat or not".

Usage:
    python run_imagenet.py --images cropped/ --labels verified.json \
        --model models/imagenet/mobilenetv2-7.onnx \
        --classes models/imagenet/imagenet_classes.txt \
        --out results-mobilenetv2-cropped.json

Models: ONNX model zoo
(github.com/onnx/models, validated/vision/classification/).
Class list: pytorch/hub imagenet_classes.txt (1,000 lines).
"""
import argparse
import json
import resource
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image

CAT_CLASSES = range(281, 286)  # tabby, tiger cat, Persian, Siamese, Egyptian
DOG_CLASSES = range(151, 269)
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def preprocess(path: Path, size: int) -> np.ndarray:
    """Resize shortest edge to size*256/224, center-crop, ImageNet normalize."""
    img = Image.open(path).convert("RGB")
    w, h = img.size
    short = round(size * 256 / 224)
    scale = short / min(w, h)
    img = img.resize((round(w * scale), round(h * scale)), Image.BILINEAR)
    w, h = img.size
    left, top = (w - size) // 2, (h - size) // 2
    img = img.crop((left, top, left + size, top + size))
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = (arr - MEAN) / STD
    return arr.transpose(2, 0, 1)[None]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--images", required=True)
    ap.add_argument("--labels", help="optional verified.json-style label file")
    ap.add_argument("--model", required=True, help="path to .onnx model")
    ap.add_argument("--classes", required=True, help="imagenet_classes.txt")
    ap.add_argument("--input-size", type=int, default=224)
    ap.add_argument("--nhwc", action="store_true", help="model expects NHWC input")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    here = Path(__file__).resolve().parent

    def resolve(p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else here / path

    labels = {}
    if args.labels:
        for row in json.loads(resolve(args.labels).read_text()):
            labels[str(row["post_id"])] = row["category"]
    classes = resolve(args.classes).read_text().splitlines()

    sess = ort.InferenceSession(
        str(resolve(args.model)), providers=["CPUExecutionProvider"]
    )
    input_name = sess.get_inputs()[0].name

    files = sorted(resolve(args.images).glob("*.jpg"))
    results, infer_secs = [], 0.0
    for f in files:
        t0 = time.perf_counter()
        logits = sess.run(
            None, {input_name: (preprocess(f, args.input_size).transpose(0, 2, 3, 1) if args.nhwc else preprocess(f, args.input_size))}
        )[0][0]
        # Some zoo models emit logits, others (EfficientNet-Lite) probabilities.
        if logits.min() >= 0 and abs(logits.sum() - 1.0) < 1e-3:
            probs = logits
        else:
            probs = np.exp(logits - logits.max())
            probs = probs / probs.sum()
        infer_secs += time.perf_counter() - t0
        top = np.argsort(probs)[::-1][:5]
        results.append(
            {
                "file": f.name,
                "post_id": f.stem,
                "label": labels.get(f.stem),
                "cat_prob": round(float(probs[list(CAT_CLASSES)].sum()), 6),
                "dog_prob": round(float(probs[list(DOG_CLASSES)].sum()), 6),
                "top5": [
                    {"class": classes[i], "prob": round(float(probs[i]), 6)}
                    for i in top
                ],
            }
        )

    out = {
        "model": Path(args.model).name,
        "images_dir": Path(args.images).name,
        "n_images": len(files),
        "model_bytes_on_disk": resolve(args.model).stat().st_size,
        "image_infer_secs_total": round(infer_secs, 3),
        "secs_per_image": round(infer_secs / max(len(files), 1), 4),
        "peak_rss_mb": round(
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1
        ),
        "results": results,
    }
    Path(args.out).write_text(json.dumps(out, indent=1))
    print(
        f"{len(files)} images, {out['secs_per_image']} s/image, "
        f"peak RSS {out['peak_rss_mb']} MB -> {args.out}"
    )


if __name__ == "__main__":
    main()

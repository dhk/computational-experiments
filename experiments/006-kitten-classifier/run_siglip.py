#!/usr/bin/env python3
"""Zero-shot SigLIP (base patch16-224, quantized ONNX) image classification.

Rung 3 of the Pi o'clock kitten-classifier experiment: same six prompts as
the CLIP rung, but SigLIP scores each prompt independently with a sigmoid
(not a softmax over prompts), so scores are meant to be calibrated
probabilities that the caption matches the image.

Usage:
    python run_siglip.py --images cropped/ --labels verified.json \
        --model-dir models/siglip-base-patch16-224 \
        --out results-siglip-cropped.json

Model files (download separately, e.g. from
https://huggingface.co/Xenova/siglip-base-patch16-224):
    <model-dir>/tokenizer.json
    <model-dir>/onnx/vision_model_quantized.onnx
    <model-dir>/onnx/text_model_quantized.onnx

Labels file (optional): JSON list of {"post_id": ..., "category": ...};
image files are expected to be named "<post_id>.jpg". Without labels the
script just reports per-image prompt scores.

Scoring: logit = LOGIT_SCALE * cosine(image, text) + LOGIT_BIAS, then
sigmoid. The constants are the model's trained logit_scale (exp) and
logit_bias, recovered exactly by regressing the combined model's
logits_per_image output on cosine similarity (residual ~1e-11); they are
not in config.json. Text is padded to 64 tokens, as SigLIP was trained;
shorter padding badly distorts embeddings. Output carries both the raw
sigmoid scores and a softmax-normalized version for comparison with CLIP.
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
# SigLIP preprocessor_config: resize to 224x224, mean/std 0.5
LOGIT_SCALE = 117.3308  # exp(trained logit_scale)
LOGIT_BIAS = -12.9324
MAX_TEXT_LEN = 64


def preprocess(path: Path) -> np.ndarray:
    """Resize to 224x224 (bicubic), normalize with mean/std 0.5."""
    img = Image.open(path).convert("RGB").resize((224, 224), Image.BICUBIC)
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = (arr - 0.5) / 0.5
    return arr.transpose(2, 0, 1)[None]


def text_embeddings(model_dir: Path, prompts: list[str]) -> np.ndarray:
    tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
    ids = np.zeros((len(prompts), MAX_TEXT_LEN), dtype=np.int64)
    for i, p in enumerate(prompts):
        seq = tok.encode(p).ids[:MAX_TEXT_LEN]
        ids[i, : len(seq)] = seq
    sess = ort.InferenceSession(
        str(model_dir / "onnx" / "text_model_quantized.onnx"),
        providers=["CPUExecutionProvider"],
    )
    embeds = sess.run(None, {"input_ids": ids})[1]  # pooler_output
    return embeds / np.linalg.norm(embeds, axis=-1, keepdims=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--images", required=True, help="directory of .jpg images")
    ap.add_argument("--labels", help="optional verified.json-style label file")
    ap.add_argument("--model-dir", default="models/siglip-base-patch16-224")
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
        embeds = vision.run(None, {"pixel_values": pixels})[1]  # pooler_output
        embeds = embeds / np.linalg.norm(embeds, axis=-1, keepdims=True)
        cos = (embeds @ text_embeds.T)[0]
        logits = LOGIT_SCALE * cos + LOGIT_BIAS
        sigmoid = 1.0 / (1.0 + np.exp(-logits))
        soft = np.exp(logits - logits.max())
        soft = soft / soft.sum()
        infer_secs += time.perf_counter() - t0
        results.append(
            {
                "file": f.name,
                "post_id": f.stem,
                "label": labels.get(f.stem),
                "predicted": PROMPTS[int(sigmoid.argmax())],
                "scores_sigmoid": {
                    p: round(float(s), 6) for p, s in zip(PROMPTS, sigmoid)
                },
                "scores_softmax": {
                    p: round(float(s), 6) for p, s in zip(PROMPTS, soft)
                },
                "cosine": {p: round(float(s), 6) for p, s in zip(PROMPTS, cos)},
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
        "model": "Xenova/siglip-base-patch16-224 quantized ONNX (vision+text)",
        "prompts": PROMPTS,
        "logit_scale": LOGIT_SCALE,
        "logit_bias": LOGIT_BIAS,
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

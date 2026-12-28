# Kitten classifier experiment — code

Cheapest-possible local models for picking postable kitten images from a
photo archive. Design and results: `classifier-experiment.md`,
`results-rung1-2.md`, `results-rung3.md`.

## Reproduce

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Download models (not in the repo):

- CLIP ViT-B/32 quantized ONNX from
  https://huggingface.co/Xenova/clip-vit-base-patch32 —
  `tokenizer.json`, `onnx/vision_model_quantized.onnx`,
  `onnx/text_model_quantized.onnx` into `models/clip-vit-base-patch32/`
  (keep the `onnx/` subfolder).
- SigLIP base patch16-224 quantized ONNX from
  https://huggingface.co/Xenova/siglip-base-patch16-224 —
  `tokenizer.json`, `onnx/vision_model_quantized.onnx`,
  `onnx/text_model_quantized.onnx` into `models/siglip-base-patch16-224/`.
- MobileNetV2 / EfficientNet-Lite4 from the ONNX model zoo
  (https://github.com/onnx/models,
  `validated/vision/classification/mobilenet/model/mobilenetv2-7.onnx`,
  `validated/vision/classification/efficientnet-lite4/model/efficientnet-lite4-11.onnx`)
  into `models/imagenet/`, plus `imagenet_classes.txt` from
  https://raw.githubusercontent.com/pytorch/hub/master/imagenet_classes.txt

Run (images are `<post_id>.jpg`; `--labels` takes a JSON list of
`{"post_id": ..., "category": ...}` and is optional):

```sh
.venv/bin/python run_clip.py --images cropped --labels verified.json \
    --out results-clip-cropped.json
.venv/bin/python run_clip.py --images thumbs --labels verified.json \
    --out results-clip-uncropped.json
.venv/bin/python run_imagenet.py --images cropped --labels verified.json \
    --model models/imagenet/mobilenetv2-7.onnx \
    --classes models/imagenet/imagenet_classes.txt \
    --out results-mobilenetv2-cropped.json
.venv/bin/python run_imagenet.py --images cropped --labels verified.json \
    --model models/imagenet/efficientnet-lite4-11.onnx \
    --classes models/imagenet/imagenet_classes.txt --nhwc \
    --out results-efficientnetlite4-cropped.json
```

Rung 3 (SigLIP, same prompts; sigmoid + softmax-normalized scores):

```sh
.venv/bin/python run_siglip.py --images cropped --labels verified.json \
    --out results-siglip-cropped.json
```

`crop_reddit.py` removes the Reddit screenshot footer ("Posted in
r/kittens by u/…") from `thumbs/` into `cropped/` — that footer is label
leakage, so classifiers run on cropped images; uncropped is the ablation.

Note: `tokenizers` is pinned to 0.22.1; the 1.x API broke
`Tokenizer.encode` compatibility used here.

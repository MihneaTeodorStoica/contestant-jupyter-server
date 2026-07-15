# #!/usr/bin/env python3
# """
# Pre-download all models and NLP resources needed by the test suite.
# Run this script ONCE while the machine has internet access.

# Everything is saved to the default cache directories (besides GloVe, which is saved locally in ./glove6B/):
#   - HuggingFace models : ~/.cache/huggingface
#   - NLTK data          : ~/nltk_data
#   - Torch checkpoints  : ~/.cache/torch/hub/checkpoints

# Usage:
#     python download_models.py                  # descarca tot (default)
#     python download_models.py --skip-glove     # sare peste GloVe (~822MB)
#     python download_models.py --skip-nltk
#     python download_models.py --skip-hf
#     python download_models.py --skip-torch
#     python download_models.py --skip-spacy
#     python download_models.py --cache-dir /data/model-cache
# """

# import argparse
# import sys
# import os
# import traceback

# OK   = 0
# FAIL = 0

# def step(label):  print(f"\n  >> {label}")
# def ok(label):
#     global OK;  print(f"     OK   {label}");  OK += 1
# def fail(label, exc):
#     global FAIL;  print(f"     FAIL {label} -- {exc}");  traceback.print_exc();  FAIL += 1


# def main(args):
#     if args.cache_dir:
#         os.environ["HF_HOME"] = args.cache_dir
#         os.environ["TRANSFORMERS_CACHE"] = args.cache_dir
#         print(f"[INFO] HuggingFace cache directory set to: {args.cache_dir}")

#     # ============================================================================
#     # SECTION 1: NLTK
#     # ============================================================================
#     if not args.skip_nltk:
#         print("\n" + "=" * 70)
#         print("SECTION 1: NLTK DATA")
#         print("=" * 70)
#         import nltk
#         for path, name in [
#             ("tokenizers/punkt",                      "punkt"),
#             ("tokenizers/punkt_tab",                  "punkt_tab"),
#             ("taggers/averaged_perceptron_tagger",     "averaged_perceptron_tagger"),
#             ("taggers/averaged_perceptron_tagger_eng", "averaged_perceptron_tagger_eng"),
#             ("corpora/stopwords",                      "stopwords"),
#             ("corpora/wordnet",                        "wordnet"),
#             ("corpora/omw-1.4",                        "omw-1.4"),
#             ("chunkers/maxent_ne_chunker",             "maxent_ne_chunker"),
#             ("corpora/words",                          "words"),
#         ]:
#             step(f"nltk -- {name}")
#             try:
#                 nltk.download(name, quiet=False)
#                 ok(name)
#             except Exception as e:
#                 fail(name, e)

#     # ============================================================================
#     # SECTION 2: spaCy
#     # ============================================================================
#     if not args.skip_spacy:
#         print("\n" + "=" * 70)
#         print("SECTION 2: SPACY MODELS")
#         print("=" * 70)
#         import subprocess
#         for model_name, description in [
#             ("en_core_web_sm", "Small English pipeline -- POS tagging, NER, dependency parsing"),
#             ("en_core_web_md", "Medium English pipeline -- adds 20k word vectors"),
#         ]:
#             step(f"spacy -- {model_name}  ({description})")
#             try:
#                 import importlib
#                 importlib.import_module(model_name.replace("-", "_"))
#                 ok(f"{model_name} already installed")
#             except ImportError:
#                 try:
#                     subprocess.run(
#                         [sys.executable, "-m", "spacy", "download", model_name],
#                         check=True, capture_output=True, text=True
#                     )
#                     ok(model_name)
#                 except subprocess.CalledProcessError as e:
#                     fail(model_name, e.stderr)

#     # ============================================================================
#     # SECTION 3: HuggingFace
#     # ============================================================================
#     if not args.skip_hf:
#         print("\n" + "=" * 70)
#         print("SECTION 3: HUGGINGFACE MODELS")
#         print("=" * 70)
            
#         import torch
#         from transformers import (
#             AutoTokenizer,
#             AutoModel,
#             AutoModelForMaskedLM,
#             AutoImageProcessor,
#             AutoFeatureExtractor,
#             CLIPModel,
#             CLIPProcessor,
#         )

#         from diffusers import (
#             StableDiffusionPipeline,
#             AutoencoderKL,
#         )

#         # Cache path
#         save_path="hfmodels/"
#         os.makedirs(save_path)

#         # =========================================================================
#         # TRANSFORMERS MODELS
#         # =========================================================================
#         VISION_IDS = {"google/vit-base-patch16-224"}
#         CLIP_IDS = {"openai/clip-vit-base-patch32"}
#         for model_id, loader_cls, description, size in [
#             ("distilbert-base-uncased",       AutoModelForMaskedLM, "DistilBERT",  "260 MB"),
#             ("google/vit-base-patch16-224",   AutoModel,            "ViT-B/16",    "330 MB"),
#             ("openai/clip-vit-base-patch32",  CLIPModel,            "CLIP ViT-B/32", "600 MB"),
#             ("BAAI/bge-small-en-v1.5",        AutoModel,            "BGE SMALL en v1.5", "133 MB"),
#             ("BAAI/bge-small-en-v1.5",        AutoTokenizer,            "BGE SMALL en v1.5", "133 MB"),
#         ]:
#             step(f"{model_id}  [{size}]  --  {description}")

#             model_dir = os.path.join(save_path, model_id.replace("/", "--"))

#             try:
#                 # ---------------- TOKENIZER / PROCESSORS ----------------
#                 if model_id in CLIP_IDS:
#                     processor = CLIPProcessor.from_pretrained(model_id)
#                     processor.save_pretrained(model_dir)
#                     ok(f"clip processor: {model_id}")

#                 elif model_id in VISION_IDS:
#                     try:
#                         processor = AutoImageProcessor.from_pretrained(model_id)
#                         processor.save_pretrained(model_dir)
#                         ok(f"image processor: {model_id}")
#                     except Exception:
#                         processor = AutoFeatureExtractor.from_pretrained(model_id)
#                         processor.save_pretrained(model_dir)
#                         ok(f"feature extractor: {model_id}")

#                 else:
#                     tokenizer = AutoTokenizer.from_pretrained(model_id)
#                     tokenizer.save_pretrained(model_dir)
#                     ok(f"tokenizer: {model_id}")

#                 # ---------------- MODEL WEIGHTS ----------------
#                 model = loader_cls.from_pretrained(model_id)
#                 model.save_pretrained(model_dir)
#                 del model

#                 ok(f"model weights: {model_id}")

#             except Exception as e:
#                 fail(f"{model_id}", e)

#         # =========================================================================
#         # DIFFUSERS
#         # =========================================================================

#         dtype = torch.float32

#         # ---------------- Stable Diffusion ----------------
#         step("stable-diffusion-v1-5 [~4GB]")

#         try:
#             sd_dir = os.path.join(save_path, "stable-diffusion-v1-5")

#             pipe = StableDiffusionPipeline.from_pretrained(
#                 "runwayml/stable-diffusion-v1-5",
#                 torch_dtype=dtype,
#                 safety_checker=None,
#             )

#             pipe.save_pretrained(sd_dir)
#             del pipe

#             ok("stable-diffusion-v1-5")

#         except Exception as e:
#             fail("stable-diffusion-v1-5", e)

#         # ---------------- VAE ----------------
#         step("sd-vae-ft-mse [~335MB]")

#         try:
#             vae_dir = os.path.join(save_path, "sd-vae-ft-mse")

#             vae = AutoencoderKL.from_pretrained(
#                 "stabilityai/sd-vae-ft-mse",
#                 torch_dtype=dtype,
#             )

#             vae.save_pretrained(vae_dir)
#             del vae

#             ok("sd-vae-ft-mse")

#         except Exception as e:
#             import traceback
#             traceback.print_exc()
#             fail("sd-vae-ft-mse", e)

#     # ============================================================================
#     # SECTION 4: torchvision
#     # ============================================================================
#     if not args.skip_torch:
#         print("\n" + "=" * 70)
#         print("SECTION 4: TORCHVISION PRETRAINED MODELS")
#         print("=" * 70)
#         import torchvision.models as models
#         for loader_fn, weights_enum, description, size in [
#             (models.resnet18,           models.ResNet18_Weights.DEFAULT,          "ResNet-18",         "45 MB"),
#             (models.efficientnet_b0,    models.EfficientNet_B0_Weights.DEFAULT,   "EfficientNet-B0",   "20 MB"),
#             (models.mobilenet_v3_small, models.MobileNet_V3_Small_Weights.DEFAULT,"MobileNetV3 Small", "9 MB"),
#             (models.detection.fasterrcnn_mobilenet_v3_large_fpn, models.detection.FasterRCNN_MobileNet_V3_Large_FPN_Weights.DEFAULT, "Faster R-CNN MobileNetV3 Large FPN", "35 MB"),
#             (models.inception_v3, models.Inception_V3_Weights.DEFAULT, "Inception v3", "~100 MB"),
#         ]:
#             step(f"{description}  [{size}]")
#             try:
#                 m = loader_fn(weights=weights_enum)
#                 del m
#                 ok(description)
#             except Exception as e:
#                 fail(description, e)

#     # ============================================================================
#     # SECTION 5: GloVe 6B 50d (~170MB)
#     # ============================================================================
#     if not args.skip_glove:
#         print("\n" + "=" * 70)
#         print("SECTION 5: GLOVE 6B 50d WORD VECTORS (~170 MB)")
#         print("=" * 70)
#         import urllib.request

#         GLOVE_URL = "https://huggingface.co/JeremiahZ/glove/resolve/main/glove.6B.50d.txt"
#         GLOVE_FILE = os.path.join("glove6B", "glove.6B.50d.txt")

#         step("Downloading glove.6B.50d.txt (~170 MB)")
#         try:
#             os.makedirs("glove6B", exist_ok=True)
#             urllib.request.urlretrieve(GLOVE_URL, GLOVE_FILE)
#             ok("glove.6B.50d.txt downloaded")
#         except Exception as e:
#             fail("glove.6B.50d.txt download", e)


#     # ============================================================================
#     # SECTION 6: FastText
#     # ============================================================================
#     print("\n" + "=" * 70)
#     print("SECTION 6: FastText RO + EN")
#     print("=" * 70)

#     FASTTEXT_FILES = [
#         {
#             "name": "wiki.ro.small.vec",
#             "id":   "1AbRTRAI6CnpW33wf7lv7wdrfacFqAjeb",
#             "dest": os.path.join("fasttext", "ro.vec"),
#         },
#         {
#             "name": "wiki.en.small.vec",
#             "id":   "147PtS_jNS5NLakvJ51OOo6fUZ8W1PGVw",
#             "dest": os.path.join("fasttext", "en.vec"),
#         },
#     ]
#     os.makedirs("fasttext", exist_ok=True)

#     def download_gdrive(file_id, dest):
#         import subprocess
#         subprocess.run(
#             [sys.executable, "-m", "pip", "install", "-q", "gdown"],
#             check=True
#         )
#         import gdown
#         gdown.download(id=file_id, output=dest, quiet=False)

#     for ft in FASTTEXT_FILES:
#         step(f"Downloading fasttext/{ft['name']}")
#         try:
#             if os.path.isfile(ft["dest"]):
#                 ok(f"{ft['name']} already exists, skipping")
#                 continue
#             download_gdrive(ft["id"], ft["dest"])
#             size_mb = os.path.getsize(ft["dest"]) / 1024 / 1024
#             ok(f"{ft['name']} downloaded ({size_mb:.1f} MB)")
#         except Exception as e:
#             fail(f"fasttext/{ft['name']}", e)


#     # ============================================================================
#     # Summary
#     # ============================================================================
#     print("\n" + "=" * 70)
#     print("DOWNLOAD SUMMARY")
#     print("=" * 70)
#     print(f"  Successful : {OK}")
#     print(f"  Failed     : {FAIL}\n")
#     if FAIL > 0:
#         print("SOME DOWNLOADS FAILED -- check the output above for details.")
#         sys.exit(1)
#     else:
#         print("ALL DOWNLOADS COMPLETE -- environment is ready for offline use.")
#         sys.exit(0)


# if __name__ == "__main__":
#     parser = argparse.ArgumentParser(description="Pre-download models and NLP data.")
#     parser.add_argument("--skip-nltk",  action="store_true", help="Sare peste NLTK")
#     parser.add_argument("--skip-hf",    action="store_true", help="Sare peste HuggingFace")
#     parser.add_argument("--skip-torch", action="store_true", help="Sare peste torchvision")
#     parser.add_argument("--skip-spacy", action="store_true", help="Sare peste spaCy")
#     parser.add_argument("--skip-glove", action="store_true", help="Sare peste GloVe (~822MB)")
#     parser.add_argument("--cache-dir",  default=None,        help="Override HuggingFace cache directory")
#     args = parser.parse_args()
#     main(args)

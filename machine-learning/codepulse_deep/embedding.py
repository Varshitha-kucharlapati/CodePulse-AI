import hashlib
import json
from pathlib import Path

import numpy as np

MODEL = "huggingface/CodeBERTa-small-v1"
REVISION = "e93b5898cff07f03f1c1c09cde284d1b85962363"
TOKENS = 128
TRUSTED_MANIFEST = Path(__file__).resolve().parents[1] / "codeberta-checkpoint.json"


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


class Encoder:
    def __init__(self, directory, device, weights_manifest):
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.torch = torch
        self.device = torch.device(device)
        if self.device.type == "cuda" and not torch.cuda.is_available():
            raise ValueError("CUDA was requested but this PyTorch runtime has no usable GPU")
        torch.set_num_threads(2)
        directory = Path(directory)
        if digest(Path(weights_manifest)) != digest(TRUSTED_MANIFEST):
            raise ValueError("Checkpoint manifest is not the trusted CodePulse manifest")
        pinned = json.loads(Path(weights_manifest).read_text(encoding="utf-8"))
        if pinned["model"] != MODEL or pinned["revision"] != REVISION:
            raise ValueError("Wrong pretrained checkpoint identity")
        required = {
            "config.json",
            "merges.txt",
            "vocab.json",
            "tokenizer_config.json",
            "pytorch_model.bin",
        }
        if set(pinned["sha256"]) != required or (directory / "tokenizer.json").exists():
            raise ValueError("Checkpoint file layout does not match the pinned encoder")
        if any(digest(directory / name) != expected for name, expected in pinned["sha256"].items()):
            raise ValueError("Pretrained weights or tokenizer checksum mismatch")
        self.tokenizer = AutoTokenizer.from_pretrained(
            directory, local_files_only=True, trust_remote_code=False
        )
        self.model = AutoModel.from_pretrained(
            directory,
            local_files_only=True,
            trust_remote_code=False,
            weights_only=True,
            use_safetensors=False,
            add_pooling_layer=False,
        )
        self.model.requires_grad_(False).eval().to(self.device)
        self.parameter_count = sum(item.numel() for item in self.model.parameters())
        self.checkpoint_bytes = (directory / "pytorch_model.bin").stat().st_size
        self.token_count = 0

    def encode(self, texts):
        tokens = self.tokenizer(
            texts, truncation=True, max_length=TOKENS, padding=True, return_tensors="pt"
        )
        self.token_count += int(tokens["attention_mask"].sum())
        inputs = {name: value.to(self.device) for name, value in tokens.items()}
        with self.torch.inference_mode():
            hidden = self.model(**inputs).last_hidden_state
            mask = inputs["attention_mask"].unsqueeze(-1)
            pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1)
            values = pooled.cpu().numpy()
        if not np.isfinite(values).all():
            raise ValueError("Non-finite pretrained representation")
        return values

"""Turns a question into 384 numbers that capture its meaning, in many languages.

Uses multilingual-e5-small (MIT licence) in a compressed ONNX form, so it runs on a plain CPU.
"""

import hashlib
from pathlib import Path

import numpy as np
import onnxruntime
from numpy.typing import NDArray
from tokenizers import Tokenizer, Truncation

FOLDER = Path("artifacts/embedding")
SOURCE = "https://huggingface.co/Xenova/multilingual-e5-small"
REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
FILES = {
    "model_quantized.onnx": "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
}
MAX_TOKENS = 512  # The model's own limit. Later text is ignored.

Vector = NDArray[np.float64]


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class Embedder:
    def __init__(self, folder: Path = FOLDER) -> None:
        for name, checksum in FILES.items():
            if sha256(folder / name) != checksum:
                raise ValueError(f"{name} is not the expected file")
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        tokenizer.truncation = Truncation(max_length=MAX_TOKENS)
        tokenizer.padding = None
        self._tokenizer = tokenizer.compile()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2  # Small cloud containers have one or two CPUs.
        self._session = onnxruntime.InferenceSession(
            str(folder / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {i.name for i in self._session.get_inputs()}

    def embed(self, text: str) -> Vector:
        encoded = self._tokenizer.encode(f"query: {text}")  # E5 models expect this prefix.
        ids = np.array([encoded.ids], dtype=np.int64)
        every = {
            "input_ids": ids,
            "attention_mask": np.ones_like(ids),
            "token_type_ids": np.zeros_like(ids),
        }
        feed = {name: value for name, value in every.items() if name in self._inputs}
        words = np.asarray(self._session.run(None, feed)[0])[0]
        mean = words.mean(axis=0).astype(np.float64)
        return np.asarray(mean / np.linalg.norm(mean), dtype=np.float64)

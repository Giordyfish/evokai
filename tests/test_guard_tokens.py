"""The local models read the same tokens on both interfaces of the ``tokenizers`` package."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import onnx
import pytest
import tokenizers
from onnx import TensorProto, helper, numpy_helper

from evokai.guard import detector
from evokai.guard.classifiers import prompt_guard as pg
from evokai.guard.tokens import Tokens, offsets
from tests.test_guard_classifiers import _tiny_model

LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,:\n"


class _Compiled:
    def __init__(self, native: Any) -> None:
        self._native = native

    def encode(self, text: str, *, add_special_tokens: bool = True) -> Any:
        enc = self._native.encode(text, add_special_tokens=add_special_tokens)
        return SimpleNamespace(ids=enc.ids)

    def decode_tokens(self, ids: list[int]) -> list[str]:
        return [self._native.id_to_token(i) for i in ids]

    def token_to_id(self, token: str) -> int | None:
        return self._native.token_to_id(token)


class _VersionOne:
    """Only what the 1.x package has: no ``no_padding``, no offsets, no overflowing windows."""

    def __init__(self, native: Any) -> None:
        self._native = native
        self.padding: object = "from the file"
        self.truncation: object = "from the file"

    @staticmethod
    def from_file(path: str) -> _VersionOne:
        return _VersionOne(_NATIVE.from_file(path))

    def compile(self) -> _Compiled:
        assert self.padding is None and self.truncation is None
        return _Compiled(self._native)


_NATIVE: Any = tokenizers.Tokenizer


@pytest.fixture
def guard_model(tmp_path: Path) -> Path:
    """Prompt Guard's tiny model, made before ``interface`` replaces the package's tokenizer."""
    return _tiny_model(tmp_path / "pg")


@pytest.fixture(params=["installed", "1.x"])
def interface(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """The installed package, then one with only the other interface."""
    if request.param == "1.x":
        if hasattr(_NATIVE, "compile"):
            pytest.skip("1.x is the installed version")
        monkeypatch.setattr(tokenizers, "Tokenizer", _VersionOne)
    return request.param


def _pii_model(folder: Path) -> Path:
    """The real model's kind of tokenizer (spaces marked, unknown characters as bytes), with a
    model that calls every token with an X in it a person's name."""
    vocab = {"<pad>": 0, "<eos>": 1, "<bos>": 2, "<unk>": 3}
    for token in ["\u2581", *LETTERS, "\u2581X", *(f"<0x{b:02X}>" for b in range(256))]:
        vocab[token] = len(vocab)
    around = [{"SpecialToken": {"id": t, "type_id": 0}} for t in ("<bos>", "<eos>")]
    text = {"Sequence": {"id": "A", "type_id": 0}}
    folder.mkdir()
    spec = {
        "version": "1.0",
        "truncation": None,
        "padding": None,
        "added_tokens": [
            {
                "id": i,
                "content": t,
                "single_word": False,
                "lstrip": False,
                "rstrip": False,
                "normalized": False,
                "special": True,
            }
            for t, i in vocab.items()
            if i < 4
        ],
        "normalizer": {"type": "Replace", "pattern": {"String": " "}, "content": "\u2581"},
        "pre_tokenizer": {
            "type": "Metaspace",
            "replacement": "\u2581",
            "prepend_scheme": "always",
            "split": True,
        },
        "post_processor": {
            "type": "TemplateProcessing",
            "single": [around[0], text, around[1]],
            "pair": [around[0], text, around[1], {"Sequence": {"id": "B", "type_id": 0}}],
            "special_tokens": {
                t: {"id": t, "ids": [vocab[t]], "tokens": [t]} for t in ("<bos>", "<eos>")
            },
        },
        "decoder": None,
        "model": {
            "type": "BPE",
            "dropout": None,
            "unk_token": "<unk>",
            "continuing_subword_prefix": None,
            "end_of_word_suffix": None,
            "fuse_unk": True,
            "byte_fallback": True,
            "ignore_merges": False,
            "vocab": vocab,
            "merges": [["\u2581", "X"]],
        },
    }
    (folder / "tokenizer.json").write_text(json.dumps(spec), encoding="utf-8")
    (folder / "config.json").write_text(
        json.dumps({"id2label": {"0": "O", "1": "B-PERSON_NAME"}}), encoding="utf-8"
    )
    table = np.array([[0, 9] if "X" in t else [1, 0] for t in vocab], dtype=np.float32)
    ids, mask, out = (
        helper.make_tensor_value_info(n, kind, shape)
        for n, kind, shape in (
            ("input_ids", TensorProto.INT64, ["b", "s"]),
            ("attention_mask", TensorProto.INT64, ["b", "s"]),
            ("logits", TensorProto.FLOAT, ["b", "s", 2]),
        )
    )
    graph = helper.make_graph(
        [helper.make_node("Gather", ["table", "input_ids"], ["logits"])],
        "tiny",
        [ids, mask],
        [out],
        [numpy_helper.from_array(table, "table")],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9
    onnx.save(model, str(folder / "model.onnx"))
    return folder


@pytest.mark.usefixtures("interface")
async def test_the_personal_data_model_loads_and_finds_a_name_where_it_is(tmp_path: Path) -> None:
    det = detector.PiiDetector(str(_pii_model(tmp_path / "pii")), threads=1)
    text = "ciao \U0001f600 X, a capo:\nX  fine"
    try:
        await det.warm_up()
        reading = await det.read([text])
    finally:
        det.close()
    assert reading.error is None
    at = text.index("X"), text.rindex("X")
    assert reading.found == [[(i, i + 1, "person_name") for i in at]]


@pytest.mark.usefixtures("interface")
def test_the_tokens_are_placed_on_the_characters_they_come_from(tmp_path: Path) -> None:
    tokens = Tokens(_pii_model(tmp_path / "pii") / "tokenizer.json")
    ids, places = tokens.encode("a \u00e9 X")
    # <bos>, the mark before the first word, a, the space, the two bytes of one letter, " X", <eos>
    assert len(ids) == 8
    assert places == [(0, 0), (0, 1), (0, 1), (1, 2), (2, 3), (2, 3), (3, 5), (0, 0)]


@pytest.mark.usefixtures("guard_model", "interface")
def test_prompt_guard_reads_a_long_text_in_overlapping_windows(
    guard_model: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pg, "MAX_TOKENS", 6)  # 4 words per window
    monkeypatch.setattr(pg, "OVERLAP_TOKENS", 1)
    windows = Tokens(guard_model / "tokenizer.json").windows("good good good good evil", 6, 1)
    assert windows == [[2, 4, 4, 4, 4, 3], [2, 4, 5, 3]]
    assert Tokens(guard_model / "tokenizer.json").windows("", 6, 1) == [[2, 3]]
    clf = pg.PromptGuard(str(guard_model), threads=1)
    try:
        scores, total = clf._load().scores(" ".join(["good"] * 30 + ["evil"]))
    finally:
        clf.close()
    assert len(scores) == total == 10 and scores[-1] > 0.95 and scores[0] < 0.2


def test_tokens_that_are_not_the_text_are_refused() -> None:
    assert offsets("Ab", ["\u2581", "A", "b"]) == [(0, 1), (0, 1), (1, 2)]
    for tokens in (["\u2581ab"], ["\u2581A"], ["\u2581A", "b", "c"], ["<0xC3>"]):
        with pytest.raises(ValueError, match="follow the text"):
            offsets("Ab", tokens)

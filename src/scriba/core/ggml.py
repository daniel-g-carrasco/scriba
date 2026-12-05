"""What a whisper model in whisper.cpp's ggml format is, read from the file.

whisper.cpp loads one format of its own (whisper_model_load, 1.9.4): the
magic 0x67676d6c ("lmgg" on the disk, little-endian), eleven int32
hyperparameters, the mel filters (n_mel, n_fft and their floats), the
vocabulary (a count, then each token as its length and its bytes), and the
tensors to the end of the file, each with its number of dimensions, the
length of its name, its type, its dimensions, its name and its data. It
reads them to the end of the file, looks each up by its name and refuses a
name it does not know, or a file that lacks one its layers ask for. The
same walk is done here, names included and seeking past the data, so that
a file cut short or of another kind is said before whisper-cli is started
on it, in a few milliseconds even for a gigabyte. The weights' values are
not checked: whisper-cli finds those when it loads them.

Other files that pass for models are told apart by their first bytes:
GGUF (the format of llama.cpp, which whisper-cli does not read), a
PyTorch or Transformers checkpoint (a zip, a pickle, safetensors) and
CTranslate2's model.bin. Those have to be converted to ggml first
(whisper.cpp's models/convert-h5-to-ggml.py), which is not done here.

The stream is any binary file object that can seek: the caller opens the
file (core does not touch the disk on its own).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, replace

MAGIC = b"lmgg"                 # 0x67676d6c written little-endian
GGUF = b"GGUF"
MULTILINGUAL_VOCABULARY = 51865  # whisper_is_multilingual: n_vocab >= 51865 (51864: English only)
QUANTISATION_FACTOR = 1000      # GGML_QNT_VERSION_FACTOR: ftype carries the quantisation's version above it
MEL_BANDS = (80, 128)           # 128 since large-v3
# the tensors whisper.cpp builds and looks up by name (whisper_model_load,
# 1.9.4): any other name is refused ("unknown tensor"), and so is a file
# that lacks one. The encoder's, the decoder's, and those of each layer
# ({} is the layer's number)
ENCODER_NAMES = ("encoder.positional_embedding", "encoder.conv1.weight", "encoder.conv1.bias",
                 "encoder.conv2.weight", "encoder.conv2.bias", "encoder.ln_post.weight", "encoder.ln_post.bias")
_LAYER = ("mlp_ln.weight", "mlp_ln.bias", "mlp.0.weight", "mlp.0.bias", "mlp.2.weight", "mlp.2.bias",
          "attn_ln.weight", "attn_ln.bias", "attn.query.weight", "attn.query.bias", "attn.key.weight",
          "attn.value.weight", "attn.value.bias", "attn.out.weight", "attn.out.bias")
_CROSS = tuple("cross_" + name for name in _LAYER[6:])
ENCODER_LAYER_NAMES = tuple("encoder.blocks.{}." + name for name in _LAYER)
DECODER_NAMES = ("decoder.positional_embedding", "decoder.token_embedding.weight", "decoder.ln.weight",
                 "decoder.ln.bias")
DECODER_LAYER_NAMES = tuple("decoder.blocks.{}." + name for name in (*_LAYER, *_CROSS))
ENCODER_TENSORS, ENCODER_LAYER_TENSORS = len(ENCODER_NAMES), len(ENCODER_LAYER_NAMES)
DECODER_TENSORS, DECODER_LAYER_TENSORS = len(DECODER_NAMES), len(DECODER_LAYER_NAMES)
# ggml_type -> (elements in a block, bytes in a block), for the types a
# whisper model can hold (whisper-quantize writes q4_0 to q8_0 and the k-quants)
TYPES = {0: (1, 4), 1: (1, 2), 2: (32, 18), 3: (32, 20), 6: (32, 22), 7: (32, 24), 8: (32, 34), 9: (32, 36),
         10: (256, 84), 11: (256, 110), 12: (256, 144), 13: (256, 176), 14: (256, 210), 15: (256, 292),
         30: (1, 2)}
# ggml_ftype -> the name its tools give it
WEIGHTS = {0: "f32", 1: "f16", 2: "q4_0", 3: "q4_1", 7: "q8_0", 8: "q5_0", 9: "q5_1", 10: "q2_k", 11: "q3_k",
           12: "q4_k", 13: "q5_k", 14: "q6_k"}
SIZES = {4: "tiny", 6: "base", 12: "small", 24: "medium", 32: "large"}   # by the encoder's layers
_MAX_DIMENSIONS = 4
MAX_LAYERS = 64                 # large has 32 a side; a header asking for more is no whisper model
# the least a tensor takes in the file: its three numbers, one dimension,
# the shortest name whisper.cpp knows ("decoder.ln.bias") and two bytes of data
MIN_TENSOR_BYTES = 12 + 4 + len("decoder.ln.bias") + 2
_MAX_NAME = 512
_MAX_TOKEN = 1 << 16


class NotWhisper(ValueError):
    """The file is not a whisper model whisper.cpp can load. `kind` says
    what it is instead: "gguf", "checkpoint" (PyTorch, Transformers,
    safetensors, CTranslate2: to be converted), "truncated", "damaged",
    "unknown"."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind


@dataclass(frozen=True)
class Header:
    vocabulary: int
    audio_context: int
    audio_state: int
    audio_heads: int
    audio_layers: int
    text_context: int
    text_state: int
    text_heads: int
    text_layers: int
    mels: int
    ftype: int
    tensors: int = 0            # counted by the walk to the end of the file

    @property
    def multilingual(self) -> bool:
        return self.vocabulary >= MULTILINGUAL_VOCABULARY

    @property
    def weights(self) -> str:
        """f16, q5_0, ...: how the weights are stored."""
        kind = self.ftype % QUANTISATION_FACTOR
        return WEIGHTS.get(kind, f"type {kind}")

    @property
    def size(self) -> str:
        """tiny to large, by the encoder; "" for a shape OpenAI never published."""
        return SIZES.get(self.audio_layers, "")

    @property
    def lighter_decoder(self) -> bool:
        """Fewer decoder layers than encoder layers: large-v3-turbo (4),
        the distilled models (2)."""
        return self.text_layers < self.audio_layers

    @property
    def expected_tensors(self) -> int:
        return (ENCODER_TENSORS + ENCODER_LAYER_TENSORS * self.audio_layers
                + DECODER_TENSORS + DECODER_LAYER_TENSORS * self.text_layers)

    def tensor_names(self) -> tuple[str, ...]:
        """The names whisper.cpp asks for with these layers, in its order."""
        return tensor_names(self.audio_layers, self.text_layers)

    def memory(self, file_size: int) -> int:
        """Bytes of memory whisper-cli takes for this model, about: the
        weights as they are on the disk, its two caches of keys and values in
        f16 (the decoder's own over 512 positions, the 448 of text padded as
        whisper.cpp does, and the cross one over the audio's) and the
        working buffers. Fitted to what whisper-cli 1.9.4 printed on the RTX
        A2000 for tiny.en, small, large-v3-turbo and a distilled large-v3
        (05/12/2026: 188, 440, 856 and 791 MB, each within 3 % of this):
        the buffers are 13 MB for every 128 of the encoder's width, plus
        110 MB."""
        self_cache = 2 * self.text_layers * 512 * self.text_state * 2
        cross_cache = 2 * self.text_layers * self.audio_context * self.text_state * 2
        buffers = self.audio_state // 128 * 13_000_000 + 110_000_000
        return file_size + self_cache + cross_cache + buffers


def tensor_names(audio_layers: int, text_layers: int) -> tuple[str, ...]:
    """The tensors' names of a whisper model of these layers, as whisper.cpp
    looks them up."""
    return (*ENCODER_NAMES, *(name.format(n) for n in range(audio_layers) for name in ENCODER_LAYER_NAMES),
            *DECODER_NAMES, *(name.format(n) for n in range(text_layers) for name in DECODER_LAYER_NAMES))


def _read(stream, count: int, what: str) -> bytes:
    data = stream.read(count)
    if len(data) != count:
        raise NotWhisper("truncated", f"the file ends inside {what}")
    return data


def _ints(stream, count: int, what: str) -> tuple[int, ...]:
    return struct.unpack(f"<{count}i", _read(stream, 4 * count, what))


def kind_of(start: bytes) -> str:
    """What the first bytes of a file say it is: "ggml", "gguf",
    "checkpoint" or "unknown"."""
    if start[:4] == MAGIC:
        return "ggml"
    if start[:4] == GGUF:
        return "gguf"
    if (start[:2] == b"PK"                                     # a zip: PyTorch's .pt / pytorch_model.bin
            or start[:1] == b"\x80"                            # a pickle: an older PyTorch file
            or (len(start) >= 9 and start[8:9] == b"{")        # safetensors: a length, then its JSON
            or start[:4] == b"\x89HDF"):                       # HDF5: a Keras or TensorFlow checkpoint
        return "checkpoint"
    if len(start) >= 4 and struct.unpack("<I", start[:4])[0] in (5, 6):   # CTranslate2's model.bin: its version
        return "checkpoint"
    return "unknown"


def read_header(stream) -> Header:
    """The hyperparameters, from the start of the file; the stream is left
    after them. NotWhisper when the file is not a ggml whisper model."""
    start = stream.read(16)
    kind = kind_of(start)
    if kind != "ggml":
        detail = {"gguf": "a GGUF file", "checkpoint": "a checkpoint to be converted to ggml"}.get(
            kind, f"no ggml magic ({start[:4].hex()})")
        raise NotWhisper(kind, detail)
    stream.seek(4)
    values = _ints(stream, 11, "the hyperparameters")
    header = Header(*values)
    if header.mels not in MEL_BANDS:
        raise NotWhisper("damaged", f"{header.mels} mel bands, whisper has {' or '.join(map(str, MEL_BANDS))}")
    shape = (header.vocabulary, header.audio_context, header.audio_state, header.audio_heads, header.audio_layers,
             header.text_context, header.text_state, header.text_heads, header.text_layers)
    if (not 51_000 <= header.vocabulary <= 52_000 or min(shape) <= 0 or max(shape[1:]) > 100_000
            or max(header.audio_layers, header.text_layers) > MAX_LAYERS):
        raise NotWhisper("damaged", f"hyperparameters out of whisper's range: {values}")
    if header.ftype % QUANTISATION_FACTOR not in WEIGHTS:
        raise NotWhisper("damaged", f"weights of an unknown type ({header.ftype})")
    return header


def read(stream, length: int) -> Header:
    """The model's header, once the whole file has been walked as whisper.cpp
    reads it (`length`: the file's size in bytes). NotWhisper, with its
    kind, when whisper.cpp would refuse the file: another format, cut short,
    a tensor of an unknown type or of a name it does not know, one of those
    it needs missing or there twice."""
    header = read_header(stream)
    n_mel, n_fft = _ints(stream, 2, "the mel filters")
    if n_mel != header.mels or not 0 < n_fft <= 4096:
        raise NotWhisper("damaged", f"mel filters {n_mel} x {n_fft} for {header.mels} bands")
    stream.seek(4 * n_mel * n_fft, 1)
    (tokens,) = _ints(stream, 1, "the vocabulary")
    if not 0 < tokens <= header.vocabulary:
        raise NotWhisper("damaged", f"{tokens} tokens for a vocabulary of {header.vocabulary}")
    for _ in range(tokens):
        (size,) = struct.unpack("<I", _read(stream, 4, "the vocabulary"))
        if size > _MAX_TOKEN:
            raise NotWhisper("damaged", f"a token of {size} bytes")
        stream.seek(size, 1)
    left = length - stream.tell()
    if header.expected_tensors * MIN_TENSOR_BYTES > left:      # before any name is made from the counts
        raise NotWhisper("truncated", f"{header.expected_tensors} tensors cannot fit in the {left} bytes left")
    count = 0
    expected, seen = set(header.tensor_names()), set()
    while True:
        where = stream.tell()
        if where > length:
            raise NotWhisper("truncated", f"the vocabulary or a tensor ends past the file ({where} of {length})")
        if where == length:
            break
        dimensions, name_length, kind = _ints(stream, 3, "a tensor's header")
        if not 0 < dimensions <= _MAX_DIMENSIONS or not 0 < name_length <= _MAX_NAME:
            raise NotWhisper("damaged", f"tensor {count + 1}: {dimensions} dimensions, a name of {name_length}")
        if kind not in TYPES:
            raise NotWhisper("damaged", f"tensor {count + 1}: unknown type {kind}")
        shape = _ints(stream, dimensions, "a tensor's header")
        name = _read(stream, name_length, "a tensor's name").decode("utf-8", "replace")
        if name not in expected or name in seen:
            raise NotWhisper("damaged", f"tensor {count + 1}: {name!r} " + (
                "is there twice" if name in seen else "is not one whisper.cpp knows"))
        seen.add(name)
        elements = 1
        for n in shape:
            if n <= 0:
                raise NotWhisper("damaged", f"tensor {count + 1}: dimension {n}")
            elements *= n
        block, size = TYPES[kind]
        if elements % block:
            raise NotWhisper("damaged", f"tensor {count + 1}: {elements} elements in blocks of {block}")
        stream.seek(elements // block * size, 1)
        count += 1
    if seen != expected:
        lacking = sorted(expected - seen)
        raise NotWhisper("truncated", f"{count} tensors, the layers ask for {header.expected_tensors}: "
                                      f"{lacking[0]} and {len(lacking) - 1} more are missing")
    return replace(header, tensors=count)

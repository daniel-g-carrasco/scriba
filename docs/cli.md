# Meeting commands

Use `scriba-cli.exe` on Windows, or
`flatpak run --command=scriba io.github.daniel_g_carrasco.scriba` with the Flatpak.
In a checkout, use `python bin/scriba`.

| Command | Arguments |
|---|---|
| `list` | `--since YYYY-MM-DD` filters the recording date inclusively. |
| `show MEETING` | `--format md\|txt\|srt\|json` selects the output. The default is Markdown. |
| `voices MEETING` | Displays speaker labels, saved names, speaking time and Teams proposals. |
| `search TEXT` | `--meeting MEETING` limits a case-insensitive substring search. |
| `names MEETING` | Repeat `--set "Speaker 1=Ada"` and `--clear "Speaker 2"` as needed. `--me "Speaker 1"` sets your voice. Stable `Speaker N` and Italian `Parlante N` labels both work. |

Pass a meeting folder, meeting JSON, recording MKA, date, or unique part
of the title as `MEETING`. If several meetings match, the command lists the
candidates on standard error. Use `--folder` to override the recordings folder
from Preferences.

The meeting commands use saved files and MKA metadata. They run without a
window or speech models. `names` rewrites the existing transcript formats,
using the saved original labels. Giving your voice a name also saves it in
Preferences when the default name is still in use. An unfinished edit in the
window prevents `names` from changing that meeting.

## JSON schema, version 1

`--json` prints one object on standard output. `show --format json` has the same
output as `show --json`. Every object has integer `schema: 1`. Dates are local
ISO 8601 strings. Durations and line times are seconds unless the field says
`minutes`. The file paths are absolute. Optional scalar values are `null`.

| Command | Other top-level fields |
|---|---|
| `list` | `meetings`, an array of meeting objects in ascending date order. |
| `show` | `meeting` and `lines`, an array of line objects in transcript order. |
| `voices` | `voices`, an array of voice objects. |
| `search` | `matches`, an array of line objects with an additional `meeting` field. |
| `names` | `meeting`, `names` (map of stable labels to strings), and `me` (stable label or empty string). |

- A meeting has `date`, `title`, `duration`, `transcribed` (boolean), `voices`
  (integer), `names` (map), and `path` (the meeting folder).
- A line has `start`, `end`, `speaker` (stable label or `null`), `name` (saved
  name or `null`), `text`, and `doubts` (array of diagnostic keys).
- A voice has `label`, `name`, `me` (boolean), `lines` (integer), `first`,
  `minutes`, and `proposal`. A proposal has `name`, `origin` (`teams` or
  `voice`), `heard_seconds`, and `coverage` (fraction of the voice heard in
  the Teams observation). A voice match has zero observed time and coverage.

Exit status 0 is success. Exit status 1 is a meeting or file error. Exit
status 2 is a usage error. Errors go to standard error and have no JSON body.

# Your own whisper models

Besides Fast (large-v3-turbo) and Precise (large-v3), Scriba can use a
whisper model of your own, for example one fine-tuned for Italian or for a
technical field. The engine is whisper.cpp, which reads one format: its
ggml `.bin` files, in f16 or quantised (q4_0, q5_0, q5_1, q8_0 and the
k-quants). GGUF files and the PyTorch, Transformers (safetensors) and
CTranslate2 checkpoints are refused with a sentence that says so.

In the window, the Models page has **Your Whisper Models**: *Add a File…*
takes a ggml file on this computer (it stays where it is), *Add from
Hugging Face…* takes `owner/repository/file.bin` or the file's address. The
download is fixed to the repository's current commit and checked against
the SHA-256 Hugging Face publishes; its first 64 KB are read first, so a
file in another format is refused before it is downloaded. The model is
then offered under Quality, next to Fast and Precise.

On the command line, give the file:

```
scriba transcribe meeting.mka --model C:\models\ggml-model-q5_0.bin
```

Before every transcription the file is read as whisper.cpp reads it: its
mel bands (80, or 128 for the large-v3 family), whether it knows other
languages than English, and every tensor to the end of the file, each by
the name whisper.cpp looks up for those layers and of its declared size.
The weights themselves are not tried until a transcription loads them: a
file that passes and that whisper-cli still refuses then falls back on
Fast like the rest. In the
window, a model kept in the settings that cannot be used (moved, cut
short, English only with another language) does not stop the work: Fast
takes its place and the result says why. On the command line the file is
the one you typed: if it is missing or is not a whisper model the command
stops with exit status 1 and the reason, before any work; English only
with another language, or a model whisper-cli refuses, falls back on Fast
there too, and the note says so. The speed measured with each model is
kept under its own name, so the estimates of one model never come from
another.

The fallback needs Fast already downloaded: when it is not, the work
stops and says both reasons, the custom model's and Fast's missing.

## Converting a model that is not in ggml

A model published only for Transformers is converted with whisper.cpp's own
script, which needs Python with PyTorch and OpenAI's whisper repository for
the mel filters:

```
git clone https://github.com/openai/whisper
git clone https://github.com/ggml-org/whisper.cpp
git clone https://huggingface.co/<owner>/<model>
python whisper.cpp/models/convert-h5-to-ggml.py <model> whisper .
whisper-quantize ggml-model.bin ggml-model-q5_0.bin q5_0
```

The last step is optional: q5_0 takes about a third of the f16 file's
space and memory, with text close to it.

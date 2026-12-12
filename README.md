# SCOREHELP — Score-to-Recording Synchronization

**A modular, agent-assisted Python workflow for preparing musical scores, aligning them to real recordings, and producing synchronized score-reading and performance-comparison videos.**

SCOREHELP combines score-processing tools, numerical audio alignment, notation rendering, and a review-controlled production workflow. The project supports a single recording or sequential comparison of several interpretations of the same musical passage. Its emphasis is reproducibility, traceable review, and protection of original materials rather than fully automatic music recognition.

> This is a source-only portfolio snapshot of a locally maintained research/personal tool. Recordings, scores, finished videos, active task data, machine-specific configuration, third-party executable builds, and large optional font binaries are intentionally not distributed. End-to-end rendering needs the external environment described below.

## Use case: following a score before practice

A piano student preparing a Bach invention can pair a MusicXML score with a reference recording to create a score-following video. Before sitting at the keyboard, they can replay a difficult phrase, see which measures they are hearing, and mark where the second voice enters. The marked measures then become a starting point for the next practice session.

A teacher or music enthusiast can also align the same passage to two recordings and watch them in sequence with a shared score layout. This makes it easier to follow differences in phrasing and tempo while keeping the same score reference. Review the alignment against each recording before using the video as study material.

## Video demos

[Watch the Score Sync playlist on YouTube](https://www.youtube.com/playlist?list=PLaay5IqybwJo)

The playlist includes comparisons of passages from Brahms's Fourth Symphony and Dvořák's Seventh. The reusable agent skill guides score preparation, aligns each recording to the same score, and runs timing checks before rendering. Viewers can follow the score as they listen and compare how different conductors shape the same passage. Reusing the workflow cuts down on manual syncing and video editing.

## Workflow

```mermaid
flowchart TD
    A["Score PDF"] --> B{"Existing MusicXML?"}
    B -->|Yes| D["Import and score review"]
    B -->|No| C["Page preparation, OMR and post-processing"]
    C --> D
    D --> E["MusicXML / rhythm / part validation"]
    F["User-supplied real recording"] --> G["Audio decoding and chroma features"]
    E --> H["Score events and playback route"]
    G --> I["Coarse DTW and local refinement"]
    H --> I
    I --> J["Candidate score-to-audio clock"]
    J --> K["Human review: alignment, cuts, structure"]
    K --> L["Notation layout and motion planning"]
    L --> M["Chunked video rendering and audio mux"]
    M --> N["Media validation and safe delivery"]
```

## Main capabilities

| Area | Technical implementation |
| --- | --- |
| Score ingestion | PDF preparation; reuse existing MusicXML when available; Audiveris-based optical music recognition (OMR), OCR and post-processing for scanned scores |
| Score validation | MusicXML parsing, DTD validation, rhythm and measure-duration checks, part/staff consistency, MuseScore verification and source-review gates |
| Numerical alignment | Pitch occupancy and chroma features from the score and actual recording; bounded dynamic time warping (DTW), monotonic timing maps, local passage refinement and optional reviewed timing constraints |
| Synchronization modes | Default measure-window navigation (reading position, not exact note onsets); optional refined note-oriented display timing |
| Performance comparison | Localize the same musical passage in several recordings; independent per-recording alignment/cuts; shared reading layout and sequential comparison |
| Notation and rendering | Verovio engraving, browser-based SVG/HTML rendering, score navigation, layout controls and chunk-based rendering with resumable background jobs |
| Media assembly | FFmpeg/FFprobe processing; continuous PCM audio assembly, chapter timestamps from sample boundaries, lossless audio verification and configurable final encoding |
| Workflow safety | Task isolation, SHA-256 input records, atomic JSON updates, validation and approval records, no-overwrite publishing, guarded cleanup |
| Quality assurance | Python regression tests, synthetic fixtures and explicitly separate human review of real source materials |

## Architecture

```text
scoreflow                        CLI entry point
src/scorehelp/
  cli.py                          Command dispatch
  core/                           Configuration, task lifecycle, hashing, publication
  adapters/                       External OMR/tool integration
  score/                          Ingestion, validation, post-processing
  video/
    engine/                       Score parsing, alignment, layout and media
    ordinary.py                   Single-recording workflow
    comparison.py                 Multi-recording comparison
    review_gates.py               Evidence and review gates
    comparison_render.py          Comparison rendering
  resources/                      MusicXML DTDs, browser renderer and font licenses
  ebook/                          Separate experimental document-processing branch
tests/                            Unit and integration regression tests
config/                           Example machine configuration and font checksums
requirements/                     Environment requirements and lock files
maintenance/                      Public third-party source provenance
```

### Alignment approach

The alignment engine converts symbolic score events into pitch-occupancy/chroma descriptors and obtains time-indexed chroma features from actual audio. A coarse DTW pass bounds the global cost matrix; selected passages can then be refined with local, constrained DTW. Monotonic score/audio correspondences are exported as a mapping between recording sample positions and score coordinates. The refined path also supports timing constraints and attack-chain diagnostics.

The output is a **candidate display clock**. It does not prove isolated instrumental attacks, exact note releases, or reliable synchronization of an arbitrary performance. Repeats, cuts, unusual instrumentation, ambiguous passages and source errors require review against the actual recording and score.

Relevant modules:
- [Coarse alignment and feature extraction](src/scorehelp/video/engine/alignment.py)
- [Measure-window alignment](src/scorehelp/video/engine/measure_alignment.py)
- [Refinement and timing constraints](src/scorehelp/video/engine/alignment_pipeline.py)
- [PCM assembly and chapter timing](src/scorehelp/video/engine/media.py)
- [Task lifecycle and safe publishing](src/scorehelp/core/lifecycle.py)

## Quick start

The current launcher targets macOS/zsh and Python 3.11+. Some video dependencies were validated in a separate Python 3.14 environment. The lock files preserve the locally used versions; portability to other operating systems has not been established.

```sh
# From the repository root
./scoreflow --help
./scoreflow video --help
./scoreflow compare --help

# Create a local tool configuration and adapt paths for your machine.
cp config/tools.example.json config/tools.json

# Optional video environment (requires uv, a compatible Python,
# Node.js, Chrome/Chromium, FFmpeg and FFprobe).
./scoreflow setup-video
./scoreflow video doctor
```

For the existing-MusicXML path:

```sh
./scoreflow prepare /path/to/score.pdf --musicxml /path/to/score.musicxml
```

For the subsequent video path, after the score is reviewed and accepted:

```sh
./scoreflow video init --song /path/to/accepted-score-task \
  --audio /path/to/recording.flac --title "Work title"
./scoreflow video prepare --project /path/to/project.json
# Review rhythm, playback route and source evidence before alignment.
./scoreflow video align --project /path/to/project.json
```

Do not bypass review gates. Use the CLI help to inspect the supported review, approval, preview, render, resume, and deliver commands. This source snapshot intentionally omits private agent instructions and project-specific production protocols; a full production run requires the associated local review workflow.

### External environment

- Python dependencies: `requirements/workflow.txt`, `requirements/video.lock`, `requirements/ocr.txt`; the video environment is separate from the score/OCR environment.
- Node.js, Chrome/Chromium, FFmpeg/FFprobe, Verovio, Poppler, Java, MuseScore and the configured OCR service must be installed as needed for each branch.
- The original local OMR workflow uses a separately maintained [Audiveris-Bandscore fork](https://github.com/hibikiwtnb/audiveris-bandscore). Its exact local build is not included here; the upstream source and baseline revision are documented in `maintenance/sources.json`. Local maintenance receipts and historical patches are not distributed. Setup of that patched external engine is required for the complete OMR branch. Existing MusicXML avoids OMR but still requires the appropriate verification tools.
- Obtain the unmodified Source Han Serif SC 2.003 Light/Regular/Medium OTF fonts from [Adobe Source Han Serif](https://github.com/adobe-fonts/source-han-serif), and Source Serif 4 Regular from [Adobe Source Serif](https://github.com/adobe-fonts/source-serif/tree/4.005R). Place them at the paths listed in `config/fonts.sha256.json`; the original OFL notices are included. Font binaries are local dependencies rather than bundled media.
- Use your own lawfully acquired scores and recordings. `input/`, `work/`, `output/` and local tool configuration are gitignored.

## Validation and limitations

The project contains regression tests for score parsing, rhythm, numerical alignment, audio processing, review gates, state recovery, and safe publication/cleanup. Tests involving external applications or optional media require their local environments; see [examples/README.md](examples/README.md). A passing synthetic test is not equivalent to verification on a real musical recording.

```sh
# Run in the configured video environment with the test dependencies.
python -m pytest -q tests
```

A complete score-video production run was not performed as part of preparing this public snapshot. The optional local Audiveris build and fonts are not included, and internal workflow guidance, guide images, and the optional upstream test PDF are excluded. The public snapshot was checked on 11 December 2026: all three CLI help commands ran successfully; **67 selected regression tests passed** (lifecycle safety, existing MusicXML, flat delivery, rhythm, alignment and score parsing) in the existing Python 3.14 environment. This is a scoped check, not a complete portability or media-rendering test.

## Technical contribution and provenance

This personal project was developed with AI-assisted coding tools and integrates/adapts existing open-source components. Its main portfolio contribution is orchestration of the workflow: modular interfaces, centralized tool configuration, separate task environments, review requirements, alignment/production coordination, regression checks and traceable delivery. Algorithm and rendering components derived from upstream projects are credited below; this repository does not claim independent authorship of their algorithms or complete unaided implementation.

- [hibikiwtnb/audiveris-bandscore](https://github.com/hibikiwtnb/audiveris-bandscore): adapted score-processing tools and external OMR integration. See [AGPL-3.0 notice](licenses/Audiveris-AGPL-3.0.txt).
- [tofucurd/score-sync-video](https://github.com/tofucurd/score-sync-video): adapted video engine, alignment and rendering components. See [MIT notice](licenses/score-sync-video-MIT.txt).
- Other tools and assets retain their upstream terms; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [source provenance](maintenance/sources.json). These notices do not grant rights to user-supplied musical material.

## Scope of the public snapshot

This repository publishes the implementation, tests, public dependency templates, third-party attribution and this technical overview. Private operational instructions, local production/research documentation, assets and project-specific work data are deliberately excluded. The original local project remains unchanged.

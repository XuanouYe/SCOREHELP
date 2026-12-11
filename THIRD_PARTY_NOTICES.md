# Third-party sources

`src/scorehelp/score/tools/` and the DTD/Java validation resources are adapted from hibikiwtnb/audiveris-bandscore; baseline and local snapshot are in maintenance/sources.json (public provenance summary). Preserve the AGPL-3.0 license in licenses/Audiveris-AGPL-3.0.txt, upstream copyright headers and DTD notices. SCOREHELP changes include explicit task paths, package invocation, central configuration, reviewed meter/topology guards and stored-pitch verification.

`src/scorehelp/video/engine/`, resources/video and tests/video derive from tofucurd/score-sync-video (Copyright 2026 tofucurd), under licenses/score-sync-video-MIT.txt. SCOREHELP adapts package paths, shared lifecycle/media interfaces and rational-clock handling. Font files retain Adobe Source Han Serif OFL notices in src/scorehelp/resources/video/assets/fonts/LICENSE.txt. These licenses do not license user scores or recordings.

Verovio (LGPLv3), MuseScore, FFmpeg, Chromium, Node and OCR remain external dependencies with their own licenses. Original detailed video notices remain in licenses/score-sync-video-NOTICES.md.
Comparison credits use Adobe Source Serif 4 Regular (release 4.005R) for characters absent from Source Han Serif. The unmodified font and its SIL Open Font License are in `src/scorehelp/resources/video/version-fonts/`. Source: https://github.com/adobe-fonts/source-serif/tree/4.005R.


## Public source snapshot

The separately maintained local OMR fork, compiled binaries, large optional font files, upstream score-scan examples, and local task/media data are excluded from this snapshot. The license notices are retained. Obtain external dependencies and licensed assets separately. The included third-party-derived source files remain subject to their documented upstream licenses.

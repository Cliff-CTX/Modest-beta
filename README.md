# Modest

Modular modeling and animation workflow tools for Blender 5.2.3+.

Download the latest extension ZIP from [Releases](https://github.com/Cliff-CTX/Modest-beta/releases/latest) and use Preferences → Get Extensions → Install from Disk.

Features include graph mouse controls, grouped keyframe values with live preview, channel-tree expansion, material tagging, occluded-selection overlays, Q tool return and selection mouse controls. Modest Bevel is a separate extension.

Updates are checked and installed automatically by default when Blender Online Access is enabled. Both settings can be changed in Modest preferences. Installation waits until active tools, renders and Modest dialogs finish. Downloads are verified by size, SHA-256 and extension identity before Blender installs them.

Build: `python tools/build.py`. Publish a reviewed version: `python tools/publish.py --publish`. The publishing script uses an isolated checkout at `distribution/github-modest`.

License: GPL-3.0-only. See LICENSE.

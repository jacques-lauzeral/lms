#!/usr/bin/env python3
"""Builds the assistant's voice, fr_FR-pierre-medium, from Piper's two-speaker fr_FR-upmc-medium.

Home Assistant's settings can't choose a speaker inside a voice and would always use the first one
(Jessica), so Pierre's speaker data is copied over hers in a separate voice.

Usage:  pip install onnx numpy ; scripts/make-pierre-voice.py FOLDER
FOLDER holds fr_FR-upmc-medium.onnx and .onnx.json, from
https://huggingface.co/rhasspy/piper-voices/tree/main/fr/fr_FR/upmc/medium
Then copy the two fr_FR-pierre-medium files to /opt/homeassistant/piper on the Pi and restart Home
Assistant so that it lists the voice.
"""
import json
import pathlib
import sys

import onnx
from onnx import numpy_helper

folder = pathlib.Path(sys.argv[1])
model = onnx.load(folder / "fr_FR-upmc-medium.onnx")
config = json.loads((folder / "fr_FR-upmc-medium.onnx.json").read_text(encoding="utf-8"))
pierre = config["speaker_id_map"]["pierre"]

table = next(i for i in model.graph.initializer if i.name == "emb_g.weight")
speakers = numpy_helper.to_array(table)
table.CopyFrom(numpy_helper.from_array(speakers[[pierre] * len(speakers)], table.name))
onnx.save(model, folder / "fr_FR-pierre-medium.onnx")

config.update(speaker_id_map={}, dataset="pierre")
(folder / "fr_FR-pierre-medium.onnx.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

# M1 Test Results

## Environment

- OS: Windows 11
- Python: 3.14.5
- Device: CPU (torch CUDA not usable in this workspace)
- Model attempted: `IDEA-Research/grounding-dino-base`

## Real inference status

Real Grounding DINO inference was **not executed** in this workspace. The
installed `torch` DLLs are blocked by a Windows Application Control policy
(`WinError 4551`), so `import torch` fails before any model code runs. The
offline test suite therefore mocks the detector and does not download weights.

No benchmark latency numbers are reported because no real inference was run.
Mock latency is not a measurement of model inference.

## Offline tests

`python -m pytest tests/perception -q -m "not real_model"` is expected to pass
with the mocked detector. Real-model tests are marked `real_model` and skip
unless `RUN_REAL_MODEL=1`.

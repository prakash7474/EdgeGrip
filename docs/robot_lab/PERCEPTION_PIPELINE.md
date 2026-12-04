# Perception pipeline

Robot Lab reuses the M1 Grounding DINO implementation. It does **not** load a
second model, and it never feeds simulator coordinates into detection.

## Modes

| `ROBOT_LAB_PERCEPTION` | Detector | Frame | Label |
|---|---|---|---|
| `mock` (default) | fixture-projection adapter | none (deterministic) | `MOCK PERCEPTION (fixture projection)` |
| `grounding_dino` | M1 `GroundingDinoDetector` | simulator RGB frame | `REAL MODEL (Grounding DINO)` |
| `simulator_rgb` | M1 detector on the PyBullet camera image | simulator RGB frame | `REAL MODEL on simulator RGB` |

The mock adapter projects the fixed fixture layout through the calibrated
camera to produce boxes, then adds a small seeded jitter. It is a test fixture,
not a simulated sensor measurement, and the API says so. The real modes receive
only the RGB frame and the calibration; object poses are not consulted.

If the real stack cannot run (no weights, torch blocked), the API returns
**503** with the underlying reason. It never returns invented detections.
Synthetic simulator images differ visually from real camera images, so
pretrained detection quality may differ.

## Calibration

The camera is RGB-only. Robot Lab calibrates the **table plane** with a 3×3
homography:

* `pinhole_homography(CameraConfig)` builds image→table from the camera pose
  (eye/target/up), FOV, resolution and table height. This uses calibration
  facts, not object poses.
* `TableCalibration.from_correspondences()` solves a homography from four or
  more paired points; collinear sets are rejected.
* `image_point_to_table()` / `table_point_to_image()` round-trip points.

Only planar tabletop positions are recoverable. There is no depth channel, no
metric height measurement and no arbitrary 3D pose. Object heights come from
the catalog prior for known tool categories (and a nominal value otherwise).

## Detections and filtering

Each detector returns `Detection2D`:

```json
{
  "object_id": "det-001",
  "track_id": "track-001",
  "label": "screwdriver",
  "confidence": 0.92,
  "bounding_box": {"x1": 245, "y1": 204, "x2": 378, "y2": 241},
  "pixel_center": {"x": 311.5, "y": 222.5},
  "source": "mock",
  "timestamp": "2026-12-04T12:00:00Z"
}
```

The inventory then:

1. drops detections below `ROBOT_LAB_CONFIDENCE_THRESHOLD` (records the reason),
2. validates box area and calibration,
3. suppresses same-label duplicates above `duplicate_iou_threshold`,
4. converts the box centre to table metres,
5. marks each object reachable or `outside_workspace`,
6. updates the tracker and lifecycle state.

## Tracking

`CentroidIoUTracker` matches same-label detections by IoU and centroid distance,
assigns stable `track-###` ids and ages unmatched tracks. After
`tracker_max_missing_frames` misses the object is marked `lost`; its identity is
kept rather than deleted, and a task that has reserved it fails instead of
planning against a stale location. No second ML tracking model is used.

Lifecycle: `detected → tracked → available → selected → reserved → grasped →
released`, plus `lost`.

## Optional SAM 2

`ROBOT_LAB_SEGMENTATION=true` enables the optional second stage
(`facebook/sam2.1-hiera-small`, `segmentation.py`). Only the selected object is
segmented, and a mask can supply centroid/orientation. If SAM 2 is disabled or
unavailable the bounding-box pipeline continues; it never blocks a task.

## Limitations

* Grounding DINO scores are not calibrated probabilities.
* Bounding boxes of rotated elongated tools are inflated; Robot Lab uses the
  catalog dimensions for known categories and keeps the detected centroid and
  approximate direction.
* A box cannot prove which end of a tool is the handle, so the planner evaluates
  several offsets and reports its choice rather than assuming one.
* The mock adapter is not a camera simulation and its latency is not model
  latency.

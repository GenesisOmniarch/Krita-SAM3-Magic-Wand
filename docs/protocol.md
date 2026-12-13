# Engine protocol (stdin/stdout pipe)

The Krita plug-in starts the engine as its own child process:

```
<venv>\Scripts\python.exe -u -m sam3_wand_engine --stdio [--engine sam3.1|mock] [--checkpoint PATH]
```

and talks to it **only through the child's stdin and stdout** (anonymous pipes).
No socket is created and no port is opened.  The engine exits when its stdin
is closed (Krita quit or crashed) or on a `shutdown` request.  Its stdout is
reserved for frames: the worker moves `sys.stdout`/fd 1 to stderr at start-up,
so a stray `print` from a library cannot corrupt the stream.  stderr is the
log (`%LOCALAPPDATA%\SAM3MagicWand\engine.log`).

## Framing

Implemented in `wire.py` (one file, copied verbatim into the engine and the
plug-in; a test keeps them identical):

```
uint32 LE  header length      | UTF-8 JSON object
uint32 LE  payload length     | raw bytes (may be 0)
```

Request header: `{"id": n, "method": "...", "params": {...}}`.
Response header: `{"id": n, "ok": true, "result": {...}}` or
`{"id": n, "ok": false, "code": 400|404|500, "error": "message"}`.
Requests are processed one at a time, in order.  The plug-in keeps at most one
request in flight and replaces queued requests of the same *slot* (hover,
one object) by newer ones.

| code | meaning |
|---|---|
| 400 | bad request |
| 404 | unknown image (evicted or engine restarted): send it again with `add_image` |
| 500 | model / internal error (details in the log) |

## Methods

### `health` / `wait_ready`

`{}` / `{"timeout"?: seconds}` →
`{"status": "loading"|"ok"|"error", "engine", "device", "checkpoint", "error"?, "protocol": 2, "pid"}`.
`wait_ready` returns once the model has loaded (or failed).

### `add_image`

params `{"image_id", "width", "height", "channels": 4|3|2|1, "order"?: "bgra", "full_width"?, "full_height"?}`,
payload = `width*height*channels` bytes, rows tightly packed.
Transparent pixels are composited over grey.  `full_*` is the size of the real
image when the pixels are a down-scaled copy; every coordinate in other
requests and results is in real image pixels.  The engine keeps a few images
(LRU).

### `has_image`, `prepare`, `release`

`{"image_id"}` → `{"present"}` / computes the image embedding ahead of the
first click / frees the image.

### `object_mask`

```json
{"image_id": "...", "doc": "session3",
 "object": {"id": 2, "type": "points", "points": [[x, y, 1], [x, y, 0]],
            "box": [x0, y0, x1, y1] | null, "threshold": 0.0},
 "live_ids": [1, 2],
 "post": {"antialias": true, "grow": 0, "feather": 0, "fill_holes": 0,
          "min_island": 0, "smooth": 0, "edge_refine": 0},
 "output": {"mode": "full" | "preview", "max_side": 1024, "edge": false},
 "ephemeral": false}
```

For colour selection, use `type: "color"` or `type: "boundary"` with the same
points and optional box. A box seeds its centre and clips the colour search.
`tolerance` (0–255) is the largest allowed RGB channel difference.
The UI scales threshold from 1–100 to that byte range. Both modes support
`spread` (0–100) and `gap` (0–64 full-resolution pixels). Colour mode also
takes `contiguous`, and boundary mode takes `boundary` (#RRGGBB).
With `selection_boundary` enabled and a nonempty initial selection, the request
payload is a row-major uint8 mask at the captured image resolution. Zeroes
block propagation. An empty payload leaves propagation unrestricted.
The optional `post.dark_stop` (1–255, 0 disables) limits positive growth by luminance.

Alternatively, use a concept object:

```json
{"id": 3, "type": "concept", "text": "person" | null,
 "boxes": [[x0, y0, x1, y1, label]], "seed_points": [[x, y, label]],
 "min_score": 0.5, "include": [], "exclude": []}
```

- `points` label 1 = include, 0 = exclude.  `threshold` is the logit threshold
  (plug-in: `-sensitivity * 6`).
- `seed_points` ("select all similar"): the object under each click is
  segmented first and its bounding box becomes an exemplar box.
- `doc` + `id` identify the object across requests so that SAM can refine it;
  objects of `doc` not in `live_ids` are dropped.  `ephemeral` drops the
  object after answering (hover preview).

Result:

```json
{"id": 2, "mode": "full", "scale": 1.0, "out_width": W, "out_height": H,
 "full_width": W, "full_height": H, "empty": false,
 "x": 120, "y": 20, "width": 60, "height": 60,
 "area": 3600, "bbox": [x0, y0, x1, y1], "edge": false,
 "info": {"type": "concept", "instances": [{"index", "score", "bbox", "selected"}]},
 "timing_ms": 12.3}
```

Payload: the `width*height` uint8 alpha of the crop at (`x`, `y`) in output
pixels (= image pixels × `scale`; `scale` is 1 in `full` mode), followed by an
equally sized edge plane when `edge` is true.  The plug-in writes the alpha
into a Krita `Selection` with `setPixelData(data, x, y, width, height)` and
combines the objects with `Selection.add/subtract/intersect/symmetricdifference`.

### `shutdown`

`{}` → `{"bye": true}`, then the worker exits.

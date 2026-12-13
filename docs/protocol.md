# Server protocol (API v1)

All endpoints are on `http://127.0.0.1:7865` by default. If the server was
started with `--token`, every request needs `X-Auth-Token: <token>`.

Binary planes inside JSON are encoded as

```json
{"width": W, "height": H, "stride": S, "encoding": "zlib+base64", "data": "..."}
```

`data` is `base64(zlib(rows))`; each row has `stride` bytes (`stride >= width`,
padded to 4 in preview mode so it can back a cairo A8 surface directly).

## `GET /v1/health`

```json
{"status": "ok" | "loading" | "error", "version": "1.0.0", "api": 1,
 "engine": "sam3.1-multiplex", "device": "cuda:0 (...)", "images": 1,
 "error": "...", "loading_seconds": 12.3}
```

## Images

`GET /v1/images/<id>` — 200 if the server holds the image, 404 otherwise.

`POST /v1/images` — body is raw interleaved 8-bit pixels (row major),
optionally zlib-compressed (`Content-Encoding: deflate`). Headers:
`X-Image-Width`, `X-Image-Height`, `X-Image-Channels` (1–4; alpha is
composited over 50 % grey). Response: `{"image_id": "<sha1>", "cached": bool}`.

The id is `sha1("{W}x{H}x{C}:" + raw_pixels)` so clients can check the cache
before uploading.

`POST /v1/release` — `{"image_id": ...}` frees the image and its model sessions.

## `POST /v1/compose`

The client sends the whole *selection document*; the server caches model
outputs per object and prompt, so repeated requests are cheap.

```json
{
  "image_id": "…",
  "doc": "dlg-1234",               // namespace for object ids (one per dialog)
  "objects": [
    {"id": 1, "type": "points", "op": "add",
     "points": [[x, y, 1], [x, y, 0]],      // pixel coords, 1 = include, 0 = exclude
     "box": [x0, y0, x1, y1] | null,
     "threshold": 0.0},                    // logit threshold (lower = larger)
    {"id": 2, "type": "concept", "op": "subtract",
     "text": "person" | null,
     "boxes": [[x0, y0, x1, y1, 1]],        // exemplar boxes, label 1/0
     "min_score": 0.5, "exclude": [3], "include": [7]}
  ],
  "post": {"fill_holes": 0, "min_island": 0, "grow": 0, "smooth": 0,
           "antialias": true, "edge_refine": 0, "feather": 0},
  "output": {"mode": "preview", "max_side": 1280} | {"mode": "full"},
  "active_id": 1,                  // preview only: also return that object's mask
  "ephemeral": false               // drop this doc's objects after composing
}
```

`op` is one of `add`, `subtract`, `intersect`, `replace`; objects are applied
in order to an initially empty selection. Objects of the same `doc` that are
missing from the request are released from the model session.

Response:

```json
{"width": w, "height": h, "scale": s, "full_width": W, "full_height": H,
 "selection": <plane>,            // uint8 alpha, post-processed
 "edge": <plane>, "active": <plane>,   // preview only
 "bbox": [x0, y0, x1, y1] | null, "empty": false,
 "objects": [{"id": 1, "type": "points", "area": 1234, "bbox": [...]},
             {"id": 2, "type": "concept", "area": 99, "bbox": [...],
              "instances": [{"index": 0, "score": 0.93, "bbox": [...], "selected": true}]}],
 "timing_ms": 85.2}
```

## `POST /v1/hittest`

`{"image_id", "x", "y", "concept": {"text", "boxes"}}` → `{"hits": [{"index", "score"}]}` —
which instances of a concept contain the pixel.

## Errors

`400` bad request, `401` bad token, `404` unknown image (upload again),
`500` model error — all with `{"error": "message"}`.
